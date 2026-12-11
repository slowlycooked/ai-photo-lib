import { useState } from "react";
import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { api, type Photo } from "@/api";
import { queryKeys } from "@/api/queryKeys";

interface UsePhotoDetailModalDataOptions {
  photo: Photo;
  onClose: () => void;
  onDeleted?: (photoId: number) => void;
  /** Two-phase rendering: only the visible Inspector tab fetches heavy payloads. */
  loadAi?: boolean;
  loadFaces?: boolean;
}

export function usePhotoDetailModalData({
  photo,
  onClose,
  onDeleted,
  loadAi = true,
  loadFaces = true,
}: UsePhotoDetailModalDataOptions) {
  const [faceMessage, setFaceMessage] = useState<string | null>(null);
  const [deleteMessage, setDeleteMessage] = useState<string | null>(null);
  const projectId = photo.project_id;
  const queryClient = useQueryClient();

  const { data: detail } = useQuery({
    queryKey: queryKeys.projectPhotoDetail(projectId, photo.id),
    queryFn: ({ signal }) => api.projectPhotos.get(projectId, photo.id, signal),
    enabled: projectId != null,
    staleTime: 30_000,
  });

  const { data: aiData, isLoading: aiLoading } = useQuery({
    queryKey: queryKeys.projectPhotoAi(projectId, photo.id),
    queryFn: ({ signal }) => api.projectPhotos.ai(projectId, photo.id, signal),
    enabled: projectId != null && loadAi,
    retry: false,
  });

  const {
    data: facesData,
    isLoading: facesLoading,
    error: facesError,
    refetch: refreshFaces,
  } = useQuery({
    queryKey: queryKeys.projectFaces(projectId, photo.id),
    queryFn: ({ signal }) => api.projectFaces.list(projectId, 1, 50, photo.id, undefined, signal),
    enabled: projectId != null && loadFaces,
    staleTime: 10_000,
  });

  const faceScanMutation = useMutation({
    mutationFn: () => api.projectFaces.scanPhoto(projectId, photo.id),
    onSuccess: (result) => {
      let detail = "";
      if (result.message && result.message !== "Face scan completed") {
        detail = `；${result.message}`;
      } else if (result.review_pending === 0 && result.auto_assigned === 0 && result.faces_detected > 0) {
        detail = "；未产生待审核，可能是后端未重启到最新版本，或缺少 persons/person_face_assignments 表（请执行 alembic upgrade head）";
      }
      setFaceMessage(
        `已扫描 ${result.faces_detected} 张脸，新增待审核 ${result.review_pending} 条，自动归入 ${result.auto_assigned} 条${detail}`,
      );
      queryClient.invalidateQueries({ queryKey: queryKeys.projectFaces(projectId, photo.id) });
      queryClient.invalidateQueries({ queryKey: queryKeys.projectPhotoDetail(projectId, photo.id) });
      queryClient.invalidateQueries({ queryKey: ["project-review-page", projectId] });
      queryClient.invalidateQueries({ queryKey: ["project-people", projectId] });
    },
    onError: (error: Error) => {
      setFaceMessage(error.message);
    },
  });

  const deletePhotoMutation = useMutation({
    mutationFn: (queueOriginal: boolean) =>
      api.projectPhotos.deleteRecord(projectId, photo.id, queueOriginal),
    onSuccess: (result) => {
      setDeleteMessage(
        result.queued_original_for_trash
          ? "已删除库记录和缩略图，原图已写入 NAS 垃圾箱清单"
          : "已删除库记录和缩略图",
      );
      queryClient.invalidateQueries({ queryKey: queryKeys.photosBase(projectId) });
      queryClient.invalidateQueries({ queryKey: queryKeys.timeline(projectId) });
      queryClient.invalidateQueries({ queryKey: queryKeys.tags(projectId) });
      queryClient.invalidateQueries({ queryKey: queryKeys.projectPhotoDetail(projectId, photo.id) });
      queryClient.invalidateQueries({ queryKey: queryKeys.projectPhotoAi(projectId, photo.id) });
      queryClient.invalidateQueries({ queryKey: ["search"] });
      onDeleted?.(photo.id);
      onClose();
    },
    onError: (error: Error) => {
      setDeleteMessage(`删除失败：${error.message}`);
    },
  });

  function handleDeleteRecord(queueOriginal: boolean) {
    const actionText = queueOriginal
      ? "移除这张照片的库记录和缩略图，并把原图写入 NAS 垃圾箱清单（原图不会被直接删除）"
      : "移除这张照片的库记录和缩略图（原图保留）";
    if (!window.confirm(`确认${actionText}吗？`)) {
      return;
    }
    deletePhotoMutation.mutate(queueOriginal);
  }

  return {
    aiData,
    aiLoading,
    deleteMessage,
    deletePhotoMutation,
    detail,
    faceMessage,
    faceScanMutation,
    facesData,
    facesError,
    facesLoading,
    handleDeleteRecord,
    projectId,
    refreshFaces,
  };
}
