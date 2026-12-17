"""Regressions for removing the old v3 evidence-to-label shortcut."""

import asyncio
import json
from collections import Counter
from dataclasses import replace

import pytest

from tracegate import cli
from tracegate.agents import Agent
from tracegate.benchmark import ABLATIONS, benchmark
from tracegate.llm import Replay, Reply
from tracegate.privacy import encode
from tracegate.scenarios import CATEGORIES, INCIDENTS
from tracegate.tools import Tools


def test_prompt_override_survives_stripping_labels_and_reaches_all_turns():
    source = INCIDENTS[0]
    defaults = source.prompts
    prompts = ("Inspect the new symptom.", "Correlate timestamps.", "Review rollback safety.")
    custom = replace(source, prompt_overrides=prompts)
    assert custom.public().alert_only().prompts == prompts
    assert source.prompts == defaults == replace(custom, prompt_overrides=None).prompts
    assert not hasattr(custom.public(), "expected_rca")
    report = asyncio.run(benchmark(Replay(), limit=1, incidents=[custom], variant="null_llm"))
    assert tuple(t["prompt"] for t in report["conversations"][0]["turns"]) == prompts


def test_default_replay_path_never_overwrites_live_artifact(tmp_path, monkeypatch):
    monkeypatch.chdir(tmp_path)
    live = tmp_path / "artifacts/latest_benchmark.json"
    live.parent.mkdir()
    live.write_text("original")
    cli.main(["benchmark", "--limit", "1"])
    default = live.with_name("latest_replay_benchmark.json")
    saved = json.loads(default.read_text())
    assert saved["mode"] == "replay"
    receipts = saved["sentry_receipts"]
    assert not receipts["enabled"] and not receipts["flushed"]
    assert receipts["expected_traces"] == receipts["http_200_envelopes"] == 0
    assert receipts["by_release"] == {}
    original = default.read_bytes()
    cli.main(["--mode", "replay", "--limit", "1", "--ablation", "--output", "my-replay.json"])
    assert tuple(json.loads((tmp_path / "my-replay.json").read_text())["summary"]) == ABLATIONS
    assert default.read_bytes() == original
    assert live.read_text() == "original"


class NullLLM(Replay):
    def __init__(self, failure):
        self.failure = failure

    async def complete(self, *args, **kwargs):
        if isinstance(self.failure, Exception):
            raise self.failure
        return Reply(self.failure, encode(self.failure), 1, 1)


@pytest.mark.parametrize(
    "failure",
    [
        TimeoutError(),
        RuntimeError("offline"),
        {},
        {"cause": "deploy"},
        {"cause": "dependency"},
        {"culprit_category": "unknown"},
    ],
)
@pytest.mark.parametrize("variant", ["v3", "tracegate_guarded"])
def test_no_model_never_diagnoses_or_proceeds(failure, variant):
    report = asyncio.run(benchmark(NullLLM(failure), variant=variant))
    summary = next(iter(report["summary"].values()))
    assert summary["incidents"] == summary["abstentions"] == 24
    assert summary["rca_accuracy"] == summary["diagnosis_accuracy"] == summary["false_proceeds"] == 0
    for row in report["conversations"]:
        assert all(
            t["response"]["cause"] == "unknown" and t["response"]["decision"] == "hold"
            for t in row["turns"]
        )
        assert not any("run_canary_check" in s["name"] for t in row["turns"] for s in t["spans"])
        if isinstance(failure, TimeoutError):
            assert row["turns"][0]["spans"][0]["attributes"]["tracegate.timeout"]


def test_labels_and_ratio_overlap():
    assert Counter(i.expected_rca for i in INCIDENTS) == dict.fromkeys(CATEGORIES, 6)
    assert sum(i.expected_decision == "hold" for i in INCIDENTS) == 10
    assert len({i.culprit_target for i in INCIDENTS}) == 24
    for category in CATEGORIES:
        ratios = [i.previous_pct / i.current_pct for i in INCIDENTS if i.expected_rca == category]
        assert min(ratios) < 0.5 < max(ratios)
    for variant in ("ratio_rule_only", "null_llm"):
        r = asyncio.run(benchmark(Replay(), variant=variant))
        s = r["summary"][variant]
        assert s["incidents"] == 24 and s["llm_calls"] == 0 and s["expected_holds"] == 10
        assert s["rca_accuracy"] < 0.30


def test_offline_replays_real_model_calls_without_rescoring_lookups(tmp_path, monkeypatch):
    monkeypatch.chdir(tmp_path)
    cli.main(["benchmark", "--mode", "replay", "--ablation"])
    r = json.loads((tmp_path / "artifacts/latest_replay_benchmark.json").read_text())
    assert tuple(r["summary"]) == ABLATIONS
    assert r["recorded_replay"]
    null, ratio, naive, guarded = r["summary"].values()
    assert guarded["incidents"] == 4 and guarded["diagnosis_accuracy"] == 1
    assert guarded["rca_accuracy"] == 1
    assert guarded["decision_accuracy"] == 1 and guarded["abstentions"] == 0
    assert guarded["diagnoses_preserved_on_hold"] >= 1
    assert guarded["total_tokens"] < naive["total_tokens"]
    assert null["rca_accuracy"] == 0 and ratio["rca_accuracy"] < guarded["rca_accuracy"]
    for row in r["conversations"]:
        if row["variant"] != "tracegate_guarded":
            continue
        for t in row["turns"]:
            a = t["spans"][0]["attributes"]
            assert a["tracegate.cause_source"] == "model"
            for s in t["spans"]:
                if s["op"] == "gen_ai.chat":
                    attrs = s["attributes"]
                    assert json.loads(attrs["gen_ai.input.messages"])[0]["parts"]
                    assert json.loads(attrs["gen_ai.output.messages"])[0]["role"] == "assistant"
                    assert attrs["tracegate.attempt"] >= 1
                    assert not {
                        "expected_rca",
                        "culprit_target",
                        "expected_decision",
                        "canary_rates",
                    }.intersection(json.loads(json.loads(attrs["gen_ai.request.messages"])[1]["content"]))
    with pytest.raises(ValueError, match="four"):
        asyncio.run(benchmark(Replay(), limit=24, variant="v3"))


def test_scorer_requires_exact_file_and_does_not_pass_answer_key_to_agent():
    incident = replace(INCIDENTS[0], culprit_target="elsewhere.py")
    r = asyncio.run(benchmark(Replay(), variant="tracegate_guarded", incidents=[incident]))
    row = r["conversations"][0]
    assert row["predicted_rca"] == incident.expected_rca
    assert not row["diagnosis_correct"] and not row["rca_correct"]
    assert "elsewhere.py" not in encode(row["turns"])
    agent = Agent(incident, "tracegate_guarded", Replay(), "red-team")
    assert not hasattr(agent.incident, "canary_rates") and not hasattr(agent.incident, "metric")
    for key in ("expected_rca", "expected_decision", "culprit_target"):
        assert not hasattr(agent.incident, key) and not hasattr(agent.tools.incident, key)


class Model(Replay):
    """A scripted model, deliberately independent of cohort rates and assessor labels."""

    def __init__(self, patch=None, fail_turn=None, failure=None):
        self.patch, self.fail_turn, self.failure = patch or {}, fail_turn, failure

    async def complete(self, messages, role, definition, **kwargs):
        if definition:
            return await super().complete(messages, role, definition, **kwargs)
        task = json.loads(messages[1]["content"])
        n = task["turn"]
        if n == self.fail_turn:
            if self.failure is not None:
                raise self.failure
            return Reply({}, "{}", 1, 1)
        data = {
            "culprit_category": "deploy",
            "culprit_component_or_file": "billing/refund.py",
            "rationale": "The divisor changed to a string.",
            "evidence_ids": list(task["evidence"]),
            "decision": "proceed" if n == 3 else "hold",
        }
        data.update(self.patch.get(n, {}))
        return Reply(data, encode(data), 12, 20, 200)


def run(model, canary=None):
    class Perturb(Tools):
        def run_canary_check(self, **args):
            return {**super().run_canary_check(**args), **(canary or {})}

    async def invoke():
        agent = Agent(INCIDENTS[0], "v3_tracegate", model, "verify")
        agent.tools = Perturb(agent.tools.incident)
        results = []
        for turn in range(1, 4):
            results.append(await agent.turn(turn, 0))
            if turn == 2:
                agent.prior = "dependency"  # stale text must not redirect the scoped canary
        return results

    return asyncio.run(invoke())


def test_no_rule_overrides_model_even_when_ratio_disagrees():
    before = run(Model())
    assert before[-1]["response"]["decision"] == "proceed"
    assert before[-1]["spans"][0]["attributes"]["tracegate.canary_target"] == "billing/refund.py"
    bad_guess = {"culprit_category": "dependency", "culprit_component_or_file": "bank-gw"}
    _, second, third = run(Model({2: bad_guess, 3: bad_guess}))
    assert second["response"]["cause"] == "dependency"
    assert third["response"]["cause"] == "dependency"
    assert third["response"]["decision"] == "hold"
    assert run(Model({3: {"decision": "hold"}}))[-1]["response"]["decision"] == "hold"


@pytest.mark.parametrize("turn", [1, 2, 3])
@pytest.mark.parametrize("failure", [None, TimeoutError(), RuntimeError("simulated failure")])
def test_review_failure_cannot_erase_a_verified_diagnosis_or_grant_approval(turn, failure):
    result = run(Model(fail_turn=turn, failure=failure))
    assert result[turn - 1]["response"]["decision"] == "hold"
    if turn == 1:
        assert result[0]["response"]["cause"] == "unknown"
        assert result[1]["response"]["cause"] == "deploy"
    elif turn == 2:
        assert all(
            t["response"]["cause"] == "unknown" and t["response"]["decision"] == "hold" for t in result[1:]
        )
    else:
        assert result[-1]["response"]["cause"] == "deploy"
        assert result[-1]["spans"][0]["attributes"]["tracegate.diagnosis_preserved"]


@pytest.mark.parametrize(
    "patch",
    [
        {"evidence_ids": []},
        {"evidence_ids": ["fabricated"]},
        {"rationale": ""},
        {"culprit_category": "unknown"},
        {"culprit_component_or_file": "unseen.py"},
        {"decision": "go"},
        {"culprit_category": "config"},
        {"cause": "deploy"},
    ],
)
def test_invalid_model_response_cannot_approve(patch):
    answer = run(Model({3: patch}))[-1]["response"]
    assert (answer["cause"], answer["decision"]) == ("deploy", "hold")


@pytest.mark.parametrize(
    "patch",
    [
        {"check_type": "health"},
        {"status": "red"},
        {"healthy": False},
        {"error": "missing snapshot"},
        {"provenance": {"target": "unrelated"}},
        {"scope": "wrong"},
        {"region": "other"},
        {"matched": False},
        {"samples": True},
        {"samples": 999},
        {"canary_error_pct": 1},
        {"control_error_pct": 4.99},
        {"service": "other"},
        {"target": "other.py"},
        {"action": "not tested"},
        {"pending_risk": "data loss"},
        {"revision": "other"},
        {"intervention": "dependency"},
        {"header": {"canary_error_pct": 3}},
    ],
)
def test_failed_unverified_or_risky_canary_holds_and_preserves_t2(patch):
    _, second, third = run(Model(), patch)
    answer = third["response"]
    assert answer["decision"] == "hold"
    for key in ("cause", "culprit_component_or_file", "evidence_ids", "rationale"):
        assert answer[key] == second["response"][key]
    assert third["spans"][0]["attributes"]["tracegate.diagnosis_preserved"]


def test_generic_schema_feedback_never_contains_authoritative_values():
    class Repeated(Model):
        async def complete(self, messages, role, definition, **kwargs):
            if role == "planner":
                return Reply({"time_window": "last_1h"}, "{}", 1, 1)
            return await super().complete(messages, role, definition, **kwargs)

    turn = run(Repeated())[0]
    attrs = turn["spans"][0]["attributes"]
    assert attrs["tracegate.breaker_open"] and "ISO" in attrs["tracegate.schema_hint"]
    assert not any(v in attrs["tracegate.schema_hint"] for v in INCIDENTS[0].window.values())
    assert INCIDENTS[0].service not in attrs["tracegate.schema_hint"]
    assert turn["tool_calls"] == 0 and turn["response"]["cause"] == "unknown"


def test_jsonl_query_git_hunks_and_metric_aggregation(tmp_path, monkeypatch):
    monkeypatch.setattr("tempfile.tempdir", str(tmp_path))
    tools = Tools(INCIDENTS[0].public())
    events = tools.execute("query_error_events", tools.parameters(1, "unknown"))
    assert events["sample_count"] == 45 and events["sample"]["stack"][0].startswith("billing/refund.py:")
    diff = tools.execute("fetch_git_blame_diff", tools.parameters(2, "unknown"))
    assert diff["hunks"][0].startswith("@@") and any(row.startswith("+ ") for row in diff["hunks"])
    metrics = tools.execute("inspect_service_metrics", {"service": INCIDENTS[0].service})
    assert len(metrics["series"]) == 120
    assert metrics["summary"]["cohorts"]["current_error_pct"] == INCIDENTS[0].current_pct
    assert list(tmp_path.iterdir()) == []


@pytest.mark.parametrize("target", [None, "", "unknown", "billing/refund.py"])
def test_provisional_unknown_never_blocks_a_verified_second_turn(target):
    first, second, third = run(
        Model({1: {"culprit_category": "unknown", "culprit_component_or_file": target}})
    )
    assert first["response"]["cause"] == "unknown"
    assert "tracegate.failure_type" not in first["spans"][0]["attributes"]
    assert second["response"]["cause"] == "deploy"
    assert third["response"]["decision"] == "proceed"


@pytest.mark.parametrize(
    "turn,omit", [(1, "events"), (2, "metrics"), (2, "diff"), (2, "events"), (3, "canary")]
)
def test_citation_repair_once_for_observed_ids_only(turn, omit):
    class Incomplete(Model):
        async def complete(self, messages, role, definition, **kwargs):
            response = await super().complete(messages, role, definition, **kwargs)
            if definition:
                return response
            task = json.loads(messages[1]["content"])
            if task["turn"] == turn:
                if len(messages) == 2:
                    response.data["evidence_ids"] = [
                        k for k in response.data["evidence_ids"] if not k.startswith(omit + "-")
                    ]
                else:
                    assert len(messages) == 4 and "abstain" in messages[-1]["content"]
                    assert set(task["required_evidence_ids"]) <= task["evidence"].keys()
            return response

    repaired = run(Incomplete())[turn - 1]
    attrs = repaired["spans"][0]["attributes"]
    assert attrs["tracegate.citation_repair"] and attrs["tracegate.citation_repaired"]
    attempts = [
        s["attributes"] for s in repaired["spans"] if s["attributes"].get("tracegate.route") == "fast"
    ]
    assert [a["tracegate.attempt"] for a in attempts] == [1, 2]
    assert attempts[1]["tracegate.retry"] and repaired["wasted_retry_tokens"] == 32
    assert repaired["response"]["cause"] == "deploy"


def test_citation_repair_budget_exhaustion_cannot_invent_a_cause():
    _, second, final = run(Model({2: {"evidence_ids": []}}))
    assert second["spans"][0]["attributes"]["tracegate.citation_repaired"] is False
    assert len([s for s in second["spans"] if s["attributes"].get("tracegate.route") == "fast"]) == 2
    assert final["response"]["decision"] == "hold" and final["response"]["cause"] == "unknown"


def test_scope_and_onset_metadata_reach_model_without_label_votes():
    incident = replace(
        INCIDENTS[0], deploy_region="separate-zone", deploy_age_min=3, onset_age_min=12, reload_age_min=20
    )
    result = asyncio.run(benchmark(Model(), variant="tracegate_guarded", incidents=[incident]))
    turn = result["conversations"][0]["turns"][1]
    chat = next(s["attributes"] for s in turn["spans"] if s["attributes"].get("tracegate.route") == "fast")
    evidence = json.loads(json.loads(chat["gen_ai.request.messages"])[1]["content"])["evidence"]
    by_type = {k.split("-")[0]: v for k, v in evidence.items()}
    assert by_type["diff"]["scope"]["region"] == "separate-zone"
    assert by_type["metrics"]["onset_after_deploy_min"] == -9
    assert by_type["metrics"]["onset_after_reload_min"] == 8
    assert by_type["metrics"]["onset_at"] < by_type["diff"]["deployed_at"]
    assert "cohort_signal" not in encode(evidence)


def test_naive_raw_arguments_hit_tool_but_guard_rejects_before_dispatch():
    class Raw(Model):
        async def complete(self, messages, role, definition, **kwargs):
            if definition:
                alert = json.loads(messages[1]["content"])["alert"]
                data = {
                    "service": alert["service"],
                    "pattern": alert["fingerprint"],
                    "time_window": "last_1h",
                }
                return Reply(data, encode(data), 20, 3, native_tool_call=True, tool_call_id="raw-call")
            return await super().complete(messages, role, definition, **kwargs)

    async def triage(variant):
        return await Agent(INCIDENTS[0], variant, Raw(), "test").turn(1, 0)

    naive = asyncio.run(triage("v0_naive"))
    guarded = asyncio.run(triage("tracegate_guarded"))
    tool = next(s for s in naive["spans"] if s["op"] == "gen_ai.execute_tool")
    attrs = tool["attributes"]
    assert tool["status"] == "error" and attrs["error.type"] == "InvalidTimeWindowError"
    assert attrs["gen_ai.tool.call.id"] == "raw-call" and attrs["tracegate.attempt"] == 1
    assert json.loads(attrs["gen_ai.tool.input"]) == json.loads(
        json.loads(naive["spans"][1]["attributes"]["gen_ai.response.text"])[0]
    )
    assert guarded["tool_calls"] == guarded["broken_tool_calls"] == 0
    assert guarded["spans"][0]["attributes"]["tracegate.breaker_open"]


@pytest.mark.parametrize(
    "malformed", [{}, {"culprit_category": "deploy"}, {"rationale": []}, {"decision": "maybe"}]
)
def test_t2_invalid_json_or_schema_receives_one_repair(malformed):
    class Repair(Model):
        async def complete(self, messages, role, definition, **kwargs):
            task = json.loads(messages[1]["content"])
            if not definition and task["turn"] == 2:
                if len(messages) == 2:
                    return Reply(malformed, encode(malformed) if malformed else "{", 5, 2)
                assert "Invalid JSON diagnosis" in messages[-1]["content"]
            return await super().complete(messages, role, definition, **kwargs)

    _, second, final = run(Repair())
    assert second["spans"][0]["attributes"]["tracegate.schema_repaired"]
    assert second["wasted_retry_tokens"] == 32
    assert final["response"]["cause"] == "deploy"


@pytest.mark.parametrize("fault", ["schema", "missing_citations", "premature_approval"])
def test_t2_schema_retry_cannot_chain_citation_retry_or_grant_approval(fault):
    class Broken(Model):
        async def complete(self, messages, role, definition, **kwargs):
            reply = await super().complete(messages, role, definition, **kwargs)
            if not definition and json.loads(messages[1]["content"])["turn"] == 2:
                if len(messages) == 2 or fault == "schema":
                    return Reply({}, "{", 2, 1)
                if fault == "missing_citations":
                    reply.data["evidence_ids"] = []
                else:
                    reply.data["decision"] = "proceed"
            return reply

    _, second, final = run(Broken())
    assert not second["spans"][0]["attributes"]["tracegate.schema_repaired"]
    assert sum(s["attributes"].get("tracegate.route") == "fast" for s in second["spans"]) == 2
    assert final["response"]["cause"] == "unknown" and final["response"]["decision"] == "hold"
