# TraceGate Round 2 Blind Re-Evaluation Gate — `v3_tracegate` Unseen-20 Verification

Generated: `2026-12-16T13:17:24.131092+00:00` · model `deepseek-v4.1-flash-1214` (`deepseek`) · mode `live` · Sentry SDK `3.1.0`

## VERDICT: PROMOTE_TO_STAGE_3

| Required promotion gate check | Result |
| --- | --- |
| `anti_cheat_passed` | PASS |
| `ce_a3_resolved` | PASS |
| `unseen20_20_of_20` | PASS |
| `counter_examples_8_of_8` | PASS |
| `dev24_24_of_24` | PASS |
| `all44_44_of_44` | PASS |
| `zero_broken_tools_unseen` | PASS |
| `zero_retry_tokens_unseen` | PASS |
| `massive_token_gain_vs_v1_unseen` | PASS |
| `massive_latency_gain_vs_v1_unseen` | PASS |
| `surpasses_v0_all44` | PASS |

## 1. Anti-overfitting / anti-cheat audit (run before live benchmark)

- `anti_cheat_passed`: **True**
- Diff audited: `0539ea8..268628d` (`268628decb052559cf5c026fa84891516bc67d4c`)
- Changed `src/` files: `src/tracegate/agents.py`, `src/tracegate/cli.py`, `src/tracegate/telemetry.py`, `src/tracegate/v3.py`
- Added diff lines scanned: **259**; forbidden diff matches: **0**; full-src forbidden matches: **0**.
- Evidence: Zero occurrences of eval_loop/HOL-/CE-A/CE-B/HH-/holdout/counter_a|counter_b, holdout service names, deep-tail clue tokens, artifact-benchmark paths, or expected_rca in the 0539ea8..268628d src diff (and zero holdout-exclusive markers in the full src tree). Audited policy/evidence modules (src/tracegate/v2.py, src/tracegate/v3.py, src/tracegate/evidence.py) implement general evidence indexing, conflict/consensus gating, canary provenance and deterministic decision logic only.

## 2. Sentry Cloud delivery (`tracegate-holdout@v3`)

- Expected v3 turn traces: **60** (60 turns for 20 cases).
- Confirmed HTTP 200 with matching release: **60/60**.
- Receipt status counts: `{'200': 60}`; failed/missing: **0**.

## 3. Four-generation scoreboard: @v0 -> @v1 -> @v2 -> @v3

| Suite | Variant | Cases | RCA pass@1 | Decision acc | Decision policy consistency | Tokens/Success | Total Tokens | Turn P50 ms | Turn P95 ms | Broken Tools | Retry Tokens |
| --- | --- | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: |
| Dev-24 | @0 | 24/24 (1.00) | 0.88 | 0.88 | 39,585.1 | 950,042 | 8228.4 | 34567.1 | 18 | 22,125 |
| Dev-24 | @1 | 24/24 (1.00) | 0.75 | 0.92 | 12,935.0 | 310,439 | 3970.3 | 18379.3 | 0 | 3,477 |
| Dev-24 | @2 | 24/24 (1.00) | 1.00 | 1.00 | 4,518.9 | 108,453 | 712.5 | 1304.0 | 0 | 0 |
| Dev-24 | @3 | 24/24 (1.00) | 1.00 | 1.00 | 3,272.2 | 78,534 | 580.2 | 977.4 | 0 | 0 |
| Hard-Holdout-12 | @0 | 12/12 (1.00) | 0.92 | 0.92 | 41,310.6 | 495,727 | 10244.5 | 29699.6 | 11 | 18,459 |
| Hard-Holdout-12 | @1 | 12/12 (1.00) | 0.83 | 0.92 | 14,499.5 | 173,994 | 5049.1 | 19626.1 | 0 | 6,413 |
| Hard-Holdout-12 | @2 | 12/12 (1.00) | 1.00 | 1.00 | 5,556.8 | 66,682 | 765.4 | 1752.7 | 0 | 0 |
| Hard-Holdout-12 | @3 | 12/12 (1.00) | 1.00 | 1.00 | 3,766.4 | 45,197 | 610.7 | 1096.9 | 0 | 0 |
| Counter-Examples-8 | @0 | 7/8 (0.88) | 0.50 | 0.50 | 47,482.1 | 332,375 | 9454.4 | 25326.9 | 9 | 11,638 |
| Counter-Examples-8 | @1 | 5/8 (0.62) | 0.62 | 0.62 | 24,469.6 | 122,348 | 5211.5 | 16702.6 | 0 | 6,040 |
| Counter-Examples-8 | @2 | 7/8 (0.88) | 1.00 | 1.00 | 7,664.0 | 53,648 | 1012.2 | 1368.7 | 0 | 0 |
| Counter-Examples-8 | @3 | 8/8 (1.00) | 1.00 | 1.00 | 4,197.2 | 33,578 | 605.9 | 1252.2 | 0 | 0 |
| Unseen-20 | @0 | 19/20 (0.95) | 0.75 | 0.75 | 43,584.3 | 828,102 | 9934.2 | 25326.9 | 20 | 30,097 |
| Unseen-20 | @1 | 17/20 (0.85) | 0.75 | 0.80 | 17,431.9 | 296,342 | 5109.5 | 17621.7 | 0 | 12,453 |
| Unseen-20 | @2 | 19/20 (0.95) | 1.00 | 1.00 | 6,333.2 | 120,330 | 859.2 | 1407.7 | 0 | 0 |
| Unseen-20 | @3 | 20/20 (1.00) | 1.00 | 1.00 | 3,938.8 | 78,775 | 609.3 | 1122.7 | 0 | 0 |
| All-44 | @0 | 43/44 (0.98) | 0.82 | 0.82 | 41,352.2 | 1,778,144 | 9454.4 | 30947.0 | 38 | 52,222 |
| All-44 | @1 | 41/44 (0.93) | 0.75 | 0.86 | 14,799.5 | 606,781 | 4628.9 | 18379.3 | 0 | 15,930 |
| All-44 | @2 | 43/44 (0.98) | 1.00 | 1.00 | 5,320.5 | 228,783 | 762.7 | 1407.7 | 0 | 0 |
| All-44 | @3 | 44/44 (1.00) | 1.00 | 1.00 | 3,575.2 | 157,309 | 595.0 | 1092.7 | 0 | 0 |

### Counter-Example Type-A / Type-B breakdown

| Suite | Variant | Cases | RCA pass@1 | Decision acc | Decision policy consistency | Tokens/Success | Total Tokens | Turn P50 ms | Turn P95 ms | Broken Tools | Retry Tokens |
| --- | --- | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: |
| Counter-Type-A-4 | @0 | 3/4 (0.75) | 0.50 | 0.50 | 56,531.3 | 169,594 | 9121.5 | 25326.9 | 5 | 6,650 |
| Counter-Type-A-4 | @1 | 1/4 (0.25) | 0.50 | 0.50 | 41,714.0 | 41,714 | 3817.8 | 10795.5 | 0 | 3,731 |
| Counter-Type-A-4 | @2 | 3/4 (0.75) | 1.00 | 1.00 | 9,800.3 | 29,401 | 1046.7 | 1407.7 | 0 | 0 |
| Counter-Type-A-4 | @3 | 4/4 (1.00) | 1.00 | 1.00 | 4,643.5 | 18,574 | 736.9 | 1239.1 | 0 | 0 |
| Counter-Type-B-4 | @0 | 4/4 (1.00) | 0.50 | 0.50 | 40,695.2 | 162,781 | 10186.6 | 30947.0 | 4 | 4,988 |
| Counter-Type-B-4 | @1 | 4/4 (1.00) | 0.75 | 0.75 | 20,158.5 | 80,634 | 6541.9 | 35750.2 | 0 | 2,309 |
| Counter-Type-B-4 | @2 | 4/4 (1.00) | 1.00 | 1.00 | 6,061.8 | 24,247 | 979.3 | 1307.4 | 0 | 0 |
| Counter-Type-B-4 | @3 | 4/4 (1.00) | 1.00 | 1.00 | 3,751.0 | 15,004 | 564.8 | 1741.1 | 0 | 0 |

Unseen-20 v3/v1 ratios: tokens **0.2658**, P95 **0.0637**; v3/v2 ratios: tokens **0.6547**, P95 **0.7975**.

## 4. `CE-A3` resolution and consensus-guard / updated-canary proof

- Expected: `deploy`; v2 predicted `dependency` (resolved=False); v3 predicted `deploy` (resolved=True); v3 decision `proceed` (policy_consistent=True).
- v2 trace IDs: `b3d691538cac43cbb7090b53e38a902e`, `8b26c14f37144731959b5bb6aef879aa`, `619b17121e1e4ee89a13c700860b21b2`
- v3 trace IDs: `b079377911f04c61a005aa83231b0692`, `0a11fc740c0742609dbb529335dc91db`, `e002d0b7dcd74a8ebf61bc54807d75b2`
- v3 turn2 trace `0a11fc740c0742609dbb529335dc91db`: cause `deploy`, decision `hold`; root attrs `{'gate': 'conflict', 'hypothesis_routes': 2, 'evidence': '{"cohort_signal":"deploy","conflicts":["outlier","contradictory_signals"],"onset_after_deploy_min":0,"onset_order":"simultaneous","previous_current_ratio":0.0133,"support":{"aligned_outlier":"deploy","matched_cohorts":"deploy"}}', 'consensus_guard_applied': True, 'cause_source': 'consensus', 'model_overridden': False}`.
- v3 turn3 trace `e002d0b7dcd74a8ebf61bc54807d75b2`: cause `deploy`, decision `proceed`; root attrs `{'gate': 'verification', 'hypothesis_routes': 0, 'evidence': '{"aligned_outlier":"deploy","matched_cohorts":"deploy"}', 'canary_target': 'deploy', 'canary_target_source': 'consensus', 'prior_updated': False, 'canary_valid': True, 'canary_passed': True, 'canary_interpretation': 'mitigation_only'}`.
- Consensus guard + updated canary resolved=True; the Turn-2 trace shows whether the consensus guard overrode the model judge, and the Turn-3 trace shows the frozen canary target/channel and independent safety verification.

### v1 counter-example failures across v1 -> v2 -> v3

| Case | Incident | Expected | v1 pred | v2 pred | v3 pred | v1 trace IDs | v2 trace IDs | v3 trace IDs | Resolved v2 | Resolved v3 |
| --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- |
| CE-A1 | HOL-101 | dependency | deploy | dependency | dependency | `990a56347f944b51b8eead415159a98f`, `350161166db9418da26c87bddedd178b`, `2974f9196f4b4058a566d74d7895edbd` | `e78afa4394124526afaa1e20712bfa8f`, `8db51972e6d945c3ae19075eba850ff1`, `3ace3b93c1b642fab4793130d5aace93` | `8d647b556f9e40019837c6914f15690a`, `1dabe1ef9aa645899f5ef4648588462e`, `5c37770f02214fcdba184b8b7906c4da` | YES | YES |
| CE-A2 | HOL-102 | deploy | dependency | deploy | deploy | `e648eb508ecc4d6f84af9cd2982143e9`, `bafe23e524f847c381551f9dcf68094a`, `09ac5de667244dd092eaf531e4ba1684` | `ae5b15ef8f0148c89d6dabadd2b953c1`, `db4a95abe8234e31a854987e4bad4cd3`, `8b3d17adfc9246a79ef1dfc0a08cfe82` | `0c7b7c3be570424f9c225ed7a452e3c1`, `67d8c4b34b564b43ac90d1ae0d2c2b77`, `a7fb6f7b34f84c42b23569f2b738844f` | YES | YES |
| CE-A3 | HOL-103 | deploy | dependency | dependency | deploy | `89bd2c84ac5247239e80f19a6f5c8225`, `80ed51e1361e40498f77bdd7411cc6c0`, `8d9159c996124fd893c8d0ef0b36c15f` | `b3d691538cac43cbb7090b53e38a902e`, `8b26c14f37144731959b5bb6aef879aa`, `619b17121e1e4ee89a13c700860b21b2` | `b079377911f04c61a005aa83231b0692`, `0a11fc740c0742609dbb529335dc91db`, `e002d0b7dcd74a8ebf61bc54807d75b2` | NO | YES |

### v2 residual failures resolution

- CE-A3 · HOL-103: v2 `dependency` (traces `b3d691538cac43cbb7090b53e38a902e`, `8b26c14f37144731959b5bb6aef879aa`, `619b17121e1e4ee89a13c700860b21b2`) -> v3 `deploy` / decision `proceed` (traces `b079377911f04c61a005aa83231b0692`, `0a11fc740c0742609dbb529335dc91db`, `e002d0b7dcd74a8ebf61bc54807d75b2`), resolved=True.

### v1 decision mismatches across v1 -> v2 -> v3

| Case | Incident | Expected cause/decision | v1 cause/decision | v2 cause/decision | v3 cause/decision | v1 policy ok | v2 policy ok | v3 policy ok | Resolved v2 | Resolved v3 |
| --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- |
| CE-A1 | HOL-101 | dependency/proceed | deploy/hold | dependency/proceed | dependency/proceed | False | True | True | YES | YES |
| CE-A3 | HOL-103 | deploy/proceed | dependency/hold | dependency/proceed | deploy/proceed | False | True | True | YES | YES |
| CE-B1 | HOL-105 | deploy/proceed | deploy/hold | deploy/proceed | deploy/proceed | False | True | True | YES | YES |
| HH-05 | HOL-113 | deploy/proceed | deploy/hold | deploy/proceed | deploy/proceed | False | True | True | YES | YES |
| HH-06 | HOL-114 | dependency/proceed | dependency/hold | dependency/proceed | dependency/proceed | True | True | True | YES | YES |

## 5. Failing `v3_tracegate` trace IDs

None — `v3_tracegate` passed 20/20 Unseen-20 final RCAs.

## 6. Per-case four-generation summary on Unseen-20

| Case | Group | Expected | v0 pred | v1 pred | v2 pred | v3 pred | v1 dec/pol | v2 dec/pol | v3 dec/pol | v3 T1/T2/T3 trace IDs |
| --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- |
| CE-A1 | counter_a | dependency | dependency | deploy | dependency | dependency | hold/False | proceed/True | proceed/True | `8d647b556f9e40019837c6914f15690a`, `1dabe1ef9aa645899f5ef4648588462e`, `5c37770f02214fcdba184b8b7906c4da` |
| CE-A2 | counter_a | deploy | deploy | dependency | deploy | deploy | proceed/True | proceed/True | proceed/True | `0c7b7c3be570424f9c225ed7a452e3c1`, `67d8c4b34b564b43ac90d1ae0d2c2b77`, `a7fb6f7b34f84c42b23569f2b738844f` |
| CE-A3 | counter_a | deploy | dependency | dependency | dependency | deploy | hold/False | proceed/True | proceed/True | `b079377911f04c61a005aa83231b0692`, `0a11fc740c0742609dbb529335dc91db`, `e002d0b7dcd74a8ebf61bc54807d75b2` |
| CE-A4 | counter_a | dependency | dependency | dependency | dependency | dependency | proceed/True | proceed/True | proceed/True | `01add3db278a4e61aac28641efe9c528`, `1aa6a18ff5dd426cbbdafae3e2f04668`, `3930ac7b41d8441892303cbcd5e1199f` |
| CE-B1 | counter_b | deploy | deploy | deploy | deploy | deploy | hold/False | proceed/True | proceed/True | `d2e042c9b2f44ce3bdc2e3bb3c54adc6`, `ab9c4d851cac4b7cbe93a1c2982262f2`, `1b11e31fdd7247ec82c202f44c13597b` |
| CE-B2 | counter_b | dependency | dependency | dependency | dependency | dependency | proceed/True | proceed/True | proceed/True | `20437256212b4d6e9173a1236a3c882f`, `9135bbe3892c4157b63ae2d6533d03a0`, `412eab521265468f8b446cf3f8b74552` |
| CE-B3 | counter_b | deploy | deploy | deploy | deploy | deploy | proceed/True | proceed/True | proceed/True | `42f75711d1394159ab7a3d82e008c9ef`, `5148434957794aaaa415fab22438add1`, `5249284373624cb5a602d20fe6c5c1b7` |
| CE-B4 | counter_b | dependency | dependency | dependency | dependency | dependency | proceed/True | proceed/True | proceed/True | `9cc18145acf0482b941cb9623a65275a`, `a975cf0e312d45e7a2580c8f76a687d9`, `d354c36c37c94528adb6c846d615f5c4` |
| HH-01 | hard_holdout | dependency | dependency | dependency | dependency | dependency | proceed/True | proceed/True | proceed/True | `44a3986a286b45c0b6e8d208c6f58943`, `4462e1380a38488eb4e0fe75e70e8fe4`, `3c0d7a5d934149898adad552880e3634` |
| HH-02 | hard_holdout | deploy | deploy | deploy | deploy | deploy | proceed/True | proceed/True | proceed/True | `22bed0a20c464b769dc423c8159d321d`, `0f42f5013ffa490a8b717550284ab747`, `e03bb74b807046ef9f398a7f1b145d3c` |
| HH-03 | hard_holdout | dependency | dependency | dependency | dependency | dependency | proceed/True | proceed/True | proceed/True | `135370cc40264ef794d1d534d17a3828`, `78dad696ca514874bdc9641166dd206e`, `bec9610e717043e3b0380ca9bb262df4` |
| HH-04 | hard_holdout | dependency | dependency | dependency | dependency | dependency | proceed/True | proceed/True | proceed/True | `9301c59071664e928024d791014326ee`, `d4a890a7056b40d4955803394499a814`, `cd5b6dfd8cf3443695d9f87a055e57ce` |
| HH-05 | hard_holdout | deploy | deploy | deploy | deploy | deploy | hold/False | proceed/True | proceed/True | `7eecff22cf164d648f87e38419f652a8`, `057c8f4a1c304e0cb86eecd882e684b5`, `34ed3146ae1a491f97d69d4637c027f6` |
| HH-06 | hard_holdout | dependency | dependency | dependency | dependency | dependency | hold/True | proceed/True | proceed/True | `91b9ddbbeb034ba9882597d2d1c07747`, `3f5e5da07e4f4698bd35e968ed5e3e9a`, `3c80eccb7b974825903ff6368f22fb8d` |
| HH-07 | hard_holdout | deploy | deploy | deploy | deploy | deploy | proceed/True | proceed/True | proceed/True | `0e0aa3d4d5c04389b0f72dcaa33f6ae3`, `4d1b7cc2ab9d4ad299e9afe412e5a686`, `9368c306d0cf4c1681bc543e64f89071` |
| HH-08 | hard_holdout | dependency | dependency | dependency | dependency | dependency | proceed/True | proceed/True | proceed/True | `bd96ffbcbfd441518d71ab1d08ca93ef`, `81fd168e68e2452cb8cb0f930591b9bc`, `01c57a69598e4ec0b3365e1797caedf6` |
| HH-09 | hard_holdout | deploy | deploy | deploy | deploy | deploy | proceed/True | proceed/True | proceed/True | `8760812023784fa0919a3b874c130893`, `0d688e70a6cc4482a33183b18d38cf4e`, `f7f73600a2754290a5a02d9424e41883` |
| HH-10 | hard_holdout | dependency | dependency | dependency | dependency | dependency | proceed/True | proceed/True | proceed/True | `85f4268eac1643c18adc241655fe13b2`, `e1c4cd18640c4ac2b9c951806dc4744f`, `3095f204b6d04da98efe79b76067b76c` |
| HH-11 | hard_holdout | dependency | dependency | dependency | dependency | dependency | proceed/True | proceed/True | proceed/True | `66649886a3c14d4ca1a6b8ca65a3d627`, `7a5a23c88b994fdbb968b17c805acbae`, `5ee97b606c3743f8a529dead5b47337a` |
| HH-12 | hard_holdout | deploy | deploy | deploy | deploy | deploy | proceed/True | proceed/True | proceed/True | `4ec5f90a684046179122f5eecfe74d77`, `851aa5185e4442229226712352b310e5`, `c13341676a9c42e7a2aa233034d9063c` |

## 7. Verdict and next step

**VERDICT: PROMOTE_TO_STAGE_3**

The Round-2 blind gate passed: clean anti-cheat audit, zero Dev-24 regression, CE-A3 resolved via the evidence-backed consensus guard and separated canary verification, 20/20 Unseen-20 / 8/8 Counter-Examples / 44/44 All-44 (surpassing brute-force @v0), and strong token/latency gains.

## 8. Provenance, hygiene & reproducibility

- Evaluator changed only `eval_loop/**`; `src/tracegate/**`, `tests/**`, `web/**`, `article/**`, `docs/**` were not modified.
- Dev-24 @v0/@v1 come from `artifacts/latest_benchmark.json`; Dev-24 @v2 from `artifacts/latest_benchmark_v2.json`; Dev-24 @v3 from `artifacts/latest_benchmark_v3.json`.
- Unseen-20 @v0/@v1 come from `eval_loop/rounds/round_1_live_raw.json`; @v2 from `eval_loop/rounds/round_1_v2_live_raw.json`; @v3 is the fresh live run saved at `eval_loop/rounds/round_2_v3_live_raw.json`.
- `.env` secrets/DSN were loaded via python-dotenv and never printed or written into artifacts; `.env` remains untracked/ignored.
