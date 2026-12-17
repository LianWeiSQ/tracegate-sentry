import asyncio
import json
import subprocess
import sys
from pathlib import Path

import pytest
import sentry_sdk

from tracegate import cli, guard
from tracegate.llm import Rates, Reply
from tracegate.privacy import encode, redact
from tracegate.real import RELEASE, Checkout, collect, diagnose, load_log
from tracegate.telemetry import flush_sentry, init_sentry

ROOT = Path(__file__).resolve().parents[1]
LOG = ROOT / "examples/real_crash_traceback.log"


class Fake:
    model = "test_model"
    provider = "local"
    turn_timeout_s = 3
    refs = ["traceback"]

    def __init__(self, *args):
        pass

    async def complete(self, messages, role, definition, **kwargs):
        assert "person@example.com" not in encode(messages)
        data = {
            "root_cause": "Bad input type",
            "suggested_fix": "Normalize at boundary",
            "verification": "Run regression test",
            "evidence_ids": self.refs,
        }
        return Reply(data, encode(data), 20, 10)


def test_real_sample_comes_from_running_a_crashing_worker():
    run = subprocess.run(
        [sys.executable, "-B", str(LOG.with_name("real_crash_worker.py"))], text=True, capture_output=True
    )
    assert run.returncode and run.stderr.strip().splitlines()[-1] == load_log(LOG).splitlines()[-1]
    report = json.loads(LOG.with_name("real_crash_result.json").read_text())
    assert report["release"] == RELEASE and report["sentry_http_status"] == 200
    assert report["summary"]["tool_calls"] == 6 and report["summary"]["rejected"] == 0
    assert len(report["trace_id"]) == 32 and report == redact(report)
    assert str(Path("/", "Users")) + "/" not in encode(report)


def test_source_scope_blocks_parent_symlink_hidden_file_and_non_python(tmp_path):
    root = tmp_path / "repo"
    root.mkdir()
    (root / ".git").mkdir()
    (tmp_path / "outside.py").write_text("private material")
    (root / "link.py").symlink_to(tmp_path / "outside.py")
    (root / ".private.py").write_text("private material")
    (root / "local.txt").write_text("private material")
    tools = Checkout(root)
    for path in ("../outside.py", "link.py", ".private.py", "local.txt", str(tmp_path / "outside.py")):
        with pytest.raises(ValueError):
            tools.read_file_slice(path, 1)
    with guard.session("trace") as g:
        context = collect(g, 'File "../outside.py", line 1\nFile "link.py", line 1\nKeyError', root)
        assert list(context) == ["traceback"] and "private material" not in encode(context)


def test_log_only_cli_scrubs_and_does_not_claim_upload(tmp_path, monkeypatch, capsys):
    monkeypatch.chdir(tmp_path)
    monkeypatch.setattr(cli, "Live", Fake)
    path = tmp_path / "event.log"
    path.write_text('File "/home/private/app.py", line 8\nRuntimeError: person@example.com')
    cli.main(["diagnose-real", "--log-file", str(path), "--output", "out.json"])
    report = json.loads(capsys.readouterr().out)
    assert json.loads(Path("out.json").read_text()) == report
    assert report["summary"]["total_tokens"] == 30
    assert report["trace_id"] is None and report["sentry_http_status"] is None
    assert report["evidence"] == {}


def test_refuses_invented_citations():
    backend = Fake()
    backend.refs = ["traceback", "imaginary"]
    with pytest.raises(ValueError, match="Unverified"):
        asyncio.run(diagnose(backend, Rates(), LOG))


def test_native_release_and_calls_in_one_envelope():
    class Sink(sentry_sdk.Transport):
        def __init__(self):
            super().__init__()
            self.spans = []
            self.headers = []

        def capture_envelope(self, envelope):
            for item in envelope.items:
                if item.headers["type"] == "span":
                    self.headers.append(envelope.headers["trace"])
                    self.spans.extend(item.payload.json["items"])

    sink = Sink()
    init_sentry(dsn="https://public@example.invalid/1", release=RELEASE, transport=sink)
    try:
        result = asyncio.run(diagnose(Fake(), Rates(), LOG, ROOT))
    finally:
        flush_sentry()
    assert sink.spans and all(
        h["release"] == RELEASE and h["trace_id"] == result["trace_id"] for h in sink.headers
    )
    assert {
        "execute_tool read_file_slice",
        "execute_tool git_log_recent",
        "execute_tool git_blame_file",
        "chat test_model",
    } <= {s["name"] for s in sink.spans}
    assert str(Path("/", "Users")) + "/" not in encode(sink.spans)
