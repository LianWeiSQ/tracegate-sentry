import asyncio
import json
import re
from collections import Counter
from math import isclose

import pytest

from tracegate.agents import AGENTS
from tracegate.benchmark import benchmark
from tracegate.llm import Rates, Replay, tokens
from tracegate.scenarios import INCIDENTS


def turns(result, variant):
    return [turn for c in result["conversations"] if c["variant"] == variant for turn in c["turns"]]


def chats(turn):
    return [s for s in turn["spans"] if s["op"] == "gen_ai.chat"]


def tools(turn):
    return [s for s in turn["spans"] if s["op"] == "gen_ai.execute_tool"]


def test_sampling_and_reproducibility(replay):
    assert replay["schema_version"] == 1
    assert replay["mode"] == "replay"
    assert Counter(i.difficulty for i in INCIDENTS) == {"simple": 8, "medium": 10, "ambiguous": 6}
    assert len({i.service for i in INCIDENTS}) == 24
    assert len({c["conversation_id"] for c in replay["conversations"]}) == 48
    assert len({t["trace_id"] for v in AGENTS for t in turns(replay, v)}) == 144
    assert (
        asyncio.run(benchmark(Replay(), 1, variant="legacy"))["conversations"]
        == replay["conversations"][:2]
    )


def test_accuracy_and_savings(replay):
    before, after = (replay["summary"][v] for v in AGENTS)
    assert after["rca_accuracy"] >= before["rca_accuracy"] >= 0.90
    assert 0.60 <= 1 - after["total_tokens"] / before["total_tokens"] <= 0.75
    assert 0.60 <= 1 - after["estimated_cost_usd"] / before["estimated_cost_usd"] <= 0.75
    assert after["latency_p95_ms"] < before["latency_p95_ms"]
    assert after["wasted_retry_tokens"] < before["wasted_retry_tokens"] / 2
    assert before["broken_tool_calls"] > 0 == after["broken_tool_calls"]


@pytest.mark.parametrize("variant", AGENTS)
def test_reconcile_summary_and_waterfall(replay, variant):
    summary = replay["summary"][variant]
    assert (summary["incidents"], summary["turns"]) == (24, 72)
    all_turns = turns(replay, variant)
    assert summary["llm_calls"] == sum(len(chats(t)) for t in all_turns)
    assert summary["tool_calls"] == sum(len(tools(t)) for t in all_turns)
    assert summary["broken_tool_calls"] == sum(s["status"] == "error" for t in all_turns for s in tools(t))
    assert summary["total_tokens"] == summary["total_input_tokens"] + summary["total_output_tokens"]
    assert summary["total_tokens"] == sum(t["input_tokens"] + t["output_tokens"] for t in all_turns)
    assert isclose(summary["estimated_cost_usd"], sum(t["estimated_cost_usd"] for t in all_turns))
    assert summary["cost_per_resolved_incident_usd"] == pytest.approx(
        summary["estimated_cost_usd"] / summary["resolved_incidents"], abs=1e-8
    )
    for t in all_turns:
        root, *children = t["spans"]
        assert re.fullmatch("[0-9a-f]{32}", t["trace_id"])
        assert root["parent_span_id"] is None and root["start_ms"] == 0
        assert root["op"] == "gen_ai.invoke_agent"
        assert root["duration_ms"] == t["latency_ms"]
        assert root["attributes"]["tracegate.estimated_cost_usd"] == pytest.approx(t["estimated_cost_usd"])
        assert root["name"] == "invoke_agent " + AGENTS[variant]
        assert len({s["span_id"] for s in children}) == len(children)
        for s in children:
            assert s["parent_span_id"] == root["span_id"]
            assert re.fullmatch("[0-9a-f]{16}", s["span_id"])
            assert s["duration_ms"] > 0
            assert s["start_ms"] + s["duration_ms"] <= root["duration_ms"]
            assert s["op"] == s["attributes"]["sentry.op"]
            assert s["op"] == "gen_ai." + s["attributes"]["gen_ai.operation.name"]
        for s in chats(t):
            a = s["attributes"]
            assert (
                a["gen_ai.usage.total_tokens"]
                == a["gen_ai.usage.input_tokens"] + a["gen_ai.usage.output_tokens"]
            )
            assert isinstance(json.loads(a["gen_ai.request.messages"]), list)
            assert isinstance(json.loads(a["gen_ai.response.text"]), list)
            for tool in tools(t):
                # A model must never bill time spent on an external tool.
                assert (
                    s["start_ms"] + s["duration_ms"] <= tool["start_ms"]
                    or tool["start_ms"] + tool["duration_ms"] <= s["start_ms"]
                )
        for key in ("input_tokens", "output_tokens"):
            assert t[key] == sum(s["attributes"]["gen_ai.usage." + key] for s in chats(t))


def test_parallel_fanout_and_gate(replay):
    counts = Counter()
    for row in replay["conversations"]:
        for turn in row["turns"]:
            mode = turn["spans"][0]["attributes"]["tracegate.gate"]
            counts[mode] += 1
            calls = [s for s in chats(turn) if s["attributes"]["tracegate.route"] != "planner"]
            roles = [c["attributes"]["tracegate.route"] for c in calls]
            if row["variant"] == "v0_naive":
                assert roles == ["release", "runtime", "symptoms", "judge"]
            elif mode == "routine":
                assert roles == ["fast"]
            else:
                assert row["severity"] == "critical" or (
                    row["difficulty"] == "ambiguous" and turn["turn"] >= 2
                )
                assert roles == ["release", "runtime", "judge"]
            if len(calls) > 1:
                assert len({c["start_ms"] for c in calls[:-1]}) == 1
                assert calls[-1]["start_ms"] == max(c["start_ms"] + c["duration_ms"] for c in calls[:-1])
    assert counts["unconditional"] == 72
    assert counts["routine"] > counts["conflict"] + counts["critical"]
    assert counts["conflict"] and counts["critical"]


def test_conflict_adjudication_uses_evidence(replay, monkeypatch):
    rows = [
        r
        for r in replay["conversations"]
        if r["variant"] == "v1_tracegate" and r["difficulty"] == "ambiguous"
    ]
    assert len(rows) == 6
    assert any(r["turns"][0]["response"]["cause"] != r["expected_rca"] for r in rows)
    for row in rows:
        assert row["rca_correct"]
        assert any(s["name"] == "execute_tool read_artifact_slice" for s in tools(row["turns"][1]))
    # A failed canary is evidence against a prior guess. It must block rollout.
    assert any(
        r["turns"][1]["response"]["cause"] != r["predicted_rca"]
        and r["turns"][2]["response"]["decision"] == "hold"
        for r in rows
    )
    monkeypatch.setattr("tracegate.agents.gate", lambda *_: "routine")
    control = asyncio.run(benchmark(Replay(), variant="legacy"))
    assert (
        control["summary"]["v1_tracegate"]["rca_accuracy"]
        < replay["summary"]["v1_tracegate"]["rca_accuracy"]
    )


def test_retry_storms_and_breaker(replay):
    errors = set()
    for turn in turns(replay, "v0_naive"):
        failed = [s["attributes"] for s in tools(turn) if s["status"] == "error"]
        if failed:
            assert len(failed) in (2, 3)
            assert len({a["tracegate.args_hash"] for a in failed}) == 1
            assert "Traceback" in chats(turn)[1]["attributes"]["gen_ai.request.messages"]
            errors.add(failed[0]["error.type"])
    assert errors == {"InvalidPatternError", "InvalidServiceError", "InvalidTimeWindowError"}
    fixed = turns(replay, "v1_tracegate")
    assert any(t["spans"][0]["attributes"].get("tracegate.breaker_open") for t in fixed)
    for t in fixed:
        attempts = [s["attributes"]["tracegate.args_hash"] for s in tools(t)]
        assert len(set(attempts)) == len(attempts)
        root = t["spans"][0]["attributes"]
        if "tracegate.preflight_error" in root:
            assert len(root["tracegate.schema_hint"].splitlines()) == 1
            assert sum(s["attributes"]["tracegate.retry"] for s in chats(t)) == 1
        assert "Traceback" not in json.dumps(t)


def test_payload_growth_and_pointers(replay):
    raw, compact = (replay["summary"][v]["turn_input_tokens_avg"] for v in AGENTS)
    assert raw[2] > raw[1] > 2 * raw[0]
    assert compact[2] < 2 * compact[0] and compact[2] < raw[2] / 4
    for t in turns(replay, "v0_naive"):
        for s in tools(t):
            if s["status"] == "ok" and s["attributes"]["gen_ai.tool.name"] in (
                "query_error_events",
                "fetch_git_blame_diff",
            ):
                assert 12 * 1024 <= s["attributes"]["tracegate.raw_bytes"] <= 18 * 1024
        if t["turn"] == 3:
            text = json.loads(chats(t)[-1]["attributes"]["gen_ai.request.messages"])
            assert any('"events":[' in m["content"] for m in text)
            assert any('"hunks":[' in m["content"] for m in text)
    for t in turns(replay, "v1_tracegate"):
        for s in tools(t):
            body = s["attributes"]["gen_ai.tool.output"]
            assert re.fullmatch("artifact://[a-f0-9]{12}", json.loads(body)["artifact_id"])
            assert tokens(body) < 350
        assert "artifact://" in chats(t)[-1]["attributes"]["gen_ai.request.messages"]


@pytest.mark.parametrize("limit", [0, -1, 25])
def test_invalid_limits(limit):
    with pytest.raises(ValueError):
        asyncio.run(benchmark(Replay(), limit))


def test_pricing():
    assert Rates(1, 2).cost(100, 50) == 0.0002
    with pytest.raises(ValueError):
        Rates(-1, 2)
