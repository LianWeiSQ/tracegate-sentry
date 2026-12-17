# TraceGate — Dead-Simple Sentry UI Screenshot Shot-List (Live Run `db1fda64382e`)

All **144 real live traces** (48 Conversations, 581 live `deepseek-v4.1-flash-1214` calls, 1,040 GenAI spans) are already ingested in Sentry Cloud (`144/144 HTTP 200`, **December 16, 2026, 11:40:28–11:46:29 UTC**).

Use the exact search queries and click paths below to capture the 6 screenshots for [`article/dev_to_submission.md`](./dev_to_submission.md) in under 5 minutes.

---

> [!CAUTION]
> ## MANDATORY PRIVACY CROP RULE (READ BEFORE EVERY CAPTURE!)
> - **CROP STRICTLY INSIDE THE SENTRY CHART / TABLE / WATERFALL CONTENT AREA ONLY.**
> - **NEVER** include the browser address bar, bookmarks bar, tabs, DevTools, or Sentry's top-left organization switcher/icon/slug in any screenshot.
> - **NEVER** allow any internal org name, DSN, API key, email, or personal browser profile avatar to appear anywhere in the captured image.
> - Save cropped PNGs to `article/screenshots/` and double-check all 6 edges at 100% zoom before uploading to DEV.to.

---

## Global Sentry Setup (Do Once Before Capturing)

1. Switch Sentry to **Dark Mode** and set browser window to **`1440 × 900`** (or 100% zoom on Retina display).
2. Pin the Sentry **Time Range Picker** to **`2026-12-16 11:39 UTC` – `2026-12-16 11:48 UTC`** (or `Last 24 hours` filtered by `release:tracegate@v0` / `release:tracegate@v1` or `gen_ai.conversation.id:tracegate-db1fda64382e-*`) so unrelated test runs stay completely out of frame.

---

## The 6 Exact Screenshots (Copy-Paste Queries)

### Shot 1 — `01_agents_overview_dashboard.png` (Executive Overview)
- **Click Path:** `Explore -> Agents` (or `Dashboards -> AI Agents -> Overview`)
- **Search / Filter Bar:**
  ```text
  release:[tracegate@v0,tracegate@v1]
  ```
  *(Or filter individually by `release:tracegate@v0` and `release:tracegate@v1` to make a crisp before/after stacked crop.)*
- **What to Frame (Inner Chart + KPI Cards Only):**
  - Agent invocations (`144` total / `72` per release), total token drop (`950,042 -> 310,439`, `-67.3%`), P50/P95 duration drop (`8.23 s -> 3.97 s` / `34.57 s -> 18.38 s`), and error rate drop (`18 -> 0`).

### Shot 2 — `02_ai_models_token_cost.png` (Blind Fan-Out Token Burn)
- **Click Path:** `Dashboards -> AI Agents -> Models` (or `Explore -> Agents -> Models`)
- **Search / Filter Bar:**
  ```text
  release:[tracegate@v0,tracegate@v1]
  ```
- **What to Frame (Inner Model Breakdown Table + Token Chart Only):**
  - `deepseek-v4.1-flash-1214` request volume (`378 -> 203` model calls) and input/output token bars (`568k / 382k` vs `166k / 145k`).

### Shot 3 — `03_ai_tools_error_rate.png` (Bonus: 18 Live Broken Tool Calls)
- **Click Path:** `Dashboards -> AI Agents -> Tools` (or `Explore -> Agents -> Tools`)
- **Search / Filter Bar:**
  - First capture `release:tracegate@v0` (shows `query_error_events` with **`18` failures / `11.1%` error rate**), then optionally stitch beside `release:tracegate@v1` (**`0` failures / `0.0%`**).
- **What to Frame (Inner Tool Table Only):**
  - Tool names (`query_error_events`, `search_runbooks`, `fetch_git_blame_diff`, `inspect_service_metrics`, `run_canary_check`, `read_artifact_slice`, `draft_postmortem`) and error rate column.

### Shot 4 — `04_span_waterfall_v0_broken.png` (`INC-014` v0 Broken Tool + 3-Route Fan-Out)
- **Click Path:** `Explore -> Traces`
- **Search Query (Copy-Paste Exact Trace ID):**
  ```text
  trace:3305bf30a21e4ec49d251a52fed9f303
  ```
  *(Alternative filter: `gen_ai.conversation.id:tracegate-db1fda64382e-INC-014-v0_naive` → open Turn 1)*
- **What to Frame (Inner Waterfall + Right Span Inspector Only):**
  - Click the crimson `execute_tool query_error_events` error span so the right drawer displays `status: error` and `error.type: InvalidTimeWindowError`.
  - Keep the **3 overlapping parallel `gen_ai.chat` bars** (`release`, `runtime`, `symptoms`) + `judge` and total `10.93 s` duration clearly visible.

### Shot 5 — `05_span_waterfall_v1_clean.png` (`INC-014` v1 Preflight Breaker + Fast Path)
- **Click Path:** `Explore -> Traces`
- **Search Query (Copy-Paste Exact Trace ID):**
  ```text
  trace:024533e7a7164d1798362c7ec1c844dd
  ```
  *(Alternative filter: `gen_ai.conversation.id:tracegate-db1fda64382e-INC-014-v1_tracegate` → open Turn 1)*
- **What to Frame (Inner Waterfall + Right Span Inspector Only):**
  - Click the root `invoke_agent incident-triage-v1-tracegate` span so the right drawer shows `tracegate.preflight_error: InvalidPatternError`, `tracegate.breaker_open: true`, `tracegate.contract_fallback: true`, and `tracegate.gate: routine`.
  - Confirm `0` error spans and `4.28 s` total turn duration are clearly visible.

### Shot 6 — `06_conversations_multiturn_bloat.png` (Bonus: `INC-023` Multi-Turn Bloat vs Compaction)
- **Click Path:** `Explore -> Agents -> Conversations`
- **Exact Conversation IDs to Search & Compare Side-by-Side:**
  - **Before (`v0-naive`):**
    ```text
    gen_ai.conversation.id:"tracegate-db1fda64382e-INC-023-v0_naive"
    ```
    *(Turns 1 → 2 → 3 input tokens: `3,460 -> 7,389 -> 13,292`; Trace IDs: `1cd7f84387e64f2a95a56772f5c12c88`, `dab55297f45a4e388adc918d4b70c7d0`, `95c060c9621441788a13384c7523dcc2`)*
  - **After (`v1-tracegate`):**
    ```text
    gen_ai.conversation.id:"tracegate-db1fda64382e-INC-023-v1_tracegate"
    ```
    *(Turns 1 → 2 → 3 input tokens: `1,152 -> 3,117 -> 3,998` with `read_artifact_slice` on Turn 2; Trace IDs: `69408f3c22c9474c9dffa4885c08fba3`, `ee98038ab5c84eaa8cda2a1d7b350f04`, `ce32d6dc0511474c9dffa4885c08fba3`)*
- **What to Frame (Inner Conversations Panel Only):**
  - All 3 turns stitched under one `gen_ai.conversation.id`, highlighting the `13,292 -> 3,998` (`-69.9%`) Turn-3 input token drop.

### Shot 7 — `07_closed_loop_v3_consensus.png` (Closed-Loop `@v3` Consensus Guard on `CE-A3` / `HOL-103`)
- **Click Path:** `Explore -> Traces` (`statsPeriod=7d`)
- **Search Query (Copy-Paste Exact Trace ID):**
  ```text
  trace:0a11fc740c0742609dbb529335dc91db
  ```
- **What to Frame (Inner Waterfall + Right `Attributes` Drawer Filtered to `tracegate`):**
  - Root `gen_ai.invoke_agent` (`incident-triage-v3-tracegate`, `1.02 s`, `12` spans, `0` issues), sub-millisecond `read_artifact_slice` spans, parallel specialist spans (`243 ms` / `354 ms`), and right-hand attributes showing `canonicalized: true`, `consensus_guard_applied: true`, `cause: deploy`, `cause_source: consensus`, and `incident_id: HOL-103`.

---

## Final Pre-Upload Check

- [ ] Cropped strictly inside Sentry content viewport (zero browser chrome, zero URL bar, zero top-left org icon/slug).
- [ ] Zero PII, zero DSNs, zero API keys visible in any expanded span drawer.
- [ ] All 6 PNGs uploaded to DEV.to and image links updated in [`article/dev_to_submission.md`](./dev_to_submission.md).
