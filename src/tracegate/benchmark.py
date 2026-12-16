"""Paired benchmark execution and metrics derived from recorded model usage."""

import asyncio
import math
import statistics
import time
from dataclasses import asdict
from uuid import uuid4

import sentry_sdk

from .agents import AGENTS, VARIANTS, Agent
from .llm import Live, Rates, Replay
from .scenarios import INCIDENTS
from .telemetry import RELEASES


def summarize(variant, conversations, rates):
    rows = [c for c in conversations if c["variant"] == variant]
    turns = [t for row in rows for t in row["turns"]]
    resolved = sum(c["rca_correct"] for c in rows)
    times = sorted(t["latency_ms"] for t in turns)
    inputs = sum(t["input_tokens"] for t in turns)
    outputs = sum(t["output_tokens"] for t in turns)
    cost = rates.cost(inputs, outputs)
    return {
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
        return tuple(AGENTS)  # Preserve the original paired benchmark by default.
    if variant == "all":
        return tuple(VARIANTS)
    for name in VARIANTS:
        if variant in (name, name.split("_")[0]):
            return (name,)
    raise ValueError("Unknown benchmark variant")


async def benchmark(
    backend: Live | Replay, limit: int = 24, rates: Rates = Rates(), *, variant: str | None = None
) -> dict:
    if not 1 <= limit <= len(INCIDENTS):
        raise ValueError("limit must be between 1 and 24")
    variants = select_variants(variant)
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
                    "incident_id": inc.id,
                    "service": inc.service,
                    "title": inc.symptom,
                    "severity": inc.severity,
                    "difficulty": inc.difficulty,
                    "expected_rca": inc.expected_rca,
                    "predicted_rca": agent.prior,
                    "candidates": inc.causes,
                    "rca_correct": agent.prior == inc.expected_rca,
                    "turns": turns,
                }
            )
        return rows

    pairs = await asyncio.gather(*(run_pair(inc) for inc in INCIDENTS[:limit]))
    rows = [row for pair in pairs for row in pair]
    return {
        "schema_version": 1,
        "mode": backend.mode,
        "model": backend.model,
        "provider": backend.provider,
        "sentry_sdk_version": sentry_sdk.VERSION,
        "pricing": asdict(rates),
        "summary": {v: summarize(v, rows, rates) for v in variants},
        "conversations": rows,
    }
