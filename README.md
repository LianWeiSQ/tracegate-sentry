# TraceGate

TraceGate compares two incident triage agents on the same 24 synthetic production incidents. An operator asks three questions per incident. What triggered the alert? Does the deploy explain the metrics? Does a canary support the intervention?

Each turn produces a Sentry agent trace. The three turns share a conversation ID. A paired run gives you **48 conversations and 144 turn traces**, with a local waterfall even when Sentry is disconnected.

## Run locally

Use Python 3.11 or newer. From the repository root, with [uv](https://docs.astral.sh/uv/) installed, run

```sh
uv venv .venv
source .venv/bin/activate
uv pip install -e '.[test]'
pytest -q
SENTRY_DSN='' python -m tracegate.cli benchmark --mode replay --output artifacts/latest_benchmark.json
```

Alternatively, use `python3 -m venv .venv` and `python -m pip install -e '.[test]'` after activation. Replay needs no API key or network. A nonempty `SENTRY_DSN` enables trace delivery in both modes. The `benchmark` command reads the current directory's `.env` file and gives existing environment variables precedence.

### Launch the interactive Web Demo UI

Start the zero-dependency local explorer (auto-loads `artifacts/latest_benchmark.json` and falls back to `web/sample_benchmark.json` for static GitHub Pages / Cloudflare Pages hosting):

```sh
.venv/bin/python web/server.py --host 127.0.0.1 --port 8080
```

Open `http://127.0.0.1:8080` to inspect the Executive A/B Scorecard, Multi-Turn `Conversations` input token curve, side-by-side Sentry-style GenAI span waterfalls, and OpenTelemetry `gen_ai.*` span attributes. Clicking **Run Live Incident** calls `POST /api/run-incident` to run a fresh `v0_naive` vs `v1_tracegate` pair via `src/tracegate` (and flushes real spans to Sentry when `SENTRY_DSN` is set).

## Read the paired replay

The [recorded run](artifacts/latest_benchmark.json) used Python 3.13.13 and sentry-sdk 3.1.0. **v1 used 74.5% fewer tokens and reduced estimated cost by 72.6%.** Both agents identified the correct final cause on every fixture. Replay models token counts, latency and errors deterministically. Its estimates describe this workload and assumptions only.

| Metric | v0 naive | v1 TraceGate |
| --- | ---: | ---: |
| Incidents / turns | 24 / 72 | 24 / 72 |
| Final RCA correct | 24/24 | 24/24 |
| Input tokens | 643,827 | 159,467 |
| Output tokens | 22,048 | 10,286 |
| Total tokens | 665,875 | 169,753 |
| Estimated USD | 0.10980285 | 0.03009165 |
| USD per correct RCA | 0.00457512 | 0.00125382 |
| Turn latency p50 / p95, ms | 7,237.5 / 9,323 | 3,670 / 5,943 |
| Chat calls | 405 | 209 |
| Executed tools | 189 | 153 |
| Failed tool calls | 45 | 0 |
| Retry tokens | 51,615 | 14,896 |
| Mean input tokens, turn 1 | 3,347.50 | 1,560.67 |
| Mean input tokens, turn 2 | 8,879.75 | 2,370.83 |
| Mean input tokens, turn 3 | 14,598.88 | 2,712.96 |

### Three traces worth inspecting

- **INC-001, checkout-api.** The brackets in `PoolTimeout[42]` require escaping. In turn one, v0 dispatches two invalid queries, sends stack traces back to the model, then launches three analysts and a judge. v1 catches the bad pattern before execution. A repeated argument fingerprint opens the breaker and the agent uses validated alert fields. Inspect `tracegate.preflight_error`, `tracegate.schema_hint` and `tracegate.breaker_open` on the root.
- **INC-023, notification-hub.** Compare the last chat request on turn three. v0 carries the event sample and rollout diff in its history. v1 keeps content-addressed digests and reads a matched revision comparison through `read_artifact_slice`. Total input for that turn drops from 14,647 to 3,638 tokens.
- **INC-021, media-origin.** Error events point to a preload change, while the origin shield miss rate rises from 6% to 67%. The old revision also has elevated errors. A rollback canary still shows 13.7% errors against a 15% control. The judge changes the diagnosis to the cold shield and holds rollout. The alternate mitigation still needs testing.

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

The smoke command requires a DSN. It runs the first pair, writes `artifacts/sentry_smoke.json`, flushes the SDK and prints two conversation IDs and six trace IDs. Look up a printed ID with the [Sentry conversation filter](https://docs.sentry.io/api/explore/list-an-organizations-ai-conversations/) `gen_ai.conversation.id:"<conversation-id>"`. SDK flush alone cannot confirm ingestion.

For one paid live pair with a DSN and model key already configured in `.env`, run

```sh
.venv/bin/python -m tracegate.cli benchmark --mode live --limit 1 --sentry-smoke --output artifacts/live_smoke.json
```

For all 24 pairs, remove the smoke flag and limit. A full live run can make hundreds of paid requests. Keep the live output separate from the reference replay.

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

Both agents make a shared planning call before diagnosis. The model supplies primary tool arguments. The orchestrator runs the follow-up tools. Tool execution always happens after the relevant chat span ends.

- `incident-triage-v0-naive` forwards raw arguments to the tool, retries rejected calls with verbose errors, and runs three parallel hypotheses plus a judge on every turn. The conversation logger appends the complete tool returns at turn close, including 12–18 KiB event and diff payloads.
- `incident-triage-v1-tracegate` validates arguments against strict contracts. It gives one corrective hint, detects duplicate canonical arguments and falls back to validated values derived from the alert or prior diagnosis. It runs a single diagnostic route for ordinary turns. Critical impact, conflicting evidence or a failed canary triggers two analysts and a judge. In replay, 48 turns followed the fast path and 24 escalated.
- v1 stores scrubbed payloads in a conversation-local memory store under `artifact://<first 12 SHA-256 hex digits>`. Digests stay under 350 estimated tokens on these fixtures. `read_artifact_slice(artifact_id, key_or_line_range)` retrieves a top-level key or a bounded, one-based inclusive line range. The store expires with the conversation.

The [24 fixtures](src/tracegate/scenarios.py) contain eight simple, ten medium and six conflicting incidents. Only the scorer reads the expected label. The replay model reasons over observations, analyst proposals, matched error rates and canary results. Forcing the fast path for every turn lowers v1 to **20/24** in the [ablation test](tests/test_benchmark.py). RCA accuracy measures the final choice between the deployment and dependency mechanisms. A correct diagnosis can still require a rollout hold.

## Measurement and verification

- [Telemetry](src/tracegate/telemetry.py) starts a fresh trace per turn with one `gen_ai.invoke_agent` root and sibling `gen_ai.chat` and `gen_ai.execute_tool` spans. SDK 3.x takes `sentry.op` in start attributes. Parallel work overlaps in the waterfall. Tool failures carry `status=error` and a bounded `error.type`. SDK IDs and timings are mirrored locally when connected. Offline replay uses stable synthetic IDs.
- [Model accounting](src/tracegate/llm.py) uses provider usage and elapsed time in live mode. Missing usage is estimated and marked `tracegate.estimated_usage`. Replay estimates tokens from actual messages, schemas and replies. Its timing model adds 180–435 ms initial latency, 3,200 input tokens/s and 64 output tokens/s. Local tool timings in replay are fixed by tool and fixture. Parallel latency follows the longest route.
- [Scoring](src/tracegate/benchmark.py) uses median and nearest-rank p95 across turns. Retry tokens include both input and output of repeat planning calls, including successful corrections. Rejected preflight proposals never count as executed tools. Costs use illustrative input/output rates of $0.15/$0.60 per million tokens. Set `TRACEGATE_INPUT_USD_PER_M` and `TRACEGATE_OUTPUT_USD_PER_M` for your model. Cost per resolved incident divides estimated cost by correct final RCAs and is null when none are correct.
- Schema version 1 exposes `summary.v0_naive`, `summary.v1_tracegate` and one `conversations[]` entry per incident and variant. Join entries by `incident_id`. Each `turns[]` entry carries the prompt, response, usage, duration, trace ID and flat `spans[]` array. Reconstruct the tree with `parent_span_id`. All offsets are milliseconds from the turn root.
- [Tests](tests/) capture SDK envelopes with a custom transport, exercise both HTTP paths against loopback servers, check for leaked fixture data and reconcile both summaries against their spans. Real provider results and project-side Sentry ingestion require a configured live run.
