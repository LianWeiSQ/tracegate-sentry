"""Wire-level compatibility checks without remote credentials or network I/O."""

import asyncio
import json
from dataclasses import asdict

import httpx
import pytest

from tracegate.agents import Agent
from tracegate.llm import Live
from tracegate.scenarios import INCIDENTS
from tracegate.v3 import V3Policy


def payload(content="{}", reasoning=0, finish="stop"):
    return httpx.Response(
        200,
        json={
            "choices": [
                {
                    "message": {"content": content, "reasoning_content": "must-never-escape"},
                    "finish_reason": finish,
                }
            ],
            "usage": {
                "prompt_tokens": 50,
                "completion_tokens": reasoning + 5,
                "completion_tokens_details": {"reasoning_tokens": reasoning},
            },
        },
    )


def settings(model):
    # Intentionally contradictory provider. Cap selection belongs to the actual model.
    return {
        "TRACEGATE_MODEL": model,
        "TRACEGATE_PROVIDER": "deepseek",
        "OPENAI_BASE_URL": "http://localhost/v1",
    }


@pytest.mark.parametrize(
    "model", ["GLM-5.3", "vendor/kimi-k3", "o1", "o3-mini", "gpt-5", "GPT-6", "custom"]
)
def test_non_deepseek_has_reasoning_room_and_reports_wire_budget(model):
    requests = []

    def handler(req):
        requests.append(json.loads(req.content))
        return payload(reasoning=1100)

    async def run():
        async with httpx.AsyncClient(transport=httpx.MockTransport(handler)) as client:
            backend = Live(client, settings(model) | {"TRACEGATE_TURN_TIMEOUT_S": "61"})
            agent = Agent(INCIDENTS[0], "tracegate_guarded", backend, "test")
            return await agent.turn(1, 0)

    turn = asyncio.run(run())
    (body,) = requests
    a = turn["spans"][1]["attributes"]
    assert body["max_tokens"] == 2048 and "thinking" not in body
    assert a["gen_ai.request.max_tokens"] == a["tracegate.effective_max_tokens"] == body["max_tokens"]
    assert a["tracegate.requested_max_tokens"] == 200 and a["gen_ai.usage.reasoning.output_tokens"] == 1100
    assert turn["spans"][0]["attributes"]["tracegate.turn_timeout_s"] == 61
    assert "must-never-escape" not in json.dumps(turn)


def test_adaptive_reasoning_expansion_and_combined_usage():
    bodies = []

    def handler(req):
        bodies.append(json.loads(req.content))
        if len(bodies) == 1:
            return payload("", 195, "length")
        return payload('{"decision":"hold"}', 100)

    async def run():
        async with httpx.AsyncClient(transport=httpx.MockTransport(handler)) as client:
            backend = Live(client, settings("router/DeepSeek-reasoning") | {"TRACEGATE_PROVIDER": "router"})
            first = await backend.complete([], "fast", None, max_tokens=200)
            await backend.complete([], "fast", None, max_tokens=4096)
            return first

    reply = asyncio.run(run())
    assert [b["max_tokens"] for b in bodies] == [200, 2048, 4096]
    assert bodies[0]["thinking"] == {"type": "disabled"}
    assert all("thinking" not in b for b in bodies[1:])
    assert (reply.input_tokens, reply.output_tokens, reply.reasoning_tokens) == (100, 305, 295)
    assert reply.effective_max_tokens == 2048 and reply.attempts == 2
    assert reply.data == {"decision": "hold"} and "must-never-escape" not in json.dumps(asdict(reply))


def test_gateway_strips_incompatible_fields_and_remembers_negotiation():
    bodies = []

    def handler(req):
        body = json.loads(req.content)
        bodies.append(body)
        if "thinking" in body:
            return httpx.Response(400, json={"error": {"param": "thinking", "message": "unsupported"}})
        if "max_tokens" in body:
            return httpx.Response(
                400, json={"error": {"message": "Use max_completion_tokens instead of max_tokens"}}
            )
        if "tools" in body:
            return httpx.Response(400, json={"error": {"message": "tools not supported"}})
        return payload('{"service":"test"}')

    async def run():
        async with httpx.AsyncClient(transport=httpx.MockTransport(handler)) as client:
            backend = Live(client, settings("DeepSeek-v4"))
            tool = {"type": "function", "function": {"name": "lookup", "parameters": {"type": "object"}}}
            return [await backend.complete([], "planner", tool, max_tokens=200) for _ in range(2)]

    first, second = asyncio.run(run())
    assert first.attempts == 4 and first.data == second.data and second.attempts == 1
    assert bodies[-1] == bodies[-2] and bodies[-1]["max_completion_tokens"] == 2048
    assert "tools" not in bodies[-1] and "thinking" not in bodies[-1]
    assert "lookup" in bodies[-1]["messages"][-1]["content"] and not first.native_tool_call


def test_unrelated_400_does_not_disable_budget_or_expose_body():
    requests = []

    async def run():
        def handler(req):
            requests.append(req)
            return httpx.Response(400, json={"error": {"message": "private account error"}})

        async with httpx.AsyncClient(transport=httpx.MockTransport(handler)) as client:
            await Live(client, settings("kimi-k3")).complete([], "fast", None, max_tokens=320)

    with pytest.raises(RuntimeError, match="HTTP 400") as exc:
        asyncio.run(run())
    assert "private" not in str(exc.value)
    assert len(requests) == 1


def test_turn_budget_default_and_environment(monkeypatch):
    monkeypatch.delenv("TRACEGATE_TURN_TIMEOUT_S", raising=False)
    assert V3Policy().turn_timeout_s == 45
    monkeypatch.setenv("TRACEGATE_TURN_TIMEOUT_S", "53.5")
    assert V3Policy().turn_timeout_s == 53.5
    for invalid in ("0", "-1", "nan", "inf", "oops"):
        monkeypatch.setenv("TRACEGATE_TURN_TIMEOUT_S", invalid)
        with pytest.raises(ValueError):
            V3Policy()
