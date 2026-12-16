---
title: "TraceGate: How Sentry Agent Tracing Caught a 3.06× Token Bill and 18 Broken Tool Calls in an SRE Agent"
published: false
description: "Running 48 live multi-turn SRE incident conversations (144 traces, 1,040 GenAI spans) on deepseek-v4.1-flash-1214 through Sentry Agent Tracing exposed blind fan-out, 18 schema-mismatch tool failures, and 4.1× conversation bloat—and cut tokens by 67.3%."
tags: devchallenge, sentrychallenge, ai, observability
---

*This is a submission for the [Sentry Agent Tracing Challenge](https://dev.to/challenges/sentry-2026-12-02)*

## What I Built

**TraceGate** is a standalone, open-source **Multi-Turn Production Incident Triage & Root-Cause Analysis (RCA) Agent** built to put two releases of the same SRE workflow head-to-head inside **Sentry Agent Tracing (`sentry-sdk 3.1.0`)**:

- `incident-triage-v0-naive` (`release:tracegate@v0`): the baseline pattern most teams ship first—raw LLM tool arguments passed directly to execution with verbose stack-trace retry loops, unconditional 3-route parallel analyst fan-out plus a judge on every turn, and complete 12–18 KiB tool JSON payloads appended verbatim into conversation history.
- `incident-triage-v1-tracegate` (`release:tracegate@v1`): the trace-hardened release built directly from what Sentry's AI spans, tool error views, and multi-turn `Conversations` view exposed.

Both releases run live against the exact same **24 synthetic production SRE incidents** (8 simple, 10 medium, 6 conflicting/ambiguous), each structured as a **3-turn on-call conversation**—producing **48 conversations, 144 real Sentry traces, 581 live model calls (including 165 native function calls), and 1,040 GenAI spans** on **`deepseek-v4.1-flash-1214`**:

1. **Turn 1 (Triage):** Alert arrives—plan `query_error_events`, inspect `search_runbooks`, form a provisional diagnosis.
2. **Turn 2 (Correlation):** Operator asks whether the recent deploy explains the metrics—plan `fetch_git_blame_diff`, run `inspect_service_metrics` comparing the new revision against a matched control cohort.
3. **Turn 3 (Mitigation):** Operator requests a safe canary verification—plan `run_canary_check`, decide `hold` vs `proceed`, and emit `draft_postmortem`.

Looking only at final RCA outputs, `tracegate@v0` looked completely healthy—both releases nailed **`24/24` (`100%`) final root causes**. **Sentry Agent Tracing revealed what final answers hid: `tracegate@v0` ran a `3.06×` token bill (`950,042` vs `310,439` tokens), triggered `18` real broken tool calls in production-style schema mismatches, took `2.07×` longer at P50 latency, and inflated Turn 3 mean input tokens to `13,127` tokens per turn.**

---

## Demo

[Open the interactive TraceGate demo](https://lianweisq.github.io/tracegate-sentry/). You can inspect every turn of the recorded run without signing in or supplying an API key.

### How Judges Can Test TraceGate in 60 Seconds

**Option A — Hosted Interactive Waterfall Explorer (No Login Required):**
1. Open the hosted demo link above (backed directly by the recorded live `deepseek-v4.1-flash-1214` run `db1fda64382e`). You immediately see the **Executive A/B Scorecard** (`tracegate@v0` vs `tracegate@v1` across all 48 conversations / 144 traces) plus an **Honest Engineering Trade-Offs** banner.
2. Filter the incidents with *Blind 3-Route Parallel Fan-Out*, *Schema-Mismatch Retries* or *Growing Conversation History*. Start with **`INC-014`** (`stream-ingest`) and **`INC-023`** (`notification-hub`).
3. Inspect the **Multi-Turn `Conversations` Input Token Curve** (`Turn 1 -> Turn 2 -> Turn 3`), toggling between the selected incident and the 24-incident average.
4. Click any span bar in the **Side-by-Side Sentry-Style GenAI Span Waterfall** to inspect OpenTelemetry `gen_ai.*` attributes (`gen_ai.conversation.id`, `gen_ai.tool.name`, `error.type`, `tracegate.preflight_error`, `tracegate.breaker_open`, `artifact://4a11d9700f25`) and scrubbed payloads.

**Option B — Run Locally & Stream Real Spans to Your Own Sentry Project:**
```bash
git clone https://github.com/LianWeiSQ/tracegate-sentry.git
cd tracegate-sentry
python3 -m venv .venv && source .venv/bin/activate
python -m pip install -e '.[test]'
pytest -q

# Launch the zero-dependency interactive Web Demo UI (auto-loads artifacts/latest_benchmark.json)
.venv/bin/python web/server.py --host 127.0.0.1 --port 8080
# Open http://127.0.0.1:8080 and click "Run Live Incident" to run POST /api/run-incident

# To run a paid live pair, create .env and fill in your DSN and model settings first.
cp .env.example .env
.venv/bin/python -m tracegate.cli preflight
```

---

## Code

[Browse the source and recorded benchmark on GitHub](https://github.com/LianWeiSQ/tracegate-sentry).

{% github LianWeiSQ/tracegate-sentry %}

Key modules:
- `src/tracegate/telemetry.py` & `src/tracegate/privacy.py` — `sentry-sdk 3.1.0` GenAI span orchestration (`gen_ai.invoke_agent`, `gen_ai.chat`, `gen_ai.execute_tool`, `sentry_sdk.ai.set_conversation_id`, isolated `tracegate@v0` / `tracegate@v1` releases) and deterministic recursive PII/secret redaction.
- `src/tracegate/agents.py` & `src/tracegate/tools.py` — `v0-naive` vs `v1-tracegate` triage policies, strict Pydantic tool contracts, canonical SHA-256 argument fingerprinting + circuit breaker, and content-addressed `artifact://` store with `read_artifact_slice`.
- `src/tracegate/benchmark.py` & `src/tracegate/cli.py` — 24-incident / 48-conversation A/B runner exporting `schema_version: 1` JSON (`artifacts/latest_benchmark.json`), `preflight`, `--sentry-smoke`, and `--mode live` OpenAI-compatible execution with Sentry HTTP 200 delivery verification.
- `web/` — Standalone static + local-live interactive GenAI Span Waterfall Explorer (`web/server.py`, `web/index.html`, `web/app.js`, `web/styles.css`, `web/sample_benchmark.json`).
- `tests/` — Automated pytest suite capturing real `sentry-sdk 3.1.0` span envelopes via a custom transport, verifying PII scrubbing, tool boundary contracts, release isolation, and exact span-to-summary reconciliation.

---

## How I Traced My Agent with Sentry

TraceGate instruments every turn manually with **`sentry-sdk 3.1.0`** (disabling duplicate auto-instrumentation so every span in Sentry maps 1-to-1 to our agent waterfall) and isolates `v0` and `v1` using separate Sentry releases (`release:tracegate@v0` and `release:tracegate@v1`).

### 1. Explicit SDK Initialization + Deterministic Recursive PII Redaction

Before recording prompts, tool arguments or tool outputs on spans, `src/tracegate/privacy.py` recursively scrubs credentials, authorization headers, API keys, email addresses, IPv4 addresses and phone numbers.

```python
import os
import sentry_sdk

def init_sentry(release: str | None = None, **options) -> bool:
    dsn = os.getenv("SENTRY_DSN") or None
    if not dsn:
        return False
    sentry_sdk.init(
        dsn=dsn,
        release=release,
        traces_sample_rate=1.0,
        data_collection={"gen_ai": {"inputs": True, "outputs": True}, "user_info": True},
        # Only explicit, scrubbed spans. Avoid duplicate HTTP and model instrumentation.
        default_integrations=False,
        auto_enabling_integrations=False,
        transport_queue_size=512,
        **options,
    )
    return True
```

### 2. One Root `gen_ai.invoke_agent` per Turn + `set_conversation_id` Stitching

Each operator turn starts a fresh trace inside `sentry_sdk.isolation_scope()` with `sentry_sdk.ai.set_conversation_id(self.conversation_id)` and explicit `gen_ai.conversation.id` attributes on every span. In `sentry-sdk 3.1.0`, `sentry.op` is set in start attributes (`gen_ai.invoke_agent`, `gen_ai.chat`, `gen_ai.execute_tool`), and concurrent `asyncio.gather` hypothesis routes explicitly share the same `parent_span` so they render as overlapping sibling bars in Sentry's waterfall:

```python
with sentry_sdk.isolation_scope():
    sentry_sdk.new_trace()
    sentry_sdk.ai.set_conversation_id(self.conversation_id)
    sentry_sdk.set_user({"id": self.operator_id, "username": self.operator_name})
    with self.step("invoke_agent", self.agent) as root:
        # Child spans pass sentry.op=("gen_ai.chat" | "gen_ai.execute_tool"),
        # gen_ai.operation.name, gen_ai.agent.name, gen_ai.conversation.id,
        # gen_ai.request.model, gen_ai.usage.{input,output,total}_tokens,
        # gen_ai.tool.name, and status="error" + error.type on tool failure.
        yield root
```

During our live benchmark run (`run db1fda64382e`, December 16, 2026, 11:40:28–11:46:29 UTC), **Sentry Cloud returned `HTTP 200` for all `144/144` trace IDs** across both releases (`1,040` total spans).

---

## What the Traces Showed

### 1. Performance (Latency, Tokens, and Cost)

Every metric below comes directly from the **live `deepseek-v4.1-flash-1214` paired run** (`artifacts/latest_benchmark.json`, `run db1fda64382e`, 48 conversations / 144 traces / 581 live model calls with provider-reported usage / 1,040 spans, estimated at `$0.15 / $0.60` per 1M input/output tokens):

| Metric (24 Live Incidents / 72 Turns per Release) | `tracegate@v0` (`v0-naive`) | `tracegate@v1` (`v1-tracegate`) | Delta |
|---|---:|---:|---:|
| **Total Tokens** | `950,042` | `310,439` | **`-67.3%`** (`3.06×` → `1×`) |
| **Input Tokens** | `568,180` | `165,784` | **`-70.8%`** |
| **Output Tokens** | `381,862` | `144,655` | **`-62.1%`** |
| **Mean Input Tokens (Turn 1 → 2 → 3)** | `3,187 → 7,360 → 13,127` | `1,493 → 2,240 → 3,174` | **`-75.8%` by Turn 3** |
| **Estimated Total Cost (USD)** | `$0.3143` | `$0.1117` | **`-64.5%`** |
| **Cost per Resolved Incident (USD)** | `$0.01310` | `$0.00465` | **`-64.5%`** |
| **Turn Latency P50** | `8.23 s` (`8,228 ms`) | `3.97 s` (`3,970 ms`) | **`-51.8%`** (`2.07×` faster) |
| **Turn Latency P95** | `34.57 s` (`34,567 ms`) | `18.38 s` (`18,379 ms`) | **`-46.8%`** |
| **Model Calls (`gen_ai.chat`)** | `378` | `203` | **`-46.3%`** |
| **Executed Tools (`gen_ai.execute_tool`)** | `162` | `153` | **`-5.6%`** |
| **Broken Tool Calls (`status="error"`)** | `18` (`11.1%`) | `0` (`0.0%`) | **`-100%`** |
| **Retry Tokens** | `22,125` | `3,477` | **`-84.3%`** |
| **Final RCA Accuracy** | `24/24 (100%)` | `24/24 (100%)` | `0.0 pp` (fast-only ablation: `20/24`) |

#### Honest Engineering Trade-Offs (What the Live Traces Also Caught)

Real traces never look like cherry-picked marketing slides. Three concrete trade-offs showed up in our live run:
1. **Lower input volume did not guarantee lower latency on every single turn (`INC-023`):** On Turn 3 of `INC-023` (`notification-hub`), `v1`'s compacted input was **`3,998` tokens** versus **`13,292` tokens** for `v0` (`-69.9%`). Yet because Turn 3 escalated into multi-analyst adjudication, `v1` still took **`21.13 s`** (`ce32d6dc0511474c9dffa4885c08fba3`) versus **`19.87 s`** for `v0` (`95c060c9621441788a13384c7523dcc2`). Output token generation dominated wall-clock time on that turn.
2. **Escalation latency tax is the price of accuracy:** `44` of `72` live turns in `v1` took the single fast path, while `28` critical or conflicting turns escalated to 2 analysts + judge (keeping P95 at `18.38 s`). Our deterministic ablation (`tests/test_benchmark.py`) proved why we kept escalation: forcing the fast path on every turn drops RCA accuracy from **`24/24` down to `20/24`**.
3. **Zero broken tools ≠ zero retry tokens:** `v1` eliminated all 18 live `gen_ai.execute_tool` failures (`0` broken calls), while still spending **`3,477` retry tokens** giving the planner one concise preflight schema hint before opening the duplicate-argument breaker.

---

### 2. What Went Wrong

Inspecting `release:tracegate@v0` inside Sentry exposed **three compounding failure modes**:

#### Pathology #1 — Blind 3-Route Parallel Fan-Out (`Wasted Tokens`)
Every single `v0` turn launched **three parallel specialist `gen_ai.chat` spans** (`release`, `runtime`, `symptoms`) starting at the same timestamp, followed by a fourth `judge` synthesis span—even on routine, single-signal incidents. Across 72 turns, `tracegate@v0` made **`378` live model calls** (`381,862` output tokens alone!) whereas `tracegate@v1` solved the same 24 incidents in **`203` model calls** (`-46.3%`).

#### Pathology #2 — Live Schema-Mismatch Retry Storms (`Broken Tool Calls`)
In **`Dashboards -> AI Agents -> Tools`**, `query_error_events` lit up with **`18` genuine live errors (`11.1%` tool error rate)** across 18 distinct incidents—every single one an `InvalidTimeWindowError`. Clicking into **`INC-014` (`stream-ingest`, Turn 1 trace `3305bf30a21e4ec49d251a52fed9f303`)** showed exactly why:
- Both planners received alert timestamps plus a saved dashboard filter mentioning `time_window=last_1h`.
- `v0`'s legacy tool catalog still advertised `time_window` as an alternative to `start_ts`/`end_ts`, while the actual backend rejected redundant window parameters.
- The live model sent both ISO timestamps and `time_window=last_1h`, hit `status="error"` (`InvalidTimeWindowError`), received a verbose Python stack trace + full schema back in context, retried, and then still fanned out across 3 analysts + judge—stretching Turn 1 to **`10.93 s`** and burning **`22,125` retry tokens** fleet-wide.

#### Pathology #3 — Quadratic Multi-Turn Payload Bloat (`Conversations` + `Wasted Tokens`)
Opening a stitched `gen_ai.conversation.id` in **`Explore -> Agents -> Conversations`** (`tracegate-db1fda64382e-INC-023-v0_naive`) exposed the steepest token ramp of all. Because `v0` appended raw 12–18 KiB `query_error_events` and `fetch_git_blame_diff` JSON arrays verbatim into conversation history, input tokens compounded across every turn:
- **Turn 1 mean input:** `3,187` tokens
- **Turn 2 mean input:** `7,360` tokens (`2.31×` Turn 1)
- **Turn 3 mean input:** `13,127` tokens (**`4.12×` Turn 1**; `INC-023` hit `13,292` input tokens on Turn 3 alone!)

---

### 3. How I Fixed It

Each fix in `release:tracegate@v1` mapped directly to a span anomaly we observed in Sentry:

#### Fix #1 — Complexity-Gated Adaptive Escalation (`src/tracegate/agents.py`)
A deterministic gate inspects severity, signal conflict (`event_signal` vs `metric_signal`), and canary error rates before fanning out:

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

Routine turns (`44/72` in live) take a single `fast` synthesis route; critical or conflicting turns (`28/72`) escalate to `release` + `runtime` analysts plus `judge` adjudication—preserving `24/24` RCA accuracy (including real live belief revision on `INC-004` `mail-relay`, which flipped `dependency -> deploy -> dependency` after a failed rollback canary).

#### Fix #2 — Pre-Execution Schema Contract + Fingerprinted Circuit Breaker (`src/tracegate/agents.py`, `src/tracegate/tools.py`)
`v1` aligns the planner to the current service schema, validates arguments against strict Pydantic contracts *before* dispatch, hashes canonical `(tool, args)` with SHA-256 (`fingerprint`), gives at most one concise `tracegate.schema_hint`, opens `tracegate.breaker_open=True` on repeated arguments, and falls back to authoritative alert fields:

```python
key = fingerprint(tool, args)
if self.adaptive and key in seen:
    self.root.attributes["tracegate.breaker_open"] = True
    break
seen.add(key)
if self.adaptive:
    self.tools.validate(tool, args)  # Never dispatches a broken tool call
return self.execute(tool, args, attempt)
```

On **`INC-014` (`stream-ingest`, Turn 1 trace `024533e7a7164d1798362c7ec1c844dd`)**, the live model actually tried an unescaped regex `UnknownField[19]` twice—and `v1` caught it pre-execution (`tracegate.preflight_error=InvalidPatternError`, `tracegate.breaker_open=true`), completing Turn 1 in **`4.28 s`** vs **`10.93 s`** with **`0` failed tool spans**!

#### Fix #3 — Content-Addressed Artifact-Pointer Compaction
Scrubbed tool returns are stored in a conversation-local content-addressed store using the first 12 hexadecimal digits of each payload’s SHA-256 hash, keeping inline history digests under `350` tokens. When an escalated Turn-2 investigation needs matched revision cohorts, `v1` invokes `read_artifact_slice(artifact_id, "cohorts")` for bounded retrieval:

```python
if self.adaptive and name != "read_artifact_slice":
    result = self.tools.artifacts.store(result)
span.attributes["gen_ai.tool.output"] = encode(result)
```

Fleet-wide Turn 3 mean input dropped from **`13,127` to `3,174` tokens (`-75.8%`)**, and on `INC-023` (`notification-hub`), Turn 3 input dropped from **`13,292` to `3,998` tokens (`-69.9%`)**.

---

## Traces and Screenshots

All six views cover the same live run, `db1fda64382e`. You can follow the trace IDs in the [interactive explorer](https://lianweisq.github.io/tracegate-sentry/).

### 1. AI Agents Overview Dashboard (`release:tracegate@v0` vs `release:tracegate@v1`)
![Screenshot 1: Sentry AI Agents overview comparing both releases](https://raw.githubusercontent.com/LianWeiSQ/tracegate-sentry/main/article/screenshots/01_agents_overview_dashboard.png)
*Sentry `Dashboards -> AI Agents (Overview)` comparing `release:tracegate@v0` (`950,042` tokens, `8.23 s` P50, `18` broken tools) against `release:tracegate@v1` (`310,439` tokens, `3.97 s` P50, `0` broken tools) across `run db1fda64382e`.*

### 2. AI Models View — Exposing Blind Fan-Out Token Burn
![Screenshot 2: Sentry AI Models token distribution and call volume](https://raw.githubusercontent.com/LianWeiSQ/tracegate-sentry/main/article/screenshots/02_ai_models_token_cost.png)
*`Dashboards -> AI Agents -> Models` showing `deepseek-v4.1-flash-1214` call volume dropping from `378` to `203` (`-46.3%`) and total tokens dropping `-67.3%` after Complexity-Gated Adaptive Escalation.*

### 3. AI Tools View — Pinpointing 18 Live `InvalidTimeWindowError` Failures
![Screenshot 3: Sentry AI Tools error rate for query_error_events](https://raw.githubusercontent.com/LianWeiSQ/tracegate-sentry/main/article/screenshots/03_ai_tools_error_rate.png)
*`Dashboards -> AI Agents -> Tools` isolating `query_error_events` failing `18` times (`11.1%` error rate) under `tracegate@v0` and dropping to `0` failures (`0.0%`) under `tracegate@v1`.*

### 4. Span Waterfall (`tracegate@v0`) — `INC-014` Broken Tool + 3-Route Parallel Fan-Out
![Screenshot 4: INC-014 v0 waterfall with a rejected query and three parallel calls](https://raw.githubusercontent.com/LianWeiSQ/tracegate-sentry/main/article/screenshots/04_span_waterfall_v0_broken.png)
*Live Sentry trace `3305bf30a21e4ec49d251a52fed9f303` (`INC-014`, `stream-ingest`, Turn 1, `10.93 s`): crimson `execute_tool query_error_events` (`InvalidTimeWindowError`) → verbose retry → 3 parallel overlapping `release`/`runtime`/`symptoms` analyst spans → `judge`.*

### 5. Span Waterfall (`tracegate@v1`) — `INC-014` Preflight Circuit Breaker + Fast Path
![Screenshot 5: INC-014 v1 waterfall with preflight checks and a single fast route](https://raw.githubusercontent.com/LianWeiSQ/tracegate-sentry/main/article/screenshots/05_span_waterfall_v1_clean.png)
*Live Sentry trace `024533e7a7164d1798362c7ec1c844dd` (`INC-014`, `stream-ingest`, Turn 1, `4.28 s`): root attributes showing `tracegate.preflight_error=InvalidPatternError` and `tracegate.breaker_open=true`, zero failed tool spans, `artifact://4a11d9700f25` compacted output, and single `fast` reasoning path.*

### 6. Conversations View — `INC-023` Input Tokens Across Three Turns
![Screenshot 6: Sentry Conversations input tokens for both INC-023 threads](https://raw.githubusercontent.com/LianWeiSQ/tracegate-sentry/main/article/screenshots/06_conversations_multiturn_bloat.png)
*`Explore -> Agents -> Conversations` comparing `tracegate-db1fda64382e-INC-023-v0_naive` (`3,460 -> 7,389 -> 13,292` input tokens) against `tracegate-db1fda64382e-INC-023-v1_tracegate` (`1,152 -> 3,117 -> 3,998` input tokens, with `read_artifact_slice` on Turn 2).*

---

## Bonus

TraceGate explicitly proved and quantified all three bonus pillars using real live Sentry telemetry (`run db1fda64382e`, `144/144` HTTP 200):

1. **Using `Conversations` (`gen_ai.conversation.id` + `sentry_sdk.ai.set_conversation_id`)**: Grouping all 3 turns under a shared conversation ID (`tracegate-db1fda64382e-INC-023-v0_naive`) revealed a `4.12×` multi-turn input token explosion (`3,187 → 7,360 → 13,127` mean tokens). Content-addressed `artifact://` pointers plus `read_artifact_slice` cut Turn 3 mean input by **`75.8%`** (`3,174` tokens).
2. **Finding `broken tool calls` (`gen_ai.execute_tool` + `status="error"` + `error.type`)**: Sentry's Tools dashboard caught **`18` real live `InvalidTimeWindowError` tool failures (`11.1%` error rate)** caused by schema drift between the legacy `time_window=last_1h` prompt hint and the strict ISO timestamp backend—hidden behind `22,125` retry tokens. Preflight contract validation + SHA-256 argument fingerprinting reduced live broken tool calls from **`18` to `0`** (`-100%`) and retry tokens by **`84.3%`**.
3. **Spotting `wasted tokens` (`gen_ai.usage.input_tokens` & `output_tokens` across sibling spans)**: Inspecting overlapping sibling `gen_ai.chat` spans exposed both blind 3-route parallel fan-out (`378 → 203` model calls) and raw 12–18 KiB tool payload hoarding. Fixing both cut total token consumption by **`67.3%`** (`950,042 → 310,439`), estimated cost per resolved incident by **`64.5%`** (`$0.01310 → $0.00465`), and P50 latency by **`2.07×`** (`8.23 s → 3.97 s`) while keeping **`24/24` (`100%`)** final RCA accuracy intact.
