# V3.1 Final Delivery Status

Date: 2026-12-11

## Delivered In Working Tree

- Phase 0 data protection and performance observability.
- V3.1.1 adaptive token retry and isolated input profiles.
- V3.1.2 fair claims, fencing generation, independent heartbeat, optional maintenance thread and index backpressure.
- V3.1.3 revision-aware transactional semantic-index jobs.
- V3.1.4 campaign lifecycle, migration schema, project APIs and monitor UI.
- Pipeline status/metrics/workers APIs and `/projects/:projectId/pipeline` page.

## Verification

Latest full API run: **1324 passed, 3 failed**. The three failures are pre-existing assertions in `test_project_effective_settings_endpoint.py` coupled to local `.env` planner/embedding defaults; they are outside the V3.1 code path.

Web typecheck and production build passed. `PipelineMonitorPage` is emitted as a separate lazy bundle.

Equivalent release-preflight checks also passed: 224 backend core/isolation/runtime tests, 98 web maturity/page tests, web typecheck/build, and mobile-web typecheck/build. The repository `scripts/release-preflight.sh` itself could not start because the root-level `.venv` is absent; no bootstrap or dependency installation was performed.

## Deployment Status

**Schema and process deployment completed on 2026-12-11 with Martin's explicit authorization.**

- Backup: `/Users/martinclaw/Backups/ai-photo-lib/20261211-v31-migration/pre048.dump`
- Backup size/hash: 491,042,890 bytes; SHA-256 `be03c345a7b066ab2513aec03aef78302721e217a9ba10e633af2e31fa156756`
- `pg_restore --list`: 485 entries; checksum verification passed.
- Alembic: `047_project_self_persons` -> `048_pipeline_v31_execution_control`; schema self-check passed.
- API restart: service-hub operation `op_6933ad60b14d` succeeded, PID 71075.
- Worker restart: service-hub operation `op_6895d1a8f971` succeeded, PID 72772 with Python child 72779.
- Post-restart evidence: job `218741` has claim generations 1 through 3 and writes `performance_metrics`; failed attempt recorded two model requests, 4272/1127 and 4344/1425 prompt/completion tokens, and 79,523 ms processing total.

All behavioral rollout flags remain false: input profiles, async semantic indexing, campaigns, pre-write fencing, and maintenance v2 are not enabled. Adaptive token retry, claim generations, heartbeat, historical-job protection, fair queueing, and metrics are active.

## Release Gate

Do not enable `PIPELINE_V31_ENABLED` until all remaining conditions are true:

1. Historical-job protection is observed on a canary.
5. Adaptive retry and input profiles have real quality/performance comparisons.
6. Async index backlog drains with no stale overwrite.
7. Search regression meets the documented thresholds or is explicitly accepted as NOT RUN with no production enablement.
8. A four-hour soak passes.

## Known Risks

- No real Compact or input-profile quality benchmark.
- No concurrency or Ollama memory matrix.
- Production timestamp columns mix Python UTC and database-local defaults; monitoring deliberately uses completion spans and monotonic processing timings.
- Legacy `photo_embeddings.failed` rows and semantic ready/photo-status discrepancies still require reconciliation.
- The V3.1 work is still uncommitted in the working tree. Production is executing this local working tree; commit/review/push handling remains Martin's decision.
