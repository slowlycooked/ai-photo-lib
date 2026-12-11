import { ApiError, BASE, request, qs } from "./client";
import type {
  AIAnalysis,
  FolderScope,
  PhotoBatchDeleteRequest,
  PhotoBatchDeleteResponse,
  PhotoDeleteResponse,
  PhotoDetail,
  PhotoListResponse,
  PhotoLocationResponse,
  TimelineResponse,
} from "./types";

export const projectPhotosApi = {
  list: (
    projectId: number,
    page = 1,
    pageSize = 50,
    dateFrom?: string | null,
    dateTo?: string | null,
    folderId?: number | null,
    folderScope: FolderScope = "subtree",
    pagination: "offset" | "cursor" = "offset",
    cursor?: string | null,
    signal?: AbortSignal,
  ) =>
    request<PhotoListResponse>(
      `/projects/${projectId}/photos${qs({
        page,
        page_size: pageSize,
        date_from: dateFrom,
        date_to: dateTo,
        folder_id: folderId,
        folder_scope: folderScope,
        pagination,
        cursor,
      })}`,
      { signal },
    ),

  timeline: (
    projectId: number,
    folderId?: number | null,
    folderScope: FolderScope = "subtree",
    signal?: AbortSignal,
  ) =>
    request<TimelineResponse>(
      `/projects/${projectId}/photos/timeline${qs({
        folder_id: folderId,
        folder_scope: folderScope,
      })}`,
      { signal },
    ),

  get: (projectId: number, photoId: number, signal?: AbortSignal) =>
    request<PhotoDetail>(`/projects/${projectId}/photos/${photoId}`, { signal }),

  locate: (projectId: number, photoId: number, pageSize = 50, signal?: AbortSignal) =>
    request<PhotoLocationResponse>(
      `/projects/${projectId}/photos/${photoId}/location${qs({ page_size: pageSize })}`,
      { signal },
    ),

  ai: (projectId: number, photoId: number, signal?: AbortSignal) =>
    request<AIAnalysis>(`/projects/${projectId}/photos/${photoId}/ai`, { signal }),

  thumbnailUrl: (
    projectId: number,
    photoId: number,
    updatedAt?: string | null,
    size?: 160 | 320 | 640 | 1280,
  ) => {
    const base = `${BASE}/projects/${projectId}/photos/${photoId}/thumbnail`;
    const query = qs({
      size,
      v: updatedAt ? Date.parse(updatedAt) : undefined,
    });
    return query ? `${base}${query}` : base;
  },

  originalUrl: (projectId: number, photoId: number) =>
    `${BASE}/projects/${projectId}/photos/${photoId}/original`,

  previewUrl: (projectId: number, photoId: number) =>
    `${BASE}/projects/${projectId}/photos/${photoId}/preview`,

  deleteRecord: async (
    projectId: number,
    photoId: number,
    deleteOriginal = false,
  ) => {
    const query = qs({ delete_original: deleteOriginal || undefined });
    try {
      return await request<PhotoDeleteResponse>(
        `/projects/${projectId}/photos/${photoId}${query}`,
        { method: "DELETE" },
      );
    } catch (error) {
      if (error instanceof ApiError && error.status === 405) {
        return request<PhotoDeleteResponse>(
          `/projects/${projectId}/photos/${photoId}/delete${query}`,
          { method: "POST" },
        );
      }
      throw error;
    }
  },

  batchDeleteRecords: (projectId: number, body: PhotoBatchDeleteRequest) =>
    request<PhotoBatchDeleteResponse>(`/projects/${projectId}/photos/batch-delete`, {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify(body),
    }),
};
