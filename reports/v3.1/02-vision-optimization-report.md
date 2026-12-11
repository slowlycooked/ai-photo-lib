# V3.1.1 Vision Optimization Implementation Report

Date: 2026-12-11
Reference commit: `9b9a51fecc988217f5ef16e9903dc82452e78122`

## Implemented

### Adaptive output budget

`understand_photo()` now supports bounded `initial`, `retry`, parse-retry and total-attempt budgets. A `json_truncated` result advances from the project budget to the variant retry ceiling: 6144 tokens for Standard and 4096 for Compact. Schema errors use the repair prompt at the same budget. Total parse attempts are capped at one, so one job can issue at most two VLM requests. The caller records every attempt and its token ceiling in `performance_metrics.vlm_attempt_metrics`.

`resolve_understanding_token_budget()` never lowers the project budget and keeps an already-larger project budget unchanged.

### Dedicated AI input profiles

Profiles are:

| Profile | Long edge | Derivative kind |
|---|---:|---|
| `light` | 512 | `ai_input_light` |
| `balanced` | 768 | `ai_input_balanced` |
| `detail` | 1024 | `ai_input_detail` |

The implementation reuses `PhotoDerivativeService` and stores derivatives under the project thumbnail root's existing derivatives boundary. It does not overwrite the UI `ai_thumbnail`, does not touch originals, and does not enlarge a source smaller than the requested edge. Actual width, height, bytes and source are recorded. Video continues through the existing video path.

The feature is disabled by `AI_INPUT_PROFILES_ENABLED=false` and defaults to `AI_INPUT_PROFILE=existing`.

## Tests

```bash
cd apps/api
.venv/bin/python -m pytest tests/test_adaptive_vision_retry.py tests/test_ai_input_profile.py tests/test_aijob_understanding_v3.py -q
```

Result: all selected tests passed. The later full API run produced 1324 passed and 3 known failures in `test_project_effective_settings_endpoint.py`.

## Real Benchmark

The required B00 through B04 matrix is **NOT RUN**:

| Run | Prompt | Input | Result |
|---|---|---|---|
| B00 | Standard | current | NOT RUN |
| B01 | Compact | current | NOT RUN |
| B02 | Compact | 512px | NOT RUN |
| B03 | Compact | 768px | NOT RUN |
| B04 | Compact | 1024px | NOT RUN |

No Compact quality result, image-profile quality result or throughput claim is approved. The Phase 0 completion-time baseline remains approximately 33.7 photos/hour under Standard/current input/concurrency 1.

## Rollout

1. Apply migration `048_pipeline_v31_execution_control` only after a verified database backup.
2. Restart API and Worker in the approved service-hub window.
3. Enable `PIPELINE_V31_ENABLED=true` while `AI_INPUT_PROFILES_ENABLED=false`.
4. Run a small canary and compare `performance_metrics` against the Phase 0 baseline.
5. Only then enable input profiles, starting with a selected non-production project.

## Rollback

Set `AI_INPUT_PROFILES_ENABLED=false` and `AI_INPUT_PROFILE=existing`, then restart the Worker. Adaptive retry can be reverted only by code rollback because it is part of the active V3 parse path; Compact and existing analyses remain compatible because the schema is unchanged.
