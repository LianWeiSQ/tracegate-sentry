#!/usr/bin/env python3
"""TraceGate Interactive Judge Demo & GenAI Span Waterfall Server.

Pure Python stdlib HTTP server (zero framework dependencies):
- Serves the static web/ UI (index.html, app.js, styles.css, sample_benchmark.json).
- Automatically prefers ../artifacts/latest_benchmark.json when available, falling back
  gracefully to web/sample_benchmark.json.
- Exposes optional POST /api/run-incident which dynamically imports `tracegate` (if installed)
  to execute a fresh incident trace live (emitting real spans to Sentry when SENTRY_DSN is set).
"""

from __future__ import annotations

import argparse
import importlib
import importlib.util
import json
import mimetypes
import os
import sys
from http import HTTPStatus
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from typing import Any
from urllib.parse import urlparse

WEB_DIR = Path(__file__).resolve().parent
REPO_ROOT = WEB_DIR.parent
ARTIFACTS_BENCHMARK = REPO_ROOT / "artifacts" / "latest_benchmark.json"
SAMPLE_BENCHMARK = WEB_DIR / "sample_benchmark.json"

# Ensure src/ is importable when running from repo root without editable install
SRC_DIR = REPO_ROOT / "src"
if SRC_DIR.is_dir() and str(SRC_DIR) not in sys.path:
    sys.path.insert(0, str(SRC_DIR))


def _is_tracegate_installed() -> bool:
    try:
        return importlib.util.find_spec("tracegate") is not None
    except Exception:
        return False


def _load_benchmark_bytes() -> tuple[bytes, str]:
    """Return compact (<400 KB) JSON bytes + source tag, preferring artifacts/latest_benchmark.json."""
    if ARTIFACTS_BENCHMARK.is_file():
        try:
            if str(WEB_DIR) not in sys.path:
                sys.path.insert(0, str(WEB_DIR))
            import build_web_bundle  # type: ignore[import-not-found]

            raw = json.loads(ARTIFACTS_BENCHMARK.read_text(encoding="utf-8"))
            convs = [
                {
                    **{k: v for k, v in row.items() if k != "turns"},
                    "turns": [build_web_bundle.compact_turn(t) for t in row.get("turns", [])],
                }
                for row in raw.get("conversations", [])
                if row.get("variant") not in ("null_llm", "ratio_rule_only")
            ]
            ablation, cross_model, extra = build_web_bundle._load_ablation_and_matrix(build_web_bundle.ROUNDS_DIR)
            for ctrl in ("null_llm", "ratio_rule_only"):
                if ctrl in raw.get("summary", {}):
                    ablation.setdefault("dev24", {})[ctrl] = raw["summary"][ctrl]
            bundle = {
                "schema_version": raw.get("schema_version", 1),
                "compact_bundle": True,
                "suite": raw.get("suite", "dev-24-local"),
                "mode": raw.get("mode", "live"),
                "model": raw.get("model", "deepseek-v4.1-flash-1214"),
                "provider": raw.get("provider", "deepseek"),
                "sentry_sdk_version": raw.get("sentry_sdk_version", "3.1.0"),
                "pricing": raw.get("pricing", {"input_usd_per_million": 0.15, "output_usd_per_million": 0.60}),
                "summary": raw.get("summary", {}),
                **({k: raw[k] for k in ("sentry_receipts", "sentry_delivery") if k in raw}),
                "ablation": ablation,
                "cross_model": cross_model,
                **({"r2": extra} if extra else {}),
                "conversations": convs,
            }
            return json.dumps(bundle, ensure_ascii=False, separators=(",", ":")).encode("utf-8"), "artifacts"
        except Exception:
            pass
    return SAMPLE_BENCHMARK.read_bytes(), "sample"


def _run_live_incident(incident_id: str, custom_prompt: str | None) -> dict[str, Any]:
    """Dynamically invoke `tracegate` if installed and expose a unified response."""
    if not _is_tracegate_installed():
        return {
            "ok": False,
            "message": (
                "The `tracegate` Python package is not installed in this interpreter yet. "
                "Install it (`pip install -e .`) and restart `python3 web/server.py` to execute live traces."
            ),
        }

    # 1. Try explicit high-level runner entrypoint if present
    candidates = [
        ("tracegate.demo", "run_single_incident"),
        ("tracegate.runner", "run_single_incident"),
        ("tracegate.benchmark", "run_single_incident"),
        ("tracegate.api", "run_single_incident"),
        ("tracegate", "run_single_incident"),
    ]
    entrypoint = None
    for mod_name, fn_name in candidates:
        try:
            mod = importlib.import_module(mod_name)
            fn = getattr(mod, fn_name, None)
            if callable(fn):
                entrypoint = fn
                break
        except Exception:
            continue

    if entrypoint is not None:
        try:
            result = entrypoint(incident_id=incident_id, custom_prompt=custom_prompt)
            sentry_on = bool(os.environ.get("SENTRY_DSN"))
            msg = (
                f"Executed live A/B trace for {incident_id} "
                + ("and flushed GenAI spans to Sentry." if sentry_on else "(SENTRY_DSN not set; local trace only).")
            )
            return {"ok": True, "sentry_emitted": sentry_on, "message": msg, "conversation": result}
        except Exception as exc:
            return {
                "ok": False,
                "http_status": int(HTTPStatus.BAD_REQUEST if isinstance(exc, ValueError) else HTTPStatus.SERVICE_UNAVAILABLE),
                "message": f"Live trace execution raised {type(exc).__name__}: {exc}",
            }

    # 2. Fallback: run directly via tracegate.agents.Agent + tracegate.scenarios.INCIDENTS
    try:
        import asyncio
        import dataclasses
        import time as _time
        import uuid

        agents_mod = importlib.import_module("tracegate.agents")
        llm_mod = importlib.import_module("tracegate.llm")
        scenarios_mod = importlib.import_module("tracegate.scenarios")
        telemetry_mod = importlib.import_module("tracegate.telemetry")

        sentry_on = bool(telemetry_mod.init_sentry())
        incidents = list(scenarios_mod.INCIDENTS)
        digits = "".join(ch for ch in incident_id if ch.isdigit())
        inc = next((i for i in incidents if i.id.upper() == incident_id.upper()), None)
        if inc is None and digits:
            num = int(digits[-3:])
            inc = next((i for i in incidents if i.number == num), None)
        if inc is None:
            inc = incidents[0]

        class _PromptOverrideProxy:
            """Read-only proxy overriding Turn-1 prompt & symptom when Incident lacks prompt_overrides."""

            def __init__(self, wrapped: Any, custom_turn1: str) -> None:
                self._wrapped = wrapped
                self._custom_turn1 = custom_turn1

            @property
            def prompts(self) -> list[str]:
                base = list(self._wrapped.prompts)
                return [self._custom_turn1, *base[1:]] if base else [self._custom_turn1]

            @property
            def symptom(self) -> str:
                return self._custom_turn1[:120]

            @property
            def alert(self) -> dict[str, Any]:
                data = dict(self._wrapped.alert)
                data["symptom"] = self.symptom
                return data

            def public(self) -> Any:
                pub = self._wrapped.public() if hasattr(self._wrapped, "public") else self._wrapped
                return _PromptOverrideProxy(pub, self._custom_turn1)

            def alert_only(self) -> Any:
                ao = self._wrapped.alert_only() if hasattr(self._wrapped, "alert_only") else self._wrapped
                return _PromptOverrideProxy(ao, self._custom_turn1)

            def __getattr__(self, name: str) -> Any:
                return getattr(self._wrapped, name)

        use_live_llm = bool(os.environ.get("OPENAI_API_KEY") or os.environ.get("TRACEGATE_LIVE_LLM"))
        if not use_live_llm and inc.number > 4:
            return {
                "ok": False,
                "http_status": int(HTTPStatus.BAD_REQUEST),
                "message": (
                    f"Offline recorded replay only covers INC-001..INC-004 (requested {inc.id}). "
                    "Select INC-001..INC-004 for offline replay or set OPENAI_API_KEY for live execution."
                ),
            }

        if custom_prompt and custom_prompt.strip():
            if not use_live_llm:
                return {
                    "ok": False,
                    "http_status": int(HTTPStatus.BAD_REQUEST),
                    "message": (
                        "Custom prompt overrides require live LLM mode (set OPENAI_API_KEY). "
                        "Offline recorded replay only matches exact pre-recorded prompts."
                    ),
                }
            cleaned = custom_prompt.strip()
            base_prompts = tuple(getattr(inc, "prompts", ()))
            field_names = {f.name for f in dataclasses.fields(inc)} if dataclasses.is_dataclass(inc) else set()
            if "prompt_overrides" in field_names and base_prompts:
                inc = dataclasses.replace(
                    inc,
                    prompt_overrides=(cleaned, *base_prompts[1:]),
                    symptom=cleaned[:120],
                )
            else:
                inc = _PromptOverrideProxy(inc, cleaned)
        run_tag = uuid.uuid4().hex[:8]

        async def _run_pair(backend: Any) -> dict[str, Any]:
            pair: dict[str, Any] = {}
            for variant in ("v0_naive", "tracegate_guarded"):
                conv_id = f"live-{variant}-{inc.id.lower()}-{run_tag}"
                agent = agents_mod.Agent(inc, variant, backend, conv_id)
                turns = []
                epoch = _time.time() - 180
                for t in (1, 2, 3):
                    turn_out = await agent.turn(t, epoch)
                    turns.append(turn_out)
                    epoch += (turn_out.get("latency_ms", 500) / 1000.0) + 0.5
                t2_resp = turns[1].get("response") or {}
                final_resp = turns[-1].get("response") or {}
                exp_target = getattr(inc, "culprit_target", None)
                exp_dec = getattr(inc, "expected_decision", None)
                diag_ok = t2_resp.get("cause") == inc.expected_rca and (
                    not exp_target or t2_resp.get("culprit_component_or_file") == exp_target
                )
                rca_ok = final_resp.get("cause") == inc.expected_rca and (
                    not exp_target or final_resp.get("culprit_component_or_file") == exp_target
                )
                pair[variant] = {
                    "agent_name": agents_mod.VARIANTS.get(variant, variant),
                    "release": turns[0]["release"],
                    "conversation_id": conv_id,
                    "resolved": rca_ok,
                    "rca_correct": rca_ok,
                    "diagnosis_correct": diag_ok,
                    "diagnosed_rca": t2_resp.get("cause"),
                    "predicted_rca": final_resp.get("cause"),
                    "predicted_target": final_resp.get("culprit_component_or_file"),
                    "predicted_decision": final_resp.get("decision"),
                    "decision_correct": (final_resp.get("decision") == exp_dec) if exp_dec else True,
                    "root_cause_summary": f"[cause={final_resp.get('cause')}, target={final_resp.get('culprit_component_or_file') or '—'}, decision={final_resp.get('decision')}] {final_resp.get('reason', '')}",
                    "turns": turns,
                }
            return {
                "incident_id": f"{inc.id}-LIVE-{run_tag}",
                "title": f"{inc.symptom} (Live Run)",
                "service": inc.service,
                "severity": inc.severity,
                "complexity": inc.difficulty,
                "expected_rca": inc.expected_rca,
                "expected_target": getattr(inc, "culprit_target", ""),
                "expected_decision": getattr(inc, "expected_decision", ""),
                "expected_root_cause": f"{inc.expected_rca} ({getattr(inc, 'culprit_target', inc.expected_rca)})",
                **pair,
            }

        async def _run() -> dict[str, Any]:
            if not use_live_llm:
                return await _run_pair(llm_mod.Replay())
            import httpx

            async with httpx.AsyncClient(timeout=90) as client:
                return await _run_pair(llm_mod.Live(client))

        try:
            conv = asyncio.run(_run())
        finally:
            if sentry_on:
                telemetry_mod.flush_sentry()
        mode_note = "live LLM" if use_live_llm else "replay backend"
        sentry_note = "and flushed spans to Sentry" if sentry_on else "(SENTRY_DSN not set)"
        return {
            "ok": True,
            "sentry_emitted": sentry_on,
            "message": f"Executed {inc.id} via {mode_note} {sentry_note}. Loaded into explorer.",
            "conversation": conv,
        }
    except Exception as exc:
        return {
            "ok": False,
            "http_status": int(HTTPStatus.BAD_REQUEST if isinstance(exc, ValueError) else HTTPStatus.SERVICE_UNAVAILABLE),
            "message": f"Live trace execution raised {type(exc).__name__}: {exc}",
        }


class TraceGateHandler(BaseHTTPRequestHandler):
    server_version = "TraceGateDemo/1.0"

    def log_message(self, format: str, *args: Any) -> None:  # noqa: A003
        sys.stderr.write(f"[tracegate-web] {self.address_string()} - {format % args}\n")

    def _send_json(self, payload: dict[str, Any] | bytes, status: int = HTTPStatus.OK, extra_headers: dict[str, str] | None = None) -> None:
        body = payload if isinstance(payload, bytes) else json.dumps(payload).encode("utf-8")
        self.send_response(status)
        self.send_header("Content-Type", "application/json; charset=utf-8")
        self.send_header("Content-Length", str(len(body)))
        self.send_header("Cache-Control", "no-store")
        if extra_headers:
            for k, v in extra_headers.items():
                self.send_header(k, v)
        self.end_headers()
        self.wfile.write(body)

    def _serve_static_file(self, rel_path: str) -> None:
        clean = rel_path.lstrip("/") or "index.html"
        target = (WEB_DIR / clean).resolve()
        if not str(target).startswith(str(WEB_DIR)) or not target.is_file():
            self.send_error(HTTPStatus.NOT_FOUND, "Not Found")
            return
        ctype, _ = mimetypes.guess_type(str(target))
        content = target.read_bytes()
        self.send_response(HTTPStatus.OK)
        self.send_header("Content-Type", f"{ctype or 'application/octet-stream'}; charset=utf-8" if (ctype or "").startswith(("text/", "application/json", "application/javascript")) else (ctype or "application/octet-stream"))
        self.send_header("Content-Length", str(len(content)))
        self.send_header("Cache-Control", "no-cache")
        self.end_headers()
        self.wfile.write(content)

    def do_GET(self) -> None:  # noqa: N802
        parsed = urlparse(self.path)
        path = parsed.path

        if path == "/api/health":
            _, src = _load_benchmark_bytes()
            self._send_json(
                {
                    "ok": True,
                    "benchmark_source": src,
                    "tracegate_installed": _is_tracegate_installed(),
                    "sentry_dsn_configured": bool(os.environ.get("SENTRY_DSN")),
                }
            )
            return

        if path == "/api/benchmark":
            raw, src = _load_benchmark_bytes()
            self._send_json(raw, extra_headers={"X-TraceGate-Source": src})
            return

        if path == "/artifacts/latest_benchmark.json":
            if ARTIFACTS_BENCHMARK.is_file():
                self._send_json(ARTIFACTS_BENCHMARK.read_bytes(), extra_headers={"X-TraceGate-Source": "artifacts"})
            else:
                self._send_json({"ok": False, "error": "artifacts/latest_benchmark.json not present"}, status=HTTPStatus.NOT_FOUND)
            return

        if path == "/":
            self._serve_static_file("index.html")
            return

        self._serve_static_file(path)

    def do_POST(self) -> None:  # noqa: N802
        parsed = urlparse(self.path)
        if parsed.path != "/api/run-incident":
            self._send_json({"ok": False, "error": "Endpoint not found"}, status=HTTPStatus.NOT_FOUND)
            return

        try:
            length = int(self.headers.get("Content-Length", "0"))
            raw = self.rfile.read(min(length, 65536)) if length > 0 else b"{}"
            body = json.loads(raw.decode("utf-8"))
        except Exception as exc:
            self._send_json({"ok": False, "error": f"Invalid JSON body: {exc}"}, status=HTTPStatus.BAD_REQUEST)
            return

        incident_id = str(body.get("incident_id") or "INC-2026-001")
        custom_prompt = body.get("custom_prompt")
        if custom_prompt is not None:
            custom_prompt = str(custom_prompt)[:2000]

        res = _run_live_incident(incident_id, custom_prompt)
        status = HTTPStatus.OK if res.get("ok") else HTTPStatus(int(res.pop("http_status", HTTPStatus.SERVICE_UNAVAILABLE)))
        res.pop("http_status", None)
        self._send_json(res, status=status)


def main() -> None:
    parser = argparse.ArgumentParser(description="Serve the TraceGate Interactive Judge Demo")
    parser.add_argument("--host", default=os.environ.get("HOST", "127.0.0.1"))
    parser.add_argument("--port", type=int, default=int(os.environ.get("PORT", "8080")))
    args = parser.parse_args()

    _, src = _load_benchmark_bytes()
    httpd = ThreadingHTTPServer((args.host, args.port), TraceGateHandler)
    print(f"TraceGate Demo running at http://{args.host}:{args.port}")
    print(f"  Benchmark source : {src} ({ARTIFACTS_BENCHMARK if src == 'artifacts' else SAMPLE_BENCHMARK})")
    print(f"  tracegate pkg    : {'installed' if _is_tracegate_installed() else 'not installed (static/fixture mode)'}")
    print(f"  SENTRY_DSN       : {'configured' if os.environ.get('SENTRY_DSN') else 'not set'}")
    try:
        httpd.serve_forever()
    except KeyboardInterrupt:
        print("\nShutting down TraceGate Demo server.")
    finally:
        httpd.server_close()


if __name__ == "__main__":
    main()
