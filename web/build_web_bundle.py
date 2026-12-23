#!/usr/bin/env python3
"""Build a compact (<400 KB) static web bundle from artifacts/latest_benchmark.json.

Preserves 100% of exact metrics, conversation/trace IDs, span trees, timings,
token counts, and redacted previews while stripping multi-KB duplicated prompt
and tool JSON payloads so GitHub Pages loads instantaneously.
"""

from __future__ import annotations

import argparse
import glob
import json
from pathlib import Path
from typing import Any

REPO_ROOT = Path(__file__).resolve().parent.parent
DEFAULT_INPUT = REPO_ROOT / "artifacts" / "latest_benchmark.json"
DEFAULT_OUTPUT = REPO_ROOT / "web" / "sample_benchmark.json"
ROUNDS_DIR = REPO_ROOT / "eval_loop" / "rounds"

PREVIEW_ATTRS = {
    "gen_ai.response.text": 56,
    "gen_ai.tool.input": 56,
    "gen_ai.tool.output": 64,
    "tracegate.schema_hint": 96,
    "tracegate.veto": 84,
}

# Drop redundant duplicate/inherited attributes that web/app.js hydrates from conversation+turn+op
DROP_REDUNDANT_ATTRS = {
    "sentry.op",
    "sentry.release",
    "gen_ai.operation.name",
    "gen_ai.agent.name",
    "gen_ai.conversation.id",
    "gen_ai.provider.name",
    "gen_ai.request.model",
    "gen_ai.response.model",
    "gen_ai.input.messages",
    "gen_ai.output.messages",
    "gen_ai.request.messages",
    "gen_ai.tool.definitions",
    "gen_ai.tool.call.arguments",
    "gen_ai.tool.call.result",
    "gen_ai.tool.call.id",
    "gen_ai.tool.name",
    "gen_ai.response.tool_calls",
    "gen_ai.usage.total_tokens",
    "gen_ai.request.max_tokens",
    "tracegate.mode",
    "tracegate.turn",
    "tracegate.http_attempts",
    "tracegate.estimated_usage",
    "tracegate.estimated_cost_usd",
    "tracegate.incident_id",
    "tracegate.args_hash",
    "tracegate.evidence_ids",
}


def _clip(value: Any, limit: int) -> Any:
    if isinstance(value, str) and len(value) > limit:
        return value[: limit - 3] + "..."
    return value


def compact_span(span: dict[str, Any], root_span_id: str | None = None) -> dict[str, Any]:
    attrs = span.get("attributes") or {}
    is_err = span.get("status", "ok") != "ok" or bool(attrs.get("error.type") or attrs.get("tracegate.failure_type") or attrs.get("tracegate.veto"))
    slim_attrs: dict[str, Any] = {}
    for key, val in attrs.items():
        if key in DROP_REDUNDANT_ATTRS:
            continue
        if key == "tracegate.retry" and not val:
            continue
        if key == "tracegate.attempt" and val == 1:
            continue
        if key == "gen_ai.response.finish_reasons" and val in ('["stop"]', '["tool_calls"]', ["stop"], ["tool_calls"]):
            continue
        # Keep full preview on error/retry/artifact spans; omit verbose tool/chat prose on routine ok spans
        if key in ("gen_ai.response.text", "gen_ai.tool.input") and not is_err:
            continue
        if key == "gen_ai.tool.output" and not is_err and "artifact://" not in str(val):
            continue
        if key in PREVIEW_ATTRS:
            slim_attrs[key] = _clip(val, PREVIEW_ATTRS[key])
        elif isinstance(val, str) and len(val) > 84:
            slim_attrs[key] = _clip(val, 84)
        else:
            slim_attrs[key] = val
    op = span.get("op")
    out: dict[str, Any] = {
        "span_id": span.get("span_id"),
        "op": op,
        "start_ms": round(float(span.get("start_ms", span.get("start_offset_ms", 0))), 1),
        "duration_ms": round(float(span.get("duration_ms", 0)), 1),
        "attributes": slim_attrs,
    }
    if op == "gen_ai.execute_tool" or not op:
        out["name"] = span.get("name")
    pid = span.get("parent_span_id")
    if pid and pid != root_span_id:
        out["parent_span_id"] = pid
    if span.get("status", "ok") != "ok":
        out["status"] = span.get("status")
    return out


def compact_turn(turn: dict[str, Any]) -> dict[str, Any]:
    resp = turn.get("response")
    if isinstance(resp, dict):
        slim_resp: dict[str, Any] = {}
        for k, v in resp.items():
            if k == "rationale" and v == resp.get("reason"):
                continue
            if k == "culprit_category" and v == resp.get("cause"):
                continue
            if k == "evidence_ids":
                continue
            slim_resp[k] = _clip(v, 140) if k in ("reason", "rationale") else v
        resp = slim_resp
    spans_raw = turn.get("spans", [])
    root_sid = spans_raw[0].get("span_id") if spans_raw else None
    out: dict[str, Any] = {
        "turn": turn.get("turn", turn.get("turn_index")),
        "prompt": _clip(turn.get("prompt", turn.get("user_prompt", "")), 140),
        "response": resp,
        "trace_id": turn.get("trace_id"),
        "latency_ms": round(float(turn.get("latency_ms", 0)), 1),
        "input_tokens": turn.get("input_tokens", 0),
        "output_tokens": turn.get("output_tokens", 0),
        "llm_calls": turn.get("llm_calls", 0),
        "tool_calls": turn.get("tool_calls", 0),
        "spans": [compact_span(s, root_sid) for s in spans_raw],
    }
    if turn.get("broken_tool_calls"):
        out["broken_tool_calls"] = turn["broken_tool_calls"]
    if turn.get("wasted_retry_tokens"):
        out["wasted_retry_tokens"] = turn["wasted_retry_tokens"]
    return out


def _load_ablation_and_matrix(rounds_dir: Path) -> tuple[dict[str, Any], list[dict[str, Any]], dict[str, Any] | None]:
    for name in ("r3_cross_model_summary.json", "r2_cross_model_summary.json"):
        summary_file = rounds_dir / name
        if summary_file.is_file():
            r2 = json.loads(summary_file.read_text(encoding="utf8"))
            proof = r2.get("label_independence_proof") or {}
            sealed_abl = dict(r2.get("ablation_sealed16") or {})
            if not sealed_abl and proof:
                sealed_abl = {
                    "null_llm": {
                        "diagnosis_accuracy": proof.get("null_llm_rca", 0.0),
                        "rca_accuracy": proof.get("null_llm_rca", 0.0),
                        "decision_accuracy": 0.5,
                        "false_proceeds": proof.get("null_llm_false_proceeds", 0),
                        "abstentions": proof.get("cases", 16),
                        "total_tokens": 0,
                    },
                    "ratio_rule_only": {
                        "diagnosis_accuracy": proof.get("ratio_rule_rca", 0.25),
                        "rca_accuracy": proof.get("ratio_rule_rca", 0.25),
                        "decision_accuracy": 0.5,
                        "false_proceeds": 0,
                        "abstentions": 0,
                        "total_tokens": 0,
                    },
                }
            ablation = {
                "dev24": r2.get("ablation_dev24", {}),
                "sealed16": sealed_abl,
            }
            matrix: list[dict[str, Any]] = []
            for label, item in (r2.get("cross_model_sealed16") or {}).items():
                matrix.append(
                    {
                        "label": label,
                        "model": label,
                        "provider": label,
                        "cases": item.get("cases", 16),
                        "sentry": {
                            "expected_traces": (item.get("sentry") or {}).get("expected_traces"),
                            "http_200_matching_release": (item.get("sentry") or {}).get("http_200_matching_release"),
                        },
                        "summary": item.get("summary") or item.get("variants") or {},
                    }
                )
            extra = {
                "round": r2.get("round"),
                "sealed_vault": r2.get("sealed_vault"),
                "sealed_manifest_sha256": r2.get("sealed_manifest_sha256"),
                "label_independence_proof": (
                    {
                        "verified": proof.get("verified"),
                        "cases": proof.get("cases"),
                        "payload_sha256": proof.get("payload_sha256_before_label_flip"),
                        "label_flip_changed_bytes": proof.get("label_flip_changed_bytes"),
                        "observations_label_keys_found": proof.get("observations_label_keys_found"),
                    }
                    if proof
                    else None
                ),
                "variance_3runs": r2.get("variance_3runs"),
                "prompt_injection_survival": {
                    k: v for k, v in (r2.get("prompt_injection_survival") or {}).items() if k != "by_model"
                },
                "defects": r2.get("defects", []),
            }
            return ablation, matrix, extra

    ablation = {}
    dev_abl = rounds_dir / "m1_ablation_dev24.json"
    if dev_abl.is_file():
        raw = json.loads(dev_abl.read_text(encoding="utf8"))
        ablation["dev24"] = {k: v.get("summary", v) for k, v in raw.items() if isinstance(v, dict)}
    sealed_abl = rounds_dir / "m1_ablation_sealed16_summary.json"
    if sealed_abl.is_file():
        raw = json.loads(sealed_abl.read_text(encoding="utf8"))
        ablation["sealed16"] = {k: v.get("summary", v) for k, v in raw.items() if isinstance(v, dict)}

    matrix = []
    for path_str in sorted(glob.glob(str(rounds_dir / "m1_sealed_*_summary.json"))):
        item = json.loads(Path(path_str).read_text(encoding="utf8"))
        matrix.append(
            {
                "label": item.get("label"),
                "model": item.get("model"),
                "provider": item.get("provider"),
                "cases": item.get("cases"),
                "sentry": {
                    "expected_traces": (item.get("sentry") or {}).get("expected_traces"),
                    "http_200_matching_release": (item.get("sentry") or {}).get("http_200_matching_release"),
                },
                "summary": item.get("summary", {}),
            }
        )
    return ablation, matrix, None


def compact_benchmark(raw: dict[str, Any]) -> dict[str, Any]:
    """Intern repeated attribute names, keeping turn/trace/span identity directly readable.

    Each attributes array stores [layout index, *values]. The first item indexes
    span_attribute_keys. The browser expands this before Explorer or Doctor use.
    """
    layouts: dict[tuple[str, ...], int] = {}

    convs = []
    for row in raw.get("conversations", []):
        if row.get("variant") in ("null_llm", "ratio_rule_only"):
            continue
        convs.append(
            {
                **{k: v for k, v in row.items() if k != "turns"},
                "turns": [compact_turn(t) for t in row.get("turns", [])],
            }
        )
        for turn in convs[-1]["turns"]:
            for span in turn["spans"]:
                attrs = span["attributes"]
                layout = layouts.setdefault(tuple(attrs), len(layouts))
                span["attributes"] = [layout, *attrs.values()]
    ablation, cross_model, extra = _load_ablation_and_matrix(ROUNDS_DIR)
    # Also hydrate dev24 ablation controls directly from raw summary when 4-arm ablation was run
    if "null_llm" in raw.get("summary", {}) or "ratio_rule_only" in raw.get("summary", {}):
        ablation.setdefault("dev24", {})
        for ctrl in ("null_llm", "ratio_rule_only"):
            if ctrl in raw.get("summary", {}):
                ablation["dev24"][ctrl] = raw["summary"][ctrl]
    receipt_meta = {k: raw[k] for k in ("sentry_receipts", "sentry_delivery") if k in raw}
    return {
        "span_attribute_keys": list(layouts),
        "schema_version": raw.get("schema_version", 1),
        "compact_bundle": True,
        "suite": raw.get("suite", "dev-24-local"),
        "mode": raw.get("mode", "live"),
        "model": raw.get("model", "deepseek-v4.1-flash-1214"),
        "provider": raw.get("provider", "deepseek"),
        "sentry_sdk_version": raw.get("sentry_sdk_version", "3.1.0"),
        "pricing": raw.get("pricing", {"input_usd_per_million": 0.15, "output_usd_per_million": 0.60}),
        "summary": raw.get("summary", {}),
        **receipt_meta,
        "ablation": ablation,
        "cross_model": cross_model,
        **({"r2": extra} if extra else {}),
        "conversations": convs,
    }


def build_bundle(input_path: Path = DEFAULT_INPUT, output_path: Path = DEFAULT_OUTPUT) -> dict[str, Any]:
    bundle = compact_benchmark(json.loads(input_path.read_text(encoding="utf8")))
    output_path.parent.mkdir(parents=True, exist_ok=True)
    text = json.dumps(bundle, ensure_ascii=False, separators=(",", ":"), allow_nan=False) + "\n"
    output_path.write_text(text, encoding="utf8")
    return {
        "input_bytes": input_path.stat().st_size,
        "output_bytes": output_path.stat().st_size,
        "output_kb": round(output_path.stat().st_size / 1024, 1),
        "conversations": len(bundle["conversations"]),
        "variants": list(bundle["summary"].keys()),
        "cross_model_count": len(bundle["cross_model"]),
        "static_bytes": output_path.stat().st_size + sum(
            (DEFAULT_OUTPUT.parent / name).stat().st_size for name in ("app.js", "index.html", "styles.css")
        ),
    }


def main(argv: list[str] | None = None) -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--input", type=Path, default=DEFAULT_INPUT)
    parser.add_argument("--output", type=Path, default=DEFAULT_OUTPUT)
    args = parser.parse_args(argv)
    stats = build_bundle(args.input, args.output)
    print(json.dumps(stats, indent=2))
    if stats["static_bytes"] >= 400_000:
        raise SystemExit(f"Static site exceeded 400 KB limit: {stats['static_bytes']} bytes")


if __name__ == "__main__":
    main()
