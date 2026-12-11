# AI Photo Lib UI V2.1 Baseline Audit

Date: 2026-12-11  
Repository: `/Users/martinclaw/Projects/ai-photo-lib`  
Branch: `main`  
HEAD observed at audit start: `a634338 docs(ui): record iteration three progress and e2e coverage`  
HEAD current during execution: `fd0786c docs(reports): record V3.1 phase reports and runbooks`

## Working Tree

The initial working tree contained a separate AI Engine V3.1 / Pipeline workstream. During this V2.1 execution it was committed externally as `7b3dd76`, `d22ace7`, and `fd0786c`. V2.1 did not stage or author those commits:

- Modified API pipeline, AI job, task claim, VLM, worker, and test files.
- New pipeline router/schema/services/migration/tests.
- `apps/web/src/App.tsx`, `apps/web/src/components/AppShell.tsx`, `apps/web/src/api/projectPipeline.ts`, and `apps/web/src/pages/PipelineMonitorPage.*`.
- Local agent/report artifacts under `.openclaw/`, `.taste-skill/`, and `reports/`.

No changes are staged. V2.1 edits will remain outside these files unless an explicit integration is requested.

## Verified Frontend Baseline

- Shared photo rendering is centralized in `apps/web/src/features/photos/PhotoGrid.tsx`, `PhotoTile.tsx`, `PhotoInspector.tsx`, and `PhotoViewer.tsx`.
- Deterministic justified layout is in `apps/web/src/features/photos/justifiedLayout.ts` and `photoGridLayout.ts`; the virtual window is in `useVirtualRows.ts`.
- Search and gallery both consume shared `PhotoGrid`; search wraps tiles in `SearchResultInspector` when needed.
- Project switching cancels active queries and removes every query except the global `projects` cache in `apps/web/src/contexts/ProjectContext.tsx`.
- Photo/search/people queries accept React Query abort signals through `apps/web/src/api/client.ts`.
- `TimelineGrid` de-duplicates loaded photo pages by photo id, exposes loaded versus total counts, and preserves photo-anchor scroll when Inspector changes the gallery width.
- Light/Dark/System theming is implemented in `apps/web/src/contexts/ThemeContext.tsx`.
- Existing design-system primitives are Button, IconButton, SegmentedControl, StatusBadge, EmptyState, Skeleton, StatStrip, PageHeader, and Drawer.

## Identified Gaps

1. **Offset bookkeeping recomputes fully on page append.** `useVirtualRows.computeOffsets` rebuilds all offsets whenever a new `heights` array arrives.
2. **Layout callbacks are recreated for every visible tile.** PhotoGrid creates new tile callback closures during each render, reducing the value of tile memoization.
3. **Viewer preload is missing.** Adjacent preview prefetch should be bounded and low priority; the current component does not prefetch.
4. **Inspector loads all detail queries eagerly.** AI and face payloads should be deferred until their tabs are opened while overview detail can still load immediately.
5. **Performance benchmark and scripts are absent.** V2.1 requires repeatable scripts for benchmark, visual, and real-API tests; real-service runs must be separately marked blocked if unavailable.
6. **Design-system primitives are incomplete.** FormField, SaveBar, ConnectionTest, DataTable, and Dialog are still missing.
7. **Tag API has no pagination/search/sort contract.** `/projects/{project_id}/tags` currently returns a fixed top-100 result for six categories.
8. **Faces API lacks quality and similarity filters.** The list endpoint supports photo/status only; `face_quality_score` and `similarity_score` require a contract decision because confidence and identity score are distinct.
9. **Multi-size thumbnails are not implemented.** Existing image endpoints need compatibility-preserving size negotiation and on-demand derivative generation.

## Backend/API Status

- G-03 person photos endpoint is already implemented and covered by the committed V2.0 work; frontend calls it through `projectPeopleApi.personPhotos`.
- Existing tag state is precomputed and stale-safe, but schema and service are full-list, not paginated.
- Face quality score exists on `FaceDetectionResponse`; similarity score is present on assignment-related response models. The face list query currently exposes neither as a filter.
- Thumbnail generation and project photo asset service exist, but no public size-tier API contract is exposed.

## Test/Environment Baseline

- Web package: React 18.3, Vite 5.2, TypeScript 5.4, React Query 5.40, React Router 7.15, Vitest 2.1, Playwright 1.66.
- Known passing V2.0 baseline: typecheck, 297 Vitest cases across 46 files, production build, 9 E2E cases, 24 focused People API tests.
- These numbers must be re-run after V2.1 changes; they are not treated as current proof.
- Production runtime remains service-hub-managed LaunchAgents; this audit performs no service restart or NAS write.

## First V2.1 Scope

- Phase 0 audit (this report).
- Phase 1 frontend performance/stability slice: incremental virtual offsets, stable tile callbacks, bounded Viewer preload, and Inspector two-phase loading.
- Phase 1 repeatable mock performance instrumentation scaffold.
- Phase 2 missing design-system primitives with focused unit tests.
- Phase 3 API gap contracts will be implemented only against the existing schema and without migrations.

Real-service performance, Real API E2E, visual screenshots, and AI-pipeline joint validation remain `BLOCKED` until Martin authorizes the required runtime access. They will not be reported as passing from mock evidence.
