"""Trace pathology microscope for the recorded live TraceGate benchmark.

Reads ``artifacts/latest_benchmark.json`` (read-only) and quantifies what is
still wrong with ``tracegate@v1`` from Sentry-style span waterfalls:

* top-10 slowest v1 turns and the split between planner, parallel analysts,
  judge/fast synthesis, chat critical path and sequential tool time;
* every v1 retry span and the exact composition of the 3,477 retry tokens;
* structural blind spots in the ``Artifacts.store`` (<350-token) digest and the
  static ``gate()`` complexity rule, measured against the 24 dev fixtures.

Run with::

    .venv/bin/python -m eval_loop.trace_doctor --input artifacts/latest_benchmark.json
"""

from __future__ import annotations

import argparse
import json
import math
import statistics
from pathlib import Path

from tracegate.llm import tokens
from tracegate.privacy import encode, redact
from tracegate.scenarios import INCIDENTS
from tracegate.tools import PRIMARY, Tools

DEFAULT_BENCHMARK = Path("artifacts/latest_benchmark.json")


def _union_ms(intervals: list[tuple[float, float]]) -> tuple[float, int]:
    if not intervals:
        return 0.0, 0
    ordered = sorted(intervals)
    total = 0.0
    start, end = ordered[0]
    for s, e in ordered[1:]:
        if s <= end:
            end = max(end, e)
        else:
            total += end - start
            start, end = s, e
    total += end - start
    return round(total, 3), len(intervals)


def _turn_breakdown(incident_id: str, turn: dict) -> dict:
    spans = turn["spans"]
    chats = [s for s in spans if s["op"] == "gen_ai.chat"]
    tools = [s for s in spans if s["op"] == "gen_ai.execute_tool"]
    root = spans[0]["attributes"] if spans else {}
    by_route: dict[str, list[dict]] = {}
    for span in chats:
        route = span["attributes"].get("tracegate.route", "unknown")
        by_route.setdefault(route, []).append(span)

    def _dur(route: str) -> float:
        return round(sum(float(s["duration_ms"]) for s in by_route.get(route, [])), 3)

    planner_ms = _dur("planner")
    analyst_routes = [r for r in ("release", "runtime", "symptoms") if r in by_route]
    analyst_sum_ms = round(sum(_dur(r) for r in analyst_routes), 3)
    analyst_max_ms = round(
        max((float(s["duration_ms"]) for r in analyst_routes for s in by_route[r]), default=0.0), 3
    )
    synthesis_route = "judge" if "judge" in by_route else "fast"
    synthesis_ms = _dur(synthesis_route)
    chat_serial_sum_ms = round(sum(float(s["duration_ms"]) for s in chats), 3)
    chat_union_ms, _ = _union_ms(
        [(float(s["start_ms"]), float(s["start_ms"]) + float(s["duration_ms"])) for s in chats]
    )
    tool_serial_sum_ms = round(sum(float(s["duration_ms"]) for s in tools), 3)
    tool_union_ms, _ = _union_ms(
        [(float(s["start_ms"]), float(s["start_ms"]) + float(s["duration_ms"])) for s in tools]
    )
    latency = float(turn["latency_ms"])
    escalated = synthesis_route == "judge"
    return {
        "incident_id": incident_id,
        "turn": turn["turn"],
        "trace_id": turn["trace_id"],
        "latency_ms": round(latency, 3),
        "gate": root.get("tracegate.gate"),
        "hypothesis_routes": root.get("tracegate.hypothesis_routes"),
        "escalated": escalated,
        "routes": {r: round(sum(float(s["duration_ms"]) for s in spans), 3) for r, spans in by_route.items()},
        "planner_ms": planner_ms,
        "analyst_sum_ms": analyst_sum_ms,
        "analyst_max_ms": analyst_max_ms,
        "analyst_routes": analyst_routes,
        "synthesis_route": synthesis_route,
        "synthesis_ms": synthesis_ms,
        "chat_critical_path_ms": chat_union_ms,
        "chat_serial_sum_ms": chat_serial_sum_ms,
        "tool_critical_path_ms": tool_union_ms,
        "tool_serial_sum_ms": tool_serial_sum_ms,
        "tool_calls": len(tools),
        "tool_names": [s["name"].split(" ", 1)[-1] for s in tools],
        "unaccounted_ms": round(latency - chat_union_ms - tool_union_ms, 3),
        "chat_share_pct": round(100.0 * chat_union_ms / latency, 3) if latency else 0.0,
        "tool_share_pct": round(100.0 * tool_union_ms / latency, 3) if latency else 0.0,
        "escalated_phase_ms": round(analyst_max_ms + synthesis_ms, 3) if escalated else 0.0,
        "escalated_phase_share_pct": round(
            100.0 * (analyst_max_ms + synthesis_ms) / latency, 3
        )
        if escalated and latency
        else 0.0,
        "input_tokens": turn["input_tokens"],
        "output_tokens": turn["output_tokens"],
        "llm_calls": turn["llm_calls"],
        "broken_tool_calls": turn["broken_tool_calls"],
        "wasted_retry_tokens": turn["wasted_retry_tokens"],
        "chats": [
            {
                "route": s["attributes"].get("tracegate.route"),
                "retry": bool(s["attributes"].get("tracegate.retry")),
                "duration_ms": round(float(s["duration_ms"]), 3),
                "input_tokens": s["attributes"].get("gen_ai.usage.input_tokens"),
                "output_tokens": s["attributes"].get("gen_ai.usage.output_tokens"),
                "total_tokens": s["attributes"].get("gen_ai.usage.total_tokens"),
            }
            for s in chats
        ],
    }


def _digest_profile() -> dict:
    """Measure v1's Artifacts.store digest against all 24 dev fixtures."""
    rows = []
    for inc in INCIDENTS:
        tools = Tools(inc)
        payloads = [
            ("query_error_events", tools.query_error_events(**tools.parameters(1, "unknown"))),
            ("search_runbooks", tools.search_runbooks(inc.service)),
            ("fetch_git_blame_diff", tools.fetch_git_blame_diff(**tools.parameters(2, "unknown"))),
            ("inspect_service_metrics", tools.inspect_service_metrics(inc.service)),
            ("run_canary_check", tools.run_canary_check(inc.service, "deploy")),
        ]
        for tool_name, payload in payloads:
            safe = redact(payload)
            raw = encode(safe)
            summary = {k: v for k, v in safe.items() if k not in {"events", "hunks", "series", "cohorts"}}
            if "cohorts" in safe:
                summary["available"] = ["cohorts"]
            collapsed = len(encode(summary).encode()) > 850
            if collapsed:
                summary = {"keys": list(safe)[:8]}
            digest = {"artifact_id": "artifact://" + "0" * 12, "bytes": len(raw.encode()), **summary}
            digest_text = encode(digest)
            rows.append(
                {
                    "incident_id": inc.id,
                    "tool": tool_name,
                    "raw_bytes": len(raw.encode()),
                    "raw_lines": len(json.dumps(safe, indent=2, sort_keys=True).splitlines()),
                    "dropped_keys": sorted(set(safe) - set(summary)),
                    "collapsed_to_keys_only": collapsed,
                    "digest_bytes": len(digest_text.encode()),
                    "digest_tokens": tokens(digest_text),
                }
            )
    large = [r for r in rows if r["raw_bytes"] >= 10_000]
    return {
        "payloads": rows,
        "summary": {
            "payloads_measured": len(rows),
            "large_payloads_ge_10kb": len(large),
            "large_payloads_dropped_keys": sorted({k for r in large for k in r["dropped_keys"]}),
            "digest_tokens_max": max(r["digest_tokens"] for r in rows),
            "digest_tokens_mean": round(statistics.mean(r["digest_tokens"] for r in rows), 2),
            "digest_tokens_p95": sorted(r["digest_tokens"] for r in rows)[
                math.ceil(len(rows) * 0.95) - 1
            ],
            "collapsed_to_keys_only_count": sum(r["collapsed_to_keys_only"] for r in rows),
            "payloads_missing_events_hunks_series_cohorts": sum(
                bool(r["dropped_keys"]) for r in rows
            ),
        },
    }


def _static_gate_profile(conversations: list[dict]) -> dict:
    turns = [t for c in conversations if c["variant"] == "v1_tracegate" for t in c["turns"]]
    gates: dict[str, int] = {}
    escalated_by_gate: dict[str, int] = {}
    routine_by_turn: dict[int, int] = {}
    escalated_by_turn: dict[int, int] = {}
    for t in turns:
        root = t["spans"][0]["attributes"]
        g = root.get("tracegate.gate", "unknown")
        gates[g] = gates.get(g, 0) + 1
        is_esc = root.get("tracegate.hypothesis_routes", 1) != 1
        if is_esc:
            escalated_by_gate[g] = escalated_by_gate.get(g, 0) + 1
            escalated_by_turn[t["turn"]] = escalated_by_turn.get(t["turn"], 0) + 1
        else:
            routine_by_turn[t["turn"]] = routine_by_turn.get(t["turn"], 0) + 1
    return {
        "gate_counts": gates,
        "escalated_by_gate": escalated_by_gate,
        "routine_by_turn": routine_by_turn,
        "escalated_by_turn": escalated_by_turn,
        "routine_turns": sum(routine_by_turn.values()),
        "escalated_turns": sum(escalated_by_turn.values()),
        "gate_inputs_used": ["severity", "event_signal", "metric_signal", "canary_error_pct"],
        "cohorts_inspected_by_gate": False,
        "diff_hunks_inspected_by_gate": False,
        "series_onset_inspected_by_gate": False,
    }


def analyze(path: Path = DEFAULT_BENCHMARK) -> dict:
    data = json.loads(Path(path).read_text())
    conversations = data["conversations"]
    v1_rows = [c for c in conversations if c["variant"] == "v1_tracegate"]
    v0_rows = [c for c in conversations if c["variant"] == "v0_naive"]

    v1_turns = [(c["incident_id"], t) for c in v1_rows for t in c["turns"]]
    slowest = sorted(v1_turns, key=lambda item: float(item[1]["latency_ms"]), reverse=True)[:10]
    top10 = [_turn_breakdown(iid, t) for iid, t in slowest]

    v1_retries = []
    for c in v1_rows:
        for t in c["turns"]:
            for s in t["spans"]:
                attrs = s.get("attributes", {})
                if s["op"] == "gen_ai.chat" and attrs.get("tracegate.retry"):
                    v1_retries.append(
                        {
                            "incident_id": c["incident_id"],
                            "turn": t["turn"],
                            "trace_id": t["trace_id"],
                            "route": attrs.get("tracegate.route"),
                            "duration_ms": round(float(s["duration_ms"]), 3),
                            "input_tokens": attrs.get("gen_ai.usage.input_tokens"),
                            "output_tokens": attrs.get("gen_ai.usage.output_tokens"),
                            "total_tokens": attrs.get("gen_ai.usage.total_tokens"),
                        }
                    )

    def _stats_for(rows: list[dict]) -> dict:
        turns = [t for c in rows for t in c["turns"]]
        es = [t for t in turns if t["spans"][0]["attributes"].get("tracegate.hypothesis_routes", 1) != 1]
        ro = [t for t in turns if t not in es]
        out = {}
        for name, arr in (("routine", ro), ("escalated", es), ("all", turns)):
            lat = sorted(float(t["latency_ms"]) for t in arr)
            if not lat:
                out[name] = {"turns": 0}
                continue
            out[name] = {
                "turns": len(arr),
                "p50_ms": round(statistics.median(lat), 3),
                "p95_ms": round(lat[math.ceil(len(lat) * 0.95) - 1], 3),
                "mean_ms": round(statistics.mean(lat), 3),
                "llm_calls": sum(t["llm_calls"] for t in arr),
                "input_tokens": sum(t["input_tokens"] for t in arr),
                "output_tokens": sum(t["output_tokens"] for t in arr),
            }
        return out

    def _tool_critical_path_stats(rows: list[dict]) -> dict:
        tool_totals = []
        culprits = []
        for c in rows:
            for t in c["turns"]:
                tools = [s for s in t["spans"] if s["op"] == "gen_ai.execute_tool"]
                union, _ = _union_ms(
                    [(float(s["start_ms"]), float(s["start_ms"]) + float(s["duration_ms"])) for s in tools]
                )
                tool_totals.append(union)
                if union > 1.0:
                    culprits.append(
                        {"incident_id": c["incident_id"], "turn": t["turn"], "trace_id": t["trace_id"],
                         "tool_union_ms": round(union, 3),
                         "tool_names": [s["name"] for s in tools]}
                    )
        return {
            "turns": len(tool_totals),
            "tool_union_ms_max": round(max(tool_totals), 3),
            "tool_union_ms_mean": round(statistics.mean(tool_totals), 3),
            "turns_over_1ms": len(culprits),
            "top_tool_spans": sorted(culprits, key=lambda x: x["tool_union_ms"], reverse=True)[:5],
        }

    top10_totals = {
        "latency_ms_sum": round(sum(t["latency_ms"] for t in top10), 3),
        "chat_critical_path_ms_sum": round(sum(t["chat_critical_path_ms"] for t in top10), 3),
        "chat_serial_sum_ms_sum": round(sum(t["chat_serial_sum_ms"] for t in top10), 3),
        "tool_critical_path_ms_sum": round(sum(t["tool_critical_path_ms"] for t in top10), 3),
        "tool_serial_sum_ms_sum": round(sum(t["tool_serial_sum_ms"] for t in top10), 3),
        "planner_ms_sum": round(sum(t["planner_ms"] for t in top10), 3),
        "analyst_max_ms_sum": round(sum(t["analyst_max_ms"] for t in top10), 3),
        "analyst_serial_sum_ms_sum": round(sum(t["analyst_sum_ms"] for t in top10), 3),
        "synthesis_ms_sum": round(sum(t["synthesis_ms"] for t in top10), 3),
        "escalated_turns": sum(t["escalated"] for t in top10),
        "chat_share_pct": round(
            100.0 * sum(t["chat_critical_path_ms"] for t in top10)
            / sum(t["latency_ms"] for t in top10),
            3,
        ),
        "tool_share_pct": round(
            100.0 * sum(t["tool_critical_path_ms"] for t in top10)
            / sum(t["latency_ms"] for t in top10),
            3,
        ),
        "escalated_phase_share_pct": round(
            100.0 * sum(t["escalated_phase_ms"] for t in top10)
            / sum(t["latency_ms"] for t in top10),
            3,
        ),
    }

    digest = _digest_profile()
    gate_profile = _static_gate_profile(conversations)
    retry_total = sum(r["total_tokens"] or 0 for r in v1_retries)

    return {
        "source": str(path),
        "metadata": {k: data.get(k) for k in ("schema_version", "mode", "model", "provider", "sentry_sdk_version")},
        "summary": data["summary"],
        "v1_top10_slowest": top10,
        "v1_top10_aggregate": top10_totals,
        "v1_retry_spans": v1_retries,
        "v1_retry_tokens_total": retry_total,
        "v1_latency_by_escalation": _stats_for(v1_rows),
        "v0_latency_by_escalation": _stats_for(v0_rows),
        "v1_tool_critical_path": _tool_critical_path_stats(v1_rows),
        "v0_tool_critical_path": _tool_critical_path_stats(v0_rows),
        "v1_digest_profile": {"summary": digest["summary"]},
        "static_gate_profile": gate_profile,
        "structural_blind_spots": [
            {
                "id": "digest_strips_semantic_arrays",
                "evidence": (
                    "Artifacts.store drops events, hunks, series and cohorts from the v1 digest; "
                    f"{digest['summary']['large_payloads_ge_10kb']} dev payloads are >=10KB and all "
                    "large arrays are replaced by counts/artifact_id."
                ),
                "consequence": "Deep-tail evidence (env override, pool leak, migration flag, header mismatch) is invisible unless a key-specific slice is requested.",
            },
            {
                "id": "slice_tool_only_reads_cohorts_on_turn2_conflict",
                "evidence": (
                    "agents.Agent.turn hardcodes read_artifact_slice(artifact_id, 'cohorts') only when "
                    "turn == 2 and gate(reason) != 'routine'; no planner- or analyst-initiated slice of "
                    "events/hunks/series exists."
                ),
                "consequence": "Routine gates and non-cohort keys can never be retrieved even when the digest advertises the artifact.",
            },
            {
                "id": "static_gate_reads_only_two_top_level_signals_and_severity",
                "evidence": (
                    "agents.gate() checks severity == 'critical', event_signal != metric_signal, or "
                    "canary_error_pct >= 1. It never inspects previous_pct, series onset, or diff hunks. "
                    f"Live dev run: {gate_profile['gate_counts']}."
                ),
                "consequence": "Misleading top-level signals keep Turn-1/Turn-2 on the fast path; equal decoy signals suppress escalation and the cohort slice.",
            },
            {
                "id": "digest_collapse_to_keys_list",
                "evidence": (
                    "If the top-level summary exceeds 850 encoded bytes, Artifacts.store replaces it with "
                    "{'keys': list(safe)[:8]}, dropping even top-level release_note/metric_signal values. "
                    f"Dev collapsed payloads: {digest['summary']['collapsed_to_keys_only_count']}."
                ),
                "consequence": "Verbose decoy headers can silently evict the only structured clue in the digest.",
            },
            {
                "id": "escalation_latency_concentrated_in_parallel_analyst_and_judge",
                "evidence": (
                    f"Top-10 slowest v1 turns are {top10_totals['escalated_turns']}/10 escalated; "
                    f"chat critical path is {top10_totals['chat_share_pct']}% of their latency while "
                    f"execute_tool critical path is {top10_totals['tool_share_pct']}%."
                ),
                "consequence": "A faster fast-path or bounded judge context matters more for P95 than shaving Python tool time.",
            },
        ],
    }


def main(argv=None) -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--input", type=Path, default=DEFAULT_BENCHMARK)
    parser.add_argument("--output", type=Path)
    args = parser.parse_args(argv)
    report = analyze(args.input)
    text = json.dumps(report, indent=2, ensure_ascii=False)
    if args.output:
        args.output.parent.mkdir(parents=True, exist_ok=True)
        args.output.write_text(text + "\n", encoding="utf8")
    print(json.dumps(
        {
            "v1_top10_aggregate": report["v1_top10_aggregate"],
            "v1_retry_tokens_total": report["v1_retry_tokens_total"],
            "v1_retry_spans": report["v1_retry_spans"],
            "v1_latency_by_escalation": report["v1_latency_by_escalation"],
            "v1_tool_critical_path": report["v1_tool_critical_path"],
            "v1_digest_profile": report["v1_digest_profile"],
            "static_gate_profile": report["static_gate_profile"],
        },
        indent=2,
        ensure_ascii=False,
    ))


if __name__ == "__main__":
    main()
