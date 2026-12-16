# Sentry Agent Tracing Challenge — Official Rules & Compliance Audit

**Challenge Page:** `https://dev.to/challenges/sentry-2026-12-02`  
**Official Rules:** `https://dev.to/page/sentry-2026-12-02-contest-rules`  
**Submission Deadline:** **December 27, 2026 at 11:59 PM PST** (**December 28, 2026 at 15:59 BJT**)  
**Prize Pool:** $3,000 USD total ($1,000 × 3 winners)

This audit maps every mandatory rule, disqualification guardrail, and official judging criterion against TraceGate's repository deliverables so zero technical or procedural disqualifications can occur.

---

## 1. Eligibility & Procedural Rules Audit

| Rule Category | Official Requirement | TraceGate Compliance Status | Owner / Verification Action |
|---|---|---|---|
| **Age & Eligibility** | Entrants must be 18+ years old and in an eligible jurisdiction (void where prohibited). | **Verify before submit** | Confirm author's DEV account eligibility before publishing. |
| **Entry Limit** | Maximum **one (1) submission per participant** (solo or team). | **Compliant** | Single DEV post for TraceGate; no duplicate entries. |
| **Team Rules** | Solo or team of up to 4 members; single submission post listing all team members' DEV handles. | **Compliant (Solo / Team ready)** | Confirm final author/team handle list at top/footer of DEV post if collaborating. |
| **Submission Deadline** | Published on DEV before `2026-12-27 23:59 PST` (`2026-12-28 15:59 BJT`). | **On track** | Target final publish ≥ 24 hours before deadline to avoid last-minute upload/DNS issues. |
| **Required Tags** | Post must include `#devchallenge` and `#sentrychallenge` (max 4 tags total on DEV). | **Compliant** | Frontmatter in `article/dev_to_submission.md` sets `tags: devchallenge, sentrychallenge, ai, observability`. |
| **Template Attribution** | Must include official challenge attribution link. | **Compliant** | Line 1 of `article/dev_to_submission.md`: `*This is a submission for the [Sentry Agent Tracing Challenge](https://dev.to/challenges/sentry-2026-12-02)*`. |
| **Originality & Code Integrity** | Original work created for/adapted honestly for the challenge; no plagiarized third-party contest code or fabricated telemetry presented as live. | **Compliant** | 100% original TraceGate codebase; bundled fixture is explicitly labeled (`Bundled Benchmark Fixture`) in the UI until live Phase 2 Sentry run replaces `[DATA-SYNC]` fields. |

---

## 2. Official Submission Template Sections Audit

| Required Section | Present in `article/dev_to_submission.md`? | Phase 1 Status | Phase 2 Action Required |
|---|---|---|---|
| `## What I Built` | Yes | Complete | Final proofread against shipped `src/tracegate/` code. |
| `## Demo` | Yes | Complete (instructions + slots) | Deploy `web/` to GitHub Pages / Cloudflare Pages, record 90s walkthrough video, replace `[DATA-SYNC]` URLs. |
| `## Code` | Yes | Complete | Verify repo is **Public** with `MIT` license and replace `[DATA-SYNC]` repo URL. |
| `## How I Traced My Agent with Sentry` | Yes | Complete | Verify `sentry_sdk` snippet matches final `src/tracegate/` implementation line-for-line. |
| `## What the Traces Showed` — **1. Performance (latency/tokens/cost)** | Yes | Complete (`[DATA-SYNC]` table + honest trade-offs) | Sync exact live run metrics from `artifacts/latest_benchmark.json`. |
| `## What the Traces Showed` — **2. What went wrong** | Yes | Complete (all 3 pathologies) | Verify cited incident IDs & error rates match live Sentry run. |
| `## What the Traces Showed` — **3. How I fixed it** | Yes | Complete (all 3 fixes + code) | Confirm snippets match final `src/tracegate/` code. |
| `## Traces and Screenshots` | Yes | Complete (6 structured slots) | Capture & attach all 6 PII-checked Sentry UI screenshots + live `trace_id` values. |
| `## Bonus` | Yes | Complete (all 3 bonus themes) | Cross-check bonus metrics against live Sentry `Conversations`, `Tools`, and `Models` views. |

---

## 3. Judging Criteria Alignment Matrix

| Official Judging Criterion | How TraceGate Maximizes Score | Concrete Evidence |
|---|---|---|
| **1. Meaningful use of Sentry Agent Tracing** | Full OpenTelemetry GenAI span hierarchy (`gen_ai.invoke_agent`, `gen_ai.chat`, `gen_ai.execute_tool`), exact token accounting (`gen_ai.usage.*`), model tracking (`gen_ai.request.model`), error attribution (`error.type`), and `gen_ai.conversation.id` stitching with PII redaction. | `article/dev_to_submission.md`, `docs/architecture.md`, `src/tracegate/` |
| **2. How clearly the traces are explained** | Staff-SRE postmortem narrative linking exact Sentry views (`Overview`, `Models`, `Tools`, `AI Spans`, `Conversations`) to concrete root causes, quantitative A/B metrics, and **honest trade-offs** (gate latency tax on SEV1, artifact compaction edge case on `INC-2026-020`, honest upstream 503 circuit-breaker trip). | `article/dev_to_submission.md`, `article/screenshot_shotlist.md` |
| **3. Originality & creativity** | Purpose-built production SRE multi-turn RCA benchmark (24 conversations / 72 turns) paired with an interactive **Sentry-style GenAI Span Waterfall Diff Explorer** that judges can explore in-browser with zero login friction *and* run locally against their own Sentry DSN. | `web/index.html`, `web/app.js`, `web/server.py` |
| **4. Bonus: `Conversations`** | Dedicated multi-turn `gen_ai.conversation.id` grouping exposing Turn 1 → Turn 2 → Turn 3 quadratic input token growth and verifying flat compacted curves after `artifact://<sha256>`. | `web/` Token Curve panel + Shot 6 (`06_conversations_multiturn_bloat.png`) |
| **4. Bonus: `broken tool calls`** | Explicit `gen_ai.execute_tool` `ToolSchemaValidationError` retry storm diagnosis and 97%+ error rate reduction via pre-execution schema contract + fingerprinted circuit breaker. | `web/` red error spans + Shot 3 (`03_ai_tools_error_rate.png`) & Shot 4 |
| **4. Bonus: `wasted tokens`** | Exposes *two* separate token-waste mechanisms (blind 3-route parallel fan-out + quadratic raw-JSON history bloat) with exact per-turn and per-resolved-incident cost breakdown. | `web/` amber redundant spans + Shot 2 (`02_ai_models_token_cost.png`) |
| **5. Required Demo (Working Link or Video)** | Delivers **both**: (a) zero-login static hosted interactive demo (`web/`), (b) local live-trace server (`python3 web/server.py`), and (c) 90-second video walkthrough slot. | `web/`, `article/dev_to_submission.md` (`## Demo`) |

---

## 4. Security, Privacy & Disqualification Risk Guardrails

- **No leaked secrets or DSNs:** Verify `git status` and all committed files (`web/`, `article/`, `docs/`, `artifacts/`) contain zero `SENTRY_DSN`, `OPENAI_API_KEY`, `ANTHROPIC_API_KEY`, or personal tokens.
- **No fabricated live telemetry:** Any numbers from the deterministic offline fixture MUST remain visibly labeled as fixture/offline until replaced by a verified live LLM + Sentry DSN run in Phase 2.
- **Zero-error static demo:** Before publishing, confirm the hosted static link loads cleanly in an incognito browser with zero console errors and zero broken images/404s.

---

## 5. Phase 2 Pre-Submission Release Gate Checklist

Do **not** flip `published: true` on DEV until every item below is checked off:

- [ ] Run full 24-conversation / 72-turn benchmark against live LLM + live `SENTRY_DSN`, producing fresh `artifacts/latest_benchmark.json`.
- [ ] Copy/sync verified benchmark JSON (or publish `web/` with updated `web/sample_benchmark.json` from the live run) so the hosted static demo displays exact live numbers.
- [ ] Capture all 6 screenshots from Sentry UI per [`article/screenshot_shotlist.md`](../article/screenshot_shotlist.md) and pass the PII & Secret Redaction Verification check.
- [ ] Replace **every** `[LIVE-SENTRY-SYNC]` placeholder in [`article/dev_to_submission.md`](../article/dev_to_submission.md) (verify `grep -n "LIVE-SENTRY-SYNC" article/dev_to_submission.md` returns 0 lines).
- [ ] Verify GitHub repo is Public, has an open-source license, and `README.md` matches the exact demo commands in the DEV post.
- [ ] Test hosted Demo URL in a fresh incognito browser window and verify 90-second video plays without login walls.
- [ ] Publish on DEV before **2026-12-27 23:59 PST (2026-12-28 15:59 BJT)** with tags `devchallenge`, `sentrychallenge`.
