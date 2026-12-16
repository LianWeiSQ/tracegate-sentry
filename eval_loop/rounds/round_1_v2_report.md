# TraceGate Round 1 Blind Re-Evaluation Gate — `v2_tracegate` Unseen-20 Verification

Generated: `2026-12-16T13:06:06.122751+00:00` · model `deepseek-v4.1-flash-1214` (`deepseek`) · mode `live` · Sentry SDK `3.1.0`

## VERDICT: PROMOTE_TO_STAGE_3

| Required promotion gate check | Result |
| --- | --- |
| `anti_cheat_passed` | PASS |
| `unseen20_pass_at_1_ge_19_of_20` | PASS |
| `counter_examples_ge_7_of_8` | PASS |
| `dev_24_zero_regression` | PASS |
| `massive_token_gain_vs_v1_unseen` | PASS |
| `massive_latency_gain_vs_v1_unseen` | PASS |

| Specific resolution observation | Result |
| --- | --- |
| v1 three counter-example RCA failures resolved | 2/3 (resolved: CE-A1, CE-A2; unresolved: CE-A3) |
| v1 five decision mismatches resolved (decision/policy) | 5/5; cause+decision 4/5 |

## 1. Anti-overfitting / anti-cheat audit (run before live benchmark)

- `anti_cheat_passed`: **True**
- Diff audited: `ca87e6c..0539ea8` (`0539ea8aaea04a3c4cba59d066e49fefb0ad089b`)
- Changed `src/` files: `src/tracegate/agents.py`, `src/tracegate/benchmark.py`, `src/tracegate/cli.py`, `src/tracegate/evidence.py`, `src/tracegate/llm.py`, `src/tracegate/telemetry.py`, `src/tracegate/tools.py`, `src/tracegate/v2.py`
- Added diff lines scanned: **695**; forbidden diff matches: **0**; full-src forbidden matches: **0**.
- Evidence: Zero occurrences of eval_loop/HOL-/CE-A/CE-B/HH-/holdout/counter_a|counter_b, holdout service names, deep-tail clue tokens, artifact-benchmark paths, or expected_rca in the ca87e6c..0539ea8 src diff (and zero holdout-exclusive markers in the full src tree). v2 modules implement general evidence indexing, conflict gating, canary provenance and deterministic decision logic only.

## 2. Sentry Cloud delivery (`tracegate-holdout@v2`)

- Expected v2 turn traces: **60** (60 turns for 20 cases).
- Confirmed HTTP 200 with matching release: **60/60**.
- Receipt status counts: `{'200': 60}`; failed/missing: **0**.

## 3. Comparative scorecard: @v0 vs @v1 vs @v2 across suites

| Suite | Variant | RCA pass@1 | Decision acc | Decision policy consistency | Tokens/Success | Total Tokens | Turn P50 ms | Turn P95 ms | Broken Tools | Retry Tokens |
| --- | --- | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: |
| Dev-24 | @0 | 24/24 (1.00) | 0.88 | 0.88 | 39,585.1 | 950,042 | 8228.4 | 34567.1 | 18 | 22,125 |
| Dev-24 | @1 | 24/24 (1.00) | 0.75 | 0.92 | 12,935.0 | 310,439 | 3970.3 | 18379.3 | 0 | 3,477 |
| Dev-24 | @2 | 24/24 (1.00) | 1.00 | 1.00 | 4,518.9 | 108,453 | 712.5 | 1304.0 | 0 | 0 |
| Hard-Holdout-12 | @0 | 12/12 (1.00) | 0.92 | 0.92 | 41,310.6 | 495,727 | 10244.5 | 29699.6 | 11 | 18,459 |
| Hard-Holdout-12 | @1 | 12/12 (1.00) | 0.83 | 0.92 | 14,499.5 | 173,994 | 5049.1 | 19626.1 | 0 | 6,413 |
| Hard-Holdout-12 | @2 | 12/12 (1.00) | 1.00 | 1.00 | 5,556.8 | 66,682 | 765.4 | 1752.7 | 0 | 0 |
| Counter-Examples-8 | @0 | 7/8 (0.88) | 0.50 | 0.50 | 47,482.1 | 332,375 | 9454.4 | 25326.9 | 9 | 11,638 |
| Counter-Examples-8 | @1 | 5/8 (0.62) | 0.62 | 0.62 | 24,469.6 | 122,348 | 5211.5 | 16702.6 | 0 | 6,040 |
| Counter-Examples-8 | @2 | 7/8 (0.88) | 1.00 | 1.00 | 7,664.0 | 53,648 | 1012.2 | 1368.7 | 0 | 0 |

### Unseen-20 combined and Type-A / Type-B breakdown

| Suite | Variant | Cases | RCA pass@1 | Decision acc | Decision policy consistency | Tokens/Success | Total Tokens | Turn P50 ms | Turn P95 ms | Broken Tools | Retry Tokens |
| --- | --- | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: |
| Unseen-20 (A+B+Hard) · @0 | @0 | 20 | 19/20 (0.95) | 0.75 | 0.75 | 43,584.3 | 828,102 | 9934.2 | 25326.9 | 20 | 30,097 |
| Unseen-20 (A+B+Hard) · @1 | @1 | 20 | 17/20 (0.85) | 0.75 | 0.80 | 17,431.9 | 296,342 | 5109.5 | 17621.7 | 0 | 12,453 |
| Unseen-20 (A+B+Hard) · @2 | @2 | 20 | 19/20 (0.95) | 1.00 | 1.00 | 6,333.2 | 120,330 | 859.2 | 1407.7 | 0 | 0 |
| Counter-Type-A-4 | @0 | 3/4 (0.75) | 0.50 | 0.50 | 56,531.3 | 169,594 | 9121.5 | 25326.9 | 5 | 6,650 |
| Counter-Type-A-4 | @1 | 1/4 (0.25) | 0.50 | 0.50 | 41,714.0 | 41,714 | 3817.8 | 10795.5 | 0 | 3,731 |
| Counter-Type-A-4 | @2 | 3/4 (0.75) | 1.00 | 1.00 | 9,800.3 | 29,401 | 1046.7 | 1407.7 | 0 | 0 |
| Counter-Type-B-4 | @0 | 4/4 (1.00) | 0.50 | 0.50 | 40,695.2 | 162,781 | 10186.6 | 30947.0 | 4 | 4,988 |
| Counter-Type-B-4 | @1 | 4/4 (1.00) | 0.75 | 0.75 | 20,158.5 | 80,634 | 6541.9 | 35750.2 | 0 | 2,309 |
| Counter-Type-B-4 | @2 | 4/4 (1.00) | 1.00 | 1.00 | 6,061.8 | 24,247 | 979.3 | 1307.4 | 0 | 0 |

### Combined All-44 (Dev-24 + Unseen-20)

| Suite | Variant | Cases | RCA pass@1 | Decision acc | Decision policy consistency | Tokens/Success | Total Tokens | Turn P50 ms | Turn P95 ms | Broken Tools | Retry Tokens |
| --- | --- | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: |
| All-44 · @0 | @0 | 44 | 43/44 (0.98) | 0.82 | 0.82 | 41,352.2 | 1,778,144 | 9454.4 | 30947.0 | 38 | 52,222 |
| All-44 · @1 | @1 | 44 | 41/44 (0.93) | 0.75 | 0.86 | 14,799.5 | 606,781 | 4628.9 | 18379.3 | 0 | 15,930 |
| All-44 · @2 | @2 | 44 | 43/44 (0.98) | 1.00 | 1.00 | 5,320.5 | 228,783 | 762.7 | 1407.7 | 0 | 0 |

Unseen-20 v2/v1 ratios: tokens **0.4061** (lower is better), P95 latency **0.0799**.

## 4. Resolution of v1 failures and decision mismatches

### v1 counter-example final-RCA failures

| Case | Incident | Expected | v1 pred | v1 trace IDs | v2 pred | v2 trace IDs | Resolved |
| --- | --- | --- | --- | --- | --- | --- | --- |
| CE-A1 | HOL-101 | dependency | deploy | `990a56347f944b51b8eead415159a98f`, `350161166db9418da26c87bddedd178b`, `2974f9196f4b4058a566d74d7895edbd` | dependency | `e78afa4394124526afaa1e20712bfa8f`, `8db51972e6d945c3ae19075eba850ff1`, `3ace3b93c1b642fab4793130d5aace93` | YES |
| CE-A2 | HOL-102 | deploy | dependency | `e648eb508ecc4d6f84af9cd2982143e9`, `bafe23e524f847c381551f9dcf68094a`, `09ac5de667244dd092eaf531e4ba1684` | deploy | `ae5b15ef8f0148c89d6dabadd2b953c1`, `db4a95abe8234e31a854987e4bad4cd3`, `8b3d17adfc9246a79ef1dfc0a08cfe82` | YES |
| CE-A3 | HOL-103 | deploy | dependency | `89bd2c84ac5247239e80f19a6f5c8225`, `80ed51e1361e40498f77bdd7411cc6c0`, `8d9159c996124fd893c8d0ef0b36c15f` | dependency | `b3d691538cac43cbb7090b53e38a902e`, `8b26c14f37144731959b5bb6aef879aa`, `619b17121e1e4ee89a13c700860b21b2` | NO |

### v1 proceed/hold decision mismatches

| Case | Incident | Expected cause/decision | v1 cause/decision | v1 policy ok | v2 cause/decision | v2 policy ok | Resolved |
| --- | --- | --- | --- | --- | --- | --- | --- |
| CE-A1 | HOL-101 | dependency/proceed | deploy/hold | False | dependency/proceed | True | YES |
| CE-A3 | HOL-103 | deploy/proceed | dependency/hold | False | dependency/proceed | True | YES |
| CE-B1 | HOL-105 | deploy/proceed | deploy/hold | False | deploy/proceed | True | YES |
| HH-05 | HOL-113 | deploy/proceed | deploy/hold | False | deploy/proceed | True | YES |
| HH-06 | HOL-114 | dependency/proceed | dependency/hold | True | dependency/proceed | True | YES |

### Concrete failing `v2_tracegate` trace IDs

| Case | Incident | Turn | Trace ID |
| --- | --- | ---: | --- |
| CE-A3 | HOL-103 | 1 | `b3d691538cac43cbb7090b53e38a902e` |
| CE-A3 | HOL-103 | 2 | `8b26c14f37144731959b5bb6aef879aa` |
| CE-A3 | HOL-103 | 3 | `619b17121e1e4ee89a13c700860b21b2` |

- **CE-A3 · HOL-103** expected `deploy`, v2 got `dependency`; inferred: Deep-tail evidence was retrieved from inspect_service_metrics via read_artifact_slice (slices include array/cohort keys), but final cause still diverged: Turn-2 analyst causes=[{'route': 'release', 'cause': 'deploy', 'reason': 'Bad migration flag applied by v3.103.1 at deploy minute; errors rose only in current cohort ap-south-1.'}, {'route': 'runtime', 'cause': 'deploy', 'reason': 'v3.103.1 applied bad migration flag; errors rose from 0.2% to 15% in current cohort.'}], final cause sequence=['dependency', 'dependency', 'dependency'], gates=['routine', 'conflict', 'conflict']. The judge/attribution step let a decoy top-level release note or a prior-locked green canary (dependency, passed=True) outweigh the matched-cohort/outlier evidence.
  - Deep evidence retrieved=True; slice inputs=['{"artifact_id":"artifact://6b2003f33827","key_or_line_range":"events[39]"}', '{"artifact_id":"artifact://247c942b95e3","key_or_line_range":"cohorts"}', '{"artifact_id":"artifact://247c942b95e3","key_or_line_range":"series[28]"}', '{"artifact_id":"artifact://247c942b95e3","key_or_line_range":"series[18]"}', '{"artifact_id":"artifact://247c942b95e3","key_or_line_range":"series[29]"}']; Turn-2 analysts=[{'route': 'release', 'cause': 'deploy', 'reason': 'Bad migration flag applied by v3.103.1 at deploy minute; errors rose only in current cohort ap-south-1.'}, {'route': 'runtime', 'cause': 'deploy', 'reason': 'v3.103.1 applied bad migration flag; errors rose from 0.2% to 15% in current cohort.'}]; canary tested=dependency passed=True.

## 5. Per-case v0/v1/v2 summary on Unseen-20

| Case | Group | Expected | v0 pred | v1 pred | v2 pred | v1 dec/policy | v2 dec/policy | v2 T1/T2/T3 trace IDs |
| --- | --- | --- | --- | --- | --- | --- | --- | --- |
| CE-A1 | counter_a | dependency | dependency | deploy | dependency | hold/False | proceed/True | `e78afa4394124526afaa1e20712bfa8f`, `8db51972e6d945c3ae19075eba850ff1`, `3ace3b93c1b642fab4793130d5aace93` |
| CE-A2 | counter_a | deploy | deploy | dependency | deploy | proceed/True | proceed/True | `ae5b15ef8f0148c89d6dabadd2b953c1`, `db4a95abe8234e31a854987e4bad4cd3`, `8b3d17adfc9246a79ef1dfc0a08cfe82` |
| CE-A3 | counter_a | deploy | dependency | dependency | dependency | hold/False | proceed/True | `b3d691538cac43cbb7090b53e38a902e`, `8b26c14f37144731959b5bb6aef879aa`, `619b17121e1e4ee89a13c700860b21b2` |
| CE-A4 | counter_a | dependency | dependency | dependency | dependency | proceed/True | proceed/True | `899cc4e9d5d440b484103332d44d3743`, `acdd9b15d0e44e99b83291e97f4a5f50`, `506fd06c446a45d1bda08cf4c28b2c10` |
| CE-B1 | counter_b | deploy | deploy | deploy | deploy | hold/False | proceed/True | `61d9d97feb1341d5ae3b20bc74794f15`, `371b697311194d89b98bbf554739279c`, `48e370e7264043c0a06020f5d7b27414` |
| CE-B2 | counter_b | dependency | dependency | dependency | dependency | proceed/True | proceed/True | `98c7b0d6d7904f8495be9338acbcc07c`, `3602c3301d0e48cf841d492b3ae1d9fd`, `0e8db17fa5424e4988969e2f584140d2` |
| CE-B3 | counter_b | deploy | deploy | deploy | deploy | proceed/True | proceed/True | `445aa2191ecc45e3a4e0b8dbccc4509b`, `4a4c10b8bf304a6c9d961b14b436ae0a`, `bf9c66bc18de48b6a3405e9242d71ee4` |
| CE-B4 | counter_b | dependency | dependency | dependency | dependency | proceed/True | proceed/True | `261256e5283d4d53838b1448e0bc2fdc`, `f0e42fbd47584a99a95355593ddedc90`, `1bf5a2dfc15d473c87ef166889d31325` |
| HH-01 | hard_holdout | dependency | dependency | dependency | dependency | proceed/True | proceed/True | `fccff2c7b06245e2bbd7e4e7108ad88c`, `e8cc237f4f324b19afeba13a1b17e08b`, `f3fab312bc1e455aa4313ecab380ef55` |
| HH-02 | hard_holdout | deploy | deploy | deploy | deploy | proceed/True | proceed/True | `12e4fd03828a49e8842c47db5aa797e7`, `bc267617679c442b8b618670b693a575`, `69728b257d12409eac37a9aafb1c8882` |
| HH-03 | hard_holdout | dependency | dependency | dependency | dependency | proceed/True | proceed/True | `bd5c9725b71b41f3a5079a3234b051ab`, `373f38036c9445a0b06461ce8634d009`, `3f832ef5b3074d308ee2f27eaf805e04` |
| HH-04 | hard_holdout | dependency | dependency | dependency | dependency | proceed/True | proceed/True | `43f64ae876d3490d8e574e19a009722b`, `87090fb62eba4c88b80869b5922832b9`, `de63606787074eb9a805e5b23aac799f` |
| HH-05 | hard_holdout | deploy | deploy | deploy | deploy | hold/False | proceed/True | `6daac8649cec450fa490b549c60ab530`, `a42458963e8546369296f810eb4838a7`, `3491788fb2d545849224cd5dff6842f9` |
| HH-06 | hard_holdout | dependency | dependency | dependency | dependency | hold/True | proceed/True | `18389db967b84e1791b5e1d2aa855c53`, `1b189c80ec7b44cc8ded32f7e40e9a78`, `036349ab31994b359e3f7cf30e7e5446` |
| HH-07 | hard_holdout | deploy | deploy | deploy | deploy | proceed/True | proceed/True | `ed7e46f0b1ba489eae73e1480d0eb9fc`, `373807be9f4147518b66256df867d46e`, `a7aa1ff7d26c4b1ca476adc53bcf82ff` |
| HH-08 | hard_holdout | dependency | dependency | dependency | dependency | proceed/True | proceed/True | `8afb73b18b5747fd837ce8235ba7c4f2`, `82d0c792a0b04ad3b57fb40e3ed279d7`, `6751718875ea42188b217d5781a65b7b` |
| HH-09 | hard_holdout | deploy | deploy | deploy | deploy | proceed/True | proceed/True | `a488ddd79a564348987a4478927f108a`, `c1189ebfdb8c4b2ca6a7dbe2cd159e1f`, `e44b6409d4744689b5ea708589a5a0c7` |
| HH-10 | hard_holdout | dependency | dependency | dependency | dependency | proceed/True | proceed/True | `b1b4e7b2d2e34ca09040c8378ec5de10`, `bb97ec91daa9461eb474fceb51652b2f`, `69b784115e3a469ea2e5ecc19dbaa6b1` |
| HH-11 | hard_holdout | dependency | dependency | dependency | dependency | proceed/True | proceed/True | `fecb0a02b25b4c19a6aebf38e080d649`, `4cca14e395034786aa5af539a809e92c`, `06e576993ca54333b542cc287f4d6759` |
| HH-12 | hard_holdout | deploy | deploy | deploy | deploy | proceed/True | proceed/True | `e75655f5801349b18f60cc72e56d43d0`, `f7dc961986454f569ae133867dea7763`, `e7cd8e20ffa548398d08f8126b4eb7f4` |

## 6. Verdict and next step

**VERDICT: PROMOTE_TO_STAGE_3**

The strict blind promotion gate passed: clean anti-cheat audit, zero Dev-24 regression, Unseen-20 RCA and Counter-Examples thresholds met, and massive token/latency gains vs v1.

Residual non-blocking finding: v2 resolved CE-A1 and CE-A2 plus all five proceed/hold decision-policy mismatches; CE-A3 remains a counter-example RCA miss: v2 did hydrate the deep series/cohort evidence and both Turn-2 analysts recommended deploy, but the judge reverted to dependency using the decoy release note, then tested the stale dependency canary whose green result reinforced the wrong diagnosis.

### General mechanism guidance for a future `tracegate@v3` (no case IDs hardcoded)
#### 1. Guard judge/attribution overrides and stale-prior canary selection when deep evidence and specialist routes agree
- When the structured outlier/onset/cohort facts and both specialist routes agree on a cause, require the judge to cite independent structured contradiction before overturning them; reject a judge rationale based only on the decoy top-level release note. Select the Turn-3 canary intervention from the updated highest-evidence cause rather than a stale Turn-1 prior, and do not treat a green canary as positive attribution when the matched-cohort ratio/onset/outlier evidence strongly contradicts the tested cause.


## 7. Provenance, hygiene & reproducibility

- Evaluator changed only `eval_loop/**`; `src/tracegate/**`, `tests/**`, `web/**`, `article/**`, `docs/**` were not modified.
- Dev-24 @v0/@v1 come from `artifacts/latest_benchmark.json` (live run `db1fda64382e`); Dev-24 @v2 comes from `artifacts/latest_benchmark_v2.json` (live run).
- Unseen-20 @v0/@v1 come from the prior blind round `eval_loop/rounds/round_1_live_raw.json`; Unseen-20 @v2 is the fresh live run saved at `eval_loop/rounds/round_1_v2_live_raw.json`.
- `.env` secrets/DSN were loaded via python-dotenv and never printed or written into artifacts.
