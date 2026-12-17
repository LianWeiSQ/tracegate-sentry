import asyncio
import json
from collections import Counter

import pytest
import sentry_sdk

from tracegate import cli
from tracegate.benchmark import benchmark
from tracegate.llm import Replay
from tracegate.telemetry import ReceiptLedger, attach_sentry_receipts, flush_sentry, init_sentry


def test_split_batches_rejected_mixed_or_missing_and_controls_are_not_confirmed():
    release = "tracegate@guarded"
    turns = [{"trace_id": f"{n:032x}", "spans": [{}, {}]} for n in range(6)]
    control = {"trace_id": "f" * 32, "spans": [{}]}
    report = {
        "conversations": [
            {"release": release, "turns": turns},
            {"release": "tracegate@null", "sentry_eligible": False, "turns": [control]},
        ]
    }
    ledger = ReceiptLedger()
    for i, codes in enumerate(((200, 200), (503, 200), (200, None), (200,), ())):
        for status in codes:
            ledger.record(turns[i]["trace_id"], release, status, 1)
    ledger.record(turns[5]["trace_id"], "untrusted-release", 200, 2)
    ledger.record(control["trace_id"], "tracegate@null", 200, 1)
    ledger.dropped[release] = 2
    attach_sentry_receipts(report, enabled=True, receipts=ledger)
    summary = report["sentry_receipts"]
    assert summary["expected_traces"] == 6 and summary["http_200_matching_release"] == 1
    assert summary["failed_or_missing"] == [t["trace_id"] for t in turns[1:]]
    assert summary["total_envelopes"] == 8 and summary["http_200_envelopes"] == 6
    assert summary["receipt_status_counts"] == {"200": 6, "503": 1, "network_error": 1}
    assert summary["dropped_spans"] == summary["transport_errors"] == 2
    assert set(summary["by_release"]) == {release}
    assert "untrusted-release" not in json.dumps(report)
    assert [t["sentry_http_status"] for t in turns] == [200, 503, None, 200, None, 200]
    assert [t["receipt_verified"] for t in turns] == [True, False, False, False, False, False]
    assert control["sentry_http_status"] is None and not control["receipt_verified"]


class Capture(sentry_sdk.Transport):
    def __init__(self):
        super().__init__()
        self.spans = []
        self.trace_headers = {}

    def capture_envelope(self, envelope):
        for item in envelope.items:
            if item.headers["type"] == "span":
                header = envelope.headers["trace"]
                self.trace_headers[header["trace_id"]] = header
                self.spans.extend(item.payload.json["items"])


def test_interleaved_releases_survive_batching(monkeypatch):
    monkeypatch.setenv("SENTRY_DSN", "https://fake@example.invalid/1")
    monkeypatch.setenv("SENTRY_RELEASE", "unrelated-shell-release")
    transport = Capture()
    init_sentry(transport=transport)
    try:
        report = asyncio.run(benchmark(Replay(), variant="legacy"))
    finally:
        flush_sentry()
    assert len(transport.trace_headers) == 144
    assert Counter(h["release"] for h in transport.trace_headers.values()) == {
        "tracegate@v0": 72,
        "tracegate@v1": 72,
    }
    usage = Counter()
    failures = Counter()
    for span in transport.spans:
        attrs = span["attributes"]
        release = transport.trace_headers[span["trace_id"]]["release"]
        assert attrs["sentry.release"]["value"] == release
        if attrs["sentry.op"]["value"] == "gen_ai.chat":
            usage[release] += attrs["gen_ai.usage.total_tokens"]["value"]
        elif span["status"] == "error":
            assert attrs["sentry.op"]["value"] == "gen_ai.execute_tool"
            failures[release] += 1
    for summary in report["summary"].values():
        assert usage[summary["release"]] == summary["total_tokens"]
        assert failures[summary["release"]] == summary["broken_tool_calls"]


def test_replay_smoke_streams_sdk_spans(tmp_path, monkeypatch, capsys):
    monkeypatch.chdir(tmp_path)
    monkeypatch.setenv("SENTRY_DSN", "https://fake@example.invalid/1")
    transport = Capture()
    monkeypatch.setattr(cli, "init_sentry", lambda: init_sentry(transport=transport))
    cli.main(["benchmark", "--mode", "replay", "--sentry-smoke", "--variant", "legacy"])
    report = json.loads((tmp_path / "artifacts/sentry_smoke_legacy.json").read_text())
    stdout = capsys.readouterr().out
    assert sentry_sdk.get_client().options["traces_sample_rate"] == 1.0
    assert sentry_sdk.get_client().options["data_collection"]["gen_ai"]["inputs"] is True
    assert sentry_sdk.get_client().options["data_collection"]["gen_ai"]["outputs"] is True
    assert report["sentry_sdk_version"].startswith("3.")
    index = {s["span_id"]: s for s in transport.spans}
    assert len({s["trace_id"] for s in transport.spans}) == 6
    assert len(report["conversations"]) == 2
    assert len(index) == sum(len(t["spans"]) for c in report["conversations"] for t in c["turns"])
    assert len({c["conversation_id"] for c in report["conversations"]}) == 2
    errors = 0
    for row in report["conversations"]:
        release = {"v0_naive": "tracegate@v0", "v1_tracegate": "tracegate@v1"}[row["variant"]]
        assert row["release"] == report["summary"][row["variant"]]["release"] == release
        for turn in row["turns"]:
            assert transport.trace_headers[turn["trace_id"]]["release"] == turn["release"] == release
            assert turn["trace_id"] in stdout
            root = index[turn["spans"][0]["span_id"]]
            assert root["is_segment"]
            for local in turn["spans"]:
                sent = index[local["span_id"]]
                assert sent["name"] == local["name"]
                assert sent.get("parent_span_id") == local["parent_span_id"]
                assert sent["trace_id"] == turn["trace_id"]
                assert sent["status"] == local["status"]
                assert (sent["start_timestamp"] - root["start_timestamp"]) * 1000 == pytest.approx(
                    local["start_ms"], abs=0.002
                )
                assert (sent["end_timestamp"] - sent["start_timestamp"]) * 1000 == pytest.approx(
                    local["duration_ms"], abs=0.002
                )
                attrs = {k: a["value"] for k, a in sent["attributes"].items()}
                assert attrs["gen_ai.conversation.id"] == row["conversation_id"]
                assert attrs["gen_ai.agent.name"] == row["agent_name"]
                assert attrs["sentry.op"] == local["op"]
                assert attrs["sentry.release"] == release
                assert attrs["user.id"] == "oncall-07" and attrs["user.name"] == "Alex Ops"
                for k, v in local["attributes"].items():
                    assert attrs[k] == v
                if local["status"] == "error":
                    errors += 1
                    assert attrs["error.type"] == "InvalidPatternError"
                    assert attrs["gen_ai.tool.name"] == "query_error_events"
    assert errors >= 2
    assert "@example.invalid" not in json.dumps(transport.spans)
    assert "192.0.2." not in json.dumps(transport.spans)


def test_concurrent_incidents_do_not_mix_conversation_or_release():
    class ConcurrentReplay(Replay):
        # Exercise live scheduling without making any provider requests.
        mode = "live"

    transport = Capture()
    init_sentry(dsn="https://fake@example.invalid/1", transport=transport)
    try:
        report = asyncio.run(benchmark(ConcurrentReplay(), limit=5, variant="legacy"))
    finally:
        flush_sentry()
    expected = {turn["trace_id"]: row for row in report["conversations"] for turn in row["turns"]}
    assert len(expected) == len(transport.trace_headers) == 30
    for span in transport.spans:
        row = expected[span["trace_id"]]
        assert span["attributes"]["gen_ai.conversation.id"]["value"] == row["conversation_id"]
        assert transport.trace_headers[span["trace_id"]]["release"] == row["release"]


def test_smoke_requires_dsn(tmp_path, monkeypatch):
    monkeypatch.chdir(tmp_path)
    with pytest.raises(SystemExit, match="2"):
        cli.main(["--sentry-smoke", "--variant", "legacy"])
    assert not (tmp_path / "artifacts").exists()


def test_no_dsn_means_no_init(monkeypatch):
    monkeypatch.setattr(sentry_sdk, "init", lambda **_: pytest.fail("unexpected Sentry client"))
    assert not init_sentry()
