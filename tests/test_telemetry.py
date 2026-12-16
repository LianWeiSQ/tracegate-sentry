import json

import pytest
import sentry_sdk

from tracegate import cli
from tracegate.telemetry import init_sentry


class Capture(sentry_sdk.Transport):
    def __init__(self):
        super().__init__()
        self.spans = []

    def capture_envelope(self, envelope):
        for item in envelope.items:
            if item.headers["type"] == "span":
                self.spans.extend(item.payload.json["items"])


def test_replay_smoke_streams_sdk_spans(tmp_path, monkeypatch, capsys):
    monkeypatch.chdir(tmp_path)
    monkeypatch.setenv("SENTRY_DSN", "https://fake@example.invalid/1")
    transport = Capture()
    monkeypatch.setattr(cli, "init_sentry", lambda: init_sentry(transport=transport))
    cli.main(["benchmark", "--mode", "replay", "--sentry-smoke"])
    report = json.loads((tmp_path / "artifacts/sentry_smoke.json").read_text())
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
        for turn in row["turns"]:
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


def test_smoke_requires_dsn(tmp_path, monkeypatch):
    monkeypatch.chdir(tmp_path)
    with pytest.raises(SystemExit, match="2"):
        cli.main(["--sentry-smoke"])
    assert not (tmp_path / "artifacts").exists()


def test_no_dsn_means_no_init(monkeypatch):
    monkeypatch.setattr(sentry_sdk, "init", lambda **_: pytest.fail("unexpected Sentry client"))
    assert not init_sentry()
