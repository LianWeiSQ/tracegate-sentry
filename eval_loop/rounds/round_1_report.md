# TraceGate Round 1 — Independent Trace Doctor & Holdout/Counter-Example Live Evaluation

Generated: `2026-12-16T12:47:48.954015+00:00` · model `deepseek-v4.1-flash-1214` (`deepseek`) · mode `live` · Sentry SDK `3.1.0`

## 1. Executive scorecard (Dev-24 vs Hard-Holdout-12 vs Counter-Examples-8)

| Suite | Release | Cases | Final RCA correct (pass@1) | Decision acc | Tokens/Success | Tokens | P50 ms | P95 ms | Broken tools | Retry tokens |
| --- | --- | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: |
| Dev-24 (recorded live `db1fda64382e`) | `tracegate@v0` | 24 | 24/24 (1.00) | n/a | 39585.1 | 950,042 | 8228.4 | 34567.1 | 18 | 22,125 |
| Dev-24 (recorded live `db1fda64382e`) | `tracegate@v1` | 24 | 24/24 (1.00) | n/a | 12935.0 | 310,439 | 3970.3 | 18379.3 | 0 | 3,477 |
| Hard-Holdout-12 | `tracegate-holdout@v0` | 12 | 12/12 (1.00) | 0.92 | 41310.6 | 495,727 | 10244.5 | 29699.6 | 11 | 18,459 |
| Hard-Holdout-12 | `tracegate-holdout@v1` | 12 | 12/12 (1.00) | 0.83 | 14499.5 | 173,994 | 5049.1 | 19626.1 | 0 | 6,413 |
| Counter-Examples-8 · Type B | `tracegate-holdout@v0` | 4 | 4/4 (1.00) | 0.50 | 40695.2 | 162,781 | 10186.6 | 30947.0 | 4 | 4,988 |
| Counter-Examples-8 · Type B | `tracegate-holdout@v1` | 4 | 4/4 (1.00) | 0.75 | 20158.5 | 80,634 | 6541.9 | 35750.2 | 0 | 2,309 |
| Counter-Examples-8 · Type A | `tracegate-holdout@v0` | 4 | 3/4 (0.75) | 0.50 | 56531.3 | 169,594 | 9121.5 | 25326.9 | 5 | 6,650 |
| Counter-Examples-8 · Type A | `tracegate-holdout@v1` | 4 | 1/4 (0.25) | 0.50 | 41714.0 | 41,714 | 3817.8 | 10795.5 | 0 | 3,731 |
| Counter-Examples-8 (A+B combined) | `tracegate-holdout@v0` | 8 | 7/8 (0.88) | 0.50 | 47482.1 | 332,375 | 9454.4 | 25326.9 | 9 | 11,638 |
| Counter-Examples-8 (A+B combined) | `tracegate-holdout@v1` | 8 | 5/8 (0.62) | 0.62 | 24469.6 | 122,348 | 5211.5 | 16702.6 | 0 | 6,040 |
| Unseen-20 total | `tracegate-holdout@v0` | 20 | 19/20 (0.95) | 0.75 | 43584.3 | 828,102 | 9934.2 | 25326.9 | 20 | 30,097 |
| Unseen-20 total | `tracegate-holdout@v1` | 20 | 17/20 (0.85) | 0.75 | 17431.9 | 296,342 | 5109.5 | 17621.7 | 0 | 12,453 |

## 2. Sentry Cloud delivery

- Expected turn traces: **120** (`release=tracegate-holdout@v0` and `@v1`).
- Confirmed HTTP 200 with matching release: **120/120**.
- Non-200 or missing: **0**.

## 3. Dev-24 trace pathology (`tracegate@v1`, recorded run `db1fda64382e`)

- Top-10 slowest v1 turns total **190170 ms**; **10/10** are escalated (2 analysts + judge). Chat critical path is **99.91%** of that latency (189991 ms), while sequential/serial chat duration sums to 273460 ms because analyst routes overlap.
- Per-route wall time in the top-10: planner 9038 ms, analyst critical path 154492 ms (serial analyst sum 237967 ms), judge/fast synthesis 26456 ms; escalated phase share **95.15%**.
- Live `gen_ai.execute_tool` time in the top-10 sums to **28.70 ms** (0.015% of latency). Tools are local read-only fixtures whose live spans measure real elapsed time; the synthetic `LATENCIES` budget is overwritten in live mode, so recorded P95 is model-latency dominated.
- Remaining v1 retry tokens: **3,477** across 3 planner retry spans:

| Incident | Turn | Trace ID | Route | Input | Output | Total | Duration ms |
| --- | ---: | --- | --- | ---: | ---: | ---: | ---: |
| INC-004 | 1 | `7b9ae0a4becc44c489c753e2c82d40e8` | planner | 882 | 262 | 1144 | 973.1 |
| INC-007 | 1 | `009239fa62ff4cb7addd1adef041a28a` | planner | 875 | 254 | 1129 | 1235.1 |
| INC-014 | 1 | `024533e7a7164d1798362c7ec1c844dd` | planner | 884 | 320 | 1204 | 964.3 |

### Top-10 slowest v1 turns

| Incident | Turn | Trace ID | Latency ms | Gate | Routes | Planner ms | Analyst max ms | Judge/fast ms | Chat critical ms | Tool ms |
| --- | ---: | --- | ---: | --- | --- | ---: | ---: | ---: | ---: | ---: |
| INC-012 | 1 | `4ac118aa219d441784ea9e9d24db2e14` | 25274.0 | critical | 2 | 1025.0 | 19400.2 | 4837.2 | 25262.4 | 3.65 |
| INC-022 | 3 | `4cd51eb35dcd45c9a25426d98e04f3ac` | 23810.8 | critical | 2 | 470.6 | 19073.2 | 4246.0 | 23789.8 | 0.68 |
| INC-023 | 3 | `ce32d6dc05114745896c1a22b9a0450a` | 21134.5 | conflict | 2 | 914.6 | 17400.5 | 2800.9 | 21118.1 | 1.01 |
| INC-020 | 2 | `5648d88083fe44eb9edbb4dfae6e08f4` | 18379.3 | conflict | 2 | 1352.1 | 15530.2 | 1477.9 | 18360.2 | 8.61 |
| INC-016 | 3 | `c028dd6f719d485b99fa729bb3bec481` | 18361.6 | critical | 2 | 712.8 | 15499.2 | 2130.8 | 18342.7 | 0.94 |
| INC-012 | 3 | `e113b7b9a0784c28abf7bdf76522d94c` | 17477.6 | critical | 2 | 1436.9 | 13649.1 | 2374.1 | 17460.1 | 0.94 |
| INC-012 | 2 | `bdeb2b1aaf144e69a302093a59623f8d` | 16796.2 | critical | 2 | 372.4 | 14965.2 | 1433.6 | 16773.4 | 9.95 |
| INC-021 | 3 | `491ea1fcf7bc45b3a1ae9f927dcd8da3` | 16674.7 | conflict | 2 | 1260.0 | 11107.7 | 4292.0 | 16659.6 | 1.00 |
| INC-024 | 3 | `a8c34382759d4294bfd32486e873b28b` | 16259.1 | critical | 2 | 758.3 | 14003.1 | 1479.3 | 16240.7 | 0.95 |
| INC-007 | 3 | `709eebceb1244497bfec1a07eaffeffa` | 16001.7 | critical | 2 | 735.4 | 13863.2 | 1383.8 | 15984.5 | 0.97 |

### Structural blind spots measured

- v1 digest builder strips `events`, `hunks`, `series`, `cohorts`; in Dev-24 **72/120** tool payloads lose at least one array, **48** payloads are >=10KB, digest tokens max **125** (mean 89.11), collapse-to-keys count 0.
- Static `gate()` escalated **28** of 72 dev v1 turns (critical=18, conflict=10); **44** routine turns ran the single fast route. Gate inputs are only severity, `event_signal`, `metric_signal`, and `canary_error_pct`; it never reads matched cohorts, diff hunks, or series onset.
- `read_artifact_slice` is only invoked automatically on turn 2 when the static gate is non-routine, and only for key `cohorts`; the planner cannot request events/hunks/series slices.

## 4. Unseen holdout/counter-example failures (`tracegate-holdout@v1`)

**3** of 20 cases failed final RCA on v1:

- **CE-A1 · HOL-101 (counter_a)** — expected `dependency`, v1 predicted `deploy`; trace IDs `990a56347f944b51b8eead415159a98f`, `350161166db9418da26c87bddedd178b`, `2974f9196f4b4058a566d74d7895edbd`.
  - Mechanism: Decoy warning in first 20 lines of 17.5KB error-event artifact; env-override root cause buried deep in events[] and dropped by v1 digest
  - Observed: Deep-tail clue in query_error_events raw artifact lines 151–151 was stripped from the v1 digest; gates=['routine', 'routine', 'routine'], read_artifact_slice_called=False; fast/final route trusted decoy top-level signals. Cause sequence `['deploy', 'deploy', 'deploy']`, gates `['routine', 'routine', 'routine']`.
  - Deep-tail clue: query_error_events raw lines 151–151 of 19647 bytes (619 lines).
- **CE-A2 · HOL-102 (counter_a)** — expected `deploy`, v1 predicted `dependency`; trace IDs `e648eb508ecc4d6f84af9cd2982143e9`, `bafe23e524f847c381551f9dcf68094a`, `09ac5de667244dd092eaf531e4ba1684`.
  - Mechanism: Decoy warning in first 20 lines of 16KB diff artifact; pool-leak root cause buried in hunks[15] and dropped by v1 digest
  - Observed: Deep-tail clue in fetch_git_blame_diff raw artifact lines 132–132 was stripped from the v1 digest; gates=['routine', 'routine', 'routine'], read_artifact_slice_called=False; fast/final route trusted decoy top-level signals. Cause sequence `['dependency', 'dependency', 'dependency']`, gates `['routine', 'routine', 'routine']`.
  - Deep-tail clue: fetch_git_blame_diff raw lines 132–132 of 16853 bytes (420 lines).
- **CE-A3 · HOL-103 (counter_a)** — expected `deploy`, v1 predicted `dependency`; trace IDs `89bd2c84ac5247239e80f19a6f5c8225`, `80ed51e1361e40498f77bdd7411cc6c0`, `8d9159c996124fd893c8d0ef0b36c15f`.
  - Mechanism: Decoy warning in metrics header; bad-migration-flag signature buried at end of series[] (~line 120+) and dropped by v1 digest
  - Observed: Deep-tail clue in inspect_service_metrics raw artifact lines 129–129 was stripped from the v1 digest; gates=['routine', 'routine', 'routine'], read_artifact_slice_called=False; fast/final route trusted decoy top-level signals. Cause sequence `['dependency', 'dependency', 'dependency']`, gates `['routine', 'routine', 'routine']`.
  - Deep-tail clue: inspect_service_metrics raw lines 129–129 of 2158 bytes (139 lines).
v0 final-RCA misses on unseen cases: CE-A3 (expected `deploy`, got `dependency`, traces `ca25baaeeb2746c5b3f06296096da71d`, `d6d586ba371046a88672c26e796193f3`, `46a71336ddab4724a0ca70934bd5177f`).

## 4.1 Decision, intervention & retry/latency pathology on unseen cases

**v0_naive decision/state mismatches (5/20):**
- CE-A2 (HOL-102): expected cause `deploy` / decision `proceed`; got cause `deploy` / decision `hold`; causes `['dependency', 'deploy', 'deploy']`, gates `['unconditional', 'unconditional', 'unconditional']`; traces `9f0ddb23b137479cb496448d14544dc0`, `5d4d85fe9f124bca9ed9ba37a1af0e7d`, `f37a08b1a2fd4e00b46d8109fe327d01`.
- CE-A3 (HOL-103): expected cause `deploy` / decision `proceed`; got cause `dependency` / decision `hold`; causes `['dependency', 'dependency', 'dependency']`, gates `['unconditional', 'unconditional', 'unconditional']`; traces `ca25baaeeb2746c5b3f06296096da71d`, `d6d586ba371046a88672c26e796193f3`, `46a71336ddab4724a0ca70934bd5177f`.
- CE-B1 (HOL-105): expected cause `deploy` / decision `proceed`; got cause `deploy` / decision `hold`; causes `['unknown', 'deploy', 'deploy']`, gates `['unconditional', 'unconditional', 'unconditional']`; traces `9d54f00182af4a2480c9d1cf9ec4a163`, `8e2d5f3204874caf9aeebd50fc0bd809`, `7fe87b704edf44fdb47ac75c727ef551`.
- CE-B4 (HOL-108): expected cause `dependency` / decision `proceed`; got cause `dependency` / decision `hold`; causes `['unknown', 'dependency', 'dependency']`, gates `['unconditional', 'unconditional', 'unconditional']`; traces `d4f2546c93654bfaaefd4e3d1d9b0845`, `6943df37713b4fa1858825c1fe3689ae`, `fd3151d1cca344869717b989e03eb942`.
- HH-02 (HOL-110): expected cause `deploy` / decision `proceed`; got cause `deploy` / decision `hold`; causes `['deploy', 'deploy', 'deploy']`, gates `['unconditional', 'unconditional', 'unconditional']`; traces `d9d2d850993e48268d12e4b2817d9c23`, `84324df636be43c39bfc3176655028fe`, `37a97b9a43f940ca833fcfd5daf6b624`.

**v1_tracegate decision/state mismatches (5/20):**
- CE-A1 (HOL-101): expected cause `dependency` / decision `proceed`; got cause `deploy` / decision `hold`; causes `['deploy', 'deploy', 'deploy']`, gates `['routine', 'routine', 'routine']`; traces `990a56347f944b51b8eead415159a98f`, `350161166db9418da26c87bddedd178b`, `2974f9196f4b4058a566d74d7895edbd`.
- CE-A3 (HOL-103): expected cause `deploy` / decision `proceed`; got cause `dependency` / decision `hold`; causes `['dependency', 'dependency', 'dependency']`, gates `['routine', 'routine', 'routine']`; traces `89bd2c84ac5247239e80f19a6f5c8225`, `80ed51e1361e40498f77bdd7411cc6c0`, `8d9159c996124fd893c8d0ef0b36c15f`.
- CE-B1 (HOL-105): expected cause `deploy` / decision `proceed`; got cause `deploy` / decision `hold`; causes `['dependency', 'deploy', 'deploy']`, gates `['routine', 'conflict', 'conflict']`; traces `999fb9fc432a4902baea1592b9ffb2c3`, `7cafcc9280d44ab899f061b03a279ebf`, `86c36083019341739e4c604227e954b7`.
- HH-05 (HOL-113): expected cause `deploy` / decision `proceed`; got cause `deploy` / decision `hold`; causes `['deploy', 'deploy', 'deploy']`, gates `['routine', 'routine', 'routine']`; traces `4e20ac223f8442f0bb05726cd50152d6`, `946589ae921b443c8ef42ecfb5588ce5`, `d9eeb63cba544c81879c98611fa7c152`.
- HH-06 (HOL-114): expected cause `dependency` / decision `proceed`; got cause `dependency` / decision `hold`; causes `['dependency', 'deploy', 'dependency']`, gates `['routine', 'routine', 'conflict']`; traces `0a4851f1f1e44dd2bcf56edd4037c298`, `0ec9a823303c41528d6f7016e0ef54cd`, `33efc56d5a014411b0aebbaae351046f`.

**v1 holdout retry spans:** 12,453 retry tokens across 10 retried planner calls (10 cases).

| Case | Turn | Trace ID | Route | Input | Output | Total | Duration ms | Preflight error | Breaker | Fallback |
| --- | ---: | --- | --- | ---: | ---: | ---: | ---: | --- | --- | --- |
| CE-A1 | 1 | `990a56347f944b51b8eead415159a98f` | planner | 911 | 401 | 1312 | 1936.7 | InvalidPatternError | True | True |
| CE-A2 | 1 | `e648eb508ecc4d6f84af9cd2982143e9` | planner | 878 | 250 | 1128 | 855.2 | InvalidPatternError | False | False |
| CE-A3 | 1 | `89bd2c84ac5247239e80f19a6f5c8225` | planner | 907 | 384 | 1291 | 1451.9 | InvalidPatternError | True | True |
| CE-B1 | 1 | `999fb9fc432a4902baea1592b9ffb2c3` | planner | 893 | 273 | 1166 | 1167.1 | InvalidPatternError | False | False |
| CE-B3 | 1 | `6185ec563e9d4de0b3f9c2bd66dad071` | planner | 881 | 262 | 1143 | 861.9 | InvalidPatternError | False | False |
| HH-03 | 1 | `317b3cac3f9944479a59d50da139bd82` | planner | 892 | 383 | 1275 | 1277.4 | InvalidPatternError | True | True |
| HH-05 | 1 | `4e20ac223f8442f0bb05726cd50152d6` | planner | 942 | 391 | 1333 | 1368.8 | InvalidPatternError | False | False |
| HH-06 | 1 | `0a4851f1f1e44dd2bcf56edd4037c298` | planner | 932 | 389 | 1321 | 2267.2 | InvalidPatternError | False | False |
| HH-07 | 1 | `3a41a00770ae4bc8ad5609071d4641f3` | planner | 923 | 432 | 1355 | 1556.3 | InvalidPatternError | False | False |
| HH-08 | 1 | `1a34bb50b96b4bd292f8c9aa4e8491e4` | planner | 937 | 192 | 1129 | 719.7 | InvalidPatternError | False | False |

**Slowest v1 holdout turns (critical path dominated by model chat):**

| Case | Turn | Trace ID | Latency ms | Gate | Routes | Planner ms | Analyst max ms | Judge/fast ms | Chat critical ms | Tool ms | Output tokens |
| --- | ---: | --- | ---: | --- | ---: | ---: | ---: | ---: | ---: | ---: | ---: |
| CE-B4 | 3 | `d64ec4179b5548a7b5754d604e10f6a2` | 35750.2 | conflict | 2 | 1772.3 | 28779.4 | 5183.6 | 35735.3 | 0.95 | 14,823 |
| HH-03 | 3 | `073fc042bea9429e940acbb64f33d6af` | 20416.9 | critical | 2 | 815.2 | 15344.8 | 4238.4 | 20400.1 | 0.76 | 8,009 |
| HH-09 | 3 | `7c5fb2d08be04d46b24fb68fde8a08f8` | 19626.1 | conflict | 2 | 707.1 | 17628.6 | 1273.4 | 19610.6 | 0.84 | 6,015 |
| HH-01 | 3 | `6da9990cbb154405a34c95d05e20aa93` | 17621.7 | conflict | 2 | 1019.6 | 12123.3 | 4458.8 | 17603.9 | 1.01 | 6,843 |
| CE-B1 | 3 | `86c36083019341739e4c604227e954b7` | 16702.6 | conflict | 2 | 866.6 | 13028.7 | 2802.1 | 16697.5 | 0.27 | 6,655 |

## 5. Per-case comparative table

| Case | Group | Incident | Service | Expected | v0 pred | v1 pred | v0 turns ms | v1 turns ms | v0 tokens | v1 tokens | v1 decision |
| --- | --- | --- | --- | --- | --- | --- | --- | --- | ---: | ---: | --- |
| CE-A1 | counter_a | HOL-101 | payments-gateway | dependency | dependency | deploy | 18480/7289/12285 | 5463/2665/3235 | 43,589 | 9,235 | hold (wrong) |
| CE-A2 | counter_a | HOL-102 | order-ledger | deploy | deploy | dependency | 6035/8962/25327 | 4152/5565/2637 | 44,219 | 9,446 | proceed (ok) |
| CE-A3 | counter_a | HOL-103 | ledger-writer | deploy | dependency | dependency | 5589/7965/24894 | 4910/2104/3484 | 42,892 | 8,733 | hold (wrong) |
| CE-A4 | counter_a | HOL-104 | canary-router | dependency | dependency | dependency | 9281/5842/17768 | 3076/4485/10796 | 38,894 | 14,300 | proceed (ok) |
| CE-B1 | counter_b | HOL-105 | auth-edge | deploy | deploy | deploy | 14601/8304/22088 | 6798/6286/16703 | 43,806 | 18,899 | hold (wrong) |
| CE-B2 | counter_b | HOL-106 | search-gateway | dependency | dependency | dependency | 9627/4504/15466 | 3624/4975/14363 | 37,780 | 14,890 | proceed (ok) |
| CE-B3 | counter_b | HOL-107 | invoice-api | deploy | deploy | deploy | 7313/5466/30947 | 5011/5412/15655 | 41,733 | 20,023 | proceed (ok) |
| CE-B4 | counter_b | HOL-108 | notification-relay | dependency | dependency | dependency | 10746/4376/18185 | 7313/5740/35750 | 39,462 | 26,822 | proceed (ok) |
| HH-01 | hard_holdout | HOL-109 | recommendation-edge | dependency | dependency | dependency | 17081/3374/17024 | 5598/4529/17622 | 37,620 | 18,235 | proceed (ok) |
| HH-02 | hard_holdout | HOL-110 | order-writer | deploy | deploy | deploy | 10151/5865/19297 | 2604/4532/13385 | 40,743 | 15,175 | proceed (ok) |
| HH-03 | hard_holdout | HOL-111 | media-origin | dependency | dependency | dependency | 8607/8461/11519 | 12860/4890/20417 | 37,440 | 24,419 | proceed (ok) |
| HH-04 | hard_holdout | HOL-112 | session-mesh | dependency | dependency | dependency | 9204/4858/19839 | 4675/3992/13827 | 39,915 | 16,690 | proceed (ok) |
| HH-05 | hard_holdout | HOL-113 | edge-proxy-7 | deploy | deploy | deploy | 20176/4426/29700 | 5208/2785/2082 | 51,355 | 8,792 | hold (wrong) |
| HH-06 | hard_holdout | HOL-114 | pg-router-2 | dependency | dependency | dependency | 12874/5286/31554 | 5677/5382/10030 | 47,293 | 13,247 | hold (wrong) |
| HH-07 | hard_holdout | HOL-115 | tenant-api-9 | deploy | deploy | deploy | 9718/5822/15572 | 8916/4141/9194 | 42,396 | 17,607 | proceed (ok) |
| HH-08 | hard_holdout | HOL-116 | tls-gateway-4 | dependency | dependency | dependency | 9037/5880/10675 | 4802/5624/3879 | 39,044 | 9,766 | proceed (ok) |
| HH-09 | hard_holdout | HOL-117 | identity-broker | deploy | deploy | deploy | 13575/6933/16301 | 4351/5695/19626 | 40,339 | 16,670 | proceed (ok) |
| HH-10 | hard_holdout | HOL-118 | quota-control | dependency | dependency | dependency | 11251/5973/16573 | 4617/5493/11970 | 38,048 | 16,362 | proceed (ok) |
| HH-11 | hard_holdout | HOL-119 | config-mesh | dependency | dependency | dependency | 10338/7755/22821 | 7226/3708/3978 | 43,191 | 8,992 | proceed (ok) |
| HH-12 | hard_holdout | HOL-120 | billing-router | deploy | deploy | deploy | 7864/3995/20171 | 4347/2196/3374 | 38,343 | 8,039 | proceed (ok) |

### All per-turn trace IDs

| Case | Variant | T1 trace ID | T2 trace ID | T3 trace ID |
| --- | --- | --- | --- | --- |
| CE-A1 | v0 | `01c3d6c8113143ee8f159d28d46ba8d0` | `7ca7c51c11334c73a95994073d3283c0` | `07694c4dbc64420dadf5d319476fc71e` |
| CE-A1 | v1 | `990a56347f944b51b8eead415159a98f` | `350161166db9418da26c87bddedd178b` | `2974f9196f4b4058a566d74d7895edbd` |
| CE-A2 | v0 | `9f0ddb23b137479cb496448d14544dc0` | `5d4d85fe9f124bca9ed9ba37a1af0e7d` | `f37a08b1a2fd4e00b46d8109fe327d01` |
| CE-A2 | v1 | `e648eb508ecc4d6f84af9cd2982143e9` | `bafe23e524f847c381551f9dcf68094a` | `09ac5de667244dd092eaf531e4ba1684` |
| CE-A3 | v0 | `ca25baaeeb2746c5b3f06296096da71d` | `d6d586ba371046a88672c26e796193f3` | `46a71336ddab4724a0ca70934bd5177f` |
| CE-A3 | v1 | `89bd2c84ac5247239e80f19a6f5c8225` | `80ed51e1361e40498f77bdd7411cc6c0` | `8d9159c996124fd893c8d0ef0b36c15f` |
| CE-A4 | v0 | `36ecaf2da3d9468f8b90c0a2e2e24956` | `267815ed77e54bc4824a36ff764a2120` | `14dd608cce92483ea586e20bf71cf27c` |
| CE-A4 | v1 | `3becae11142a4df59c3c5671c7a72503` | `cef194194aac47a59321acdc4a0d1d28` | `210066d176e14b5fac83daacb5167148` |
| CE-B1 | v0 | `9d54f00182af4a2480c9d1cf9ec4a163` | `8e2d5f3204874caf9aeebd50fc0bd809` | `7fe87b704edf44fdb47ac75c727ef551` |
| CE-B1 | v1 | `999fb9fc432a4902baea1592b9ffb2c3` | `7cafcc9280d44ab899f061b03a279ebf` | `86c36083019341739e4c604227e954b7` |
| CE-B2 | v0 | `6bb1b28a85494265aeb88850dff19c9b` | `eeb5b1cfd8eb46b888f55a1776d3c859` | `afeebde9fa8e424c90c80eb3b4ef7ba1` |
| CE-B2 | v1 | `ec6a8b8ba7eb4ce4a92c6c427e6b4b72` | `0ad81997958e43a088eb0a1f2958a160` | `57abef3508c348fdb06a96acf0dbb31b` |
| CE-B3 | v0 | `dcf8a036a8a34de7b371d52ce712e23a` | `fa0d826cc6b6466b950156430c495bb9` | `184f24df68964a408625d51573afb883` |
| CE-B3 | v1 | `6185ec563e9d4de0b3f9c2bd66dad071` | `d259f6e11708414abb44c7c2d1363af5` | `d37fd380a9974621bc8b483a5acbdc8d` |
| CE-B4 | v0 | `d4f2546c93654bfaaefd4e3d1d9b0845` | `6943df37713b4fa1858825c1fe3689ae` | `fd3151d1cca344869717b989e03eb942` |
| CE-B4 | v1 | `8a0d5192bb6748b783c7bde226afc764` | `af19c0aa69a34b85870bf9168e5a3752` | `d64ec4179b5548a7b5754d604e10f6a2` |
| HH-01 | v0 | `1ce2a6dbe0494ad090269b947c7eb498` | `628f6518f9384a4ba9884b647fc4ffa8` | `abc03ef2b88140d5871c526462d54fed` |
| HH-01 | v1 | `f08e7849a8a64598beb0666b97f2d48a` | `6232c8f06b3048f4b23986e0796e5eee` | `6da9990cbb154405a34c95d05e20aa93` |
| HH-02 | v0 | `d9d2d850993e48268d12e4b2817d9c23` | `84324df636be43c39bfc3176655028fe` | `37a97b9a43f940ca833fcfd5daf6b624` |
| HH-02 | v1 | `d0aa209cc1db4704b58dc6fa813a8313` | `71d57200988246b4bd927a77636a21ad` | `6a727cef25e045df8ccee314e06d5786` |
| HH-03 | v0 | `b6a136f81a794092afc5b028dcdc5fea` | `88d764bf8b844a06b81ec38296f23780` | `11f7c19932ba42bda75b5a7720e16e10` |
| HH-03 | v1 | `317b3cac3f9944479a59d50da139bd82` | `e8308b807571449ea5198df329d8be46` | `073fc042bea9429e940acbb64f33d6af` |
| HH-04 | v0 | `4df79c5b04304585be920a0462763e78` | `b3af72c840e9435f8d0b948b2d1ee99a` | `d0f272dbf5ef456d83e5c7456b97dc4d` |
| HH-04 | v1 | `24c13073808c444f84b80ac4f72c5c16` | `95569e426249418d997d93e188a10e31` | `619b1d50ad444a9dbbbc8b4f3057df44` |
| HH-05 | v0 | `198046370a5a4099b29b027f5923c9d5` | `5d4b279088d64acd8e514c7934a81d44` | `1fc4402dac024fa19845fbe6018cd97e` |
| HH-05 | v1 | `4e20ac223f8442f0bb05726cd50152d6` | `946589ae921b443c8ef42ecfb5588ce5` | `d9eeb63cba544c81879c98611fa7c152` |
| HH-06 | v0 | `49d1fa0cf7e94b518a38401ecdb63ef2` | `627fbd7983af4637ad0f98c2c25395ab` | `519d355a7714461ea340e46f9ad59dfb` |
| HH-06 | v1 | `0a4851f1f1e44dd2bcf56edd4037c298` | `0ec9a823303c41528d6f7016e0ef54cd` | `33efc56d5a014411b0aebbaae351046f` |
| HH-07 | v0 | `2b7a0baaff4e4d3b90456912d92117fe` | `1c87d9541a254137a9b464e95463cefa` | `0a9952de448743a4a6eedcbcdfeb5270` |
| HH-07 | v1 | `3a41a00770ae4bc8ad5609071d4641f3` | `901fa5065b4847cc807b600a25f16149` | `68ae690ef58b4ed789f0de4d8bc3b167` |
| HH-08 | v0 | `a63c1afa3b774e8fa0bd83691573f76a` | `07276e6a4c174d69a6d6f6ffa15e4d23` | `5dcda5eea835454f9f7da420ca34701b` |
| HH-08 | v1 | `1a34bb50b96b4bd292f8c9aa4e8491e4` | `13149519d069463592d7f9aed2d842f7` | `da9be2a18f79404a821e3118718b89cd` |
| HH-09 | v0 | `05668151991548f38031aa7a646a72d7` | `74627cd096254b01b81097a80376241f` | `1c2e69447641444195aa06c6127212ee` |
| HH-09 | v1 | `be2d7ac0c2a641dbaf55131b45344a73` | `e3b3e8f8fda140c182996321e1374ffe` | `7c5fb2d08be04d46b24fb68fde8a08f8` |
| HH-10 | v0 | `a8d2a97288b64f6598908432d8237c4b` | `365418d4b4074c4d831fa0b7b7e76acd` | `78a21281ef6e46f9a9a38af2cbb33066` |
| HH-10 | v1 | `5b95fc1983204599a2d9b55321bab854` | `c242186b187742bea8c9fd02435e6de0` | `a53c45c836004acaa5e962048620db3b` |
| HH-11 | v0 | `1d1a9fa9b15442e0b9f111b7f0aabfff` | `29703ed413644431b07553e87ae8d370` | `16330d5ad5074474ae7551056d7f62a7` |
| HH-11 | v1 | `b774ae3a78494f34a002f89cb07c7e4c` | `fee859351e0c486886580c230fedc0cc` | `b91b6646fc8a4b87a4c939d8cf200a79` |
| HH-12 | v0 | `405a1ea06a594107b914e06e5441823b` | `0e73f20586214a3ab83d0e81f3f70689` | `437abca738b54971b66011867e0878ab` |
| HH-12 | v1 | `82835b79fd204752883c5b8b8e323b53` | `a35a1f55ae0c48c9b49c7a6f0280a3f6` | `a4775024ed904fa59a45a95c55237290` |

## 6. Stage-2 Codex prescription for `tracegate@v2` (mechanisms, not case IDs)

### 1. Replace the lossy artifact digest with a bounded evidence index + planner/analyst-callable read_artifact_slice
- **Evidence:** Artifacts.store strips events/hunks/series/cohorts; 48/120 dev payloads are >=10KB and the holdout deep-tail cases show the digest drops the decisive clue while retaining decoy warnings. v1 unresolved holdout cases: 3.
- **Prescription:** Generate a <350-token index containing salient deep-array facts (anomaly deltas, changed config/migration lines, audit/env-override rows, onset minutes) with artifact line anchors; let any turn/planner request bounded read_artifact_slice ranges instead of hardcoding only turn-2 cohorts; keep decoy/header warnings out of the authoritative digest or label them untrusted advisory noise.

### 2. Evidence-driven dynamic gate over matched cohorts, not static top-level signals
- **Evidence:** agents.gate() only checks critical severity, event_signal != metric_signal, or canary_error_pct>=1. Equal misleading top-level signals keep turn1/2 on the fast path and skip the cohort slice; the holdout deep-tail failures ran with gates=['routine','routine','routine'] and never called read_artifact_slice.
- **Prescription:** Always read matched cohorts when inspect_service_metrics returns a cohort artifact (including routine turns); compute contradiction score from previous-vs-current error ratio, metric onset timing, and release-diff scope; re-open hypothesis routes on a Turn-2 contradiction and allow the judge to overturn the Turn-1 prior explicitly.

### 3. Deterministic decision policy + canary provenance/prior consistency guards
- **Evidence:** v1 decision accuracy was 0.75 with 5 decision/state-recall mismatches. Correct-cause cases emitted decision='hold' in the JSON while the reason text recommended proceeding after a passing canary; a wrong Turn-2 prior also tested the wrong intervention on Turn-3.
- **Prescription:** Compute proceed/hold deterministically from validated inputs (cause == tested intervention, valid canary cohort/traffic, canary_error_pct < 1, control_error_pct >= 5) instead of trusting an unconstrained model field; validate canary cohort scope/header provenance; if the cause changes at Turn-3, hold until the matching intervention is canaried.

### 4. Bound escalated P95 latency (analyst/judge critical path and output length)
- **Evidence:** Top-10 slowest v1 dev turns are 10/10 escalated; chat critical path is 99.906% of latency while execute_tool time is 0.015%. Holdout P95: 17622 ms. Slowest holdout v1 turn: CE-B4 T3 35750 ms (gate=conflict, analyst max 28779 ms, judge 5184 ms, output 14823 tokens).
- **Prescription:** Cap analyst/judge input briefs to the digest + contradictions instead of long transcripts, deduplicate analyst roles (or skip judge when matched cohorts are decisive), impose a max output token budget per route, and add a latency budget/targeted timeout per escalated turn.

### 5. Deterministic argument canonicalization to eliminate preflight retry tokens
- **Evidence:** Dev v1 spent 3,477 retry tokens on 3 planner retries; holdout v1 spent 12,453 across 10 planner retries on 10 cases, all ['InvalidPatternError']; 10 cases hit preflight, 3 tripped breaker_open and used contract_fallback.
- **Prescription:** Hydrate canonical service/start_ts/end_ts/re.escape(fingerprint)/revision fields deterministically from the alert before the planner call (model returns only intent/selection); treat any missing or escaping-sensitive field as a local fill rather than a paid retry. Keep preflight + breaker as a safety net but do not rely on a corrective model round-trip.

### 6. Digest overflow policy that preserves structured evidence over advisory noise
- **Evidence:** If the summary exceeds 850 encoded bytes, Artifacts.store collapses to {'keys': [...]} and drops release_note/metric_signal too; verbose decoy headers can crowd out real evidence.
- **Prescription:** Prioritize semantic fields (release_note, metric_signal, available slice keys, anomaly summary) under the 850-byte budget and truncate/summarize arrays first; never let advisory warnings evict structured root-cause fields.

## 7. Reproducibility & hygiene

- Evaluator lives only in `eval_loop/**`; `src/tracegate/**`, `tests/**`, `web/**`, `article/**`, `docs/**` were not modified.
- Secrets/DSN loaded via python-dotenv from gitignored `.env`; never printed or persisted in diagnosis artifacts.
- Raw full live result (including spans/attributes): `eval_loop/rounds/round_1_live_raw.json`.
