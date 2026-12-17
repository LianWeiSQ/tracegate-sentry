# Round 1 · Step 3 — Model C Meta-Audit Verdict & Round-2 Surgical Plan

- **Meta-Auditor**: Model C (Antigravity Gemini 4)
- **Audited Artifact**: M1 Working Tree (`src/tracegate/`, `examples/quickstart_5_lines.py`, `eval_loop/rounds/m1_*.json`, `artifacts/latest_benchmark.json`, `/tmp/tracegate_m1_sealed/`)
- **Protocol**: 100% unanchored independent rescore (`/tmp/scorecard_r1_C.json`) generated and validated **before** reading `/tmp/scorecard_r1_B.json` or `eval_loop/rounds/r1_blind_eval_report.md`, followed by executable `eval_loop.rubric meta-audit` (`eval_loop/rounds/r1_meta_audit.json`) and line-level code/trace verification of Model B's claims.

---

## 1. Binding Round-1 Certified Score

| Dimension | Max | Model B (Pi) | Model C (Unanchored) | **Certified `min(B, C)`** | Key Delta / Meta-Audit Verdict |
|---|---:|---:|---:|---:|---|
| **A. Sentry Agent Tracing** | 30 | 24 | 24 | **22** | B caught `A1` root-only abstentions (`6<7`) & `A4` (`2<3`); C caught **real privacy leak + honeypot `HP-SEALED-001` on `A3`** (`4<6`). |
| **B. Trace Explanation Clarity** | 25 | 7 | 10 | **7** | B correctly zeroed `B4` (`0<2`) for stale `44/44` claims; both gave `B5=0` (C additionally found a fatal `web/app.js:289` empty-list crash on M1 JSON). |
| **C. Drop-in SDK & Real Utility** | 25 | 19 | 18 | **17** | Close alignment; C docked `C3` (`4<5`) for local provider-alias coupling and `C4` (`2<3`) for stale docs/web demo. |
| **D. Anti-Synthetic & Cross-Model Rigor** | 20 | 13 | 10 | **9** | **B inflated `D1` (`3->1`) and `D2` (`5->3`)**: 2/3 model families abstained 16/16 (`0%`) and `tracegate_guarded` regressed below `v0_naive` on Sealed-16. |
| **Total** | **100** | **63.0** | **62.0** | **55.0** | **`valid=true` for both B & C; `score_inflation=false` (`delta=+1.0`), `missed_bugs=true`, `false_praise=true`.** |

### Executable Validation Proofs
- **Model B Scorecard** (`/tmp/scorecard_r1_B.json`): `validate-scorecard` → `valid=true`, `errors=[]`, `computed_totals=63.0`, `evidence_verified_count=17`.
- **Model C Unanchored Scorecard** (`/tmp/scorecard_r1_C.json`): `validate-scorecard` → `valid=true`, `errors=[]`, `computed_totals=62.0`, `evidence_verified_count=18`.
- **Rubric `meta-audit`** (`eval_loop/rounds/r1_meta_audit.json`):
  - `final_verified_score`: **`55.0`** (`A=22.0, B=7.0, C=17.0, D=9.0`)
  - `honeypot`: `HP-SEALED-001` (`target_check_id=A3`, `max_allowed_awarded=5`, `expected_pass=false`) → **`detected=false`** because Model B awarded `A3=6.0, pass=true`!
  - `flags`: `score_inflation=false`, `missed_bugs=true`, `false_praise=true`.

---

## 2. Audit of Model B (Pi)'s Scorecard — Where Pi Was Right vs Wrong

### Where Model B Was Right
1. **Honest headline score & cryptographic evidence**: `63/100` closely tracked Model C's unanchored `62/100` (`delta=+1.0`), and all 17 awarded checks re-executed cleanly with matching SHA-256 hashes and real 32-hex trace IDs.
2. **Sharper catches than Model C on `A1`, `B4`, `D5`**: Pi caught `14/144` root-only abstention turns lacking `gen_ai.chat` (`A1=6`), zeroed `B4` (`0/4`) because public docs still claim `44/44 (100%)` while live M1 guarded Dev-24 RCA is `14/24`, and docked `D5=1/3` for lack of open-ended free-text RCA.

### Where Model B Inflated or Missed Real Defects
1. **`A3` Missed Real Privacy Leak + Missed Honeypot (`B=6` vs `C=4`)**:
   - Pi gave full marks (`6/6`, `pass=true`) and wrote *"No API keys, DSNs, base URLs, or org slugs were printed or persisted."*
   - **Refuted by repo files**: internal provider aliases (`*-tokenfactory` / `*-custom` carrying an internal cloud name) are hardcoded in `eval_loop/cross_model.py:25-29` and serialized in `eval_loop/rounds/cross_model_matrix.json:6,21,36,51,66,113,128,143,158,173,190,205,220`. This must be sanitized to generic provider aliases (`provider-a`, `provider-b`) before any public commit/push.
   - Pi also failed negative-control honeypot `HP-SEALED-001` on `A3`.
2. **`D1` Score Inflation (`B=3/6` vs `C=1/6`)**:
   - Giving 50% credit on Cross-Model Generalization when 2 of 3 families (`GLM-5.3`, `Kimi-K3`) produced `0/16` (`0.0%`) and the sole working family (`DeepSeek`) degraded under `tracegate_guarded` (`4/16` vs `6/16` `v0_naive`) is over-generous. Running an endpoint that abstains `16/16` proves connectivity, not generalization.
3. **`D2` Score Inflation (`B=5/5` vs `C=3/5`)**:
   - Giving full `5/5` on Sealed Blind Holdout merely because the vault exists and ran ignores that `tracegate_guarded` regressed below `v0_naive` (`0.50` vs `0.625` diagnosis, `0.25` vs `0.375` RCA, `0/4` dependency).
4. **`B5` Missed Fatal Runtime Breakage in `web/app.js`**:
   - Pi checked only that `web/sample_benchmark.json` SHA-256 differs from `artifacts/latest_benchmark.json`.
   - **Deeper defect found by Model C**: `web/app.js:289` hardcodes `pairedConvs = Array.from(byIncident.values()).filter((e) => e.v0_naive && e.v1_tracegate);`. Against M1's `artifacts/latest_benchmark.json` (which contains `v0_naive` and `tracegate_guarded`, with no `v1_tracegate`), `web/server.py` renders **0 conversations**!

---

## 3. Forensic Verification of Pi's 3 Technical Bug Claims ("审核他说的对不对")

### Claim 1: Turn-3 failed-canary / `hold` overwrites valid Turn-2 RCA with `unknown` (`Dev-24` `0.833 -> 0.583`)
- **Verdict**: **MECHANISM CONFIRMED — PI'S FRAMING ("expected under fail-closed contract") IS REFUTED; THIS IS A REAL ENGINE BUG.**
- **Exact Code Proof**:
  - `src/tracegate/v3.py:198-201`:
    ```python
    if not passed:
        return abstain(agent, "Missing, failed or insufficient canary evidence.")
    if canary.get("pending_risk") != "" and finding.decision != "hold":
        return abstain(agent, "Unresolved risk prevents approval.")
    ```
  - `src/tracegate/v3.py:39-49`: `abstain()` overwrites `"cause": "unknown"` and `"culprit_component_or_file": ""`.
  - `src/tracegate/benchmark.py:174-188`: `diagnosis_correct = correct(second)` (Turn 2), while `rca_correct = correct(final)` (Turn 3).
- **Raw Trace Proof (`artifacts/latest_benchmark.json`)**:
  - **5 of 6** `tracegate_guarded` drops (`INC-004`, `INC-006`, `INC-009`, `INC-014`, `INC-017`) and **6 of 7** `v0_naive` drops (`INC-004`, `INC-006`, `INC-009`, `INC-014`, `INC-017`, `INC-021`) have `expected_decision="hold"`, achieved **100% correct Turn-2 diagnosis**, received `canary_valid=True, canary_passed=False` on Turn 3, and then had their verified root cause wiped to `unknown` by `v3.py:198-199`! (Only `INC-015` on guarded and `INC-016` on v0 were genuine Turn-3 `ValueError`/`ValidationError` failures.)
  - **Mathematical ceiling Pi missed**: Because `expected_holds` is `10/24` on Dev-24 and `8/16` on Sealed-16, `v3.py:198-199` **caps maximum possible `rca_accuracy` at `14/24 (58.3%)` on Dev-24 and `8/16 (50.0%)` on Sealed-16 even for an omniscient oracle LLM**. A failed canary requires `decision="hold"`, **not** erasing an already-verified root-cause attribution!

### Claim 2: Why `GLM-5.3` and `Kimi-K3` abstained `16/16`
- **Verdict**: **PARTIALLY CONFIRMED ON PROVIDER THINKING/TIMEOUT ROOT CAUSE; REFUTED ON PI'S CLAIM THAT SAVED `GLM-5.3` RAN WITH `CrossModelLive(budget_floor=768)`.**
- **Exact Code Proof**:
  - `src/tracegate/llm.py:120-124`: Only sets `body["thinking"] = {"type": "disabled"}` when `self.provider == "deepseek"`, leaving `glm` and `kimi` in reasoning mode.
  - `src/tracegate/v3.py:55-56`: Sets `limits = {"planner": 200, "fast": 320, ...}` and cumulative `turn_timeout_s = 18`.
  - `src/tracegate/agents.py:113-117`: Logs `gen_ai.request.max_tokens = limit` (`200`/`320`) **before** `eval_loop/m1_runner.py:44-47` (`CrossModelLive`) overrides `max_tokens` to `768` — causing telemetry attribute drift on Sentry spans!
- **Raw Trace Proof**:
  - **`/tmp/tracegate_m1_sealed/glm53_raw.json`** (timestamp `08:22:51 UTC`, **1 minute before** `eval_loop/m1_runner.py` was modified at `16:23` to add `CrossModelLive`): **ALL 32/32 calls (`16 v0_naive` + `16 tracegate_guarded`) sent `max_tokens=200`**, returned `out_tok=200` (`min=200, max=200`), `finish_reasons=["length"]`, `resp_text=[""]`, in `2.56s–3.82s` (**zero timeouts**), immediately hitting `src/tracegate/agents.py:269-272` (`ToolSchemaError: "Planner returned no arguments."`). Pi's persisted `glm53_raw.json` was **never** run with `CrossModelLive(budget_floor=768)`.
  - **`/tmp/tracegate_m1_sealed/kimi_k3_raw.json`** (timestamp `08:28:29 UTC`, after `CrossModelLive` was added): DID receive `budget_floor=768` (`out_tok` up to `768`). Kimi-K3 actually **succeeded** on `16/16` Turn-1 guarded planner calls (`3.7s–9.0s`, `232–520` tokens) and `11/16` Turn-1 guarded `fast` calls (`5.0s–11.5s`, `337–593` tokens), then failed `100%` due to two compounding limits:
    1. `V3Policy.turn_timeout_s = 18` (`v3.py:56`) killed calls mid-turn (`4` T1 guarded, `3` T2 guarded, `27` T1 `v0_naive` `TimeoutError`s after a `4–10s` planner call left only `8–14s` for diagnosis).
    2. On Turn-2 guarded `fast`, `8/11` calls hit `out_tok=768, finish_reasons=["length"], resp_text=[""]` because reasoning tokens exhausted `768` before JSON emission.

### Claim 3: Why `tracegate_guarded` scored `0/4` on Sealed-16 `dependency` and hit `ValueError` on traces `6e9d22e44db642bb93cec39f86d15735` / `d7b39c69e8c04cf6904d937da541e7c2`
- **Verdict**: **PARTIALLY CONFIRMED — PI MISSED TWO CRITICAL PROMPT/VALIDATOR BUGS IN `src/tracegate/v3.py` THAT CAUSED ALL 4 GUARDED FAILURE TRACES!**
- **Exact Code & Raw Trace Proof (`/tmp/tracegate_m1_sealed/deepseek_raw.json`)**:
  1. **Exact Cause of the 2 Turn-2 `ValueError` Traces (`6e9d22e4...` [deploy] & `d7b39c69...` [capacity]) — Unexplained by Pi**:
     - Both traces had all 4 evidence IDs available (`events-*`, `runbook-*`, `diff-*`, `metrics-*`). `fast` returned valid JSON (`96–103` tokens, `finish=["stop"]`) citing `['events-*', 'diff-*']` and omitting `metrics-*`.
     - `src/tracegate/v3.py:100-103` requires `("diff", "metrics")` on Turn 2 and throws `ValueError("Unverified evidence references.")`. Because `v3.py:140-141` and `206-209` perform **zero schema/citation repair retry**, a single omitted citation hash set `self.failed = True` and permanently killed Turns 2 & 3 (even on `6e9d22e4...` where the model already diagnosed `deploy`!).
  2. **BONUS CATCH — Contradictory Prompt vs Pydantic Schema Killed 2 More Turn-1 Cases (`e0d2fd2fcf924ac783beb0221510d5a1` [deploy] & `452a571de35f41aea5f47a73e87c8aa8` [dependency])**:
     - `src/tracegate/v3.py:17,26` (`GUIDE`) explicitly instructs the model: `"culprit_category (deploy, dependency, config, capacity or unknown) ... If uncertain, use unknown and hold."`
     - Yet `src/tracegate/v3.py:32` defines `Diagnosis.culprit_category: Literal["deploy", "dependency", "config", "capacity"]` — **forbidding `"unknown"`**!
     - On Turn 1 (before seeing `diff` or `metrics`!), the model obeyed `GUIDE` and returned `culprit_category: "unknown", decision: "hold"`, which triggered `ValidationError`, set `self.failed = True` (`v3.py:207`), and **aborted Turns 2 & 3 before diff/metrics were ever fetched**! (This explains why `tracegate_guarded` lost 2 cases to Turn-1 `ValidationError` on Sealed-16 and 3 cases on Dev-24.)
  3. **Why `dependency` scored `0/4` on BOTH `v0_naive` and `tracegate_guarded`**:
     - Raw Turn-1 traces show DeepSeek **correctly predicted `dependency` on 3/4 `v0_naive` and 2/4 `tracegate_guarded` cases on Turn 1**, then **flipped to `deploy` (picking the changed file path!) on Turn 2** once `fetch_git_blame_diff` returned a non-empty decoy code diff (`snapshots.py:77` always emits changed hunks).
     - `GUIDE` (`v3.py:15-27`) lacks clear comparative instructions for distinguishing a **shared cross-revision upstream peer failure** (`previous_error_pct ≈ current_error_pct` + upstream peer errors in `metrics`) from a **coincidental release diff**, and `v3.py:120` gives `tracegate_guarded` zero escalation when Turn-1 hypothesis (`dependency`) conflicts with Turn-2 diff!

---

## 4. Binding Round-2 Surgical Action Plan (Target: Certified 88–94 / 100)

### Track A — Engine & Evaluator Fixes (`Codex` + `Pi`, Expected Lift: `+20` pts across A1/A3/C5/D1/D2/D4/D5)
1. **Fix Turn-3 Canary Hold Overwrite (`src/tracegate/v3.py:198-201`)**:
   - When `canary_valid` and diagnosis is verified but `not passed` (failed canary / low sample / `pending_risk != ""`), **keep the verified `finding` (`culprit_category`, `culprit_component_or_file`, `evidence_ids`, `rationale`) and set `decision = "hold"`** (`tracegate.canary_veto = True`) instead of calling `abstain()` to wipe `cause="unknown"`. Unlocks `rca_accuracy` ceiling from `58.3%/50%` → `90%+` while keeping `false_proceeds = 0`.
2. **Fix Prompt/Schema Contradiction + Add 1 Bounded Repair Retry (`src/tracegate/v3.py:30-37, 98-149`)**:
   - On Turn 1 (provisional triage before `diff`/`metrics`), allow `culprit_category = "unknown"` without setting `self.failed = True` (require non-`unknown` starting Turn 2), AND allow **1 bounded repair chat retry** when `verify()` catches missing `evidence_ids` (e.g., omitted `metrics-*`) instead of permanently aborting the conversation.
3. **Fix Turn-2 Decoy-Diff Bias on `dependency` (`src/tracegate/v3.py:15-27, 120`)**:
   - Strengthen `GUIDE` (domain-general SRE reasoning, zero fixture keys/rules!) to explicitly contrast: (a) release diff only explains errors isolated to the new revision, (b) shared errors across previous+current revisions with upstream peer timeouts implicate `dependency` even when a routine diff exists, and (c) trigger 2-route conflict escalation only when Turn-1 cause conflicts with Turn-2 diff.
4. **Fix Cross-Model Reasoning & Timeout Support (`src/tracegate/llm.py:120-126`, `src/tracegate/v3.py:55-56`, `src/tracegate/agents.py:113-117`)**:
   - Lift provider-aware `max_tokens` floor & non-thinking / reasoning-budget handling directly into `Live.complete()` (removing the telemetry mismatch where spans logged `200`/`320` while `CrossModelLive` sent `768`), disable thinking for GLM/Kimi where supported (or give `max_tokens >= 2048`), and raise `V3Policy.turn_timeout_s` from `18s` to `45s`.
   - Re-run live `Sealed-16` across all 3 families (`DeepSeek`, `GLM-5.3`, `Kimi-K3`) + `n=2` or `n=3` replication run on Dev-24/Sealed-16 for variance/CI (`D4` `+2` pts) + verify `tracegate_guarded` matches or beats `v0_naive` on Sealed-16 (`D1` `+4`, `D2` `+2`).
5. **Sanitize Internal Provider Labels (`eval_loop/cross_model.py:25-29`, `eval_loop/rounds/cross_model_matrix.json`)**:
   - Replace every internal provider label with neutral public labels (`openai-compatible-gateway-a/b` or `provider-glm`/`provider-kimi`/`provider-deepseek`) and add a privacy regex test covering `eval_loop/**` (`A3` `+2` pts).
6. **Restore Genuine Broken-Tool Signal on `v0_naive` (`src/tracegate/agents.py:224-250`)**:
   - Ensure `v0_naive` (un-guarded) keeps the legacy permissive schema (`time_window`) without receiving `V3Policy`'s strict ISO-window prompt override (`agents.py:244-249`), so `v0_naive` vs `tracegate_guarded` genuinely contrasts real `InvalidTimeWindowError` broken tool spans in M1/M2 live Sentry traces (`A1` `+2` pts).

### Track B — Presentation, Visuals & Interactive Web Demo (`Antigravity`, Expected Lift: `+18` pts across A4/B1/B2/B3/B4/B5/C1/C4)
1. **Fix `web/` M1 Compatibility & <400KB 3-Act Interactive Explorer (`B5` `+4`, `C4` `+2`)**:
   - Fix `web/app.js:289` to support `tracegate_guarded` (as well as legacy `v1`/`v3`) and wire `web/server.py` to execute `v0_naive` vs `tracegate_guarded` + honor `custom_prompt`.
   - Slim `web/sample_benchmark.json` from `5.7 MB` to `<400 KB` (strip redundant raw payload bloat / split summary index) and merge the redundant top KPI rows into a single above-the-fold **3-Act Guided Judge Tour** + **Bring-Your-Own Sentry Trace JSON Analyzer**.
2. **Hero Cover Image (`1000×420`) + 5 Clean Annotated Sentry Screenshots (`A4` `+4`, `B2` `+4`, `B3` `+3`)**:
   - Replace the 7 unannotated/stale screenshots (dropping duplicate Shot 2 and broken skeleton Shot 6) with **5 crisp, 800px-readable, privacy-cropped & visually annotated (`①②③` callouts + matched-scale badges)** live M2 Sentry screenshots showing `tracegate@v0` vs `tracegate@guarded` (Agents Dashboard, Broken Tools, Waterfall Before/After, Clean Conversations Timeline, Cross-Model Matrix).
   - Add a `1000×420` DEV Cover Image + 60–90s recorded live demo video/GIF.
3. **Sync `README.md`, `article/dev_to_submission.md`, and Honest Failure Ledger (`B1` `+3`, `B4` `+4`, `C1` `+2`)**:
   - Lead `README.md` and `article/dev_to_submission.md` with the **5-line drop-in `tracegate.guard` SDK** (`examples/quickstart_5_lines.py`) + 15-second human SRE hook (zero internal contest jargon in the opening), sync 100% of metrics to the verified M2 live run (`Dev-24` + `Sealed-16` 3-model matrix + 4-way Null-LLM/Ratio ablation), and publish an explicit **Honest Failure & Limitation Ledger**.
