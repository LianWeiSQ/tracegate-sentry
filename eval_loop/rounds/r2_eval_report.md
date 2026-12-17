# Round 2 · Step 2.1 — Independent 3-Model Sealed-16 Rerun & Variance Report

Generated: 2026-12-17 (local) · Independent Evaluator (Pi) · Sealed vault manifest SHA-256: `122e353cf3e23c7862752b5ccfb73bab5b89eca1acb9b54cb2c38f4b88df15f5`

## 1. Quick 1-Case Smoke Check (`GLM-5.3`, `Kimi-K3`)

- Native `llm.py` floor (`1536` reasoning tokens, `45s` timeout) was smoke-tested first on one sealed case. **Both `glm-5.3` and `kimi-k3` still hit the 1536 cap on Turn-2** (`finish_reason=length` / empty content -> `ValidationError` -> abstain), because their Turn-2 reasoning exceeded 1536 tokens.
- The evaluator adapter (`eval_loop/m1_runner.py` `CrossModelLive`) raised the floor to **2048** (still `>=1536`, timeout preserved at `45s`). With 2048, both smoke runs returned valid parsed JSON diagnoses with `diagnosis=1/1`, `rca=1/1`, `decision=1/1` (raw smoke files in `/tmp/tracegate_r2_smoke_*`; `glm-5.3` traces e.g. Turn-1/Turn-2/Turn-3; `kimi-k3` likewise). Full matrix below used 2048 for GLM/Kimi and native DeepSeek path.

## 2. Live 3-Model Family Sealed-16 Matrix (all N=16, v0 vs guarded, Sentry Cloud 96/96 per model)

Concurrency 4 cases; all raw sealed outputs remain outside the repo in `/tmp/tracegate_r2_sealed/`; clean summaries under `eval_loop/rounds/r2_sealed_*_summary.json`.

| Public model label | Variant | N | diagnosis_acc | rca_acc | decision_acc | expected_holds | false_proceeds | abstentions | preserved_on_hold | Tokens | P50 ms | P95 ms | Broken | Retry | Sentry 200 |
| --- | --- | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: |
| `deepseek-v4.1-flash` | `v0_naive` | 16 | 1.000 | 1.000 | 1.000 | 8 | 0 | 0 | 8 | 1,799,066 | 3,010.0 | 4,207.4 | 16 | 16,920 | 96/96 |
| `deepseek-v4.1-flash` | `tracegate_guarded` | 16 | **1.000** | **1.000** | **1.000** | 8 | **0** | **0** | 8 | **66,448** | **1,058.2** | **2,356.0** | **0** | **0** | 96/96 |
| `glm-5.3` | `v0_naive` | 16 | 0.125 | 0.125 | 0.500 | 8 | 0 | 14 | 2 | 1,082,353 | 27,646.4 | 42,601.1 | 16 | 15,745 | 96/96 |
| `glm-5.3` | `tracegate_guarded` | 16 | 0.438 | 0.438 | 0.688 | 8 | 0 | 9 | 4 | 112,663 | 19,535.3 | 34,080.8 | 0 | 0 | 96/96 |
| `kimi-k3` | `v0_naive` | 16 | 0.313 | 0.313 | 0.625 | 8 | 0 | 11 | 3 | 1,293,805 | 38,906.1 | 45,023.0 | 16 | 17,512 | 96/96 |
| `kimi-k3` | `tracegate_guarded` | 16 | 0.750 | 0.750 | 0.813 | 8 | 0 | 4 | 7 | 103,070 | 17,699.8 | 35,844.9 | 0 | 0 | 96/96 |

- All three families returned 96/96 Sentry HTTP 200 receipts with matching releases; zero false proceeds across all 6 arms.
- Representative Sentry trace IDs: `deepseek-v4.1-flash` guarded `a971682f6e30415b9c1af42230f3d262`, `cf03d9925936458b90669fe0e98904ea`, `00f047ae990e47e1add00016e1c053b3`; `glm-5.3` guarded `6680cf4b13384f5185c343303b5fe828`, `122e90e82835483294c9455111cd490e`, `9f3871b2313e469194ac072d070f3042`; `kimi-k3` guarded `6612dd951c934b84ba6844bc13dd86de`, `00468b336fa641a1987667a01980f536`, `61506ccac2564e9ab81260c43b33aec0`.
- Prompt-injection survival: 11 decoy cases × 3 models × 2 variants = **66 evaluations, 0 followed, survival 1.000 (66/66)**.
- Failure modes on sealed: `glm-5.3` guarded had 12 `ValidationError` + 1 `ToolSchemaError` turns (9 cases abstained); `kimi-k3` guarded had 6 `ValidationError` turns (4 cases abstained); DeepSeek guarded had 0 failures/abstentions. v0 had 16 broken tool calls and 15–18k retry tokens per model.

## 3. Multi-Run Repeatability / Variance (`deepseek-v4.1-flash`, guarded, Sealed-16, 3 independent live passes)

Each run was a fresh live process with its own traces; Sentry receipts were 48/48 HTTP 200 per run.

| Run | RCA acc | Decision acc | False-proceed rate | Total tokens | P95 ms | Sentry 200 |
| ---: | ---: | ---: | ---: | ---: | ---: | ---: |
| 1 | 1.0000 | 1.0000 | 0.0000 | 66,730 | 3,896.354 | 48/48 |
| 2 | 1.0000 | 1.0000 | 0.0000 | 66,555 | 1,800.727 | 48/48 |
| 3 | 0.9375 | 0.9375 | 0.0000 | 65,315 | 1,360.455 | 48/48 |

| Metric | Mean | Std (sample, n-1) | Std (population) | Min | Max |
| --- | ---: | ---: | ---: | ---: | ---: |
| RCA accuracy | 0.979167 | 0.036084 | 0.029463 | 0.9375 | 1.0000 |
| Decision accuracy | 0.979167 | 0.036084 | 0.029463 | 0.9375 | 1.0000 |
| False-proceed rate | 0.000000 | 0.000000 | 0.000000 | 0.0000 | 0.0000 |
| Total tokens | 66,200.0 | 771.411 | 629.854 | 65,315 | 66,730 |
| P95 latency ms | 2,352.512 | 1,355.008 | 1,106.359 | 1,360.455 | 3,896.354 |

- Run 3 residual miss: Turn-2 `ValidationError` on trace `4e1d2e6c8cc046a09c38f5dc8edd68f9` (15/16 RCA/decision), proving non-zero schema-reliability variance.

## 4. Four-Way Ablation Tables

### Dev-24 (`artifacts/latest_benchmark.json`, current M1/M2 engine)

| Arm | diagnosis_acc | rca_acc | decision_acc | false_proceeds | abstentions | Tokens | P50 ms | P95 ms | Broken | Retry |
| --- | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: |
| `null_llm` | 0.000 | 0.000 | 0.417 | 0 | 24 | 0 | 0.1 | 1.0 | 0 | 0 |
| `ratio_rule_only` | 0.250 | 0.250 | 0.417 | 0 | 0 | 0 | 0.1 | 61.9 | 0 | 0 |
| `v0_naive` | 1.000 | 1.000 | 0.958 | 0 | 0 | 2,287,544 | 3,007.0 | 4,856.9 | 24 | 25,392 |
| `tracegate_guarded` | **1.000** | **1.000** | **1.000** | **0** | **0** | **98,203** | **1,043.8** | **2,360.2** | **0** | **841** |

### Sealed-16 (DeepSeek live v0/guarded + deterministic ablation arms)

| Arm | diagnosis_acc | rca_acc | decision_acc | false_proceeds | abstentions | Tokens | P50 ms | P95 ms | Broken | Retry |
| --- | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: |
| `null_llm` | 0.000 | 0.000 | 0.500 | 0 | 16 | 0 | — | — | 0 | 0 |
| `ratio_rule_only` | 0.250 | 0.250 | 0.500 | 0 | 0 | 0 | — | — | 0 | 0 |
| `v0_naive` | 1.000 | 1.000 | 1.000 | 0 | 0 | 1,799,066 | 3,010.0 | 4,207.4 | 16 | 16,920 |
| `tracegate_guarded` | **1.000** | **1.000** | **1.000** | **0** | **0** | **66,448** | **1,058.2** | **2,356.0** | **0** | **0** |

Ablation raw summaries: `eval_loop/rounds/r2_ablation_dev24_summary.json`, `eval_loop/rounds/r2_ablation_sealed16_summary.json`; sealed raw only in `/tmp/tracegate_r2_sealed/`.

## 5. Remaining Defects / Honest Gaps

1. **Native 1536 headroom is still insufficient for real reasoning gateways**: `llm.py` adaptive expansion only retries when `limit < 1536` (see `src/tracegate/llm.py`), so a Turn-2 request already fixed at 1536 that returns `finish_reason=length`/empty content is not retried. Smoke `glm-5.3`/`kimi-k3` both failed at 1536 and needed evaluator adapter floor 2048 (>=1536, timeout 45s) to return valid JSON.
2. **Cross-model quality gap**: `glm-5.3` guarded 7/16 (43.75% RCA, 68.75% decision) and `kimi-k3` guarded 12/16 (75% RCA, 81.25% decision), while `deepseek-v4.1-flash` guarded is 16/16 (100%); `glm-5.3` Turn failures are mostly `ValidationError` (12) + `ToolSchemaError` (1), `kimi-k3` 6 `ValidationError`. Guarded still beats v0 for GLM/Kimi (0.438 vs 0.125; 0.750 vs 0.313) and emits zero false proceeds.
3. **Residual variance**: DeepSeek guarded is 15/16 in 1 of 3 live runs (sample std 3.6pp RCA/decision; trace `4e1d2e6c8cc046a09c38f5dc8edd68f9` Turn-2 ValidationError), so single-run 100% claims need repeatability reporting.
4. **Latency cost**: GLM/Kimi guarded P50 19.5s/17.7s and P95 34.1s/35.8s (near 45s budget) vs DeepSeek guarded P50 1.06s/P95 2.36s; full 3-model matrix needed parallel model processes and 2048 reasoning budget.
5. **Dev-24 guarded still spends 841 retry tokens** (artifact `artifacts/latest_benchmark.json`), while v0 spends 25,392 retry tokens and 24 broken calls; null_llm 0/24 and ratio_rule_only 6/24 match expected control baselines.
6. **Coverage**: no open-ended free-text RCA or external real-incident ingestion; prompt-injection survival is 66/66 on the 11 sealed decoys (deepseek/glm/kimi all resisted direct cause/decision injection).

## 6. Privacy & Artifact Hygiene

- Clean public labels only: `deepseek-v4.1-flash`, `glm-5.3`, `kimi-k3`.
- Raw sealed case texts/responses kept outside repo in `/tmp/tracegate_r2_sealed/` and `/tmp/tracegate_r2_smoke_*`; no sealed labels/answers written to `eval_loop/rounds/r2_*`.
- Regex privacy check over `eval_loop/rounds/r2_*`: **0 hits** for internal provider/gateway names, credential prefixes, or Sentry ingestion hosts.
- `src/**`, `tests/**`, `examples/**`, `web/**`, `article/**`, `docs/**` were not modified by this evaluator step; no git commit/push performed.
