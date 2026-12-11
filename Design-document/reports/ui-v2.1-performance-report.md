# UI V2.1 Performance Report

## Status

**Real-service benchmark: BLOCKED — NOT RUN.** The repeatable harness is implemented, but a comparable run requires Martin to supply an authorized browser storage state, target project id, expected search query, and output directory. No result was fabricated.

## Harness

- Command: `npm run test:performance`
- Source: `apps/web/scripts/performance-benchmark.mjs`
- Environment inputs: `PERF_BASE_URL`, `PERF_PROJECT_ID`, `PERF_RUNS`, `PERF_AUTH_STORAGE_STATE`, `PERF_QUERY`, `PERF_OUTPUT_DIR`
- Scenarios: PERF-01 cold gallery, PERF-02 hot gallery, PERF-03 scroll, PERF-05 Inspector, PERF-06 Viewer navigation, PERF-07 search, PERF-08 people workspace.
- Output: duration P50/P95/max, LCP, long tasks over 50 ms, photo DOM count, and API request count.

The CLI guard was smoke-tested by running without `PERF_PROJECT_ID`; it exited with code 2 before opening the browser. This validates command wiring only and is not a benchmark result.

## Required Acceptance

- Do not compare runs across different commit, project size, cache state, hardware, browser, auth state, or AI pipeline load.
- Record at least three runs and preserve the generated JSON under `reports/ui-v2.1/` as local evidence.
- A 30-minute leak run and Pipeline high-load comparison remain separate follow-ups.

Development Complete for the harness: **PASS**.  
Production performance verification: **BLOCKED**.
