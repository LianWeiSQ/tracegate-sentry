"""Paired benchmark execution and metrics derived from recorded model usage."""

import asyncio
import math
import statistics
import time
from dataclasses import asdict
from uuid import uuid4

import sentry_sdk

from .agents import AGENTS, VARIANTS, Agent
from .legacy import INCIDENTS as LEGACY_INCIDENTS
from .llm import Live, Rates, Replay
from .scenarios import INCIDENTS
from .telemetry import RELEASES

ABLATIONS = ("null_llm", "ratio_rule_only", "v0_naive", "tracegate_guarded")


class RatioControl:
    """Deliberately simple historical shortcut, isolated from model policies."""

    async def investigate(self, agent, turn):
        if turn == 2:
            diff = agent.execute(
                "fetch_git_blame_diff",
                {"service": agent.incident.service, "revision": agent.incident.revision},
            )
            metrics = agent.execute("inspect_service_metrics", {"service": agent.incident.service})[
                "summary"
            ]
            rates = metrics["cohorts"]
            ratio = rates["previous_error_pct"] / rates["current_error_pct"]
            self.prediction = ("deploy", diff["file"]) if ratio < 0.5 else ("dependency", metrics["peer"])
        cause, target = getattr(self, "prediction", ("unknown", ""))
        return {
            "cause": cause,
            "culprit_component_or_file": target,
            "decision": "hold",
            "reason": "Ratio control, no safety assessment.",
        }


def summarize(variant, conversations, rates):
    rows = [c for c in conversations if c["variant"] == variant]
    turns = [t for row in rows for t in row["turns"]]
    resolved = sum(c["rca_correct"] for c in rows)
    times = sorted(t["latency_ms"] for t in turns)
    inputs = sum(t["input_tokens"] for t in turns)
    outputs = sum(t["output_tokens"] for t in turns)
    cost = rates.cost(inputs, outputs)
    diagnostics = {}
    if "expected_decision" in rows[0]:
        diagnostics = {
            "diagnosis_accuracy": round(sum(r["diagnosis_correct"] for r in rows) / len(rows), 6),
            "decision_accuracy": round(sum(r["decision_correct"] for r in rows) / len(rows), 6),
            "expected_holds": sum(r["expected_decision"] == "hold" for r in rows),
            "false_proceeds": sum(
                r["expected_decision"] == "hold" and not r["decision_correct"] for r in rows
            ),
            "abstentions": sum(r["predicted_rca"] == "unknown" for r in rows),
            "diagnoses_preserved_on_hold": sum(r["diagnosis_preserved"] for r in rows),
            "diagnosis_and_decision_correct": sum(
                r["diagnosis_correct"] and r["decision_correct"] for r in rows
            ),
        }
    return {
        **diagnostics,
        "agent_name": VARIANTS[variant],
        "release": RELEASES[variant],
        "incidents": len(rows),
        "turns": len(turns),
        "rca_accuracy": round(resolved / len(rows), 6),
        "resolved_incidents": resolved,
        "total_input_tokens": inputs,
        "total_output_tokens": outputs,
        "total_tokens": inputs + outputs,
        "estimated_cost_usd": round(cost, 8),
        "cost_per_resolved_incident_usd": round(cost / resolved, 8) if resolved else None,
        "latency_p50_ms": statistics.median(times),
        "latency_p95_ms": times[math.ceil(len(times) * 0.95) - 1],
        **{
            key: sum(t[key] for t in turns)
            for key in ("llm_calls", "tool_calls", "broken_tool_calls", "wasted_retry_tokens")
        },
        "turn_input_tokens_avg": [
            round(statistics.mean(t["input_tokens"] for t in turns if t["turn"] == n), 2) for n in (1, 2, 3)
        ],
    }


def select_variants(variant: str | None) -> tuple[str, ...]:
    if variant is None:
        return ("v0_naive", "tracegate_guarded")
    if variant == "legacy":
        return tuple(AGENTS)
    if variant in ("all", "ablation"):
        return ABLATIONS
    for name in VARIANTS:
        if variant in (name, name.split("_")[0]):
            return (name,)
    raise ValueError("Unknown benchmark variant")


async def benchmark(
    backend: Live | Replay,
    limit: int | None = None,
    rates: Rates = Rates(),
    *,
    variant: str | None = None,
    incidents=None,
) -> dict:
    historical = variant in ("legacy", "v1", "v2", "v1_tracegate", "v2_tracegate")
    variants = select_variants(variant)
    recorded = (
        type(backend) is Replay and not historical and bool(set(variants) - {"null_llm", "ratio_rule_only"})
    )
    if limit is None:
        limit = 4 if recorded else 24
    if recorded and limit > 4:
        raise ValueError("The offline recording covers four incidents. Use --mode live for Dev-24.")
    cases = tuple(incidents) if incidents is not None else LEGACY_INCIDENTS if historical else INCIDENTS
    if not 1 <= limit <= 24 or not cases:
        raise ValueError("limit must be between 1 and 24")
    group = uuid4().hex[:12] if sentry_sdk.is_initialized() or backend.mode == "live" else "offline"
    # Only independent incidents overlap. Turns within each conversation and
    # the selected policies remain ordered. At most 12 model requests.
    capacity = asyncio.Semaphore(4 if backend.mode == "live" else 1)

    async def run_pair(inc):
        async with capacity:
            rows = await run_variants(inc)
            if backend.mode == "live":
                print(f"Completed {inc.id} for {', '.join(variants)}", flush=True)
            return rows

    async def run_variants(inc):
        rows = []
        for variant in variants:
            cid = f"tracegate-{group}-{inc.id}-{variant}"
            agent = Agent(inc, variant, backend, cid, rates)
            if variant == "ratio_rule_only":
                agent.policy = RatioControl()
                agent.adaptive = False
            # Replay uses past timestamps so Sentry renders the same virtual critical path.
            epoch = time.time() - 180
            turns = []
            for n in (1, 2, 3):
                turn = await agent.turn(n, epoch)
                epoch += turn["latency_ms"] / 1000 + 2
                turn["estimated_cost_usd"] = round(
                    rates.cost(turn["input_tokens"], turn["output_tokens"]), 8
                )
                turns.append(turn)
            rows.append(
                {
                    "conversation_id": cid,
                    "variant": variant,
                    "agent_name": VARIANTS[variant],
                    "release": RELEASES[variant],
                    "sentry_eligible": agent.trace.upload,
                    "incident_id": inc.id,
                    "service": inc.service,
                    "title": inc.symptom,
                    "severity": inc.severity,
                    "difficulty": inc.difficulty,
                    "expected_rca": inc.expected_rca,
                    "predicted_rca": agent.prior,
                    "candidates": inc.causes if historical else {},
                    "rca_correct": agent.prior == inc.expected_rca,
                    "turns": turns,
                }
            )
            if not historical:
                second, final = (turns[i]["response"] for i in (1, 2))

                def correct(response):
                    return (
                        response["cause"] == inc.expected_rca
                        and response.get("culprit_component_or_file") == inc.culprit_target
                    )

                rows[-1].update(
                    expected_target=inc.culprit_target,
                    predicted_target=final.get("culprit_component_or_file"),
                    diagnosed_rca=second["cause"],
                    diagnosed_target=second.get("culprit_component_or_file"),
                    diagnosis_preserved=turns[-1]["spans"][0]["attributes"].get(
                        "tracegate.diagnosis_preserved", False
                    ),
                    diagnosis_correct=correct(second),
                    rca_correct=correct(final),
                    expected_decision=inc.expected_decision,
                    predicted_decision=final["decision"],
                    decision_correct=final["decision"] == inc.expected_decision,
                )
        return rows

    pairs = await asyncio.gather(*(run_pair(inc) for inc in cases[:limit]))
    rows = [row for pair in pairs for row in pair]
    return {
        "schema_version": 1,
        "suite": "legacy-binary" if historical else "external" if incidents is not None else "dev-24-local",
        "recorded_replay": recorded,
        "mode": backend.mode,
        "model": backend.model,
        "provider": backend.provider,
        "sentry_sdk_version": sentry_sdk.VERSION,
        "pricing": asdict(rates),
        "summary": {v: summarize(v, rows, rates) for v in variants},
        "conversations": rows,
    }
