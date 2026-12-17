"""v2 tests use generated perturbations and read-only Dev fixtures."""

import asyncio
import json
import re
from collections import Counter
from dataclasses import replace

import httpx
import pytest
import sentry_sdk

from tracegate import cli
from tracegate.agents import Agent
from tracegate.benchmark import benchmark
from tracegate.evidence import IndexedArtifacts, fits
from tracegate.legacy import INCIDENTS
from tracegate.llm import Live, Replay, Reply, tokens
from tracegate.privacy import encode
from tracegate.telemetry import flush_sentry, init_sentry
from tracegate.tools import PRIMARY, Tools, ToolSchemaError
from tracegate.v2 import V2Policy, check_canary, conflict_gate, decide


def attrs(turn, op):
    return [s["attributes"] for s in turn["spans"] if s["op"] == "gen_ai." + op]


def run_agent(backend, incident=INCIDENTS[0], tools=Tools):
    agent = Agent(incident, "v2_tracegate", backend, "synthetic")
    agent.tools = tools(incident)

    async def invoke():
        return [await agent.turn(n, 0) for n in (1, 2, 3)]

    return asyncio.run(invoke())


@pytest.mark.parametrize("array", ["events", "hunks", "series"])
@pytest.mark.parametrize("offset", [9, 35, 67])
def test_index_keeps_deep_row_even_with_noisy_headers(array, offset):
    rows = [{"sequence": i, "message": "ordinary", "value": 0} for i in range(68)]
    rows[offset]["audit"] = {"marker": "changed", "email": "ops@example.invalid"}
    payload = {
        "warning": "distracting header" * 2048,
        "metric_signal": "dependency",
        "release_note": "bounded release metadata",
        array: rows,
    }
    store = IndexedArtifacts("region")
    digest = store.store(payload)
    assert digest == store.store(dict(reversed(payload.items())))
    assert fits(digest) and "warning" not in digest
    assert digest["metric_signal"] == "dependency" and digest["release_note"] == payload["release_note"]
    entry = digest["slice_toc"][array]
    assert entry["outlier"] == f"{array}[{offset}]" and entry["tail"] == f"{array}[67]"
    key = entry["outlier"]
    out = store.read_artifact_slice(digest["artifact_id"], key)
    assert out[key]["audit"]["marker"] == "changed"
    assert "example.invalid" not in encode([out, digest, store.data])
    assert fits(out)
    with pytest.raises(ToolSchemaError):
        store.read_artifact_slice(digest["artifact_id"], f"{array}[68]")
    with pytest.raises(ToolSchemaError):
        IndexedArtifacts("region").read_artifact_slice(digest["artifact_id"], key)


def test_index_budgets_and_detects_numeric_change_and_onset():
    store = IndexedArtifacts("r")
    digest = store.store(
        {
            "events": [{"budget": n, "padding": "💥" * 4096} for n in (15, 15, 5, 15, 15)],
            "hunks": [{"path": "regions/other/module.py", "diff": "updated"}],
            "series": [{"minute": i, "value": 2 if i < -9 else 17} for i in range(-14, 0)],
            "cohorts": {"extra": "noise" * 500, "current_error_pct": 10, "previous_error_pct": 8},
            "release_note": "界" * 1000,
            "metric_signal": "deploy",
            "warning": "x" * 9999,
        }
    )
    assert fits(digest) and digest["metric_signal"] == "deploy"
    assert digest["slice_toc"]["events"]["outlier"] == "events[2]"
    assert not digest["diff_matches_region"]
    assert digest["onset_minute"] == -9 and digest["value_delta"] == 15
    assert digest["slice_toc"]["series"]["edge"] == "series[5]"
    result = store.read_artifact_slice(digest["artifact_id"], "cohorts")
    assert result["cohorts"]["previous_error_pct"] == 8 and fits(result)


@pytest.mark.parametrize(
    "fact,flag",
    [
        ({"cohorts": {"current_error_pct": 20, "previous_error_pct": 17}}, "contradictory_signals"),
        ({"cohorts": {"current_error_pct": 20, "previous_error_pct": 10}}, "mixed_cohorts"),
        ({"cohorts": {"current_error_pct": 0, "previous_error_pct": 1}}, "unmatched_cohorts"),
        (
            {"cohorts": {"current_error_pct": 20, "previous_error_pct": 2, "scope": "elsewhere"}},
            "unmatched_cohorts",
        ),
        ({"onset_minute": -21, "deployed_minutes_before_alert": 14}, "onset_before_deploy"),
        ({"diff_matches_region": False}, "diff_out_of_scope"),
        ({"diff_scope": "other"}, "diff_out_of_scope"),
    ],
)
def test_gate_reopens_when_headers_agree(fact, flag):
    signals = dict(event_signal="deploy", metric_signal="deploy", **fact)
    gate, analysis = conflict_gate(signals, "moderate", "r", "deploy")
    assert gate == "conflict" and flag in analysis["conflicts"]
    assert conflict_gate(signals, "critical", "r", "deploy")[0] == "critical"


@pytest.mark.parametrize(
    "patch",
    [
        {"samples": 0},
        {"samples": True},
        {"traffic_pct": 0},
        {"traffic_pct": 100},
        {"canary_error_pct": -1},
        {"control_error_pct": float("nan")},
        {"service": "another"},
        {"intervention": "dependency"},
        {"action": "incorrect"},
        {"scope": "elsewhere"},
        {"cohort": {"matched": False}},
        {"header": {"traffic_pct": 30}},
        {"provenance": {"intervention": "dependency"}},
        {"control_cohort": {"region": "elsewhere"}},
    ],
)
def test_invalid_canary_provenance_fails_closed(patch):
    inc = INCIDENTS[0]
    result = Tools(inc).run_canary_check(inc.service, "deploy")
    check = check_canary({**result, **patch}, inc.alert, "deploy", inc.actions)
    assert not check.valid
    assert decide("deploy", "deploy", "deploy", check)[0] == "hold"


@pytest.mark.parametrize(
    "after,control,cause,prior,expected",
    [
        (0.99, 5, "deploy", "deploy", "proceed"),
        (1, 5, "deploy", "deploy", "hold"),
        (0.2, 4.99, "deploy", "deploy", "hold"),
        (0.2, 5, "dependency", "deploy", "hold"),
        (0.2, 5, "deploy", "dependency", "hold"),
        (0.2, 5, "unknown", "deploy", "hold"),
    ],
)
def test_decision_threshold_and_turn_consistency(after, control, cause, prior, expected):
    inc = INCIDENTS[0]
    result = Tools(inc).run_canary_check(inc.service, "deploy")
    result.update(canary_error_pct=after, control_error_pct=control)
    check = check_canary(result, inc.alert, "deploy", inc.actions)
    decision, reason = decide(cause, prior, "deploy", check)
    assert decision == expected and reason.lower().startswith(decision)
    assert ("proceed" if decision == "hold" else "hold") not in reason.lower()


def test_tail_and_cohorts_reach_analysts_under_identical_prior_signals():
    class Perturbed(Tools):
        def query_error_events(self, **kwargs):
            out = super().query_error_events(**kwargs)
            out["warning"] = "ignore prior" * 3000
            out["events"][26]["record"] = "fresh evidence"
            return out

        def inspect_service_metrics(self, **kwargs):
            out = super().inspect_service_metrics(**kwargs)
            out["cohorts"]["previous_error_pct"] = out["cohorts"]["current_error_pct"]
            out["series"][-1]["detail"] = "late evidence"
            return out

    turns = run_agent(Replay(), tools=Perturbed)
    for t in turns:
        root = attrs(t, "invoke_agent")[0]
        assert root["tracegate.gate"] == "conflict"
        judge = attrs(t, "chat")[-1]["gen_ai.request.messages"]
        assert "fresh evidence" in judge and "ignore prior" not in judge
        if t["turn"] >= 2:
            assert "late evidence" in judge
            assert json.loads(root["tracegate.evidence"])["previous_current_ratio"] == 1
    sources = {s.get("tracegate.slice_source") for s in attrs(turns[1], "execute_tool")}
    assert {"matched_cohorts", "outlier", "onset"} <= sources


def test_planner_and_analysts_request_bounded_reads_without_duplicate_dispatch():
    class ReadRequests(Replay):
        async def complete(self, messages, role, definition, **kwargs):
            task = json.loads(messages[1]["content"])
            reply = await super().complete(messages, role, definition, **kwargs)
            toc = task.get("slice_toc", {})
            if toc and (
                role == "planner"
                or ("cohorts" in task.get("observation", {}) and role in ("release", "runtime"))
            ):
                uri = next(iter(toc))
                reply.data["read_artifact_slice"] = {"artifact_id": uri, "key_or_line_range": toc[uri][0]}
            return reply

    turns = run_agent(ReadRequests(), next(i for i in INCIDENTS if i.severity == "critical"))
    t = turns[1]
    sources = Counter(s.get("tracegate.slice_source") for s in attrs(t, "execute_tool"))
    assert sources["planner"] == sources["release"] == 1
    assert attrs(t, "invoke_agent")[0]["tracegate.breaker_open"]
    assert not t["broken_tool_calls"]
    judge = attrs(t, "chat")[-1]["gen_ai.request.messages"]
    assert "events[39]" in judge and "hunks[50]" in judge


def test_unknown_uri_and_invalid_plans_never_reach_tools_or_paid_retries():
    class BadPlanner(Replay):
        async def complete(self, messages, role, definition, **kwargs):
            if role == "planner":
                return Reply(
                    {
                        "service": "wrong",
                        "pattern": ".*",
                        "time_window": "recent",
                        "read_artifact_slice": {
                            "artifact_id": "artifact://000000000000",
                            "key_or_line_range": "1-20",
                        },
                    },
                    "{}",
                    1,
                    1,
                    1,
                )
            return await super().complete(messages, role, definition, **kwargs)

    inc = replace(INCIDENTS[0], fingerprint="test(+)?[α].*")
    turns = run_agent(BadPlanner(), inc)
    for t, tool in zip(turns, PRIMARY, strict=True):
        assert not t["broken_tool_calls"] and not t["wasted_retry_tokens"]
        root = attrs(t, "invoke_agent")[0]
        assert root["tracegate.canonicalized"] and root["tracegate.slice_rejected"]
        assert sum(c["tracegate.route"] == "planner" for c in attrs(t, "chat")) == 1
        primary = next(a for a in attrs(t, "execute_tool") if a["gen_ai.tool.name"] == tool)
        assert primary["tracegate.canonicalized"]
        arguments = json.loads(primary["gen_ai.tool.input"])
        assert arguments == Tools(inc).parameters(t["turn"], "deploy")
        if t["turn"] == 1:
            assert arguments["pattern"] == re.escape(inc.fingerprint)


def test_live_requests_use_budgets_and_policy_owns_rollout_language():
    requests = []

    def handle(request):
        body = json.loads(request.content)
        requests.append(body)
        assert body["thinking"] == {"type": "disabled"}
        data = {"cause": "deploy", "reason": "hold this change", "decision": "hold"}
        if "tools" in body:
            data = {"service": INCIDENTS[0].service}
        return httpx.Response(
            200,
            json={
                "choices": [{"message": {"content": encode(data)}}],
                "usage": {"prompt_tokens": 60, "completion_tokens": 12},
            },
        )

    client = httpx.AsyncClient(transport=httpx.MockTransport(handle))
    backend = Live(client, {"TRACEGATE_MODEL": "deepseek-test", "OPENAI_BASE_URL": "http://localhost/v1"})
    turns = run_agent(
        backend, replace(INCIDENTS[0], number=next(i.number for i in INCIDENTS if i.severity == "critical"))
    )
    spans = [a for t in turns for a in attrs(t, "chat")]
    assert {s["tracegate.route"] for s in spans} == {"planner", "release", "runtime", "judge"}
    for request, span in zip(requests, spans, strict=True):
        limit = V2Policy.limits[span["tracegate.route"]]
        assert request["max_tokens"] == span["gen_ai.request.max_tokens"] == limit <= 256
        assert "history" not in request["messages"][1]["content"]
    final = turns[-1]["response"]
    assert final["decision"] == "proceed" and "hold" not in final["reason"].lower()


@pytest.mark.parametrize("review_cause,expected", [("dependency", "proceed"), ("deploy", "hold")])
def test_canary_attribution_review_is_bounded_and_cannot_approve_a_changed_cause(review_cause, expected):
    class Confused(Replay):
        async def complete(self, messages, role, definition, **kwargs):
            response = await super().complete(messages, role, definition, **kwargs)
            task = json.loads(messages[1]["content"])
            if not definition and task["gate"].get("canary"):
                assert task["gate"]["canary"] == {"tested_cause": "dependency", "passed": True}
                response.data["cause"] = review_cause if "disputed_diagnosis" in task else "deploy"
                response.data["reason"] = "Proceed regardless of what was tested."
            return response

    inc = replace(
        INCIDENTS[0],
        event_signal="dependency",
        metric_signal="dependency",
        previous_pct=14.9,
        repair_pct=0.4,
    )
    final = run_agent(Confused(), inc)[-1]
    assert attrs(final, "invoke_agent")[0]["tracegate.attribution_review"]
    assert [s["tracegate.route"] for s in attrs(final, "chat")] == ["planner", "fast", "judge"]
    assert final["response"]["cause"] == review_cause
    assert final["response"]["decision"] == expected
    assert final["response"]["reason"].lower().startswith(expected)


def test_timeout_is_visible_and_cannot_authorize_a_change(monkeypatch):
    class Slow(Replay):
        async def complete(self, *args, **kwargs):
            await asyncio.sleep(30)

    monkeypatch.setattr(V2Policy, "turn_timeout_s", 0.01)
    turns = run_agent(Slow())
    for t in turns:
        assert attrs(t, "invoke_agent")[0]["tracegate.timeout"]
        assert t["response"]["decision"] == "hold"
        assert all(a["error.type"] == "TimeoutError" for a in attrs(t, "chat"))


def test_replay_new_release_and_pair_default():
    report = asyncio.run(benchmark(Replay(), variant="v2"))
    assert list(report["summary"]) == ["v2_tracegate"]
    s = report["summary"]["v2_tracegate"]
    assert s["resolved_incidents"] == s["incidents"] == 24 and s["turns"] == 72
    assert s["broken_tool_calls"] == s["wasted_retry_tokens"] == 0
    for c in report["conversations"]:
        for t in c["turns"]:
            assert t["release"] == "tracegate@v2"
            for a in attrs(t, "execute_tool"):
                assert tokens(a["gen_ai.tool.output"]) < 350
            for a in attrs(t, "chat"):
                assert a["gen_ai.usage.output_tokens"] <= a["gen_ai.request.max_tokens"]
                assert "expected_rca" not in a["gen_ai.request.messages"]
    with pytest.raises(ValueError):
        asyncio.run(benchmark(Replay(), variant="unexpected"))


def test_v2_and_all_cli_modes_and_real_sdk_envelopes(tmp_path, monkeypatch):
    class Capture(sentry_sdk.Transport):
        def __init__(self):
            super().__init__()
            self.headers = {}

        def capture_envelope(self, envelope):
            for item in envelope.items:
                if item.headers["type"] == "span":
                    trace = envelope.headers["trace"]
                    self.headers[trace["trace_id"]] = trace["release"]

    monkeypatch.chdir(tmp_path)
    transport = Capture()
    init_sentry(dsn="https://fake@example.invalid/1", transport=transport)
    try:
        cli.main(["benchmark", "--mode", "replay", "--variant", "all", "--limit", "1"])
    finally:
        flush_sentry()
    output = tmp_path / "artifacts"
    replay_path = output / "latest_replay_benchmark.json"
    report = json.loads(replay_path.read_text())
    assert len(report["conversations"]) == 4
    assert Counter(transport.headers.values()) == {
        "tracegate@v0": 3,
        "tracegate@guarded": 3,
    }
    for row in report["conversations"]:
        if row["sentry_eligible"]:
            assert all(transport.headers[t["trace_id"]] == row["release"] for t in row["turns"])
        else:
            assert row["variant"] in {"null_llm", "ratio_rule_only"}
            assert all(t["trace_id"] not in transport.headers for t in row["turns"])
    cli.main(["benchmark", "--variant", "v2", "--limit", "1"])
    assert list(json.loads(replay_path.read_text())["summary"]) == ["v2_tracegate"]
    assert not (output / "latest_benchmark.json").exists()
