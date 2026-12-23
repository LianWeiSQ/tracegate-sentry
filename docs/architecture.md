# TraceGate Architecture

## 1. System Overview

**TraceGate** combines a **5-line drop-in Sentry Agent Guard SDK (`src/tracegate/guard.py`)** with a **multi-turn SRE incident triage benchmark** instrumented via **Sentry AI Agent Monitoring (`sentry-sdk 3.1.0`)**.

Every incident runs across three operator turns (`Turn 1`: error-event triage + runbooks, `Turn 2`: git blame diff + service metrics, `Turn 3`: canary safety check + postmortem) across a four-class root-cause taxonomy (`deploy`, `dependency`, `config`, `capacity`) and compares four explicit arms (`artifacts/latest_benchmark.json`):

1. **`null_llm` (`tracegate@null`):** Model-disabled negative control proving Python rules cannot solve the benchmark (`0.0%` RCA, `0` false proceeds on both Dev-24 and Sealed-16).
2. **`ratio_rule_only` (`tracegate@ratio`):** Single-feature cohort-ratio shortcut proving simple heuristics fail the 4-class taxonomy (`25.0%` RCA on both Dev-24 and Sealed-16).
3. **`v0_naive` (`tracegate@v0`):** Unbounded baseline with legacy permissive tool schema, unconditional 3-route parallel analyst fan-out (`release`, `runtime`, `symptoms` + `judge` on all 72 turns), and verbatim multi-turn tool JSON history (`2,306,152` tokens, `360` LLM calls, `168` tool calls, `24` broken tools, `25,093` retry tokens, `2,800 ms` P50 / `8,447 ms` P95 on Dev-24).
4. **`tracegate_guarded` (`tracegate@guarded`):** Drop-in guarded responder using `guard.Session` pre-execution schema validation, duplicate-argument circuit breaking, `artifact://<sha256>` payload compaction + `read_artifact_slice`, and fail-closed canary hold verification preserving verified Turn-2 attribution (**`24/24` RCA, `24/24` decision, `0` false proceeds, `98,499` tokens [`−95.73%`], `121` LLM calls, `192` tool calls, `0` broken tools, `838` retry tokens, `1,109 ms` P50 / `2,352 ms` P95 [`−72.15%` P95], `144/144` traces & `174/174` persisted Sentry HTTP 200 envelopes** on Dev-24; **`97.9% ± 3.6%`** 3-run DeepSeek mean, **`75.0%`** Kimi-K3, **`37.5%`** GLM-5.3, **`0` false proceeds**, `432/432` Sentry HTTP 200 on label-free external blind `Sealed-16 v3`).

```mermaid
flowchart LR
    subgraph SDK["Drop-In SDK (src/tracegate/guard.py)"]
        WRAP["guard.session() + g.wrap()\nSchema Contract · Duplicate/Write Breaker"]
        ART[("Conversation-Local\nArtifact Store\nartifact://<sha256>")]
    end

    subgraph Harness["Incident Triage Harness (src/tracegate)"]
        SNAP["Real Local Snapshot Tools\n(JSONL logs + git diff --no-index)"]
        V0["tracegate@v0\nincident-triage-v0-naive"]
        VG["tracegate@guarded\nincident-triage-guarded"]
    end

    subgraph Telemetry["Sentry Agent Tracing (sentry-sdk 3.1.0)"]
        SCRUB["src/tracegate/privacy.py\nDeterministic Recursive Redactor"]
        SENTRY["Sentry Cloud\nPer-Release Clients · set_conversation_id\nReceiptTransport HTTP 200 Verification"]
    end

    subgraph Web["Interactive Explorer & Trace Doctor (web/)"]
        BUNDLE["web/build_web_bundle.py\n(269.1 KB sample_benchmark.json / 378.1 KB site)"]
        UI["3-Act Explorer · 3-Model Matrix\nClient-Side Sentry Trace JSON Doctor"]
    end

    SNAP --> V0
    SNAP --> VG
    VG <--> WRAP
    WRAP <--> ART
    V0 --> SCRUB
    VG --> SCRUB
    SCRUB --> SENTRY
    V0 --> BUNDLE
    VG --> BUNDLE
    BUNDLE --> UI
```

---

## 2. Sentry OpenTelemetry GenAI Span Hierarchy

Every turn creates a fresh trace inside `sentry_sdk.isolation_scope()` with `sentry_sdk.ai.set_conversation_id(conversation_id)`, per-release `sentry_sdk.Client`, and frozen dynamic sampling baggage (`sentry_sdk.get_baggage()`):

```text
gen_ai.invoke_agent  (root segment; 1 per turn; carries gen_ai.conversation.id + tracegate.* diagnostics)
├── gen_ai.chat      (planner / parallel analysts [release, runtime, symptoms] / judge or fast)
└── gen_ai.execute_tool (query_error_events, search_runbooks, fetch_git_blame_diff,
                         inspect_service_metrics, read_artifact_slice, run_canary_check, draft_postmortem)
```

- **Sibling concurrency:** Child spans attach via `parent_span=self._parent, active=False`, so concurrent analyst `gen_ai.chat` calls render as true overlapping bars in Sentry waterfalls (see `INC-017` Turn 1: `f70879c3bc5f487095ce3863dbe44778` vs `9fe12c633e704d70b1d9faf1e8688961` in `f4de9f811e3a`, and pictured Sentry Cloud capture `bbb7dc1257e44f83a5dd8bf607aa1e4a` vs `4a520e430c7d46fe8a4b5c62a7c4f4e5`).
- **Privacy & scrubbing (`src/tracegate/privacy.py`):** Manual-only instrumentation (`default_integrations=False`, `auto_enabling_integrations=False`), `before_send_span` command-line stripping (`process.command_args`), and recursive redaction of auth headers (`[AUTH]`), API key prefixes (`[KEY]`), emails (`[EMAIL]`), IPv4 (`[IP]`), and phone numbers (`[PHONE]`).

---

## 3. Standalone `tracegate.guard` Architecture

`src/tracegate/guard.py` is decoupled from the incident benchmark and works with any Python callable:

- **`guard.session(conversation_id, agent_name)`:** Context manager creating a thread-safe `Session` that emits native Sentry `gen_ai.invoke_agent`, `gen_ai.chat`, and `gen_ai.execute_tool` spans when Sentry is initialized.
- **`g.wrap(fn, schema=..., read_only=..., compact_over_bytes=...)`:** Enforces strict Pydantic or JSON Schema validation prior to execution (`InvalidArguments` with model-safe hints), blocks duplicate `(tool, args)` retries (`DuplicateCall`), blocks blind retries of mutating tools (`WriteRetryBlocked`), and compacts oversized JSON outputs to `artifact://<sha256>` with bounded `read_artifact_slice` access (key, `key[index]`, or 1–20 line range).
- **`guard.attempt(fn, **kwargs)`:** Converts `GuardError` exceptions into clean model-safe `{"error": ..., "hint": ...}` dicts while letting genuine application errors propagate.
- **MCP boundary.** `guard.propagation_headers()` reads the active SDK context. `guard.inject_mcp_meta(params)` copies the headers into `_meta`. `guard.continue_from_mcp(params_or_headers)` creates an isolated server span under the remote caller. Missing metadata starts a fresh trace. Clients that require `meta` get an empty mapping offline.
- **Failure telemetry.** `g.mcp` checks `isError` before serializing a tool result. `MCPToolError` sets `guard.mcp_is_error=true`, `guard.mcp_status=internal_error` and native status `error`. Guard blocks carry `guard.category` and `guard.saved_tokens_est`. With `emit_sentry_issue=True`, warnings group by `["tracegate", category, tool]` and omit caller frame locals.
- **Cache measurements.** `guard.prefix_hash_stable` compares the ordered UTF-8 JSON of the previous messages with the same number of leading messages in the new request. `g.chat` records `guard.prefix_hash_stable` when supplied with `previous_inputs`. Provider-reported `gen_ai.usage.input_tokens.cached` is a subset of the input count. Missing cache measurements stay absent.
- **Open-Ended Real Crash CLI (`src/tracegate/real.py`, `python -m tracegate.cli diagnose-real`):** Demonstrates `guard.session` on arbitrary local Python tracebacks and Git repositories using three real read-only tools (`read_file_slice`, `git_log_recent`, `git_blame_file`, bounded strictly within `--repo`). Verified live on `examples/real_crash_traceback.log` (`examples/real_crash_result.json`, release `tracegate@v4-real-cli`, trace `60177a4c09114c43a2f898508da2cab2`, HTTP `200`, `6` tool calls, `847` tokens), diagnosing `examples/real_crash_worker.py:9` passing `Decimal` into `src/tracegate/privacy.py:42`.

---

## 4. Independent Evaluation & Anti-Synthetic Isolation (`eval_loop/`)

- **Builder / Evaluator Separation:** `src/tracegate/` and `tests/` have zero imports or references to `eval_loop/` or the external sealed holdout vault.
- **Cryptographic Manifest & Label-Independence Proof (`eval_loop/sealed_manifest.json`, `r3_cross_model_summary.json`):** The 16-incident label-free blind holdout suite (`sealed_cases_v3`) lives outside the repository, is SHA-256 verified before every live cross-model evaluation (`deepseek-v4.1-flash`, `kimi-k3`, `glm-5.3`), and proves **0 bytes changed** in tool/observation payloads when ground-truth labels are flipped (`f03f610b...84233`).
- **Executable Falsifiable Rubric (`eval_loop/rubric.py`):** Every awarded point across dimensions `A` (30), `B` (25), `C` (25), and `D` (20) requires verified `command` stdout SHA-256, `file_line` quote SHA-256, or real 32-hex `trace_id` evidence, plus `check-null-llm-ablation` (`RULE_BYPASS_BLOCKER`) and independent Model C `meta-audit` (`min(B, C)` + negative-control honeypot check).

---

## 5. Compact `<400 KB` Web Bundle & Dual Hosting (`web/`)

- **Static data.** `web/build_web_bundle.py` retains all four arm summaries and the 48 live conversations (144 trace IDs and 985 spans) from the 96 Dev-24 episodes. The other 48 are offline controls. The bundle includes `sentry_receipts` (144/144 traces, 174/174 HTTP 200 envelopes), label-independence results, three model families and three repeat runs. It trims previews and rounds span timings while preserving the summaries.
- **Size and decoding.** `web/sample_benchmark.json` is **269.1 KB (275,518 B)**. Including `index.html`, `app.js` and `styles.css`, the site is **378.1 KB (387,128 B)** before transport compression. Display sizes use 1,024 B per KB. The build enforces a strict 400,000 B limit. Each span's `attributes` array stores a layout index followed by values. `web/app.js` pairs them with names in `span_attribute_keys` before rendering.
- **Client-Side Sentry Trace Doctor (`web/app.js`):** Parses Sentry SDK 3.x typed attribute wrappers (`{value, type}`), Sentry API trace JSON, or multi-turn span arrays completely in the browser (supporting both `timestamp` and `end_timestamp`) to flag overlapping parallel chat fan-out, duplicate failed tool calls, and multi-turn input-token bloat, generating a tailored 5-line `tracegate.guard` snippet.
- **Local Live Server (`web/server.py`):** Stdlib `ThreadingHTTPServer` serving the UI, auto-compacting `../artifacts/latest_benchmark.json`, and exposing `POST /api/run-incident` to run `v0_naive` vs `tracegate_guarded` (supporting offline recorded replay on `INC-001..INC-004` or live LLM execution with custom Turn-1 prompt overrides).
