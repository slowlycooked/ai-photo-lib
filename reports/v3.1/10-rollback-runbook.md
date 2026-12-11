# V3.1 Rollback Runbook

## Configuration Rollback

Preferred and reversible:

```bash
PIPELINE_V31_ENABLED=false
AI_INPUT_PROFILES_ENABLED=false
AI_INPUT_PROFILE=existing
ASYNC_SEMANTIC_INDEX_ENABLED=false
BACKFILL_CAMPAIGN_ENABLED=false
REVISION_FENCING_ENABLED=false
MAINTENANCE_SCHEDULER_V2_ENABLED=false
```

Restart only the affected service after approval. Before disabling async indexing, inspect `semantic_index` queued/running counts; drain them or retain an explicit backlog plan.

## Feature State Rollback

- Input profile: return to `existing`; dedicated derivatives can remain on disk.
- Campaign: pause or drain first; never delete queued jobs to stop a campaign.
- Async index: stop new claims, let queued tasks finish or record their IDs, then disable.
- Adaptive retry: requires code rollback; Compact and Standard remain schema-compatible.

## Database Rollback

Migration 048 downgrade removes only additive V3.1 columns/tables. Do not run it while campaign or semantic-index jobs are active. Stop writes, preserve current state, obtain Martin's explicit restoration approval, and prefer config rollback over destructive database restoration.

Never delete photos, analyses, embeddings, semantic indexes, or historical jobs as a rollback step.
