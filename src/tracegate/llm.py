"""OpenAI-compatible live calls and a deterministic, evidence-only replay backend."""

import asyncio
import hashlib
import json
import math
import os
import re
from collections.abc import Mapping
from dataclasses import asdict, dataclass
from urllib.parse import urlparse

import httpx

from .privacy import encode, redact


@dataclass(frozen=True)
class Rates:
    input_usd_per_million: float = 0.15
    output_usd_per_million: float = 0.60

    def __post_init__(self):
        if not all(math.isfinite(x) and x >= 0 for x in asdict(self).values()):
            raise ValueError("prices must be finite nonnegative numbers")

    def cost(self, inputs, outputs):
        return (inputs * self.input_usd_per_million + outputs * self.output_usd_per_million) / 1_000_000


@dataclass
class Reply:
    data: dict
    text: str
    input_tokens: int
    output_tokens: int
    duration_ms: int = 0
    estimated_usage: bool = False
    native_tool_call: bool = False


def tokens(text: str) -> int:
    """Offline approximation for English and JSON, including short numeric and punctuation runs."""
    return sum(
        math.ceil(len(word) / (3 if word.isdigit() else 2 if not word.isalnum() else 6))
        for word in re.findall(r"[A-Za-z]+|\d+|[^\w\s]+|_|[^\x00-\x7f]", text)
    )


def prompt_tokens(messages, definition):
    return (
        3
        + sum(4 + tokens(m["content"]) for m in messages)
        + (tokens(encode(definition)) if definition else 0)
    )


def as_object(text: str) -> dict:
    try:
        text = text.strip().removeprefix("```json").removeprefix("```").removesuffix("```")
        value = json.loads(text)
    except (ValueError, TypeError):
        return {}
    return value if isinstance(value, dict) else {}


class Live:
    mode = "live"

    def __init__(self, client: httpx.AsyncClient, settings: Mapping[str, str] = os.environ):
        self.client = client
        self.model = settings.get("TRACEGATE_MODEL") or "gpt-4o-mini"
        base = (settings.get("OPENAI_BASE_URL") or "https://api.openai.com/v1").rstrip("/")
        self.endpoint = base + "/chat/completions"
        host = urlparse(base).hostname
        local = host in {"localhost", "127.0.0.1", "::1"}
        self.provider = settings.get("TRACEGATE_PROVIDER") or {
            "api.openai.com": "openai",
            "api.deepseek.com": "deepseek",
            "openrouter.ai": "openrouter",
            "dashscope.aliyuncs.com": "alibaba",
            "dashscope-intl.aliyuncs.com": "alibaba",
        }.get(
            host,
            "ollama"
            if local and ":11434" in base
            else "deepseek"
            if self.model.startswith("deepseek-")
            else "openai_compatible",
        )
        self.key = settings.get("OPENAI_API_KEY")
        if not self.key and not local:
            raise ValueError("live mode requires OPENAI_API_KEY for a remote provider")
        if not local and urlparse(base).scheme != "https":
            raise ValueError("use HTTPS for remote providers")

    async def complete(
        self, messages: list, role: str, definition: dict | None, *, max_tokens: int | None = None
    ) -> Reply:
        body = {"model": self.model, "messages": messages}
        if max_tokens is not None:
            body["max_tokens"] = max_tokens
            if self.provider == "deepseek":
                # Reserve the small response budget for the structured answer.
                body["thinking"] = {"type": "disabled"}
        if definition:
            body["tools"] = [definition]
        headers = {"Authorization": f"Bearer {self.key}"} if self.key else {}
        # Bound retries to transient service failures. Schema re-planning is a
        # separate model call recorded by Agent.primary, never retried here.
        for attempt in range(4):
            try:
                response = await self.client.post(self.endpoint, headers=headers, json=body)
            except (httpx.ConnectError, httpx.ConnectTimeout):
                if attempt == 3:
                    raise
            else:
                if response.status_code not in {429, 500, 502, 503, 504} or attempt == 3:
                    break
            await asyncio.sleep(2**attempt)
        if not response.is_success:
            raise RuntimeError(f"Chat Completions returned HTTP {response.status_code}")
        try:
            payload = response.json()
            message = payload["choices"][0]["message"]
            if not isinstance(message, dict):
                raise TypeError
        except (ValueError, KeyError, IndexError, TypeError) as exc:
            raise RuntimeError("Missing Chat Completions message") from exc
        calls = message.get("tool_calls") or []
        text = message.get("content") or ""
        if calls and definition:
            function = calls[0]["function"]
            if function["name"] != definition["function"]["name"]:
                raise RuntimeError("provider returned an unexpected tool")
            text = function["arguments"]
        if not isinstance(text, str):
            text = encode(text)
        data = redact(as_object(text))
        usage = payload.get("usage") or {}
        prompt = usage.get("prompt_tokens")
        completion = usage.get("completion_tokens")
        return Reply(
            data,
            encode(data) if data else redact(text),
            prompt if prompt is not None else prompt_tokens(messages, definition),
            completion if completion is not None else tokens(text),
            estimated_usage=prompt is None or completion is None,
            native_tool_call=bool(calls and definition),
        )


def _plan(messages: list, tool: str) -> dict:
    """Model common arg mistakes on the wire. The same inputs fail for either agent."""
    task = json.loads(messages[1]["content"])
    alert = task["alert"]
    service = alert["service"]
    params = {"service": service}
    correction = messages[-1]["content"]
    attempts = len(messages[2:]) // 2
    # Verbose server errors often lead to repeated identical requests. An exact
    # schema hint usually works on the next call, with one sticky regex dialect.
    seed = int(hashlib.sha256(service.encode()).hexdigest()[:8], 16)
    sticky = "[" in alert["fingerprint"]
    confused = attempts < (2 + seed % 2) and (
        not attempts or not correction.startswith("Use exactly ") or sticky
    )
    if tool == "query_error_events":
        pattern = re.escape(alert["fingerprint"])
        params.update(start_ts=alert["start_ts"], end_ts=alert["end_ts"], pattern=pattern)
        if confused and pattern != alert["fingerprint"]:
            params["pattern"] = alert["fingerprint"]
        elif confused and seed % 3 == 0:
            del params["start_ts"], params["end_ts"]
            params["time_window"] = "last_1h"
    elif tool == "fetch_git_blame_diff":
        params["revision"] = alert["revision"]
        if confused and seed % 4 == 1:
            params["service"] = service + "-prod"
    else:
        params["intervention"] = task["prior"] if task["prior"] in ("deploy", "dependency") else "deploy"
    return params


def _diagnose(messages: list, role: str) -> dict:
    """Infer from the same visible tool observations as live. No fixture or answer access."""
    evidence = {}
    votes = []
    for message in messages:
        if message["role"] != "user":
            continue
        data = as_object(message["content"])
        evidence.update(data.get("observation", {}))
        votes.extend(data.get("hypotheses", []))
    event = evidence.get("event_signal")
    metric = evidence.get("metric_signal")
    cohorts = evidence.get("cohorts", {})
    previous = cohorts.get("previous_error_pct")
    revision = None
    if previous is not None:
        ratio = previous / cohorts["current_error_pct"]
        revision = "deploy" if ratio <= 0.4 else "dependency" if ratio >= 0.7 else None

    reasons = [f"{evidence.get('exception')} points to {event}"]
    if metric:
        reasons.append(
            f"{evidence['metric']} moved from {evidence['baseline']} to {evidence['observed']} ({metric})"
        )
    if previous is not None:
        reasons.append(f"previous revision errors {previous}% vs {cohorts['current_error_pct']}%")
    decision = "hold"
    if role == "release":
        choice = revision or event
    elif role == "runtime":
        choice = metric or event
    elif role == "judge":
        # Prefer matched control evidence to a vote by correlated specialists.
        candidates = [item.get("cause") for item in votes]
        choice = revision or max(("deploy", "dependency"), key=candidates.count)
        reasons.append(f"reviewed {len(votes)} hypotheses")
    else:
        choice = event or metric
    if "canary_error_pct" in evidence:
        after = evidence["canary_error_pct"]
        control = evidence["control_error_pct"]
        intervention = evidence["intervention"]
        reasons.append(f"{evidence['action']} measured {after}% errors against {control}% control")
        if after < 1 and control >= 5:
            choice = intervention
            decision = "proceed"
        elif after >= 0.8 * control and role == "judge":
            choice = "dependency" if intervention == "deploy" else "deploy"
    detail = evidence.get("causes", {}).get(choice, "insufficient evidence")
    return {
        "cause": choice or "unknown",
        "reason": f"{detail}. " + ". ".join(reasons) + ".",
        "decision": decision,
    }


class Replay:
    mode = "replay"
    model = "tracegate-replay-v1"
    provider = "tracegate"

    async def complete(
        self, messages: list, role: str, definition: dict | None, *, max_tokens: int | None = None
    ) -> Reply:
        # Give all sibling routes a start time before advancing virtual time.
        await asyncio.sleep(0)
        data = _plan(messages, definition["function"]["name"]) if definition else _diagnose(messages, role)
        if max_tokens is not None and not definition:
            data = {"cause": data["cause"], "reason": data["reason"][:120]}
        text = encode(data)
        if max_tokens is not None and tokens(text) > max_tokens:
            data, text = {}, "{}"
        prompt = prompt_tokens(messages, definition)
        completion = tokens(text)
        jitter = hashlib.sha256((text + role).encode()).digest()[0]
        # Simulated time to first token + prompt prefill + decoding at 64 tok/s.
        duration = round(180 + jitter + prompt / 3.2 + completion * 1000 / 64)
        return Reply(data, text, prompt, completion, duration, True)
