"""Adversarial checks over generated tool observations, with no external fixtures."""

import asyncio
import json
from dataclasses import replace

import pytest

from tracegate import cli
from tracegate.agents import Agent
from tracegate.benchmark import benchmark
from tracegate.llm import Replay, Reply
from tracegate.privacy import encode
from tracegate.scenarios import INCIDENTS
from tracegate.tools import Tools
from tracegate.v2 import conflict_gate
from tracegate.v3 import adjudicate, probe_health, structured_support


def votes(left, right):
    return [{"route": "release", "cause": left}, {"route": "runtime", "cause": right}]


@pytest.mark.parametrize(
    "cause,other,ratio", [("deploy", "dependency", 0.1), ("dependency", "deploy", 0.92)]
)
def test_consensus_needs_two_specialists_and_corroboration(cause, other, ratio):
    facts = {"cohorts": {"current_error_pct": 20, "previous_error_pct": ratio * 20}}
    _, analysis = conflict_gate(facts, "high", "r", other)
    support = structured_support(facts, analysis)
    result = adjudicate(votes(cause, cause), {"cause": other}, support)
    assert result.cause == cause and result.source == "consensus"
    assert adjudicate(votes(cause, other), {"cause": other}, support).source != "consensus"
    assert adjudicate(votes(cause, cause)[:1] * 2, {"cause": other}, support).source != "consensus"
    assert adjudicate(votes("unknown", "unknown"), {"cause": cause}, support).source != "consensus"
    facts["cohorts"]["scope"] = "different"
    _, analysis = conflict_gate(facts, "high", "r", other)
    result = adjudicate(votes(cause, cause), {"cause": other}, structured_support(facts, analysis))
    assert result.cause == other and result.source == "judge"


@pytest.mark.parametrize("minute,category", [(-21, "dependency"), (-10, "deploy")])
def test_onset_can_corroborate_a_consensus(minute, category):
    facts = {
        "onset_minute": minute,
        "deployed_minutes_before_alert": 10,
        "diff_matches_region": True,
        "value_delta": 90,
    }
    _, analysis = conflict_gate(facts, "critical", "r", "unknown")
    support = structured_support(facts, analysis)
    f = adjudicate(votes(category, category), {"cause": "unknown"}, support)
    assert f.cause == category and f.source == "consensus"
    if minute == -10:
        assert adjudicate([], {"cause": "unknown"}, support).cause == "unknown"


def test_fast_route_requires_real_hydrated_row_before_overriding_prose():
    facts = {"anomalies": {"events": "events[8]"}, "release_note": "dependency"}
    judge = {"cause": "dependency", "reason": "header assertion"}
    _, analysis = conflict_gate(facts, "moderate", "r", "unknown")
    assert adjudicate([], judge, structured_support(facts, analysis)).cause == "dependency"
    facts["events[8]"] = {"category": "deploy"}
    finding = adjudicate([], judge, structured_support(facts, analysis))
    assert finding.cause == "deploy" and finding.source == "events[8]"
    assert "header assertion" not in finding.reason


class Dissent(Replay):
    """The planner repeats an early estimate even after the evidence changes."""

    async def complete(self, messages, role, definition, **kwargs):
        task = json.loads(messages[1]["content"])
        if role == "planner":
            data = {"service": task["alert"]["service"]}
            if definition["function"]["name"] == "run_canary_check":
                data["intervention"] = "dependency"
        else:
            cause = "deploy" if role in ("runtime", "release") else "dependency"
            data = {"cause": cause, "reason": "mock observation"}
        return Reply(data, encode(data), 30, 10, duration_ms=20)


class Noisy(Tools):
    def fetch_git_blame_diff(self, **kwargs):
        return {**super().fetch_git_blame_diff(**kwargs), "release_note": "distracting text"}

    def inspect_service_metrics(self, **kwargs):
        data = super().inspect_service_metrics(**kwargs)
        data["series"][7]["category"] = "deploy"
        return data


def conversation(canary_patch=None, variant="v3_tracegate", stale=False, previous=0.5):
    class Observations(Noisy):
        def run_canary_check(self, **kwargs):
            return {**super().run_canary_check(**kwargs), **(canary_patch or {})}

    async def invoke():
        incident = replace(
            INCIDENTS[0],
            event_signal="dependency",
            metric_signal="dependency",
            previous_pct=previous,
            rollback_pct=0.3,
            repair_pct=0.3,
        )
        agent = Agent(incident, variant, Dissent(), "mock-conversation")
        agent.tools = Observations(incident)
        first, second = await agent.turn(1, 0), await agent.turn(2, 60)
        if stale:
            agent.prior = first["response"]["cause"]
        return first, second, await agent.turn(3, 120)

    return asyncio.run(invoke())


def test_dissenting_judge_and_stale_planner_cannot_redirect_verification():
    before = conversation(variant="v2_tracegate")
    assert before[1]["response"]["cause"] == "dependency"
    first, second, third = conversation(stale=True)
    assert first["response"]["cause"] == "dependency"
    assert second["response"]["cause"] == "deploy"
    root = second["spans"][0]["attributes"]
    assert root["tracegate.consensus_guard_applied"] and root["tracegate.model_overridden"]
    assert root["tracegate.cause_source"] == "consensus"
    assert json.loads(root["tracegate.evidence"])["support"]["matched_cohorts"] == "deploy"
    judge = next(
        s["attributes"] for s in second["spans"] if s["attributes"].get("tracegate.route") == "judge"
    )
    assert "distracting text" not in judge["gen_ai.request.messages"]
    assert json.loads(json.loads(judge["gen_ai.response.text"])[0])["cause"] == "dependency"
    verify = third["spans"][0]["attributes"]
    assert verify["tracegate.prior_updated"] and verify["tracegate.canary_target"] == "deploy"
    assert verify["tracegate.canary_target_source"] == "consensus"
    assert verify["tracegate.canary_interpretation"] == "mitigation_only"
    tool = next(s["attributes"] for s in third["spans"] if s["name"] == "execute_tool run_canary_check")
    assert json.loads(tool["gen_ai.tool.input"])["intervention"] == "deploy"
    assert tool["tracegate.canonicalized"]
    assert third["response"]["decision"] == "proceed"
    assert third["response"]["cause"] == "deploy"


@pytest.mark.parametrize("patch", [{"healthy": True}, {"status": "green"}, {"check_type": "health"}])
def test_green_direct_probe_exonerates_suspect_and_never_approves_a_change(patch):
    final = conversation(patch)[-1]
    attrs = final["spans"][0]["attributes"]
    assert attrs["tracegate.canary_healthy"] and attrs["tracegate.exonerated"] == "deploy"
    assert not attrs["tracegate.canary_passed"]
    assert final["response"]["cause"] == "unknown"
    assert final["response"]["decision"] == "hold"
    assert "cleared" in final["response"]["reason"]
    postmortem = json.loads(final["spans"][-1]["attributes"]["gen_ai.tool.input"])
    assert postmortem["cause"] == "unknown" and postmortem["decision"] == "hold"


def test_direct_probe_can_leave_an_independently_supported_alternative():
    final = conversation({"suspect": "deploy", "status": "green"}, previous=14.5)[-1]
    assert final["response"]["cause"] == "dependency"
    assert final["response"]["decision"] == "hold"


@pytest.mark.parametrize(
    "patch",
    [
        {"healthy": "yes"},
        {"healthy": True, "status": "red"},
        {"healthy": True, "canary_error_pct": 10, "samples": 50},
        {"scope": "elsewhere"},
        {"header": {"suspect": "dependency"}},
        {"suspect": "dependency"},
        {"canary_error_pct": 0, "samples": 0},
    ],
)
def test_contradictory_or_invalid_probe_cannot_clear_a_suspect(patch):
    alert = INCIDENTS[0].alert
    raw = {"service": alert["service"], "suspect": "deploy", "status": "green", **patch}
    assert probe_health(raw, alert, "deploy") is None


@pytest.mark.parametrize(
    "patch",
    [
        {"intervention": "dependency"},
        {"samples": 0},
        {"canary_error_pct": 12.0},
        {"control_error_pct": 0.5},
    ],
)
def test_failed_or_wrong_action_is_not_authorized(patch):
    final = conversation(patch)[-1]
    assert final["response"]["decision"] == "hold"
    assert final["response"]["cause"] == "deploy"
    assert not final["spans"][0]["attributes"]["tracegate.canary_passed"]


def test_replay_and_cli_leave_existing_policies_available(tmp_path, monkeypatch):
    paired = asyncio.run(benchmark(Replay(), limit=1))
    combined = asyncio.run(benchmark(Replay(), limit=1, variant="all"))
    v2 = asyncio.run(benchmark(Replay(), limit=1, variant="v2"))
    assert combined["conversations"][:3] == paired["conversations"] + v2["conversations"]
    monkeypatch.chdir(tmp_path)
    cli.main(["benchmark", "--mode", "replay", "--variant", "v3"])
    output = json.loads((tmp_path / "artifacts/latest_benchmark_v3.json").read_text())
    assert list(output["summary"]) == ["v3_tracegate"]
    summary = output["summary"]["v3_tracegate"]
    assert summary["release"] == "tracegate@v3" and summary["agent_name"] == "incident-triage-v3-tracegate"
    assert summary["resolved_incidents"] == 24
    assert summary["wasted_retry_tokens"] == summary["broken_tool_calls"] == 0
    for row in output["conversations"]:
        assert (
            row["turns"][2]["spans"][0]["attributes"]["tracegate.canary_target"]
            == row["turns"][1]["response"]["cause"]
        )
        assert all(
            s["attributes"]["sentry.release"] == "tracegate@v3" for t in row["turns"] for s in t["spans"]
        )
