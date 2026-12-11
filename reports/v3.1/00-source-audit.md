# AI Photo Lib V3.1 Phase 0 Source Audit

Audit date: 2026-12-11
Reference commit: `9b9a51fecc988217f5ef16e9903dc82452e78122`
Audit branch: `main`

## Scope

- Project type: application.
- Owner: Martin.
- Git boundary: `/Users/martinclaw/Projects/ai-photo-lib`.
- Database: PostgreSQL behind the service-hub runtime, migration `047_project_self_persons`.
- Large media and thumbnails remain in their existing NAS runtime paths.
- No database schema migration was added in Phase 0.

The worktree already contained unrelated frontend and design-document changes before this task. Those changes were preserved and were not included in the V3.1 backend patch.

## Code Findings

| ID | Finding | Evidence | Phase 0 action |
|---|---|---|---|
| GAP-01 | Maintenance scheduling and task claiming share the Worker claim session. | `apps/worker/main.py` `run()` schedules maintenance before filling task slots. | Not changed; planned for V3.1.2. |
| GAP-02 | Existing performance data only exposed total model duration, output characters and parse attempts. | `apps/api/app/services/aijob_app_service.py`. | Fixed with nested `performance_metrics` in `AIJob.model_params`. |
| GAP-03 | Analysis, legacy embedding, semantic embedding/indexing and cache invalidation run synchronously in one job. | `_process_analysis_job()` and `_index_semantic_layers()`. | Timed but not decoupled; async indexing remains V3.1.3. |
| GAP-04 | JSON retry used the same token budget for both attempts. | `apps/api/app/photo_understanding/pipeline.py`. | Attempts and parse codes are now measured; adaptive retry remains V3.1.1. |
| GAP-05 | Lease heartbeat exists but is only renewed after the complete analysis call. | `TaskClaimService.touch_ai_job_lease()`. | Not changed; planned for V3.1.2. |
| GAP-06 | `restart_analysis()` deleted historical `success` and `failed` jobs even when `clear_existing_analysis` was false. | `ProjectAIJobsAppService.restart_analysis()`. | Fixed: historical jobs are now always preserved. |
| GAP-07 | AI job success can coexist with failed semantic vectors. | Semantic indexing catches failures while the analysis job succeeds. | Not changed; Phase 0 records the distinction. |
| GAP-08 | Reanalysis resets photo status to `indexed`. | `restart_analysis()`. | Not changed; requires index consistency work. |
| GAP-09 | Benchmark has concurrency support but no production end-to-end benchmark. | `apps/api/run_understanding_benchmark.py`. | Not changed; quality benchmark remains NOT RUN. |
| GAP-10 | Search cache is invalidated per successful analysis. | `_invalidate_project_search_cache()`. | Timed in Phase 0; batching remains later. |

## Phase 0 Implementation

### Historical job protection

`restart_analysis()` no longer deletes historical `success` or `failed` AI jobs. `clear_existing_analysis` still means deleting only the derived analysis and semantic documents when explicitly requested. Queued and running duplicate suppression remains unchanged, so selecting completed photos can create a new reanalysis job without erasing audit history.

Tests:

- `test_restart_preserves_success_and_failed_job_history`
- `test_restart_with_explicit_clear_preserves_history_while_clearing_analysis`

### Performance observability

The optional `metrics` parameter was added to `analyze_image()` without changing its string return contract. When the OpenAI-compatible response supplies usage data, prompt tokens, completion tokens and finish reason are captured; absent fields remain `null`.

`understand_photo()` now records input hash timing, each VLM attempt, request timing, client media preparation timing, max token budget, parse timing and parse error codes. `AIJobAppService` records settings resolution, image source and size, inference, analysis persistence, legacy embedding, semantic indexing, object binding, cache invalidation and total processing time.

Metrics are stored at `AIJob.model_params.performance_metrics`. Failed, superseded and successful jobs all retain partial metrics. Missing model-side values are represented as `null`, not estimated.

The `db_commit` timing is intentionally `null` in Phase 0 because the worker owns the transaction commit after `AIJobAppService.process_job()` returns. The `end_to_end_ms` value is also `null` until the timestamp boundary and search-ready state have a reliable cross-stage source.

## Verification

Focused tests:

```bash
cd apps/api
.venv/bin/python -m pytest tests/test_aijob_understanding_v3.py tests/test_project_ai_history_preservation.py -q
.venv/bin/python -m pytest tests/test_aijob_app_service.py tests/test_task_claim_service.py tests/test_photo_understanding_prompts.py tests/test_prompt_render_and_retry.py tests/test_understanding_benchmark.py -q
```

Result: 14 passed, then 53 passed.

Full backend result:

```bash
cd apps/api
.venv/bin/python -m pytest -q
```

Result: 1303 passed, 3 failed.

The three failures are existing assertions in `tests/test_project_effective_settings_endpoint.py` and conflict with planner and embedding values loaded from the local environment. They are outside the Phase 0 code path and were not changed here.

## Rollback

Phase 0 has no schema migration. Revert the backend commit or working-tree changes to restore the prior behavior. Existing queued jobs remain untouched. The first production Worker restart after deployment will begin writing `performance_metrics`; jobs completed by the old Worker continue to use the old metric shape.
