"""A loopback model and Sentry endpoint exercise both HTTP paths without credentials."""

import asyncio
import json
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from threading import Thread

import httpx
import pytest

from tracegate import cli
from tracegate.llm import Live
from tracegate.scenarios import INCIDENTS
from tracegate.tools import PRIMARY, Tools


def test_live_cli_and_flush(monkeypatch, tmp_path):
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
        monkeypatch.setenv("OPENAI_BASE_URL", f"http://127.0.0.1:{port}/v1/")
        monkeypatch.setenv("OPENAI_API_KEY", "test-only-key")
        monkeypatch.setenv("TRACEGATE_MODEL", "sample-model")
        monkeypatch.setenv("TRACEGATE_PROVIDER", "litellm")
        monkeypatch.setenv("SENTRY_DSN", f"http://public@127.0.0.1:{port}/1")
        thread = Thread(target=server.serve_forever, daemon=True)
        thread.start()
        try:
            cli.main(["benchmark", "--mode", "live", "--limit", "1", "--output", "artifacts/live.json"])
        finally:
            server.shutdown()
            thread.join()
    text = (tmp_path / "artifacts/live.json").read_text()
    report = json.loads(text)
    assert len(envelopes) == 6 and all(envelopes)
    assert report["mode"] == "live" and report["provider"] == "litellm"
    assert len(model_calls) == sum(s["llm_calls"] for s in report["summary"].values())
    for path, auth, request in model_calls:
        assert path == "/v1/chat/completions" and auth == "Bearer test-only-key"
        assert request["model"] == "sample-model"
        assert "fakeSecret" not in json.dumps(request)
    assert "fakeSecret" not in text and "dev@example" not in text and "test-only-key" not in text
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

    asyncio.run(run())


def test_refuses_missing_remote_key(tmp_path, monkeypatch):
    monkeypatch.chdir(tmp_path)
    with pytest.raises(SystemExit, match="2"):
        cli.main(["benchmark", "--mode", "live", "--limit", "1"])
    assert not (tmp_path / "artifacts").exists()
