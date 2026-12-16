# TraceGate Architecture

## 1. System Overview

**TraceGate** is a reproducible A/B observability harness and multi-turn SRE incident triage agent built to demonstrate how **Sentry AI Agent Monitoring** uncovers production-grade failure modes that standard logging hides.

The repository compares two agent implementations across the same **24 three-turn SRE incident conversations (72 turns per variant, 144 total turns)**:

1. **`incident-triage-v0-naive`**: Baseline multi-turn incident responder exhibiting three classic LLM-agent pathologies (blind parallel specialist fan-out, unvalidated tool-schema retry storms, and raw multi-KB JSON history accumulation).
2. **`incident-triage-v1-tracegate`**: Hardened responder engineered directly from Sentry span evidence (Complexity-Gated Adaptive Escalation, Pre-Execution Schema Contract + Fingerprinted Circuit Breaker, and `artifact://<sha256>` Tool Compaction).

```mermaid
flowchart LR
    subgraph Harness["Benchmark & Live Runner (src/tracegate)"]
        DS["24 3-Turn SRE Incidents\n(72 turns, synthetic PII-free)"]
        V0["incident-triage-v0-naive\n(Blind 3-Route + Raw History)"]
        V1["incident-triage-v1-tracegate\n(Gate + Schema CB + Artifact Store)"]
        ART[("Content-Addressed\nArtifact Store\nartifact://<sha256>")]
    end

    subgraph Telemetry["Sentry Agent Tracing Pipeline"]
        SDK["sentry-sdk\nGenAI Spans + conversation.id"]
        SCRUB["before_send_transaction\nPII & Secret Scrubber"]
        SENTRY["Sentry Cloud\nExplore -> Agents\n(Overview / Models / Tools / Conversations)"]
    end

    subgraph Demo["Interactive Judge Demo (web/)"]
        JSON["artifacts/latest_benchmark.json\n(fallback: web/sample_benchmark.json)"]
        SRV["web/server.py\n(stdlib HTTP + POST /api/run-incident)"]
        UI["Static Web Explorer\n(Scorecard, Curve, Waterfall, Inspector)"]
    end

    DS --> V0
    DS --> V1
    V1 <--> ART
    V0 --> SDK
    V1 --> SDK
    SDK --> SCRUB --> SENTRY
    V0 --> JSON
    V1 --> JSON
    JSON --> SRV --> UI
    JSON -. "Static hosting fallback" .-> UI
```

---

## 2. Sentry OpenTelemetry GenAI Span Hierarchy

Every turn emits a 3-tier OpenTelemetry GenAI span tree stitched across turns by `gen_ai.conversation.id`:

```text
gen_ai.invoke_agent  (transaction root; 1 per turn; carries gen_ai.conversation.id + turn totals)
├── gen_ai.chat      (complexity_gate or specialist model call; carries gen_ai.request.model + token counts)
├── gen_ai.execute_tool (tool execution; carries gen_ai.tool.name, scrubbed input/output, error.type on failure)
└── gen_ai.chat      (final synthesizer or targeted reasoning call)
```

### Mandatory Span Attributes

| Span Op | Core OpenTelemetry `gen_ai.*` Attributes | TraceGate Diagnostic Attributes |
|---|---|---|
| `gen_ai.invoke_agent` | `gen_ai.operation.name`, `gen_ai.agent.name`, `gen_ai.conversation.id`, `gen_ai.usage.{input,output,total}_tokens` | `tracegate.incident_id`, `tracegate.turn_index`, `tracegate.broken_tool_calls`, `tracegate.pii_redacted` |
| `gen_ai.chat` | `gen_ai.operation.name`, `gen_ai.system`, `gen_ai.request.model`, `gen_ai.conversation.id`, `gen_ai.usage.*` | `tracegate.route`, `tracegate.fanout_mode`, `tracegate.fanout_redundant`, `tracegate.complexity_tier` |
| `gen_ai.execute_tool` | `gen_ai.operation.name`, `gen_ai.tool.name`, `gen_ai.tool.call.id`, `gen_ai.tool.input`, `gen_ai.tool.output`, `error.type` | `tracegate.schema_validated`, `tracegate.circuit_breaker_state`, `tracegate.compacted`, `tracegate.compaction_artifact_uri` |

---

## 3. Three Trace-Driven Architectural Interventions

| Pathology Observed in Sentry | Sentry Signal | Intervention in `v1-tracegate` | Honest Trade-Off |
|---|---|---|---|
| **1. Blind 3-Route Parallel Fan-Out** | 3 overlapping `gen_ai.chat` spans at `t≈40ms` on trivial SEV3 alerts (`Wasted Tokens`) | **Complexity-Gated Adaptive Escalation**: fast Turn-1 classifier routes SEV2/SEV3 to 1 specialist; only complex SEV1 escalates to 2 routes. | Adds **+145–195 ms** classification latency on Turn 1 for true SEV1 incidents before escalation. |
| **2. Schema-Mismatch Retry Storms** | High error rate in `AI Agents -> Tools`; crimson `gen_ai.execute_tool` `invalid_argument` chains + repair LLM calls (`Broken Tool Calls`) | **Pre-Execution Schema Contract + Fingerprinted Circuit Breaker**: deterministic alias coercion & strict validation before tool execution; SHA-256 `(tool, service, error)` circuit breaker trips on first upstream 503. | Rejects malformed uncoercible calls deterministically instead of silently running partial queries; genuine upstream 503s still surface 1 honest circuit-breaker trip. |
| **3. Quadratic Multi-Turn Payload Bloat** | Steep Turn 1 → Turn 2 → Turn 3 `gen_ai.usage.input_tokens` ramp in `Explore -> Agents -> Conversations` (`Conversations` + `Wasted Tokens`) | **Artifact-Pointer Tool Compaction (`artifact://<sha256>`)**: raw multi-KB JSON offloaded to content-addressed store; only a ~190-token structured digest + URI enters transcript history. | Rare low-frequency detail buried in raw logs (e.g., dual-SKU lock ordering in `INC-2026-020`) requires an explicit `read_artifact` dereference turn. |

---

## 4. PII & Secret Redaction Pipeline

Because incident logs can contain sensitive operational identifiers, TraceGate enforces deterministic scrubbing (`src/tracegate/privacy.py`) before any prompt, tool argument, or tool result touches a span attribute or leaves the process:

1. Explicit manual span instrumentation (`default_integrations=False`, `auto_enabling_integrations=False`) with `sentry-sdk 3.1.0` so no unscrubbed HTTP or auto-captured bodies leak into Sentry.
2. Synthetic-only benchmark scenarios (`src/tracegate/scenarios.py`) with fictional operator identity (`oncall-07` / `Alex Ops`).
3. Recursive `redact()` scrubber across dicts, lists, and strings neutralizing secret field names (`password`, `token`, `api_key`, `dsn`, `cookie`, etc.), `Bearer`/`Basic` auth headers (`[AUTH]`), key prefixes (`sk-`, `ghp_`, `AKIA`, `sntrys_`, etc. -> `[KEY]`), email addresses (`[EMAIL]`), IPv4 addresses (`[IP]`), and phone numbers (`[PHONE]`).
4. Verified automatically in `tests/test_telemetry.py` and `tests/test_tools.py` against captured `sentry-sdk 3.1.0` span envelopes.

---

## 5. Benchmark JSON Contract (`schema_version: 1`)

The interactive frontend (`web/app.js`) and local server (`web/server.py`) consume `artifacts/latest_benchmark.json` (or fall back cleanly to `web/sample_benchmark.json`) using the following contract:

```json
{
  "schema_version": 1,
  "generated_at": "ISO-8601 UTC timestamp",
  "mode": "live | bundled-deterministic-fixture",
  "dataset": "24 3-turn SRE incident conversations (72 turns)",
  "summary": {
    "v0_naive": { "total_tokens": 0, "cost_per_resolved_incident_usd": 0.0, "p95_latency_ms": 0, "broken_tool_calls": 0, "rca_accuracy_pct": 0.0 },
    "v1_tracegate": { "total_tokens": 0, "cost_per_resolved_incident_usd": 0.0, "p95_latency_ms": 0, "broken_tool_calls": 0, "rca_accuracy_pct": 0.0 }
  },
  "conversations": [
    {
      "incident_id": "INC-2026-001",
      "title": "...",
      "service": "...",
      "severity": "SEV1 | SEV2 | SEV3",
      "complexity": "simple | moderate | complex",
      "primary_pathology": "blind_fanout | retry_storm | context_bloat",
      "v0_naive": { "conversation_id": "...", "turns": [{ "turn_index": 1, "trace_id": "...", "spans": [] }] },
      "v1_tracegate": { "conversation_id": "...", "turns": [{ "turn_index": 1, "trace_id": "...", "spans": [] }] }
    }
  ]
}
```

Frontend normalization in `web/app.js` computes missing `deltas`, infers span highlight classes (`error`, `redundant`, `compacted`, `circuit_breaker`) directly from OpenTelemetry attributes if omitted, and computes Turn 1–3 averages automatically—ensuring zero-friction compatibility with live Phase 2 runs.

---

## 6. Dual Deployment Model (Zero-Friction Judge Access)

- **Static Hosting (GitHub Pages / Cloudflare Pages):** Serving `web/` directly works with zero backend and zero login. `web/app.js` probes `/api/health` → `../artifacts/latest_benchmark.json` → `./sample_benchmark.json` in order.
- **Local Live Server (`python3 web/server.py`):** Uses only Python's standard library (`http.server.ThreadingHTTPServer`), serves `web/`, automatically serves `../artifacts/latest_benchmark.json` when present, and exposes `POST /api/run-incident` which dynamically imports `tracegate` (if installed) to execute live A/B incident traces and stream real spans to Sentry when `SENTRY_DSN` is configured.
