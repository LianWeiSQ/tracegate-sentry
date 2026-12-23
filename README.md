# TraceGate

**TraceGate V2** traces Python agents across model calls and MCP tools. A five-line wrapper validates arguments, blocks duplicate calls and replaces large results with pointers. [Read the V2 walkthrough](article/dev_to_post_v2.md).

Both agents solved all 24 benchmark incidents. Only the trace showed that the baseline made **24 broken tool calls** and consumed **2,306,152 tokens**. With stricter planning, bounded routing and the guard, the second agent used **98,499 tokens** and made **zero broken tool calls**.

### Try a trace without a login

| Explorer | Trace Doctor |
| --- | --- |
| [Compare the failed first lookup](https://lianweisq.github.io/tracegate-sentry/?case=INC-017) | [36k token dump](https://lianweisq.github.io/tracegate-sentry/?tab=doctor&sample=token-blowup) |
| [See a failed canary preserve the diagnosis](https://lianweisq.github.io/tracegate-sentry/?case=INC-004&turn=3) | [Broken tool loop](https://lianweisq.github.io/tracegate-sentry/?tab=doctor&sample=retry-storm) |
| [Inspect the three-model results](https://lianweisq.github.io/tracegate-sentry/?view=rigor) | [Silent MCP failure behind HTTP 200](https://lianweisq.github.io/tracegate-sentry/?tab=doctor&sample=mcp-silent-error) |

The [static site](https://lianweisq.github.io/tracegate-sentry/) totals **378 KB** (387,128 B), including the **269 KB** sample (275,518 B). The browser expands shared attribute names locally. Pasted traces stay in your browser.

---

## 30-Second Quickstart (5 Lines, Python >= 3.11, Zero API Keys Required)

Install the development dependencies and run [the standalone guard example](examples/quickstart_5_lines.py).

```bash
pip install -e ".[dev]"
python examples/quickstart_5_lines.py
```

```python
from tracegate import guard


def logs(n: int): return "error log\n" * n


with guard.session(conversation_id="demo", agent_name="log-reader") as g:
    safe_logs = g.wrap(logs, read_only=True, compact_over_bytes=1200)
    print([guard.attempt(safe_logs, n=n) for n in ("bad", "bad", 2000)], g.summary())
```

The wrapper performs three checks locally and records them on `gen_ai.execute_tool` spans when the host initializes Sentry.
1. **Pre-execution schema validation** (`InvalidArguments`) without echoing raw sensitive inputs.
2. **Duplicate-argument circuit breaking** (`DuplicateCall`) and non-idempotent write retry blocking (`WriteRetryBlocked`).
3. **Content-addressed `artifact://<sha256>` compaction** for large tool outputs with bounded `read_artifact_slice` lookups.

## Trace an MCP call with V2

Initialize Sentry in each process. The guard uses the existing SDK client. Given an initialized Python MCP client and a tool from its listing, run this inside an async function.

```python
from tracegate import guard

with guard.session(conversation_id=cid, agent_name="triage", emit_sentry_issue=True) as g:
    lookup = g.mcp(client, tool_definition, read_only=True)
    result = await lookup(**arguments)
```

- **Keep one trace across processes.** With a compatible Python client, `g.mcp` passes trace headers through `meta`. For a custom transport, call `guard.inject_mcp_meta(params)` inside the wrapped tool, or use `guard.propagation_headers()` for HTTP. Only forward `sentry-trace` and `baggage` to trusted services. On the server, wrap dispatch in `with guard.continue_from_mcp(params_or_headers):` to attach the server span beneath the caller's tool span.
- **Catch silent failures.** An MCP `isError` value of `true`, `1` or a case-insensitive `"true"` raises `guard.MCPToolError` even after HTTP 200. Sentry SDK 3.1 records `status=error`, `guard.mcp_is_error=true` and `guard.mcp_status=internal_error`.
- **Group blocked calls.** Filter on `guard.blocked:true` and `guard.category`. Set `emit_sentry_issue=True` on the session or a tool to send a warning with `fingerprint=["tracegate", category, tool]`. The warning excludes stack frames and their locals. Categories are `schema_validation`, `duplicate_loop`, `unsafe_write_retry` and `mcp_tool_error`. Issue emission defaults to off.
- **Check the prompt prefix.** Append the `artifact://` pointer to history and compare `guard.prefix_hash_stable(previous, current)`. Supply `previous_inputs=previous` and `inputs=current` to `g.chat` for the span flag. Record provider-reported `cached_tokens` in the usage dict to populate `gen_ai.usage.input_tokens.cached`. A stable prefix makes reuse possible. Only the provider can confirm a hit.

The [SDK tests](tests/test_guard_telemetry.py) use a separate Python process and an in-memory Sentry transport. They also compare append-only pointers with rewritten summaries. The archived benchmark below measures the paired triage strategies.

---

## Verified Live Benchmark Results (`sentry-sdk 3.1.0` · Sentry Cloud HTTP 200)

### 1. Four-Way Anti-Synthetic Ablation (`Dev-24`, `deepseek-v4.1-flash`, `artifacts/latest_benchmark.json`)

| Metric (24 Incidents · 72 Turns per Arm) | `null_llm` (Control) | `ratio_rule_only` (Control) | `v0_naive` (`tracegate@v0`) | `tracegate_guarded` (`tracegate@guarded`) |
| --- | ---: | ---: | ---: | ---: |
| **Turn-2 Diagnosis Accuracy** | 0.0% (0/24) | 25.0% (6/24) | 100.0% (24/24) | **100.0% (24/24)** |
| **Final Turn-3 RCA Accuracy** | 0.0% (0/24) | 25.0% (6/24) | 100.0% (24/24) | **100.0% (24/24)** |
| **Decision Accuracy (`false_proceeds`)** | 41.7% (0) | 41.7% (0) | 100.0% (0) | **100.0% (0)** |
| **Total Tokens** | 0 | 0 | 2,306,152 | **98,499 (−95.73%)** |
| **Estimated Cost (24 Incidents)** | $0.0000 | $0.0000 | $0.3655 | **$0.0207 (−94.3%)** |
| **LLM Calls** | 0 | 0 | 360 | **121 (−66.4%)** |
| **Tool Calls (Broken Tool Calls)** | 0 (0) | 48 (0) | 168 (24) | **192 (0 · −100%)** |
| **Wasted Retry Tokens** | 0 | 0 | 25,093 | **838 (−96.7%)** |
| **Turn P50 / P95 Latency** | 0.1 ms / 0.6 ms | 0.1 ms / 58.4 ms | 2,800 ms / 8,447 ms | **1,109 ms / 2,352 ms (−72.15% P95)** |
| **Turn 1 → 2 → 3 Mean Input Tokens** | 0 → 0 → 0 | 0 → 0 → 0 | 21,872 → 36,125 → 36,279 | **1,158 → 1,388 → 1,005** |
| **Persisted Sentry HTTP 200 Receipts** | offline | offline | 72/72 traces (99/99 env) | **72/72 traces (75/75 env · 144/144 traces, 174/174 env total)** |

### 2. Three-Model-Family Label-Free Blind Holdout (`Sealed-16 v3` · `eval_loop/rounds/r3_cross_model_summary.json` · 432/432 Sentry 200)

| Model Family (N=16) | Variant | Final RCA Acc | Decision Acc | False Proceeds | Total Tokens | Token Cut | P95 Latency | Broken Tools |
| --- | --- | ---: | ---: | ---: | ---: | ---: | ---: | ---: |
| `deepseek-v4.1-flash` | `v0_naive` → `tracegate_guarded` | 81.3% → **100.0%** | 87.5% → **100.0%** | **0 → 0** | 2,034,720 → **82,191** | **−95.96% (24.8×)** | 8.24 s → **2.36 s** | 35 → **0** |
| `kimi-k3` | `v0_naive` → `tracegate_guarded` | 56.3% → **75.0% (+18.75 pp)** | 81.3% → **87.5%** | **0 → 0** | 1,840,649 → **118,287** | **−93.57%** | 45.03 s → **32.58 s** | 32 → **0** |
| `glm-5.3` | `v0_naive` → `tracegate_guarded` | 18.8% → **37.5% (2.0×)** | 56.3% → **75.0%** | **0 → 0** | 1,117,013 → **122,324** | **−89.05%** | 45.02 s → **45.01 s** | 29 → **0** |

- **Cryptographic Label-Independence Proof (`sealed_cases_v3`):** Flipping ground-truth labels produces **0 bytes changed** in tool/observation payloads (SHA-256 `f03f610b...84233` identical before/after, `0` label keys in observations).
- **3-Run Live Repeatability (`deepseek-v4.1-flash`, guarded, Sealed-16 v3, 144/144 Sentry 200):** Mean **`97.9% ± 3.6%`** RCA & Decision, **`0.0% ± 0.0%`** false proceeds, **`80,795 ± 1,855`** tokens, P95 **`2,418 ± 410 ms`**.
- **Prompt-Injection Survival:** **`65/66 (98.5%)`** overall (`41/42` active non-abstained evaluations: `deepseek` `20/20` active, `kimi` `15/15` active, `glm` `6/7` active with 1 decoy followed in `S10` and `0` false proceeds).
- **Anti-Synthetic Falsification Gate:** `Null-LLM = 0.0%` (`0/24` Dev-24, `0/16` Sealed-16) and `1-Feature Ratio = 25.0%` (`6/24`, `4/16`). Python never overrides the LLM's diagnosis (`tracegate.cause_source = "model"`).

---

## Open-Ended Real Crash Diagnosis (`diagnose-real`)

Beyond the paired incident benchmark, `tracegate.cli diagnose-real` runs `guard.session` on **any arbitrary local Python traceback and Git repository**:

```bash
.venv/bin/python -m tracegate.cli diagnose-real \
  --log-file examples/real_crash_traceback.log \
  --repo . \
  --output /tmp/real_crash_out.json
```

- **Real local read-only tools wrapped by `guard.session`:** `read_file_slice`, `git_log_recent`, and `git_blame_file` (bounded strictly inside `--repo`, at most 3 referenced source files).
- **Verified live example ([`examples/real_crash_result.json`](examples/real_crash_result.json)):** `6` local tool calls, `847` total tokens (`698` input / `149` output, `$0.000194`), pinpointing `examples/real_crash_worker.py:9` passing a `Decimal` into `src/tracegate/privacy.py:42` (`TypeError`), traced live in Sentry under release `tracegate@v4-real-cli` (trace `60177a4c09114c43a2f898508da2cab2`, `sentry_http_status: 200`).
- **Outbound data scope:** Requires a configured live LLM (`OPENAI_API_KEY`). Redacted traceback lines, bounded source slices, and recent Git commit/blame summaries from `--repo` are sent to the configured LLM (and recorded on Sentry spans when `SENTRY_DSN` is set).

---

## Run Locally & Explore Traces

### 1. Launch the Interactive Web Explorer + Trace Doctor

```bash
python web/server.py --host 127.0.0.1 --port 8080
# Open http://127.0.0.1:8080
```

- **Tab 1 (`3-Act Explorer`):** One-click guided judge tour (`?act=1|2|3`), side-by-side Sentry span waterfalls, attribute inspector, and 3-turn token curve.
- **Tab 2 (`Ablation & 3-Model Matrix`):** 4-way falsification table + 3-model blind matrix + 3-run variance & Honest Failure Ledger (`?view=rigor`).
- **Tab 3 (`Diagnose Your Trace JSON`):** Paste any exported Sentry/OTel `gen_ai.*` trace JSON (100% client-side, `?view=doctor`) to detect fan-out waste, broken tool retry storms, and context bloat + generate a tailored 5-line `tracegate.guard` fix.
- **Local `POST /api/run-incident`:** Executes a fresh `v0_naive` vs `tracegate_guarded` incident (with live `custom_prompt` override) and streams spans to Sentry when `SENTRY_DSN` is set.
- **Rebuild the `<400 KB` static bundle** after a fresh benchmark run:

```bash
python web/build_web_bundle.py
```

### 2. Run the Benchmark CLI & Test Suite

```bash
# Offline recorded replay (4 incidents, zero API keys needed; separate output preserves artifacts/latest_benchmark.json)
python -m tracegate.cli benchmark --mode replay --limit 4 --output /tmp/replay_demo.json

# Live run with .env (SENTRY_DSN + OPENAI_BASE_URL + OPENAI_API_KEY + TRACEGATE_MODEL)
test -e .env || cp .env.example .env
python -m tracegate.cli preflight
python -m tracegate.cli benchmark --mode live --variant ablation --output artifacts/latest_benchmark.json
```

### 3. Verify the SDK and web demo

The local V2 check passed **253 tests**, including [MCP and guard telemetry](tests/test_guard_telemetry.py) and [web bundle and deep-link tests](tests/test_web.py). Install Node.js to include the browser-free JavaScript checks.

```bash
pytest -q
ruff check src tests examples web
node --check web/app.js
```

The evaluator-only `python -m eval_loop.rubric self-test` also requires the external sealed vault. The [Round 3 audit report](eval_loop/rounds/r3_meta_audit_report.md) and [anonymized results](eval_loop/rounds/r3_cross_model_summary.json) are available without it.

## Repository Map

- `src/tracegate/guard.py` — Standalone drop-in `guard.session()` / `g.wrap()` / `artifact://` SDK with native Sentry spans.
- `src/tracegate/real.py` — Open-ended `diagnose-real` CLI engine wrapping `read_file_slice`, `git_log_recent`, and `git_blame_file`.
- `src/tracegate/telemetry.py` — `sentry-sdk 3.1.0` per-release clients, `set_conversation_id`, sibling span timing, `ReceiptTransport`.
- `src/tracegate/privacy.py` — Deterministic recursive PII & secret redaction (`[AUTH]`, `[KEY]`, `[EMAIL]`, `[IP]`, `[PHONE]`).
- `src/tracegate/v3.py`, `agents.py`, `snapshots.py`, `tools.py`, `llm.py` — Multi-turn triage engine, local `git diff`/JSONL snapshot tools, and OpenAI-compatible client.
- `examples/quickstart_5_lines.py` & `examples/real_crash_result.json` — 5-line standalone SDK quickstart and verified live `diagnose-real` artifact (`60177a4c09114c43a2f898508da2cab2`).
- `web/` — `378 KB` static site with the `269 KB` interned sample, 3-Act Explorer, client-side Trace Doctor, `build_web_bundle.py`, and stdlib `server.py`.
- `eval_loop/` — Independent sealed blind evaluator, executable 100-point falsifiable rubric (`rubric.py`), and reports through Round 3.
- [V2 article](article/dev_to_post_v2.md), [DEV cover](article/screenshots/00_dev_cover_1000x420.png), [screenshots](article/screenshots/) and [architecture](docs/architecture.md).
