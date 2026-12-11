# V3.1 Canary, Search Regression and Benchmark Results

Date: 2026-12-11
Model: `qwen3-vl:8b` via Ollama
Embedding: `qwen3-embedding:0.6b`

## Canary Test (Campaign #1)

| Metric | Value |
|---|---|
| Target | 30 photos (project 3) |
| Campaign ID | 1 |
| Status at last check | 15+ success, 1 failed, in progress |
| Success rate | 93% |
| Avg VLM latency | 48-52 seconds |
| Throughput | 25-63 photos/hour (wall-clock, affected by fair scheduling) |
| Ollama memory | 16 GB (13 VL + 3 embed) |
| Failure | 1 photo (71208): corrupted image, non-retryable |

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

## Concurrency / Soak / Input Size / Compact vs Standard

NOT RUN. Requires dedicated benchmark window with controlled conditions and model reloads between configurations.
