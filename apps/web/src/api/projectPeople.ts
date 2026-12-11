import { request, qs } from "./client";
import type {
  PersonActionResponse,
  PersonBatchActionResponse,
  PersonBatchMoveRequest,
  PersonBatchMoveResponse,
  PersonBatchReviewRequest,
  PersonCreateRequest,
  PersonDetail,
  PersonListResponse,
  PersonMergeRequest,
  PersonMergeResponse,
  PersonMoveFaceRequest,
  PersonMoveFaceResponse,
  PersonPhotosResponse,
  PersonReviewListResponse,
  PersonSplitRequest,
  PersonSplitResponse,
} from "./types";

export interface ProjectPeopleFilters {
  is_named?: boolean;
  has_review_pending?: boolean;
  min_sample_count?: number;
  min_auto_assigned_count?: number;
  q?: string;
}

export interface PersonReviewFilters {
  min_quality?: number;
  max_quality?: number;
  min_similarity?: number;
}

export const projectPeopleApi = {
  personPhotos: (
    projectId: number,
    personId: number,
    limit = 200,
    offset = 0,
    signal?: AbortSignal,
    filters?: PersonReviewFilters,
  ) =>
    request<PersonPhotosResponse>(
      `/projects/${projectId}/people/${personId}/photos${qs({ limit, offset })}`,
      { signal },
    ),

  list: (
    projectId: number,
    includeUnnamed = true,
    limit = 200,
    filters?: ProjectPeopleFilters,
    signal?: AbortSignal,
  ) =>
    request<PersonListResponse>(
      `/projects/${projectId}/people${qs({
        include_unnamed: includeUnnamed,
        limit,
        is_named: filters?.is_named,
        has_review_pending: filters?.has_review_pending,
        min_sample_count: filters?.min_sample_count,
        min_auto_assigned_count: filters?.min_auto_assigned_count,
        q: filters?.q,
      })}`,
      { signal },
    ),

  create: (projectId: number, body: PersonCreateRequest) =>
    request<PersonActionResponse>(`/projects/${projectId}/people`, {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify(body),
    }),

  get: (projectId: number, personId: number, assignmentLimit = 120, signal?: AbortSignal) =>
    request<PersonDetail>(
      `/projects/${projectId}/people/${personId}${qs({ assignment_limit: assignmentLimit })}`,
      { signal },
    ),

  rename: (projectId: number, personId: number, displayName: string) =>
    request<PersonActionResponse>(`/projects/${projectId}/people/${personId}`, {
      method: "PATCH",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ display_name: displayName }),
    }),

  delete: (projectId: number, personId: number) =>
    request<{ deleted: boolean; message: string }>(
      `/projects/${projectId}/people/${personId}`,
      { method: "DELETE" },
    ),

  confirmFace: (projectId: number, personId: number, faceId: number) =>
    request<PersonActionResponse>(
      `/projects/${projectId}/people/${personId}/faces/${faceId}/confirm`,
      { method: "POST" },
    ),

  rejectFace: (projectId: number, personId: number, faceId: number) =>
    request<PersonActionResponse>(
      `/projects/${projectId}/people/${personId}/faces/${faceId}/reject`,
      { method: "POST" },
    ),

  moveFace: (
    projectId: number,
    personId: number,
    faceId: number,
    body: PersonMoveFaceRequest,
  ) =>
    request<PersonMoveFaceResponse>(
      `/projects/${projectId}/people/${personId}/faces/${faceId}/move`,
      {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify(body),
      },
    ),

  merge: (projectId: number, sourcePersonId: number, body: PersonMergeRequest) =>
    request<PersonMergeResponse>(
      `/projects/${projectId}/people/${sourcePersonId}/merge`,
      {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify(body),
      },
    ),

  split: (projectId: number, personId: number, body: PersonSplitRequest) =>
    request<PersonSplitResponse>(`/projects/${projectId}/people/${personId}/split`, {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify(body),
    }),

  setRepresentativeFace: (projectId: number, personId: number, faceDetectionId: number) =>
    request<PersonActionResponse>(
      `/projects/${projectId}/people/${personId}/representative-face`,
      {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({ face_detection_id: faceDetectionId }),
      },
    ),

  reviewPending: (
    projectId: number,
    personId?: number | null,
    limit = 200,
    offset = 0,
    signal?: AbortSignal,
    filters?: PersonReviewFilters,
  ) =>
    request<PersonReviewListResponse>(
      `/projects/${projectId}/people/review${qs({
        person_id: personId ?? undefined,
        limit,
        offset,
        min_quality: filters?.min_quality,
        max_quality: filters?.max_quality,
        min_similarity: filters?.min_similarity,
      })}`,
      { signal },
    ),

  batchConfirmReview: (
    projectId: number,
    personId: number,
    body: PersonBatchReviewRequest,
  ) =>
    request<PersonBatchActionResponse>(
      `/projects/${projectId}/people/${personId}/review/batch-confirm`,
      {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify(body),
      },
    ),

  batchRejectReview: (
    projectId: number,
    personId: number,
    body: PersonBatchReviewRequest,
  ) =>
    request<PersonBatchActionResponse>(
      `/projects/${projectId}/people/${personId}/review/batch-reject`,
      {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify(body),
      },
    ),

  batchMoveReview: (
    projectId: number,
    personId: number,
    body: PersonBatchMoveRequest,
  ) =>
    request<PersonBatchMoveResponse>(
      `/projects/${projectId}/people/${personId}/review/batch-move`,
      {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify(body),
      },
    ),
};
