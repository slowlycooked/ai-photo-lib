# UI V2.1 API Gap Report

## G-01 Tag Pagination

Implemented a compatibility-preserving paged route:

`GET /projects/{project_id}/tags/page`

Parameters: `category`, `page`, `page_size` (1–200), `q`, and `sort=count_desc|tag_asc`. The legacy aggregate `/tags` contract is unchanged. Stale/never-built refresh behavior remains the same. Reads use the existing precomputed `project_tag_counts` table.

## G-02B Face Review Filters

Extended both existing read contracts without changing defaults:

- `GET /projects/{project_id}/faces` supports `min_quality`, `max_quality`, and `min_similarity`.
- `GET /projects/{project_id}/people/review` supports the same filters for the actual review workbench.

Quality is explicitly `face_detections.face_quality_score`; similarity is explicitly `PersonFaceAssignment.similarity_score`. Detection confidence is not reused as identity similarity. Similarity exists checks use non-rejected assignments without row multiplication.

The review page exposes numeric minimum quality, maximum quality, and minimum similarity controls. Zero or blank controls are omitted from the request.

## G-03 Person Photos

The committed V2.0 endpoint remains in place and the focused People API regression passed with this round's changes.

## G-06 Thumbnail Size Tiers

`GET /projects/{project_id}/photos/{photo_id}/thumbnail` now supports optional `size=160|320|640|1280`.

- Omitting `size` preserves the original response exactly.
- Smaller tiers are derived on demand only from the existing thumbnail.
- Derived files remain under the existing project thumbnail root on NAS.
- Cache keys include photo id, logical photo version, base thumbnail mtime, and requested size.
- Requests at or above the base long edge return the base image and never upscale.
- No migration, storage relocation, bulk generation, or full-library rewrite was performed.

## Regression

Focused backend suite: **73 passed**.

Deployment note: frontend tier requests require the updated API process to be restarted through the approved service-hub operation. No service action was taken in this round.
