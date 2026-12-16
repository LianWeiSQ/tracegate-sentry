# TraceGate

[Explore all 24 incident pairs without signing in](https://lianweisq.github.io/tracegate-sentry/) · [View the source on GitHub](https://github.com/LianWeiSQ/tracegate-sentry)

TraceGate compares two incident triage agents on the same 24 synthetic production incidents. An operator asks three questions per incident. What triggered the alert? Does the deploy explain the metrics? Does a canary support the intervention?

Each turn produces a Sentry agent trace. The three turns share a conversation ID. A paired run gives you **48 conversations and 144 turn traces**, with a local waterfall even when Sentry is disconnected.

## Run locally

Use Python 3.11 or newer. From the repository root, with [uv](https://docs.astral.sh/uv/) installed, run

```sh
uv venv .venv
source .venv/bin/activate
uv pip install -e '.[test]'
pytest -q
SENTRY_DSN='' python -m tracegate.cli benchmark --mode replay --output artifacts/replay.json
```

Alternatively, use `python3 -m venv .venv` and `python -m pip install -e '.[test]'` after activation. Replay needs no API key or network. A nonempty `SENTRY_DSN` enables trace delivery in both modes. The `benchmark` command reads the current directory's `.env` file and gives existing environment variables precedence.

### Launch the interactive Web Demo UI

GitHub Pages loads the recorded live run directly from `web/sample_benchmark.json`. To explore your own `artifacts/latest_benchmark.json` or run a new incident, start the local server.

```sh
.venv/bin/python web/server.py --host 127.0.0.1 --port 8080
```

Open `http://127.0.0.1:8080` to inspect the Executive A/B Scorecard, Multi-Turn `Conversations` input token curve, side-by-side Sentry-style GenAI span waterfalls, and OpenTelemetry `gen_ai.*` span attributes. Clicking **Run Live Incident** calls `POST /api/run-incident` to run a fresh `v0_naive` vs `v1_tracegate` pair via `src/tracegate` (and flushes real spans to Sentry when `SENTRY_DSN` is set).

## Four-Generation Closed-Loop Evolution (`@v0 -> @v1 -> @v2 -> @v3`)

Beyond the initial paired Dev-24 `@v0`/`@v1` run, an independent blind evaluation harness ([`eval_loop/`](eval_loop/)) tested all four generations live on `deepseek-v4.1-flash-1214` + Sentry Cloud across **44 total multi-turn incidents** (`Dev-24` + `Hard-Holdout-12` + `Counter-Examples-8` = 132 turns per generation, `anti_cheat_passed=true`, `60/60` Sentry Cloud HTTP 200 on `tracegate-holdout@v3`):

| Generation | All-44 RCA | Counter-Examples-8 | Decision Acc | Total Tokens | Tokens / Success | Turn P50 | Turn P95 | Broken Tools | Retry Tokens |
| --- | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: |
| `tracegate@v0` | 43/44 (97.7%) | 7/8 (87.5%) | 82% | 1,778,144 | 41,352 | 9.45 s | 30.95 s | 38 | 52,222 |
| `tracegate@v1` | 41/44 (93.2%) | 5/8 (62.5%) | 75% | 606,781 | 14,800 | 4.63 s | 18.38 s | 0 | 15,930 |
| `tracegate@v2` | 43/44 (97.7%) | 7/8 (87.5%) | 100% | 228,783 | 5,321 | 763 ms | 1.41 s | 0 | 0 |
| **`tracegate@v3`** | **44/44 (100%)** | **8/8 (100%)** | **100%** | **157,309 (−91.2%)** | **3,575 (11.6×↓)** | **595 ms** | **1.09 s (28.3×↓)** | **0** | **0** |

- **On `Dev-24` specifically:** `@v3` (`artifacts/latest_benchmark_v3.json`) dropped total tokens from `950,042` (`@v0`) to **`78,534` (`-91.7%` / `12.1×` fewer)**, P50/P95 latency to **`580 ms / 977 ms` (sub-second P95!)**, cost per resolved RCA to **`$0.00064`**, with **`0` broken tools**, **`0` retry tokens**, and **`24/24` (100%) RCA & decision accuracy**.
- **Blind holdout proof (`CE-A3`):** Sentry Trace `8b26c14f37144731959b5bb6aef879aa` pinpointed `@v2`'s lone miss (judge overriding unanimous specialists); `@v3`'s evidence-backed consensus guard and separated canary verification resolved it cleanly in live Sentry Traces `0a11fc740c0742609dbb529335dc91db` (Turn 2) and `e002d0b7dcd74a8ebf61bc54807d75b2` (Turn 3). Full reports live in [`eval_loop/rounds/round_2_v3_report.md`](eval_loop/rounds/round_2_v3_report.md).

## Read the paired live benchmark

The [recorded run](artifacts/latest_benchmark.json) used `deepseek-v4.1-flash-1214` on December 16, 2026, from 11:40:28 to 11:46:29 UTC. Both releases got all 24 final diagnoses right. **v1 used 67.3% fewer tokens, cut p95 turn latency by 46.8% and reduced failed tool executions from 18 to zero.**

Sentry returned HTTP 200 for all 144 trace IDs with matching releases. The two agents produced 1,040 spans. The provider reported usage on all 581 model calls, including 165 native function calls. The costs below use the configured illustrative rates of $0.15 and $0.60 per million input and output tokens. They are estimates. The Python SDK version was 3.1.0.

| Metric | tracegate@v0 | tracegate@v1 |
| --- | ---: | ---: |
| Incidents | 24 | 24 |
| Turns | 72 | 72 |
| Final RCAs correct | 24 | 24 |
| RCA accuracy (fraction) | 1.0 | 1.0 |
| Input tokens | 568,180 | 165,784 |
| Output tokens | 381,862 | 144,655 |
| Total tokens | 950,042 | 310,439 |
| Estimated USD | 0.31434420 | 0.11166060 |
| USD per correct RCA | 0.01309767 | 0.00465253 |
| Turn p50 ms | 8,228.418 | 3,970.333 |
| Turn p95 ms | 34,567.101 | 18,379.327 |
| Model calls | 378 | 203 |
| Tool calls | 162 | 153 |
| Broken calls | 18 | 0 |
| Retry tokens | 22,125 | 3,477 |
| Mean inputs T1 / T2 / T3 | 3,187.25 / 7,360.38 / 13,126.54 | 1,492.75 / 2,240.46 / 3,174.46 |

### Three traces worth inspecting

- **INC-014, stream-ingest.** The baseline sent both ISO timestamps and `time_window=last_1h`. The tool rejected the redundant field with `InvalidTimeWindowError`. After one retry, three analysts ran in parallel before a judge synthesized their findings. Turn one took 10.93 seconds. On v1 the model repeated an invalid regex for `UnknownField[19]`. The preflight check and duplicate breaker caught it before execution. The turn took 4.28 seconds. Look for `tracegate.preflight_error` and `tracegate.breaker_open` on the v1 root.
- **INC-023, notification-hub.** In turn two v1 requested the matched revision cohorts through `read_artifact_slice`. Its turn-three input was 3,998 tokens against 13,292 for v0. The escalated v1 turn still took 21.13 seconds versus 19.87 seconds for v0. Lower input volume did not guarantee lower latency.
- **INC-004, mail-relay.** The v1 diagnosis changed from dependency to deploy in turn two, then back to dependency after the failed rollback canary. The final cause was correct and the mitigation stayed on hold.

In Sentry, filter the full run by the conversation prefix `tracegate-db1fda64382e-` or use the complete IDs from the explorer. The paired first-turn waterfall IDs for INC-014 are `3305bf30a21e4ec49d251a52fed9f303` (v0) and `024533e7a7164d1798362c7ec1c844dd` (v1). The replay simulator uses the same scenarios but has its own deterministic counts and synthetic timing.

## Connect Sentry and a model

Copy `.env.example` to `.env` if it does not exist. Set `SENTRY_DSN`, `OPENAI_API_KEY`, `OPENAI_BASE_URL` and `TRACEGATE_MODEL` for the first live run. The file includes examples for OpenAI, [DeepSeek](https://api-docs.deepseek.com/), Qwen, [OpenRouter](https://openrouter.ai/docs/quickstart) and local Ollama. Use a test project.

```sh
.venv/bin/python -m tracegate.cli preflight
```

Preflight reads these settings directly from the project `.env`, ignoring shell overrides. It validates the file before making paid requests, runs one live three-turn incident on both releases, flushes both SDK clients and writes `artifacts/preflight.json`. It prints the two conversation IDs and six trace IDs without printing credentials. Filter in Sentry by `release:tracegate@v0` or `release:tracegate@v1`. Each waterfall in the explorer also shows its release and full trace ID. Offline replay IDs only identify local traces.

To send replay spans to Sentry without paying for a model, configure only the DSN and run

```sh
python -m tracegate.cli benchmark --mode replay --sentry-smoke
```

The smoke command requires a DSN. It runs the first pair, writes `artifacts/sentry_smoke.json`, flushes the SDK and prints two conversation IDs and six trace IDs. Use a printed ID in the [Sentry conversation filter](https://docs.sentry.io/api/explore/list-an-organizations-ai-conversations/). For example, the recorded run used `gen_ai.conversation.id:"tracegate-db1fda64382e-INC-014-v1_tracegate"`. SDK flush alone cannot confirm ingestion.

For one paid live pair with a DSN and model key already configured in `.env`, run

```sh
.venv/bin/python -m tracegate.cli benchmark --mode live --limit 1 --sentry-smoke --output artifacts/live_smoke.json
```

For all 24 pairs, remove the smoke flag and limit. A full live run can make hundreds of paid requests. The benchmark runs up to four independent incidents at once. Each pair runs v0 then v1, with three ordered turns per conversation. The CLI checks each trace ID and release against HTTP 200 responses from Sentry after both clients flush. Check the Sentry UI separately for indexing.

```sh
.venv/bin/python -m tracegate.cli benchmark --mode live --output artifacts/live_benchmark.json
```

The live backend calls an OpenAI-compatible Chat Completions endpoint with a tool definition for each primary observation. Set `OPENAI_BASE_URL` to the API base before `/chat/completions`, `TRACEGATE_MODEL` to a tool-capable model ID and `OPENAI_API_KEY` for remote services. Use the corresponding base and model for OpenAI, Qwen, DeepSeek or LiteLLM. For a local Ollama server, set the base to `http://localhost:11434/v1` and select an installed tool-capable model. Loopback endpoints allow an empty key. Override the provider label with `TRACEGATE_PROVIDER` when needed.

Both modes run the same local, read-only incident tools. Live sends synthetic evidence to the configured model provider. Enabling a DSN sends manually instrumented spans with scrubbed inputs and outputs and a fictional operator identity. The deterministic filters cover common secret fields, key formats, email addresses, IPv4 addresses and phone numbers. Review them before adapting the fixtures to private data. No tool deploys code, contacts a production service or posts a postmortem.

## How the agents work

| Turn | Primary tool planned by the model | Follow-up |
| --- | --- | --- |
| 1 · Triage | `query_error_events` | `search_runbooks` returns two mechanisms and mitigation options |
| 2 · Correlation | `fetch_git_blame_diff` | `inspect_service_metrics` compares the release with a control |
| 3 · Mitigation | `run_canary_check` | `draft_postmortem` records the cause, evidence and rollout decision |

Each agent makes a planning call before diagnosis. The model supplies primary tool arguments. The orchestrator runs the follow-up tools. Tool execution always happens after the relevant chat span ends.

Both planners receive the same alert timestamps and a dashboard search saved with `time_window=last_1h`. The baseline uses an older catalog that still offers the relative window as an alternative to timestamps. The actual service requires `start_ts` and `end_ts`. v1 uses the current service schema and checks arguments before dispatch. In live mode, failures are counted only when the model's actual arguments are rejected by the tool.

- `incident-triage-v0-naive` forwards raw arguments to the tool, retries rejected calls with verbose errors, and runs three parallel hypotheses plus a judge on every turn. The conversation logger appends the complete tool returns at turn close, including 12–18 KiB event and diff payloads.
- `incident-triage-v1-tracegate` validates arguments against strict contracts. It gives one corrective hint, detects duplicate canonical arguments and falls back to validated values derived from the alert or prior diagnosis. It runs a single diagnostic route for ordinary turns. Critical impact, conflicting evidence or a failed canary triggers two analysts and a judge. In the recorded live run, 44 turns followed the fast path and 28 escalated.
- v1 stores scrubbed payloads in a conversation-local memory store under `artifact://<first 12 SHA-256 hex digits>`. Digests stay under 350 estimated tokens on these fixtures. `read_artifact_slice(artifact_id, key_or_line_range)` retrieves a top-level key or a bounded, one-based inclusive line range. The store expires with the conversation.

The [24 fixtures](src/tracegate/scenarios.py) contain eight simple, ten medium and six conflicting incidents. Only the scorer reads the expected label. The replay model reasons over observations, analyst proposals, matched error rates and canary results. Forcing the fast path for every turn lowers v1 to **20/24** in the [ablation test](tests/test_benchmark.py). RCA accuracy measures the final choice between the deployment and dependency mechanisms. A correct diagnosis can still require a rollout hold.

## Measurement and verification

- [Telemetry](src/tracegate/telemetry.py) starts a fresh trace per turn with one `gen_ai.invoke_agent` root and sibling `gen_ai.chat` and `gen_ai.execute_tool` spans. SDK 3.x takes `sentry.op` in start attributes. Parallel work overlaps in the waterfall. Tool failures carry `status=error` and a bounded `error.type`. SDK IDs and timings are mirrored locally when connected. Offline replay uses stable synthetic IDs.
- [Model accounting](src/tracegate/llm.py) uses provider usage and elapsed time in live mode. Missing usage is estimated and marked `tracegate.estimated_usage`. Replay estimates tokens from actual messages, schemas and replies. Its timing model adds 180–435 ms initial latency, 3,200 input tokens/s and 64 output tokens/s. Local tool timings in replay are fixed by tool and fixture. Parallel latency follows the longest route.
- [Scoring](src/tracegate/benchmark.py) uses median and nearest-rank p95 across turns. Retry tokens include both input and output of repeat planning calls, including successful corrections. Rejected preflight proposals never count as executed tools. Costs use illustrative input/output rates of $0.15/$0.60 per million tokens. Set `TRACEGATE_INPUT_USD_PER_M` and `TRACEGATE_OUTPUT_USD_PER_M` for your model. Cost per resolved incident divides estimated cost by correct final RCAs and is null when none are correct.
- Schema version 1 exposes `summary.v0_naive`, `summary.v1_tracegate` and one `conversations[]` entry per incident and variant. Join entries by `incident_id`. Each `turns[]` entry carries the prompt, response, usage, duration, trace ID and flat `spans[]` array. Reconstruct the tree with `parent_span_id`. All offsets are milliseconds from the turn root.
- [Tests](tests/) capture SDK envelopes with a custom transport, exercise both HTTP paths against loopback servers, check for leaked fixture data and reconcile both summaries against their spans. Real provider results and project-side Sentry ingestion require a configured live run.
