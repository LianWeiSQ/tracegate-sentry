# TraceGate Architecture

## 1. System Overview

**TraceGate** is a reproducible A/B observability harness and multi-turn SRE incident triage agent built to demonstrate how **Sentry AI Agent Monitoring (`sentry-sdk 3.1.0`)** uncovers production failure modes that final outputs alone hide.

The repository compares four Sentry-isolated generations across **44 total synthetic three-turn SRE incidents** (`Dev-24` + `Hard-Holdout-12` + `Counter-Examples-8` = 132 turns per generation, `deepseek-v4.1-flash-1214`, `anti_cheat_passed=true`):

1. **`incident-triage-v0-naive` (`release:tracegate@v0`):** Baseline multi-turn responder exhibiting blind 3-route parallel analyst fan-out (`release`, `runtime`, `symptoms` + `judge`), raw tool dispatch against a legacy catalog with verbose traceback retries, and verbatim 12–18 KiB tool JSON history growth (`43/44` RCA, `1,778,144` tokens, `30.95 s` P95, `38` broken tools).
2. **`incident-triage-v1-tracegate` (`release:tracegate@v1`):** Phase-1 responder adding Complexity-Gated Adaptive Escalation, Pre-Execution Schema Contract + Fingerprinted Circuit Breaker, and prefix-truncated `artifact://<sha256>` digests (`0` broken tools, `-65.9%` tokens, but blind Counter-Examples exposed a `5/8` regression from decoy headers evicting tail evidence).
3. **`incident-triage-v2-tracegate` (`release:tracegate@v2`):** Closed-Loop Round-1 responder introducing anomaly-anchored deep evidence indexing (`src/tracegate/evidence.py`), bounded non-thinking structured completions, and canonical preflight contracts (`43/44` RCA, `100%` decision consistency, `228,783` tokens, `1.41 s` P95, `0` broken / `0` retry tokens).
4. **`incident-triage-v3-tracegate` (`release:tracegate@v3`):** Closed-Loop Round-2 winner adding an evidence-backed specialist consensus guard and separated Turn-3 canary safety verification (`src/tracegate/v3.py`), resolving `CE-A3` (`0a11fc740c0742609dbb529335dc91db` / `e002d0b7dcd74a8ebf61bc54807d75b2`) to reach **`44/44` (`100%`) RCA**, **`100%` decision accuracy**, **`157,309` tokens (`-91.2%` / `11.3×`↓)**, **`595 ms` P50 / `1.09 s` P95 (`28.3×`↓; `977 ms` on Dev-24)**, **`0` broken tools**, and **`0` retry tokens**.

```mermaid
flowchart LR
    subgraph Harness["Benchmark & Live Runner (src/tracegate)"]
        DS["24 3-Turn SRE Incidents\n(48 conversations / 144 traces, synthetic PII-free)"]
        V0["tracegate@v0\nincident-triage-v0-naive\n(Blind 3-Route + Raw History)"]
        V1["tracegate@v1\nincident-triage-v1-tracegate\n(Gate + Schema CB + Artifact Store)"]
        ART[("Conversation-Local\nArtifact Store\nartifact://<sha256>")]
    end

    subgraph Telemetry["Sentry Agent Tracing Pipeline (sentry-sdk 3.1.0)"]
        SCRUB["src/tracegate/privacy.py\nDeterministic Recursive Redactor"]
        SDK["sentry-sdk 3.1.0\nSpan v2 + set_conversation_id\nIsolated Releases (v0 / v1)"]
        SENTRY["Sentry Cloud (144/144 HTTP 200)\nExplore -> Agents\n(Overview / Models / Tools / Conversations)"]
    end

    subgraph Demo["Interactive Judge Demo (web/)"]
        JSON["artifacts/latest_benchmark.json\n(synced to web/sample_benchmark.json)"]
        SRV["web/server.py\n(stdlib HTTP + POST /api/run-incident)"]
        UI["Static Web Explorer\n(Scorecard, Curve, Waterfall, Inspector)"]
    end

    DS --> V0
    DS --> V1
    V1 <--> ART
    V0 --> SCRUB
    V1 --> SCRUB
    SCRUB --> SDK --> SENTRY
    V0 --> JSON
    V1 --> JSON
    JSON --> SRV --> UI
    JSON -. "Static hosting (GitHub/Cloudflare Pages)" .-> UI
```

---

## 2. Sentry OpenTelemetry GenAI Span Hierarchy

Every turn creates a fresh trace inside `sentry_sdk.isolation_scope()` with `sentry_sdk.ai.set_conversation_id(conversation_id)` and emits a 3-tier OpenTelemetry GenAI span tree:

```text
gen_ai.invoke_agent  (is_segment=True root; 1 per turn; carries gen_ai.conversation.id + tracegate.* summary)
├── gen_ai.chat      (planner / retry / parallel analysts [release, runtime, symptoms] / judge or fast)
└── gen_ai.execute_tool (query_error_events, search_runbooks, fetch_git_blame_diff, inspect_service_metrics,
                         read_artifact_slice, run_canary_check, draft_postmortem)
```

### Mandatory Span Attributes

| Span Op (`sentry.op`) | Core OpenTelemetry `gen_ai.*` Attributes | TraceGate Diagnostic Attributes |
|---|---|---|
| `gen_ai.invoke_agent` | `gen_ai.operation.name`, `gen_ai.agent.name`, `gen_ai.conversation.id`, `gen_ai.provider.name`, `gen_ai.request.model` | `tracegate.mode`, `tracegate.turn`, `tracegate.incident_id`, `tracegate.gate`, `tracegate.hypothesis_routes`, `tracegate.preflight_error`, `tracegate.schema_hint`, `tracegate.breaker_open`, `tracegate.contract_fallback`, `tracegate.cause`, `tracegate.decision`, `tracegate.estimated_cost_usd` |
| `gen_ai.chat` | `gen_ai.operation.name`, `gen_ai.agent.name`, `gen_ai.conversation.id`, `gen_ai.provider.name`, `gen_ai.request.model`, `gen_ai.request.messages`, `gen_ai.response.text`, `gen_ai.usage.{input,output,total}_tokens`, `gen_ai.tool.definitions` | `tracegate.route`, `tracegate.retry`, `tracegate.estimated_usage` |
| `gen_ai.execute_tool` | `gen_ai.operation.name`, `gen_ai.agent.name`, `gen_ai.conversation.id`, `gen_ai.tool.name`, `gen_ai.tool.input`, `gen_ai.tool.output`, `error.type` (when `status="error"`) | `tracegate.attempt`, `tracegate.args_hash`, `tracegate.raw_bytes` |

---

## 3. Three Trace-Driven Architectural Interventions (Live `db1fda64382e` Results)

| Pathology Observed in Sentry (`tracegate@v0`) | Live Sentry Signal | Intervention in `tracegate@v1` | Live Result & Honest Trade-Off |
|---|---|---|---|
| **1. Blind 3-Route Parallel Fan-Out** | 3 overlapping `gen_ai.chat` spans (`release`, `runtime`, `symptoms`) + `judge` on every turn (`378` live model calls, `950,042` total tokens) | **Complexity-Gated Adaptive Escalation:** routine turns run 1 `fast` call; critical, conflicting, or failed-canary turns escalate to 2 analysts + `judge`. | Cut model calls `378 -> 203` (`-46.3%`) and P50 latency `8.23 s -> 3.97 s` (`2.07×` faster). **Trade-off:** `28/72` escalated turns still pay multi-analyst latency (`P95 18.38 s`), required because fast-only drops ablation accuracy from `24/24` to `20/24`. |
| **2. Live Schema-Mismatch Retries** | `18` live `InvalidTimeWindowError` failures (`11.1%` tool error rate) on `query_error_events` + `22,125` retry tokens (e.g., `INC-014` trace `3305bf30a21e4ec49d251a52fed9f303`) | **Pre-Execution Schema Contract + Fingerprinted Circuit Breaker:** aligns planner to service schema, validates pre-dispatch, emits 1 hint, trips `breaker_open=true` on duplicate SHA-256 args (`INC-014` trace `024533e7a7164d1798362c7ec1c844dd`). | Cut broken tool calls **`18 -> 0`** (`-100%`) and retry tokens `22,125 -> 3,477` (`-84.3%`). **Trade-off:** `v1` still spends `3,477` retry tokens on one concise preflight hint before tripping the breaker. |
| **3. Quadratic Multi-Turn Payload Bloat** | Mean input tokens grew `4.12×` across `Conversations`: `3,187 -> 7,360 -> 13,127` (`INC-023` hit `13,292` on Turn 3) | **Content-Addressed Artifact-Pointer Compaction (`artifact://<sha256>`)** + `read_artifact_slice` for bounded Turn-2 cohort lookups. | Flattened Turn-3 mean input to `3,174` (`-75.8%`) and `INC-023` Turn 3 to `3,998` (`-69.9%`). **Trade-off:** Escalated `INC-023` Turn 3 still took `21.13 s` vs `19.87 s` for `v0` due to output reasoning length, plus extra `read_artifact_slice` tool calls. |

---

## 4. PII & Secret Redaction Pipeline

TraceGate enforces deterministic scrubbing (`src/tracegate/privacy.py`) before any prompt, tool argument, or tool result touches a span attribute or leaves the process:

1. Manual-only span instrumentation (`default_integrations=False`, `auto_enabling_integrations=False`) with `sentry-sdk 3.1.0` so no unscrubbed HTTP or auto-captured bodies leak into Sentry.
2. Synthetic-only benchmark scenarios (`src/tracegate/scenarios.py`) with fictional operator identity (`oncall-07` / `Alex Ops`).
3. Recursive `redact()` scrubber across dicts, lists, and strings neutralizing secret field names (`password`, `token`, `api_key`, `dsn`, `cookie`, etc.), `Bearer`/`Basic` auth headers (`[AUTH]`), key prefixes (`sk-`, `ghp_`, `AKIA`, `sntrys_`, etc. → `[KEY]`), email addresses (`[EMAIL]`), IPv4 addresses (`[IP]`), and phone numbers (`[PHONE]`).
4. Verified automatically in `tests/test_telemetry.py` and `tests/test_tools.py` against captured `sentry-sdk 3.1.0` span envelopes.

---

## 5. Benchmark JSON Contract (`schema_version: 1`)

`artifacts/latest_benchmark.json` (synced identically to `web/sample_benchmark.json` for static hosting) exposes:

- Top-level metadata: `schema_version: 1`, `mode: "live"`, `model: "deepseek-v4.1-flash-1214"`, `provider: "deepseek"`, `sentry_sdk_version: "3.1.0"`, `pricing: { input_usd_per_million, output_usd_per_million }`.
- `summary.v0_naive` and `summary.v1_tracegate` with `release`, `incidents`, `turns`, `rca_accuracy`, `resolved_incidents`, `total_input_tokens`, `total_output_tokens`, `total_tokens`, `estimated_cost_usd`, `cost_per_resolved_incident_usd`, `latency_p50_ms`, `latency_p95_ms`, `llm_calls`, `tool_calls`, `broken_tool_calls`, `wasted_retry_tokens`, `turn_input_tokens_avg`.
- `conversations[]`: 48 entries (one per `incident_id` and `variant`), each with `conversation_id`, `release`, `turns[]` (`prompt`, `response`, `trace_id`, `latency_ms`, `input_tokens`, `output_tokens`, `broken_tool_calls`, `spans[]`).

---

## 6. Dual Deployment Model (Zero-Friction Judge Access)

- **Static Hosting (GitHub Pages / Cloudflare Pages):** Serving `web/` directly works with zero backend and zero login, rendering the exact live `deepseek-v4.1-flash-1214` run from `web/sample_benchmark.json`.
- **Local Live Server (`.venv/bin/python web/server.py --host 127.0.0.1 --port 8080`):** Uses only Python's standard library (`http.server.ThreadingHTTPServer`), serves `web/`, loads `../artifacts/latest_benchmark.json`, and exposes `POST /api/run-incident` to run a live `v0` vs `v1` incident pair via `src/tracegate` (flushing real spans to Sentry when `SENTRY_DSN` is set).
