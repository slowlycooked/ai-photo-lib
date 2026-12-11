# V3.1.4 Backfill Campaign Migration Report

Date: 2026-12-11

## Implemented

Migration `048_pipeline_v31_execution_control` adds:

- `ai_jobs.priority`, `claim_generation`, nullable `campaign_id` and `campaign_item_id`;
- `ai_backfill_campaigns`;
- `ai_backfill_campaign_items`.

The additive design lets all 60,342 existing queued jobs continue without a campaign association. Existing analyses, embeddings, semantic indexes and historical jobs are not rewritten or deleted.

The campaign service supports `all`, `legacy` and `selected` scopes. Each target photo gets one immutable campaign item. New campaign jobs use priority 20 and carry both campaign IDs. Pause/resume/drain only change lifecycle and claim visibility; queued work is never deleted. Cancel marks queued jobs failed and queued items cancelled while leaving a currently running execution alone. Failed retry requeues eligible failed jobs without clearing history.

Project APIs enforce the existing project/project-manager dependencies and reject cross-project campaign IDs. Campaign creation is additionally guarded by `BACKFILL_CAMPAIGN_ENABLED`.

## Tests

Covered:

- selected campaign preserves historical success jobs and links new low-priority jobs;
- pause prevents claims;
- resume allows claims;
- cancel leaves no queued campaign job;
- legacy scope excludes photos with an existing V3 analysis;
- item status follows claim/success/final failure and retry resets failed items.

## Current Production Migration Plan

No production migration or campaign has been run.

Required gates:

1. Freeze configuration changes and take a fresh queue/config snapshot.
2. Verify the PostgreSQL backup and restore path.
3. Apply migration `048` in the approved maintenance window; rollback is the coded 048 downgrade.
4. Restart API and Worker through service-hub.
5. Verify existing unassociated jobs remain queued and claims advance.
6. Create a 30-photo selected canary, not a full campaign.
7. Reconcile analysis, semantic document, embedding and photo statuses after the canary.
8. Only after canary plus stability gates pass, create scoped 100/500 campaigns.

## NOT RUN

- Production migration.
- 30/100/500 canary sequence.
- Four-hour soak.
- Search V3 quality regression.
- Full release.
