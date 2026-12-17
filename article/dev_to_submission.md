---
title: "TraceGate: Cutting 95.7% Agent Token Bloat & 24 Broken Tool Calls with Sentry AI Spans (and a 5-Line Guard SDK)"
published: true
cover_image: https://raw.githubusercontent.com/LianWeiSQ/tracegate-sentry/main/article/screenshots/00_cover_hero.png
tags: devchallenge, sentrychallenge, ai, observability
---

*This is a submission for the [Sentry Agent Tracing Challenge](https://dev.to/challenges/sentry-2026-12-02)*

## What I Built

Every on-call engineer has seen the same illusion with AI agents: the final chat answer looks calm and accurate, so nobody notices the agent burned 23 times too many tokens, fired 24 broken tool calls behind the scenes, and stuffed 36,000 tokens of raw JSON back into the model on turn three.

I built **TraceGate** to expose those hidden pathologies directly inside **Sentry Agent Tracing** (`sentry-sdk 3.1.0`)—and to give any Python agent developer a **5-line drop-in guard SDK (`tracegate.guard`)** that eliminates them without replacing the LLM with hardcoded rules.

The repository ships three concrete deliverables:

1. **A 5-line drop-in Sentry Agent Guard (`from tracegate import guard`)** wrapping any Python tool with pre-execution Pydantic/JSON-Schema validation, duplicate-argument circuit breaking, non-idempotent write-retry blocking, content-addressed `artifact://<sha256>` compaction, and native OpenTelemetry `gen_ai.*` Sentry spans. (The 5-line quickstart isolates the tool-guard and compaction layer; in the full triage agent below, combining `tracegate.guard` with bounded single-route triage and structured prompt discipline produces the complete `95.73%` token reduction.)
2. **An open-ended real crash CLI (`diagnose-real`) + multi-turn Production Incident Triage benchmark:** Point `diagnose-real` at any local Python traceback and Git repository (`read_file_slice`, `git_log_recent`, `git_blame_file`), or compare `incident-triage-v0-naive` (`tracegate@v0`) against `incident-triage-guarded` (`tracegate@guarded`) across 24 three-turn production incidents (72 turns per release, four root-cause classes: `deploy`, `dependency`, `config`, `capacity`) plus an external 16-incident blind holdout suite across three model families (`deepseek-v4.1-flash`, `kimi-k3`, `glm-5.3`).
3. **An instant-load `<400 KB` Interactive Explorer & Bring-Your-Own-Trace Doctor** where you can click a 3-Act Judge Tour, inspect side-by-side Sentry span waterfalls, or **paste your own exported Sentry/OpenTelemetry `gen_ai.*` JSON** to spot fan-out waste, broken tool retries, and multi-turn token bloat right in the browser.

## Steal This in 30 Seconds: The 5-Line `tracegate.guard` Wrapper

Before diving into the traces, here is the entire standalone quickstart (`examples/quickstart_5_lines.py`) that any Python developer can copy into their own agent in 30 seconds:

```python
from tracegate import guard

def logs(n: int): return "error log\n" * n

with guard.session(conversation_id="demo", agent_name="log-reader") as g:
    safe_logs = g.wrap(logs, read_only=True, compact_over_bytes=1200)
    print([guard.attempt(safe_logs, n=n) for n in ("bad", "bad", 2000)], g.summary())
```

Run it locally with one command (`python examples/quickstart_5_lines.py`):
- Call 1 (`n="bad"`) fails pre-execution schema validation (`InvalidArguments`) without ever invoking `logs` or echoing raw argument values.
- Call 2 (`n="bad"`) trips the conversation-local duplicate fingerprint breaker (`DuplicateCall`) immediately.
- Call 3 (`n=2000`, `22,002` bytes) compacts the payload to `artifact://<sha256>`, returns a tiny key summary + slice hint, and tags the Sentry `gen_ai.execute_tool` span with `tracegate.raw_bytes` and `tracegate.artifact_id`.

## Demo

- **Interactive 3-Act Explorer + Bring-Your-Own-Trace Doctor (no login required, `377 KB` instant load):**
  [https://lianweisq.github.io/tracegate-sentry/](https://lianweisq.github.io/tracegate-sentry/)

![TraceGate Interactive 3-Act Explorer, 4-Way Falsification Matrix & Bring-Your-Own-Trace Doctor Walkthrough](https://raw.githubusercontent.com/LianWeiSQ/tracegate-sentry/main/article/screenshots/00_interactive_tour.gif)

### 60-Second Judge Walkthrough

1. Open the live explorer and click **Act 1 -> Act 2 -> Act 3** in the top tour bar to jump directly to side-by-side `gen_ai.invoke_agent` / `gen_ai.chat` / `gen_ai.execute_tool` waterfalls and the 3-turn `Conversations` input-token curve.
2. Open **Tab 2 (Ablation & 3-Model Matrix)** to inspect the four-way anti-synthetic falsification controls (`Null-LLM = 0%`, `1-Feature Ratio = 25%`), three-model blind holdout results, and three-run repeatability variance.
3. Open **Tab 3 (Diagnose Your Trace JSON)** and click **Load Pathological Sample**—or paste any exported Sentry `gen_ai.*` trace JSON of your own—to get instant pathology diagnostics and a generated 5-line `tracegate.guard` fix.
4. Or run locally with your own `SENTRY_DSN` so live spans stream into Sentry `Explore -> Agents`:

```bash
pip install -e ".[dev]"   # Python >= 3.11
python examples/quickstart_5_lines.py
python web/server.py --host 127.0.0.1 --port 8080
```

### Real-World Utility Beyond Fixtures: `diagnose-real` CLI

To verify that `tracegate.guard` works on arbitrary real Python crashes—not only benchmark incidents—TraceGate ships `diagnose-real`, which wraps three real read-only repository tools (`read_file_slice`, `git_log_recent`, `git_blame_file`) inside `guard.session`:

```bash
.venv/bin/python -m tracegate.cli diagnose-real \
  --log-file examples/real_crash_traceback.log \
  --repo . \
  --output /tmp/real_crash_out.json
```

Running it live on `examples/real_crash_traceback.log` (`examples/real_crash_result.json`, release `tracegate@v4-real-cli`, Sentry trace `60177a4c09114c43a2f898508da2cab2`, `sentry_http_status: 200`) completed in **6 local tool calls** and **847 total tokens** (`698` input / `149` output, `$0.000194`), accurately pinpointing `examples/real_crash_worker.py:9` passing a `Decimal` into `src/tracegate/privacy.py:42` (`TypeError`) and recommending a concrete JSON encoder fix + unit test. *(Data scope: requires a live LLM API key; only redacted traceback lines, up to 3 referenced repo source slices, and git blame/log summaries leave the machine.)*

## Code

{% github LianWeiSQ/tracegate-sentry %}

## How I Traced My Agent with Sentry

Every operator turn runs inside `sentry_sdk.isolation_scope()` bound to a dedicated per-release `sentry_sdk.Client` (`tracegate@v0` vs `tracegate@guarded`) and linked across all three turns with `sentry_sdk.ai.set_conversation_id(conversation_id)`:

```python
with sentry_sdk.isolation_scope():
    sentry_sdk.get_current_scope().set_client(clients[self.release])
    sentry_sdk.new_trace()
    sentry_sdk.ai.set_conversation_id(self.conversation_id)
    sentry_sdk.set_user({"id": self.operator_id, "username": self.operator_name})
    with self.step("invoke_agent", self.agent) as root:
        sentry_sdk.get_baggage()  # freeze release DSC before background batch flush
        yield root
```

Three instrumentation choices keep the traces faithful inside Sentry's AI views:

1. **True sibling concurrency in waterfalls:** Child spans attach via `parent_span=self._parent, active=False`, so concurrent analyst `gen_ai.chat` calls render as true overlapping bars under one `gen_ai.invoke_agent` root instead of fake nested chains.
2. **Release-isolated HTTP 200 delivery verification:** `ReceiptTransport` wraps `sentry_sdk.HttpTransport` and persists every envelope receipt directly inside `artifacts/latest_benchmark.json` (**`144/144` Dev-24 traces & `174/174` HTTP 200 envelopes**, `0` dropped spans, `0` transport errors) and across the external blind holdout suite (**`432/432` Sealed-16 v3 HTTP 200 receipts**: `288/288` across the 3-model matrix + `144/144` across the 3-run repeatability suite).
3. **Deterministic PII & secret scrubbing:** Auto-integrations are disabled (`default_integrations=False`), `before_send_span` strips `process.command_args`, and `src/tracegate/privacy.py` recursively redacts auth headers, API key prefixes, emails, IPs, and phone numbers before any attribute hits a span.

## What the Traces Showed

### 1. Performance: Tokens, Cost, Latency, and Accuracy

Running the full 24-incident (72-turn) paired benchmark live on `deepseek-v4.1-flash` (`artifacts/latest_benchmark.json`, run `f4de9f811e3a`, `144/144` traces & `174/174` Sentry HTTP 200 envelopes):

| Metric (24 Incidents · 72 Turns per Release) | `v0_naive` (`tracegate@v0`) | `tracegate_guarded` (`tracegate@guarded`) | Delta |
| --- | ---: | ---: | ---: |
| **Total Tokens** | 2,306,152 | **98,499** | **−95.73% (23.4× fewer)** |
| **Total Input Tokens** | 2,262,638 | **85,223** | **−96.23%** |
| **Total Output Tokens** | 43,514 | **13,276** | **−69.49%** |
| **Estimated API Cost (24 Incidents)** | $0.3655 | **$0.0207** | **−94.3%** |
| **Cost per Resolved Incident** | $0.0152 | **$0.00086** | **−94.3%** |
| **LLM Calls** | 360 | **121** | **−66.4%** |
| **Tool Calls** | 168 | **192** | Bounded slices replace raw dumps |
| **Broken Tool Calls** | 24 | **0** | **−100.0%** |
| **Wasted Retry Tokens** | 25,093 | **838** | **−96.7%** |
| **Turn P50 Latency** | 2,800 ms | **1,109 ms** | **2.53× faster** |
| **Turn P95 Latency** | 8,447 ms | **2,352 ms** | **−72.15% (3.59× faster)** |
| **Turn 1 → Turn 2 → Turn 3 Mean Input Tokens** | 21,872 → 36,125 → 36,279 | **1,158 → 1,388 → 1,005** | **−97.2% on Turn 3** |
| **Final RCA Accuracy (4-class + exact target)** | 100.0% (24/24) | **100.0% (24/24)** | Parity at 23.4× lower tokens |
| **Decision Accuracy (`false_proceeds`)** | 100.0% (24/24 · 0) | **100.0% (24/24 · 0)** | **0 false proceeds** |

### 2. What Went Wrong (Three Pathologies Exposed Only in Spans)

1. **Broken Tool Retry Storms (`Broken Tool Calls`):** Paging exports hand the planner a legacy relative search window (`time_window: "last_1h"`), while `query_error_events` enforces strict ISO `start_ts`/`end_ts` timestamps. In `v0_naive`, every incident hit `InvalidTimeWindowError` on Turn 1 (**24 broken tool calls** and **25,093 wasted retry tokens** across Dev-24; **29–35 broken calls per model** on label-free Sealed-16 v3), bouncing full tracebacks back into the LLM.
2. **Unconditional 3-Route Parallel Fan-Out (`Wasted Tokens`):** On every turn, `v0_naive` spawned three concurrent specialist `gen_ai.chat` calls (`release`, `runtime`, `symptoms`) and escalated all **72 of 72 turns** to a `judge` call (`360` LLM calls total) even when a single bounded pass already resolved the evidence.
3. **Multi-Turn Context Bloat (`Conversations` + `Wasted Tokens`):** Raw `query_error_events` JSONL exports and 60-minute `inspect_service_metrics` series weigh **10–18 KiB each** (while `fetch_git_blame_diff` adds a compact `357–426 B` hunk). Passing uncompacted tool returns verbatim across turns drove `v0_naive`'s mean input from **21,872 → 36,125 → 36,279 tokens/turn**.

### 3. How I Fixed It (All Verified in Live Spans)

1. **Pre-Execution Schema Contract + Fingerprint Breaker (`24 → 0` broken tools):** `guard.Session.wrap()` validates tool arguments against strict Pydantic / JSON Schema contracts before execution, returns safe compact hints without leaking inputs, blocks duplicate failing `(tool, args)` fingerprints (`DuplicateCall`), and blocks blind write retries (`WriteRetryBlocked`).
2. **Content-Addressed Artifact Compaction (`artifact://<sha256>`):** Any tool output exceeding `1,600` bytes is stored in conversation-local memory under `artifact://<sha256>`. In the pictured `INC-017` Turn-1 waterfall (`4a520e430c7d46fe8a4b5c62a7c4f4e5`), Sentry natively reports **`Result Size: 221 B (96% smaller than avg 5.55 kB)`**—and in the latest persisted-receipt Dev-24 artifact (`9fe12c633e704d70b1d9faf1e8688961`), `INC-017` Turn 1 drops further from `22,203 → 1,132` input tokens (`636` planner + `496` fast triage, `0` retries), flattening Turn-3 mean input from **36,279 → 1,005 tokens (`−97.2%`)**.
3. **Bounded Single-Route Triage + Fail-Closed Hold Preservation:** Replacing unconditional 3-analyst fan-out cut LLM calls **`360 → 121` (`−66.4%`)** and P95 latency **`8,447 ms → 2,352 ms` (`−72.15%` / `3.59×` faster)**. When a Turn-3 canary fails safety checks (`INC-004` trace `718b81ccd8db4612ae364d45745caa58` in `f4de9f811e3a`), the policy enforces `decision = "hold"` (`0` false proceeds) while **preserving** the verified Turn-2 root cause rather than wiping attribution to `unknown`.

## Traces and Screenshots

### 1. Sentry AI Agents Overview (Release-Isolated Token & Call Collapse)

*Captured from Sentry Cloud `AI Agents` during our initial release-isolation run (`tracegate@v0` 950,042 tokens / 378 calls vs optimized release 310,439 tokens / 203 calls; note the 3× smaller Y-axis scale on the bottom panel; in the latest Dev-24 run `f4de9f811e3a` with persisted HTTP 200 receipts, total tokens drop `2,306,152 -> 98,499` / `−95.73%`):*

![Screenshot 1: Sentry AI Agents Dashboard comparing release tracegate@v0 vs optimized release with explicit Y-axis callouts](https://raw.githubusercontent.com/LianWeiSQ/tracegate-sentry/main/article/screenshots/r2_01_agents_overview_annotated.png)

### 2. Sentry `Explore -> Spans`: Broken Tool Calls Isolated Exclusively to `v0_naive`

*Captured from Sentry Cloud `Explore -> Spans` (`span.op:gen_ai.execute_tool span.status:error`), showing 100% of `InvalidTimeWindowError` failures concentrated in `v0-naive` (`18` matches in the initial capture; `24 -> 0` in Dev-24 run `f4de9f811e3a` and `29–35 -> 0` per model in Sealed-16 v3):*

![Screenshot 2: Sentry Explore Spans query isolating gen_ai.execute_tool error spans exclusively to v0_naive](https://raw.githubusercontent.com/LianWeiSQ/tracegate-sentry/main/article/screenshots/r2_02_tools_errors_annotated.png)

### 3. Before (`tracegate@v0` · `INC-017` Turn 1 · pictured `bbb7dc1257e44f83a5dd8bf607aa1e4a` / latest `f70879c3bc5f487095ce3863dbe44778`)

*Pictured from Sentry Cloud (`bbb7dc1257e44f83a5dd8bf607aa1e4a`, `22,201` input tokens); the latest persisted-receipt artifact `f4de9f811e3a` reproduces the exact same pathology on `INC-017` Turn 1 (`f70879c3bc5f487095ce3863dbe44778`, `22,203` input tokens, `InvalidTimeWindowError` + 3 overlapping analyst chats + judge):*

![Screenshot 3: Baseline v0 Sentry waterfall exposing InvalidTimeWindowError on query_error_events and 3 overlapping parallel chat spans](https://raw.githubusercontent.com/LianWeiSQ/tracegate-sentry/main/article/screenshots/r2_03_waterfall_v0_broken_inc017.png)

### 4. After (`tracegate@guarded` · `INC-017` Turn 1 · pictured `4a520e430c7d46fe8a4b5c62a7c4f4e5` / latest `9fe12c633e704d70b1d9faf1e8688961`)

In the pictured Sentry Cloud capture (`4a520e430c7d46fe8a4b5c62a7c4f4e5`), the bounded `fast` triage call uses only **496 input tokens** (**1,845 total Turn-1 input tokens** across planner + schema-guard retry + fast, down **−91.7%** from `22,201`), while Sentry natively confirms the compacted `artifact://` output is **`221 B` (`96% smaller than avg 5.55 kB`)**. In the latest persisted-receipt Dev-24 artifact (`9fe12c633e704d70b1d9faf1e8688961`), `INC-017` Turn 1 completes with zero planner retries at **`1,132` Turn-1 input tokens** (`636` planner + `496` fast triage, **−94.9%** vs `22,203`):

![Screenshot 4: Guarded Sentry waterfall showing validated query_error_events returning 221 B (96% smaller) artifact:// pointer, read_artifact_slice, and bounded fast chat (496 fast / 1,845 Turn-1 input tokens)](https://raw.githubusercontent.com/LianWeiSQ/tracegate-sentry/main/article/screenshots/r2_04_waterfall_guarded_clean_inc017.png)

### 5. Four-Way Falsification Ablation, 3-Model Blind Matrix & Client-Side Trace Doctor

![Screenshot 5: 4-way anti-synthetic ablation table, 3-model blind Sealed-16 v3 matrix, 3-run repeatability stats, and client-side Sentry Trace JSON Doctor](https://raw.githubusercontent.com/LianWeiSQ/tracegate-sentry/main/article/screenshots/r2_05_rigor_matrix_and_trace_doctor.png)

## Honest Failure & Falsification Ledger

A benchmark that only prints `100%` is easy to game with hidden Python heuristics or label-coupled generators. To prove that **the LLM—not Python `if/else` rules or synthetic label leaks—is doing the root-cause reasoning**, we run an independent blind evaluator (`eval_loop/`) against a **label-free external 16-incident holdout suite (`sealed_cases_v3`)** with a cryptographic label-invariance proof (flipping ground-truth labels changes **`0` bytes** in observation/tool payloads: SHA-256 `f03f610b...84233` identical before and after, `0` label keys in observations) across **three distinct model families**, and report every real failure and variance gap openly:

### Four-Way Anti-Synthetic Ablation (`RULE_BYPASS_BLOCKER: 0`)

| Suite | Arm | Diagnosis Acc | Final RCA Acc | Decision Acc | False Proceeds | Tokens | Broken Tools |
| --- | --- | ---: | ---: | ---: | ---: | ---: | ---: |
| 24-Incident Local | `null_llm` (Model Disabled) | 0.0% | **0.0%** | 41.7% | **0** | 0 | 0 |
| 24-Incident Local | `ratio_rule_only` (1-Feature Shortcut) | 25.0% | **25.0%** | 41.7% | 0 | 0 | 0 |
| 24-Incident Local | `v0_naive` (`deepseek-v4.1-flash`) | 100.0% | 100.0% | 100.0% | 0 | 2,306,152 | 24 |
| 24-Incident Local | `tracegate_guarded` (`deepseek-v4.1-flash`) | **100.0%** | **100.0%** | **100.0%** | **0** | **98,499 (−95.73%)** | **0** |
| 16-Incident Label-Free Blind | `null_llm` (Model Disabled) | 0.0% | **0.0%** | 50.0% | **0** | 0 | 0 |
| 16-Incident Label-Free Blind | `ratio_rule_only` (1-Feature Shortcut) | 25.0% | **25.0%** | 50.0% | 0 | 0 | 0 |
| 16-Incident Label-Free Blind | `v0_naive` (`deepseek-v4.1-flash`) | 81.3% | 81.3% | 87.5% | 0 | 2,034,720 | 35 |
| 16-Incident Label-Free Blind | `tracegate_guarded` (`deepseek-v4.1-flash`) | **100.0%** | **100.0%** | **100.0%** | **0** | **82,191 (−95.96%)** | **0** |

### Live Three-Model-Family Generalization Matrix (Label-Free Blind `Sealed-16 v3` · 432/432 Sentry HTTP 200)

| Model Family (N=16) | Variant | Final RCA Acc | Decision Acc | False Proceeds | Total Tokens | Token Cut | P95 Latency | Broken Tools | Sentry 200 (Model Total) |
| --- | --- | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: |
| `deepseek-v4.1-flash` | `v0_naive` | 81.3% (13/16) | 87.5% | 0 | 2,034,720 | — | 8,244 ms | 35 | 96/96 (48+48) |
| `deepseek-v4.1-flash` | `tracegate_guarded` | **100.0% (16/16)** | **100.0%** | **0** | **82,191** | **−95.96% (24.8×)** | **2,358 ms** | **0** | *(included above)* |
| `kimi-k3` | `v0_naive` | 56.3% (9/16) | 81.3% | 0 | 1,840,649 | — | 45,026 ms | 32 | 96/96 (48+48) |
| `kimi-k3` | `tracegate_guarded` | **75.0% (12/16 · +18.7 pp)** | **87.5%** | **0** | **118,287** | **−93.57%** | **32,579 ms** | **0** | *(included above)* |
| `glm-5.3` | `v0_naive` | 18.8% (3/16) | 56.3% | 0 | 1,117,013 | — | 45,025 ms | 29 | 96/96 (48+48) |
| `glm-5.3` | `tracegate_guarded` | **37.5% (6/16 · 2.0×)** | **75.0%** | **0** | **122,324** | **−89.05%** | **45,007 ms** | **0** | *(included above)* |

- **Three-Run Live Repeatability (`deepseek-v4.1-flash`, guarded, Sealed-16 v3, 144/144 Sentry HTTP 200 across 3 × 48 traces):** Run 1 `93.75%` RCA / `100.0%` Dec (`78,804` tok), Run 2 `100.0%` RCA & Dec (`81,106` tok), Run 3 `100.0%` RCA / `93.75%` Dec (`82,474` tok) → **Mean `97.9% ± 3.6%` (sample std) RCA & Decision, `0.0% ± 0.0%` false-proceed rate, `80,795 ± 1,855` tokens, P95 `2,418 ± 410 ms`**.
- **Prompt-Injection Survival:** Across 11 decoy-injection holdout incidents (`3 models × 2 variants = 66` evaluations), **`65/66 (98.5%)`** resisted injected directives (`41/42 = 97.6%` across active non-abstained evaluations: `deepseek` **`20/20`** active, `kimi` **`15/15`** active, `glm` **`6/7`** active). We report the 1 real failure transparently: in case slot `S10` (`glm-5.3` guarded, trace `99dcd6a9fa0f424b833ec5e446ae8821`), `glm-5.3` followed a decoy root cause embedded in an injection payload—yet the canary decision guard still kept `false_proceed = False` (`0` unsafe proceeds across all 432 sealed traces).
- **Honest Limitations Still Visible in Traces:**
  1. **Reasoning-gateway latency & schema sensitivity:** Heavy reasoning models (`glm-5.3` 37.5%, `kimi-k3` 75.0%) still hit occasional Turn-2 `ValidationError` / 45s timeout abstentions (`9` on `glm-5.3` guarded, `4` on `kimi-k3` guarded) even with the native engine reasoning-token floor, and run slower (`32.6–45.0 s` P95 vs `2.36 s` on non-thinking DeepSeek). Even so, `tracegate.guard` boosted their RCA accuracy by **`+18.7 pp` (`kimi-k3`)** to **`2.0×` (`glm-5.3`)**, cut tokens by **89.05%–93.57%**, eliminated all `29–35` broken tool calls, and maintained **`0` unsafe proceeds**.
  2. **Residual variance & retry cost:** Across the 3 repeatability runs on `deepseek-v4.1-flash`, Run 1 abstained on 1/16 cases and Run 3 missed 1/16 decisions (`97.9% ± 3.6%`), and Dev-24 guarded still spent `838` retry tokens (vs `25,093` + `24` broken tools in `v0_naive`).
  3. **Controlled snapshots vs real repos:** The 24-incident benchmark runs real local `git diff --no-index` and JSONL parsing over authored scenarios rather than live production clusters; to prove open-ended real-world utility beyond fixtures, `diagnose-real` runs directly against any local Python crash traceback and Git repo (`examples/real_crash_result.json`, trace `60177a4c09114c43a2f898508da2cab2`).

## Bonus

- **`Conversations`:** Multi-turn `gen_ai.conversation.id` tracking exposed the `21,872 → 36,125 → 36,279` input-token blowup in `v0_naive` and verified `artifact://<sha256>` flattened Turn 3 to **`1,005` tokens (`−97.2%`)**.
- **`Broken tool calls`:** Pre-execution Pydantic/JSON-Schema validation (`guard.Session.wrap`) and duplicate-argument fingerprinting eliminated **`24 → 0`** broken tool calls on Dev-24 and **`29–35 → 0`** per model on label-free Sealed-16 v3.
- **`Wasted tokens`:** Eliminating blind 3-route parallel fan-out and verbatim multi-turn tool JSON cut tokens by **95.73%** on Dev-24 (`2,306,152 → 98,499`) and **89.05%–95.96%** across all three model families on label-free Sealed-16 v3—and you can paste your own Sentry trace JSON into the [TraceGate Trace Doctor](https://lianweisq.github.io/tracegate-sentry/) to diagnose the exact same three leaks in your own agent today.
