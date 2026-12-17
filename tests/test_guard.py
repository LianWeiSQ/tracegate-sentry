import asyncio
import hashlib
import json
import subprocess
import sys
from pathlib import Path
from types import SimpleNamespace

import pytest
import sentry_sdk
from pydantic import BaseModel, Field

from tracegate import guard
from tracegate.privacy import encode, redact


class Query(BaseModel):
    limit: int = Field(gt=0, le=100)
    page: int = 1


def test_quickstart_offline():
    script = Path(__file__).resolve().parents[1] / "examples/quickstart_5_lines.py"
    assert len([line for line in script.read_text().splitlines() if line.strip()]) == 5
    out = subprocess.check_output([sys.executable, "-B", script], text=True, timeout=2)
    assert all(
        fragment in out for fragment in ("InvalidArguments", "DuplicateCall", "artifact://", "22002")
    )


def test_canonical_loop_and_invalid_preflight_do_not_run_tool(monkeypatch):
    monkeypatch.setattr(sentry_sdk, "init", lambda **kw: pytest.fail("replaced host SDK"))
    calls = []
    with guard.session("chat") as g:

        def fetch(limit, page):
            calls.append((limit, page))
            return {"page": page}

        fn = g.wrap(fetch, schema=Query, read_only=True)
        error = guard.attempt(fn, limit="private-value")
        assert error["error"] == "InvalidArguments" and "private-value" not in str(error)
        assert guard.attempt(fn, limit="private-value")["error"] == "DuplicateCall"
        with pytest.raises(guard.InvalidArguments):
            fn(limit=1, unexpected=True)
        assert not calls
        assert fn(2) == {"page": 1}
        with pytest.raises(guard.DuplicateCall):
            fn(page=1, limit=2)
        assert calls == [(2, 1)]
    with pytest.raises(RuntimeError):
        fn(3)


def test_write_ambiguous_outcome_is_never_retried_even_with_changed_arguments():
    calls = []

    def post(n: int):
        calls.append(n)
        raise TimeoutError

    with guard.session("write") as g:
        fn = g.wrap(post)
        with pytest.raises(TimeoutError):
            fn(2)
        for n in (2, 3):
            with pytest.raises(guard.WriteRetryBlocked):
                fn(n)
        assert calls == [2] and g.summary()["errors"] == 1


def test_async_concurrent_duplicates_block_before_dispatch():
    calls = []

    async def reserve(n: int):
        calls.append(n)
        await asyncio.sleep(0)
        return n

    async def run():
        with guard.session("write") as g:
            fn = g.wrap(reserve)
            results = await asyncio.gather(fn(1), fn(2), return_exceptions=True)
            assert results[0] == 1 and isinstance(results[1], guard.WriteRetryBlocked)

    asyncio.run(run())
    assert calls == [1]


def test_compacted_artifacts_are_redacted_bounded_and_session_local():
    raw = {"events": [{"email": "test@example.org"}, {"marker": "ok"}], "text": "a" * 10000}
    with guard.session("first") as g:
        tool = g.wrap(lambda: raw)
        uri = tool()["artifact_id"]
        assert uri == "artifact://" + hashlib.sha256(encode(redact(raw)).encode()).hexdigest()
        assert g.read_artifact_slice(uri, "events[0]")["data"]["email"] == "[EMAIL]"
        call = {
            "function": {
                "name": "read_artifact_slice",
                "arguments": encode({"artifact_id": uri, "key_or_line_range": "events[1]"}),
            }
        }
        assert g.openai(call)["data"]["marker"] == "ok"
        for key in ("text", "0-3", "1-21", "events[2]", "missing"):
            with pytest.raises(guard.GuardError):
                g.read_artifact_slice(uri, key)
    with guard.session("second") as g:
        with pytest.raises(guard.GuardError):
            g.read_artifact_slice(uri, "events")
    with guard.session("tiny", max_artifact_bytes=50) as g:
        with pytest.raises(guard.GuardError):
            g.wrap(lambda: raw)()


def test_mcp_openai_json_schema_and_formats():
    schema = {
        "type": "object",
        "properties": {"since": {"type": "string", "format": "date-time"}},
        "required": ["since"],
        "additionalProperties": False,
    }
    calls = []

    class Client:
        async def call_tool(self, name, arguments):
            calls.append((name, arguments))
            return {"matches": 4}

    async def run():
        with guard.session("mcp") as g:
            query = g.mcp(Client(), SimpleNamespace(name="query", inputSchema=schema), read_only=True)
            assert {d["function"]["name"] for d in g.definitions} == {"query", "read_artifact_slice"}
            with pytest.raises(guard.InvalidArguments, match="format"):
                await query(since="last week")
            call = SimpleNamespace(
                function=SimpleNamespace(name="query", arguments=encode({"since": "2026-01-01T08:30:00Z"}))
            )
            assert (await g.openai(call))["matches"] == 4
            assert calls == [("query", {"since": "2026-01-01T08:30:00Z"})]
            for arg in ("[]", "broken JSON"):
                with pytest.raises(guard.InvalidArguments):
                    g.openai({"function": {"name": "query", "arguments": arg}})

    asyncio.run(run())


@pytest.mark.parametrize("capture", [True, False])
def test_native_envelope_respects_parent_privacy_and_summary(capture):
    class Sink(sentry_sdk.Transport):
        def __init__(self):
            super().__init__()
            self.items = []

        def capture_envelope(self, envelope):
            for item in envelope.items:
                if item.headers["type"] == "span":
                    self.items.extend(item.payload.json["items"])

    sink = Sink()
    sentry_sdk.init(
        dsn="https://public@example.invalid/1",
        transport=sink,
        traces_sample_rate=1,
        default_integrations=False,
        data_collection={"gen_ai": {"inputs": True, "outputs": True}},
    )
    client = sentry_sdk.get_client()
    with sentry_sdk.start_span(name="host") as parent:
        with guard.session("nested", agent_name="test-agent", capture_content=capture) as g:
            with g.chat(
                "test-model",
                provider="test",
                inputs=[{"role": "user", "content": "email test@example.com"}],
            ) as usage:
                usage.update(input_tokens=20, output_tokens=3, estimated_cost_usd=0.002, output="ready")
            fn = g.wrap(lambda **kw: kw, schema=Query, name="query", read_only=True)
            call = {"id": "tool-123", "function": {"name": "query", "arguments": encode({"limit": 1})}}
            assert g.openai(call)["page"] == 1
            with pytest.raises(guard.DuplicateCall):
                fn(limit=1)
            assert g.summary()["total_tokens"] == 23 and g.summary()["estimated_cost_usd"] == 0.002
        assert sentry_sdk.get_client() is client
    sentry_sdk.flush()
    assert len(sink.items) == 5
    root = next(s for s in sink.items if s["name"] == "invoke_agent test-agent")
    assert root["parent_span_id"] == parent.span_id
    assert root["attributes"]["tracegate.total_tokens"]["value"] == 23
    children = [s for s in sink.items if s.get("parent_span_id") == root["span_id"]]
    assert len(children) == 3
    for child in children:
        attrs = {k: v["value"] for k, v in child["attributes"].items()}
        assert attrs["gen_ai.conversation.id"] == "nested"
        if child["name"].startswith("chat "):
            assert attrs["gen_ai.usage.total_tokens"] == 23
            assert ("gen_ai.input.messages" in attrs) == ("gen_ai.output.messages" in attrs) == capture
        if child["status"] == "error":
            assert attrs["error.type"] == "DuplicateCall" and attrs["tracegate.attempt"] == 2
        elif child["name"] == "execute_tool query":
            assert attrs["gen_ai.tool.call.id"] == "tool-123"
            assert (
                ("gen_ai.tool.call.arguments" in attrs) == ("gen_ai.tool.call.result" in attrs) == capture
            )
    assert "test@example.com" not in json.dumps(sink.items)
