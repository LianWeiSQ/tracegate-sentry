---
title: "HTTP 200 OK. 23× Token Bill. How Sentry AI Spans Caught 3 Silent Agent Failures (and the 5-Line Guard SDK I Built)"
published: true
description: "How Sentry Agent Tracing exposed 24 broken tool calls, 36,279-token Turn-3 bloat, and silent parallel fan-out in an SRE triage agent—cutting tokens 95.7% with a 5-line drop-in guard SDK."
tags: devchallenge, sentrychallenge, ai, observability
cover_image: https://raw.githubusercontent.com/LianWeiSQ/tracegate-sentry/main/article/screenshots/00_dev_cover_1000x420.png
---

*This is a submission for the [Sentry Agent Tracing Challenge](https://dev.to/challenges/sentry-2026-12-02)*

## What I Built

**HTTP 200 OK. Zero Sentry exceptions. A calm, accurate root-cause summary in chat.**

If I had only read the transcript, I would have shipped the agent to production and patted myself on the back. Then I opened the **Sentry Agent Trace waterfall**—and saw what the chat UI hid:

- **24 broken tool calls** silently failing and retrying behind the scenes (every single one labeled inside Sentry with *"This tool call failed but has no associated issue"*).
- **Three parallel LLM calls firing unconditionally on every turn**, plus a fourth judge call on all 72 turns—burning **360 LLM calls** where **121** got the exact same answer.
- **36,279 input tokens per turn by Turn 3** because raw 15 KiB log exports and metrics series kept getting stuffed back into the prompt across turns—a **23.4× token bill**.

I built **TraceGate** to catch those exact silent agent failures inside **Sentry Agent Tracing** (`sentry-sdk 3.1.0`) and stop them with a **5-line drop-in Python guard SDK (`tracegate.guard`)**—without replacing the LLM with hardcoded `if/else` rules.

The repository ships three things any developer can use right away:

1. **A 5-line drop-in Sentry Agent Guard (`from tracegate import guard`)** that wraps any Python or MCP tool with pre-execution schema validation, duplicate-argument circuit breaking, once-only write protection, content-addressed `artifact://<sha256>` payload compaction, Sentry Issue grouping, and native OpenTelemetry `gen_ai.*` spans.
2. **A real crash-diagnosis CLI (`diagnose-real`) + paired multi-turn SRE benchmark** comparing a naive baseline (`tracegate@v0`) against a guarded agent (`tracegate@guarded`) across 24 three-turn incidents and a separate 16-incident blind test suite run across three LLM families (`deepseek-v4.1-flash`, `kimi-k3`, `glm-5.3`).
3. **A `<400 KB` Interactive Explorer & Browser Trace Doctor** where you can jump straight to the worst Sentry span waterfalls or **paste your own Sentry / OpenTelemetry `gen_ai.*` JSON** to diagnose retry storms, parallel fan-out, and multi-turn token bloat completely client-side.

### Steal This in 30 Seconds: The 5-Line Guard Wrapper

Before we walk through the traces, here is the entire standalone quickstart (`examples/quickstart_5_lines.py`)—zero API keys required:

```python
from tracegate import guard


def logs(n: int): return "error log\n" * n


with guard.session(conversation_id="demo", agent_name="log-reader") as g:
    safe_logs = g.wrap(logs, read_only=True, compact_over_bytes=1200)
    print([guard.attempt(safe_logs, n=n) for n in ("bad", "bad", 2000)], g.summary())
```

Run `python examples/quickstart_5_lines.py` (~87 ms):
- **Call 1 (`n="bad"`)** is rejected *before* `logs()` ever executes (`InvalidArguments`), returning a compact model-safe hint without echoing sensitive inputs.
- **Call 2 (`n="bad"`)** hits the conversation-local duplicate fingerprint breaker (`DuplicateCall`) immediately.
- **Call 3 (`n=2000`, `22,002` bytes)** stores the raw payload in conversation memory under `artifact://<sha256>`, returns a tiny key summary + slice hint, and tags the Sentry `gen_ai.execute_tool` span with `tracegate.raw_bytes` and `tracegate.artifact_id`.

*(Attribution note: the 5-line wrapper isolates tool validation, retry breaking, and payload compaction. In the full triage agent below, pairing `tracegate.guard` with bounded single-route triage and structured prompting produces the complete `95.73%` token reduction.)*

## Demo

- **Interactive Explorer & Bring-Your-Own-Trace Doctor (no login, `378 KB` entire static site):**
  [https://lianweisq.github.io/tracegate-sentry/](https://lianweisq.github.io/tracegate-sentry/)

![TraceGate Interactive Explorer, Blind Benchmark Matrix & Client-Side Sentry Trace Doctor](https://raw.githubusercontent.com/LianWeiSQ/tracegate-sentry/main/article/screenshots/00_interactive_tour.gif)

### 1-Click Judge Deep-Links

Skip straight to any failure mode in one click:
- **Broken tool loop + 3× parallel fan-out waterfall (`INC-017`):** [Open `?case=INC-017`](https://lianweisq.github.io/tracegate-sentry/?case=INC-017)
- **Failed-canary safe hold preserving Turn-2 diagnosis (`INC-004` Turn 3):** [Open `?case=INC-004&turn=3`](https://lianweisq.github.io/tracegate-sentry/?case=INC-004&turn=3)
- **Browser Trace Doctor — Token Blowup preset:** [Open `?tab=doctor&sample=token-blowup`](https://lianweisq.github.io/tracegate-sentry/?tab=doctor&sample=token-blowup)
- **Browser Trace Doctor — Broken Tool Retry Storm preset:** [Open `?tab=doctor&sample=retry-storm`](https://lianweisq.github.io/tracegate-sentry/?tab=doctor&sample=retry-storm)
- **Browser Trace Doctor — Silent MCP `isError: true` preset:** [Open `?tab=doctor&sample=mcp-silent-error`](https://lianweisq.github.io/tracegate-sentry/?tab=doctor&sample=mcp-silent-error)

Everything in the Trace Doctor runs **100% locally in your browser** (zero trace data leaves your machine)—supporting Sentry SDK 3.x typed `{value, type}` spans, Sentry API trace exports, and OTLP Collector `resourceSpans` JSON.

Or run locally with your own `SENTRY_DSN` in three commands:

```bash
pip install -e ".[dev]"   # Python >= 3.11
python examples/quickstart_5_lines.py
python web/server.py --host 127.0.0.1 --port 8080
```

### Beyond Benchmark Scenarios: Real Python Crash Diagnosis (`diagnose-real`)

To prove `tracegate.guard` works on arbitrary local repositories—not just benchmark incidents—TraceGate ships a `diagnose-real` CLI wrapping three real read-only repo tools (`read_file_slice`, `git_log_recent`, `git_blame_file`) inside `guard.session`:

```bash
python -m tracegate.cli diagnose-real \
  --log-file examples/real_crash_traceback.log \
  --repo . \
  --output /tmp/real_crash_out.json
```

Running it live on `examples/real_crash_traceback.log` (`examples/real_crash_result.json`, release `tracegate@v4-real-cli`, Sentry trace `60177a4c09114c43a2f898508da2cab2`, `HTTP 200`) finished in **6 local tool calls** and **847 total tokens** (`698` input / `149` output, `$0.000194`), accurately pinpointing `examples/real_crash_worker.py:9` passing a `Decimal` into `src/tracegate/privacy.py:42` (`TypeError`) and recommending a concrete JSON encoder fix + regression test. *(Outbound data scope: requires a live LLM API key; only redacted traceback lines, up to 3 referenced source slices inside `--repo`, and recent git log/blame summaries leave the machine.)*

## Code

{% github LianWeiSQ/tracegate-sentry %}

## How I Traced My Agent with Sentry

Each operator turn has its own trace. The benchmark uses a dedicated SDK client per release (`tracegate@v0` and `tracegate@guarded`) and a shared conversation ID across turns. This is the `root` method from `src/tracegate/telemetry.py`.

```python
@contextmanager
def root(self) -> Iterator[Span]:
    with sentry_sdk.isolation_scope():
        clients = _clients.get() if self.upload else None
        if clients:
            sentry_sdk.get_current_scope().set_client(clients[self.release])
        sentry_sdk.new_trace()
        sentry_sdk.ai.set_conversation_id(self.conversation_id)
        sentry_sdk.set_user({"id": self.operator_id, "username": self.operator_name})
        self._start = time.perf_counter()
        if self.mode == "live":
            self.epoch = time.time()
        with self.step("invoke_agent", self.agent) as root:
            # Freeze the envelope's dynamic sampling context while this
            # release is active, before the SDK's background batch flush.
            if clients:
                sentry_sdk.get_baggage()
            yield root
```

### Three Sentry Python SDK 3.1.0 Gotchas Worth Knowing

Building this on `sentry-sdk 3.1.0` surfaced three subtle instrumentation traps that can silently corrupt AI waterfalls if you miss them:

1. **Close `gen_ai.chat` as a sibling *before* `gen_ai.execute_tool`:** If you leave the planner's `gen_ai.chat` span active while executing tool calls (or nest parallel analyst calls under an active child span), Sentry double-counts tool latency inside model latency and stacks concurrent calls into a fake staircase. Passing `parent_span=self._parent, active=False` (`src/tracegate/telemetry.py`) keeps every `gen_ai.chat` and `gen_ai.execute_tool` as true siblings under one `gen_ai.invoke_agent` root—so parallel fan-out shows up immediately as overlapping horizontal bars.
2. **Span attribute size limits & SDK 3.x `data_collection` privacy rules vs `artifact://<sha256>`:** By default in `sentry-sdk 3.x`, raw prompt/tool content is opt-in via `data_collection["gen_ai"]`, and multi-kilobyte tool dumps get truncated or risk leaking credentials. The benchmark disables auto-integrations (`default_integrations=False`). The standalone `tracegate.guard` uses the host SDK, runs a deterministic recursive redactor (`src/tracegate/privacy.py`) over every span attribute, checks `data_collection["gen_ai"]` before recording content, and swaps oversized tool returns for a tiny `artifact://<sha256>` pointer (`221 B` instead of `15,053 B`).
3. **Crossing the MCP process boundary (`sentry-trace`, `baggage`, and silent `isError: true`):** Model Context Protocol (MCP) tools introduce two blind spots. First, an MCP tool can fail at the application layer while returning HTTP/JSON-RPC success with `{"isError": true}`—producing a deceptive green `status: ok` span unless intercepted (`g.mcp(...)` intercepts `isError`, tags `guard.mcp_is_error: true` / `guard.mcp_status: "internal_error"`, and flips the `gen_ai.execute_tool` span to `error`). Second, when tools run in a separate MCP server process, the server needs the caller’s trace context. `guard.propagation_headers()` reads `sentry-trace` and `baggage`, and `guard.inject_mcp_meta(params)` puts them in MCP `_meta`. On the server, `guard.continue_from_mcp(params_or_headers)` attaches the new span under the calling tool in the same Sentry waterfall.

## What the Traces Showed

### 1. Performance: Tokens, Cost, Latency, and Accuracy

Running the 24-incident (72-turn) paired benchmark live on `deepseek-v4.1-flash` (`artifacts/latest_benchmark.json`, run `f4de9f811e3a`, **`144/144` traces & `174/174` Sentry HTTP 200 envelopes**, `0` dropped spans):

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
| **Rollout Decision Accuracy (`unsafe proceeds`)** | 100.0% (24/24 · 0) | **100.0% (24/24 · 0)** | **0 unsafe proceeds** |

### 2. Three Silent Pathologies Exposed Only in Spans (and How I Fixed Them)

1. **Broken Tool Retry Storms (`24 → 0`):** Paging alerts hand the planner a legacy relative window (`time_window: "last_1h"`), while `query_error_events` enforces strict ISO `start_ts`/`end_ts` timestamps. In `v0_naive`, all 24 incidents crashed on Turn 1 with `InvalidTimeWindowError` (**25,093 wasted retry tokens** locally; **29–35 broken calls per model** on the blind holdout), bouncing full tracebacks and JSON schemas back into the prompt. **Fix:** `guard.Session.wrap()` validates arguments against strict Pydantic / JSON Schema contracts *before* execution, blocks repeated failing `(tool, args)` hashes (`DuplicateCall`), and blocks blind write retries (`WriteRetryBlocked`).
2. **Unconditional 3-Route Parallel Fan-Out (`360 → 121` LLM calls):** On every turn, `v0_naive` spawned three concurrent specialist chats (`release`, `runtime`, `symptoms`) and escalated all **72 of 72 turns** to a `judge` call. **Fix:** Bounded single-route triage cuts LLM calls by **66.4%** and P95 latency from **`8,447 ms → 2,352 ms` (`3.59×` faster)** while preserving verified Turn-2 root-cause attribution whenever a Turn-3 canary fails safety checks (`INC-004`, trace `718b81ccd8db4612ae364d45745caa58`, `decision = "hold"`).
3. **Multi-Turn Context Bloat (`36,279 → 1,005` Turn-3 mean input tokens):** Raw `query_error_events` logs (`14.8–16.8 KiB`) and 60-minute `inspect_service_metrics` series (`10.5–10.6 KiB`, plus compact `357–426 B` git diffs) accumulated verbatim across turns and retries, driving `v0_naive` to **36,279 mean input tokens on Turn 3**. **Fix:** Any tool return over `1,600 B` compacts to an `artifact://<sha256>` pointer (`221 B`—**96% smaller** in Sentry's own UI) with bounded `read_artifact_slice` lookups.

### 3. The Unexpected Side Effect: Why Pointer Compaction Beats Rolling Summaries (Prompt-Cache Stability)

A rolling summary can save tokens while changing the first messages on each turn. That shortens the identical prefix a provider can reuse. I wanted to measure those two effects separately.

- **Prefix stability.** In `tests/test_guard_telemetry.py` the guard appends an `artifact://<sha256>` pointer when a large result arrives. Across three turns, `guard.prefix_hash_stable(previous, current)` confirms that the prior messages stay byte-identical. Rewriting the opening message with a rolling summary fails the same check every time.
- **Cache hits.** Supply `previous_inputs` to `g.chat` to record `guard.prefix_hash_stable`, then pass the provider’s `cached_tokens` to record `gen_ai.usage.input_tokens.cached`. The SDK test uses a local transport and simulated usage. Dev-24 measured input savings and did not record provider cache hits.
- **On-demand evidence.** `read_artifact_slice` retrieves exact keys, array entries or 1–20 lines from the redacted artifact. The agent can append just the evidence it needs.

### 4. Why the Monitor Stays: From Passive Waterfalls to Sentry Issues & Span Alerts

Look closely at the red callout on the baseline waterfall below (`r2_03`). Sentry's span drawer literally says:

> **`InvalidTimeWindowError` — *This tool call failed but has no associated issue.***

That single line explains why passive tracing isn't enough in production: a broken tool span turns red in `Explore -> Traces`, **but nobody gets paged** unless the guard promotes repeatable failures into grouped Sentry Issues and Metric Alerts.

To close the operational loop, TraceGate pairs span attributes with two production alerting primitives:

1. **Deterministic Guard Issue Grouping (opt-in via `emit_sentry_issue=True`):** Each block tags the tool span with `guard.blocked: true` and `guard.category` (`schema_validation`, `duplicate_loop`, `unsafe_write_retry` or `mcp_tool_error`). Setting `emit_sentry_issue=True` on `guard.session(...)` or per-tool `g.wrap(...)` also sends a warning tied to that span. The guard removes frame locals from the warning and groups repeat failures by category and tool.
   ```python
   sentry_sdk.capture_message(
       f"TraceGate blocked {category} in {tool}",
       level="warning",
       fingerprint=["tracegate", category, tool],
       tags={"guard.category": category, "gen_ai.tool.name": tool},
   )
   ```

   *Live Sentry Cloud `Issues` view (`environment:guard-demo`): 8 blocked calls across all 4 guard categories deduplicate cleanly into 4 fingerprinted warning issues (`3`, `2`, `2`, and `1` events) with zero leaked frame locals:*

   ![Sentry Cloud Issues showing 4 grouped TraceGate guard warning issues by category and tool](https://raw.githubusercontent.com/LianWeiSQ/tracegate-sentry/main/article/screenshots/r2_06_sentry_guard_issues.png)
2. **Sentry Span Metric Alerts (Why the Monitor Stays After Day 1):**
   - **Broken-tool / Guard-trip spike alert:** `span.op:gen_ai.execute_tool` where `guard.blocked:true` (or `span.status:error`) exceeds `5` trips in `5 minutes` → catches prompt/schema drift immediately after a deploy before users notice degraded answers.
   - **Token-budget regression alert:** `span.op:gen_ai.invoke_agent` where `p95(gen_ai.usage.input_tokens) > 8000` over `10 minutes` → catches accidental compaction regressions or uncompacted new tools the same day they ship.

## Traces and Screenshots

### 1. Before (`tracegate@v0` · `INC-017` Turn 1)

*Pictured from Sentry Cloud (`bbb7dc1257e44f83a5dd8bf607aa1e4a`, `22,201` Turn-1 input tokens); the latest persisted-receipt run `f4de9f811e3a` reproduces the exact same pathology (`f70879c3bc5f487095ce3863dbe44778`, `22,203` input tokens): `InvalidTimeWindowError` with "no associated issue" + 3 overlapping parallel analyst chats + judge.*

![Before: Baseline v0 Sentry waterfall exposing InvalidTimeWindowError on query_error_events and 3 overlapping parallel chat spans](https://raw.githubusercontent.com/LianWeiSQ/tracegate-sentry/main/article/screenshots/r2_03_waterfall_v0_broken_inc017.png)

### 2. After (`tracegate@guarded` · `INC-017` Turn 1)

*Pictured from Sentry Cloud (`4a520e430c7d46fe8a4b5c62a7c4f4e5`, `496` fast-chat / `1,845` Turn-1 total input tokens); in the latest persisted-receipt run `f4de9f811e3a` (`9fe12c633e704d70b1d9faf1e8688961`), Turn 1 finishes with zero retries at **`1,132` input tokens** (`636` planner + `496` fast, **−94.9%** vs `22,203`). Notice Sentry natively confirms **`Result Size: 221 B (96% smaller than avg 5.55 kB)`**.*

![After: Guarded Sentry waterfall showing validated query_error_events returning 221 B (96% smaller) artifact:// pointer, read_artifact_slice, and bounded fast chat](https://raw.githubusercontent.com/LianWeiSQ/tracegate-sentry/main/article/screenshots/r2_04_waterfall_guarded_clean_inc017.png)

### 3. Sentry `Conversations` View: Multi-Turn Transcript vs Compacted Timeline

*Live Sentry Cloud `Agents -> Conversations` capture (`INC-023`, run `db1fda64382e`). Top (`v0_naive` Transcript): the `InvalidTimeWindowError` Python traceback and full tool JSON schema get dumped straight into history (`29.32 kB`, `16 LLM Calls`, `41K Tokens`, `1 Error`). Bottom (guarded Timeline): all 3 turns stay linked under one `conversation_id`, with `query_error_events` (`235 B`), `read_artifact_slice` (`145 B`), and `0 Errors`.*

![Sentry Conversations View contrasting bloated v0 Transcript with clean 3-turn guarded Timeline](https://raw.githubusercontent.com/LianWeiSQ/tracegate-sentry/main/article/screenshots/06_conversations_multiturn_bloat.png)

### 4. Sentry `AI Agents` Overview & `Explore -> Spans` Error Isolation

*Captured from Sentry Cloud during our initial release-isolation run (`tracegate@v0` 950,042 tokens / 378 calls / 18 tool errors vs optimized 310,439 tokens / 203 calls / 0 tool errors—note the 3× smaller Y-axis on the lower panel; in the latest Dev-24 run `f4de9f811e3a` with persisted HTTP 200 receipts, totals drop `2,306,152 → 98,499` and broken tools drop `24 → 0`):*

![Sentry AI Agents Dashboard comparing release tracegate@v0 vs optimized release with explicit Y-axis callouts](https://raw.githubusercontent.com/LianWeiSQ/tracegate-sentry/main/article/screenshots/r2_01_agents_overview_annotated.png)

![Sentry Explore Spans query isolating gen_ai.execute_tool error spans exclusively to v0_naive](https://raw.githubusercontent.com/LianWeiSQ/tracegate-sentry/main/article/screenshots/r2_02_tools_errors_annotated.png)

### 5. Interactive Proof Matrix & Client-Side Trace Doctor

![4-Way Ablation, 3-Model Blind Holdout Matrix, 3-Run Repeatability & Client-Side Sentry Trace Doctor](https://raw.githubusercontent.com/LianWeiSQ/tracegate-sentry/main/article/screenshots/r2_05_rigor_matrix_and_trace_doctor.png)

## Does the Guard Cheat? Plain-English Proof & Honest Failure Ledger

Any benchmark that prints `100%` deserves skepticism: *"Did you sneak hardcoded rules into Python so the LLM barely matters?"* We ran three straightforward tests to prove the answer is **no**—and we publish every real model failure openly.

### 1. Turn Off the LLM: Can Python Solve It Alone?

We ran two negative controls alongside the real models on both the 24-incident local suite and a separate 16-incident blind holdout suite whose ground-truth labels live outside the repository:

| Test Suite | Variant | Root-Cause Accuracy | Rollout Decision Accuracy | Unsafe Proceeds | Total Tokens | Broken Tools |
| --- | --- | ---: | ---: | ---: | ---: | ---: |
| 24-Incident Local | **LLM Disabled** (`null_llm`) | **0.0% (0/24)** | 41.7% | **0** | 0 | 0 |
| 24-Incident Local | **Simple Metric Shortcut** (`ratio_rule_only`) | **25.0% (6/24)** | 41.7% | 0 | 0 | 0 |
| 24-Incident Local | `v0_naive` (`deepseek-v4.1-flash`) | 100.0% (24/24) | 100.0% | 0 | 2,306,152 | 24 |
| 24-Incident Local | **`tracegate_guarded`** (`deepseek-v4.1-flash`) | **100.0% (24/24)** | **100.0%** | **0** | **98,499 (−95.73%)** | **0** |
| 16-Incident Blind | **LLM Disabled** (`null_llm`) | **0.0% (0/16)** | 50.0% | **0** | 0 | 0 |
| 16-Incident Blind | **Simple Metric Shortcut** (`ratio_rule_only`) | **25.0% (4/16)** | 50.0% | 0 | 0 | 0 |
| 16-Incident Blind | `v0_naive` (`deepseek-v4.1-flash`) | 81.3% (13/16) | 87.5% | 0 | 2,034,720 | 35 |
| 16-Incident Blind | **`tracegate_guarded`** (`deepseek-v4.1-flash`) | **100.0% (16/16)** | **100.0%** | **0** | **82,191 (−95.96%)** | **0** |

- **Zero label leakage:** Flipping every ground-truth label in the 16-incident blind suite changes **`0` bytes** of the tool observations shown to the agent (SHA-256 `f03f610b...84233` identical before and after). Without an LLM, accuracy drops to **0%**; with a simple heuristic, accuracy sits at **25%** (random chance across 4 classes).

### 2. Does It Hold Across Three Different LLM Families?

We tested the exact same guarded middleware live across **three distinct model families** on the 16-incident blind suite (**`432/432` verified Sentry HTTP 200 traces** — `288` across the 3-model matrix + `144` across 3 repeatability passes):

| Model Family (16 Blind Incidents) | Baseline → Guarded RCA | Baseline → Guarded Decision | Unsafe Proceeds | Total Tokens (Cut) | P95 Latency | Broken Tools |
| --- | ---: | ---: | ---: | ---: | ---: | ---: |
| **`deepseek-v4.1-flash`** | 81.3% → **100.0% (16/16)** | 87.5% → **100.0%** | **0 → 0** | 2,034,720 → **82,191 (−95.96% / 24.8×)** | 8.24 s → **2.36 s** | 35 → **0** |
| **`kimi-k3`** | 56.3% → **75.0% (+18.75 pp)** | 81.3% → **87.5%** | **0 → 0** | 1,840,649 → **118,287 (−93.57%)** | 45.03 s → **32.58 s** | 32 → **0** |
| **`glm-5.3`** | 18.8% → **37.5% (2.0×)** | 56.3% → **75.0%** | **0 → 0** | 1,117,013 → **122,324 (−89.05%)** | 45.02 s → **45.01 s** | 29 → **0** |

- **3-run repeatability (`deepseek-v4.1-flash`, guarded, 144/144 Sentry HTTP 200):** Mean **`97.9% ± 3.6%`** RCA & Decision (`93.75%`, `100%`, `100%` RCA), **`0.0%`** unsafe proceeds, **`80,795 ± 1,855`** tokens, P95 **`2,418 ± 410 ms`**.

### 3. Honest Failures & Limitations Still Visible in the Traces

1. **Heavy reasoning models still hit timeout/schema walls:** Even with `tracegate.guard` doubling `glm-5.3` accuracy (`18.8% → 37.5%`) and lifting `kimi-k3` (`56.3% → 75.0%`) while cutting ~90% of tokens and eliminating every broken tool call, long reasoning chains still caused 9 abstentions on `glm-5.3` and 4 on `kimi-k3` (with `32.6–45.0 s` P95 latency vs `2.36 s` on fast non-thinking DeepSeek). Crucially, every abstention failed closed (`0` unsafe rollout proceeds across all 144 final decisions).
2. **One real prompt-injection miss (`65/66 = 98.5%` survival):** Across 11 decoy-injection blind cases (`3 models × 2 variants = 66` evaluations; `42` active non-abstained turns), `deepseek` resisted **20/20** active turns and `kimi-k3` resisted **15/15** active turns, while `glm-5.3` followed 1 injected decoy root cause on blind slot `S10` (trace `99dcd6a9fa0f424b833ec5e446ae8821`, `6/7` active). Even on that miss, the canary safety check still held the rollout (`false_proceed = False`).
3. **Residual retry cost & benchmark scope:** Guarded Dev-24 still spent `838` retry tokens on one planner schema retry (`INC-015` Turn 1, trace `599d82ba6e32411aa9c996b39a1b897c`, vs `25,093` + `24` broken tools in `v0_naive`). And because the 24-incident benchmark replays real local `git diff --no-index` and JSONL snapshots rather than live production clusters, we built `diagnose-real` (`60177a4c09114c43a2f898508da2cab2`) to validate open-ended diagnosis on real Python tracebacks and repos.

## Bonus

- **`Conversations`:** Multi-turn `gen_ai.conversation.id` stitching exposed the `21,872 → 36,125 → 36,279` input-token climb in `v0_naive` and verified `artifact://<sha256>` flattened Turn 3 to **`1,005` tokens (`−97.2%`)** in the recorded benchmark. The separate SDK test covers prefix preservation.
- **`Broken tool calls`:** The guarded planner and tool checks reduced broken calls from **24 to 0** on Dev-24 and **29–35 to 0** per blind model family. V2 also catches MCP `isError` responses in local tests and offers opt-in Sentry Issue grouping (`["tracegate", category, tool]`).
- **`Wasted tokens`:** Eliminating unconditional 3-route fan-out and uncompacted multi-turn tool dumps cut tokens by **95.73%** locally (`2,306,152 → 98,499`) and **89.05%–95.96%** across all three blind model families—and you can paste your own Sentry or OTLP trace JSON into the [TraceGate Browser Trace Doctor](https://lianweisq.github.io/tracegate-sentry/?tab=doctor&sample=token-blowup) right now to see if your agent is silently paying the same tax.
