# V3.1.3 Async Semantic Index Implementation Report

Date: 2026-12-11

## Implemented

### Transactional outbox on ai_jobs

When `PIPELINE_V31_ENABLED=true` and `ASYNC_SEMANTIC_INDEX_ENABLED=true`, a successful V3 analysis flushes a `semantic_index` AIJob in the same uncommitted unit of work. The caller's existing commit publishes both the analysis and index task atomically. The analysis job then succeeds with photo status `ai_analyzed`; only the index job sets `ai_indexed`.

The index task stores the target `analysis_revision` and schema version. It re-reads L1, regenerates legacy and semantic embeddings, and fails/retries independently when embedding is unavailable. It never calls the VLM. If the current revision differs from the target, the task is marked superseded rather than overwriting newer evidence.

### Operator reconcile

`GET /projects/{id}/ai/index/status` returns semantic coverage, pending photo-id previews for `missing` / `changed` / `failed`, and active index-job count. Pass `include_consistency=true` for the expensive full invariant scan; the polling default intentionally omits it.

`POST /projects/{id}/ai/index/reconcile` is project-manager scoped and turns those findings into bounded `semantic_index` jobs. It supports `missing`, `changed` and `failed`, a 1-1000 photo limit, and an explicit dry run. It skips stale sources, reuses an active job for the same revision, and supersedes only a stale active revision. It never calls the VLM.

The Project Pipeline Monitor shows pending missing/changed/failed counts and exposes a labeled dry-run-first reconcile form with scope, limit and status feedback.

### Search availability

The disabled default preserves the existing synchronous path exactly. When enabled, existing semantic documents remain searchable while the dedicated index task rebuilds. A failed index task leaves the committed analysis intact and marks non-ready vectors for retry. Search cache invalidation happens when the index job reaches a terminal ready state.

## Tests

Covered:

- analysis creates exactly one pending semantic-index job;
- analysis success does not build semantic documents synchronously;
- index job builds documents/vectors without invoking the VLM;
- embedding failure retries the index job while preserving the analysis;
- stale index revision is superseded;
- photo status is `ai_analyzed` after analysis and `ai_indexed` only after indexing.
- dry-run reconcile creates no jobs;
- missing/changed/failed reconcile remains project-scoped and revision-aware;
- same-revision active jobs are reused rather than duplicated;
- stale sources are skipped;
- pipeline page submits a dry run and announces the selected count.

## Production Consistency

Not run. The production index reconciliation must wait for migration and API/Worker deployment approval. Current Phase 0 counts showed 90,361 documents, 84,412 ready semantic embeddings across 21,014 photos, and only 19 photos with status `ai_indexed`; those legacy/index status discrepancies must be reconciled before campaign completion is declared.

## Rollback

Set `ASYNC_SEMANTIC_INDEX_ENABLED=false`, stop new claims, drain or safely retain existing `semantic_index` jobs, then restart Worker. Do not merely disable the feature while leaving an unseen backlog.
