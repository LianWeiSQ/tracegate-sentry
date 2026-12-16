# TraceGate — Sentry UI Screenshot Shot-List & PII Verification Protocol

Use this shot-list during **Phase 2 (Live Sentry DSN Run)** to capture the exact 6 high-signal Sentry UI screenshots embedded in [`article/dev_to_submission.md`](./dev_to_submission.md).

---

## Pre-Capture Environment & Visual Standards

- **Browser viewport:** `1440 x 900` (2x Retina / HiDPI capture so span text stays crisp on DEV.to).
- **Theme:** Sentry Dark Mode (matches the TraceGate web explorer aesthetic and improves span color contrast).
- **Time range filter:** Pin Sentry time picker to the exact benchmark window (e.g., `Last 1 hour` or explicit UTC window containing both `incident-triage-v0-naive` and `incident-triage-v1-tracegate` runs) so charts have zero unrelated noise.
- **Annotations:** Use minimal, clean red/green callout boxes (max 2 short labels per screenshot) only where they guide the judge's eye directly to the anomaly or fix.
- **Output directory:** Save final verified PNGs to `article/screenshots/` (or DEV-hosted URLs synced into `article/dev_to_submission.md`).

---

## Mandatory PII & Secret Redaction Verification (BEFORE Taking Any Screenshot)

Run through every check below before taking a single screenshot:

1. **Zero real credentials or DSNs visible:**
   - Confirm no `SENTRY_DSN`, `OPENAI_API_KEY`, `ANTHROPIC_API_KEY`, auth cookies, or bearer tokens appear in the browser URL bar, DevTools, or Sentry span attribute panels.
   - Crop out the browser address bar or verify the Sentry org slug is safe to publish publicly.
2. **Verify `before_send_transaction` scrubber worked on live spans:**
   - Open at least 2 `gen_ai.execute_tool` spans (`fetch_service_logs`) and 2 `gen_ai.chat` spans in Sentry.
   - Confirm IP addresses appear as `[REDACTED:IP]`, tokens as `[REDACTED:TOKEN]`, and email addresses as `[REDACTED:EMAIL]`.
   - Confirm `send_default_pii=False` did not leak user IP/headers onto the transaction context.
3. **Synthetic SRE data only:**
   - Confirm all incident prompts, service names (`checkout-api`, `payments-gateway`, `k8s-dns`, etc.), and log snippets come exclusively from TraceGate's synthetic benchmark fixtures—zero real company domains, customer names, or production hostnames.

---

## The 6 Required Sentry UI Screenshots

### Shot 1 — `01_agents_overview_dashboard.png`
- **Sentry Path:** `Explore -> Agents` or `Dashboards -> AI Agents -> Overview`
- **Filter:** `environment:benchmark` (showing both `incident-triage-v0-naive` and `incident-triage-v1-tracegate` side by side or in consecutive time buckets).
- **What Must Be Clearly Visible:**
  - Total agent invocations (72 turns per variant / 144 total).
  - Total token usage & input/output split drop between the `v0` window and `v1` window.
  - Overall duration / P95 latency drop and error count drop.
- **Sync into Article:** Update the Executive Scorecard table `[DATA-SYNC]` values so they match the exact Sentry dashboard totals.

### Shot 2 — `02_ai_models_token_cost.png`
- **Sentry Path:** `Dashboards -> AI Agents -> Models`
- **Filter:** Group by `gen_ai.request.model` and/or filter/split by `gen_ai.agent.name`.
- **What Must Be Clearly Visible:**
  - Model request volume (`gpt-4o` / `gpt-4o-mini` call counts) demonstrating the sharp drop once blind 3-route parallel fan-out is replaced by Complexity-Gated Adaptive Escalation.
  - Input token volume vs output token volume bar/trend showing `gen_ai.usage.input_tokens` dominance in `v0`.

### Shot 3 — `03_ai_tools_error_rate.png`
- **Sentry Path:** `Dashboards -> AI Agents -> Tools`
- **Filter:** Show tool breakdown table (`query_error_events`, `search_runbooks`, `fetch_git_blame_diff`, `inspect_service_metrics`, `run_canary_check`, `read_artifact_slice`, `draft_postmortem`).
- **What Must Be Clearly Visible:**
  - High error rate on `query_error_events` under `v0-naive` (`InvalidPatternError` / schema-mismatch retry storm: `45` broken tool calls, `23.8%` tool error rate in replay).
  - `0` failed tool calls under `v1-tracegate` after preflight contract validation and fingerprinted circuit breaker.
- **Bonus Tie-In:** Directly proves the **`broken tool calls`** bonus criterion.

### Shot 4 — `04_span_waterfall_v0_broken.png`
- **Sentry Path:** `Explore -> Traces / AI Spans` -> Open Turn 1 trace of `INC-001` (`checkout-api`, `PoolTimeout[42]`) for `incident-triage-v0-naive`.
- **What Must Be Clearly Visible:**
  - Root `gen_ai.invoke_agent` transaction (`is_segment=True`).
  - Two crimson `execute_tool query_error_events` error spans (`status="error"`, `error.type="InvalidPatternError"`) interleaved with `tracegate.retry=true` planner calls.
  - **3 parallel overlapping `gen_ai.chat` fan-out spans** (`release`, `runtime`, `symptoms`) starting at the exact same timestamp, followed by `judge`.
  - Expanded right-hand span inspector showing scrubbed `gen_ai.tool.input`, `error.type`, and `gen_ai.conversation.id`.
- **Sync into Article:** Record exact `trace_id` into `article/dev_to_submission.md` `[LIVE-SENTRY-SYNC: trace_id=...]`.

### Shot 5 — `05_span_waterfall_v1_clean.png`
- **Sentry Path:** `Explore -> Traces / AI Spans` -> Open Turn 1 trace of the **exact same incident** (`INC-001`) for `incident-triage-v1-tracegate`.
- **What Must Be Clearly Visible:**
  - Root `gen_ai.invoke_agent` transaction with `tracegate.preflight_error`, `tracegate.schema_hint`, and `tracegate.breaker_open=true` attributes.
  - Zero failed `gen_ai.execute_tool` spans; `query_error_events` returns an `artifact://<sha256>` digest.
  - Single `fast` reasoning `gen_ai.chat` span (no 3-route parallel fan-out).
- **Sync into Article:** Record exact `trace_id` into `article/dev_to_submission.md` `[LIVE-SENTRY-SYNC: trace_id=...]`.

### Shot 6 — `06_conversations_multiturn_bloat.png`
- **Sentry Path:** `Explore -> Agents -> Conversations`
- **Filter:** Open `INC-023` (`notification-hub`) for `v0-naive` and `v1-tracegate` using `gen_ai.conversation.id:"<id>"`, stitched as a clean side-by-side composite (or stacked before/after).
- **What Must Be Clearly Visible:**
  - Same `gen_ai.conversation.id` stitching Turn 1 -> Turn 2 -> Turn 3 into a single multi-turn thread.
  - Escalating `gen_ai.usage.input_tokens` across turns in `v0-naive` (hitting `14,647` tokens on Turn 3) vs flat compacted token count in `v1-tracegate` (`3,638` tokens on Turn 3, with `read_artifact_slice` on Turn 2).
- **Bonus Tie-In:** Directly proves the **`Conversations`** and **`wasted tokens`** bonus criteria.

---

## Post-Capture Checklist

- [ ] All 6 PNGs visually inspected at 100% zoom for legibility on mobile + desktop.
- [ ] Zero PII, zero DSNs, zero API keys, zero private org hostnames present.
- [ ] Every `[DATA-SYNC]` number and `trace_id` in `article/dev_to_submission.md` cross-checked against the captured screenshots and `artifacts/latest_benchmark.json`.
