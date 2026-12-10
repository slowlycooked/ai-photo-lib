import { lazy, Suspense, useCallback, useEffect, useMemo, useState } from "react";
import { useMutation, useQueryClient } from "@tanstack/react-query";
import { FolderSearch, Grid3X3, ImageOff, LayoutGrid, Loader2, LocateFixed } from "lucide-react";
import { usePhotos } from "@/hooks/usePhotos";
import { useInfiniteScrollSentinel } from "@/hooks/useInfiniteScrollSentinel";
import { MasonryGrid, type MasonryDensity } from "./MasonryGrid";
import { PhotoCard } from "./PhotoCard";
import { TimelineRail } from "./TimelineRail";
import { api } from "@/api";
import { queryKeys } from "@/api/queryKeys";
import type { Photo, FolderScope } from "@/api";
import { useAuth } from "@/contexts/AuthContext";
import { canManageProjects } from "@/lib/permissions";

const PhotoDetailModal = lazy(() =>
  import("./photo-card/PhotoDetailModal").then((module) => ({
    default: module.PhotoDetailModal,
  })),
);

interface TimelineGridProps {
  projectId?: number | null;
  folderId?: number | null;
  folderScope?: FolderScope;
  initialPage?: number;
  targetPhotoId?: number | null;
  targetAvailable?: boolean;
  targetFolderPath?: string | null;
  onClearTarget?: () => void;
}

const getPhotoHeight = (photo: Photo) => photo.width && photo.height ? photo.height / photo.width : 3 / 4;

function formatGroupLabel(key: string): string {
  if (key === "unknown") return "未知日期";
  const [year, month] = key.split("-");
  const d = new Date(Number(year), Number(month) - 1);
  return d.toLocaleDateString("zh-CN", { year: "numeric", month: "long" });
}

function groupPhotosByMonth(photos: Photo[]): Map<string, Photo[]> {
  const groups = new Map<string, Photo[]>();
  for (const photo of photos) {
    const raw = photo.taken_at ?? photo.created_at;
    let key = "unknown";
    if (raw) {
      const d = new Date(raw);
      if (!isNaN(d.getTime())) {
        key = `${d.getFullYear()}-${String(d.getMonth() + 1).padStart(2, "0")}`;
      }
    }
    const bucket = groups.get(key) ?? [];
    bucket.push(photo);
    groups.set(key, bucket);
  }
  return new Map(
    [...groups.entries()].sort(([a], [b]) => {
      if (a === "unknown") return 1;
      if (b === "unknown") return -1;
      return b.localeCompare(a);
    })
  );
}

export function TimelineGrid({
  projectId,
  folderId,
  folderScope = "subtree",
  initialPage,
  targetPhotoId,
  targetAvailable,
  targetFolderPath,
  onClearTarget,
}: TimelineGridProps) {
  const auth = useAuth();
  const canDeletePhoto = canManageProjects(auth.session);
  const [dateFrom, setDateFrom] = useState<string | null>(null);
  const [dateTo, setDateTo] = useState<string | null>(null);
  const [activeKey, setActiveKey] = useState<string | null>(null);
  const [density, setDensity] = useState<MasonryDensity>("comfortable");
  const [selectedPhotoIds, setSelectedPhotoIds] = useState<number[]>([]);
  const [detailPhoto, setDetailPhoto] = useState<Photo | null>(null);
  const [batchMessage, setBatchMessage] = useState<string | null>(null);
  const queryClient = useQueryClient();

  const { data, fetchNextPage, hasNextPage, isFetchingNextPage, isLoading, isError } =
    usePhotos({ projectId, dateFrom, dateTo, folderId, folderScope, initialPage });

  const sentinelRef = useInfiniteScrollSentinel<HTMLDivElement>({
    hasNextPage,
    isFetchingNextPage,
    fetchNextPage,
    requireScrollDown: true,
  });

  const allPhotos = useMemo(() => {
    const loaded = data?.pages.flatMap((p) => p.items) ?? [];
    const uniqueById = new Map<number, Photo>();
    for (const photo of loaded) {
      if (!uniqueById.has(photo.id)) {
        uniqueById.set(photo.id, photo);
      }
    }
    return Array.from(uniqueById.values());
  }, [data]);
  const total = data?.pages[0]?.total ?? 0;
  const groups = useMemo(() => groupPhotosByMonth(allPhotos), [allPhotos]);
  const selectedIds = useMemo(() => new Set(selectedPhotoIds), [selectedPhotoIds]);
  const isInitialLoading = isLoading && allPhotos.length === 0;
  const priorityPhotoIds = useMemo(
    () => new Set(allPhotos.slice(0, 8).map((photo) => photo.id)),
    [allPhotos],
  );

  useEffect(() => {
    if (targetPhotoId == null || targetAvailable === false) return;
    const frame = requestAnimationFrame(() => {
      const target = document.getElementById(`photo-${targetPhotoId}`);
      if (!target) return;
      const reduceMotion = window.matchMedia?.("(prefers-reduced-motion: reduce)").matches;
      target.scrollIntoView({ behavior: reduceMotion ? "auto" : "smooth", block: "center" });
      target.focus({ preventScroll: true });
    });
    return () => cancelAnimationFrame(frame);
  }, [allPhotos, targetAvailable, targetPhotoId]);

  useEffect(() => {
    setSelectedPhotoIds([]);
    setBatchMessage(null);
  }, [projectId, folderId, folderScope, dateFrom, dateTo]);

  const batchDeleteMutation = useMutation({
    mutationFn: (queueOriginal: boolean) => {
      if (projectId == null) {
        throw new Error("未选择项目");
      }
      return api.projectPhotos.batchDeleteRecords(projectId, {
        photo_ids: selectedPhotoIds,
        delete_original: queueOriginal,
      });
    },
    onSuccess: (result) => {
      setSelectedPhotoIds([]);
      setBatchMessage(
        `批量删除完成：删除 ${result.deleted_count} 张，写入 NAS 清单 ${result.queued_original_for_trash_count} 张，未命中 ${result.not_found_photo_ids.length} 张。`,
      );
      queryClient.invalidateQueries({ queryKey: queryKeys.photosBase(projectId ?? null) });
      queryClient.invalidateQueries({ queryKey: queryKeys.timeline(projectId ?? null) });
      queryClient.invalidateQueries({ queryKey: queryKeys.tags(projectId ?? null) });
      queryClient.invalidateQueries({ queryKey: ["search"] });
    },
    onError: (error: Error) => {
      setBatchMessage(`批量删除失败：${error.message}`);
    },
  });

  const selectedCount = selectedPhotoIds.length;
  const currentMonthKey = activeKey ?? [...groups.keys()][0] ?? null;
  const currentMonthPhotoIds = currentMonthKey
    ? (groups.get(currentMonthKey) ?? []).map((photo) => photo.id)
    : [];
  const currentMonthSelected =
    currentMonthPhotoIds.length > 0 &&
    currentMonthPhotoIds.every((photoId) => selectedIds.has(photoId));
  const detailIndex = detailPhoto ? allPhotos.findIndex((photo) => photo.id === detailPhoto.id) : -1;
  const hasPrevPhoto = detailIndex > 0;
  const hasNextPhoto = detailIndex >= 0 && detailIndex < allPhotos.length - 1;
  const allLoadedIds = allPhotos.map((photo) => photo.id);
  const allLoadedSelected = allLoadedIds.length > 0 && allLoadedIds.every((id) => selectedIds.has(id));

  const togglePhotoSelection = useCallback((photoId: number, checked: boolean) => {
    setBatchMessage(null);
    setSelectedPhotoIds((prev) => {
      if (checked) {
        if (prev.includes(photoId)) {
          return prev;
        }
        return [...prev, photoId];
      }
      return prev.filter((id) => id !== photoId);
    });
  }, []);

  const handlePhotoDeleted = useCallback((photoId: number) => {
    setSelectedPhotoIds((prev) => prev.filter((id) => id !== photoId));
  }, []);

  const closeDetail = useCallback(() => setDetailPhoto(null), []);

  const toggleSelectByPhotoIds = (photoIds: number[]) => {
    if (photoIds.length === 0) {
      return;
    }
    setBatchMessage(null);
    setSelectedPhotoIds((prev) => {
      const previousIds = new Set(prev);
      const groupIds = new Set(photoIds);
      const allSelected = photoIds.every((id) => previousIds.has(id));
      if (allSelected) {
        return prev.filter((id) => !groupIds.has(id));
      }
      const merged = new Set(prev);
      for (const id of photoIds) {
        merged.add(id);
      }
      return Array.from(merged);
    });
  };

  const toggleSelectAllLoaded = () => {
    setBatchMessage(null);
    if (allLoadedSelected) {
      const loadedIds = new Set(allLoadedIds);
      setSelectedPhotoIds((prev) => prev.filter((id) => !loadedIds.has(id)));
      return;
    }
    setSelectedPhotoIds((prev) => {
      const merged = new Set(prev);
      for (const id of allLoadedIds) {
        merged.add(id);
      }
      return Array.from(merged);
    });
  };

  const clearSelected = () => {
    setBatchMessage(null);
    setSelectedPhotoIds([]);
  };

  const handleBatchDelete = (queueOriginal: boolean) => {
    if (!canDeletePhoto) {
      return;
    }
    if (selectedCount === 0 || batchDeleteMutation.isPending) {
      return;
    }
    const actionText = queueOriginal
      ? `移除 ${selectedCount} 张照片的库记录和缩略图，并把原图写入 NAS 垃圾箱清单（原图不会被直接删除）`
      : `移除 ${selectedCount} 张照片的库记录和缩略图（原图保留）`;
    if (!window.confirm(`确认${actionText}吗？`)) {
      return;
    }
    batchDeleteMutation.mutate(queueOriginal);
  };

  const handleMonthSelect = (key: string, from: string, to: string) => {
    if (activeKey === key) {
      // Clicking same month → clear filter
      setActiveKey(null);
      setDateFrom(null);
      setDateTo(null);
    } else {
      setActiveKey(key);
      setDateFrom(from);
      setDateTo(to);
    }
  };

  if (isError) {
    return (
      <div className="flex flex-col items-center justify-center py-24 gap-3 text-mute">
        <ImageOff className="w-8 h-8" />
        <p className="text-body-sm">无法连接 API，请确认后端服务已启动</p>
      </div>
    );
  }

  if (!isLoading && allPhotos.length === 0 && targetPhotoId != null) {
    return (
      <div className="flex flex-col items-center justify-center gap-4 py-24 text-mute">
        <div className="flex h-20 w-20 items-center justify-center rounded-full bg-secondary-bg">
          <FolderSearch className="h-9 w-9 text-stone" />
        </div>
        <div className="text-center">
          <p className="text-heading-md font-semibold text-ink">原文件夹中没有其他照片</p>
          <p className="mt-1 text-body-sm text-mute">目标照片已移出图库，附近没有可显示的内容</p>
        </div>
        <button type="button" onClick={onClearTarget} className="text-body-sm font-semibold text-link hover:text-link-pressed">
          返回文件夹顶部
        </button>
      </div>
    );
  }

  if (!isLoading && allPhotos.length === 0) {
    return (
      <div className="flex flex-col items-center justify-center py-24 gap-4 text-mute">
        <div className="w-20 h-20 rounded-full bg-secondary-bg flex items-center justify-center">
          <ImageOff className="w-9 h-9 text-stone" />
        </div>
        <div className="text-center">
          <p className="text-heading-md font-semibold text-ink">还没有照片</p>
          <p className="text-body-sm text-mute mt-1">点击上方「重新扫描」或先启动扫描导入照片</p>
        </div>
      </div>
    );
  }

  return (
    <div className="flex gap-4">
      {/* Photo grid */}
      <div className="flex-1 min-w-0 space-y-8">
        {targetPhotoId != null && (
          <div className="flex flex-wrap items-center justify-between gap-3 rounded-lg border border-primary/30 bg-primary/5 px-4 py-3">
            <div className="flex min-w-0 items-center gap-3">
              <LocateFixed className="h-5 w-5 shrink-0 text-link" />
              <div className="min-w-0">
                <p className="text-body-sm font-semibold text-ink">
                  {targetAvailable === false
                    ? "原照片已移出图库，已定位到它原先所在的文件夹"
                    : "已定位并高亮目标照片"}
                </p>
                {targetFolderPath != null && (
                  <p className="truncate text-caption-sm text-mute" title={targetFolderPath || "图库根目录"}>
                    {targetFolderPath || "图库根目录"}
                  </p>
                )}
              </div>
            </div>
            <button
              type="button"
              onClick={onClearTarget}
              className="shrink-0 text-caption-sm font-semibold text-link hover:text-link-pressed"
            >
              从文件夹顶部查看
            </button>
          </div>
        )}
        <div className="flex flex-wrap items-center gap-3">
          <p className="text-body-sm text-mute">
            可浏览 <span className="font-semibold text-ink">{total.toLocaleString()}</span> 张
            {allPhotos.length < total ? ` · 已加载 ${allPhotos.length.toLocaleString()} 张` : ""}
          </p>
          {canDeletePhoto && (
            <button
              type="button"
              onClick={toggleSelectAllLoaded}
              className="text-caption-sm text-link hover:text-link-pressed"
            >
              {allLoadedSelected ? "取消当前页全选" : "勾选当前页全部"}
            </button>
          )}
          {canDeletePhoto && selectedCount > 0 && (
            <button
              type="button"
              onClick={clearSelected}
              className="text-caption-sm text-link hover:text-link-pressed"
            >
              清空已选（{selectedCount}）
            </button>
          )}
          {activeKey && (
            <button
              onClick={() => {
                setActiveKey(null);
                setDateFrom(null);
                setDateTo(null);
              }}
              className="text-caption-sm text-link hover:text-link-pressed"
            >
              × 清除月份筛选
            </button>
          )}
          <div className="ml-auto flex items-center rounded-sm border border-hairline p-0.5" role="group" aria-label="网格密度">
            <button
              type="button"
              onClick={() => setDensity("comfortable")}
              aria-pressed={density === "comfortable"}
              className={[
                "inline-flex h-7 items-center gap-1 rounded-sm px-2 text-caption-sm transition-colors",
                density === "comfortable"
                  ? "bg-secondary-bg text-ink"
                  : "text-mute hover:bg-secondary-bg/60 hover:text-ink",
              ].join(" ")}
            >
              <LayoutGrid className="h-4 w-4" strokeWidth={1.5} aria-hidden="true" />
              大图
            </button>
            <button
              type="button"
              onClick={() => setDensity("compact")}
              aria-pressed={density === "compact"}
              className={[
                "inline-flex h-7 items-center gap-1 rounded-sm px-2 text-caption-sm transition-colors",
                density === "compact"
                  ? "bg-secondary-bg text-ink"
                  : "text-mute hover:bg-secondary-bg/60 hover:text-ink",
              ].join(" ")}
            >
              <Grid3X3 className="h-4 w-4" strokeWidth={1.5} aria-hidden="true" />
              紧凑
            </button>
          </div>
        </div>

        {canDeletePhoto && selectedCount > 0 && (
          <div className="fixed left-4 right-4 lg:left-[244px] lg:right-auto top-16 z-30 rounded-md border border-hairline bg-canvas p-3 shadow-lg lg:w-[min(28rem,calc(100vw-2rem))]">
            <div className="flex flex-wrap items-center gap-3">
              <span className="text-body-sm text-ink">已选 {selectedCount} 张</span>
              {currentMonthPhotoIds.length > 0 && (
                <button
                  type="button"
                  onClick={() => toggleSelectByPhotoIds(currentMonthPhotoIds)}
                  className="text-caption-sm text-mute hover:text-ink"
                >
                  {currentMonthSelected ? "取消当前月" : "选择当前月"}
                </button>
              )}
              <button
                type="button"
                onClick={clearSelected}
                className="text-caption-sm text-mute hover:text-ink"
              >
                清空选择
              </button>
              <details className="relative ml-auto">
                <summary className="inline-flex h-8 cursor-pointer list-none items-center gap-1.5 rounded-sm border border-hairline px-2.5 text-caption-md font-medium text-ink hover:bg-secondary-bg [&::-webkit-details-marker]:hidden">
                  更多操作
                </summary>
                <div className="absolute right-0 z-10 mt-1 w-64 space-y-1 rounded-md border border-hairline bg-canvas p-2 shadow-lg">
                  <button
                    type="button"
                    onClick={() => handleBatchDelete(false)}
                    disabled={batchDeleteMutation.isPending}
                    className="inline-flex w-full items-center gap-1.5 rounded-sm px-2 py-1.5 text-left text-caption-md text-ink hover:bg-surface-card disabled:opacity-60"
                  >
                    移除所选库记录
                  </button>
                  <button
                    type="button"
                    onClick={() => handleBatchDelete(true)}
                    disabled={batchDeleteMutation.isPending}
                    className="inline-flex w-full items-center gap-1.5 rounded-sm px-2 py-1.5 text-left text-caption-md text-danger hover:bg-danger/10 disabled:opacity-60"
                  >
                    移除并提交 NAS 垃圾箱清单
                  </button>
                </div>
              </details>
            </div>
            {batchDeleteMutation.isPending && (
              <p className="mt-2 flex items-center gap-1.5 text-caption-sm text-mute" role="status">
                <Loader2 className="h-3.5 w-3.5 animate-spin" aria-hidden="true" />
                正在移除…
              </p>
            )}
          </div>
        )}

        {batchMessage && <p className="text-caption-sm text-mute">{batchMessage}</p>}

        {isInitialLoading && (
          <div className="flex items-center justify-center gap-2 py-10 text-mute">
            <Loader2 className="w-4 h-4 animate-spin" />
            <span className="text-body-sm">正在加载首批照片…</span>
          </div>
        )}

        {[...groups.entries()].map(([key, photos]) => (
          <section key={key}>
            {(() => {
              const groupPhotoIds = photos.map((photo) => photo.id);
              const groupAllSelected =
                groupPhotoIds.length > 0 && groupPhotoIds.every((id) => selectedIds.has(id));

              return (
                <div className="sticky top-0 z-10 -mx-1 mb-3 flex flex-wrap items-center gap-2 bg-canvas/95 px-1 py-1 backdrop-blur">
                  {canDeletePhoto ? (
                    <button
                      type="button"
                      onClick={() => toggleSelectByPhotoIds(groupPhotoIds)}
                      className="text-heading-md font-semibold text-ink hover:text-link-pressed"
                      title={groupAllSelected ? "取消该日期全选" : "全选该日期"}
                    >
                      {formatGroupLabel(key)}
                      <span className="ml-2 text-body-sm font-normal text-mute">
                        {photos.length} 张
                      </span>
                      <span className="ml-2 text-caption-sm text-link">
                        {groupAllSelected ? "取消全选" : "全选"}
                      </span>
                    </button>
                  ) : (
                    <p className="text-heading-md font-semibold text-ink">
                      {formatGroupLabel(key)}
                      <span className="ml-2 text-body-sm font-normal text-mute">
                        {photos.length} 张
                      </span>
                    </p>
                  )}
                </div>
              );
            })()}
            <MasonryGrid
              items={photos}
              getKey={(photo) => photo.id}
              getItemHeight={getPhotoHeight}
              density={density}
              renderItem={(photo) => (
                <PhotoCard
                  photo={photo}
                  priority={priorityPhotoIds.has(photo.id)}
                  selectMode={canDeletePhoto}
                  selected={selectedIds.has(photo.id)}
                  onToggleSelect={togglePhotoSelection}
                  onOpen={setDetailPhoto}
                  highlighted={photo.id === targetPhotoId && targetAvailable !== false}
                />
              )}
            />
          </section>
        ))}

        <div ref={sentinelRef} className="h-4" />

        {isFetchingNextPage && (
          <div className="flex justify-center py-6">
            <Loader2 className="w-5 h-5 animate-spin text-mute" />
          </div>
        )}
      </div>

      {/* Right-side timeline rail */}
      {targetPhotoId == null && (
        <TimelineRail
          projectId={projectId}
          folderId={folderId}
          folderScope={folderScope}
          activeKey={activeKey}
          onSelect={handleMonthSelect}
        />
      )}

      {detailPhoto && (
        <Suspense
          fallback={
            <div className="fixed inset-0 z-50 flex items-center justify-center bg-black/50 text-white">
              <span className="text-body-sm">正在加载照片详情…</span>
            </div>
          }
        >
          <PhotoDetailModal
            photo={detailPhoto}
            onClose={closeDetail}
            onDeleted={(photoId) => {
              handlePhotoDeleted(photoId);
              setDetailPhoto(null);
            }}
            onPrev={
              hasPrevPhoto ? () => setDetailPhoto(allPhotos[detailIndex - 1]) : undefined
            }
            onNext={
              hasNextPhoto ? () => setDetailPhoto(allPhotos[detailIndex + 1]) : undefined
            }
            hasPrev={hasPrevPhoto}
            hasNext={hasNextPhoto}
          />
        </Suspense>
      )}
    </div>
  );
}
