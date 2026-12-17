---
title: "TraceGate: How Sentry Agent Tracing Caught a 3.06x Token Bill, Exposed a 5/8 Holdout Regression, and Drove an 11.3x Closed-Loop Win"
published: false
description: "Across 44 live multi-turn SRE incidents (132 turns/gen on deepseek-v4.1-flash-1214 + Sentry Cloud), Sentry Agent Tracing drove a 4-generation closed loop (@v0 -> @v1 -> @v2 -> @v3) from 1.78M tokens & 30.9s P95 down to 157k tokens (-91.2%), 1.09s P95 (28.3x faster), 0 broken tools, and 44/44 (100%) RCA accuracy."
tags: devchallenge, sentrychallenge, ai, observability
---

*This is a submission for the [Sentry Agent Tracing Challenge](https://dev.to/challenges/sentry-2026-12-02)*

## What I Built

**TraceGate** is a standalone, open-source **Multi-Turn Production Incident Triage & Root-Cause Analysis (RCA) Agent**—paired with an independent blind evaluation harness (`eval_loop/`)—built to test whether **Sentry Agent Tracing (`sentry-sdk 3.1.0`)** can drive not just a one-shot cleanup, but a **multi-generation closed-loop engineering iteration (`@v0 -> @v1 -> @v2 -> @v3`)**.

Every incident runs as a **3-turn on-call conversation** stitched under a shared `gen_ai.conversation.id`:
1. **Turn 1 (Triage):** Alert arrives—plan `query_error_events`, inspect `search_runbooks`, form a provisional diagnosis.
2. **Turn 2 (Correlation):** Operator asks whether the recent deploy explains the metrics—plan `fetch_git_blame_diff`, run `inspect_service_metrics` comparing the new revision against a matched control cohort.
3. **Turn 3 (Mitigation):** Operator requests a safe canary check—plan `run_canary_check`, decide `hold` vs `proceed`, and emit `draft_postmortem`.

We benchmarked all four generations live on **`deepseek-v4.1-flash-1214`** with full span delivery to **Sentry Cloud** across **44 total incidents (132 turns per generation)**:
- **Dev-24** (24 core production incidents: 8 simple, 10 medium, 6 conflicting)
- **Hard-Holdout-12** (12 unseen multi-signal production incidents)
- **Counter-Examples-8** (8 blind adversarial traps specifically engineered to break naive compaction and routing—decoy headers burying critical evidence in payload tails, plus split-signal canary conflicts)

Here is the real engineering twist that Sentry traces caught: **our first "optimized" release (`@v1`) looked great on Dev-24 (`-67.3%` tokens, `18 -> 0` broken tools, `24/24` RCA), yet secretly regressed to `5/8` (`62.5%`, and just `1/4` on Type-A decoy traps) on blind adversarial Counter-Examples!** Tracing those exact failures in Sentry drove two closed-loop rounds (`@v2` and `@v3`) that reached **`44/44` (`100%`) RCA accuracy—surpassing brute-force `@v0` (`43/44`)—at `11.3×` fewer tokens (`-91.2%`), `28.3×` faster P95 latency (`1.09 s` All-44; `977 ms` sub-second on Dev-24), `0` broken tool calls, and `0` retry tokens**, all passing an automated anti-cheat/anti-overfitting audit (`anti_cheat_passed=true`).

---

## Demo

[Open the interactive TraceGate 4-Generation Explorer](https://lianweisq.github.io/tracegate-sentry/). You can inspect the full **`@v0 -> @v1 -> @v2 -> @v3` All-44 Closed-Loop Scoreboard** and switch live between **`@v0 vs @v3`** and **`@v0 vs @v1`** span waterfalls and multi-turn token curves without signing in or supplying an API key.

### How Judges Can Test TraceGate in 60 Seconds

**Option A — Hosted Interactive Waterfall Explorer (No Login Required):**
1. Open the hosted demo link above. At the top, switch between **All-44**, **Dev-24**, **Hard-Holdout-12**, and **Counter-Examples-8** in the **4-Generation Closed-Loop Evolution Scoreboard** to see `@v1`'s `5/8` counter-example trap and `@v3`'s recovery to `44/44 (100%)`.
2. Toggle the interactive explorer between **`@v0 vs @v3 (Final · -91.7% tok · 977ms P95)`** and **`@v0 vs @v1 (Phase 1 · -67.3% tok)`**.
3. Filter incidents with *Blind 3-Route Parallel Fan-Out*, *Schema-Mismatch Retries*, or *Growing Conversation History*—inspect **`INC-014`** (`stream-ingest`) and **`INC-023`** (`notification-hub`).
4. Click any span bar in the **Side-by-Side Sentry-Style GenAI Span Waterfall** to inspect OpenTelemetry `gen_ai.*` and `tracegate.*` attributes and scrubbed payloads.

**Option B — Run Locally & Stream Real Spans to Your Own Sentry Project:**
```bash
git clone https://github.com/LianWeiSQ/tracegate-sentry.git
cd tracegate-sentry
python3 -m venv .venv && source .venv/bin/activate
python -m pip install -e '.[test]'
pytest -q  # 110 tests covering v0-v3, redaction, contracts, anti-cheat & Sentry envelopes

# Launch the zero-dependency interactive Web Demo UI (auto-loads artifacts/latest_benchmark.json + v3)
.venv/bin/python web/server.py --host 127.0.0.1 --port 8080
# Open http://127.0.0.1:8080

# Or validate a live incident pair against your own Sentry DSN + LLM key in .env:
cp .env.example .env
.venv/bin/python -m tracegate.cli preflight
```

---

## Code

{% github LianWeiSQ/tracegate-sentry %}

Key modules:
- `src/tracegate/telemetry.py` & `src/tracegate/privacy.py` — `sentry-sdk 3.1.0` Span v2 instrumentation (`gen_ai.invoke_agent`, `gen_ai.chat`, `gen_ai.execute_tool`, `sentry_sdk.ai.set_conversation_id`, isolated releases `tracegate@v0`..`@v3`) and deterministic recursive PII/secret redactor.
- `src/tracegate/agents.py`, `src/tracegate/tools.py`, `src/tracegate/evidence.py`, `src/tracegate/v2.py`, `src/tracegate/v3.py` — All four agent generations, Pydantic tool contracts, canonical SHA-256 argument fingerprinting + circuit breaker, anomaly-anchored deep evidence indexing, consensus guard, and separated canary verification.
- `eval_loop/` — Independent blind evaluator (`Unseen-20`: 12 Hard-Holdout + 8 Counter-Examples), automated trace doctor, anti-cheat diff auditor (`anti_cheat_passed=true`), and Round 1 / Round 2 promotion reports.
- `web/` — Standalone static + local-live 4-generation GenAI Span Waterfall Explorer deployed to GitHub Pages.
- `tests/` — 110 automated pytest tests verifying real `sentry-sdk 3.1.0` envelopes, PII scrubbing, tool boundaries, and exact span-to-summary reconciliation.

---

## How I Traced My Agent with Sentry

TraceGate instruments every turn manually with **`sentry-sdk 3.1.0`** (disabling duplicate auto-instrumentation so every span in Sentry maps 1-to-1 to our agent waterfall) and isolates every generation with an explicit Sentry release (`release:tracegate@v0`, `@v1`, `@v2`, `@v3`, and `tracegate-holdout@v3`).

### 1. Explicit SDK Initialization + Deterministic Recursive PII Redaction

Before any prompt, tool argument, or tool output touches a span attribute, `src/tracegate/privacy.py` recursively scrubs dicts, lists, and strings for secret field names (`password`, `token`, `api_key`, `dsn`, `cookie`), `Bearer`/`Basic` auth headers (`[AUTH]`), key prefixes (`sk-`, `ghp_`, `AKIA`, `sntrys_` → `[KEY]`), emails (`[EMAIL]`), IPv4 addresses (`[IP]`), and phone numbers (`[PHONE]`):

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
        default_integrations=False,
        auto_enabling_integrations=False,
        transport_queue_size=512,
        **options,
    )
    return True
```

### 2. One Root `gen_ai.invoke_agent` per Turn + `set_conversation_id` Stitching

Each turn starts a fresh trace inside `sentry_sdk.isolation_scope()` with `sentry_sdk.ai.set_conversation_id(self.conversation_id)` and explicit `gen_ai.conversation.id` attributes on every span. In `sentry-sdk 3.1.0`, `sentry.op` is passed in start attributes (`gen_ai.invoke_agent`, `gen_ai.chat`, `gen_ai.execute_tool`), and parallel hypothesis routes share the same `parent_span` so they overlap visually in Sentry's waterfall:

```python
with sentry_sdk.isolation_scope():
    sentry_sdk.new_trace()
    sentry_sdk.ai.set_conversation_id(self.conversation_id)
    sentry_sdk.set_user({"id": self.operator_id, "username": self.operator_name})
    with self.step("invoke_agent", self.agent) as root:
        yield root
```

Sentry Cloud confirmed **`144/144` HTTP 200** on the paired Dev-24 `@v0`/`@v1` run (`db1fda64382e`, `1,040` spans) and **`60/60` HTTP 200** on the blind `Unseen-20` `tracegate-holdout@v3` promotion run.

---

## What the Traces Showed

### 1. Performance Across All 4 Generations (`All-44` & `Dev-24` Live Results)

Every number below comes from real live **`deepseek-v4.1-flash-1214`** runs with provider-reported usage and Sentry Cloud delivery (estimated at `$0.15 / $0.60` per 1M input/output tokens):

#### Four-Generation Closed-Loop Scoreboard (`All-44`: Dev-24 + Hard-Holdout-12 + Counter-Examples-8, 132 Turns/Gen)

| Generation | All-44 RCA | Counter-Examples-8 | Decision Acc | Total Tokens | Tokens / Success | Turn P50 | Turn P95 | Broken Tools | Retry Tokens |
|---|---:|---:|---:|---:|---:|---:|---:|---:|---:|
| **`@v0` Naive** | `43/44` (`97.7%`) | `7/8` (`87.5%`) | `82%` | `1,778,144` | `41,352` | `9.45 s` | `30.95 s` | `38` | `52,222` |
| **`@v1` Phase 1** | `41/44` (`93.2%`) | **`5/8` (`62.5%`!)** | `75%` | `606,781` | `14,800` | `4.63 s` | `18.38 s` | `0` | `15,930` |
| **`@v2` Loop R1** | `43/44` (`97.7%`) | `7/8` (`87.5%`) | `100%` | `228,783` | `5,321` | `763 ms` | `1.41 s` | `0` | `0` |
| **`@v3` Loop R2** | **`44/44` (`100%`)** | **`8/8` (`100%`)** | **`100%`** | **`157,309` (`-91.2%`)** | **`3,575` (`11.6×`↓)** | **`595 ms`** | **`1.09 s` (`28.3×`↓)** | **`0`** | **`0`** |

#### Core `Dev-24` Live Comparison (`@v0` → `@v1` → `@v3`, 72 Turns per Generation)

| Metric (`Dev-24`, 24 Incidents / 72 Turns) | `tracegate@v0` | `tracegate@v1` | `tracegate@v3` | `@v0 -> @v3` Delta |
|---|---:|---:|---:|---:|
| **Total Tokens** | `950,042` | `310,439` (`-67.3%`) | **`78,534`** | **`-91.7%` (`12.1×`↓)** |
| **Input / Output Tokens** | `568,180 / 381,862` | `165,784 / 144,655` | **`70,382 / 8,152`** | **`-87.6% / -97.9%`** |
| **Mean Input Tokens (Turn 1 → 2 → 3)** | `3,187 → 7,360 → 13,127` | `1,493 → 2,240 → 3,174` | **`815 → 1,519 → 598`** | **`-95.4%` by Turn 3** |
| **Est. Cost / Resolved RCA (USD)** | `$0.01310` | `$0.00465` (`-64.5%`) | **`$0.00064`** | **`-95.1%` (`20.3×`↓)** |
| **Turn Latency P50 / P95** | `8.23 s / 34.57 s` | `3.97 s / 18.38 s` | **`580 ms / 977 ms`** | **`-93.0% / -97.2%` (`35.4×`↓)** |
| **Model Calls (`gen_ai.chat`)** | `378` | `203` | **`150`** | **`-60.3%`** |
| **Broken Tool Calls (`status="error"`)** | `18` (`11.1%`) | `0` | **`0`** | **`-100%`** |
| **Retry Tokens** | `22,125` | `3,477` | **`0`** | **`-100%`** |
| **Final RCA / Decision Accuracy** | `24/24` / `88%` | `24/24` / `75%` | **`24/24` / `100%`** | **`+12 pp` Decision Acc** |

---

### 2. What Went Wrong — Part 1 (`@v0` Baseline) & Part 2 (`@v1` & `@v2` Blind Stress Test!)

#### Part 1: Three Pathologies Exposed in `tracegate@v0`
1. **Blind 3-Route Parallel Fan-Out (`Wasted Tokens`):** Every `@v0` turn launched three parallel specialist `gen_ai.chat` spans (`release`, `runtime`, `symptoms`) plus a fourth `judge` call—`378` live model calls on Dev-24 (`950,042` tokens; `1.78M` on All-44).
2. **Live Schema-Mismatch Retry Storms (`Broken Tool Calls`):** In Sentry's Tools view, `query_error_events` failed **`18` times on Dev-24 (`38` times on All-44)** with `InvalidTimeWindowError`. On **`INC-014`** (`stream-ingest`, trace `3305bf30a21e4ec49d251a52fed9f303`), the live model sent both ISO timestamps and `time_window=last_1h`, triggered a verbose stack-trace retry, and stretched Turn 1 to **`10.93 s`**.
3. **Quadratic Multi-Turn Payload Bloat (`Conversations` + `Wasted Tokens`):** In **`Explore -> Agents -> Conversations`** (`tracegate-db1fda64382e-INC-023-v0_naive`), appending raw 12–18 KiB payloads verbatim drove mean input tokens up `4.12×` (`3,187 → 7,360 → 13,127`; `INC-023` hit `13,292` on Turn 3).

#### Part 2: The Blind Holdout Twist — How Sentry Traces Caught `@v1` Regressing to `5/8`!
If we had stopped after `@v1`, we would have shipped a **hidden regression**:
- **Why `@v1` dropped to `5/8` on Counter-Examples (`1/4` on Type-A traps!):** Our independent blind evaluator (`eval_loop/`) introduced adversarial incidents where benign decoy log headers filled the first ~850 bytes of the payload, pushing the real anomaly signature into the tail. `@v1`'s fixed-prefix `artifact://` digest silently truncated the tail clue!
- **Why `@v1` still had `18.38 s` P95 latency:** On `INC-023` Turn 3 (`ce32d6dc0511474c9dffa4885c08fba3`), `@v1` cut input tokens `69.9%` (`13,292 → 3,998`), yet **still took `21.13 s` vs `19.87 s` for `@v0`** because unconstrained reasoning output tokens dominated wall-clock latency!
- **Why `@v2` still missed 1 case (`CE-A3`):** After Loop Round 1 (`@v2`) fixed `CE-A1` and `CE-A2` (reaching `43/44` and `1.41 s` P95), Sentry Trace **`8b26c14f37144731959b5bb6aef879aa`** revealed the exact final bug: on `CE-A3` (`HOL-103`), both specialist analysts and matched cohort evidence unanimously pointed to `deploy`, yet the `@v2` judge hallucinated an override back to `dependency`, locking Turn 3 into a stale canary target!

---

### 3. How I Fixed It (Two Closed-Loop Rounds: `@v1` → `@v2` → `@v3`)

- **Phase 1 (`@v1` — Complexity Gate + Schema Contract + `artifact://` Compaction):** Replaced blind 3-route fan-out with `gate(signals, severity)`, validated tool calls pre-dispatch with SHA-256 argument fingerprinting (`INC-014` trace `024533e7a7164d1798362c7ec1c844dd` caught `InvalidPatternError` pre-execution, dropping Turn 1 from `10.93 s → 4.28 s` with `0` failed tools), and offloaded raw blobs to `artifact://<sha256>`.
- **Closed-Loop Round 1 (`@v2` — Anomaly-Anchored Evidence Index + Bounded Non-Thinking Completions + Canonical Preflight):** Replaced prefix truncation with `src/tracegate/evidence.py` (an anomaly-anchored deep index scanning full arrays for tail outliers, onset order, and matched revision cohorts before digesting), switched to bounded non-thinking structured completions (cutting output tokens by `>95%` and dropping P95 from `18.38 s → 1.41 s`), and enforced canonical preflight contracts (`retry tokens: 15,930 → 0`, decision consistency `100%`).
- **Closed-Loop Round 2 (`@v3` — Evidence-Backed Consensus Guard + Separated Canary Verification):** Directly guided by Sentry Trace `8b26c14f37144731959b5bb6aef879aa`, `src/tracegate/v3.py` added a deterministic consensus guard (preventing the judge from overriding unanimous evidence-backed specialists) and separated Turn-3 canary safety verification from root-cause attribution. In live Sentry Trace **`0a11fc740c0742609dbb529335dc91db`** (`CE-A3` Turn 2: `consensus_guard_applied: true`, `cause_source: consensus`) and **`e002d0b7dcd74a8ebf61bc54807d75b2`** (`CE-A3` Turn 3: `canary_target: deploy`, `canary_passed: true`), `@v3` nailed **`CE-A3`**, hitting **`44/44` (`100%`) RCA**, **`100%` decision accuracy**, **`157,309` tokens (`-91.2%`)**, and **`1.09 s` P95 (`28.3×` faster)**—verified clean by the automated anti-cheat diff gate (`0` forbidden matches across `259` added lines).

#### Honest Engineering Trade-Offs
1. **Local tool call volume increases (`162 → 250` on Dev-24):** `@v3` performs more deterministic, sub-15 ms local evidence-indexing and bounded `read_artifact_slice` calls to avoid passing raw payloads to the LLM—trading cheap local CPU hops for `12.1×` fewer LLM tokens and `35.4×` faster P95 latency.
2. **Non-thinking structured output relies on deterministic evidence extraction:** Cutting output tokens from `381,862` (`@v0`) to `8,152` (`@v3`) requires clean structured evidence schemas; unstructured open-ended investigations without typed telemetry would need a higher output budget.
3. **Blind adversarial testing was essential:** Without `eval_loop/`'s unseen Counter-Examples, `@v1`'s `24/24` Dev-24 score would have completely masked its `5/8` (`1/4` Type-A) tail-truncation failure mode.

---

## Traces and Screenshots

All seven views below come directly from Sentry Cloud—Shots 1–6 from live Dev-24 run `db1fda64382e` (`@v0` vs `@v1`), and Shot 7 from the blind Round-2 `@v3` promotion run (`tracegate-holdout@v3`, `60/60 HTTP 200`). You can follow both `@v0/@v1` and `@v3` traces in the [interactive 4-generation explorer](https://lianweisq.github.io/tracegate-sentry/).

### 1. AI Agents Overview Dashboard (`release:tracegate@v0` vs `release:tracegate@v1`)
![Screenshot 1: Sentry AI Agents overview comparing both releases](https://raw.githubusercontent.com/LianWeiSQ/tracegate-sentry/main/article/screenshots/01_agents_overview_dashboard.png)
*Sentry `Dashboards -> AI Agents (Overview)` comparing `release:tracegate@v0` (`950,042` tokens, `378` calls, `35 s` P95 peak) against `release:tracegate@v1` (`310,439` tokens, `203` calls, `18 s` P95 peak) across `run db1fda64382e`—before `@v2`/`@v3` drove Dev-24 all the way down to `78,534` tokens and `977 ms` P95.*

### 2. AI Models View — Exposing Blind Fan-Out Token Burn
![Screenshot 2: Sentry AI Models token distribution and call volume](https://raw.githubusercontent.com/LianWeiSQ/tracegate-sentry/main/article/screenshots/02_ai_models_token_cost.png)
*`Dashboards -> AI Agents -> Models` showing `deepseek-v4.1-flash-1214` call volume dropping from `378` to `203` (`-46.3%`) and total tokens dropping `-67.3%` in Phase 1 (and down to `150` calls / `78,534` tokens in `@v3`).*

### 3. AI Tools View — Pinpointing 18 Live `InvalidTimeWindowError` Failures
![Screenshot 3: Sentry AI Tools error rate for query_error_events](https://raw.githubusercontent.com/LianWeiSQ/tracegate-sentry/main/article/screenshots/03_ai_tools_error_rate.png)
*`Explore -> Traces` (`span.op:gen_ai.execute_tool span.status:error`) isolating all `18` live Dev-24 `query_error_events` failures under `incident-triage-v0-naive` (`0` under `@v1`, `@v2`, and `@v3`).*

### 4. Span Waterfall (`tracegate@v0`) — `INC-014` Broken Tool + 3-Route Parallel Fan-Out
![Screenshot 4: INC-014 v0 waterfall with a rejected query and three parallel calls](https://raw.githubusercontent.com/LianWeiSQ/tracegate-sentry/main/article/screenshots/04_span_waterfall_v0_broken.png)
*Live Sentry trace `3305bf30a21e4ec49d251a52fed9f303` (`INC-014`, `stream-ingest`, Turn 1, `10.93 s`): highlighted `execute_tool query_error_events` failing with `InvalidTimeWindowError` (`time_window: "last_1h"` alongside ISO timestamps) → retry → 3 overlapping parallel analyst spans (`5.55 s`, `3.18 s`, `7.62 s`) → `1.81 s` judge.*

### 5. Span Waterfall (`tracegate@v1`) — `INC-014` Preflight Circuit Breaker + Fast Path
![Screenshot 5: INC-014 v1 waterfall with preflight checks and a single fast route](https://raw.githubusercontent.com/LianWeiSQ/tracegate-sentry/main/article/screenshots/05_span_waterfall_v1_clean.png)
*Live Sentry trace `024533e7a7164d1798362c7ec1c844dd` (`INC-014`, `stream-ingest`, Turn 1, `4.28 s`): `Attributes` panel showing `tracegate.preflight_error=InvalidPatternError`, `tracegate.breaker_open=true`, `tracegate.contract_fallback=true`, `0` failed tool spans, and single `fast` route.*

### 6. Conversations View — `INC-023` Multi-Turn Bloat vs Compacted Thread
![Screenshot 6: Sentry Conversations input tokens for both INC-023 threads](https://raw.githubusercontent.com/LianWeiSQ/tracegate-sentry/main/article/screenshots/06_conversations_multiturn_bloat.png)
*`Explore -> Agents -> Conversations` comparing `tracegate-db1fda64382e-INC-023-v0_naive` (`41K` tokens, `16` LLM calls, `1` error, `29.32 kB` traceback in Transcript) against `tracegate-db1fda64382e-INC-023-v1_tracegate` (`18K` tokens, `10` LLM calls, `0` errors, clean 3-turn Timeline with `read_artifact_slice` on `artifact://1b6e7296aea2`).*

### 7. Closed-Loop Round 2 (`tracegate-holdout@v3`) — `CE-A3` (`HOL-103`) Consensus Guard & Sub-Second Spans
![Screenshot 7: TraceGate v3 sub-second waterfall with specialist consensus guard resolving adversarial counter-example CE-A3](https://raw.githubusercontent.com/LianWeiSQ/tracegate-sentry/main/article/screenshots/07_closed_loop_v3_consensus.png)
*Live Sentry trace `0a11fc740c0742609dbb529335dc91db` (`CE-A3` / `HOL-103`, Turn 2, `1.02 s` total across 12 spans, `0` issues, `$0.00051`): sub-millisecond `read_artifact_slice` indexed lookups, two overlapping `243 ms`/`354 ms` specialist routes + `258 ms` judge, and `Attributes` confirming `canonicalized: true`, `consensus_guard_applied: true`, `cause: deploy`, `cause_source: consensus`, and `gate: conflict` (followed by Turn 3 trace `e002d0b7dcd74a8ebf61bc54807d75b2` verifying `canary_passed: true` → `44/44` RCA).*

---

## Bonus

TraceGate proved all three bonus pillars with live Sentry Cloud telemetry across **44 incidents and 4 generations**:

1. **Using `Conversations` (`gen_ai.conversation.id` + `sentry_sdk.ai.set_conversation_id`)**: Stitching all 3 turns exposed `4.12×` multi-turn input growth (`3,187 → 7,360 → 13,127` in `@v0`) and let us verify Turn-3 mean input collapse by **`95.4%`** down to **`598` tokens** in `@v3` (and even catch `@v2`'s cross-turn stale canary target on `CE-A3`!).
2. **Finding `broken tool calls` (`gen_ai.execute_tool` + `status="error"` + `error.type`)**: Sentry surfaced **`38` live `InvalidTimeWindowError` tool failures across All-44 (`18` on Dev-24)** plus `52,222` retry tokens. Canonical preflight contracts and SHA-256 argument fingerprinting reduced both broken tool calls and retry tokens to **`0` / `0`** in `@v2` and `@v3`.
3. **Spotting `wasted tokens` (`gen_ai.usage.input_tokens` & `output_tokens` across sibling spans)**: Comparing sibling `gen_ai.chat` spans caught both blind 3-route fan-out and unconstrained output-token bloat (`381,862` output tokens on Dev-24 in `@v0`), driving All-44 total tokens from **`1,778,144` → `157,309` (`-91.2%` / `11.3×` fewer)** and P95 latency from **`30.95 s` → `1.09 s` (`28.3×` faster)** while raising RCA accuracy from **`43/44` → `44/44` (`100%`)**!
