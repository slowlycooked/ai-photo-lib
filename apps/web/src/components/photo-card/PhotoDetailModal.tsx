import { useEffect, type ReactNode } from "react";
import type { Photo } from "@/api";
import { useAuth } from "@/contexts/AuthContext";
import { usePhotoDetailModalData } from "@/hooks/usePhotoDetailModalData";
import { PhotoAiSection } from "./PhotoAiSection";
import { PhotoDeletePanel } from "./PhotoDeletePanel";
import { PhotoDetailHeader } from "./PhotoDetailHeader";
import { PhotoFacesSection } from "./PhotoFacesSection";
import { PhotoMetadataSection } from "./PhotoMetadataSection";
import { canManageProjects } from "@/lib/permissions";

interface PhotoDetailModalProps {
  photo: Photo;
  onClose: () => void;
  onDeleted?: (photoId: number) => void;
  /** Extra read-only block under the AI analysis, e.g. why a search matched. */
  extraSection?: ReactNode;
  onPrev?: () => void;
  onNext?: () => void;
  hasPrev?: boolean;
  hasNext?: boolean;
}

export function PhotoDetailModal({
  photo,
  onClose,
  onDeleted,
  extraSection,
  onPrev,
  onNext,
  hasPrev,
  hasNext,
}: PhotoDetailModalProps) {
  const auth = useAuth();
  const canDeletePhoto = canManageProjects(auth.session);
  const isVideo = photo.mime_type?.startsWith("video/") ?? false;
  const {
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
  } = usePhotoDetailModalData({ photo, onClose, onDeleted });

  useEffect(() => {
    const scrollY = window.scrollY;
    const previousOverflow = document.body.style.overflow;
    const previouslyFocused = document.activeElement;

    document.body.style.overflow = "hidden";

    function handleKeyDown(event: KeyboardEvent) {
      if (event.key === "Escape") onClose();
    }

    window.addEventListener("keydown", handleKeyDown);
    return () => {
      window.removeEventListener("keydown", handleKeyDown);
      document.body.style.overflow = previousOverflow;
      window.scrollTo({ top: scrollY, left: 0, behavior: "auto" });
      if (previouslyFocused instanceof HTMLElement) {
        previouslyFocused.focus({ preventScroll: true });
      }
    };
  }, [onClose]);

  return (
    <div
      className="fixed inset-0 z-50 flex justify-end bg-black/70"
      onClick={onClose}
    >
      <div
        className="h-full w-full max-w-[380px] overflow-y-auto border-l border-hairline bg-canvas"
        onClick={(e) => e.stopPropagation()}
      >
        <PhotoDetailHeader
          photo={photo}
          onClose={onClose}
          onPrev={onPrev}
          onNext={onNext}
          hasPrev={hasPrev}
          hasNext={hasNext}
        />

        <div className="space-y-3 p-4">
          <h2 className="text-heading-md font-semibold text-ink truncate">{photo.file_name}</h2>

          {/* Context of where the photo was opened from (e.g. why a search
              matched it) comes first, before the generic metadata. */}
          {extraSection ? (
            <div className="border-b border-hairline pb-3">{extraSection}</div>
          ) : null}
 
          <PhotoMetadataSection photo={photo} detail={detail} />

          <div className="flex items-center gap-2 pt-1">
            <span
              className={[
                "px-3 py-1 rounded-full text-caption-md font-semibold",
                photo.status === "ai_indexed"
                  ? "bg-accent-tint text-accent"
                  : photo.status === "indexed"
                    ? "bg-success/10 text-success"
                    : photo.status === "pending"
                      ? "bg-secondary-bg text-mute"
                      : "bg-warning/10 text-warning",
              ].join(" ")}
            >
              {photo.status === "ai_indexed"
                ? "AI 已分析"
                : photo.status === "indexed"
                  ? "已索引"
                  : photo.status === "pending"
                    ? "待分析"
                    : photo.status}
            </span>
          </div>

          <PhotoAiSection aiData={aiData} isLoading={aiLoading} />


          <div className="pt-2 border-t border-hairline">
            {canDeletePhoto && (
              <PhotoDeletePanel
                deleteMessage={deleteMessage}
                deletePhotoMutation={deletePhotoMutation}
                onDeleteRecord={handleDeleteRecord}
              />
            )}
            {!isVideo && (
              <PhotoFacesSection
                projectId={projectId}
                photoId={photo.id}
                facesData={facesData}
                facesLoading={facesLoading}
                facesError={facesError}
                faceMessage={faceMessage}
                faceScanMutation={faceScanMutation}
                refreshFaces={refreshFaces}
              />
            )}
          </div>
        </div>
      </div>
    </div>
  );
}
