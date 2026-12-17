# Sentry Agent Tracing Challenge — Official Rules & Compliance Audit

**Challenge Page:** `https://dev.to/challenges/sentry-2026-12-02`  
**Official Rules:** `https://dev.to/page/sentry-2026-12-02-contest-rules`  
**Submission Deadline:** **December 27, 2026 at 11:59 PM PST** (**December 28, 2026 at 15:59 BJT**)  
**Prize Pool:** $3,000 USD total ($1,000 × 3 winners)  
**Verified Live Telemetry (`sentry-sdk 3.1.0`):** Dev-24 4-arm ablation (`artifacts/latest_benchmark.json`, run `f4de9f811e3a`, `2,306,152 -> 98,499` tokens `−95.73%`, `24 -> 0` broken tools, persisted `144/144` traces & `174/174` Sentry HTTP 200 envelopes), label-free `Sealed-16 v3` 3-model blind matrix (`288/288` HTTP 200 across `deepseek-v4.1-flash`, `kimi-k3`, `glm-5.3`; label-flip invariance `f03f610b...84233` `0` bytes changed), 3-run repeatability (`144/144` HTTP 200; `432/432` total sealed receipts), and live open-ended `diagnose-real` (`tracegate@v4-real-cli`, trace `60177a4c09114c43a2f898508da2cab2`, HTTP 200).

---

## 1. Eligibility & Procedural Rules Audit

| Rule Category | Official Requirement | TraceGate Compliance Status | Notes |
|---|---|---|---|
| **Entry Limit** | Maximum **one (1) submission per participant**. | **Compliant** | Single DEV post (`article/dev_to_submission.md`). |
| **Submission Deadline** | Published on DEV before `2026-12-27 23:59 PST` (`2026-12-28 15:59 BJT`). | **Compliant** | Published and updated well ahead of deadline. |
| **Required Tags** | Must include `#devchallenge` and `#sentrychallenge`. | **Compliant** | Frontmatter sets `tags: devchallenge, sentrychallenge`. |
| **Template Attribution** | Official challenge attribution link. | **Compliant** | `*This is a submission for the [Sentry Agent Tracing Challenge](https://dev.to/challenges/sentry-2026-12-02)*`. |
| **Originality & Telemetry Integrity** | Authentic, non-fabricated live Sentry telemetry. | **Compliant** | 100% original codebase (`tracegate.guard` SDK, benchmark, `diagnose-real`, explorer), backed by `Null-LLM = 0%` falsification gate and live Sentry HTTP 200 receipts. |

---

## 2. Official Submission Template Sections Audit

| Required Section | Present in `article/dev_to_submission.md`? | Status |
|---|---|---|
| `## What I Built` + 5-Line `tracegate.guard` + `diagnose-real` | Yes | **Synced** |
| `## Demo` (`<400 KB` GitHub Pages Explorer + Trace Doctor + Walkthrough GIF) | Yes | **Synced** |
| `## Code` (`{% github LianWeiSQ/tracegate-sentry %}`) | Yes | **Synced** |
| `## How I Traced My Agent with Sentry` (`sentry-sdk 3.1.0`) | Yes | **Synced** |
| `## What the Traces Showed` (Performance, What went wrong, How I fixed it) | Yes | **Synced** |
| `## Traces and Screenshots` (Cover + GIF + 5 annotated inner-cropped PNGs) | Yes | **Synced** |
| `## Honest Failure & Falsification Ledger` (4-way ablation + 3-model matrix + variance) | Yes | **Synced** |
| `## Bonus` (`Conversations`, `broken tool calls`, `wasted tokens`) | Yes | **Synced** |

---

## 3. Judging Criteria Alignment Matrix

| Official Judging Criterion | TraceGate Live Evidence |
|---|---|
| **1. Meaningful use of Sentry Agent Tracing** | `sentry-sdk 3.1.0` Span v2 hierarchy (`gen_ai.invoke_agent`, `gen_ai.chat`, `gen_ai.execute_tool`), `sentry_sdk.ai.set_conversation_id`, isolated per-release clients (`tracegate@v0`, `tracegate@guarded`, `tracegate@v4-real-cli`), sibling span concurrency, deterministic PII redaction, and `ReceiptTransport` HTTP 200 verification. |
| **2. How clearly the traces are explained** | Staff-SRE postmortem citing verified trace IDs (`f70879c3bc5f487095ce3863dbe44778`, `9fe12c633e704d70b1d9faf1e8688961`, `718b81ccd8db4612ae364d45745caa58`, `bbb7dc1257e44f83a5dd8bf607aa1e4a`, `4a520e430c7d46fe8a4b5c62a7c4f4e5`, `60177a4c09114c43a2f898508da2cab2`), annotated screenshots, and an honest failure & variance ledger (including `S10` `glm-5.3` decoy trace `99dcd6a9fa0f424b833ec5e446ae8821`). |
| **3. Originality & Real-World Utility** | 5-line drop-in `tracegate.guard` SDK (`examples/quickstart_5_lines.py`), open-ended `diagnose-real` crash analyzer, and `<400 KB` 3-Act Explorer + client-side Bring-Your-Own-Trace Doctor. |
| **4. Bonus: `Conversations`, `broken tool calls`, `wasted tokens`** | `Conversations`: Turn 3 mean input `36,279 -> 1,005` (`−97.2%`); `broken tool calls`: `24 -> 0` on Dev-24 (`29–35 -> 0` per model on Sealed-16 v3); `wasted tokens`: `2,306,152 -> 98,499` (`−95.73%`) on Dev-24 and `−89.05%` to `−95.96%` across 3 model families. |
| **5. Required Demo** | Live static Explorer + Trace Doctor at `https://lianweisq.github.io/tracegate-sentry/` + 5-step walkthrough GIF + local `web/server.py`. |
