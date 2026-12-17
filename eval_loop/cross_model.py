"""Cross-model connectivity + tool-calling probe for the multi-model scoring matrix.

Reads ``~/.pi/agent/models.json`` and ``~/.pi/agent/auth.json`` at runtime in
memory ONLY.  This module never prints, logs, returns, or serializes API keys,
authorization headers, or provider base URLs.  Public output contains only
provider/model identifiers, family labels, status, latency, and token usage.
"""

from __future__ import annotations

import argparse
import json
import os
import time
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

import httpx

MODELS_FILE = Path(os.path.expanduser(os.environ.get("TRACEGATE_PI_MODELS", "~/.pi/agent/models.json")))
AUTH_FILE = Path(os.path.expanduser(os.environ.get("TRACEGATE_PI_AUTH", "~/.pi/agent/auth.json")))
PRIMARY_MODEL = "deepseek-v4.1-flash-1214"
DEFAULT_MODEL_HINTS = (
    "GLM-5.3",
    "Kimi-K3",
    "Kimi-K3.1-Pro",
    "DeepSeek-V4.1-Flash",
    "deepseek-v4.1-flash-1214",
    "gpt-6.2-sol",
)


def public_provider_label(model_id: str, provider: str = "") -> str:
    """Return a clean public provider label with zero internal gateway identifiers."""
    fam = model_family(model_id, provider)
    if fam == "deepseek":
        return "deepseek-v4.1-flash"
    if fam == "glm":
        return "glm-5.3"
    if fam == "kimi":
        return "kimi-k3"
    if fam in ("openai", "anthropic", "google", "qwen"):
        return fam
    return "openai-compatible"


def _model_id(item: Any) -> str | None:
    if isinstance(item, str):
        return item
    if isinstance(item, dict):
        value = item.get("id") or item.get("name") or item.get("model")
        return str(value) if value else None
    return None


def _load_runtime() -> dict[str, dict[str, Any]]:
    """Load provider runtime data into memory only; never return/log secrets."""
    models = json.loads(MODELS_FILE.read_text(encoding="utf8"))
    providers = models.get("providers", {}) if isinstance(models, dict) else {}
    auth: dict[str, Any] = {}
    if AUTH_FILE.is_file():
        parsed = json.loads(AUTH_FILE.read_text(encoding="utf8"))
        if isinstance(parsed, dict):
            auth = parsed
    runtime: dict[str, dict[str, Any]] = {}
    for provider, pdata in providers.items():
        if not isinstance(pdata, dict):
            continue
        base_url = pdata.get("baseUrl")
        if not isinstance(base_url, str) or not base_url:
            continue
        entry = auth.get(provider) if isinstance(auth.get(provider), dict) else {}
        api_key = entry.get("key") if isinstance(entry, dict) else None
        models_raw = pdata.get("models") or []
        model_ids: list[str] = []
        if isinstance(models_raw, dict):
            model_ids = list(models_raw.keys())
        elif isinstance(models_raw, list):
            for item in models_raw:
                mid = _model_id(item)
                if mid:
                    model_ids.append(mid)
        runtime[str(provider)] = {
            "base_url": base_url.rstrip("/"),
            "api_key": api_key,
            "api": pdata.get("api", "openai-completions"),
            "models": model_ids,
        }
    return runtime


def model_family(model_id: str, provider: str = "") -> str:
    low = model_id.lower()
    if "deepseek" in low:
        return "deepseek"
    if "glm" in low:
        return "glm"
    if "kimi" in low:
        return "kimi"
    if low.startswith("gpt") or "openai" in low:
        return "openai"
    if "qwen" in low:
        return "qwen"
    return provider or "unknown"


def available_models() -> list[dict[str, str]]:
    """Safe catalogue: sanitized public provider label, model, family only."""
    runtime = _load_runtime()
    rows = []
    for provider, cfg in runtime.items():
        for model_id in cfg["models"]:
            rows.append(
                {
                    "provider": public_provider_label(model_id, provider),
                    "model": model_id,
                    "family": model_family(model_id, provider),
                }
            )
    return rows


def _resolve_provider_cfg(runtime: dict[str, dict[str, Any]], provider: str, model_id: str) -> dict[str, Any] | None:
    if provider in runtime:
        return runtime[provider]
    target_family = model_family(model_id, provider)
    for raw_provider, cfg in runtime.items():
        if model_id in cfg.get("models", []):
            return cfg
    for raw_provider, cfg in runtime.items():
        if any(model_family(m, raw_provider) == target_family for m in cfg.get("models", [])):
            return cfg
    return None


def _safe_error(exc: BaseException, response: httpx.Response | None = None) -> dict[str, Any]:
    out: dict[str, Any] = {"error_type": type(exc).__name__}
    if response is not None:
        out["status_code"] = response.status_code
        try:
            payload = response.json()
        except Exception:
            payload = None
        if isinstance(payload, dict):
            err = payload.get("error")
            if isinstance(err, dict):
                for key in ("type", "code"):
                    if isinstance(err.get(key), (str, int)):
                        out[f"error_{key}"] = str(err[key])[:80]
            elif isinstance(err, str):
                out["error_code"] = err[:80]
    return out


def ping_model(provider: str, model_id: str, timeout: float = 45.0) -> dict[str, Any]:
    """Run one tiny tool-call ping. Returns sanitized metadata only."""
    started = time.perf_counter()
    result: dict[str, Any] = {
        "provider": public_provider_label(model_id, provider),
        "model": model_id,
        "family": model_family(model_id, provider),
        "live": False,
        "tool_call_ok": False,
        "latency_ms": None,
        "usage": None,
        "tool_name": None,
        "error_type": None,
    }
    try:
        runtime = _load_runtime()
    except Exception as exc:
        result["error_type"] = f"config:{type(exc).__name__}"
        return result
    cfg = _resolve_provider_cfg(runtime, provider, model_id)
    if not cfg:
        result["error_type"] = "config:provider_not_found"
        return result
    endpoint = cfg["base_url"] + "/chat/completions"
    headers = {"Content-Type": "application/json"}
    if cfg.get("api_key"):
        headers["Authorization"] = f"Bearer {cfg['api_key']}"
    tool_def = {
        "type": "function",
        "function": {
            "name": "ping_tool",
            "description": "Connectivity probe; reply with token pong.",
            "parameters": {
                "type": "object",
                "properties": {"token": {"type": "string"}},
                "required": ["token"],
                "additionalProperties": False,
            },
        },
    }
    body = {
        "model": model_id,
        "messages": [
            {
                "role": "user",
                "content": "Call ping_tool with token set to pong. Do not answer in prose.",
            }
        ],
        "tools": [tool_def],
        "tool_choice": {"type": "function", "function": {"name": "ping_tool"}},
        "max_tokens": 64,
        "temperature": 0,
    }
    response: httpx.Response | None = None
    try:
        with httpx.Client(timeout=timeout) as client:
            response = client.post(endpoint, headers=headers, json=body)
        if response.status_code >= 400:
            # Some OpenAI-compatible gateways reject object-form tool_choice;
            # retry once with auto tool choice (still same tiny probe).
            if response.status_code in (400, 422):
                body["tool_choice"] = "auto"
                with httpx.Client(timeout=timeout) as client:
                    response = client.post(endpoint, headers=headers, json=body)
        if response.status_code >= 400:
            result.update(_safe_error(RuntimeError("http_error"), response))
            result["latency_ms"] = round((time.perf_counter() - started) * 1000, 1)
            return result
        payload = response.json()
        result["live"] = True
        choices = payload.get("choices") or []
        message = choices[0].get("message", {}) if choices and isinstance(choices[0], dict) else {}
        tool_calls = message.get("tool_calls") or []
        tool_ok = False
        if tool_calls:
            fn = (tool_calls[0] or {}).get("function", {}) if isinstance(tool_calls[0], dict) else {}
            name = fn.get("name")
            result["tool_name"] = name
            if name == "ping_tool":
                arguments = fn.get("arguments")
                try:
                    args = json.loads(arguments) if isinstance(arguments, str) else arguments
                except Exception:
                    args = None
                tool_ok = isinstance(args, dict) and args.get("token") == "pong"
        # Also accept JSON content tool call fallback used by some gateways.
        if not tool_ok and isinstance(message.get("content"), str):
            content = message["content"]
            if "ping_tool" in content and "pong" in content:
                result["tool_name"] = result["tool_name"] or "ping_tool(content)"
                tool_ok = True
        result["tool_call_ok"] = bool(tool_ok)
        usage = payload.get("usage")
        if isinstance(usage, dict):
            result["usage"] = {
                key: usage.get(key)
                for key in ("prompt_tokens", "completion_tokens", "total_tokens")
                if usage.get(key) is not None
            }
        result["latency_ms"] = round((time.perf_counter() - started) * 1000, 1)
        return result
    except Exception as exc:
        result.update(_safe_error(exc, response))
        result["latency_ms"] = round((time.perf_counter() - started) * 1000, 1)
        return result


def _discover_candidates() -> list[tuple[str, str]]:
    runtime = _load_runtime()
    discovered: list[tuple[str, str]] = []
    seen: set[tuple[str, str]] = set()
    for hint in DEFAULT_MODEL_HINTS:
        for raw_provider, cfg in runtime.items():
            if hint in cfg.get("models", []):
                pair = (raw_provider, hint)
                if pair not in seen:
                    discovered.append(pair)
                    seen.add(pair)
    if discovered:
        return discovered
    for raw_provider, cfg in runtime.items():
        for mid in cfg.get("models", [])[:3]:
            pair = (raw_provider, mid)
            if pair not in seen:
                discovered.append(pair)
                seen.add(pair)
    return discovered


def probe_matrix(candidates: list[tuple[str, str]] | None = None, timeout: float = 45.0) -> dict[str, Any]:
    candidates = list(candidates) if candidates is not None else _discover_candidates()
    attempts = [ping_model(provider, model, timeout=timeout) for provider, model in candidates]
    ready = [row for row in attempts if row["live"] and row["tool_call_ok"]]
    families: list[str] = []
    for row in ready:
        if row["family"] not in families:
            families.append(row["family"])
    # Keep one representative model per live-ready family for the 3-model matrix.
    representative: dict[str, dict[str, Any]] = {}
    for row in ready:
        existing = representative.get(row["family"])
        if existing is None or (row["family"] == "deepseek" and row["model"] == PRIMARY_MODEL):
            representative[row["family"]] = row
    prioritized_families = [f for f in ("deepseek", "glm", "openai", "kimi", "qwen") if f in representative]
    prioritized_families += [f for f in representative if f not in prioritized_families]
    matrix = [representative[f] for f in prioritized_families[:3]]
    return {
        "generated_at": datetime.now(UTC).isoformat(),
        "primary_model": PRIMARY_MODEL,
        "attempts": attempts,
        "live_ready_families": families,
        "live_ready_models": ready,
        "three_model_matrix": matrix,
        "matrix_family_count": len({row["family"] for row in matrix}),
    }



def runtime_settings(provider: str, model_id: str, base_settings: dict[str, Any] | None = None) -> dict[str, Any]:
    """Return an in-memory OpenAI-compatible settings dict for a configured provider/model.

    The returned mapping contains the provider key/baseUrl internally so
    tracegate.llm.Live can call it; callers must NEVER print or serialize it.
    """
    runtime = _load_runtime()
    cfg = _resolve_provider_cfg(runtime, provider, model_id)
    if not cfg:
        raise KeyError(f"provider not configured for model: {model_id}")
    settings = dict(base_settings or {})
    settings["TRACEGATE_MODEL"] = model_id
    settings["OPENAI_BASE_URL"] = cfg["base_url"]
    settings["OPENAI_API_KEY"] = cfg.get("api_key") or ""
    settings["TRACEGATE_PROVIDER"] = model_family(model_id, provider)
    return settings

def main(argv=None) -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--ping", action="store_true", help="run live tool-call probes")
    parser.add_argument("--output", type=Path, default=None)
    parser.add_argument("--timeout", type=float, default=45.0)
    args = parser.parse_args(argv)
    if args.ping:
        report = probe_matrix(timeout=args.timeout)
        text = json.dumps(report, indent=2, ensure_ascii=False)
        if args.output:
            args.output.parent.mkdir(parents=True, exist_ok=True)
            args.output.write_text(text + "\n", encoding="utf8")
        print(text)
    else:
        print(json.dumps({"catalog": available_models()}, indent=2, ensure_ascii=False))


if __name__ == "__main__":
    main()
