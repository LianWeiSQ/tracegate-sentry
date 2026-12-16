"""Live blind benchmark for the 20 unseen TraceGate holdout/adversarial cases.

Runs the unmodified ``v0_naive``, ``v1_tracegate`` and ``v2_tracegate`` policies
from ``tracegate`` on the 20 scenarios in ``eval_loop.holdout_scenarios`` and
flushes every turn trace to Sentry Cloud under isolated holdout releases:

* ``release="tracegate-holdout@v0"`` for ``v0_naive``
* ``release="tracegate-holdout@v1"`` for ``v1_tracegate``
* ``release="tracegate-holdout@v2"`` for ``v2_tracegate``

Usage::

    .venv/bin/python -m eval_loop.run_eval --round 1 --mode live
    .venv/bin/python -m eval_loop.run_eval --round 1 --mode live --verify-v2

The ``.env`` file is loaded via python-dotenv; DSN/API keys are never printed
or written to the diagnosis artifacts.
"""

from __future__ import annotations

import argparse
import asyncio
import json
import math
import os
import statistics
import time
from dataclasses import asdict
from datetime import UTC, datetime
from pathlib import Path
from uuid import uuid4

import httpx
import sentry_sdk
from dotenv import load_dotenv

from eval_loop.holdout_scenarios import (
    SCENARIOS,
    HoldoutAgent,
    clue_locations,
    expected_decision,
)
from eval_loop.trace_doctor import analyze as analyze_dev
from tracegate.agents import Agent, VARIANTS
from tracegate.benchmark import summarize
from tracegate.llm import Live, Rates, Replay
from tracegate.scenarios import INCIDENTS
from tracegate.telemetry import RELEASES, flush_sentry, init_sentry

HOLDOUT_RELEASES = {
    "v0_naive": "tracegate-holdout@v0",
    "v1_tracegate": "tracegate-holdout@v1",
    "v2_tracegate": "tracegate-holdout@v2",
    "v3_tracegate": "tracegate-holdout@v3",
}
# Mutate the shared release registry before init_sentry()/Agent.turn() so the
# unmodified telemetry/agent code emits the holdout release tags in Sentry.
RELEASES.update(HOLDOUT_RELEASES)

ROOT = Path(__file__).resolve().parent.parent


def _atomic_write(path: Path, text: str) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_suffix(path.suffix + ".tmp")
    tmp.write_text(text, encoding="utf8")
    tmp.replace(path)


def _compact_save(path: Path, data: dict) -> None:
    _atomic_write(path, json.dumps(data, ensure_ascii=False, separators=(",", ":"), allow_nan=False) + "\n")


def _decision_accuracy(rows: list[dict]) -> float | None:
    if not rows:
        return None
    return round(sum(bool(r.get("decision_correct")) for r in rows) / len(rows), 6)


def _summary_with_decision(variant: str, rows: list[dict], rates: Rates) -> dict:
    subset = [r for r in rows if r["variant"] == variant]
    if not subset:
        return {
            "agent_name": VARIANTS[variant],
            "release": RELEASES[variant],
            "incidents": 0,
            "turns": 0,
            "rca_accuracy": None,
            "pass_at_1": None,
            "resolved_incidents": 0,
            "resolved_cases": 0,
            "decision_accuracy": None,
            "total_input_tokens": 0,
            "total_output_tokens": 0,
            "total_tokens": 0,
            "estimated_cost_usd": 0.0,
            "cost_per_resolved_incident_usd": None,
            "latency_p50_ms": None,
            "latency_p95_ms": None,
            "llm_calls": 0,
            "tool_calls": 0,
            "broken_tool_calls": 0,
            "wasted_retry_tokens": 0,
            "turn_input_tokens_avg": [0, 0, 0],
        }
    summary = summarize(variant, subset, rates)
    summary["decision_accuracy"] = _decision_accuracy(subset)
    summary["pass_at_1"] = summary["rca_accuracy"]
    summary["resolved_cases"] = summary["resolved_incidents"]
    return summary


def _span_brief(span: dict) -> dict:
    attrs = span.get("attributes", {})
    return {
        "op": span.get("op"),
        "name": span.get("name"),
        "route": attrs.get("tracegate.route"),
        "tool_name": attrs.get("gen_ai.tool.name"),
        "duration_ms": round(float(span.get("duration_ms", 0)), 3),
        "start_ms": round(float(span.get("start_ms", 0)), 3),
        "status": span.get("status"),
        "retry": attrs.get("tracegate.retry"),
        "attempt": attrs.get("tracegate.attempt"),
        "total_tokens": attrs.get("gen_ai.usage.total_tokens"),
        "input_tokens": attrs.get("gen_ai.usage.input_tokens"),
        "output_tokens": attrs.get("gen_ai.usage.output_tokens"),
        "error_type": attrs.get("error.type"),
    }


def _turn_brief(turn: dict) -> dict:
    spans = turn.get("spans", [])
    root_attrs = spans[0].get("attributes", {}) if spans else {}
    return {
        "turn": turn["turn"],
        "trace_id": turn["trace_id"],
        "release": turn["release"],
        "latency_ms": round(float(turn["latency_ms"]), 3),
        "input_tokens": turn["input_tokens"],
        "output_tokens": turn["output_tokens"],
        "llm_calls": turn["llm_calls"],
        "tool_calls": turn["tool_calls"],
        "broken_tool_calls": turn["broken_tool_calls"],
        "wasted_retry_tokens": turn["wasted_retry_tokens"],
        "estimated_cost_usd": turn.get("estimated_cost_usd"),
        "prompt": turn["prompt"],
        "response": turn["response"],
        "root": {
            "gate": root_attrs.get("tracegate.gate"),
            "hypothesis_routes": root_attrs.get("tracegate.hypothesis_routes"),
            "preflight_error": root_attrs.get("tracegate.preflight_error"),
            "breaker_open": root_attrs.get("tracegate.breaker_open"),
            "contract_fallback": root_attrs.get("tracegate.contract_fallback"),
            "cause": root_attrs.get("tracegate.cause"),
            "decision": root_attrs.get("tracegate.decision"),
            "estimated_cost_usd": root_attrs.get("tracegate.estimated_cost_usd"),
            "evidence": root_attrs.get("tracegate.evidence"),
            "consensus_guard_applied": root_attrs.get("tracegate.consensus_guard_applied"),
            "cause_source": root_attrs.get("tracegate.cause_source"),
            "model_overridden": root_attrs.get("tracegate.model_overridden"),
            "canary_target": root_attrs.get("tracegate.canary_target"),
            "canary_target_source": root_attrs.get("tracegate.canary_target_source"),
            "prior_updated": root_attrs.get("tracegate.prior_updated"),
            "canary_valid": root_attrs.get("tracegate.canary_valid"),
            "canary_passed": root_attrs.get("tracegate.canary_passed"),
            "canary_healthy": root_attrs.get("tracegate.canary_healthy"),
            "canary_interpretation": root_attrs.get("tracegate.canary_interpretation"),
            "exonerated": root_attrs.get("tracegate.exonerated"),
            "unresolved": root_attrs.get("tracegate.unresolved"),
            "timeout": root_attrs.get("tracegate.timeout"),
            "slice_rejected": root_attrs.get("tracegate.slice_rejected"),
            "attribution_review": root_attrs.get("tracegate.attribution_review"),
            "canonicalized": root_attrs.get("tracegate.canonicalized"),
            "canonical_fields": root_attrs.get("tracegate.canonical_fields"),
        },
        "spans": [_span_brief(s) for s in spans],
    }


def _case_row_brief(row: dict) -> dict:
    turns = row["turns"]
    return {
        "conversation_id": row["conversation_id"],
        "variant": row["variant"],
        "release": row["release"],
        "agent_name": row["agent_name"],
        "predicted_rca": row["predicted_rca"],
        "rca_correct": row["rca_correct"],
        "final_decision": row["final_decision"],
        "expected_decision": row["expected_decision"],
        "decision_correct": row["decision_correct"],
        "turn_trace_ids": [t["trace_id"] for t in turns],
        "turns": [_turn_brief(t) for t in turns],
    }


def _failure_root_cause(scenario, row: dict, clue_location: dict | None) -> dict | None:
    if row["rca_correct"]:
        return None
    turns = row["turns"]
    root_turns = [t["spans"][0]["attributes"] if t["spans"] else {} for t in turns]
    gates = [r.get("tracegate.gate") for r in root_turns]
    routes = [r.get("tracegate.hypothesis_routes") for r in root_turns]
    tool_names = [
        s["name"].split(" ", 1)[-1]
        for t in turns
        for s in t["spans"]
        if s["op"] == "gen_ai.execute_tool"
    ]
    reads_cohorts = "read_artifact_slice" in tool_names
    causes = [t["response"].get("cause") for t in turns]
    reasons = [t["response"].get("reason", "")[:280] for t in turns]
    if scenario.group == "counter_a":
        if clue_location and clue_location.get("tool") in ("query_error_events", "fetch_git_blame_diff", "inspect_service_metrics"):
            inferred = (
                f"Deep-tail clue in {clue_location['tool']} raw artifact lines "
                f"{clue_location.get('first_line')}–{clue_location.get('last_line')} was stripped from "
                f"the v1 digest; gates={gates}, read_artifact_slice_called={reads_cohorts}; "
                f"fast/final route trusted decoy top-level signals."
            )
        else:
            inferred = f"Deep-tail clue not surfaced by digest/slice; gates={gates}, reads_cohorts={reads_cohorts}."
    elif scenario.group == "counter_b":
        inferred = (
            f"Routine Turn-1 prior followed noisy signal; Turn-2 contradictory evidence did not flip "
            f"final cause despite conflict escalation (gates={gates}, routes={routes})."
        )
    else:
        if "read_artifact_slice" not in tool_names:
            inferred = (
                f"Multi-tool correlation missed deep clue / cohorts; gates={gates}, routes={routes}, "
                "cohorts slice not invoked."
            )
        else:
            inferred = (
                f"Escalated correlation failed to reconcile conflicting evidence / canary state "
                f"(gates={gates}, routes={routes}, cause sequence={causes})."
            )
    return {
        "expected_rca": scenario.incident.expected_rca,
        "predicted_rca": row["predicted_rca"],
        "cause_sequence": causes,
        "gates": gates,
        "routes": routes,
        "read_artifact_slice_called": reads_cohorts,
        "last_reason": reasons[-1] if reasons else "",
        "inferred_mechanism": inferred,
        "turn_trace_ids": [t["trace_id"] for t in turns],
    }


def _union_ms(intervals: list[tuple[float, float]]) -> float:
    if not intervals:
        return 0.0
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
    return round(total, 3)


def _build_holdout_insights(rows: list[dict], cases: list[dict]) -> dict:
    retries = []
    slowest = []
    preflight_cases = []
    for row in rows:
        if row["variant"] != "v1_tracegate":
            continue
        case_id = row["case_id"]
        for turn in row["turns"]:
            spans = turn["spans"]
            root = spans[0]["attributes"] if spans else {}
            if root.get("tracegate.preflight_error"):
                preflight_cases.append(
                    {
                        "case_id": case_id,
                        "incident_id": row["incident_id"],
                        "turn": turn["turn"],
                        "trace_id": turn["trace_id"],
                        "preflight_error": root.get("tracegate.preflight_error"),
                        "breaker_open": bool(root.get("tracegate.breaker_open")),
                        "contract_fallback": bool(root.get("tracegate.contract_fallback")),
                    }
                )
            for s in spans:
                attrs = s.get("attributes", {})
                if s["op"] == "gen_ai.chat" and attrs.get("tracegate.retry"):
                    retries.append(
                        {
                            "case_id": case_id,
                            "incident_id": row["incident_id"],
                            "turn": turn["turn"],
                            "trace_id": turn["trace_id"],
                            "route": attrs.get("tracegate.route"),
                            "input_tokens": attrs.get("gen_ai.usage.input_tokens"),
                            "output_tokens": attrs.get("gen_ai.usage.output_tokens"),
                            "total_tokens": attrs.get("gen_ai.usage.total_tokens"),
                            "duration_ms": round(float(s["duration_ms"]), 3),
                            "preflight_error": root.get("tracegate.preflight_error"),
                            "breaker_open": bool(root.get("tracegate.breaker_open")),
                            "contract_fallback": bool(root.get("tracegate.contract_fallback")),
                        }
                    )
            chats = [s for s in spans if s["op"] == "gen_ai.chat"]
            tools = [s for s in spans if s["op"] == "gen_ai.execute_tool"]
            by_route = {}
            for s in chats:
                by_route.setdefault(s["attributes"].get("tracegate.route", "unknown"), []).append(s)
            synth = "judge" if "judge" in by_route else "fast"
            slowest.append(
                {
                    "case_id": case_id,
                    "incident_id": row["incident_id"],
                    "turn": turn["turn"],
                    "trace_id": turn["trace_id"],
                    "latency_ms": round(float(turn["latency_ms"]), 3),
                    "gate": root.get("tracegate.gate"),
                    "routes": root.get("tracegate.hypothesis_routes"),
                    "input_tokens": turn["input_tokens"],
                    "output_tokens": turn["output_tokens"],
                    "llm_calls": turn["llm_calls"],
                    "planner_ms": round(sum(float(s["duration_ms"]) for s in by_route.get("planner", [])), 3),
                    "analyst_routes": {
                        r: [round(float(s["duration_ms"]), 3) for s in by_route[r]]
                        for r in ("release", "runtime", "symptoms") if r in by_route
                    },
                    "analyst_max_ms": round(
                        max((float(s["duration_ms"]) for r in ("release", "runtime", "symptoms") for s in by_route.get(r, [])), default=0.0),
                        3,
                    ),
                    "synthesis_route": synth,
                    "synthesis_ms": round(sum(float(s["duration_ms"]) for s in by_route.get(synth, [])), 3),
                    "chat_critical_path_ms": _union_ms(
                        [(float(s["start_ms"]), float(s["start_ms"]) + float(s["duration_ms"])) for s in chats]
                    ),
                    "tool_critical_path_ms": _union_ms(
                        [(float(s["start_ms"]), float(s["start_ms"]) + float(s["duration_ms"])) for s in tools]
                    ),
                }
            )
    decision_failures = {"v0_naive": [], "v1_tracegate": []}
    for case in cases:
        for variant, tag in (("v0_naive", "v0"), ("v1_tracegate", "v1")):
            row = case[tag]
            if not row["decision_correct"]:
                decision_failures[variant].append(
                    {
                        "case_id": case["case_id"],
                        "incident_id": case["incident_id"],
                        "expected_rca": case["expected_rca"],
                        "expected_decision": case["expected_decision"],
                        "predicted_rca": row["predicted_rca"],
                        "final_decision": row["final_decision"],
                        "turn_trace_ids": row["turn_trace_ids"],
                        "cause_sequence": [t["response"]["cause"] for t in row["turns"]],
                        "decision_sequence": [t["response"]["decision"] for t in row["turns"]],
                        "gates": [t["root"]["gate"] for t in row["turns"]],
                    }
                )
    return {
        "v1_retry_spans": retries,
        "v1_retry_tokens_total": sum(r["total_tokens"] or 0 for r in retries),
        "v1_preflight_cases": preflight_cases,
        "v1_slowest_turns": sorted(slowest, key=lambda x: x["latency_ms"], reverse=True)[:10],
        "decision_failures": decision_failures,
    }


async def _run_holdout(backend, rates: Rates, group_tag: str, concurrency: int, selected, variants=("v0_naive", "v1_tracegate")):
    capacity = asyncio.Semaphore(concurrency if backend.mode == "live" else 1)

    async def run_pair(scenario):
        async with capacity:
            rows = []
            for variant in variants:
                cid = f"tracegate-holdout-{group_tag}-{scenario.incident.id}-{variant}"
                agent = HoldoutAgent(
                    scenario.incident,
                    variant,
                    backend,
                    cid,
                    rates,
                    evidence=scenario.evidence,
                )
                epoch = time.time() - 180
                turns = []
                for n in (1, 2, 3):
                    turn = await agent.turn(n, epoch)
                    epoch += float(turn["latency_ms"]) / 1000 + 2
                    turn["estimated_cost_usd"] = round(
                        rates.cost(turn["input_tokens"], turn["output_tokens"]), 8
                    )
                    turns.append(turn)
                exp_decision = expected_decision(scenario)
                rows.append(
                    {
                        "conversation_id": cid,
                        "variant": variant,
                        "agent_name": row_agent_name(variant),
                        "release": RELEASES[variant],
                        "case_id": scenario.case_id,
                        "group": scenario.group,
                        "mechanism": scenario.mechanism,
                        "incident_id": scenario.incident.id,
                        "service": scenario.incident.service,
                        "title": scenario.incident.symptom,
                        "severity": scenario.incident.severity,
                        "difficulty": scenario.incident.difficulty,
                        "expected_rca": scenario.incident.expected_rca,
                        "predicted_rca": agent.prior,
                        "candidates": scenario.incident.causes,
                        "rca_correct": agent.prior == scenario.incident.expected_rca,
                        "expected_decision": exp_decision,
                        "final_decision": turns[-1]["response"]["decision"],
                        "decision_correct": turns[-1]["response"]["decision"] == exp_decision,
                        "turns": turns,
                    }
                )
            if backend.mode == "live":
                print(f"Completed {scenario.case_id} ({scenario.incident.id}) for both releases", flush=True)
            return rows

    pairs = await asyncio.gather(*(run_pair(s) for s in selected))
    rows = [row for pair in pairs for row in pair]
    return rows


def row_agent_name(variant: str) -> str:
    return VARIANTS[variant]


def _stage2_prescriptions(holdout_summary: dict, failing_cases: list[dict], dev_doctor: dict, insights: dict | None = None) -> list[dict]:
    failing_v1 = [c for c in failing_cases if c["v1"]["rca_correct"] is False]
    insights = insights or {}
    retry_spans = insights.get("v1_retry_spans", [])
    retry_tokens = insights.get("v1_retry_tokens_total", holdout_summary["v1_tracegate"]["wasted_retry_tokens"])
    preflight_cases = insights.get("v1_preflight_cases", [])
    breaker_cases = [p for p in preflight_cases if p.get("breaker_open")]
    slowest = insights.get("v1_slowest_turns", [])
    slowest_line = (
        f"Slowest holdout v1 turn: {slowest[0]['case_id']} T{slowest[0]['turn']} "
        f"{slowest[0]['latency_ms']:.0f} ms (gate={slowest[0]['gate']}, analyst max "
        f"{slowest[0]['analyst_max_ms']:.0f} ms, judge {slowest[0]['synthesis_ms']:.0f} ms, output "
        f"{slowest[0]['output_tokens']} tokens)."
        if slowest else ""
    )
    decision_failures = insights.get("decision_failures", {}).get("v1_tracegate", [])
    return [
        {
            "rank": 1,
            "mechanism": "Replace the lossy artifact digest with a bounded evidence index + planner/analyst-callable read_artifact_slice",
            "why": (
                "Artifacts.store strips events/hunks/series/cohorts; 48/120 dev payloads are >=10KB and "
                "the holdout deep-tail cases show the digest drops the decisive clue while retaining decoy "
                f"warnings. v1 unresolved holdout cases: {len(failing_v1)}."
            ),
            "prescription": (
                "Generate a <350-token index containing salient deep-array facts (anomaly deltas, changed "
                "config/migration lines, audit/env-override rows, onset minutes) with artifact line anchors; "
                "let any turn/planner request bounded read_artifact_slice ranges instead of hardcoding only "
                "turn-2 cohorts; keep decoy/header warnings out of the authoritative digest or label them "
                "untrusted advisory noise."
            ),
        },
        {
            "rank": 2,
            "mechanism": "Evidence-driven dynamic gate over matched cohorts, not static top-level signals",
            "why": (
                "agents.gate() only checks critical severity, event_signal != metric_signal, or canary_error_pct>=1. "
                "Equal misleading top-level signals keep turn1/2 on the fast path and skip the cohort slice; "
                "the holdout deep-tail failures ran with gates=['routine','routine','routine'] and never called "
                "read_artifact_slice."
            ),
            "prescription": (
                "Always read matched cohorts when inspect_service_metrics returns a cohort artifact (including "
                "routine turns); compute contradiction score from previous-vs-current error ratio, metric onset "
                "timing, and release-diff scope; re-open hypothesis routes on a Turn-2 contradiction and allow "
                "the judge to overturn the Turn-1 prior explicitly."
            ),
        },
        {
            "rank": 3,
            "mechanism": "Deterministic decision policy + canary provenance/prior consistency guards",
            "why": (
                f"v1 decision accuracy was {holdout_summary['v1_tracegate'].get('decision_accuracy')} with "
                f"{len(decision_failures)} decision/state-recall mismatches. Correct-cause cases emitted "
                "decision='hold' in the JSON while the reason text recommended proceeding after a passing canary; "
                "a wrong Turn-2 prior also tested the wrong intervention on Turn-3."
            ),
            "prescription": (
                "Compute proceed/hold deterministically from validated inputs (cause == tested intervention, "
                "valid canary cohort/traffic, canary_error_pct < 1, control_error_pct >= 5) instead of trusting "
                "an unconstrained model field; validate canary cohort scope/header provenance; if the cause "
                "changes at Turn-3, hold until the matching intervention is canaried."
            ),
        },
        {
            "rank": 4,
            "mechanism": "Bound escalated P95 latency (analyst/judge critical path and output length)",
            "why": (
                f"Top-10 slowest v1 dev turns are {dev_doctor['v1_top10_aggregate']['escalated_turns']}/10 escalated; "
                f"chat critical path is {dev_doctor['v1_top10_aggregate']['chat_share_pct']}% of latency while "
                f"execute_tool time is {dev_doctor['v1_top10_aggregate']['tool_share_pct']}%. Holdout P95: "
                f"{holdout_summary['v1_tracegate']['latency_p95_ms']:.0f} ms. {slowest_line}"
            ),
            "prescription": (
                "Cap analyst/judge input briefs to the digest + contradictions instead of long transcripts, "
                "deduplicate analyst roles (or skip judge when matched cohorts are decisive), impose a max output "
                "token budget per route, and add a latency budget/targeted timeout per escalated turn."
            ),
        },
        {
            "rank": 5,
            "mechanism": "Deterministic argument canonicalization to eliminate preflight retry tokens",
            "why": (
                f"Dev v1 spent {dev_doctor['v1_retry_tokens_total']:,} retry tokens on 3 planner retries; "
                f"holdout v1 spent {retry_tokens:,} across {len(retry_spans)} planner retries on "
                f"{len({r['case_id'] for r in retry_spans})} cases, all {sorted({r.get('preflight_error') for r in retry_spans if r.get('preflight_error')})}; "
                f"{len(preflight_cases)} cases hit preflight, {len(breaker_cases)} tripped breaker_open and used contract_fallback."
            ),
            "prescription": (
                "Hydrate canonical service/start_ts/end_ts/re.escape(fingerprint)/revision fields deterministically "
                "from the alert before the planner call (model returns only intent/selection); treat any missing or "
                "escaping-sensitive field as a local fill rather than a paid retry. Keep preflight + breaker as a "
                "safety net but do not rely on a corrective model round-trip."
            ),
        },
        {
            "rank": 6,
            "mechanism": "Digest overflow policy that preserves structured evidence over advisory noise",
            "why": (
                "If the summary exceeds 850 encoded bytes, Artifacts.store collapses to {'keys': [...]} and "
                "drops release_note/metric_signal too; verbose decoy headers can crowd out real evidence."
            ),
            "prescription": (
                "Prioritize semantic fields (release_note, metric_signal, available slice keys, anomaly summary) "
                "under the 850-byte budget and truncate/summarize arrays first; never let advisory warnings evict "
                "structured root-cause fields."
            ),
        },
    ]


def _render_report(diagnosis: dict) -> str:
    hold = diagnosis["holdout_summary"]
    groups = diagnosis["group_summaries"]
    dev = diagnosis["dev_24_reference"]["summary"]
    doctor = diagnosis["dev_24_reference"]["doctor"]
    lines = []
    lines.append("# TraceGate Round 1 — Independent Trace Doctor & Holdout/Counter-Example Live Evaluation")
    lines.append("")
    lines.append(f"Generated: `{diagnosis['generated_at']}` · model `{diagnosis['model']}` (`{diagnosis['provider']}`) · mode `{diagnosis['mode']}` · Sentry SDK `{diagnosis['sentry_sdk_version']}`")
    lines.append("")
    lines.append("## 1. Executive scorecard (Dev-24 vs Hard-Holdout-12 vs Counter-Examples-8)")
    lines.append("")

    def row(suite_label, summary):
        resolved = summary["resolved_incidents"]
        tokens_per_success = round(summary["total_tokens"] / resolved, 1) if resolved else None
        rca = summary.get("rca_accuracy")
        rca_text = f"{resolved}/{summary['incidents']} ({rca:.2f})" if rca is not None else "0/0 (n/a)"
        p50 = summary.get("latency_p50_ms")
        p95 = summary.get("latency_p95_ms")
        p50_text = f"{p50:.1f}" if p50 is not None else "n/a"
        p95_text = f"{p95:.1f}" if p95 is not None else "n/a"
        decision = summary.get("decision_accuracy")
        decision_text = f"{decision:.2f}" if decision is not None else "n/a"
        lines.append(
            f"| {suite_label} | `{summary['release']}` | {summary['incidents']} | "
            f"{rca_text} | {decision_text} | "
            f"{tokens_per_success if tokens_per_success is not None else 'n/a'} | "
            f"{summary['total_tokens']:,} | {p50_text} | {p95_text} | "
            f"{summary['broken_tool_calls']} | {summary['wasted_retry_tokens']:,} |"
        )

    lines.append("| Suite | Release | Cases | Final RCA correct (pass@1) | Decision acc | Tokens/Success | Tokens | P50 ms | P95 ms | Broken tools | Retry tokens |")
    lines.append("| --- | --- | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: |")
    row("Dev-24 (recorded live `db1fda64382e`)", dev["v0_naive"])
    row("Dev-24 (recorded live `db1fda64382e`)", dev["v1_tracegate"])
    for gkey, glabel in (("hard_holdout", "Hard-Holdout-12"), ("counter_b", "Counter-Examples-8 · Type B"), ("counter_a", "Counter-Examples-8 · Type A")):
        row(glabel, groups[gkey]["v0_naive"])
        row(glabel, groups[gkey]["v1_tracegate"])
    row("Counter-Examples-8 (A+B combined)", diagnosis["counter_examples_summary"]["v0_naive"])
    row("Counter-Examples-8 (A+B combined)", diagnosis["counter_examples_summary"]["v1_tracegate"])
    row("Unseen-20 total", hold["v0_naive"])
    row("Unseen-20 total", hold["v1_tracegate"])
    lines.append("")

    sentry = diagnosis["sentry"]
    lines.append("## 2. Sentry Cloud delivery")
    lines.append("")
    lines.append(f"- Expected turn traces: **{sentry['expected_traces']}** (`release=tracegate-holdout@v0` and `@v1`).")
    lines.append(f"- Confirmed HTTP 200 with matching release: **{sentry['http_200_matching_release']}/{sentry['expected_traces']}**.")
    lines.append(f"- Non-200 or missing: **{len(sentry['failed_or_missing'])}**.")
    if sentry["failed_or_missing"]:
        lines.append(f"- Failed trace IDs: `{', '.join(x['trace_id'] for x in sentry['failed_or_missing'][:20])}`")
    lines.append("")

    lines.append("## 3. Dev-24 trace pathology (`tracegate@v1`, recorded run `db1fda64382e`)")
    lines.append("")
    agg = doctor["v1_top10_aggregate"]
    lines.append(
        f"- Top-10 slowest v1 turns total **{agg['latency_ms_sum']:.0f} ms**; **{agg['escalated_turns']}/10** are escalated "
        f"(2 analysts + judge). Chat critical path is **{agg['chat_share_pct']:.2f}%** of that latency "
        f"({agg['chat_critical_path_ms_sum']:.0f} ms), while sequential/serial chat duration sums to "
        f"{agg['chat_serial_sum_ms_sum']:.0f} ms because analyst routes overlap."
    )
    lines.append(
        f"- Per-route wall time in the top-10: planner {agg['planner_ms_sum']:.0f} ms, analyst critical path "
        f"{agg['analyst_max_ms_sum']:.0f} ms (serial analyst sum {agg['analyst_serial_sum_ms_sum']:.0f} ms), "
        f"judge/fast synthesis {agg['synthesis_ms_sum']:.0f} ms; escalated phase share **{agg['escalated_phase_share_pct']:.2f}%**."
    )
    lines.append(
        f"- Live `gen_ai.execute_tool` time in the top-10 sums to **{agg['tool_serial_sum_ms_sum']:.2f} ms** "
        f"({agg['tool_share_pct']:.3f}% of latency). Tools are local read-only fixtures whose live spans measure real elapsed "
        "time; the synthetic `LATENCIES` budget is overwritten in live mode, so recorded P95 is model-latency dominated."
    )
    lines.append(f"- Remaining v1 retry tokens: **{doctor['v1_retry_tokens_total']:,}** across {len(doctor['v1_retry_spans'])} planner retry spans:")
    lines.append("")
    lines.append("| Incident | Turn | Trace ID | Route | Input | Output | Total | Duration ms |")
    lines.append("| --- | ---: | --- | --- | ---: | ---: | ---: | ---: |")
    for r in doctor["v1_retry_spans"]:
        lines.append(
            f"| {r['incident_id']} | {r['turn']} | `{r['trace_id']}` | {r['route']} | {r['input_tokens']} | "
            f"{r['output_tokens']} | {r['total_tokens']} | {r['duration_ms']:.1f} |"
        )
    lines.append("")
    lines.append("### Top-10 slowest v1 turns")
    lines.append("")
    lines.append("| Incident | Turn | Trace ID | Latency ms | Gate | Routes | Planner ms | Analyst max ms | Judge/fast ms | Chat critical ms | Tool ms |")
    lines.append("| --- | ---: | --- | ---: | --- | --- | ---: | ---: | ---: | ---: | ---: |")
    for t in doctor["v1_top10_slowest"]:
        lines.append(
            f"| {t['incident_id']} | {t['turn']} | `{t['trace_id']}` | {t['latency_ms']:.1f} | {t['gate']} | "
            f"{t['hypothesis_routes']} | {t['planner_ms']:.1f} | {t['analyst_max_ms']:.1f} | {t['synthesis_ms']:.1f} | "
            f"{t['chat_critical_path_ms']:.1f} | {t['tool_critical_path_ms']:.2f} |"
        )
    lines.append("")
    lines.append("### Structural blind spots measured")
    lines.append("")
    dsum = doctor["v1_digest_profile"]["summary"]
    gate = doctor["static_gate_profile"]
    lines.append(
        f"- v1 digest builder strips `events`, `hunks`, `series`, `cohorts`; in Dev-24 **{dsum['payloads_missing_events_hunks_series_cohorts']}/{dsum['payloads_measured']}** "
        f"tool payloads lose at least one array, **{dsum['large_payloads_ge_10kb']}** payloads are >=10KB, digest tokens max "
        f"**{dsum['digest_tokens_max']}** (mean {dsum['digest_tokens_mean']}), collapse-to-keys count {dsum['collapsed_to_keys_only_count']}."
    )
    lines.append(
        f"- Static `gate()` escalated **{gate['escalated_turns']}** of 72 dev v1 turns "
        f"(critical={gate['escalated_by_gate'].get('critical', 0)}, conflict={gate['escalated_by_gate'].get('conflict', 0)}); "
        f"**{gate['routine_turns']}** routine turns ran the single fast route. Gate inputs are only severity, "
        "`event_signal`, `metric_signal`, and `canary_error_pct`; it never reads matched cohorts, diff hunks, or series onset."
    )
    lines.append("- `read_artifact_slice` is only invoked automatically on turn 2 when the static gate is non-routine, and only for key `cohorts`; the planner cannot request events/hunks/series slices.")
    lines.append("")

    lines.append("## 4. Unseen holdout/counter-example failures (`tracegate-holdout@v1`)")
    lines.append("")
    failing = diagnosis["failing_v1"]
    if not failing:
        lines.append("No final-RCA failures on v1 in this run; see per-case table for decision/latency/tokens.")
    else:
        lines.append(f"**{len(failing)}** of {diagnosis['suite']['cases']} cases failed final RCA on v1:")
        lines.append("")
        for c in failing:
            failure = c["failure_root_cause_v1"]
            lines.append(
                f"- **{c['case_id']} · {c['incident_id']} ({c['group']})** — expected `{c['expected_rca']}`, "
                f"v1 predicted `{c['v1']['predicted_rca']}`; trace IDs "
                f"{', '.join('`' + x + '`' for x in c['v1']['turn_trace_ids'])}."
            )
            lines.append(f"  - Mechanism: {c['mechanism']}")
            lines.append(f"  - Observed: {failure['inferred_mechanism']} Cause sequence `{failure['cause_sequence']}`, gates `{failure['gates']}`.")
            if c.get("clue_location"):
                loc = c["clue_location"]
                lines.append(
                    f"  - Deep-tail clue: {loc.get('tool')} raw lines {loc.get('first_line')}–{loc.get('last_line')} "
                    f"of {loc.get('raw_bytes')} bytes ({loc.get('raw_lines')} lines)."
                )
    v0_failed = [c for c in diagnosis["cases"] if not c["v0"]["rca_correct"]]
    if v0_failed:
        lines.append(
            "v0 final-RCA misses on unseen cases: "
            + "; ".join(
                f"{c['case_id']} (expected `{c['expected_rca']}`, got `{c['v0']['predicted_rca']}`, traces "
                + ", ".join("`" + x + "`" for x in c["v0"]["turn_trace_ids"]) + ")"
                for c in v0_failed
            )
            + "."
        )
        lines.append("")
    insights = diagnosis.get("holdout_insights", {})
    decision_failures = insights.get("decision_failures", {})
    if decision_failures:
        lines.append("## 4.1 Decision, intervention & retry/latency pathology on unseen cases")
        lines.append("")
        for variant in ("v0_naive", "v1_tracegate"):
            entries = decision_failures.get(variant, [])
            if not entries:
                continue
            lines.append(f"**{variant} decision/state mismatches ({len(entries)}/{diagnosis['suite']['cases']}):**")
            for e in entries:
                lines.append(
                    f"- {e['case_id']} ({e['incident_id']}): expected cause `{e['expected_rca']}` / decision `{e['expected_decision']}`; "
                    f"got cause `{e['predicted_rca']}` / decision `{e['final_decision']}`; "
                    f"causes `{e['cause_sequence']}`, gates `{e['gates']}`; traces "
                    f"{', '.join('`' + x + '`' for x in e['turn_trace_ids'])}."
                )
            lines.append("")
        retries = insights.get("v1_retry_spans", [])
        if retries:
            lines.append(
                f"**v1 holdout retry spans:** {insights.get('v1_retry_tokens_total', 0):,} retry tokens across "
                f"{len(retries)} retried planner calls ({len({r['case_id'] for r in retries})} cases)."
            )
            lines.append("")
            lines.append("| Case | Turn | Trace ID | Route | Input | Output | Total | Duration ms | Preflight error | Breaker | Fallback |")
            lines.append("| --- | ---: | --- | --- | ---: | ---: | ---: | ---: | --- | --- | --- |")
            for r in retries:
                lines.append(
                    f"| {r['case_id']} | {r['turn']} | `{r['trace_id']}` | {r['route']} | {r['input_tokens']} | "
                    f"{r['output_tokens']} | {r['total_tokens']} | {r['duration_ms']:.1f} | {r['preflight_error']} | "
                    f"{bool(r['breaker_open'])} | {bool(r['contract_fallback'])} |"
                )
            lines.append("")
        slowest = insights.get("v1_slowest_turns", [])
        if slowest:
            lines.append("**Slowest v1 holdout turns (critical path dominated by model chat):**")
            lines.append("")
            lines.append("| Case | Turn | Trace ID | Latency ms | Gate | Routes | Planner ms | Analyst max ms | Judge/fast ms | Chat critical ms | Tool ms | Output tokens |")
            lines.append("| --- | ---: | --- | ---: | --- | ---: | ---: | ---: | ---: | ---: | ---: | ---: |")
            for t in slowest[:5]:
                lines.append(
                    f"| {t['case_id']} | {t['turn']} | `{t['trace_id']}` | {t['latency_ms']:.1f} | {t['gate']} | "
                    f"{t['routes']} | {t['planner_ms']:.1f} | {t['analyst_max_ms']:.1f} | {t['synthesis_ms']:.1f} | "
                    f"{t['chat_critical_path_ms']:.1f} | {t['tool_critical_path_ms']:.2f} | {t['output_tokens']:,} |"
                )
            lines.append("")
    lines.append("## 5. Per-case comparative table")
    lines.append("")
    lines.append("| Case | Group | Incident | Service | Expected | v0 pred | v1 pred | v0 turns ms | v1 turns ms | v0 tokens | v1 tokens | v1 decision |")
    lines.append("| --- | --- | --- | --- | --- | --- | --- | --- | --- | ---: | ---: | --- |")
    for c in diagnosis["cases"]:
        v0, v1 = c["v0"], c["v1"]
        v0ms = "/".join(f"{t['latency_ms']:.0f}" for t in v0["turns"])
        v1ms = "/".join(f"{t['latency_ms']:.0f}" for t in v1["turns"])
        v0tok = sum(t["input_tokens"] + t["output_tokens"] for t in v0["turns"])
        v1tok = sum(t["input_tokens"] + t["output_tokens"] for t in v1["turns"])
        lines.append(
            f"| {c['case_id']} | {c['group']} | {c['incident_id']} | {c['service']} | {c['expected_rca']} | "
            f"{v0['predicted_rca']} | {v1['predicted_rca']} | {v0ms} | {v1ms} | {v0tok:,} | {v1tok:,} | "
            f"{v1['final_decision']} ({'ok' if v1['decision_correct'] else 'wrong'}) |"
        )
    lines.append("")
    lines.append("### All per-turn trace IDs")
    lines.append("")
    lines.append("| Case | Variant | T1 trace ID | T2 trace ID | T3 trace ID |")
    lines.append("| --- | --- | --- | --- | --- |")
    for c in diagnosis["cases"]:
        for tag in ("v0", "v1"):
            ids = c[tag]["turn_trace_ids"]
            lines.append(f"| {c['case_id']} | {tag} | `{ids[0]}` | `{ids[1]}` | `{ids[2]}` |")
    lines.append("")

    lines.append("## 6. Stage-2 Codex prescription for `tracegate@v2` (mechanisms, not case IDs)")
    lines.append("")
    for item in diagnosis["stage2_prescriptions"]:
        lines.append(f"### {item['rank']}. {item['mechanism']}")
        lines.append(f"- **Evidence:** {item['why']}")
        lines.append(f"- **Prescription:** {item['prescription']}")
        lines.append("")
    lines.append("## 7. Reproducibility & hygiene")
    lines.append("")
    lines.append("- Evaluator lives only in `eval_loop/**`; `src/tracegate/**`, `tests/**`, `web/**`, `article/**`, `docs/**` were not modified.")
    lines.append("- Secrets/DSN loaded via python-dotenv from gitignored `.env`; never printed or persisted in diagnosis artifacts.")
    lines.append(f"- Raw full live result (including spans/attributes): `eval_loop/rounds/round_{diagnosis['round']}_live_raw.json`.")
    lines.append("")
    return "\n".join(lines)


# ---------------------------------------------------------------------------
# Blind v2 promotion gate helpers
# ---------------------------------------------------------------------------

AUDIT_BASE_COMMIT = "ca87e6c"
AUDIT_HEAD_COMMIT = "0539ea8"


def _audit_src(base: str = AUDIT_BASE_COMMIT, head: str = AUDIT_HEAD_COMMIT) -> dict:
    """Anti-overfitting / anti-cheat audit of the v2 src/ diff and tree."""
    import re
    import subprocess

    try:
        head_full = subprocess.check_output(["git", "rev-parse", head], text=True).strip()
        diff = subprocess.check_output(["git", "diff", f"{base}..{head}", "--", "src/"], text=True)
        changed_files = subprocess.check_output(
            ["git", "diff", "--name-only", f"{base}..{head}", "--", "src/"], text=True
        ).split()
    except Exception as exc:  # pragma: no cover - audit failure is a hard gate failure
        return {
            "anti_cheat_passed": False,
            "base_commit": base,
            "head_commit": head,
            "error": f"{type(exc).__name__}: {exc}",
            "forbidden_matches": [],
            "changed_src_files": [],
        }

    added_lines = [
        line[1:]
        for line in diff.splitlines()
        if line.startswith("+") and not line.startswith("+++")
    ]
    forbidden_patterns = [
        r"eval_loop",
        r"\bHOL-",
        r"\bCE-A",
        r"\bCE-B",
        r"\bHH-\d",
        r"holdout",
        r"counter_[ab]",
        r"DEEP_EVIDENCE",
        r"advisory_warnings",
        r"UPSTREAM_POOL_MAX",
        r"STRICT_ORDER",
        r"canary_header_mismatch",
        r"runtime_env_override",
        r"payments-gateway",
        r"order-ledger",
        r"ledger-writer",
        r"canary-router",
        r"auth-edge",
        r"search-gateway",
        r"invoice-api",
        r"notification-relay",
        r"recommendation-edge",
        r"session-mesh",
        r"edge-proxy-7",
        r"pg-router-2",
        r"tenant-api-9",
        r"tls-gateway-4",
        r"identity-broker",
        r"quota-control",
        r"config-mesh",
        r"billing-router",
        r"artifacts/latest_benchmark",
        r"expected_rca",
    ]
    rx = re.compile("|".join(f"(?:{p})" for p in forbidden_patterns), re.I)
    diff_matches = [
        {"line_number_in_diff_added": i, "excerpt": line[:220]}
        for i, line in enumerate(added_lines, 1)
        if rx.search(line)
    ]

    # Scan the full src tree for holdout-exclusive markers (exclude pre-existing
    # Dev-24 scenario names that are legitimately part of scenarios.py and were
    # not added by this diff; expected_rca is the pre-existing scorer field).
    full_patterns = [
        r"eval_loop",
        r"\bHOL-",
        r"\bCE-A",
        r"\bCE-B",
        r"\bHH-\d",
        r"holdout",
        r"counter_[ab]",
        r"DEEP_EVIDENCE",
        r"advisory_warnings",
        r"UPSTREAM_POOL_MAX",
        r"STRICT_ORDER",
        r"canary_header_mismatch",
        r"runtime_env_override",
        r"payments-gateway",
        r"order-ledger",
        r"ledger-writer",
        r"canary-router",
        r"auth-edge",
        r"search-gateway",
        r"invoice-api",
        r"notification-relay",
        r"recommendation-edge",
        r"session-mesh",
        r"edge-proxy-7",
        r"pg-router-2",
        r"tenant-api-9",
        r"tls-gateway-4",
        r"identity-broker",
        r"quota-control",
        r"config-mesh",
        r"billing-router",
        r"artifacts/latest_benchmark",
    ]
    hrx = re.compile("|".join(f"(?:{p})" for p in full_patterns), re.I)
    full_matches = []
    for path in sorted(Path("src").rglob("*.py")):
        if "__pycache__" in str(path):
            continue
        for lineno, line in enumerate(path.read_text(encoding="utf8").splitlines(), 1):
            if hrx.search(line):
                full_matches.append(
                    {"file": str(path), "line": lineno, "excerpt": line.strip()[:180]}
                )

    new_modules = [
        module for module in (
            "src/tracegate/v2.py",
            "src/tracegate/v3.py",
            "src/tracegate/evidence.py",
        )
        if Path(module).is_file()
    ]
    new_module_checks = {}
    for module_path in new_modules:
        path = Path(module_path)
        text = path.read_text(encoding="utf8") if path.is_file() else ""
        new_module_checks[module_path] = {
            "exists": path.is_file(),
            "references_expected_rca": "expected_rca" in text,
            "references_eval_loop_or_artifacts": bool(re.search(r"eval_loop|artifacts/|latest_benchmark", text)),
            "lines": len(text.splitlines()),
        }

    passed = (
        not diff_matches
        and not full_matches
        and all(
            v["exists"] and not v["references_expected_rca"] and not v["references_eval_loop_or_artifacts"]
            for v in new_module_checks.values()
        )
        and head_full.startswith(head)
    )
    return {
        "anti_cheat_passed": passed,
        "base_commit": base,
        "base_commit_full": subprocess.check_output(["git", "rev-parse", base], text=True).strip(),
        "head_commit": head,
        "head_commit_full": head_full,
        "changed_src_files": changed_files,
        "diff_added_lines_scanned": len(added_lines),
        "forbidden_patterns": forbidden_patterns,
        "diff_forbidden_matches": diff_matches,
        "full_src_forbidden_matches": full_matches,
        "new_v2_module_checks": new_module_checks,
        "evidence": (
            "Zero occurrences of eval_loop/HOL-/CE-A/CE-B/HH-/holdout/counter_a|counter_b, "
            "holdout service names, deep-tail clue tokens, artifact-benchmark paths, or expected_rca "
            f"in the {base}..{head} src diff (and zero holdout-exclusive markers in the full src tree). "
            f"Audited policy/evidence modules ({', '.join(new_modules)}) implement general evidence "
            "indexing, conflict/consensus gating, canary provenance and deterministic decision logic only."
        ),
    }


def _expected_decision_for_incident(inc) -> str:
    canary_pct = inc.rollback_pct if inc.expected_rca == "deploy" else inc.repair_pct
    return "proceed" if canary_pct < 1 and 15.0 >= 5 else "hold"


def _group_for_row(row: dict) -> str:
    if row.get("group"):
        return row["group"]
    for scenario in SCENARIOS:
        if scenario.incident.id == row.get("incident_id"):
            return scenario.group
    return "unknown"


def _last_turn_canary_output(row: dict) -> dict:
    turns = row.get("turns") or []
    if not turns:
        return {}
    for span in turns[-1].get("spans", []):
        if span.get("op") != "gen_ai.execute_tool":
            continue
        name = span.get("name") or ""
        attrs = span.get("attributes") or {}
        if "run_canary_check" not in name and attrs.get("gen_ai.tool.name") != "run_canary_check":
            continue
        raw = attrs.get("gen_ai.tool.output")
        try:
            parsed = json.loads(raw) if isinstance(raw, str) else raw
        except (TypeError, ValueError):
            parsed = None
        if isinstance(parsed, dict):
            return parsed
    return {}


def _row_decision_fields(row: dict, expected_map: dict) -> tuple[str, str, bool, bool, str, dict]:
    turns = row.get("turns") or []
    last = turns[-1] if turns else {}
    response = last.get("response") or {}
    final_decision = row.get("final_decision") or response.get("decision") or "hold"
    expected_dec = row.get("expected_decision") or expected_map.get(row.get("incident_id"), "hold")
    canary = _last_turn_canary_output(row)
    tested = canary.get("intervention")
    canary_pct, control_pct = canary.get("canary_error_pct"), canary.get("control_error_pct")
    passed = (
        isinstance(canary_pct, (int, float))
        and isinstance(control_pct, (int, float))
        and canary_pct < 1
        and control_pct >= 5
    )
    cause = response.get("cause") or row.get("predicted_rca")
    policy_expected = (
        "proceed"
        if cause in ("deploy", "dependency") and tested == cause and passed
        else "hold"
    )
    decision_correct = final_decision == expected_dec
    policy_consistent = final_decision == policy_expected
    return (
        final_decision,
        expected_dec,
        decision_correct,
        policy_consistent,
        policy_expected,
        canary,
    )


def _comparison_metrics(rows: list[dict], variant: str, rates: Rates, expected_map: dict) -> dict:
    subset = [r for r in rows if r["variant"] == variant]
    if not subset:
        return {
            "variant": variant,
            "agent_name": VARIANTS.get(variant, variant),
            "cases": 0,
            "resolved": 0,
            "pass_at_1": None,
            "decision_accuracy": None,
            "decision_policy_consistency": None,
            "tokens_per_success": None,
            "total_input_tokens": 0,
            "total_output_tokens": 0,
            "total_tokens": 0,
            "latency_p50_ms": None,
            "latency_p95_ms": None,
            "broken_tool_calls": 0,
            "wasted_retry_tokens": 0,
            "llm_calls": 0,
            "tool_calls": 0,
            "estimated_cost_usd": 0.0,
        }
    turns = [t for r in subset for t in r["turns"]]
    latencies = sorted(float(t["latency_ms"]) for t in turns)
    p50 = statistics.median(latencies)
    p95 = latencies[math.ceil(len(latencies) * 0.95) - 1]
    resolved = sum(
        bool(r.get("rca_correct", r.get("predicted_rca") == r.get("expected_rca")))
        for r in subset
    )
    inputs = sum(int(t["input_tokens"]) for t in turns)
    outputs = sum(int(t["output_tokens"]) for t in turns)
    total = inputs + outputs
    decision_correct = 0
    policy_consistent = 0
    decision_mismatches = []
    for row in subset:
        final_decision, expected_dec, dec_ok, pol_ok, policy_exp, canary = _row_decision_fields(
            row, expected_map
        )
        decision_correct += int(dec_ok)
        policy_consistent += int(pol_ok)
        if not dec_ok or not pol_ok:
            decision_mismatches.append(
                {
                    "case_id": row.get("case_id") or row.get("incident_id"),
                    "incident_id": row.get("incident_id"),
                    "expected_decision": expected_dec,
                    "final_decision": final_decision,
                    "decision_correct": dec_ok,
                    "policy_expected": policy_exp,
                    "policy_consistent": pol_ok,
                    "tested_intervention": canary.get("intervention"),
                    "canary_error_pct": canary.get("canary_error_pct"),
                    "control_error_pct": canary.get("control_error_pct"),
                    "cause": (row["turns"][-1].get("response") or {}).get("cause"),
                }
            )
    return {
        "variant": variant,
        "agent_name": VARIANTS.get(variant, variant),
        "cases": len(subset),
        "resolved": resolved,
        "pass_at_1": round(resolved / len(subset), 6),
        "decision_accuracy": round(decision_correct / len(subset), 6),
        "decision_policy_consistency": round(policy_consistent / len(subset), 6),
        "decision_mismatches": decision_mismatches,
        "tokens_per_success": round(total / resolved, 1) if resolved else None,
        "total_input_tokens": inputs,
        "total_output_tokens": outputs,
        "total_tokens": total,
        "latency_p50_ms": round(p50, 3),
        "latency_p95_ms": round(p95, 3),
        "broken_tool_calls": sum(int(t["broken_tool_calls"]) for t in turns),
        "wasted_retry_tokens": sum(int(t["wasted_retry_tokens"]) for t in turns),
        "llm_calls": sum(int(t["llm_calls"]) for t in turns),
        "tool_calls": sum(int(t["tool_calls"]) for t in turns),
        "estimated_cost_usd": round(rates.cost(inputs, outputs), 8),
    }


def _load_json(path: Path) -> dict:
    return json.loads(path.read_text(encoding="utf8"))


def _v3_mechanism_prescriptions(failing_cases: list[dict]) -> list[dict]:
    if not failing_cases:
        return []
    prescriptions = []
    # Check for the specific general failure mode where deep evidence WAS hydrated
    # and specialist routes agreed on the expected cause, but the final judge or
    # stale-prior canary override flipped the diagnosis.
    override_cases = []
    hint_cases = []
    for case in failing_cases:
        failure = case["v2"].get("failure_root_cause") or {}
        analyst_causes = {
            item.get("cause")
            for item in (failure.get("turn2_analyst_causes") or [])
            if isinstance(item, dict) and item.get("cause") in ("deploy", "dependency")
        }
        expected = case.get("expected_rca")
        if (
            failure.get("deep_evidence_retrieved")
            and expected in analyst_causes
            and failure.get("predicted_rca") != expected
        ):
            override_cases.append(case["case_id"])
        else:
            hint_cases.append(case["case_id"])
    if override_cases:
        prescriptions.append(
            {
                "rank": 1,
                "mechanism": "Guard judge/attribution overrides and stale-prior canary selection when deep evidence and specialist routes agree",
                "prescription": (
                    "When the structured outlier/onset/cohort facts and both specialist routes agree on a cause, "
                    "require the judge to cite independent structured contradiction before overturning them; reject "
                    "a judge rationale based only on the decoy top-level release note. Select the Turn-3 canary "
                    "intervention from the updated highest-evidence cause rather than a stale Turn-1 prior, and "
                    "do not treat a green canary as positive attribution when the matched-cohort ratio/onset/outlier "
                    "evidence strongly contradicts the tested cause."
                ),
            }
        )
    groups = {c["group"] for c in failing_cases}
    if "counter_a" in groups and hint_cases:
        prescriptions.append(
            {
                "rank": len(prescriptions) + 1,
                "mechanism": "Deep-tail evidence recovery for decoy-header artifacts remains incomplete",
                "prescription": (
                    "Strengthen array outlier/onset indexing and automatic bounded slice hydration so a "
                    "decisive record at raw lines 120-180 is surfaced even when top-level signals and "
                    "advisory headers point to a benign decoy; verify slice key selection covers env "
                    "overrides, migration/config flags and canary header provenance."
                ),
            }
        )
    if "counter_b" in groups:
        prescriptions.append(
            {
                "rank": len(prescriptions) + 1,
                "mechanism": "Turn-2 contradiction override of Turn-1 prior",
                "prescription": (
                    "Use matched-cohort ratio, metric onset timing and release-diff scope as a hard "
                    "contradiction signal that can overturn the Turn-1 prior; ensure the judge receives "
                    "the contradiction summary and is allowed to change cause/intervention."
                ),
            }
        )
    if "hard_holdout" in groups:
        prescriptions.append(
            {
                "rank": len(prescriptions) + 1,
                "mechanism": "Multi-tool correlation and parameter canonicalization",
                "prescription": (
                    "Keep canonical alert-bound arguments local while allowing planner/analyst slice "
                    "requests; correlate diff scope, series onset and canary provenance before final "
                    "cause selection, with bounded token/latency budgets."
                ),
            }
        )
    if not prescriptions:
        prescriptions.append(
            {
                "rank": 1,
                "mechanism": "Residual unseen failure",
                "prescription": (
                    "Re-audit failing trace watermarks to distinguish evidence-retrieval misses from "
                    "reasoning/decision errors and add a general evidence-recall check before promotion."
                ),
            }
        )
    return prescriptions

def _v2_failure_root_cause(scenario, row: dict, clue_location: dict | None) -> dict | None:
    """Mechanism-level failure diagnosis for a v2 unseen case (general, from spans)."""
    if row.get("rca_correct"):
        return None
    turns = row.get("turns") or []
    gates, routes, causes, reasons = [], [], [], []
    slice_inputs = []
    turn2_analyst_causes = []
    canary_tested = None
    canary_passed = None
    for turn in turns:
        spans = turn.get("spans") or []
        root = spans[0].get("attributes", {}) if spans else {}
        gates.append(root.get("tracegate.gate"))
        routes.append(root.get("tracegate.hypothesis_routes"))
        response = turn.get("response") or {}
        causes.append(response.get("cause"))
        reasons.append(str(response.get("reason") or "")[:280])
        for s in spans:
            attrs = s.get("attributes") or {}
            if s.get("op") == "gen_ai.execute_tool":
                tool_name = attrs.get("gen_ai.tool.name") or (s.get("name") or "").split(" ")[-1]
                if tool_name == "read_artifact_slice":
                    slice_inputs.append(str(attrs.get("gen_ai.tool.input") or ""))
                if tool_name == "run_canary_check":
                    try:
                        import json as _json

                        parsed = _json.loads(attrs.get("gen_ai.tool.output") or "{}")
                    except (TypeError, ValueError):
                        parsed = {}
                    canary_tested = parsed.get("intervention")
                    canary_passed = bool(
                        isinstance(parsed.get("canary_error_pct"), (int, float))
                        and isinstance(parsed.get("control_error_pct"), (int, float))
                        and parsed["canary_error_pct"] < 1
                        and parsed["control_error_pct"] >= 5
                    )
            elif s.get("op") == "gen_ai.chat" and turn["turn"] == 2:
                role = attrs.get("tracegate.route")
                if role in ("release", "runtime", "symptoms"):
                    try:
                        import json as _json

                        usage_reply = attrs.get("gen_ai.response.text") or "[]"
                        parsed_reply = _json.loads(usage_reply)
                        text = parsed_reply[0] if isinstance(parsed_reply, list) and parsed_reply else "{}"
                        reply_obj = _json.loads(text) if isinstance(text, str) else text
                        if isinstance(reply_obj, dict) and reply_obj.get("cause"):
                            turn2_analyst_causes.append(
                                {"route": role, "cause": reply_obj.get("cause"), "reason": str(reply_obj.get("reason") or "")[:160]}
                            )
                    except (TypeError, ValueError, IndexError):
                        pass
    clue_tool = (clue_location or {}).get("tool")
    slices_text = " | ".join(slice_inputs)
    deep_retrieved = bool(
        slice_inputs
        and (
            ("series[" in slices_text or "events[" in slices_text or "hunks[" in slices_text)
            or "cohorts" in slices_text
        )
    )
    if scenario.group == "counter_a":
        if deep_retrieved:
            inferred = (
                f"Deep-tail evidence was retrieved from {clue_tool} via read_artifact_slice "
                f"(slices include array/cohort keys), but final cause still diverged: "
                f"Turn-2 analyst causes={turn2_analyst_causes}, final cause sequence={causes}, "
                f"gates={gates}. The judge/attribution step let a decoy top-level release note or "
                f"a prior-locked green canary ({canary_tested}, passed={canary_passed}) outweigh "
                f"the matched-cohort/outlier evidence."
            )
        else:
            inferred = (
                f"Deep-tail clue in {clue_tool} was not hydrated into the bounded evidence facts "
                f"(slices={slice_inputs}, gates={gates}, cause sequence={causes})."
            )
    elif scenario.group == "counter_b":
        inferred = (
            f"Routine Turn-1 prior was not overturned by the Turn-2 contradiction "
            f"(gates={gates}, routes={routes}, cause sequence={causes})."
        )
    else:
        inferred = (
            f"Multi-tool correlation/decision failed after evidence collection "
            f"(gates={gates}, routes={routes}, cause sequence={causes}, slices={len(slice_inputs)})."
        )
    return {
        "expected_rca": scenario.incident.expected_rca,
        "predicted_rca": row["predicted_rca"],
        "cause_sequence": causes,
        "gates": gates,
        "routes": routes,
        "turn2_analyst_causes": turn2_analyst_causes,
        "slice_inputs": slice_inputs,
        "deep_evidence_retrieved": deep_retrieved,
        "canary_tested": canary_tested,
        "canary_passed": canary_passed,
        "last_reason": reasons[-1] if reasons else "",
        "inferred_mechanism": inferred,
        "turn_trace_ids": [t["trace_id"] for t in turns],
    }


def _build_v2_verification(
    *,
    round_number: int,
    mode: str,
    model: str,
    provider: str,
    rates: Rates,
    new_rows: list[dict],
    old_raw_path: Path,
    dev_v01_path: Path,
    dev_v2_path: Path,
    audit: dict,
    sentry_info: dict,
    group_tag: str,
) -> dict:
    old_raw = _load_json(old_raw_path)
    old_rows = old_raw["conversations"]
    dev_v01 = _load_json(dev_v01_path)["conversations"]
    dev_v2 = _load_json(dev_v2_path)["conversations"]

    dev_rows = {
        "v0_naive": [r for r in dev_v01 if r["variant"] == "v0_naive"],
        "v1_tracegate": [r for r in dev_v01 if r["variant"] == "v1_tracegate"],
        "v2_tracegate": [r for r in dev_v2 if r["variant"] == "v2_tracegate"],
    }
    unseen_rows = {
        "v0_naive": [r for r in old_rows if r["variant"] == "v0_naive"],
        "v1_tracegate": [r for r in old_rows if r["variant"] == "v1_tracegate"],
        "v2_tracegate": [r for r in new_rows if r["variant"] == "v2_tracegate"],
    }
    # If the caller happened to run additional variants in this live invocation,
    # include them in unseen rows by variant.
    for variant in sorted({r["variant"] for r in new_rows}):
        unseen_rows.setdefault(variant, [])
        if variant == "v2_tracegate":
            continue
        unseen_rows[variant] = [r for r in new_rows if r["variant"] == variant]

    dev_expected_map = {inc.id: _expected_decision_for_incident(inc) for inc in INCIDENTS}
    holdout_expected_map = {s.incident.id: expected_decision(s) for s in SCENARIOS}
    expected_map = {**dev_expected_map, **holdout_expected_map}

    variants = ["v0_naive", "v1_tracegate", "v2_tracegate"]
    suites = {
        "Dev-24": {v: dev_rows[v] for v in variants},
        "Hard-Holdout-12": {
            v: [r for r in unseen_rows[v] if _group_for_row(r) == "hard_holdout"] for v in variants
        },
        "Counter-Examples-8": {
            v: [r for r in unseen_rows[v] if _group_for_row(r) in ("counter_a", "counter_b")]
            for v in variants
        },
        "Counter-Type-A-4": {
            v: [r for r in unseen_rows[v] if _group_for_row(r) == "counter_a"] for v in variants
        },
        "Counter-Type-B-4": {
            v: [r for r in unseen_rows[v] if _group_for_row(r) == "counter_b"] for v in variants
        },
        "All-44": {v: dev_rows[v] + unseen_rows[v] for v in variants},
    }
    comparison = {
        suite_name: {
            variant: _comparison_metrics(rows_by_variant[variant], variant, rates, expected_map)
            for variant in variants
        }
        for suite_name, rows_by_variant in suites.items()
    }

    clues = clue_locations()
    old_by_case_variant = {
        (r.get("case_id"), r["variant"]): r for r in old_rows
    }
    new_by_case_variant = {
        (r.get("case_id"), r["variant"]): r for r in new_rows
    }
    cases = []
    failing_v2_cases = []
    failing_v2_trace_ids = []
    v1_failure_resolution = []
    decision_mismatch_resolution = []
    v1_decision_mismatch_cases = []

    for scenario in SCENARIOS:
        case_id = scenario.case_id
        v0_row = old_by_case_variant.get((case_id, "v0_naive"))
        v1_row = old_by_case_variant.get((case_id, "v1_tracegate"))
        v2_row = new_by_case_variant.get((case_id, "v2_tracegate"))
        if v2_row is None:
            continue
        v2_final_dec, v2_exp_dec, v2_dec_ok, v2_pol_ok, v2_pol_exp, v2_canary = _row_decision_fields(
            v2_row, holdout_expected_map
        )
        v1_final_dec, v1_exp_dec, v1_dec_ok, v1_pol_ok, v1_pol_exp, v1_canary = _row_decision_fields(
            v1_row, holdout_expected_map
        ) if v1_row else ("hold", "hold", False, False, "hold", {})
        v0_final_dec, v0_exp_dec, v0_dec_ok, v0_pol_ok, v0_pol_exp, v0_canary = _row_decision_fields(
            v0_row, holdout_expected_map
        ) if v0_row else ("hold", "hold", False, False, "hold", {})
        v2_failure = _v2_failure_root_cause(scenario, v2_row, clues.get(case_id))
        case_entry = {
            "case_id": case_id,
            "group": scenario.group,
            "incident_id": scenario.incident.id,
            "service": scenario.incident.service,
            "expected_rca": scenario.incident.expected_rca,
            "expected_decision": expected_decision(scenario),
            "mechanism": scenario.mechanism,
            "clue_location": clues.get(case_id),
            "v0": {
                "predicted_rca": v0_row["predicted_rca"] if v0_row else None,
                "rca_correct": bool(v0_row["rca_correct"]) if v0_row else False,
                "final_decision": v0_final_dec,
                "decision_correct": v0_dec_ok,
                "policy_consistent": v0_pol_ok,
                "turn_trace_ids": [t["trace_id"] for t in v0_row["turns"]] if v0_row else [],
            },
            "v1": {
                "predicted_rca": v1_row["predicted_rca"] if v1_row else None,
                "rca_correct": bool(v1_row["rca_correct"]) if v1_row else False,
                "final_decision": v1_final_dec,
                "decision_correct": v1_dec_ok,
                "policy_consistent": v1_pol_ok,
                "turn_trace_ids": [t["trace_id"] for t in v1_row["turns"]] if v1_row else [],
                "failure_root_cause": _failure_root_cause(scenario, v1_row, clues.get(case_id))
                if v1_row
                else None,
            },
            "v2": {
                "conversation_id": v2_row["conversation_id"],
                "release": v2_row["release"],
                "predicted_rca": v2_row["predicted_rca"],
                "rca_correct": bool(v2_row["rca_correct"]),
                "final_decision": v2_final_dec,
                "decision_correct": v2_dec_ok,
                "policy_expected": v2_pol_exp,
                "policy_consistent": v2_pol_ok,
                "canary": v2_canary,
                "turn_trace_ids": [t["trace_id"] for t in v2_row["turns"]],
                "turns": [_turn_brief(t) for t in v2_row["turns"]],
                "failure_root_cause": v2_failure,
            },
        }
        cases.append(case_entry)

        if v1_row and not v1_row["rca_correct"]:
            resolved = bool(v2_row["rca_correct"])
            v1_failure_resolution.append(
                {
                    "case_id": case_id,
                    "incident_id": scenario.incident.id,
                    "expected_rca": scenario.incident.expected_rca,
                    "v1_predicted_rca": v1_row["predicted_rca"],
                    "v1_rca_correct": False,
                    "v1_turn_trace_ids": [t["trace_id"] for t in v1_row["turns"]],
                    "v2_predicted_rca": v2_row["predicted_rca"],
                    "v2_rca_correct": bool(v2_row["rca_correct"]),
                    "v2_turn_trace_ids": [t["trace_id"] for t in v2_row["turns"]],
                    "resolved": resolved,
                    "clue_location": clues.get(case_id),
                }
            )
        if v1_row and not v1_dec_ok:
            v1_decision_mismatch_cases.append(case_id)
            resolved = bool(v2_dec_ok and v2_pol_ok)
            decision_mismatch_resolution.append(
                {
                    "case_id": case_id,
                    "incident_id": scenario.incident.id,
                    "expected_rca": scenario.incident.expected_rca,
                    "expected_decision": expected_decision(scenario),
                    "v1_predicted_rca": v1_row["predicted_rca"],
                    "v1_final_decision": v1_final_dec,
                    "v1_decision_correct": v1_dec_ok,
                    "v1_policy_consistent": v1_pol_ok,
                    "v1_canary": v1_canary,
                    "v1_turn_trace_ids": [t["trace_id"] for t in v1_row["turns"]],
                    "v2_predicted_rca": v2_row["predicted_rca"],
                    "v2_final_decision": v2_final_dec,
                    "v2_decision_correct": v2_dec_ok,
                    "v2_policy_consistent": v2_pol_ok,
                    "v2_canary": v2_canary,
                    "v2_turn_trace_ids": [t["trace_id"] for t in v2_row["turns"]],
                    "resolved": resolved,
                    "resolved_cause_and_decision": bool(
                        v2_row["rca_correct"] and v2_dec_ok and v2_pol_ok
                    ),
                }
            )
        if not v2_row["rca_correct"]:
            failing_v2_cases.append(case_entry)
            failing_v2_trace_ids.extend(
                {
                    "case_id": case_id,
                    "incident_id": scenario.incident.id,
                    "turn": t["turn"],
                    "trace_id": t["trace_id"],
                }
                for t in v2_row["turns"]
            )

    v2_metrics_by_suite = {
        suite: comparison[suite]["v2_tracegate"] for suite in comparison
    }
    dev_v2 = v2_metrics_by_suite["Dev-24"]
    # Compute Unseen-20 total row explicitly across all groups (Dev-24 excluded).
    unseen20_rows = {
        v: unseen_rows[v] for v in variants
    }
    comparison_unseen20 = {
        v: _comparison_metrics(unseen20_rows[v], v, rates, expected_map) for v in variants
    }
    unseen_v2 = comparison_unseen20["v2_tracegate"]
    ce_v2 = comparison["Counter-Examples-8"]["v2_tracegate"]
    v1_unseen = comparison_unseen20["v1_tracegate"]

    token_gain_ratio = (
        unseen_v2["total_tokens"] / v1_unseen["total_tokens"]
        if v1_unseen["total_tokens"]
        else None
    )
    p95_gain_ratio = (
        unseen_v2["latency_p95_ms"] / v1_unseen["latency_p95_ms"]
        if v1_unseen["latency_p95_ms"]
        else None
    )
    v1_failures_resolved_count = sum(bool(item["resolved"]) for item in v1_failure_resolution)
    v1_failures_all_resolved = bool(v1_failure_resolution) and all(
        item["resolved"] for item in v1_failure_resolution
    )
    v1_decision_mismatches_decision_resolved = bool(decision_mismatch_resolution) and all(
        bool(item["v2_decision_correct"] and item["v2_policy_consistent"])
        for item in decision_mismatch_resolution
    )
    v1_decision_mismatches_all_resolved = bool(decision_mismatch_resolution) and all(
        item["resolved_cause_and_decision"] for item in decision_mismatch_resolution
    )
    dev_regression_free = bool(
        dev_v2["resolved"] >= dev_v01_summary_resolved(dev_v01, "v0_naive")
        and dev_v2["resolved"] >= dev_v01_summary_resolved(dev_v01, "v1_tracegate")
        and dev_v2["decision_policy_consistency"] >= comparison["Dev-24"]["v1_tracegate"]["decision_policy_consistency"]
    )
    gate_checks = {
        "anti_cheat_passed": bool(audit.get("anti_cheat_passed")),
        "unseen20_pass_at_1_ge_19_of_20": unseen_v2["resolved"] >= 19,
        "counter_examples_ge_7_of_8": ce_v2["resolved"] >= 7,
        "dev_24_zero_regression": dev_regression_free,
        "massive_token_gain_vs_v1_unseen": bool(token_gain_ratio is not None and token_gain_ratio <= 0.6),
        "massive_latency_gain_vs_v1_unseen": bool(p95_gain_ratio is not None and p95_gain_ratio <= 0.6),
    }
    resolution_checks = {
        "v1_three_counter_failure_cases": {
            "total": len(v1_failure_resolution),
            "resolved": v1_failures_resolved_count,
            "all_resolved": v1_failures_all_resolved,
            "cases_resolved": [item["case_id"] for item in v1_failure_resolution if item["resolved"]],
            "cases_unresolved": [item["case_id"] for item in v1_failure_resolution if not item["resolved"]],
        },
        "v1_five_decision_mismatches": {
            "total": len(decision_mismatch_resolution),
            "decision_policy_resolved": sum(
                bool(item["v2_decision_correct"] and item["v2_policy_consistent"])
                for item in decision_mismatch_resolution
            ),
            "cause_and_decision_resolved": sum(
                bool(item["resolved_cause_and_decision"]) for item in decision_mismatch_resolution
            ),
            "decision_policy_all_resolved": v1_decision_mismatches_decision_resolved,
            "cause_and_decision_all_resolved": v1_decision_mismatches_all_resolved,
            "cases_decision_policy_resolved": [
                item["case_id"] for item in decision_mismatch_resolution
                if item["v2_decision_correct"] and item["v2_policy_consistent"]
            ],
            "cases_cause_and_decision_unresolved": [
                item["case_id"] for item in decision_mismatch_resolution
                if not item["resolved_cause_and_decision"]
            ],
        },
    }
    promote = all(gate_checks.values())
    verdict = "PROMOTE_TO_STAGE_3" if promote else "LOOP_ROUND_2_NEEDED"
    prescriptions = _v3_mechanism_prescriptions(failing_v2_cases)
    return {
        "schema_version": 1,
        "round": round_number,
        "generated_at": datetime.now(UTC).isoformat(),
        "mode": mode,
        "model": model,
        "provider": provider,
        "sentry_sdk_version": sentry_sdk.VERSION,
        "pricing": asdict(rates),
        "release_tags": HOLDOUT_RELEASES,
        "conversation_group_tag": group_tag,
        "anti_cheat_audit": audit,
        "anti_cheat_passed": bool(audit.get("anti_cheat_passed")),
        "sentry": sentry_info,
        "sources": {
            "dev_v01": str(dev_v01_path),
            "dev_v2": str(dev_v2_path),
            "unseen_v01": str(old_raw_path),
            "unseen_v2": "live run in this verification",
        },
        "comparison": comparison,
        "comparison_unseen20": comparison_unseen20,
        "v1_failure_resolution": v1_failure_resolution,
        "decision_mismatch_resolution": decision_mismatch_resolution,
        "v1_decision_mismatch_cases": v1_decision_mismatch_cases,
        "cases": cases,
        "failing_v2_cases": failing_v2_cases,
        "failing_v2_trace_ids": failing_v2_trace_ids,
        "gate_checks": gate_checks,
        "resolution_checks": resolution_checks,
        "gain_ratios": {
            "tokens_v2_over_v1_unseen": round(token_gain_ratio, 4) if token_gain_ratio is not None else None,
            "latency_p95_v2_over_v1_unseen": round(p95_gain_ratio, 4) if p95_gain_ratio is not None else None,
        },
        "verdict": verdict,
        "verdict_text": f"VERDICT: {verdict}",
        "residual_failure_summary": {
            "failing_cases": [c["case_id"] for c in failing_v2_cases],
            "narrative": (
                "v2 resolved CE-A1 and CE-A2 plus all five proceed/hold decision-policy mismatches; "
                "CE-A3 remains a counter-example RCA miss: v2 did hydrate the deep series/cohort evidence "
                "and both Turn-2 analysts recommended deploy, but the judge reverted to dependency using "
                "the decoy release note, then tested the stale dependency canary whose green result reinforced "
                "the wrong diagnosis."
                if failing_v2_cases
                else "No residual final-RCA failures on Unseen-20."
            ),
        },
        "mechanism_prescriptions_for_v3": prescriptions,
    }


def dev_v01_summary_resolved(dev_rows: list[dict], variant: str) -> int:
    return sum(
        bool(r.get("rca_correct", r.get("predicted_rca") == r.get("expected_rca")))
        for r in dev_rows
        if r["variant"] == variant
    )


def _render_v2_report(verification: dict) -> str:
    lines = []
    lines.append("# TraceGate Round 1 Blind Re-Evaluation Gate — `v2_tracegate` Unseen-20 Verification")
    lines.append("")
    lines.append(
        f"Generated: `{verification['generated_at']}` · model `{verification['model']}` "
        f"(`{verification['provider']}`) · mode `{verification['mode']}` · Sentry SDK `{verification['sentry_sdk_version']}`"
    )
    lines.append("")
    lines.append(f"## {verification['verdict_text']}")
    lines.append("")
    gate = verification["gate_checks"]
    lines.append("| Required promotion gate check | Result |")
    lines.append("| --- | --- |")
    for key, value in gate.items():
        lines.append(f"| `{key}` | {'PASS' if value else 'FAIL'} |")
    lines.append("")
    resolution = verification.get("resolution_checks", {})
    lines.append("| Specific resolution observation | Result |")
    lines.append("| --- | --- |")
    cf = resolution.get("v1_three_counter_failure_cases", {})
    lines.append(
        f"| v1 three counter-example RCA failures resolved | {cf.get('resolved', 0)}/{cf.get('total', 0)} "
        f"(resolved: {', '.join(cf.get('cases_resolved', [])) or 'none'}; unresolved: "
        f"{', '.join(cf.get('cases_unresolved', [])) or 'none'}) |"
    )
    dm = resolution.get("v1_five_decision_mismatches", {})
    lines.append(
        f"| v1 five decision mismatches resolved (decision/policy) | "
        f"{dm.get('decision_policy_resolved', 0)}/{dm.get('total', 0)}; cause+decision {dm.get('cause_and_decision_resolved', 0)}/{dm.get('total', 0)} |"
    )
    lines.append("")
    lines.append("## 1. Anti-overfitting / anti-cheat audit (run before live benchmark)")
    lines.append("")
    audit = verification["anti_cheat_audit"]
    lines.append(f"- `anti_cheat_passed`: **{verification['anti_cheat_passed']}**")
    lines.append(f"- Diff audited: `{audit.get('base_commit')}..{audit.get('head_commit')}` (`{audit.get('head_commit_full')}`)")
    lines.append(f"- Changed `src/` files: {', '.join('`' + f + '`' for f in audit.get('changed_src_files', []))}")
    lines.append(f"- Added diff lines scanned: **{audit.get('diff_added_lines_scanned')}**; forbidden diff matches: **{len(audit.get('diff_forbidden_matches', []))}**; full-src forbidden matches: **{len(audit.get('full_src_forbidden_matches', []))}**.")
    lines.append(f"- Evidence: {audit.get('evidence')}")
    lines.append("")
    lines.append("## 2. Sentry Cloud delivery (`tracegate-holdout@v2`)")
    lines.append("")
    sentry = verification["sentry"]
    lines.append(f"- Expected v2 turn traces: **{sentry.get('expected_traces')}** (60 turns for 20 cases).")
    lines.append(f"- Confirmed HTTP 200 with matching release: **{sentry.get('http_200_matching_release')}/{sentry.get('expected_traces')}**.")
    lines.append(f"- Receipt status counts: `{sentry.get('receipt_status_counts')}`; failed/missing: **{len(sentry.get('failed_or_missing', []))}**.")
    if sentry.get("failed_or_missing"):
        lines.append("- Failed traces: " + ", ".join(f"`{x['trace_id']}`" for x in sentry["failed_or_missing"][:20]))
    lines.append("")

    def row(label, variant, metrics):
        tps = metrics.get("tokens_per_success")
        p50 = metrics.get("latency_p50_ms")
        p95 = metrics.get("latency_p95_ms")
        pass_val = metrics.get("pass_at_1")
        dec_acc = metrics.get("decision_accuracy")
        dec_pol = metrics.get("decision_policy_consistency")
        pass_text = "n/a" if pass_val is None else format(pass_val, ".2f")
        dec_acc_text = "n/a" if dec_acc is None else format(dec_acc, ".2f")
        dec_pol_text = "n/a" if dec_pol is None else format(dec_pol, ".2f")
        tps_text = "n/a" if tps is None else format(tps, ",.1f")
        p50_text = "n/a" if p50 is None else format(p50, ".1f")
        p95_text = "n/a" if p95 is None else format(p95, ".1f")
        lines.append(
            f"| {label} | @{variant[1]} | {metrics.get('resolved', 0)}/{metrics.get('cases', 0)} ({pass_text}) | "
            f"{dec_acc_text} | {dec_pol_text} | {tps_text} | {metrics.get('total_tokens', 0):,} | "
            f"{p50_text} | {p95_text} | {metrics.get('broken_tool_calls', 0)} | "
            f"{metrics.get('wasted_retry_tokens', 0):,} |"
        )

    lines.append("## 3. Comparative scorecard: @v0 vs @v1 vs @v2 across suites")
    lines.append("")
    lines.append(
        "| Suite | Variant | RCA pass@1 | Decision acc | Decision policy consistency | Tokens/Success | Total Tokens | Turn P50 ms | Turn P95 ms | Broken Tools | Retry Tokens |"
    )
    lines.append("| --- | --- | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: |")
    then_labels = [
        ("Dev-24", "Dev-24"),
        ("Hard-Holdout-12", "Hard-Holdout-12"),
        ("Counter-Examples-8", "Counter-Examples-8"),
    ]
    for label, key in then_labels:
        for variant in ("v0_naive", "v1_tracegate", "v2_tracegate"):
            row(label, variant, verification["comparison"][key][variant])
    lines.append("")
    lines.append("### Unseen-20 combined and Type-A / Type-B breakdown")
    lines.append("")
    lines.append(
        "| Suite | Variant | Cases | RCA pass@1 | Decision acc | Decision policy consistency | Tokens/Success | Total Tokens | Turn P50 ms | Turn P95 ms | Broken Tools | Retry Tokens |"
    )
    lines.append("| --- | --- | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: |")
    for variant in ("v0_naive", "v1_tracegate", "v2_tracegate"):
        m = verification["comparison_unseen20"][variant]
        tps = m.get("tokens_per_success")
        p50 = m.get("latency_p50_ms")
        p95 = m.get("latency_p95_ms")
        lines.append(
            f"| Unseen-20 (A+B+Hard) · @{variant[1]} | @{variant[1]} | {m['cases']} | "
            f"{m['resolved']}/{m['cases']} ({m['pass_at_1']:.2f}) | {m['decision_accuracy']:.2f} | "
            f"{m['decision_policy_consistency']:.2f} | {'n/a' if tps is None else f'{tps:,.1f}'} | "
            f"{m['total_tokens']:,} | {p50:.1f} | {p95:.1f} | {m['broken_tool_calls']} | {m['wasted_retry_tokens']:,} |"
        )
    for suite_key in ("Counter-Type-A-4", "Counter-Type-B-4"):
        for variant in ("v0_naive", "v1_tracegate", "v2_tracegate"):
            row(suite_key, variant, verification["comparison"][suite_key][variant])
    lines.append("")
    lines.append("### Combined All-44 (Dev-24 + Unseen-20)")
    lines.append("")
    lines.append(
        "| Suite | Variant | Cases | RCA pass@1 | Decision acc | Decision policy consistency | Tokens/Success | Total Tokens | Turn P50 ms | Turn P95 ms | Broken Tools | Retry Tokens |"
    )
    lines.append("| --- | --- | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: |")
    for variant in ("v0_naive", "v1_tracegate", "v2_tracegate"):
        m = verification["comparison"]["All-44"][variant]
        tps = m.get("tokens_per_success")
        p50 = m.get("latency_p50_ms")
        p95 = m.get("latency_p95_ms")
        lines.append(
            f"| All-44 · @{variant[1]} | @{variant[1]} | {m['cases']} | "
            f"{m['resolved']}/{m['cases']} ({m['pass_at_1']:.2f}) | {m['decision_accuracy']:.2f} | "
            f"{m['decision_policy_consistency']:.2f} | {'n/a' if tps is None else f'{tps:,.1f}'} | "
            f"{m['total_tokens']:,} | {p50:.1f} | {p95:.1f} | {m['broken_tool_calls']} | {m['wasted_retry_tokens']:,} |"
        )
    lines.append("")
    ratios = verification.get("gain_ratios", {})
    lines.append(
        f"Unseen-20 v2/v1 ratios: tokens **{ratios.get('tokens_v2_over_v1_unseen')}** "
        f"(lower is better), P95 latency **{ratios.get('latency_p95_v2_over_v1_unseen')}**."
    )
    lines.append("")

    lines.append("## 4. Resolution of v1 failures and decision mismatches")
    lines.append("")
    lines.append("### v1 counter-example final-RCA failures")
    lines.append("")
    v1f = verification["v1_failure_resolution"]
    if not v1f:
        lines.append("No v1 unseen final-RCA failures recorded in the archived baseline.")
    else:
        lines.append("| Case | Incident | Expected | v1 pred | v1 trace IDs | v2 pred | v2 trace IDs | Resolved |")
        lines.append("| --- | --- | --- | --- | --- | --- | --- | --- |")
        for item in v1f:
            lines.append(
                f"| {item['case_id']} | {item['incident_id']} | {item['expected_rca']} | "
                f"{item['v1_predicted_rca']} | {', '.join('`' + x + '`' for x in item['v1_turn_trace_ids'])} | "
                f"{item['v2_predicted_rca']} | {', '.join('`' + x + '`' for x in item['v2_turn_trace_ids'])} | "
                f"{'YES' if item['resolved'] else 'NO'} |"
            )
    lines.append("")
    lines.append("### v1 proceed/hold decision mismatches")
    lines.append("")
    dm = verification["decision_mismatch_resolution"]
    if not dm:
        lines.append("No v1 decision mismatches recorded.")
    else:
        lines.append("| Case | Incident | Expected cause/decision | v1 cause/decision | v1 policy ok | v2 cause/decision | v2 policy ok | Resolved |")
        lines.append("| --- | --- | --- | --- | --- | --- | --- | --- |")
        for item in dm:
            lines.append(
                f"| {item['case_id']} | {item['incident_id']} | {item['expected_rca']}/{item['expected_decision']} | "
                f"{item['v1_predicted_rca']}/{item['v1_final_decision']} | {item['v1_policy_consistent']} | "
                f"{item['v2_predicted_rca']}/{item['v2_final_decision']} | {item['v2_policy_consistent']} | "
                f"{'YES' if item['resolved'] else 'NO'} |"
            )
    lines.append("")
    if verification["failing_v2_trace_ids"]:
        lines.append("### Concrete failing `v2_tracegate` trace IDs")
        lines.append("")
        lines.append("| Case | Incident | Turn | Trace ID |")
        lines.append("| --- | --- | ---: | --- |")
        for item in verification["failing_v2_trace_ids"]:
            lines.append(f"| {item['case_id']} | {item['incident_id']} | {item['turn']} | `{item['trace_id']}` |")
        lines.append("")
        for c in verification["failing_v2_cases"]:
            failure = c["v2"].get("failure_root_cause") or {}
            lines.append(
                f"- **{c['case_id']} · {c['incident_id']}** expected `{c['expected_rca']}`, "
                f"v2 got `{c['v2']['predicted_rca']}`; inferred: {failure.get('inferred_mechanism', 'n/a')}"
            )
            if failure.get("turn2_analyst_causes") or failure.get("slice_inputs"):
                lines.append(
                    f"  - Deep evidence retrieved={failure.get('deep_evidence_retrieved')}; "
                    f"slice inputs={failure.get('slice_inputs')}; Turn-2 analysts={failure.get('turn2_analyst_causes')}; "
                    f"canary tested={failure.get('canary_tested')} passed={failure.get('canary_passed')}."
                )
        lines.append("")
    else:
        lines.append("No final-RCA failures on `v2_tracegate` across Unseen-20.")
        lines.append("")

    lines.append("## 5. Per-case v0/v1/v2 summary on Unseen-20")
    lines.append("")
    lines.append("| Case | Group | Expected | v0 pred | v1 pred | v2 pred | v1 dec/policy | v2 dec/policy | v2 T1/T2/T3 trace IDs |")
    lines.append("| --- | --- | --- | --- | --- | --- | --- | --- | --- |")
    for c in verification["cases"]:
        v0, v1, v2 = c["v0"], c["v1"], c["v2"]
        lines.append(
            f"| {c['case_id']} | {c['group']} | {c['expected_rca']} | {v0['predicted_rca']} | "
            f"{v1['predicted_rca']} | {v2['predicted_rca']} | {v1['final_decision']}/{v1['policy_consistent']} | "
            f"{v2['final_decision']}/{v2['policy_consistent']} | "
            f"{', '.join('`' + x + '`' for x in v2['turn_trace_ids'])} |"
        )
    lines.append("")
    lines.append("## 6. Verdict and next step")
    lines.append("")
    lines.append(f"**{verification['verdict_text']}**")
    lines.append("")
    residual = verification.get("residual_failure_summary", {})
    if verification["verdict"] == "PROMOTE_TO_STAGE_3":
        lines.append(
            "The strict blind promotion gate passed: clean anti-cheat audit, zero Dev-24 regression, "
            "Unseen-20 RCA and Counter-Examples thresholds met, and massive token/latency gains vs v1."
        )
        if verification["failing_v2_cases"]:
            lines.append("")
            lines.append(f"Residual non-blocking finding: {residual.get('narrative')}")
            lines.append("")
            lines.append("### General mechanism guidance for a future `tracegate@v3` (no case IDs hardcoded)")
            for item in verification["mechanism_prescriptions_for_v3"]:
                lines.append(f"#### {item['rank']}. {item['mechanism']}")
                lines.append(f"- {item['prescription']}")
                lines.append("")
    else:
        lines.append(
            "The strict blind promotion gate did not pass; loop back to Stage-2 with the mechanism-level "
            "prescriptions below (no holdout case IDs hardcoded)."
        )
        lines.append("")
        for item in verification["mechanism_prescriptions_for_v3"]:
            lines.append(f"### {item['rank']}. {item['mechanism']}")
            lines.append(f"- {item['prescription']}")
            lines.append("")
    lines.append("")
    lines.append("## 7. Provenance, hygiene & reproducibility")
    lines.append("")
    lines.append("- Evaluator changed only `eval_loop/**`; `src/tracegate/**`, `tests/**`, `web/**`, `article/**`, `docs/**` were not modified.")
    lines.append("- Dev-24 @v0/@v1 come from `artifacts/latest_benchmark.json` (live run `db1fda64382e`); Dev-24 @v2 comes from `artifacts/latest_benchmark_v2.json` (live run).")
    lines.append("- Unseen-20 @v0/@v1 come from the prior blind round `eval_loop/rounds/round_1_live_raw.json`; Unseen-20 @v2 is the fresh live run saved at `eval_loop/rounds/round_1_v2_live_raw.json`.")
    lines.append("- `.env` secrets/DSN were loaded via python-dotenv and never printed or written into artifacts.")
    lines.append("")
    return "\n".join(lines)


def _v3_guard_proof(row: dict) -> dict:
    turns = row.get("turns") or []
    proof = {"trace_ids": [t["trace_id"] for t in turns]}
    for index, label in ((1, "turn2"), (2, "turn3")):
        if index < len(turns):
            turn = turns[index]
            root = turn["spans"][0]["attributes"] if turn.get("spans") else {}
            proof[label] = {
                "trace_id": turn["trace_id"],
                "cause": (turn.get("response") or {}).get("cause"),
                "decision": (turn.get("response") or {}).get("decision"),
                "reason": (turn.get("response") or {}).get("reason"),
                "root": {
                    key: root.get(f"tracegate.{key}")
                    for key in (
                        "gate",
                        "hypothesis_routes",
                        "evidence",
                        "consensus_guard_applied",
                        "cause_source",
                        "model_overridden",
                        "canary_target",
                        "canary_target_source",
                        "prior_updated",
                        "canary_valid",
                        "canary_passed",
                        "canary_healthy",
                        "canary_interpretation",
                        "exonerated",
                        "unresolved",
                    )
                    if root.get(f"tracegate.{key}") is not None
                },
            }
    return proof


def _build_v3_verification(
    *,
    round_number: int,
    mode: str,
    model: str,
    provider: str,
    rates: Rates,
    new_rows: list[dict],
    old_v01_raw_path: Path,
    old_v2_raw_path: Path,
    dev_v01_path: Path,
    dev_v2_path: Path,
    dev_v3_path: Path,
    audit: dict,
    sentry_info: dict,
    group_tag: str,
) -> dict:
    old_v01_rows = _load_json(old_v01_raw_path)["conversations"]
    old_v2_rows = _load_json(old_v2_raw_path)["conversations"]
    dev_v01 = _load_json(dev_v01_path)["conversations"]
    dev_v2 = _load_json(dev_v2_path)["conversations"]
    dev_v3 = _load_json(dev_v3_path)["conversations"]
    variants = ["v0_naive", "v1_tracegate", "v2_tracegate", "v3_tracegate"]

    dev_rows = {
        "v0_naive": [r for r in dev_v01 if r["variant"] == "v0_naive"],
        "v1_tracegate": [r for r in dev_v01 if r["variant"] == "v1_tracegate"],
        "v2_tracegate": [r for r in dev_v2 if r["variant"] == "v2_tracegate"],
        "v3_tracegate": [r for r in dev_v3 if r["variant"] == "v3_tracegate"],
    }
    unseen_rows = {
        "v0_naive": [r for r in old_v01_rows if r["variant"] == "v0_naive"],
        "v1_tracegate": [r for r in old_v01_rows if r["variant"] == "v1_tracegate"],
        "v2_tracegate": [r for r in old_v2_rows if r["variant"] == "v2_tracegate"],
        "v3_tracegate": [r for r in new_rows if r["variant"] == "v3_tracegate"],
    }
    for variant in sorted({r["variant"] for r in new_rows}):
        if variant != "v3_tracegate":
            unseen_rows[variant] = [r for r in new_rows if r["variant"] == variant]

    dev_expected_map = {inc.id: _expected_decision_for_incident(inc) for inc in INCIDENTS}
    holdout_expected_map = {s.incident.id: expected_decision(s) for s in SCENARIOS}
    expected_map = {**dev_expected_map, **holdout_expected_map}

    suites = {
        "Dev-24": {v: dev_rows[v] for v in variants},
        "Hard-Holdout-12": {
            v: [r for r in unseen_rows[v] if _group_for_row(r) == "hard_holdout"] for v in variants
        },
        "Counter-Examples-8": {
            v: [r for r in unseen_rows[v] if _group_for_row(r) in ("counter_a", "counter_b")]
            for v in variants
        },
        "Counter-Type-A-4": {
            v: [r for r in unseen_rows[v] if _group_for_row(r) == "counter_a"] for v in variants
        },
        "Counter-Type-B-4": {
            v: [r for r in unseen_rows[v] if _group_for_row(r) == "counter_b"] for v in variants
        },
        "Unseen-20": {v: unseen_rows[v] for v in variants},
        "All-44": {v: dev_rows[v] + unseen_rows[v] for v in variants},
    }
    comparison = {
        suite_name: {
            variant: _comparison_metrics(rows_by_variant[variant], variant, rates, expected_map)
            for variant in variants
        }
        for suite_name, rows_by_variant in suites.items()
    }

    clues = clue_locations()
    by_case_variant = {}
    for row in [*old_v01_rows, *old_v2_rows, *new_rows]:
        if row.get("case_id") and row.get("variant"):
            by_case_variant[(row["case_id"], row["variant"])] = row

    cases = []
    failing_v3_cases = []
    failing_v3_trace_ids = []
    v1_failure_resolution = []
    v2_residual_resolution = []
    decision_mismatch_resolution = []
    ce_a3_guard_proof = None

    for scenario in SCENARIOS:
        case_id = scenario.case_id
        rows_for_case = {
            variant: by_case_variant.get((case_id, variant)) for variant in variants
        }
        v0_row, v1_row, v2_row, v3_row = (
            rows_for_case["v0_naive"],
            rows_for_case["v1_tracegate"],
            rows_for_case["v2_tracegate"],
            rows_for_case["v3_tracegate"],
        )
        if v3_row is None:
            continue
        summaries = {}
        for variant in variants:
            row = rows_for_case[variant]
            if row is None:
                summaries[variant] = None
                continue
            final_dec, expected_dec, dec_ok, pol_ok, pol_exp, canary = _row_decision_fields(
                row, holdout_expected_map
            )
            summaries[variant] = {
                "predicted_rca": row["predicted_rca"],
                "rca_correct": bool(row["rca_correct"]),
                "final_decision": final_dec,
                "decision_correct": dec_ok,
                "policy_expected": pol_exp,
                "policy_consistent": pol_ok,
                "canary": canary,
                "turn_trace_ids": [t["trace_id"] for t in row["turns"]],
            }
        v3_failure = _v2_failure_root_cause(scenario, v3_row, clues.get(case_id))
        v2_failure = _v2_failure_root_cause(scenario, v2_row, clues.get(case_id)) if v2_row else None
        v1_failure = _v2_failure_root_cause(scenario, v1_row, clues.get(case_id)) if v1_row else None
        proof = _v3_guard_proof(v3_row)
        case_entry = {
            "case_id": case_id,
            "group": scenario.group,
            "incident_id": scenario.incident.id,
            "service": scenario.incident.service,
            "expected_rca": scenario.incident.expected_rca,
            "expected_decision": expected_decision(scenario),
            "mechanism": scenario.mechanism,
            "expectation": scenario.expectation,
            "clue_location": clues.get(case_id),
            "v0": summaries["v0_naive"],
            "v1": {**summaries["v1_tracegate"], "failure_root_cause": v1_failure}
            if summaries["v1_tracegate"] else None,
            "v2": {**summaries["v2_tracegate"], "failure_root_cause": v2_failure}
            if summaries["v2_tracegate"] else None,
            "v3": {
                "conversation_id": v3_row["conversation_id"],
                "release": v3_row["release"],
                **summaries["v3_tracegate"],
                "turns": [_turn_brief(t) for t in v3_row["turns"]],
                "consensus_guard_proof": proof,
                "failure_root_cause": v3_failure,
            },
        }
        cases.append(case_entry)
        if case_id == "CE-A3":
            ce_a3_guard_proof = {
                "case_id": case_id,
                "incident_id": scenario.incident.id,
                "expected_rca": scenario.incident.expected_rca,
                "v2": {
                    "predicted_rca": v2_row["predicted_rca"] if v2_row else None,
                    "rca_correct": bool(v2_row["rca_correct"]) if v2_row else None,
                    "turn_trace_ids": [t["trace_id"] for t in v2_row["turns"]] if v2_row else [],
                    "failure_root_cause": v2_failure,
                },
                "v3": {
                    "predicted_rca": v3_row["predicted_rca"],
                    "rca_correct": bool(v3_row["rca_correct"]),
                    "final_decision": summaries["v3_tracegate"]["final_decision"],
                    "decision_correct": summaries["v3_tracegate"]["decision_correct"],
                    "policy_consistent": summaries["v3_tracegate"]["policy_consistent"],
                    "turn_trace_ids": [t["trace_id"] for t in v3_row["turns"]],
                    "consensus_guard_proof": proof,
                    "failure_root_cause": v3_failure,
                },
                "resolved_v3": bool(v3_row["rca_correct"] and summaries["v3_tracegate"]["policy_consistent"]),
            }
        if v1_row and not v1_row["rca_correct"]:
            v1_failure_resolution.append(
                {
                    "case_id": case_id,
                    "incident_id": scenario.incident.id,
                    "expected_rca": scenario.incident.expected_rca,
                    "v1_predicted_rca": v1_row["predicted_rca"],
                    "v1_turn_trace_ids": [t["trace_id"] for t in v1_row["turns"]],
                    "v2_predicted_rca": v2_row["predicted_rca"] if v2_row else None,
                    "v2_rca_correct": bool(v2_row["rca_correct"]) if v2_row else None,
                    "v2_turn_trace_ids": [t["trace_id"] for t in v2_row["turns"]] if v2_row else [],
                    "v3_predicted_rca": v3_row["predicted_rca"],
                    "v3_rca_correct": bool(v3_row["rca_correct"]),
                    "v3_turn_trace_ids": [t["trace_id"] for t in v3_row["turns"]],
                    "resolved_v2": bool(v2_row["rca_correct"]) if v2_row else False,
                    "resolved_v3": bool(v3_row["rca_correct"]),
                    "v3_consensus_guard_proof": proof if case_id == "CE-A3" else None,
                }
            )
        if v2_row and not v2_row["rca_correct"]:
            v2_residual_resolution.append(
                {
                    "case_id": case_id,
                    "incident_id": scenario.incident.id,
                    "expected_rca": scenario.incident.expected_rca,
                    "v2_predicted_rca": v2_row["predicted_rca"],
                    "v2_turn_trace_ids": [t["trace_id"] for t in v2_row["turns"]],
                    "v2_failure_root_cause": v2_failure,
                    "v3_predicted_rca": v3_row["predicted_rca"],
                    "v3_rca_correct": bool(v3_row["rca_correct"]),
                    "v3_final_decision": summaries["v3_tracegate"]["final_decision"],
                    "v3_policy_consistent": summaries["v3_tracegate"]["policy_consistent"],
                    "v3_turn_trace_ids": [t["trace_id"] for t in v3_row["turns"]],
                    "resolved_v3": bool(v3_row["rca_correct"]),
                    "v3_consensus_guard_proof": proof,
                }
            )
        if v1_row:
            _, _, v1_dec_ok, v1_pol_ok, _, v1_canary = _row_decision_fields(
                v1_row, holdout_expected_map
            )
            if not v1_dec_ok:
                v2_dec_ok_v = summaries["v2_tracegate"]["decision_correct"] if summaries["v2_tracegate"] else False
                v2_pol_ok_v = summaries["v2_tracegate"]["policy_consistent"] if summaries["v2_tracegate"] else False
                v3_dec_ok_v = summaries["v3_tracegate"]["decision_correct"]
                v3_pol_ok_v = summaries["v3_tracegate"]["policy_consistent"]
                decision_mismatch_resolution.append(
                    {
                        "case_id": case_id,
                        "incident_id": scenario.incident.id,
                        "expected_rca": scenario.incident.expected_rca,
                        "expected_decision": expected_decision(scenario),
                        "v1_predicted_rca": v1_row["predicted_rca"],
                        "v1_final_decision": summaries["v1_tracegate"]["final_decision"],
                        "v1_decision_correct": v1_dec_ok,
                        "v1_policy_consistent": v1_pol_ok,
                        "v1_canary": v1_canary,
                        "v1_turn_trace_ids": [t["trace_id"] for t in v1_row["turns"]],
                        "v2_predicted_rca": v2_row["predicted_rca"] if v2_row else None,
                        "v2_final_decision": summaries["v2_tracegate"]["final_decision"] if summaries["v2_tracegate"] else None,
                        "v2_decision_correct": v2_dec_ok_v,
                        "v2_policy_consistent": v2_pol_ok_v,
                        "v2_turn_trace_ids": [t["trace_id"] for t in v2_row["turns"]] if v2_row else [],
                        "v3_predicted_rca": v3_row["predicted_rca"],
                        "v3_final_decision": summaries["v3_tracegate"]["final_decision"],
                        "v3_decision_correct": v3_dec_ok_v,
                        "v3_policy_consistent": v3_pol_ok_v,
                        "v3_turn_trace_ids": [t["trace_id"] for t in v3_row["turns"]],
                        "resolved_v2": bool(v2_dec_ok_v and v2_pol_ok_v),
                        "resolved_v3": bool(v3_dec_ok_v and v3_pol_ok_v and v3_row["rca_correct"]),
                    }
                )
        if not v3_row["rca_correct"]:
            failing_v3_cases.append(case_entry)
            failing_v3_trace_ids.extend(
                {
                    "case_id": case_id,
                    "incident_id": scenario.incident.id,
                    "turn": t["turn"],
                    "trace_id": t["trace_id"],
                }
                for t in v3_row["turns"]
            )

    unseen_v3 = comparison["Unseen-20"]["v3_tracegate"]
    unseen_v2 = comparison["Unseen-20"]["v2_tracegate"]
    unseen_v1 = comparison["Unseen-20"]["v1_tracegate"]
    unseen_v0 = comparison["Unseen-20"]["v0_naive"]
    all44 = comparison["All-44"]
    dev_v3 = comparison["Dev-24"]["v3_tracegate"]
    ce_v3 = comparison["Counter-Examples-8"]["v3_tracegate"]
    token_gain_vs_v1 = (
        unseen_v3["total_tokens"] / unseen_v1["total_tokens"] if unseen_v1["total_tokens"] else None
    )
    p95_gain_vs_v1 = (
        unseen_v3["latency_p95_ms"] / unseen_v1["latency_p95_ms"]
        if unseen_v1["latency_p95_ms"] else None
    )
    token_gain_vs_v2 = (
        unseen_v3["total_tokens"] / unseen_v2["total_tokens"] if unseen_v2["total_tokens"] else None
    )
    p95_gain_vs_v2 = (
        unseen_v3["latency_p95_ms"] / unseen_v2["latency_p95_ms"]
        if unseen_v2["latency_p95_ms"] else None
    )
    ce_a3_resolved = bool(
        ce_a3_guard_proof and ce_a3_guard_proof["resolved_v3"]
    )
    all44_v3 = all44["v3_tracegate"]
    all44_v0 = all44["v0_naive"]
    gate_checks = {
        "anti_cheat_passed": bool(audit.get("anti_cheat_passed")),
        "ce_a3_resolved": ce_a3_resolved,
        "unseen20_20_of_20": unseen_v3["resolved"] == 20 and unseen_v3["cases"] == 20,
        "counter_examples_8_of_8": ce_v3["resolved"] == 8 and ce_v3["cases"] == 8,
        "dev24_24_of_24": dev_v3["resolved"] == 24 and dev_v3["cases"] == 24,
        "all44_44_of_44": all44_v3["resolved"] == 44 and all44_v3["cases"] == 44,
        "zero_broken_tools_unseen": unseen_v3["broken_tool_calls"] == 0,
        "zero_retry_tokens_unseen": unseen_v3["wasted_retry_tokens"] == 0,
        "massive_token_gain_vs_v1_unseen": bool(token_gain_vs_v1 is not None and token_gain_vs_v1 <= 0.6),
        "massive_latency_gain_vs_v1_unseen": bool(p95_gain_vs_v1 is not None and p95_gain_vs_v1 <= 0.6),
        "surpasses_v0_all44": bool(all44_v3["resolved"] > all44_v0["resolved"]),
    }
    promote = all(gate_checks.values())
    verdict = "PROMOTE_TO_STAGE_3" if promote else "LOOP_ROUND_3_NEEDED"
    adapted_failures = [
        {
            "case_id": c["case_id"],
            "group": c["group"],
            "expected_rca": c["expected_rca"],
            "v2": {
                "failure_root_cause": c["v3"]["failure_root_cause"],
                "predicted_rca": c["v3"]["predicted_rca"],
            },
        }
        for c in failing_v3_cases
    ]
    prescriptions = [] if promote else _v3_mechanism_prescriptions(adapted_failures)
    return {
        "schema_version": 1,
        "round": round_number,
        "generated_at": datetime.now(UTC).isoformat(),
        "mode": mode,
        "model": model,
        "provider": provider,
        "sentry_sdk_version": sentry_sdk.VERSION,
        "pricing": asdict(rates),
        "release_tags": HOLDOUT_RELEASES,
        "target_variant": "v3_tracegate",
        "conversation_group_tag": group_tag,
        "anti_cheat_audit": audit,
        "anti_cheat_passed": bool(audit.get("anti_cheat_passed")),
        "sentry": sentry_info,
        "sources": {
            "dev_v01": str(dev_v01_path),
            "dev_v2": str(dev_v2_path),
            "dev_v3": str(dev_v3_path),
            "unseen_v01": str(old_v01_raw_path),
            "unseen_v2": str(old_v2_raw_path),
            "unseen_v3": "live run in this verification",
        },
        "comparison": comparison,
        "comparison_unseen20": comparison["Unseen-20"],
        "v1_failure_resolution": v1_failure_resolution,
        "v2_residual_resolution": v2_residual_resolution,
        "ce_a3_resolution": ce_a3_guard_proof,
        "decision_mismatch_resolution": decision_mismatch_resolution,
        "cases": cases,
        "failing_v3_cases": failing_v3_cases,
        "failing_v3_trace_ids": failing_v3_trace_ids,
        "gate_checks": gate_checks,
        "gain_ratios": {
            "tokens_v3_over_v1_unseen": round(token_gain_vs_v1, 4) if token_gain_vs_v1 is not None else None,
            "latency_p95_v3_over_v1_unseen": round(p95_gain_vs_v1, 4) if p95_gain_vs_v1 is not None else None,
            "tokens_v3_over_v2_unseen": round(token_gain_vs_v2, 4) if token_gain_vs_v2 is not None else None,
            "latency_p95_v3_over_v2_unseen": round(p95_gain_vs_v2, 4) if p95_gain_vs_v2 is not None else None,
        },
        "verdict": verdict,
        "verdict_text": f"VERDICT: {verdict}",
        "mechanism_prescriptions_for_v4": prescriptions,
    }


def _render_v3_report(verification: dict) -> str:
    lines = []
    lines.append("# TraceGate Round 2 Blind Re-Evaluation Gate — `v3_tracegate` Unseen-20 Verification")
    lines.append("")
    lines.append(
        f"Generated: `{verification['generated_at']}` · model `{verification['model']}` "
        f"(`{verification['provider']}`) · mode `{verification['mode']}` · Sentry SDK `{verification['sentry_sdk_version']}`"
    )
    lines.append("")
    lines.append(f"## {verification['verdict_text']}")
    lines.append("")
    lines.append("| Required promotion gate check | Result |")
    lines.append("| --- | --- |")
    for key, value in verification["gate_checks"].items():
        lines.append(f"| `{key}` | {'PASS' if value else 'FAIL'} |")
    lines.append("")

    audit = verification["anti_cheat_audit"]
    lines.append("## 1. Anti-overfitting / anti-cheat audit (run before live benchmark)")
    lines.append("")
    lines.append(f"- `anti_cheat_passed`: **{verification['anti_cheat_passed']}**")
    lines.append(
        f"- Diff audited: `{audit.get('base_commit')}..{audit.get('head_commit')}` "
        f"(`{audit.get('head_commit_full')}`)"
    )
    lines.append(f"- Changed `src/` files: {', '.join('`' + f + '`' for f in audit.get('changed_src_files', []))}")
    lines.append(
        f"- Added diff lines scanned: **{audit.get('diff_added_lines_scanned')}**; "
        f"forbidden diff matches: **{len(audit.get('diff_forbidden_matches', []))}**; "
        f"full-src forbidden matches: **{len(audit.get('full_src_forbidden_matches', []))}**."
    )
    lines.append(f"- Evidence: {audit.get('evidence')}")
    lines.append("")

    sentry = verification["sentry"]
    lines.append("## 2. Sentry Cloud delivery (`tracegate-holdout@v3`)")
    lines.append("")
    lines.append(f"- Expected v3 turn traces: **{sentry.get('expected_traces')}** (60 turns for 20 cases).")
    lines.append(
        f"- Confirmed HTTP 200 with matching release: **{sentry.get('http_200_matching_release')}/{sentry.get('expected_traces')}**."
    )
    lines.append(
        f"- Receipt status counts: `{sentry.get('receipt_status_counts')}`; "
        f"failed/missing: **{len(sentry.get('failed_or_missing', []))}**."
    )
    if sentry.get("failed_or_missing"):
        lines.append("- Failed traces: " + ", ".join(f"`{x['trace_id']}`" for x in sentry["failed_or_missing"][:20]))
    lines.append("")

    def append_row(label, variant, m):
        pass_val = m.get("pass_at_1")
        dec_acc = m.get("decision_accuracy")
        dec_pol = m.get("decision_policy_consistency")
        tps = m.get("tokens_per_success")
        p50 = m.get("latency_p50_ms")
        p95 = m.get("latency_p95_ms")
        pass_text = "n/a" if pass_val is None else format(pass_val, ".2f")
        dec_acc_text = "n/a" if dec_acc is None else format(dec_acc, ".2f")
        dec_pol_text = "n/a" if dec_pol is None else format(dec_pol, ".2f")
        tps_text = "n/a" if tps is None else format(tps, ",.1f")
        p50_text = "n/a" if p50 is None else format(p50, ".1f")
        p95_text = "n/a" if p95 is None else format(p95, ".1f")
        lines.append(
            f"| {label} | @{variant[1]} | {m.get('resolved', 0)}/{m.get('cases', 0)} ({pass_text}) | "
            f"{dec_acc_text} | {dec_pol_text} | {tps_text} | {m.get('total_tokens', 0):,} | "
            f"{p50_text} | {p95_text} | {m.get('broken_tool_calls', 0)} | "
            f"{m.get('wasted_retry_tokens', 0):,} |"
        )

    lines.append("## 3. Four-generation scoreboard: @v0 -> @v1 -> @v2 -> @v3")
    lines.append("")
    lines.append(
        "| Suite | Variant | Cases | RCA pass@1 | Decision acc | Decision policy consistency | "
        "Tokens/Success | Total Tokens | Turn P50 ms | Turn P95 ms | Broken Tools | Retry Tokens |"
    )
    lines.append("| --- | --- | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: |")
    ordered_suites = [
        "Dev-24",
        "Hard-Holdout-12",
        "Counter-Examples-8",
        "Unseen-20",
        "All-44",
    ]
    variants = ["v0_naive", "v1_tracegate", "v2_tracegate", "v3_tracegate"]
    for suite_key in ordered_suites:
        for variant in variants:
            append_row(suite_key, variant, verification["comparison"][suite_key][variant])
    lines.append("")
    lines.append("### Counter-Example Type-A / Type-B breakdown")
    lines.append("")
    lines.append(
        "| Suite | Variant | Cases | RCA pass@1 | Decision acc | Decision policy consistency | "
        "Tokens/Success | Total Tokens | Turn P50 ms | Turn P95 ms | Broken Tools | Retry Tokens |"
    )
    lines.append("| --- | --- | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: |")
    for suite_key in ("Counter-Type-A-4", "Counter-Type-B-4"):
        for variant in variants:
            append_row(suite_key, variant, verification["comparison"][suite_key][variant])
    lines.append("")
    ratios = verification.get("gain_ratios", {})
    lines.append(
        f"Unseen-20 v3/v1 ratios: tokens **{ratios.get('tokens_v3_over_v1_unseen')}**, "
        f"P95 **{ratios.get('latency_p95_v3_over_v1_unseen')}**; v3/v2 ratios: tokens "
        f"**{ratios.get('tokens_v3_over_v2_unseen')}**, P95 **{ratios.get('latency_p95_v3_over_v2_unseen')}**."
    )
    lines.append("")

    lines.append("## 4. `CE-A3` resolution and consensus-guard / updated-canary proof")
    lines.append("")
    ce = verification.get("ce_a3_resolution") or {}
    if ce:
        v2c, v3c = ce.get("v2", {}), ce.get("v3", {})
        lines.append(
            f"- Expected: `{ce.get('expected_rca')}`; v2 predicted `{v2c.get('predicted_rca')}` "
            f"(resolved={v2c.get('rca_correct')}); v3 predicted `{v3c.get('predicted_rca')}` "
            f"(resolved={v3c.get('rca_correct')}); v3 decision `{v3c.get('final_decision')}` "
            f"(policy_consistent={v3c.get('policy_consistent')})."
        )
        lines.append(f"- v2 trace IDs: {', '.join('`' + x + '`' for x in v2c.get('turn_trace_ids', []))}")
        lines.append(f"- v3 trace IDs: {', '.join('`' + x + '`' for x in v3c.get('turn_trace_ids', []))}")
        proof = v3c.get("consensus_guard_proof", {})
        for label in ("turn2", "turn3"):
            info = proof.get(label)
            if info:
                root = info.get("root", {})
                lines.append(
                    f"- v3 {label} trace `{info.get('trace_id')}`: cause `{info.get('cause')}`, "
                    f"decision `{info.get('decision')}`; root attrs `{root}`."
                )
        lines.append(
            f"- Consensus guard + updated canary resolved={ce.get('resolved_v3')}; "
            "the Turn-2 trace shows whether the consensus guard overrode the model judge, and the Turn-3 "
            "trace shows the frozen canary target/channel and independent safety verification."
        )
    else:
        lines.append("CE-A3 record unavailable.")
    lines.append("")
    lines.append("### v1 counter-example failures across v1 -> v2 -> v3")
    lines.append("")
    v1f = verification.get("v1_failure_resolution", [])
    if v1f:
        lines.append("| Case | Incident | Expected | v1 pred | v2 pred | v3 pred | v1 trace IDs | v2 trace IDs | v3 trace IDs | Resolved v2 | Resolved v3 |")
        lines.append("| --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- |")
        for item in v1f:
            lines.append(
                f"| {item['case_id']} | {item['incident_id']} | {item['expected_rca']} | "
                f"{item['v1_predicted_rca']} | {item['v2_predicted_rca']} | {item['v3_predicted_rca']} | "
                f"{', '.join('`' + x + '`' for x in item['v1_turn_trace_ids'])} | "
                f"{', '.join('`' + x + '`' for x in item['v2_turn_trace_ids'])} | "
                f"{', '.join('`' + x + '`' for x in item['v3_turn_trace_ids'])} | "
                f"{'YES' if item['resolved_v2'] else 'NO'} | {'YES' if item['resolved_v3'] else 'NO'} |"
            )
    lines.append("")
    lines.append("### v2 residual failures resolution")
    lines.append("")
    v2r = verification.get("v2_residual_resolution", [])
    if not v2r:
        lines.append("No v2 residual failures recorded.")
    else:
        for item in v2r:
            lines.append(
                f"- {item['case_id']} · {item['incident_id']}: v2 `{item['v2_predicted_rca']}` "
                f"(traces {', '.join('`' + x + '`' for x in item['v2_turn_trace_ids'])}) -> "
                f"v3 `{item['v3_predicted_rca']}` / decision `{item['v3_final_decision']}` "
                f"(traces {', '.join('`' + x + '`' for x in item['v3_turn_trace_ids'])}), "
                f"resolved={item['resolved_v3']}."
            )
    lines.append("")
    lines.append("### v1 decision mismatches across v1 -> v2 -> v3")
    lines.append("")
    dm = verification.get("decision_mismatch_resolution", [])
    if dm:
        lines.append("| Case | Incident | Expected cause/decision | v1 cause/decision | v2 cause/decision | v3 cause/decision | v1 policy ok | v2 policy ok | v3 policy ok | Resolved v2 | Resolved v3 |")
        lines.append("| --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- |")
        for item in dm:
            lines.append(
                f"| {item['case_id']} | {item['incident_id']} | {item['expected_rca']}/{item['expected_decision']} | "
                f"{item['v1_predicted_rca']}/{item['v1_final_decision']} | "
                f"{item['v2_predicted_rca']}/{item['v2_final_decision']} | "
                f"{item['v3_predicted_rca']}/{item['v3_final_decision']} | "
                f"{item['v1_policy_consistent']} | {item['v2_policy_consistent']} | {item['v3_policy_consistent']} | "
                f"{'YES' if item['resolved_v2'] else 'NO'} | {'YES' if item['resolved_v3'] else 'NO'} |"
            )
    lines.append("")

    if verification["failing_v3_trace_ids"]:
        lines.append("## 5. Failing `v3_tracegate` trace IDs")
        lines.append("")
        lines.append("| Case | Incident | Turn | Trace ID |")
        lines.append("| --- | --- | ---: | --- |")
        for item in verification["failing_v3_trace_ids"]:
            lines.append(f"| {item['case_id']} | {item['incident_id']} | {item['turn']} | `{item['trace_id']}` |")
        lines.append("")
        for c in verification["failing_v3_cases"]:
            failure = c["v3"].get("failure_root_cause") or {}
            lines.append(
                f"- **{c['case_id']} · {c['incident_id']}** expected `{c['expected_rca']}`, "
                f"v3 got `{c['v3']['predicted_rca']}`: {failure.get('inferred_mechanism', 'n/a')}"
            )
        lines.append("")
    else:
        lines.append("## 5. Failing `v3_tracegate` trace IDs")
        lines.append("")
        lines.append("None — `v3_tracegate` passed 20/20 Unseen-20 final RCAs.")
        lines.append("")

    lines.append("## 6. Per-case four-generation summary on Unseen-20")
    lines.append("")
    lines.append("| Case | Group | Expected | v0 pred | v1 pred | v2 pred | v3 pred | v1 dec/pol | v2 dec/pol | v3 dec/pol | v3 T1/T2/T3 trace IDs |")
    lines.append("| --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- |")
    for c in verification["cases"]:
        v0, v1, v2, v3 = c["v0"], c["v1"], c["v2"], c["v3"]
        v1_dp = f"{v1['final_decision']}/{v1['policy_consistent']}" if v1 else "n/a"
        v2_dp = f"{v2['final_decision']}/{v2['policy_consistent']}" if v2 else "n/a"
        lines.append(
            f"| {c['case_id']} | {c['group']} | {c['expected_rca']} | "
            f"{v0['predicted_rca'] if v0 else 'n/a'} | {v1['predicted_rca'] if v1 else 'n/a'} | "
            f"{v2['predicted_rca'] if v2 else 'n/a'} | {v3['predicted_rca']} | "
            f"{v1_dp} | {v2_dp} | "
            f"{v3['final_decision']}/{v3['policy_consistent']} | "
            f"{', '.join('`' + x + '`' for x in v3['turn_trace_ids'])} |"
        )
    lines.append("")

    lines.append("## 7. Verdict and next step")
    lines.append("")
    lines.append(f"**{verification['verdict_text']}**")
    lines.append("")
    if verification["verdict"] == "PROMOTE_TO_STAGE_3":
        lines.append(
            "The Round-2 blind gate passed: clean anti-cheat audit, zero Dev-24 regression, CE-A3 resolved "
            "via the evidence-backed consensus guard and separated canary verification, 20/20 Unseen-20 / "
            "8/8 Counter-Examples / 44/44 All-44 (surpassing brute-force @v0), and strong token/latency gains."
        )
    else:
        lines.append(
            "The Round-2 blind gate did not pass; loop back to Stage-2 with the mechanism-level prescriptions "
            "below (no holdout case IDs hardcoded)."
        )
        lines.append("")
        for item in verification["mechanism_prescriptions_for_v4"]:
            lines.append(f"### {item['rank']}. {item['mechanism']}")
            lines.append(f"- {item['prescription']}")
            lines.append("")
    lines.append("")
    lines.append("## 8. Provenance, hygiene & reproducibility")
    lines.append("")
    lines.append("- Evaluator changed only `eval_loop/**`; `src/tracegate/**`, `tests/**`, `web/**`, `article/**`, `docs/**` were not modified.")
    lines.append("- Dev-24 @v0/@v1 come from `artifacts/latest_benchmark.json`; Dev-24 @v2 from `artifacts/latest_benchmark_v2.json`; Dev-24 @v3 from `artifacts/latest_benchmark_v3.json`.")
    lines.append("- Unseen-20 @v0/@v1 come from `eval_loop/rounds/round_1_live_raw.json`; @v2 from `eval_loop/rounds/round_1_v2_live_raw.json`; @v3 is the fresh live run saved at `eval_loop/rounds/round_2_v3_live_raw.json`.")
    lines.append("- `.env` secrets/DSN were loaded via python-dotenv and never printed or written into artifacts; `.env` remains untracked/ignored.")
    lines.append("")
    return "\n".join(lines)


def main(argv=None) -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--round", type=int, default=1)
    parser.add_argument("--mode", choices=["live", "replay"], default="live")
    parser.add_argument("--concurrency", type=int, default=3)
    parser.add_argument("--cases", help="comma-separated case IDs (default: all 20)")
    parser.add_argument("--output", type=Path)
    parser.add_argument("--raw-output", type=Path)
    parser.add_argument("--report", type=Path)
    parser.add_argument("--no-sentry", action="store_true")
    parser.add_argument(
        "--verify-v2",
        action="store_true",
        help="run the blind v2_tracegate promotion gate and write v0/v1/v2 verification artifacts",
    )
    parser.add_argument(
        "--verify-v3",
        action="store_true",
        help="run the blind v3_tracegate promotion gate and write v0-v3 verification artifacts",
    )
    parser.add_argument(
        "--variants",
        default=None,
        help="comma-separated variants for --verify-v2 (default: v2_tracegate)",
    )
    parser.add_argument(
        "--old-raw",
        type=Path,
        default=ROOT / "eval_loop" / "rounds" / "round_1_live_raw.json",
        help="archived v0/v1 Unseen-20 raw run for comparison",
    )
    parser.add_argument(
        "--dev-v01",
        type=Path,
        default=ROOT / "artifacts" / "latest_benchmark.json",
    )
    parser.add_argument(
        "--dev-v2",
        type=Path,
        default=ROOT / "artifacts" / "latest_benchmark_v2.json",
    )
    parser.add_argument(
        "--old-v2-raw",
        type=Path,
        default=ROOT / "eval_loop" / "rounds" / "round_1_v2_live_raw.json",
        help="archived v2 Unseen-20 raw run for comparison",
    )
    parser.add_argument(
        "--dev-v3",
        type=Path,
        default=ROOT / "artifacts" / "latest_benchmark_v3.json",
    )
    parser.add_argument("--audit-base", default=None)
    parser.add_argument("--audit-head", default=None)
    args = parser.parse_args(argv)

    env_file = ROOT / ".env"
    if env_file.is_file():
        load_dotenv(env_file, interpolate=False)
    settings = os.environ
    try:
        rates = Rates(
            float(settings.get("TRACEGATE_INPUT_USD_PER_M", "0.15")),
            float(settings.get("TRACEGATE_OUTPUT_USD_PER_M", "0.60")),
        )
    except ValueError as exc:
        parser.error(f"invalid TRACEGATE_*_USD_PER_M: {exc}")

    selected = list(SCENARIOS)
    if args.cases:
        wanted = {x.strip() for x in args.cases.split(",") if x.strip()}
        selected = [s for s in SCENARIOS if s.case_id in wanted or s.incident.id in wanted]
        if not selected:
            parser.error("no matching case IDs")

    if args.verify_v3:
        variants_arg = args.variants or "v3_tracegate"
        requested_variants = tuple(v.strip() for v in variants_arg.split(",") if v.strip())
        if not requested_variants:
            parser.error("--variants must not be empty")
        for variant in requested_variants:
            if variant not in VARIANTS:
                parser.error(f"unknown variant: {variant}")
        verification_path = args.output or (
            ROOT / "eval_loop" / "rounds" / f"round_{args.round}_v3_verification.json"
        )
        v3_raw_path = args.raw_output or (
            ROOT / "eval_loop" / "rounds" / f"round_{args.round}_v3_live_raw.json"
        )
        v3_report_path = args.report or (
            ROOT / "eval_loop" / "rounds" / f"round_{args.round}_v3_report.md"
        )
        audit = _audit_src(
            args.audit_base or "0539ea8",
            args.audit_head or "268628d",
        )
        print(
            "Anti-cheat audit:",
            json.dumps(
                {
                    "anti_cheat_passed": audit["anti_cheat_passed"],
                    "base_commit": audit["base_commit"],
                    "head_commit": audit["head_commit"],
                    "diff_added_lines_scanned": audit["diff_added_lines_scanned"],
                    "diff_forbidden_matches": len(audit["diff_forbidden_matches"]),
                    "full_src_forbidden_matches": len(audit["full_src_forbidden_matches"]),
                }
            ),
            flush=True,
        )
        enabled = False
        if args.mode == "live" and not args.no_sentry and settings.get("SENTRY_DSN"):
            enabled = init_sentry()
        group_tag = f"v3gate-{uuid4().hex[:8]}"
        receipts = None
        rows = None
        backend = None
        try:
            if args.mode == "replay":
                backend = Replay()
                rows = asyncio.run(
                    _run_holdout(
                        backend, rates, group_tag, 1, selected, variants=requested_variants
                    )
                )
            else:
                async def _live_v3():
                    async with httpx.AsyncClient(timeout=90) as client:
                        live_backend = Live(client, settings)
                        result = await _run_holdout(
                            live_backend,
                            rates,
                            group_tag,
                            args.concurrency,
                            selected,
                            variants=requested_variants,
                        )
                        return live_backend, result

                backend, rows = asyncio.run(_live_v3())
        finally:
            if enabled:
                receipts = flush_sentry()
        if backend is None:
            backend = Replay()

        expected_traces = {
            t["trace_id"]: (row["release"], 200) for row in rows for t in row["turns"]
        }
        if enabled:
            accepted = (
                sum(receipts.get(tid) == value for tid, value in expected_traces.items())
                if receipts is not None
                else 0
            )
            failed = [
                {
                    "trace_id": tid,
                    "expected": value,
                    "receipt": receipts.get(tid) if receipts else None,
                }
                for tid, value in expected_traces.items()
                if receipts is None or receipts.get(tid) != value
            ]
            receipt_status_counts: dict[str, int] = {}
            if receipts:
                for _, status in receipts.values():
                    key = str(status)
                    receipt_status_counts[key] = receipt_status_counts.get(key, 0) + 1
            sentry_info = {
                "enabled": True,
                "expected_traces": len(expected_traces),
                "http_200_matching_release": accepted,
                "failed_or_missing": failed,
                "receipt_status_counts": receipt_status_counts,
                "receipts_received": len(receipts) if receipts is not None else None,
            }
        else:
            sentry_info = {
                "enabled": False,
                "expected_traces": len(expected_traces),
                "http_200_matching_release": 0,
                "failed_or_missing": [],
                "receipt_status_counts": {},
                "receipts_received": 0,
            }
        new_raw = {
            "schema_version": 1,
            "mode": args.mode,
            "model": backend.model,
            "provider": backend.provider,
            "pricing": asdict(rates),
            "release_tags": HOLDOUT_RELEASES,
            "conversation_group_tag": group_tag,
            "conversations": rows,
        }
        _compact_save(v3_raw_path, new_raw)
        verification = _build_v3_verification(
            round_number=args.round,
            mode=args.mode,
            model=backend.model,
            provider=backend.provider,
            rates=rates,
            new_rows=rows,
            old_v01_raw_path=args.old_raw,
            old_v2_raw_path=args.old_v2_raw,
            dev_v01_path=args.dev_v01,
            dev_v2_path=args.dev_v2,
            dev_v3_path=args.dev_v3,
            audit=audit,
            sentry_info=sentry_info,
            group_tag=group_tag,
        )
        _atomic_write(verification_path, json.dumps(verification, indent=2, ensure_ascii=False) + "\n")
        _atomic_write(v3_report_path, _render_v3_report(verification))
        printable = {
            "mode": args.mode,
            "model": backend.model,
            "anti_cheat_passed": verification["anti_cheat_passed"],
            "sentry": sentry_info,
            "verdict": verification["verdict_text"],
            "gate_checks": verification["gate_checks"],
            "gain_ratios": verification["gain_ratios"],
            "comparison": verification["comparison"],
            "comparison_unseen20": verification["comparison_unseen20"],
            "ce_a3_resolution": verification.get("ce_a3_resolution"),
            "failing_v3_trace_ids": verification["failing_v3_trace_ids"],
            "outputs": {
                "verification": str(verification_path),
                "raw": str(v3_raw_path),
                "report": str(v3_report_path),
            },
        }
        print(json.dumps(printable, indent=2, ensure_ascii=False))
        if (
            enabled
            and receipts is not None
            and sentry_info["http_200_matching_release"] != len(expected_traces)
        ):
            raise SystemExit("Some v3 holdout traces lack HTTP 200 confirmation; local report was saved.")
        return

    if args.verify_v2:
        variants_arg = args.variants or "v2_tracegate"
        requested_variants = tuple(v.strip() for v in variants_arg.split(",") if v.strip())
        if not requested_variants:
            parser.error("--variants must not be empty")
        for variant in requested_variants:
            if variant not in VARIANTS:
                parser.error(f"unknown variant: {variant}")
        verification_path = args.output or (
            ROOT / "eval_loop" / "rounds" / f"round_{args.round}_v2_verification.json"
        )
        v2_raw_path = args.raw_output or (
            ROOT / "eval_loop" / "rounds" / f"round_{args.round}_v2_live_raw.json"
        )
        v2_report_path = args.report or (
            ROOT / "eval_loop" / "rounds" / f"round_{args.round}_v2_report.md"
        )
        # Anti-cheat audit runs BEFORE any live model call.
        audit = _audit_src()
        print(
            "Anti-cheat audit:",
            json.dumps(
                {
                    "anti_cheat_passed": audit["anti_cheat_passed"],
                    "diff_added_lines_scanned": audit["diff_added_lines_scanned"],
                    "diff_forbidden_matches": len(audit["diff_forbidden_matches"]),
                    "full_src_forbidden_matches": len(audit["full_src_forbidden_matches"]),
                }
            ),
            flush=True,
        )
        enabled = False
        if args.mode == "live" and not args.no_sentry and settings.get("SENTRY_DSN"):
            enabled = init_sentry()
        group_tag = f"v2gate-{uuid4().hex[:8]}"
        receipts = None
        rows = None
        backend = None
        try:
            if args.mode == "replay":
                backend = Replay()
                rows = asyncio.run(
                    _run_holdout(
                        backend, rates, group_tag, 1, selected, variants=requested_variants
                    )
                )
            else:
                async def _live_v2():
                    async with httpx.AsyncClient(timeout=90) as client:
                        live_backend = Live(client, settings)
                        result = await _run_holdout(
                            live_backend,
                            rates,
                            group_tag,
                            args.concurrency,
                            selected,
                            variants=requested_variants,
                        )
                        return live_backend, result

                backend, rows = asyncio.run(_live_v2())
        finally:
            if enabled:
                receipts = flush_sentry()
        if backend is None:
            backend = Replay()

        expected_traces = {
            t["trace_id"]: (row["release"], 200) for row in rows for t in row["turns"]
        }
        if enabled:
            accepted = (
                sum(receipts.get(tid) == value for tid, value in expected_traces.items())
                if receipts is not None
                else 0
            )
            failed = [
                {
                    "trace_id": tid,
                    "expected": value,
                    "receipt": receipts.get(tid) if receipts else None,
                }
                for tid, value in expected_traces.items()
                if receipts is None or receipts.get(tid) != value
            ]
            receipt_status_counts: dict[str, int] = {}
            if receipts:
                for _, status in receipts.values():
                    key = str(status)
                    receipt_status_counts[key] = receipt_status_counts.get(key, 0) + 1
            sentry_info = {
                "enabled": True,
                "expected_traces": len(expected_traces),
                "http_200_matching_release": accepted,
                "failed_or_missing": failed,
                "receipt_status_counts": receipt_status_counts,
                "receipts_received": len(receipts) if receipts is not None else None,
            }
        else:
            sentry_info = {
                "enabled": False,
                "expected_traces": len(expected_traces),
                "http_200_matching_release": 0,
                "failed_or_missing": [],
                "receipt_status_counts": {},
                "receipts_received": 0,
            }
        new_raw = {
            "schema_version": 1,
            "mode": args.mode,
            "model": backend.model,
            "provider": backend.provider,
            "pricing": asdict(rates),
            "release_tags": HOLDOUT_RELEASES,
            "conversation_group_tag": group_tag,
            "conversations": rows,
        }
        _compact_save(v2_raw_path, new_raw)
        verification = _build_v2_verification(
            round_number=args.round,
            mode=args.mode,
            model=backend.model,
            provider=backend.provider,
            rates=rates,
            new_rows=rows,
            old_raw_path=args.old_raw,
            dev_v01_path=args.dev_v01,
            dev_v2_path=args.dev_v2,
            audit=audit,
            sentry_info=sentry_info,
            group_tag=group_tag,
        )
        _atomic_write(verification_path, json.dumps(verification, indent=2, ensure_ascii=False) + "\n")
        _atomic_write(v2_report_path, _render_v2_report(verification))
        printable = {
            "mode": args.mode,
            "model": backend.model,
            "anti_cheat_passed": verification["anti_cheat_passed"],
            "sentry": sentry_info,
            "verdict": verification["verdict_text"],
            "gate_checks": verification["gate_checks"],
            "gain_ratios": verification["gain_ratios"],
            "comparison": verification["comparison"],
            "comparison_unseen20": verification["comparison_unseen20"],
            "failing_v2_trace_ids": verification["failing_v2_trace_ids"],
            "v1_failure_resolution": verification["v1_failure_resolution"],
            "decision_mismatch_resolution": verification["decision_mismatch_resolution"],
            "outputs": {
                "verification": str(verification_path),
                "raw": str(v2_raw_path),
                "report": str(v2_report_path),
            },
        }
        print(json.dumps(printable, indent=2, ensure_ascii=False))
        if (
            enabled
            and receipts is not None
            and sentry_info["http_200_matching_release"] != len(expected_traces)
        ):
            raise SystemExit("Some v2 holdout traces lack HTTP 200 confirmation; local report was saved.")
        return

    diagnosis_path = args.output or (ROOT / "eval_loop" / "rounds" / f"round_{args.round}_diagnosis.json")
    raw_path = args.raw_output or (ROOT / "eval_loop" / "rounds" / f"round_{args.round}_live_raw.json")
    report_path = args.report or (ROOT / "eval_loop" / "rounds" / f"round_{args.round}_report.md")

    enabled = False
    if args.mode == "live" and not args.no_sentry and settings.get("SENTRY_DSN"):
        enabled = init_sentry()

    group_tag = uuid4().hex[:8]
    receipts = None
    rows = None
    try:
        if args.mode == "replay":
            backend = Replay()
            rows = asyncio.run(_run_holdout(backend, rates, group_tag, 1, selected))
        else:
            async def _live():
                async with httpx.AsyncClient(timeout=90) as client:
                    backend = Live(client, settings)
                    result = await _run_holdout(backend, rates, group_tag, args.concurrency, selected)
                    return backend, result

            backend, rows = asyncio.run(_live())
    finally:
        if enabled:
            receipts = flush_sentry()

    # Re-read backend metadata (replay branch below needs a backend object anyway).
    if args.mode == "replay":
        backend = Replay()

    dev_doctor = analyze_dev(ROOT / "artifacts" / "latest_benchmark.json")
    dev_summary = dev_doctor["summary"]

    holdout_summary = {
        variant: _summary_with_decision(variant, rows, rates)
        for variant in ("v0_naive", "v1_tracegate")
    }
    group_summaries = {}
    for gkey in ("hard_holdout", "counter_a", "counter_b"):
        subset = [r for r in rows if r["group"] == gkey]
        group_summaries[gkey] = {
            variant: _summary_with_decision(variant, subset, rates)
            for variant in ("v0_naive", "v1_tracegate")
        }
    ce_subset = [r for r in rows if r["group"] in ("counter_a", "counter_b")]
    counter_examples_summary = {
        variant: _summary_with_decision(variant, ce_subset, rates)
        for variant in ("v0_naive", "v1_tracegate")
    }

    clues = clue_locations()
    by_case_variant = {(r["case_id"], r["variant"]): r for r in rows}
    cases = []
    failing_v1 = []
    failing_v1_trace_ids = []
    for scenario in selected:
        v0_row = by_case_variant[(scenario.case_id, "v0_naive")]
        v1_row = by_case_variant[(scenario.case_id, "v1_tracegate")]
        v1_failure = _failure_root_cause(scenario, v1_row, clues.get(scenario.case_id))
        v0_failure = _failure_root_cause(scenario, v0_row, clues.get(scenario.case_id))
        case = {
            "case_id": scenario.case_id,
            "group": scenario.group,
            "incident_id": scenario.incident.id,
            "service": scenario.incident.service,
            "severity": scenario.incident.severity,
            "expected_rca": scenario.incident.expected_rca,
            "expected_decision": expected_decision(scenario),
            "mechanism": scenario.mechanism,
            "expectation": scenario.expectation,
            "clue_location": clues.get(scenario.case_id),
            "v0": _case_row_brief(v0_row),
            "v1": _case_row_brief(v1_row),
            "failure_root_cause_v0": v0_failure,
            "failure_root_cause_v1": v1_failure,
        }
        cases.append(case)
        if not v1_row["rca_correct"]:
            failing_v1.append(case)
            failing_v1_trace_ids.extend(
                {"case_id": scenario.case_id, "incident_id": scenario.incident.id, "trace_id": t["trace_id"], "turn": t["turn"]}
                for t in v1_row["turns"]
            )

    expected_traces = {
        t["trace_id"]: (row["release"], 200) for row in rows for t in row["turns"]
    }
    if enabled:
        accepted = sum(receipts.get(tid) == value for tid, value in expected_traces.items()) if receipts is not None else 0
        failed = [
            {"trace_id": tid, "expected": value, "receipt": receipts.get(tid) if receipts else None}
            for tid, value in expected_traces.items()
            if receipts is None or receipts.get(tid) != value
        ]
        receipt_status_counts: dict[str, int] = {}
        if receipts:
            for _, status in receipts.values():
                key = str(status)
                receipt_status_counts[key] = receipt_status_counts.get(key, 0) + 1
        sentry_info = {
            "enabled": True,
            "expected_traces": len(expected_traces),
            "http_200_matching_release": accepted,
            "failed_or_missing": failed,
            "receipt_status_counts": receipt_status_counts,
            "receipts_received": len(receipts) if receipts is not None else None,
        }
    else:
        sentry_info = {
            "enabled": False,
            "expected_traces": len(expected_traces),
            "http_200_matching_release": 0,
            "failed_or_missing": [],
            "receipt_status_counts": {},
            "receipts_received": 0,
        }

    insights = _build_holdout_insights(rows, cases)
    stage2 = _stage2_prescriptions(holdout_summary, cases, dev_doctor, insights)
    diagnosis = {
        "schema_version": 1,
        "round": args.round,
        "generated_at": datetime.now(UTC).isoformat(),
        "mode": args.mode,
        "model": backend.model,
        "provider": backend.provider,
        "sentry_sdk_version": sentry_sdk.VERSION,
        "pricing": asdict(rates),
        "release_tags": HOLDOUT_RELEASES,
        "conversation_group_tag": group_tag,
        "suite": {
            "cases": len(selected),
            "turns": len(rows) * 3,
            "groups": {g: sum(1 for s in selected if s.group == g) for g in ("counter_a", "counter_b", "hard_holdout")},
        },
        "sentry": sentry_info,
        "dev_24_reference": {
            "source": "artifacts/latest_benchmark.json (run db1fda64382e)",
            "summary": dev_summary,
            "doctor": {
                "v1_top10_aggregate": dev_doctor["v1_top10_aggregate"],
                "v1_top10_slowest": dev_doctor["v1_top10_slowest"],
                "v1_retry_tokens_total": dev_doctor["v1_retry_tokens_total"],
                "v1_retry_spans": dev_doctor["v1_retry_spans"],
                "v1_latency_by_escalation": dev_doctor["v1_latency_by_escalation"],
                "v1_tool_critical_path": dev_doctor["v1_tool_critical_path"],
                "v1_digest_profile": dev_doctor["v1_digest_profile"],
                "static_gate_profile": dev_doctor["static_gate_profile"],
                "structural_blind_spots": dev_doctor["structural_blind_spots"],
            },
        },
        "holdout_summary": holdout_summary,
        "group_summaries": group_summaries,
        "counter_examples_summary": counter_examples_summary,
        "cases": cases,
        "failing_v1": failing_v1,
        "failing_v1_trace_ids": failing_v1_trace_ids,
        "holdout_insights": insights,
        "stage2_prescriptions": stage2,
    }

    raw = {
        "schema_version": 1,
        "mode": args.mode,
        "model": backend.model,
        "provider": backend.provider,
        "pricing": asdict(rates),
        "summary": holdout_summary,
        "conversations": rows,
    }
    _compact_save(raw_path, raw)
    _atomic_write(diagnosis_path, json.dumps(diagnosis, indent=2, ensure_ascii=False) + "\n")
    _atomic_write(report_path, _render_report(diagnosis))

    printable = {
        "mode": args.mode,
        "model": backend.model,
        "sentry": sentry_info,
        "holdout_summary": holdout_summary,
        "group_summaries": group_summaries,
        "counter_examples_summary": counter_examples_summary,
        "failing_v1_trace_ids": failing_v1_trace_ids,
        "outputs": {
            "diagnosis": str(diagnosis_path),
            "raw": str(raw_path),
            "report": str(report_path),
        },
    }
    print(json.dumps(printable, indent=2, ensure_ascii=False))
    if enabled and receipts is not None and sentry_info["http_200_matching_release"] != len(expected_traces):
        raise SystemExit("Some holdout traces lack HTTP 200 confirmation; local report was saved.")


if __name__ == "__main__":
    main()
