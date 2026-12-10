import { useEffect, useState, type ReactNode } from "react";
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
  const [tab, setTab] = useState<"overview" | "ai" | "exif">("overview");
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

  useEffect(() => {
    if (!onPrev && !onNext) return;
    const handleArrowKey = (event: KeyboardEvent) => {
      if (event.key === "ArrowLeft" && onPrev) {
        event.preventDefault();
        onPrev();
      } else if (event.key === "ArrowRight" && onNext) {
        event.preventDefault();
        onNext();
      }
    };
    window.addEventListener("keydown", handleArrowKey);
    return () => window.removeEventListener("keydown", handleArrowKey);
  }, [onNext, onPrev]);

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

          <div className="flex gap-1 border-b border-hairline" role="tablist" aria-label="照片详情分组">
            {([
              ["overview", "概览"],
              ["ai", "AI 分析"],
              ["exif", "文件与 EXIF"],
            ] as const).map(([value, label]) => (
              <button
                key={value}
                type="button"
                role="tab"
                aria-selected={tab === value}
                onClick={() => setTab(value)}
                className={[
                  "min-h-9 border-b-2 px-2.5 text-caption-md font-medium transition-colors",
                  tab === value
                    ? "border-accent text-ink"
                    : "border-transparent text-mute hover:text-ink",
                ].join(" ")}
              >
                {label}
              </button>
            ))}
          </div>

          {tab === "overview" && (
            <>
              {/* Context of where the photo was opened from (e.g. why a search matched it). */}
              {extraSection ? (
                <div className="border-b border-hairline pb-3">{extraSection}</div>
              ) : null}

              <PhotoMetadataSection photo={photo} detail={detail} section="overview" />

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
            </>
          )}

          {tab === "ai" && (
            <>
              <PhotoAiSection aiData={aiData} isLoading={aiLoading} />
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
            </>
          )}

          {tab === "exif" && (
            <PhotoMetadataSection photo={photo} detail={detail} section="exif" />
          )}

          {canDeletePhoto && (
            <div className="pt-2 border-t border-hairline">
              <PhotoDeletePanel
                deleteMessage={deleteMessage}
                deletePhotoMutation={deletePhotoMutation}
                onDeleteRecord={handleDeleteRecord}
              />
            </div>
          )}
        </div>
      </div>
    </div>
  );
}
