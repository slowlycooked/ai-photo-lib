import { useEffect, useState } from "react";
import type { ReactNode } from "react";
import type { Photo } from "@/api";
import { usePhotoDetailModalData } from "@/hooks/usePhotoDetailModalData";
import { PhotoAiSection } from "@/components/photo-card/PhotoAiSection";
import { PhotoDeletePanel } from "@/components/photo-card/PhotoDeletePanel";
import { PhotoDetailHeader } from "@/components/photo-card/PhotoDetailHeader";
import { PhotoFacesSection } from "@/components/photo-card/PhotoFacesSection";
import { PhotoMetadataSection } from "@/components/photo-card/PhotoMetadataSection";
import { useAuth } from "@/contexts/AuthContext";
import { canManageProjects } from "@/lib/permissions";

interface PhotoInspectorProps {
  photo: Photo;
  onClose: () => void;
  /** 附加只读信息块（例如搜索匹配依据） */
  extraSection?: ReactNode;
  onDeleted?: (photoId: number) => void;
  onPrev?: () => void;
  onNext?: () => void;
  hasPrev?: boolean;
  hasNext?: boolean;
}

type InspectorTab = "overview" | "ai" | "exif";

/**
 * 非模态照片详情：与画廊并排、各自滚动、无全局遮罩。
 * 单击照片即可打开，继续点击其他照片会切换内容。
 */
export function PhotoInspector({
  photo,
  onClose,
  extraSection,
  onDeleted,
  onPrev,
  onNext,
  hasPrev,
  hasNext,
}: PhotoInspectorProps) {
  const auth = useAuth();
  const canDeletePhoto = canManageProjects(auth.session);
  const isVideo = photo.mime_type?.startsWith("video/") ?? false;
  const [tab, setTab] = useState<InspectorTab>("overview");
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
  } = usePhotoDetailModalData({
    photo,
    onClose,
    onDeleted,
    loadAi: tab === "ai",
    loadFaces: tab === "ai" && !isVideo,
  });

  useEffect(() => {
    setTab("overview");
  }, [photo.id]);

  // Esc 关闭最上层：输入控件聚焦时不误触
  useEffect(() => {
    const handleKeyDown = (event: KeyboardEvent) => {
      if (event.key !== "Escape") return;
      const target = event.target as HTMLElement | null;
      if (target?.closest("input, textarea, select")) return;
      onClose();
    };
    window.addEventListener("keydown", handleKeyDown);
    return () => window.removeEventListener("keydown", handleKeyDown);
  }, [onClose]);

  return (
    <aside
      aria-label="照片详情"
      className="min-h-0 flex-shrink-0 overflow-y-auto border-l border-hairline bg-canvas"
      style={{ width: "clamp(360px, 26vw, 420px)" }}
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
        <h2 className="truncate text-heading-md font-semibold text-ink">{photo.file_name}</h2>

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
                tab === value ? "border-accent text-ink" : "border-transparent text-mute hover:text-ink",
              ].join(" ")}
            >
              {label}
            </button>
          ))}
        </div>

        {tab === "overview" && (
          <>
            {extraSection ? (
              <div className="border-b border-hairline pb-3">{extraSection}</div>
            ) : null}
            <PhotoMetadataSection photo={photo} detail={detail} section="overview" />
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
        {tab === "exif" && <PhotoMetadataSection photo={photo} detail={detail} section="exif" />}

        {canDeletePhoto && (
          <div className="border-t border-hairline pt-2">
            <PhotoDeletePanel
              deleteMessage={deleteMessage}
              deletePhotoMutation={deletePhotoMutation}
              onDeleteRecord={handleDeleteRecord}
            />
          </div>
        )}
      </div>
    </aside>
  );
}
