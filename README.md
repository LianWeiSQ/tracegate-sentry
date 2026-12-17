# TraceGate

**A 5-line drop-in Sentry Agent Guard SDK + Multi-Turn Incident Triage Observability Benchmark (`sentry-sdk 3.1.0`).**

TraceGate instruments AI agents with native OpenTelemetry GenAI spans (`gen_ai.invoke_agent`, `gen_ai.chat`, `gen_ai.execute_tool`, `gen_ai.conversation.id`) and exposes three hidden failure modes that chat transcripts alone hide: **blind parallel fan-out**, **broken tool retry storms**, and **quadratic multi-turn context bloat**.

- **Interactive 3-Act Explorer & Bring-Your-Own-Trace Doctor (no login, `377 KB` instant load):**
  [https://lianweisq.github.io/tracegate-sentry/](https://lianweisq.github.io/tracegate-sentry/)

---

## 30-Second Quickstart (5 Lines, Python >= 3.11, Zero API Keys Required)

Install locally (add `.[dev]` for `pytest` and `ruff`) and run the standalone guard wrapper (`examples/quickstart_5_lines.py`):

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

What those 5 lines do automatically (and record on Sentry `gen_ai.execute_tool` spans when `sentry_sdk.init(...)` is active):
1. **Pre-execution schema validation** (`InvalidArguments`) without echoing raw sensitive inputs.
2. **Duplicate-argument circuit breaking** (`DuplicateCall`) and non-idempotent write retry blocking (`WriteRetryBlocked`).
3. **Content-addressed `artifact://<sha256>` compaction** for large tool outputs with bounded `read_artifact_slice` lookups.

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
| `kimi-k3` | `v0_naive` → `tracegate_guarded` | 56.3% → **75.0% (+18.7 pp)** | 81.3% → **87.5%** | **0 → 0** | 1,840,649 → **118,287** | **−93.57%** | 45.03 s → **32.58 s** | 32 → **0** |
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
cp .env.example .env
python -m tracegate.cli preflight
python -m tracegate.cli benchmark --mode live --variant ablation --output artifacts/latest_benchmark.json

# Full unit + integration + lint + falsification rubric suite
pytest -q
ruff check src tests examples
python -m eval_loop.rubric self-test
```

## Repository Map

- `src/tracegate/guard.py` — Standalone drop-in `guard.session()` / `g.wrap()` / `artifact://` SDK with native Sentry spans.
- `src/tracegate/real.py` — Open-ended `diagnose-real` CLI engine wrapping `read_file_slice`, `git_log_recent`, and `git_blame_file`.
- `src/tracegate/telemetry.py` — `sentry-sdk 3.1.0` per-release clients, `set_conversation_id`, sibling span timing, `ReceiptTransport`.
- `src/tracegate/privacy.py` — Deterministic recursive PII & secret redaction (`[AUTH]`, `[KEY]`, `[EMAIL]`, `[IP]`, `[PHONE]`).
- `src/tracegate/v3.py`, `agents.py`, `snapshots.py`, `tools.py`, `llm.py` — Multi-turn triage engine, local `git diff`/JSONL snapshot tools, and OpenAI-compatible client.
- `examples/quickstart_5_lines.py` & `examples/real_crash_result.json` — 5-line standalone SDK quickstart and verified live `diagnose-real` artifact (`60177a4c09114c43a2f898508da2cab2`).
- `web/` — `377 KB` static-ready 3-Act Explorer, client-side Trace Doctor, `build_web_bundle.py`, and stdlib `server.py`.
- `eval_loop/` — Independent sealed blind evaluator, executable 100-point falsifiable rubric (`rubric.py`), Round-1 & Round-2 reports.
- `article/dev_to_submission.md`, `article/screenshots/`, & `docs/architecture.md` — DEV Challenge postmortem, annotated Sentry visuals, walkthrough GIF, and architecture reference.
