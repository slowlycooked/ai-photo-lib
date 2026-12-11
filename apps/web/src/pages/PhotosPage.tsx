import { useCallback, useEffect, useState } from "react";
import { useQuery } from "@tanstack/react-query";
import { ImageOff, Loader2 } from "lucide-react";
import { useSearchParams } from "react-router-dom";
import { TimelineGrid } from "@/components/TimelineGrid";
import { FolderBreadcrumb } from "@/components/FolderBreadcrumb";
import { TimelineRail } from "@/components/TimelineRail";
import { useProjectContext } from "@/contexts/ProjectContext";
import type { FolderScope } from "@/api";
import { api } from "@/api";
import { queryKeys } from "@/api/queryKeys";
import { useFolderBreadcrumb } from "@/hooks/useFolders";
import {
  loadGalleryPreferences,
  saveGalleryPreferences,
  type GalleryMode,
  type GalleryPreferences,
  type GalleryRowHeight,
} from "@/features/photos/galleryPreferences";

export function PhotosPage() {
  const { currentProjectId } = useProjectContext();
  const [searchParams, setSearchParams] = useSearchParams();
  const selectedFolderId = searchParams.get("folder_id") ? Number(searchParams.get("folder_id")) : null;
  const folderScope = (searchParams.get("folder_scope") ?? "subtree") as FolderScope;
  const requestedPhotoId = Number(searchParams.get("photo_id"));
  const targetPhotoId = Number.isInteger(requestedPhotoId) && requestedPhotoId > 0
    ? requestedPhotoId
    : null;

  const locationQuery = useQuery({
    queryKey: queryKeys.projectPhotoLocation(currentProjectId, targetPhotoId),
    queryFn: ({ signal }) => api.projectPhotos.locate(currentProjectId!, targetPhotoId!, 50, signal),
    enabled: currentProjectId != null && targetPhotoId != null,
  });
  const location = locationQuery.data;
  const effectiveFolderId = targetPhotoId != null && location
    ? location.folder_id
    : selectedFolderId;
  const effectiveFolderScope: FolderScope = targetPhotoId != null && location
    ? "direct"
    : folderScope;
  const breadcrumbQuery = useFolderBreadcrumb(currentProjectId, effectiveFolderId);

  const [preferences, setPreferences] = useState<GalleryPreferences>(() =>
    loadGalleryPreferences(currentProjectId),
  );

  // 项目切换时恢复该项目自己的浏览偏好
  useEffect(() => {
    setPreferences(loadGalleryPreferences(currentProjectId));
  }, [currentProjectId]);

  const updatePreferences = useCallback(
    (patch: Partial<GalleryPreferences>) => {
      setPreferences((previous) => {
        const next = { ...previous, ...patch };
        saveGalleryPreferences(currentProjectId, next);
        return next;
      });
    },
    [currentProjectId],
  );

  const handleModeChange = useCallback((mode: GalleryMode) => updatePreferences({ mode }), [updatePreferences]);
  const handleRowHeightChange = useCallback(
    (rowHeight: GalleryRowHeight) => updatePreferences({ rowHeight }),
    [updatePreferences],
  );
  const handleImmersiveChange = useCallback(
    (immersive: boolean) => updatePreferences({ immersive }),
    [updatePreferences],
  );
  const [visibleMonthKey, setVisibleMonthKey] = useState<string | null>(null);
  const [monthFilter, setMonthFilter] = useState<{ key: string; from: string; to: string } | null>(null);

  const handleMonthFilterChange = useCallback(
    (key: string | null, from: string | null, to: string | null) => {
      setMonthFilter(key && from && to ? { key, from, to } : null);
    },
    [],
  );

  const handleSelectFolder = (folderId: number, scope: FolderScope) => {
    setSearchParams({
      folder_id: folderId.toString(),
      folder_scope: scope,
    });
  };

  const handleClearTarget = () => {
    const next = new URLSearchParams();
    if (location?.folder_id != null) {
      next.set("folder_id", String(location.folder_id));
      next.set("folder_scope", "direct");
    }
    setSearchParams(next);
  };

  return (
    <div className="flex h-full min-h-0 w-full">
      {/* 中央照片工作区 */}
      <section className="flex min-w-0 flex-1 flex-col">
        {effectiveFolderId != null && breadcrumbQuery.data?.items?.length ? (
          !preferences.immersive && (
            <div className="px-4 pt-3">
              <FolderBreadcrumb
                items={breadcrumbQuery.data.items}
                onSelectFolder={(folderId) => handleSelectFolder(folderId, "subtree")}
              />
            </div>
          )
        ) : null}

        <TimelineGrid
          projectId={currentProjectId}
          folderId={effectiveFolderId}
          folderScope={effectiveFolderScope}
          initialPage={location?.page}
          targetPhotoId={targetPhotoId}
          targetAvailable={location?.is_browsable}
          targetFolderPath={location?.folder_path}
          onClearTarget={handleClearTarget}
          mode={preferences.mode}
          rowHeight={preferences.rowHeight}
          immersive={preferences.immersive}
          monthKey={monthFilter?.key ?? null}
          monthFrom={monthFilter?.from ?? null}
          monthTo={monthFilter?.to ?? null}
          onMonthFilterChange={handleMonthFilterChange}
          onModeChange={handleModeChange}
          onRowHeightChange={handleRowHeightChange}
          onImmersiveChange={handleImmersiveChange}
          onVisibleMonthChange={setVisibleMonthKey}
        />
      </section>

      {/* 时间轴：>=1600px 常驻 */}
      {!preferences.immersive && (
        <div className="hidden flex-shrink-0 border-l border-hairline 2xl:block">
          <TimelineRail
            projectId={currentProjectId}
            folderId={effectiveFolderId}
            folderScope={effectiveFolderScope}
            activeKey={visibleMonthKey}
            onSelect={(key, from, to) => setMonthFilter({ key, from, to })}
          />
        </div>
      )}

      {/* 深链定位加载态 */}
      {targetPhotoId != null && locationQuery.isLoading && (
        <div className="pointer-events-none fixed inset-x-0 top-16 z-30 flex justify-center">
          <span className="flex items-center gap-2 rounded-md border border-hairline bg-canvas px-3 py-1.5 text-body-sm text-mute shadow-sm">
            <Loader2 className="h-4 w-4 animate-spin motion-reduce:animate-none" />
            正在定位照片在图库中的位置…
          </span>
        </div>
      )}
      {targetPhotoId != null && locationQuery.isError && (
        <div className="pointer-events-none fixed inset-x-0 top-16 z-30 flex justify-center">
          <span className="flex items-center gap-2 rounded-md border border-hairline bg-canvas px-3 py-1.5 text-body-sm text-mute shadow-sm">
            <ImageOff className="h-4 w-4" />
            无法定位这张照片，它可能已从图库中移除
          </span>
        </div>
      )}
    </div>
  );
}
