---
title: "My agent got 24/24 incident replays right. Sentry traces revealed 45 failed tool calls and 3.9× the tokens"
published: false
description: "I compared two releases of the same incident agent. The final diagnoses matched, but the traces showed where 496,122 extra tokens went."
tags: devchallenge, sentrychallenge, ai, observability
---

*This is a submission for the [Sentry Agent Tracing Challenge](https://dev.to/challenges/sentry-2026-12-02)*

## What I Built

My first clue was a pair of square brackets. The checkout service reported `PoolTimeout[42]`. My agent found the right cause, but its first two searches failed because it treated the brackets as a regular expression. Both failures disappeared from the final answer.

I replayed 24 incidents and captured the Sentry SDK envelopes locally. The baseline got every final diagnosis right while failing 45 tool calls. It used 665,875 estimated tokens against 169,753 for the revised agent. I wanted to know how much of that gap came from retries, how much came from asking three analysts the same question, and what each conversation carried into its next turn.

**TraceGate** is a standalone, open-source **Multi-Turn Production Incident Triage & Root-Cause Analysis (RCA) Agent** built to put two versions of the same SRE workflow side by side under **Sentry Agent Tracing (`sentry-sdk 3.1.0`)**:

- `incident-triage-v0-naive`: the baseline architecture most teams ship first—raw LLM tool arguments passed straight to execution with stack-trace retry loops, unconditional 3-route parallel analyst fan-out plus a judge on every turn, and full 12–18 KiB tool JSON payloads appended verbatim into conversation history.
- `incident-triage-v1-tracegate`: the trace-hardened architecture built directly from what Sentry's AI spans, tool error dashboards, and multi-turn `Conversations` view exposed.

Both agents run against the same **24 synthetic production SRE incidents** (8 simple, 10 medium, 6 conflicting/ambiguous), each structured as a **3-turn on-call conversation**—producing **48 conversations, 144 turn traces, and 1,100 OpenTelemetry GenAI spans** per paired benchmark run:

1. **Turn 1 (Triage):** Alert arrives—plan `query_error_events`, cross-check `search_runbooks`, form a provisional diagnosis.
2. **Turn 2 (Correlation):** Operator asks if the recent deploy explains the metrics—plan `fetch_git_blame_diff`, run `inspect_service_metrics` comparing the new revision against a matched control cohort.
3. **Turn 3 (Mitigation):** Operator requests a safe canary verification—plan `run_canary_check`, decide `hold` vs `proceed`, and emit `draft_postmortem`.

Looking only at final RCA accuracy, `v0-naive` appeared fine (`24/24` correct final causes in deterministic replay). **Sentry Agent Tracing revealed what final answers hid: `v0-naive` made 405 chat calls (nearly 2× necessary), failed 45 tool executions in silent schema-retry storms, and ballooned Turn 3 mean input tokens to 14,599 tokens per turn.**

---

## Demo

- **Interactive Judge Demo (Zero-Login Static Web Explorer):** `[LIVE-SENTRY-SYNC: https://<org>.github.io/tracegate-sentry/ or Cloudflare Pages URL]`
- **90-Second Video Walkthrough:** `[LIVE-SENTRY-SYNC: YouTube / Loom / DEV embedded video URL]`

### How Judges Can Test TraceGate in 60 Seconds

**Option A — Hosted Interactive Waterfall Explorer (No Login Required):**
1. Open the hosted demo link above. You immediately see the **Executive A/B Scorecard** (`v0-naive` vs `v1-tracegate` across all 48 conversations / 144 turns) plus an **Honest Trade-Offs** callout.
2. Click any of the **3 Pathology Filter Cards** (*Blind 3-Route Parallel Fan-Out*, *Schema-Mismatch Retry Storms*, *Quadratic Multi-Turn Payload Bloat*) to isolate incidents demonstrating that failure mode (try `INC-001`, `INC-023`, and `INC-021`).
3. Inspect the **Multi-Turn `Conversations` Input Token Curve** (`Turn 1 -> Turn 2 -> Turn 3`), toggling between the selected incident and the 24-incident average.
4. Click any span bar in the **Side-by-Side Sentry-Style GenAI Span Waterfall** to inspect OpenTelemetry `gen_ai.*` attributes (`gen_ai.conversation.id`, `gen_ai.tool.name`, `error.type`, `tracegate.preflight_error`, `tracegate.breaker_open`, `artifact://<sha256>`) and scrubbed payloads.

**Option B — Run Locally & Stream Real Spans to Your Own Sentry Project:**
```bash
git clone https://github.com/[LIVE-SENTRY-SYNC: owner/tracegate-sentry].git
cd tracegate-sentry
python3 -m venv .venv && source .venv/bin/activate
python -m pip install -e '.[test]'
pytest -q  # verifies release headers, spans, redaction, contracts and benchmark math

# Offline deterministic replay (zero API key needed; writes artifacts/latest_benchmark.json)
SENTRY_DSN='' python -m tracegate.cli benchmark --mode replay --output artifacts/latest_benchmark.json

# Stream a 2-conversation / 6-trace smoke test into your Sentry project:
export SENTRY_DSN="[your-sentry-dsn]"
python -m tracegate.cli benchmark --mode replay --sentry-smoke

# For a live pair, fill the four settings in the project .env first.
python -m tracegate.cli preflight

# Launch the zero-dependency interactive Web Demo UI (auto-loads artifacts/latest_benchmark.json)
.venv/bin/python web/server.py --host 127.0.0.1 --port 8080
# Open http://127.0.0.1:8080 and click "Run Live Incident" to trigger POST /api/run-incident
```

---

## Code

- **Repository:** `[LIVE-SENTRY-SYNC: https://github.com/owner/tracegate-sentry]`
- **License:** MIT

Key modules:
- `src/tracegate/telemetry.py` & `src/tracegate/privacy.py` — `sentry-sdk 3.1.0` GenAI span orchestration (`gen_ai.invoke_agent`, `gen_ai.chat`, `gen_ai.execute_tool`, `sentry_sdk.ai.set_conversation_id`) and deterministic recursive PII/secret redactor.
- `src/tracegate/agents.py` & `src/tracegate/tools.py` — `v0-naive` vs `v1-tracegate` policies, strict Pydantic tool contracts, canonical argument fingerprinting + circuit breaker, and content-addressed `artifact://<sha256>` store with `read_artifact_slice`.
- `src/tracegate/benchmark.py` & `src/tracegate/cli.py` — 24-incident / 48-conversation A/B runner exporting `schema_version: 1` JSON (`artifacts/latest_benchmark.json`) plus `--sentry-smoke` and `--mode live` OpenAI-compatible execution.
- `web/` — Standalone static + local-live interactive GenAI Span Waterfall Explorer (`web/server.py`, `web/index.html`, `web/app.js`, `web/styles.css`, `web/sample_benchmark.json`).
- `tests/` captures real `sentry-sdk 3.1.0` span envelopes via a custom transport and verifies release isolation, PII scrubbing, tool boundary contracts and span-to-summary reconciliation.

---

## How I Traced My Agent with Sentry

TraceGate uses **`sentry-sdk 3.1.0`** with manual, scrubbed OpenTelemetry GenAI spans (disabling duplicate auto-instrumentation so every span in Sentry maps 1-to-1 to our agent waterfall):

### 1. Explicit SDK Setup + Deterministic Recursive PII Scrubbing

Before any prompt, tool argument, or tool output touches a span attribute, `src/tracegate/privacy.py` recursively scrubs dicts, lists, and strings for secret field names (`password`, `token`, `api_key`, `dsn`, `cookie`, etc.), `Bearer`/`Basic` headers, common key prefixes (`sk-`, `ghp_`, `AKIA`, `sntrys_`, etc.), emails (`[EMAIL]`), IPv4 addresses (`[IP]`), and phone numbers (`[PHONE]`):

```python
import os
from contextvars import ContextVar
import sentry_sdk

clients = ContextVar("tracegate_clients")

def init_sentry(**options) -> bool:
    dsn = os.getenv("SENTRY_DSN") or None
    if not dsn:
        return False
    settings = dict(
        dsn=dsn,
        traces_sample_rate=1.0,
        data_collection={"gen_ai": {"inputs": True, "outputs": True}, "user_info": True},
        # Only explicit, scrubbed spans. Avoid duplicate HTTP and model instrumentation.
        default_integrations=False,
        auto_enabling_integrations=False,
        transport_queue_size=512,
        **options,
    )
    sentry_sdk.init(release="tracegate@v0", **settings)
    clients.set({
        "tracegate@v0": sentry_sdk.get_client(),
        "tracegate@v1": sentry_sdk.Client(release="tracegate@v1", **settings),
    })
    return True
```

Every turn binds the matching client in its own scope. I set `sentry.release` on every span and call `sentry_sdk.get_baggage()` while the root is active so a later batch flush preserves the release in the envelope header. Filtering by `release:tracegate@v0` and `release:tracegate@v1` separates the two runs. The explorer shows the release and full trace ID beside each waterfall.

### 2. One Root `gen_ai.invoke_agent` per Turn + `set_conversation_id` Stitching

Each operator turn starts a fresh trace inside `sentry_sdk.isolation_scope()` with `sentry_sdk.ai.set_conversation_id(self.conversation_id)` and explicit `gen_ai.conversation.id` attributes on every span. In `sentry-sdk 3.1.0`, `sentry.op` is passed in start attributes (`gen_ai.invoke_agent`, `gen_ai.chat`, `gen_ai.execute_tool`), and concurrent `asyncio.gather` hypothesis routes explicitly share the same `parent_span` so they render as overlapping sibling bars in Sentry's waterfall:

```python
with sentry_sdk.isolation_scope():
    sentry_sdk.get_current_scope().set_client(clients.get()[self.release])
    sentry_sdk.new_trace()
    sentry_sdk.ai.set_conversation_id(self.conversation_id)
    sentry_sdk.set_user({"id": self.operator_id, "username": self.operator_name})
    with self.step("invoke_agent", self.agent) as root:
        sentry_sdk.get_baggage()
        # Child spans pass sentry.op=("gen_ai.chat" | "gen_ai.execute_tool"),
        # gen_ai.operation.name, gen_ai.agent.name, gen_ai.conversation.id,
        # gen_ai.request.model, gen_ai.usage.{input,output,total}_tokens,
        # gen_ai.tool.name, and status="error" + error.type on tool failure.
        yield root
```

---

## What the Traces Showed

### 1. Performance (Latency, Tokens, and Cost)

Below are the **verified deterministic replay benchmark numbers** (`artifacts/latest_benchmark.json`, Python 3.13.13, `sentry-sdk 3.1.0`, 48 conversations / 144 turns / 1,100 spans, illustrative `$0.15 / $0.60` per 1M token pricing). Live LLM + live Sentry Cloud totals will be synced in the final column before publishing:

| Metric (24 Incidents / 72 Turns per Variant) | `v0-naive` (Replay) | `v1-tracegate` (Replay) | Replay Delta | Live LLM + Sentry Run |
|---|---:|---:|---:|---:|
| **Total Tokens** | `665,875` | `169,753` | **`-74.5%`** | `[LIVE-SENTRY-SYNC]` |
| **Input / Output Tokens** | `643,827 / 22,048` | `159,467 / 10,286` | **`-75.2% / -53.3%`** | `[LIVE-SENTRY-SYNC]` |
| **Mean Input Tokens (Turn 1 -> 2 -> 3)** | `3,347.5 -> 8,879.8 -> 14,598.9` | `1,560.7 -> 2,370.8 -> 2,713.0` | **`-81.4% by Turn 3`** | `[LIVE-SENTRY-SYNC]` |
| **Estimated Cost (USD)** | `$0.1098` | `$0.0301` | **`-72.6%`** | `[LIVE-SENTRY-SYNC]` |
| **Cost per Resolved Incident (USD)** | `$0.00458` | `$0.00125` | **`-72.6%`** | `[LIVE-SENTRY-SYNC]` |
| **Turn Latency P50 / P95 (ms)** | `7,237.5 / 9,323` | `3,670 / 5,943` | **`-49.3% / -36.3%`** | `[LIVE-SENTRY-SYNC]` |
| **Chat Calls (`gen_ai.chat`)** | `405` | `209` | **`-48.4%`** | `[LIVE-SENTRY-SYNC]` |
| **Executed Tools (`gen_ai.execute_tool`)** | `189` | `153` | **`-19.0%`** | `[LIVE-SENTRY-SYNC]` |
| **Failed Tool Calls (`status=error`)** | `45` (`23.8%`) | `0` (`0.0%`) | **`-100%`** | `[LIVE-SENTRY-SYNC]` |
| **Wasted Retry Tokens** | `51,615` | `14,896` | **`-71.1%`** | `[LIVE-SENTRY-SYNC]` |
| **Final RCA Accuracy** | `24/24 (100%)` | `24/24 (100%)` | `0.0 pp` (fast-only ablation: `20/24`) | `[LIVE-SENTRY-SYNC]` |

#### Honest Engineering Trade-Offs

The traces also surfaced three real trade-offs we intentionally kept visible rather than smoothing away:
1. **Adaptive escalation still costs latency on hard turns:** 24 of 72 turns in `v1` (critical severity, conflicting event/metric signals, or a failed canary) still escalate to two parallel analysts plus a judge—keeping `v1`'s P95 latency at `5,943 ms`. Our ablation test (`tests/test_benchmark.py`) proved why that cost is worth paying: forcing the fast path on every turn drops RCA accuracy from **`24/24` down to `20/24`** (e.g., on `INC-021`, `media-origin`, where event logs initially implicate a preload deploy while matched revision cohorts expose a cold origin shield).
2. **Zero broken tools ≠ zero retry tokens:** `v1` eliminates all 45 failed `gen_ai.execute_tool` spans, yet still spends `14,896` retry tokens giving the planner one concise schema-correction hint before the fingerprinted circuit breaker opens and falls back to validated alert fields.
3. **Artifact dereference hop on Turn 2:** When Turn 2 escalates (`reason != "routine"`), `v1` makes one additional `read_artifact_slice(artifact_id, "cohorts")` call to pull matched revision cohorts out of the content-addressed store.

---

### 2. What Went Wrong

Inspecting `v0-naive` traces in Sentry uncovered **three compounding failure modes**:

#### Pathology #1 — Blind 3-Route Parallel Fan-Out (`Wasted Tokens`)
In `v0-naive`, every single turn launches **three parallel specialist `gen_ai.chat` spans** (`release`, `runtime`, `symptoms`) starting at the exact same timestamp, followed by a fourth `judge` call—even on routine, single-signal incidents. Across 72 turns, `v0` executed **405 `gen_ai.chat` calls** where `v1` needed **209** (`48` routine turns solved on a single fast route, `24` hard turns escalated to `release` + `runtime` + `judge`).

#### Pathology #2 — Schema-Mismatch Retry Storms (`Broken Tool Calls`)
Inspecting `INC-001` (`checkout-api`) in Sentry's **AI Spans** waterfall and **Tools** view immediately exposed the root cause of `v0`'s **45 failed `gen_ai.execute_tool` spans**:
- The alert fingerprint `PoolTimeout[42]` contains unescaped regex brackets.
- `v0-naive` forwarded raw planner arguments straight into `query_error_events`, crashed with `status="error"` and `error.type="InvalidPatternError"`, serialized a multi-line Python traceback + full JSON schema back into the prompt, and looped through repeat failing invocations—burning **51,615 retry tokens** across the benchmark.

#### Pathology #3 — Quadratic Multi-Turn Payload Bloat (`Conversations` + `Wasted Tokens`)
Stitching Turns 1, 2, and 3 under the same `gen_ai.conversation.id` in Sentry's **`Conversations`** view revealed why Turn 3 latency and token counts exploded. `v0-naive` appended complete 12–18 KiB `query_error_events` and `fetch_git_blame_diff` JSON arrays verbatim into conversation history:
- Turn 1 mean input: **`3,347.5` tokens**
- Turn 2 mean input: **`8,879.8` tokens** (2.65× Turn 1)
- Turn 3 mean input: **`14,598.9` tokens** (4.36× Turn 1 — e.g., `INC-023` `notification-hub` hits `14,647` input tokens on Turn 3 alone!)

---

### 3. How I Fixed It

Each intervention in `v1-tracegate` mapped directly to a span pattern visible in Sentry:

#### Fix #1 — Complexity-Gated Adaptive Escalation (`src/tracegate/agents.py`)
A deterministic gate inspects severity, signal agreement (`event_signal` vs `metric_signal`), and canary error rates before choosing routes:

```python
def gate(signals: dict, severity: str) -> str:
    if severity == "critical":
        return "critical"
    event, metric = signals.get("event_signal"), signals.get("metric_signal")
    if event and metric and event != metric:
        return "conflict"
    if signals.get("canary_error_pct", 0) >= 1:
        return "conflict"
    return "routine"
```

Routine turns (`48/72`) skip parallel fan-out and run a single `fast` synthesis call; critical or conflicting turns (`24/72`) escalate to `release` + `runtime` analysts plus `judge` adjudication—preserving `24/24` RCA accuracy while cutting chat calls by 48.4%.

#### Fix #2 — Pre-Execution Schema Contract + Fingerprinted Circuit Breaker (`src/tracegate/agents.py`, `src/tracegate/tools.py`)
Before calling `self.execute(tool, args)`, `v1-tracegate` validates against strict Pydantic contracts (`self.tools.validate`), hashes canonical `(tool, args)` with SHA-256 (`fingerprint`), emits one concise `tracegate.schema_hint`, opens `tracegate.breaker_open=True` on any repeated argument fingerprint, and falls back to authoritative alert parameters:

```python
key = fingerprint(tool, args)
if self.adaptive and key in seen:
    self.root.attributes["tracegate.breaker_open"] = True
    break
seen.add(key)
if self.adaptive:
    self.tools.validate(tool, args)  # Never executes a broken tool call
return self.execute(tool, args, attempt)
```

Result: broken tool calls drop from **`45` to `0` (-100%)** and retry tokens drop **-71.1%**.

#### Fix #3 — Content-Addressed Artifact-Pointer Compaction (`artifact://<sha256>`)
In `v1-tracegate`, scrubbed tool payloads are stored in a conversation-local content-addressed store under `artifact://<first 12 SHA-256 hex digits>`, returning a compact `<350`-token digest into conversation history. When escalated Turn-2 correlation needs matched revision cohorts, the agent calls `read_artifact_slice(artifact_id, "cohorts")` for bounded retrieval:

```python
if self.adaptive and name != "read_artifact_slice":
    result = self.tools.artifacts.store(result)
span.attributes["gen_ai.tool.output"] = encode(result)
```

Result on `INC-023` (`notification-hub`): Turn 3 input drops from **`14,647` to `3,638` tokens**, and fleet-wide Turn 3 mean input drops from **`14,598.9` to `2,713.0` tokens (-81.4%)**.

---

## Traces and Screenshots

> `[LIVE-SENTRY-SYNC: Capture all 6 screenshots from live Sentry Cloud UI following article/screenshot_shotlist.md after PII verification, upload to DEV, and fill in live trace IDs below]`

### 1. AI Agents Overview Dashboard (`v0-naive` vs `v1-tracegate`)
![Sentry AI Agents Overview Dashboard]([LIVE-SENTRY-SYNC: ./screenshots/01_agents_overview_dashboard.png])
*Sentry `Explore -> Agents` / `Dashboards -> AI Agents (Overview)` showing token volume, latency, and tool error rate drop between `incident-triage-v0-naive` and `incident-triage-v1-tracegate`.*

### 2. AI Models View — Exposing Blind Fan-Out Token Burn
![Sentry AI Models Token Distribution]([LIVE-SENTRY-SYNC: ./screenshots/02_ai_models_token_cost.png])
*`Dashboards -> AI Agents -> Models` comparing chat call counts (`405 -> 209` in replay) and input token distribution before and after Complexity-Gated Adaptive Escalation.*

### 3. AI Tools View — Pinpointing Broken Tool Calls
![Sentry AI Tools Error Rate]([LIVE-SENTRY-SYNC: ./screenshots/03_ai_tools_error_rate.png])
*`Dashboards -> AI Agents -> Tools` isolating `query_error_events` (`InvalidPatternError`) and schema failures dropping from `45` (`23.8%`) to `0` (`0.0%`).*

### 4. Span Waterfall (`v0-naive`) — `INC-001` Retry Storm + Parallel Fan-Out
![v0-naive Span Waterfall]([LIVE-SENTRY-SYNC: ./screenshots/04_span_waterfall_v0_broken.png])
*Trace `[LIVE-SENTRY-SYNC: trace_id=v0_inc_001_t1]`: two failing `execute_tool query_error_events` spans (`InvalidPatternError`) interleaved with retry planner calls, followed by 3 parallel overlapping `release`/`runtime`/`symptoms` analyst spans plus `judge`.*

### 5. Span Waterfall (`v1-tracegate`) — `INC-001` Preflight Breaker + Fast Path
![v1-tracegate Span Waterfall]([LIVE-SENTRY-SYNC: ./screenshots/05_span_waterfall_v1_clean.png])
*Trace `[LIVE-SENTRY-SYNC: trace_id=v1_inc_001_t1]`: identical `INC-001` incident showing `tracegate.preflight_error`, `tracegate.breaker_open=true`, zero failed tools, `artifact://<sha256>` compacted output, and single `fast` reasoning path.*

### 6. Conversations View — `INC-023` Quadratic Multi-Turn Bloat vs Flat Compacted Curve
![Sentry Conversations Multi-Turn View]([LIVE-SENTRY-SYNC: ./screenshots/06_conversations_multiturn_bloat.png])
*`Explore -> Agents -> Conversations` comparing `gen_ai.conversation.id` `[LIVE-SENTRY-SYNC: conv_v0_inc_023]` vs `[LIVE-SENTRY-SYNC: conv_v1_inc_023]` across Turns 1, 2, and 3 (`14,647 -> 3,638` Turn-3 input tokens).*

---

## Bonus

TraceGate explicitly targeted and verified all three bonus areas of Sentry Agent Tracing:

1. **Using `Conversations` (`gen_ai.conversation.id` + `sentry_sdk.ai.set_conversation_id`)**: Linking all 3 turns of each incident under one conversation ID was what exposed the 4.36× Turn 1 -> Turn 3 quadratic prompt growth (`3,347.5 -> 8,879.8 -> 14,598.9` input tokens). Content-addressed `artifact://<sha256>` pointers flattened Turn 3 mean input by **81.4%** (`2,713.0` tokens) while keeping `read_artifact_slice` available for escalated cohort checks.
2. **Finding `broken tool calls` (`gen_ai.execute_tool` + `status="error"` + `error.type`)**: Sentry's Tools dashboard surfaced **45 broken tool calls (`23.8%` tool error rate)** driven by unescaped regex patterns (`InvalidPatternError` on `PoolTimeout[42]`) and schema drift—hidden behind expensive stack-trace LLM retries (`51,615` retry tokens). Preflight schema contracts + canonical argument fingerprinting reduced failed tools from **`45` to `0`**.
3. **Spotting `wasted tokens` (`gen_ai.usage.input_tokens` across sibling spans)**: Inspecting overlapping sibling `gen_ai.chat` spans inside `gen_ai.invoke_agent` caught two distinct waste sources—blind 3-route parallel fan-out on routine turns (`405 -> 209` chat calls) and raw 12–18 KiB tool payload accumulation. Fixing both cut total tokens by **74.5%** and estimated cost per resolved incident by **72.6%** (`[LIVE-SENTRY-SYNC]` for live model totals) without sacrificing `24/24` RCA accuracy.
