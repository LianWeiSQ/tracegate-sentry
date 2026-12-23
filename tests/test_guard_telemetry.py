"""SDK wire checks using in-memory transports. No server or model account required."""

import asyncio
import json
import subprocess
import sys
from types import SimpleNamespace

import httpx
import pytest
import sentry_sdk

from tracegate import guard
from tracegate.agents import Agent
from tracegate.llm import Live
from tracegate.scenarios import INCIDENTS


class Sink(sentry_sdk.Transport):
    def __init__(self):
        super().__init__()
        self.spans = []
        self.events = []

    def capture_envelope(self, envelope):
        for item in envelope.items:
            if item.headers["type"] == "span":
                self.spans.extend(item.payload.json["items"])
            elif item.headers["type"] == "event":
                self.events.append(item.payload.json)

    def named(self, name):
        return [span for span in self.spans if span["name"] == name]


@pytest.fixture
def sink():
    transport = Sink()
    sentry_sdk.init(
        dsn="https://public@example.invalid/1",
        traces_sample_rate=1,
        transport=transport,
        default_integrations=False,
    )
    return transport


def attrs(span):
    return {k: field["value"] for k, field in span["attributes"].items()}


def test_cross_process_metadata_connects_real_envelopes(sink):
    # Child receives only serialized MCP params, never an inherited scope or live DSN.
    child = """
import json,sys,sentry_sdk
from tracegate import guard
class Server(sentry_sdk.Transport):
    def capture_envelope(self, envelope):
        for item in envelope.items:
            if item.headers["type"] == "span":
                for span in item.payload.json["items"]:
                    print(json.dumps([span["trace_id"], span.get("parent_span_id"),
                                      span["attributes"]["sentry.op"]["value"]]))
sentry_sdk.init(dsn="https://public@example.invalid/2",traces_sample_rate=1,
                transport=Server(),default_integrations=False)
with guard.continue_from_mcp(json.load(sys.stdin),name="compute"):
    pass
sentry_sdk.flush()
"""
    with guard.session("client") as g:
        original = {"arguments": {"n": 1}, "_meta": {"progressToken": 7}}

        def remote(n: int):
            outgoing = g.inject_mcp_meta(original)
            assert original["_meta"] == {"progressToken": 7}
            assert outgoing["arguments"] == {"n": n}
            assert outgoing["_meta"]["progressToken"] == 7
            assert set(g.propagation_headers()) == {"sentry-trace", "baggage"}
            assert g.propagation_headers().items() <= outgoing["_meta"].items()
            return json.loads(
                subprocess.check_output(
                    [sys.executable, "-B", "-c", child],
                    input=json.dumps(outgoing),
                    text=True,
                    timeout=8,
                    env={},
                )
            )

        trace, parent, operation = g.wrap(remote, read_only=True)(1)
    sentry_sdk.flush()
    (root,) = sink.named("invoke_agent agent")
    (caller,) = sink.named("execute_tool remote")
    assert trace == root["trace_id"] == caller["trace_id"] == g.trace_id
    assert parent == caller["span_id"] and caller["parent_span_id"] == root["span_id"]
    assert operation == "gen_ai.mcp_server"


def test_continuation_isolates_ambient_span_and_headers(sink):
    with sentry_sdk.start_span(name="dispatcher") as ambient:
        with guard.continue_from_mcp(
            {"Sentry-Trace": "a" * 32 + "-" + "b" * 16 + "-1", "ignored": "x"},
            op="rpc.server",
            name="worker",
        ) as server:
            assert sentry_sdk.get_current_span() is server
            with sentry_sdk.start_span(name="db"):
                pass
        assert sentry_sdk.get_current_span() is ambient
        with guard.continue_from_mcp({"_meta": None}) as empty:
            assert empty.trace_id not in (ambient.trace_id, server.trace_id)
    sentry_sdk.flush()
    (span,) = sink.named("worker")
    assert span["trace_id"] == "a" * 32 and span["parent_span_id"] == "b" * 16
    assert attrs(span)["sentry.op"] == "rpc.server"
    assert sink.named("db")[0]["parent_span_id"] == span["span_id"]


def test_no_sdk_does_not_invent_headers_or_mutate_params():
    params = {"name": "x", "_meta": {"request": "abc"}}
    assert guard.propagation_headers() == {}
    assert guard.inject_mcp_meta(params) == params
    with guard.continue_from_mcp({}):
        assert guard.propagation_headers() == {}


@pytest.mark.parametrize("as_object", [False, True])
def test_mcp_adapter_forwards_meta_and_detects_application_failure(sink, as_object):
    class Client:
        async def call_tool(self, name, arguments, *, meta):
            assert set(meta) == {"sentry-trace", "baggage"}
            assert name == "lookup" and arguments == {"number": 9}
            with guard.continue_from_mcp({"_meta": meta}, name="lookup server"):
                body = dict(isError=True, content="private-return-data")
                return SimpleNamespace(**body) if as_object else body

    with guard.session("mcp", emit_sentry_issue=True) as g:
        fn = g.mcp(Client(), dict(name="lookup", inputSchema={"type": "object"}), read_only=True)
        with pytest.raises(guard.MCPToolError):
            asyncio.run(fn(number=9))
    sentry_sdk.flush()
    (tool,) = sink.named("execute_tool lookup")
    (server,) = sink.named("lookup server")
    assert server["trace_id"] == tool["trace_id"] and server["parent_span_id"] == tool["span_id"]
    assert tool["status"] == "error"
    assert attrs(tool)["guard.mcp_status"] == "internal_error"
    assert attrs(tool)["guard.mcp_is_error"] is True
    assert attrs(tool)["guard.category"] == "mcp_tool_error"
    assert "private-return-data" not in json.dumps([sink.spans, sink.events])


@pytest.mark.parametrize(
    "category", ["schema_validation", "duplicate_loop", "unsafe_write_retry", "mcp_tool_error"]
)
def test_interception_is_filterable_and_issue_bound_to_exact_span(sink, category):
    def query(n: int):
        if category == "mcp_tool_error":
            return {"jsonrpc": "2.0", "result": {"isError": True, "content": "private-result"}}
        return "x" * 198

    with guard.session("test-chat", emit_sentry_issue=True) as g:
        tool = guard.wrap(query, read_only=category != "unsafe_write_retry")
        if category in ("duplicate_loop", "unsafe_write_retry"):
            tool(n=1)
        with pytest.raises(guard.GuardError):
            tool(n="private-argument" if category == "schema_validation" else 1)
        assert g.summary()["rejected"] == 1
    sentry_sdk.flush()
    (blocked,) = [s for s in sink.spans if attrs(s).get("guard.blocked")]
    fields = attrs(blocked)
    assert fields["guard.category"] == category and blocked["status"] == "error"
    assert fields["guard.saved_tokens_est"] == (50 if category == "duplicate_loop" else 0)
    (event,) = sink.events
    assert event["level"] == "warning" and event["fingerprint"] == ["tracegate", category, "query"]
    assert event["tags"]["guard.category"] == category
    assert event["tags"]["gen_ai.tool.name"] == "query"
    assert event["contexts"]["trace"]["span_id"] == blocked["span_id"]
    assert event["contexts"]["trace"]["trace_id"] == blocked["trace_id"]
    assert "private-" not in json.dumps([event, blocked])


@pytest.mark.parametrize(
    "session_flag,tool_flag,expected", [(False, None, 0), (True, False, 0), (False, True, 1)]
)
def test_per_tool_opt_in_and_openai_malformed_json(sink, session_flag, tool_flag, expected):
    with guard.session("cid", emit_sentry_issue=session_flag) as g:
        g.wrap(lambda: 1, name="test", emit_sentry_issue=tool_flag)
        with pytest.raises(guard.InvalidArguments):
            g.openai({"function": {"name": "test", "arguments": "not-json"}})
    sentry_sdk.flush()
    assert len(sink.events) == expected
    assert attrs(sink.named("execute_tool test")[0])["guard.category"] == "schema_validation"


def test_nested_sessions_restore_tool_registration(sink):
    with guard.session("outer") as outer:
        with guard.session("inner") as inner:
            guard.wrap(lambda: 1, name="child")
        guard.wrap(lambda: 1, name="parent")
    assert "parent" in outer.tools and "child" not in outer.tools and "child" in inner.tools
    with pytest.raises(RuntimeError):
        guard.wrap(lambda: 1)


def test_append_only_artifact_prefix_vs_rolling_summary(sink):
    def logs(turn: int):
        return {"events": [str(turn) * 20000]}

    history = [{"role": "system", "content": "Investigate"}]
    with guard.session("prefix") as g:
        tool = g.wrap(logs, read_only=True)
        for n in range(1, 4):
            prior = json.loads(json.dumps(history))
            result = tool(n)
            assert result["artifact_id"].startswith("artifact://")
            history.append({"role": "tool", "content": json.dumps(result)})
            assert guard.prefix_hash_stable(prior, history)
            rewritten = [{"role": "system", "content": f"Rolling summary {n}"}, *history[1:]]
            assert not guard.prefix_hash_stable(prior, rewritten)
            with g.chat("model", provider="demo", previous_inputs=prior, inputs=history) as usage:
                usage.update(input_tokens=200, output_tokens=3, cached_tokens=80)
        assert g.summary()["cached_tokens"] == 240 and g.summary()["total_tokens"] == 609
    sentry_sdk.flush()
    chats = sink.named("chat model")
    assert len(chats) == 3
    for span in chats:
        assert attrs(span)["guard.prefix_hash_stable"] is True
        assert attrs(span)["gen_ai.usage.input_tokens.cached"] == 80
        assert attrs(span)["gen_ai.usage.total_tokens"] == 203
        assert "gen_ai.input.messages" not in attrs(span)
    assert not guard.prefix_hash_stable([{"a": 1, "b": 2}], [{"b": 2, "a": 1}])


@pytest.mark.parametrize("cache", [None, 0, -1, 999, False])
def test_cache_absent_invalid_or_measured_zero(sink, cache):
    with guard.session("usage") as g:
        with g.chat("model", provider="demo") as usage:
            usage.update(input_tokens=5, output_tokens=1, cached_tokens=cache)
    sentry_sdk.flush()
    fields = attrs(sink.named("chat model")[0])
    assert ("gen_ai.usage.input_tokens.cached" in fields) == (type(cache) is int and cache == 0)
    assert fields["gen_ai.usage.total_tokens"] == 6


@pytest.mark.parametrize(
    "source", ["prompt_tokens_details", "input_tokens_details", "prompt_cache_hit_tokens"]
)
def test_model_cache_usage_reaches_benchmark_spans(source):
    def respond(request):
        usage = {
            "prompt_tokens": 50,
            "completion_tokens": 10,
            source: 16 if source == "prompt_cache_hit_tokens" else {"cached_tokens": 16},
        }
        return httpx.Response(200, json={"choices": [{"message": {"content": "{}"}}], "usage": usage})

    async def run():
        async with httpx.AsyncClient(transport=httpx.MockTransport(respond)) as client:
            model = Live(client, {"OPENAI_BASE_URL": "http://localhost/v1"})
            return await Agent(INCIDENTS[0], "tracegate_guarded", model, "cache").turn(1, 0)

    fields = asyncio.run(run())["spans"][1]["attributes"]
    assert fields["gen_ai.usage.input_tokens.cached"] == 16 and fields["gen_ai.usage.total_tokens"] == 60


def test_concurrent_rpc_keep_their_parent_after_await(sink):
    async def run():
        with guard.session("parallel") as g:

            async def request(n: int):
                outgoing = g.propagation_headers()
                await asyncio.sleep(0)
                assert outgoing == g.propagation_headers()
                with g.continue_from_mcp(outgoing, name=f"worker {n}") as server:
                    await asyncio.sleep(0)
                    assert sentry_sdk.get_current_span() is server
                return n

            remote = g.wrap(request, read_only=True)
            assert await asyncio.gather(*(remote(i) for i in range(3))) == [0, 1, 2]

    asyncio.run(run())
    sentry_sdk.flush()
    (agent,) = sink.named("invoke_agent agent")
    callers = sink.named("execute_tool request")
    assert len(callers) == 3
    assert all(s["parent_span_id"] == agent["span_id"] for s in callers)
    servers = [s for s in sink.spans if s["name"].startswith("worker ")]
    assert {s["parent_span_id"] for s in servers} == {s["span_id"] for s in callers}
    assert {s["trace_id"] for s in sink.spans} == {agent["trace_id"]}


def test_issue_processor_does_not_change_host_message_settings(sink):
    with guard.session("host", emit_sentry_issue=True) as g:
        tool = g.wrap(lambda: 1, name="fetch")
        guard.attempt(tool, unexpected="do-not-export")
        sentry_sdk.capture_message("host message")
    sentry_sdk.flush()
    alert, host = sink.events
    assert not alert["threads"]["values"] and "do-not-export" not in json.dumps(alert)
    assert host["threads"]["values"] and "fingerprint" not in host
    assert "guard.category" not in host.get("tags", {})


@pytest.mark.parametrize("hits, expected", [([17, 11], 28), ([None, 11], None), ([17, None], None)])
def test_reasoning_retry_only_aggregates_complete_cache_reports(hits, expected):
    def respond(request):
        value = hits.pop(0)
        usage = {
            "prompt_tokens": 50,
            "completion_tokens": 10,
            "completion_tokens_details": {"reasoning_tokens": 5},
        }
        if value is not None:
            usage["prompt_tokens_details"] = {"cached_tokens": value}
        choice = {"message": {"content": "{}"}, "finish_reason": "length" if hits else "stop"}
        return httpx.Response(200, json={"choices": [choice], "usage": usage})

    async def run():
        async with httpx.AsyncClient(transport=httpx.MockTransport(respond)) as client:
            llm = Live(client, {"OPENAI_BASE_URL": "http://localhost/v1", "TRACEGATE_MODEL": "deepseek"})
            return await llm.complete([], "fast", None, max_tokens=200)

    reply = asyncio.run(run())
    assert reply.input_tokens == 100 and reply.cached_tokens == expected


@pytest.mark.parametrize(
    "params", [None, 12, "bad", [], {"_meta": 42}, {"_meta": "bad"}, {"_meta": [["k", "v"]]}]
)
def test_malformed_mcp_params_are_safe_and_isolated(sink, params):
    with sentry_sdk.start_span(name="caller") as parent:
        outgoing = guard.inject_mcp_meta(params)
        if params is None or isinstance(params, dict):
            assert outgoing == {"_meta": guard.propagation_headers()}
        else:
            assert outgoing == {}
        with guard.continue_from_mcp(params) as fresh:
            assert fresh.trace_id != parent.trace_id
        assert sentry_sdk.get_current_span() is parent


@pytest.mark.parametrize("flag", [True, 1, "true", "  TrUE  "])
@pytest.mark.parametrize("shape", ["mapping", "namespace", "rpc", "custom"])
def test_mcp_intercepts_status_before_serialization(sink, flag, shape):
    class Response:
        isError = flag

        def model_dump(self):
            pytest.fail("MCP failures must not reach serialization")

    class Client:
        async def call_tool(self, name, arguments):
            payload = {"isError": flag, "content": "private-error-text"}
            return {
                "mapping": payload,
                "namespace": SimpleNamespace(**payload),
                "rpc": {"jsonrpc": "2.0", "result": SimpleNamespace(**payload)},
                "custom": Response(),
            }[shape]

    with guard.session("mcp-fail", emit_sentry_issue=True) as g:
        fn = g.mcp(Client(), {"name": "lookup", "inputSchema": {"type": "object"}})
        with pytest.raises(guard.MCPToolError):
            asyncio.run(fn())
    sentry_sdk.flush()
    (tool,) = sink.named("execute_tool lookup")
    assert tool["status"] == "error" and attrs(tool)["guard.mcp_is_error"] is True
    assert sink.events[0]["fingerprint"] == ["tracegate", "mcp_tool_error", "lookup"]
    assert "private-error-text" not in json.dumps([sink.events, sink.spans])


@pytest.mark.parametrize("flag", [False, 0, None, "false", "1", "not true"])
def test_required_mcp_meta_offline_and_nested_namespace_result(flag):
    class Client:
        async def call_tool(self, name, arguments, *, meta):
            assert meta == {} and arguments == {"limit": 5}
            return SimpleNamespace(isError=flag, content=[SimpleNamespace(text="ok")])

    with guard.session("offline") as g:
        fn = g.mcp(Client(), {"name": "lookup", "inputSchema": {"type": "object"}})
        assert asyncio.run(fn(limit=5)) == {"isError": flag, "content": [{"text": "ok"}]}


def test_optional_meta_default_kept_offline():
    class Client:
        async def call_tool(self, name, arguments, *, meta=None):
            assert meta is None
            return "ok"

    with guard.session("offline") as g:
        assert asyncio.run(g.mcp(Client(), {"name": "lookup", "inputSchema": {}})()) == "ok"


def test_custom_result_serialization_and_compaction():
    class Dumpable:
        def __init__(self):
            self.internal = "not-part-of-the-export"

        def model_dump(self):
            return {"records": [SimpleNamespace(text="x" * 2000)]}

    class WithFields:
        def __init__(self):
            self.value = 7

        def model_dump(self):
            raise ValueError("requires context")

    class TextOnly:
        __slots__ = ()

        def __str__(self):
            return "done"

    class Client:
        async def call_tool(self, name, arguments):
            return [WithFields(), TextOnly()]

    with guard.session("custom") as g:
        fn = g.mcp(Client(), {"name": "lookup", "inputSchema": {}})
        assert asyncio.run(fn()) == [{"value": 7}, "done"]
        assert g.wrap(lambda: SimpleNamespace(isError=False), name="plain")() == {"isError": False}
        result = g.wrap(Dumpable, name="dump")()
        assert result["keys"] == ["records"]
        assert g.read_artifact_slice(result["artifact_id"], "records[0]")["data"] == {"text": "x" * 2000}
        with pytest.raises(guard.MCPToolError):
            g.wrap(lambda: SimpleNamespace(isError="TRUE"), name="direct")()
