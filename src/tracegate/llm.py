"""OpenAI-compatible live calls and a deterministic, evidence-only replay backend."""

import asyncio
import hashlib
import json
import math
import os
import re
from collections.abc import Mapping
from dataclasses import asdict, dataclass
from functools import lru_cache
from pathlib import Path
from urllib.parse import urlparse

import httpx

from .privacy import encode, redact

REASONING_FLOOR = 2048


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
    attempts: int = 1
    tool_call_id: str | None = None
    finish_reason: str | None = None
    response_model: str | None = None
    effective_max_tokens: int | None = None
    reasoning_tokens: int = 0
    compatibility_fallbacks: tuple[str, ...] = ()
    cached_tokens: int | None = None


class NullLLM:
    """Pluggable negative control. There is no outbound request or billable usage."""

    provider = "control"
    model = "none"

    def __init__(self, mode="replay"):
        self.mode = mode

    async def complete(self, messages, role, definition=None, **kwargs):
        return Reply({}, "{}", 0, 0)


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
        self._deepseek = "deepseek" in self.model.lower()
        self._reasoning = not self._deepseek
        self._budget_field = "max_tokens"
        self._allow_thinking_field = self._deepseek
        self._native_tools = True
        self.turn_timeout_s = None
        if settings.get("TRACEGATE_TURN_TIMEOUT_S"):
            self.turn_timeout_s = float(settings["TRACEGATE_TURN_TIMEOUT_S"])
            if not math.isfinite(self.turn_timeout_s) or self.turn_timeout_s <= 0:
                raise ValueError("TRACEGATE_TURN_TIMEOUT_S must be finite and positive")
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

    def effective_max_tokens(self, requested):
        if requested is None or not self._reasoning:
            return requested
        return max(requested, REASONING_FLOOR)

    def _adapt_bad_request(self, response, body):
        # Only retry compatibility failures. Keep provider errors out of prompts and traces.
        detail = response.text.lower()
        if (
            "max_tokens" in body
            and "max_tokens" in detail
            and ("max_completion_tokens" in detail or "unsupported" in detail or "not supported" in detail)
        ):
            self._budget_field = "max_completion_tokens"
            return "max_completion_tokens"
        if (
            "tools" in body
            and "tool" in detail
            and any(
                token in detail
                for token in ("unsupported", "not supported", "does not support", "unknown parameter")
            )
        ):
            self._native_tools = False
            return "json_arguments"
        if "thinking" in body:
            self._allow_thinking_field = False
            self._reasoning = True
            return "omit_thinking"
        return None

    async def complete(
        self, messages: list, role: str, definition: dict | None, *, max_tokens: int | None = None
    ) -> Reply:
        headers = {"Authorization": f"Bearer {self.key}"} if self.key else {}
        fallbacks = []
        prior_inputs = prior_outputs = reasoning = 0
        cached = None
        estimated = False
        # Bound retries to transient service failures. Schema re-planning is a
        # separate model call recorded by Agent.primary, never retried here.
        for attempt in range(4):
            body = {"model": self.model, "messages": messages}
            limit = self.effective_max_tokens(max_tokens)
            if limit is not None:
                body[self._budget_field] = limit
                if self._allow_thinking_field:
                    body["thinking"] = {"type": "disabled"}
            if definition:
                if self._native_tools:
                    body["tools"] = [definition]
                else:
                    body["messages"] = [
                        *messages,
                        {
                            "role": "user",
                            "content": "Return a JSON arguments object for this function. "
                            + encode(definition["function"]),
                        },
                    ]
            try:
                response = await self.client.post(self.endpoint, headers=headers, json=body)
            except (httpx.ConnectError, httpx.ConnectTimeout):
                if attempt == 3:
                    raise
                await asyncio.sleep(2**attempt)
                continue
            if response.status_code == 400 and attempt < 3:
                fallback = self._adapt_bad_request(response, body)
                if fallback:
                    fallbacks.append(fallback)
                    continue
            if response.status_code in {429, 500, 502, 503, 504} and attempt < 3:
                await asyncio.sleep(2**attempt)
                continue
            if not response.is_success:
                raise RuntimeError(f"Chat Completions returned HTTP {response.status_code}")
            try:
                payload = response.json()
                choice = payload["choices"][0]
                message = choice["message"]
                if not isinstance(message, dict):
                    raise TypeError
            except (ValueError, KeyError, IndexError, TypeError) as exc:
                raise RuntimeError("Missing Chat Completions message") from exc
            usage = payload.get("usage") or {}
            # Cached input is included in prompt_tokens. Omitted metering is
            # distinct from an explicit zero, including on a billed retry.
            details = usage.get("prompt_tokens_details") or usage.get("input_tokens_details") or {}
            hits = details.get("cached_tokens", usage.get("prompt_cache_hit_tokens"))
            if type(hits) is int and 0 <= hits <= (usage.get("prompt_tokens") or 0):
                if not prior_inputs or cached is not None:
                    cached = (cached or 0) + hits
            else:
                cached = None
            hidden = (usage.get("completion_tokens_details") or {}).get("reasoning_tokens") or 0
            if hidden > 0:
                self._reasoning = True
                self._allow_thinking_field = False
                reasoning += hidden
            # A previously unrecognized gateway can spend the entire cap on
            # reasoning. Retry once at the expanded limit and bill BOTH calls.
            if (
                hidden
                and limit
                and limit < REASONING_FLOOR
                and attempt < 3
                and (
                    choice.get("finish_reason") == "length"
                    or (not message.get("content") and not message.get("tool_calls"))
                )
            ):
                prior_inputs += usage.get("prompt_tokens") or prompt_tokens(messages, definition)
                prior_outputs += usage.get("completion_tokens") or hidden
                estimated = "prompt_tokens" not in usage or "completion_tokens" not in usage
                fallbacks.append("reasoning_headroom")
                continue
            break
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
        prompt = usage.get("prompt_tokens")
        completion = usage.get("completion_tokens")
        return Reply(
            data,
            encode(data) if data else redact(text),
            prior_inputs
            + (
                prompt
                if prompt is not None
                else prompt_tokens(body["messages"], definition if "tools" in body else None)
            ),
            prior_outputs + (completion if completion is not None else tokens(text)),
            estimated_usage=estimated or prompt is None or completion is None,
            native_tool_call=bool(calls and definition),
            attempts=attempt + 1,
            tool_call_id=calls[0].get("id") if calls and definition else None,
            finish_reason=payload["choices"][0].get("finish_reason"),
            response_model=payload.get("model"),
            effective_max_tokens=limit,
            reasoning_tokens=reasoning,
            cached_tokens=cached,
            compatibility_fallbacks=tuple(fallbacks),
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
        not attempts or not correction.startswith("Schema error") or sticky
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


@lru_cache(maxsize=1)
def _recordings():
    path = Path(__file__).with_name("smoke_replay.json")
    if not path.exists():
        path = Path(__file__).resolve().parents[2] / "examples" / path.name
    return json.loads(path.read_text(encoding="utf8"))["calls"]


class Replay:
    """Exact prompt replay for new diagnoses. Legacy simulator only for the binary suite."""

    mode = "replay"
    model = "tracegate-replay-v1"
    provider = "tracegate"

    async def complete(
        self, messages: list, role: str, definition: dict | None, *, max_tokens: int | None = None
    ) -> Reply:
        # Give all sibling routes a start time before advancing virtual time.
        await asyncio.sleep(0)
        key = hashlib.sha256(encode([role, messages, definition]).encode()).hexdigest()
        if recorded := _recordings().get(key):
            data = recorded["reply"].copy()
            return Reply(
                data,
                recorded.get("text", encode(data)),
                recorded["input_tokens"],
                recorded["output_tokens"],
                recorded["duration_ms"],
                native_tool_call=definition is not None,
                finish_reason=recorded.get("finish_reason"),
            )
        if not definition and "evidence" in as_object(messages[1]["content"]):
            # Do not fill gaps in a recording by inferring a category in Python.
            raise RuntimeError("No recorded response for this exact request.")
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
