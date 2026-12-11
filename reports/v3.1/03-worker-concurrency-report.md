# V3.1.2 Worker Scheduling Implementation Report

Date: 2026-12-11

## Implemented

### Claim generation and heartbeat

`ai_jobs.claim_generation` increments on every atomic claim. Before persisting V3 output, the execution rechecks `job_id`, `status=running`, `locked_by` and `claim_generation`. A stale execution returns without modifying the job row or analysis.

`JobHeartbeat` uses an independent SQLAlchemy session and commits every renewal. It rechecks worker identity and generation, so it cannot extend a lease that has been recovered or claimed elsewhere. The interval defaults to 30 seconds.

### Fair queue

AI jobs now order by priority, then each project's oldest queued timestamp, then age. Defaults are 50. New analysis is 80, explicit reanalysis is 60, semantic-index work is 40, and campaign backfill is 20. Equal-priority jobs from two projects alternate instead of allowing a 27k-job project to monopolize the queue.

### Maintenance separation

`MAINTENANCE_SCHEDULER_V2_ENABLED=true` moves debug refresh, lease recovery, face rematch, quarantine, library scan and preview cleanup into a dedicated daemon thread with its own database session. The default remains false, preserving the current worker path until runtime validation.

### Backpressure

The vision loop counts queued and running `semantic_index` jobs. At 1000 it stops claiming priority 20 backfill jobs; at 300 it resumes. User-facing and normal priority jobs continue.

## Tests

Covered:

- equal-priority project round robin;
- backpressure skipping low-priority jobs;
- generation increment on claim;
- heartbeat renewal only for the exact execution;
- stale claim generation cannot persist output;
- compile check for the worker entry point.

## Concurrency Benchmark

The required joint Worker/Ollama matrix is **NOT RUN**:

`C01=1/1`, `C02=2/1`, `C03=2/2`, `C04=4/2`, `C05=4/4`, `C06=8/4`, `C07=8/8`.

No recommended production concurrency above the Phase 0 observed single-slot configuration is approved. Ollama currently had `qwen3-vl:8b` loaded at 13 GB and the 0.6B embedding model at 3 GB; increasing parallelism without a memory/throughput test would be unsafe.

## Rollback

Set `MAINTENANCE_SCHEDULER_V2_ENABLED=false` to restore maintenance inside the claim loop. Claim generation columns are additive and harmless. Set `REVISION_FENCING_ENABLED=false` to disable pre-write fencing while retaining the generation audit value.
