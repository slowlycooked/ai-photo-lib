# Design-document Index

Design-document stores architecture and domain materials, not runbook procedures.

## Active References

1. Architecture targets and layering:
   - [architect-design.md](architect-design.md)
2. Convergence roadmap and phased implementation:
   - [convergence-roadmap.md](convergence-roadmap.md)
3. People/Face domain design and progress:
   - [faceDetectionDesgin.md](faceDetectionDesgin.md)
4. Full agent handoff snapshot:
   - [agent-handoff.md](agent-handoff.md)
5. Library scan pipeline (current implementation, scan/reindex):
   - [scan-pipeline.md](scan-pipeline.md)
6. Incremental library scan design (directory-fingerprint pruning, full-scan triggers; implemented on `feat/scan-dir-fingerprints`):
   - [incremental-scan-design.md](incremental-scan-design.md)
7. Photo Understanding Engine V3 and multi-facet semantic index (branch `feat/photo-understanding-v3`, Alembic 046, committed on the branch, not merged / not deployed):
   - [photo-understanding-v3.md](photo-understanding-v3.md)
8. PC AI model page and desktop search page, first batch of the 2026-12-10 requirement (read-only model snapshot, legacy settings links, V3-ready result groups and condition explanation; commits `33c4634` and `779a066`, merged to `main` on 2026-12-10, not deployed):
   - [pc-ai-models-and-search-p0.md](pc-ai-models-and-search-p0.md)
9. V2.0 UI/UX development plan for the 2026-12-10 PRD (task cards for GLM 5.3 Flash; plan only, not implemented):
   - [ui-v2-development-plan.md](ui-v2-development-plan.md)

## Historical References

1. Historical UI token draft (not current architecture baseline):
   - [DESIGN.md](DESIGN.md)
2. Early scaffold prompt draft (historical implementation prompt):
   - [coding-guide.md](coding-guide.md)

## Boundary

- README is the project entry: current capabilities, run/deploy path, known boundaries.
- Design-document is architecture/domain knowledge.
- Runbook is migration/backfill/troubleshooting/release procedures.
