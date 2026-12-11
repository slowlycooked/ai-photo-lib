# AI Photo Lib V3.1 Phase 0 Baseline Report

Snapshot date: 2026-12-11, Asia/Shanghai.
Reference commit: `9b9a51fecc988217f5ef16e9903dc82452e78122`.
Source: read-only production queries, service status and logs. No production service was stopped, started or restarted.

## Host And Runtime

| Item | Value |
|---|---|
| Host | Mac mini, `Mac16,11`, Apple M4 Pro |
| CPU | 12 cores: 8 performance, 4 efficiency |
| Memory | 48 GB |
| macOS | 27.2.1 |
| Ollama | 0.40.21 |
| PostgreSQL migration | `047_project_self_persons` (head, healthy) |
| API health | `http://127.0.0.1:8081/health` returned `ok` |

Service-hub managed the following active jobs in `gui/501`: `dev.ai-photo.api`, `dev.ai-photo.worker`, `dev.ai-photo.planner`, `dev.ai-photo.web`, and `dev.ai-photo.mobile-web`. The Worker was running with service-hub and had not been restarted during this task.

Power settings showed system sleep disabled while ChatGPT, screen sharing and powerd held sleep assertions. This is an observation only; no power setting was changed.

Ollama had these models installed: `minicpm-v:4.7-1b`, `qwen3-vl:8b`, `qwen3-embedding:4b`, `qwen3.8:27b`, `qwen3-embedding:0.6b`, and `llava:7b`. At snapshot time it had `qwen3-vl:8b` and `qwen3-embedding:0.6b` loaded on GPU, reporting 13 GB and 3 GB respectively.

Non-secret project AI settings:

| Project | Provider | Vision model | Schema | Prompt | Max tokens |
|---|---|---|---|---|---|
| 3 | `ollama` | `qwen3-vl:8b` | `3.0` | `standard` | 4096 |
| 4 | `ollama` | `qwen3-vl:8b` | `3.0` | `standard` | 4096 |

## Queue Snapshot

| Project | Job type | Status | Count |
|---|---|---|---|
| 3 | `analyze` | failed | 146 |
| 3 | `analyze` | success | 138 |
| 3 | `face_scan` | failed | 7 |
| 3 | `face_scan` | success | 277 |
| 3 | `reanalyze` | failed | 1 |
| 3 | `reanalyze` | queued | 27574 |
| 3 | `reanalyze` | running | 1 |
| 3 | `reanalyze` | success | 19 |
| 4 | `reanalyze` | queued | 32768 |

Aggregate reanalysis work: 60,342 queued, one running, 19 successful, one failed. Including the legacy `analyze` rows, project 3 had 147 failed and 138 successful analysis jobs. Failed-code aggregation showed 147 `retryable_error` and 7 `non_retryable_error`.

## Analysis And Search-Ready State

| Project | Analysis schema | Rows/photos | Notes |
|---|---|---|---|
| 3 | `3.0` | 107 | New V3 source-of-truth analyses |
| 3 | `legacy` | 21045 | Existing pre-V3 analyses |
| 4 | none | 0 | Only queued reanalysis exists |

| Project | Legacy embedding status | Rows | Photos |
|---|---|---|---|
| 3 | failed | 21043 | 21043 |
| 3 | ready | 109 | 109 |

| Project | Semantic documents | Photos | Ready embeddings | Ready photos |
|---|---|---|---|---|
| 3 | 90361 | 21014 | 84412 | 21014 |

Photo status aggregation: project 3 had 19 `ai_indexed`, 27576 `indexed`, and 284 quarantined photos; project 4 had 32768 `indexed` photos. Search-ready state therefore cannot be inferred from AI job success alone.

## Throughput Baseline

The most recent 19 successful reanalysis jobs finished between 08:44:59 and 09:18:51. Their completed-time wall span was 33.87 minutes, giving approximately **33.7 photos/hour**.

The average persisted `model_params.duration_ms` for those 19 successes was 67.36 seconds. Observed logs showed thumbnail-image successes taking roughly 41 to 65 seconds and one video repeatedly spending about 2.5 to 3.2 minutes per attempt before reaching its retry limit.

### Timestamp Metric Warning

`ai_jobs.started_at` is written from Python UTC while `created_at` uses the database session clock. The query then shows an 8-hour apparent wait for recent jobs. For example, a job created at 08:43 local had `started_at` at 01:43 UTC. Therefore `finished_at - started_at` was about 28.86 million ms and must not be interpreted as processing latency or queue wait.

The database-derived span across all started-to-finished timestamps therefore reports only 2.2 photos/hour and is explicitly rejected as a throughput metric. Phase 0 uses the observed completion-time span for the real baseline, and `processing_total_ms` uses a monotonic clock inside the Worker to avoid this mixed-clock problem.

## Reliability Evidence

The Worker log showed one video repeatedly producing a schema-invalid relation followed by `json_truncated`. The same failure occurred on three task attempts, with two VLM requests in each attempt. This confirms the current fixed-token retry does not classify or increase a truncation budget. The affected video did not overwrite an existing analysis.

Other logged jobs completed VLM inference and semantic indexing in the same job slot. This supports the document finding that VLM and embedding work remain coupled.

## Real Benchmark Boundary

The following Phase 0 quality and comparison tests are **NOT RUN** and must not be treated as passed:

- Standard versus Compact prompt comparison.
- Input size comparison.
- Concurrency matrix.
- Search V3 recall/precision/NDCG/MRR regression.
- Four-hour soak test.
- Failure-injection suite.

The local database and production Worker were not modified or paused. The Phase 0 code changes are not active in production until the approved service-hub Worker is explicitly restarted.

## Recommended Next Gate

V3.1.1 should first deploy only the Phase 0 observability and data-protection changes, collect enough `performance_metrics` rows, and validate the failed metrics path. Adaptive truncation retry and Compact comparison should be measured after that baseline exists.
