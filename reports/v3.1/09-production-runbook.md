# V3.1 Production Runbook

## Precondition

- Working tree reviewed and committed by Martin.
- PostgreSQL backup verified.
- Martin explicitly approves the exact API and Worker service actions.
- No running campaign configuration changes.

## Deploy Sequence

1. Stop claiming safely only if Martin approves stopping `dev.ai-photo.worker`.
2. Record `git rev-parse HEAD` and `alembic current`.
3. Apply migration:
   ```bash
   cd apps/api && .venv/bin/alembic upgrade head
   ```
4. Verify:
   ```bash
   cd apps/api && .venv/bin/alembic current
   .venv/bin/python db_schema_check.py
   curl -fsS http://127.0.0.1:8081/health
   ```
5. Restart only `dev.ai-photo.api` and `dev.ai-photo.worker` with Martin's exact approval.
6. Confirm service-hub shows both jobs running and Worker starts with the expected commit.
7. Keep every V3.1 flag false and observe one existing job.
8. Enable only `PIPELINE_V31_ENABLED=true` for the next canary window.
9. Use `/projects/{id}/ai/pipeline/status` and `/projects/{id}/ai/pipeline/metrics` for evidence.

## Canary

Create only a selected 30-photo campaign after `BACKFILL_CAMPAIGN_ENABLED=true`. Do not use `scope=all` for the first run.

## 2026-12-11 Execution Record

With Martin's explicit confirmation:

1. Created and checksum-verified `pre048.dump` in the existing `/Users/martinclaw/Backups/ai-photo-lib/` boundary.
2. Ran `alembic upgrade head`; production moved from `047_project_self_persons` to `048_pipeline_v31_execution_control`.
3. Ran `db_schema_check.py`; all checks passed.
4. Restarted only `dev.ai-photo.api` and `dev.ai-photo.worker` through service-hub; both audit records ended `succeeded` with exit code 0.
5. Verified `/health` returns `ok`, launchd keeps both jobs running, and the new Worker claims jobs with nonzero claim generations.
6. Verified failed-model metrics in `AIJob.model_params.performance_metrics`; missing model-side stage values remain null rather than invented.

No behavioral rollout flag was enabled.

## Abort Criteria

Abort and disable the changed feature if any occur:

- Worker fails to start after migration.
- Claim generation is null after migration.
- Async analysis leaves no semantic-index task.
- Index backlog rises with no worker consumption.
- Stale revision overwrites a newer analysis.
- Ollama repeatedly reloads or memory approaches host capacity.
