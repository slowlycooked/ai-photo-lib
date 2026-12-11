# V3.1.5 Soak Test Report

Date: 2026-12-11

## Status

**NOT RUN.**

The required four-hour minimum stability run was not executed because production service restart and benchmark execution require Martin's explicit authorization.

Required evidence before PASS:

- at least four hours of continuous V3.1 feature-flagged execution;
- hourly analysis and search-ready throughput;
- success/failure/retry counts and error classification;
- P50/P95/P99 request and processing latency;
- Ollama model load count and resident memory;
- Worker RSS, DB pool errors, lease recoveries and index backlog;
- Mac sleep/wake recovery evidence;
- no stale revision overwrite and no index-task loss.
