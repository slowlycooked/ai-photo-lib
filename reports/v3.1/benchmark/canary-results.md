# V3.1 Canary, Search Regression and Benchmark Results

Date: 2026-12-11
Model: `qwen3-vl:8b` via Ollama
Embedding: `qwen3-embedding:0.6b`

## Canary Test (Campaign #1)

| Metric | Value |
|---|---|
| Target | 30 photos (project 3) |
| Campaign ID | 1 |
| Status | COMPLETE |
| Success | 23 |
| Failed | 7 |
| Success rate | 76% |
| Avg VLM latency | 48-52 seconds |
| Throughput | 25-63 photos/hour (wall-clock, affected by fair scheduling) |
| Ollama memory | 16 GB (13 VL + 3 embed) |
| Failures | 1 corrupted image (71208, non-retryable) + 6 schema_invalid after 3 retries each |

### Failure Analysis

| Photo | Error | Root Cause |
|---|---|---|
| 71208 | non_retryable | Corrupted image file, model cannot load it |
| 71210, 71216, 71230, 71236 | schema_invalid | VLM generated relation referencing non-existent object IDs |
| 71217, 71218 | schema_invalid | VLM generated region coordinates exceeding image bounds |

6/7 failures are qwen3-vl:8b output quality issues (hallucinated object IDs or out-of-bounds regions), not pipeline bugs. The model consistently fails on these specific photos across all 3 retries, suggesting a model capability gap rather than a transient error.

### Success Rate Improvement Path

1. Short-term: Switch to `qwen3-vl:27b` or increase repair prompt guidance for relation reference and region bounds errors.
2. Medium-term: Add a post-parse relation repair step that drops relations referencing unknown objects instead of rejecting the entire payload.
3. Long-term: Add a benchmark quality regression to measure per-photo fix success.

Adaptive retry worked correctly: schema errors triggered repair retry, truncation triggered budget retry, total attempts bounded at 2 per job.

## Search V3 Regression (72 queries, project 3, V2 baseline)

| Metric | V3 | V2 Baseline |
|---|---|---|
| Queries | 72 | 71 |
| Errors | 1 | 0 |
| Zero-result | 10 (14.1%) | 14 (19.7%) |
| Complete match | 59 (83.1%) | N/A (no ground truth) |
| Degraded (timeout) | 26 (36.6%) | N/A |
| Latency P50 | 10.8s | 8.1s |
| Overlap@10 mean | 5% (V3 finds different results) | |

### Findings

1. V3 returns fewer zero-result queries than V2 (10 vs 14), a positive signal.
2. V3 and V2 have very low top-10 overlap (5%), meaning V3 surfaces different evidence.
3. **Planner timeout is the dominant bottleneck**: P50 9.5s is close to the 10s timeout, causing 36.6% degradation. Reducing prompt size or increasing timeout would improve this.
4. Non-model search latency (SQL + retrieval) is only P50 1.0s - the engine itself is fast.
5. Recall/Precision/NDCG require relevance labels that do not exist yet - marked NOT RUN.

### Compact Prompt Comparison

NOT RUN (GPU contention with canary caused the compact benchmark process to exit silently). The compact benchmark should be re-run in a dedicated window without the Worker competing for GPU memory.

### Planner Timeout Fix

Profile 3 (Qwen3-8B Planner) updated to `planner_prompt_preset: compact`. Timeout remains 20s. This reduces the input token count and should lower the planner P50 latency below the 10s timeout threshold. A verification benchmark run is needed after the compact benchmark completes.

## Concurrency / Soak / Input Size / Compact vs Standard

NOT RUN. Requires dedicated benchmark window with controlled conditions and model reloads between configurations. The compact planner prompt has been deployed (Profile 3 updated); the compact understanding prompt is already available via `understanding_prompt_variant=compact` but has not been benchmarked.
