"""A loopback model and Sentry endpoint exercise both HTTP paths without credentials."""

import asyncio
import json
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from threading import Thread
from unittest.mock import AsyncMock

import httpx
import pytest

from tracegate import cli
from tracegate.legacy import INCIDENTS
from tracegate.llm import Live
from tracegate.tools import PRIMARY, Tools


@pytest.mark.parametrize("command", ["benchmark", "preflight"])
def test_live_cli_and_flush(monkeypatch, tmp_path, command, capsys):
    model_calls = []
    envelopes = []
    fixtures = Tools(INCIDENTS[0])

    class Handler(BaseHTTPRequestHandler):
        def do_POST(self):
            data = self.rfile.read(int(self.headers["Content-Length"]))
            if self.path == "/api/1/envelope/":
                envelopes.append(data)
                output = {}
            else:
                request = json.loads(data)
                model_calls.append((self.path, self.headers["Authorization"], request))
                if "tools" in request:
                    name = request["tools"][0]["function"]["name"]
                    args = fixtures.parameters(PRIMARY.index(name) + 1, "dependency")
                    message = {
                        "content": None,
                        "tool_calls": [
                            {"type": "function", "function": {"name": name, "arguments": json.dumps(args)}}
                        ],
                    }
                else:
                    # Intentionally wrong: the scorer must follow model output even
                    # when replay would be correct. A failed canary vetoes rollout.
                    reason = "dev@example.org says " + "-".join(("sk", "proj", "fakeSecret123"))
                    message = {
                        "content": json.dumps(
                            {"cause": "dependency", "reason": reason, "decision": "proceed"}
                        )
                    }
                output = {
                    "choices": [{"message": message}],
                    "usage": {"prompt_tokens": 125, "completion_tokens": 31, "total_tokens": 156},
                }
                message["reasoning_content"] = "private-provider-field"
            self.send_response(200)
            self.send_header("Content-Type", "application/json")
            self.end_headers()
            self.wfile.write(json.dumps(output).encode())

        def log_message(self, fmt, *args):
            pass

    monkeypatch.chdir(tmp_path)
    monkeypatch.setenv("NO_PROXY", "127.0.0.1")
    with ThreadingHTTPServer(("127.0.0.1", 0), Handler) as server:
        port = server.server_port
        config = {
            "OPENAI_BASE_URL": f"http://127.0.0.1:{port}/v1/",
            "OPENAI_API_KEY": "test-only-key",
            "TRACEGATE_MODEL": "sample-model",
            "TRACEGATE_PROVIDER": "litellm",
            "SENTRY_DSN": f"http://public@127.0.0.1:{port}/1",
        }
        if command == "preflight":
            (tmp_path / ".env").write_text("\n".join(f"{k}={v}" for k, v in config.items()))
            monkeypatch.setenv("OPENAI_API_KEY", "must-ignore-shell-key")
            args = ["preflight"]
            filename = "preflight_legacy.json"
        else:
            for k, v in config.items():
                monkeypatch.setenv(k, v)
            args = ["benchmark", "--mode", "live", "--limit", "1", "--output", "artifacts/live.json"]
            filename = "live.json"
        thread = Thread(target=server.serve_forever, daemon=True)
        thread.start()
        try:
            cli.main([*args, "--variant", "legacy"])
        finally:
            server.shutdown()
            thread.join()
    text = (tmp_path / "artifacts" / filename).read_text()
    report = json.loads(text)
    captured = capsys.readouterr()
    assert "Sentry HTTP 200 for 6/6 traces with matching releases" in captured.out
    if command == "preflight":
        assert len(report["conversations"]) == 2
        assert not (tmp_path / "artifacts/latest_benchmark.json").exists()
        for row in report["conversations"]:
            assert f"release={row['release']} conversation_id={row['conversation_id']}" in captured.out
            for turn in row["turns"]:
                assert f"trace_id={turn['trace_id']}" in captured.out
        for sensitive in (config["OPENAI_API_KEY"], config["SENTRY_DSN"], "must-ignore-shell-key"):
            assert sensitive not in captured.out + captured.err
    assert len(envelopes) == 6 and all(envelopes)
    ledger = report["sentry_receipts"]
    assert ledger["enabled"] and ledger["flushed"] and ledger["receipts_available"]
    assert ledger["expected_traces"] == ledger["http_200_matching_release"] == 6
    assert ledger["total_envelopes"] == ledger["http_200_envelopes"] == len(envelopes)
    assert ledger["receipt_status_counts"] == {"200": 6}
    assert ledger["transport_errors"] == ledger["dropped_spans"] == 0
    assert not ledger["failed_or_missing"]
    assert set(ledger["by_release"]) == {"tracegate@v0", "tracegate@v1"}
    for counts in ledger["by_release"].values():
        assert counts["http_200_matching_release"] == counts["expected_traces"] == 3
    assert all(
        t["sentry_http_status"] == 200 and t["receipt_verified"]
        for row in report["conversations"]
        for t in row["turns"]
    )
    for private in (*config.values(), "127.0.0.1", "http://", "Authorization"):
        assert private not in json.dumps(ledger)
    assert report["mode"] == "live" and report["provider"] == "litellm"
    assert len(model_calls) == sum(s["llm_calls"] for s in report["summary"].values())
    for path, auth, request in model_calls:
        assert path == "/v1/chat/completions" and auth == "Bearer test-only-key"
        assert request["model"] == "sample-model"
        assert "fakeSecret" not in json.dumps(request)
    assert "fakeSecret" not in text and "dev@example" not in text and "test-only-key" not in text
    assert "private-provider-field" not in text
    for summary in report["summary"].values():
        assert summary["total_input_tokens"] == 125 * summary["llm_calls"]
        assert summary["total_output_tokens"] == 31 * summary["llm_calls"]
        assert summary["rca_accuracy"] == 0
        assert summary["cost_per_resolved_incident_usd"] is None
    for row in report["conversations"]:
        assert row["turns"][-1]["response"]["decision"] == "hold"
        assert all(t["latency_ms"] > 0 for t in row["turns"])


def test_local_no_key_usage_fallback_and_http_failure(monkeypatch):
    monkeypatch.setenv("OPENAI_BASE_URL", "http://localhost:11434/v1")
    sleep = AsyncMock()
    monkeypatch.setattr(asyncio, "sleep", sleep)

    async def run():
        def mock(request):
            assert "Authorization" not in request.headers
            if json.loads(request.content)["messages"][0]["content"] == "error":
                return httpx.Response(503, text="sensitive internal details")
            return httpx.Response(200, json={"choices": [{"message": {"content": '{"cause":"unknown"}'}}]})

        async with httpx.AsyncClient(transport=httpx.MockTransport(mock)) as client:
            backend = Live(client)
            assert backend.provider == "ollama"
            reply = await backend.complete([{"role": "user", "content": "hi"}], "fast", None)
            assert reply.estimated_usage and reply.input_tokens and reply.output_tokens
            with pytest.raises(RuntimeError, match="HTTP 503") as err:
                await backend.complete([{"role": "user", "content": "error"}], "fast", None)
            assert "sensitive" not in str(err.value)
            assert [call.args[0] for call in sleep.await_args_list] == [1, 2, 4]

    asyncio.run(run())


def test_missing_sentry_receipt_is_reported_as_failure(tmp_path, monkeypatch, capsys):
    monkeypatch.chdir(tmp_path)
    monkeypatch.setenv("SENTRY_DSN", "https://test@example.invalid/42")
    monkeypatch.setattr(cli, "init_sentry", lambda: True)
    monkeypatch.setattr(cli, "flush_sentry", lambda: {})
    with pytest.raises(SystemExit, match="2"):
        cli.main(["benchmark", "--mode", "replay", "--sentry-smoke"])
    output = capsys.readouterr()
    assert "0/6 traces" in output.out and "lack HTTP 200 confirmation" in output.err
    saved = json.loads((tmp_path / "artifacts/sentry_smoke.json").read_text())
    ledger = saved["sentry_receipts"]
    assert ledger["expected_traces"] == 6 and ledger["http_200_matching_release"] == 0
    assert ledger["total_envelopes"] == 0 and len(ledger["failed_or_missing"]) == 6
    for row in saved["conversations"]:
        assert all(t["sentry_http_status"] is None and not t["receipt_verified"] for t in row["turns"])


def test_sdk_http_rejection_is_persisted_without_response_body(tmp_path, monkeypatch):
    class Reject(BaseHTTPRequestHandler):
        def do_POST(self):
            self.rfile.read(int(self.headers["Content-Length"]))
            self.send_response(503)
            self.end_headers()
            self.wfile.write(b"internal response details")

        def log_message(self, fmt, *args):
            pass

    monkeypatch.chdir(tmp_path)
    monkeypatch.setenv("NO_PROXY", "127.0.0.1")
    with ThreadingHTTPServer(("127.0.0.1", 0), Reject) as server:
        monkeypatch.setenv("SENTRY_DSN", f"http://test-only@127.0.0.1:{server.server_port}/1")
        thread = Thread(target=server.serve_forever, daemon=True)
        thread.start()
        try:
            with pytest.raises(SystemExit, match="2"):
                cli.main(["benchmark", "--ablation", "--sentry-smoke"])
        finally:
            server.shutdown()
            thread.join()
    text = (tmp_path / "artifacts/sentry_smoke_ablation.json").read_text()
    assert "internal response details" not in text and "test-only@" not in text
    report = json.loads(text)
    ledger = report["sentry_receipts"]
    assert ledger["expected_traces"] == 6 and ledger["http_200_matching_release"] == 0
    assert ledger["receipt_status_counts"] == {"503": 6}
    assert ledger["transport_errors"] == 6
    assert set(ledger["by_release"]) == {"tracegate@v0", "tracegate@guarded"}
    dropped = 0
    for row in report["conversations"]:
        for turn in row["turns"]:
            assert not turn["receipt_verified"]
            if row["sentry_eligible"]:
                assert turn["sentry_http_status"] == 503
                dropped += len(turn["spans"])
            else:
                assert turn["sentry_http_status"] is None
    assert ledger["dropped_spans"] == dropped > 0


def test_refuses_missing_remote_key(tmp_path, monkeypatch):
    monkeypatch.chdir(tmp_path)
    with pytest.raises(SystemExit, match="2"):
        cli.main(["benchmark", "--mode", "live", "--limit", "1"])
    assert not (tmp_path / "artifacts").exists()


@pytest.mark.parametrize(
    "bad_field,invalid",
    [
        ("SENTRY_DSN", "http://private-user@localhost/secret-invalid"),
        ("OPENAI_API_KEY", ""),
        ("OPENAI_BASE_URL", "https://private-token@example.org/v1"),
        ("TRACEGATE_MODEL", ""),
        ("TRACEGATE_INPUT_USD_PER_M", "private-invalid-rate"),
    ],
)
def test_preflight_rejects_invalid_env_before_sending(tmp_path, monkeypatch, capsys, bad_field, invalid):
    monkeypatch.chdir(tmp_path)
    monkeypatch.setattr(cli, "init_sentry", lambda **kwargs: pytest.fail("should not initialize Sentry"))
    settings = {
        "OPENAI_API_KEY": "private-api-key",
        "OPENAI_BASE_URL": "https://example.org/v1",
        "TRACEGATE_MODEL": "demo",
        "SENTRY_DSN": "https://private-user@example.org/42",
    }
    settings[bad_field] = invalid
    (tmp_path / ".env").write_text("\n".join(f"{k}={v}" for k, v in settings.items()))
    with pytest.raises(SystemExit, match="2"):
        cli.main(["preflight"])
    captured = capsys.readouterr()
    assert "private" not in captured.out + captured.err
    assert not (tmp_path / "artifacts").exists()


def test_preflight_permits_keyless_ollama(tmp_path):
    env_file = tmp_path / ".env"
    env_file.write_text(
        "OPENAI_API_KEY=\nOPENAI_BASE_URL=http://127.0.0.1:11434/v1\n"
        "TRACEGATE_MODEL=qwen3:8b\nSENTRY_DSN=https://test@example.org/42"
    )
    assert cli.preflight_settings(env_file)["OPENAI_API_KEY"] == ""
