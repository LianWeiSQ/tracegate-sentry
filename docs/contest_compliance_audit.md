# Sentry Agent Tracing Challenge — Official Rules & Compliance Audit

**Challenge Page:** `https://dev.to/challenges/sentry-2026-12-02`  
**Official Rules:** `https://dev.to/page/sentry-2026-12-02-contest-rules`  
**Submission Deadline:** **December 27, 2026 at 11:59 PM PST** (**December 28, 2026 at 15:59 BJT**)  
**Prize Pool:** $3,000 USD total ($1,000 × 3 winners)  
**Verified Live Run:** `db1fda64382e` on `deepseek-v4.1-flash-1214` (`144/144` HTTP 200 to Sentry Cloud, `48` Conversations, `581` live LLM calls, `1,040` GenAI spans, `sentry-sdk 3.1.0`)

---

## 1. Eligibility & Procedural Rules Audit

| Rule Category | Official Requirement | TraceGate Compliance Status | Notes |
|---|---|---|---|
| **Age & Eligibility** | Entrants must be 18+ years old and in an eligible jurisdiction (void where prohibited). | **Verify at publish** | Confirm DEV account eligibility before publishing. |
| **Entry Limit** | Maximum **one (1) submission per participant** (solo or team). | **Compliant** | Single DEV post for TraceGate. |
| **Team Rules** | Solo or team of up to 4 members; single submission post listing all team members' DEV handles. | **Compliant** | Confirm final author/team handle list at publish time. |
| **Submission Deadline** | Published on DEV before `2026-12-27 23:59 PST` (`2026-12-28 15:59 BJT`). | **On track** | Live benchmark & article complete well ahead of deadline. |
| **Required Tags** | Post must include `#devchallenge` and `#sentrychallenge` (max 4 tags total on DEV). | **Compliant** | `article/dev_to_submission.md` sets `tags: devchallenge, sentrychallenge, ai, observability`. |
| **Template Attribution** | Must include official challenge attribution link. | **Compliant** | Line 1: `*This is a submission for the [Sentry Agent Tracing Challenge](https://dev.to/challenges/sentry-2026-12-02)*`. |
| **Originality & Telemetry Integrity** | Original work with authentic, non-fabricated live Sentry telemetry. | **Compliant** | 100% original codebase; all metrics in `article/dev_to_submission.md`, `README.md`, `artifacts/latest_benchmark.json`, and `web/sample_benchmark.json` come directly from verified live run `db1fda64382e` (`144/144 HTTP 200`). |

---

## 2. Official Submission Template Sections Audit

| Required Section | Present in `article/dev_to_submission.md`? | Status | Remaining Final-Publish Step |
|---|---|---|---|
| `## What I Built` | Yes | **Finalized** | None (synced with live `db1fda64382e` run). |
| `## Demo` | Yes | **Ready for URLs** | Deploy `web/` to GitHub Pages / Cloudflare Pages & attach walkthrough video link. |
| `## Code` | Yes | **Ready for URL** | Confirm public GitHub repo + MIT license & insert repo URL. |
| `## How I Traced My Agent with Sentry` | Yes | **Finalized** | Matches `src/tracegate/telemetry.py` (`sentry-sdk 3.1.0`) and `privacy.py`. |
| `## What the Traces Showed` — **1. Performance** | Yes | **Finalized** | Exact live `deepseek-v4.1-flash-1214` table (`950,042 -> 310,439` tokens `-67.3%`, `$0.3143 -> $0.1117` `-64.5%`, P50 `8.23 s -> 3.97 s`, P95 `34.57 s -> 18.38 s`) + honest trade-offs (`INC-023` Turn 3 `21.13 s` vs `19.87 s`). |
| `## What the Traces Showed` — **2. What went wrong** | Yes | **Finalized** | Covers all 3 live pathologies with exact `INC-014` (`3305bf30a21e4ec49d251a52fed9f303`) and `INC-023` (`tracegate-db1fda64382e-INC-023-v0_naive`) citations. |
| `## What the Traces Showed` — **3. How I fixed it** | Yes | **Finalized** | Exact `src/tracegate/agents.py` snippets + `INC-014` `v1` trace `024533e7a7164d1798362c7ec1c844dd` (`4.28 s` vs `10.93 s`, `0` broken tools). |
| `## Traces and Screenshots` | Yes | **Ready for 6 PNGs** | Capture 6 cropped Sentry UI screenshots using `article/screenshot_shotlist.md` and upload to DEV. |
| `## Bonus` | Yes | **Finalized** | Quantifies all 3 bonus pillars (`Conversations`, `broken tool calls`, `wasted tokens`) from live run `db1fda64382e`. |

---

## 3. Judging Criteria Alignment Matrix

| Official Judging Criterion | TraceGate Live Evidence |
|---|---|
| **1. Meaningful use of Sentry Agent Tracing** | `sentry-sdk 3.1.0` Span v2 hierarchy (`gen_ai.invoke_agent`, `gen_ai.chat`, `gen_ai.execute_tool`), `sentry_sdk.ai.set_conversation_id`, isolated releases (`tracegate@v0` / `tracegate@v1`), provider-reported usage across all `581` live calls, `144/144` HTTP 200 delivery. |
| **2. How clearly the traces are explained** | Staff-SRE postmortem narrative citing real live trace IDs (`3305bf30a21e4ec49d251a52fed9f303`, `024533e7a7164d1798362c7ec1c844dd`), exact conversation IDs (`tracegate-db1fda64382e-INC-023-*`), and honest trade-offs (`INC-023` Turn 3 latency, `28/72` escalated turns, `20/24` fast-only ablation). |
| **3. Originality & creativity** | Production-grade 24-incident / 3-turn SRE RCA benchmark paired with a zero-login static **Sentry-Style GenAI Span Waterfall Diff Explorer** (`web/`) backed by the exact live run. |
| **4. Bonus: `Conversations`** | 48 live stitched conversations showing `3,187 -> 7,360 -> 13,127` vs `1,493 -> 2,240 -> 3,174` mean input tokens (`-75.8%` by Turn 3). |
| **4. Bonus: `broken tool calls`** | `18` real live `InvalidTimeWindowError` tool failures (`11.1%` error rate) reduced to `0` (`-100%`) via preflight contract validation + fingerprinted circuit breaker. |
| **4. Bonus: `wasted tokens`** | Cuts total live tokens by **`-67.3%`** (`950,042 -> 310,439`, eliminating a `3.06×` token bill) and estimated cost per resolved incident by **`-64.5%`** (`$0.01310 -> $0.00465`). |
| **5. Required Demo (Working Link or Video)** | Zero-login static `web/` deployment + local live runner (`web/server.py`) + 90-second video walkthrough. |

---

## 4. Final Pre-Publish Gate Checklist

- [x] Execute full 24-incident live benchmark on `deepseek-v4.1-flash-1214` with `144/144` HTTP 200 to Sentry Cloud (`run db1fda64382e`).
- [x] Sync `web/sample_benchmark.json` directly from `artifacts/latest_benchmark.json`.
- [x] Sync all live metrics, trace IDs, and conversation IDs into `README.md`, `article/dev_to_submission.md`, `article/screenshot_shotlist.md`, and `docs/`.
- [x] Verify `.env` is untracked/ignored and zero secrets, DSNs, or private org names exist in any tracked file.
- [ ] Capture the 6 cropped Sentry UI screenshots per [`article/screenshot_shotlist.md`](../article/screenshot_shotlist.md) (strictly inner chart/waterfall area — no browser URL bar or top-left org icon).
- [ ] Deploy `web/` to GitHub Pages or Cloudflare Pages and fill `[HOSTED-DEMO-URL]`, `[DEMO-VIDEO-URL]`, and `[REPO-URL]` in [`article/dev_to_submission.md`](../article/dev_to_submission.md).
- [ ] Publish on DEV before **2026-12-27 23:59 PST (2026-12-28 15:59 BJT)** with tags `devchallenge`, `sentrychallenge`.
