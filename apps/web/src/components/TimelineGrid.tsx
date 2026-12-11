import {
  useCallback,
  useEffect,
  useLayoutEffect,
  useMemo,
  useRef,
  useState,
  type ReactNode,
} from "react";
import { useMutation, useQueryClient } from "@tanstack/react-query";
import {
  FolderSearch,
  Grid2X2,
  ImageOff,
  LayoutGrid,
  LocateFixed,
  Maximize2,
  Minimize2,
  Rows3,
  Rows4,
  X,
} from "lucide-react";
import { api, type FolderScope, type Photo } from "@/api";
import { queryKeys } from "@/api/queryKeys";
import { usePhotos } from "@/hooks/usePhotos";
import { useAuth } from "@/contexts/AuthContext";
import { canManageProjects } from "@/lib/permissions";
import { TimelineRail } from "./TimelineRail";
import {
  PHOTO_GRID_GAP,
  usePhotoGridEntries,
  type PhotoGridEntry,
} from "@/features/photos/photoGridLayout";
import { useVirtualWindow } from "@/features/photos/useVirtualRows";
import { PhotoGrid } from "@/features/photos/PhotoGrid";
import { PhotoInspector } from "@/features/photos/PhotoInspector";
import { PhotoViewer } from "@/features/photos/PhotoViewer";
import { useSelection } from "@/features/photos/useSelection";
import type { GalleryMode, GalleryRowHeight } from "@/features/photos/galleryPreferences";
import type { PhotoTileData } from "@/features/photos/justifiedLayout";

interface TimelineGridProps {
  projectId?: number | null;
  folderId?: number | null;
  folderScope?: FolderScope;
  initialPage?: number;
  targetPhotoId?: number | null;
  targetAvailable?: boolean;
  targetFolderPath?: string | null;
  onClearTarget?: () => void;
  /** 浏览模式偏好由 PhotosPage 持有，沉浸模式需要隐藏目录/时间轴面板 */
  mode: GalleryMode;
  rowHeight: GalleryRowHeight;
  immersive: boolean;
  /** 月份筛选由 PhotosPage 持有，时间轴点击与工具栏清除共用 */
  monthKey: string | null;
  monthFrom: string | null;
  monthTo: string | null;
  onMonthFilterChange: (key: string | null, from: string | null, to: string | null) => void;
  onModeChange: (mode: GalleryMode) => void;
  onRowHeightChange: (rowHeight: GalleryRowHeight) => void;
  onImmersiveChange: (immersive: boolean) => void;
  onVisibleMonthChange?: (key: string | null) => void;
}

interface GalleryGroup {
  key: string;
  label: string;
  items: Photo[];
}

function formatGroupLabel(key: string): string {
  if (key === "unknown") return "未知日期";
  const [year, month] = key.split("-");
  const d = new Date(Number(year), Number(month) - 1);
  return d.toLocaleDateString("zh-CN", { year: "numeric", month: "long" });
}

function groupPhotosByMonth(photos: Photo[]): GalleryGroup[] {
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
  return [...groups.entries()]
    .sort(([a], [b]) => {
      if (a === "unknown") return 1;
      if (b === "unknown") return -1;
      return b.localeCompare(a);
    })
    .map(([key, items]) => ({ key, label: formatGroupLabel(key), items }));
}

function entryIndexForPhoto(entries: PhotoGridEntry[], photoIndex: number): number | null {
  for (let i = 0; i < entries.length; i += 1) {
    const entry = entries[i];
    if (entry.type === "row" && photoIndex >= entry.startIndex && photoIndex < entry.startIndex + entry.photos.length) {
      return i;
    }
  }
  return null;
}

function segmentedButton(active: boolean) {
  return [
    "inline-flex h-7 items-center gap-1 rounded-sm px-2 text-caption-sm transition-colors",
    active ? "bg-secondary-bg text-ink" : "text-mute hover:bg-secondary-bg/60 hover:text-ink",
  ].join(" ");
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
  mode,
  rowHeight,
  immersive,
  monthKey,
  monthFrom,
  monthTo,
  onMonthFilterChange,
  onModeChange,
  onRowHeightChange,
  onImmersiveChange,
  onVisibleMonthChange,
}: TimelineGridProps) {
  const auth = useAuth();
  const canDeletePhoto = canManageProjects(auth.session);
  const queryClient = useQueryClient();

  const [visibleMonthKey, setVisibleMonthKey] = useState<string | null>(null);
  const [batchMessage, setBatchMessage] = useState<string | null>(null);
  const [inspectorPhotoId, setInspectorPhotoId] = useState<number | null>(null);
  const [viewerIndex, setViewerIndex] = useState<number | null>(null);
  const [containerWidth, setContainerWidth] = useState(0);

  const galleryScrollRef = useRef<HTMLDivElement | null>(null);
  const [gridWrapEl, setGridWrapEl] = useState<HTMLDivElement | null>(null);
  const pendingAnchorPhotoId = useRef<number | null>(null);
  const prevContainerWidthRef = useRef(0);

  const { data, fetchNextPage, hasNextPage, isFetchingNextPage, isLoading, isError } =
    usePhotos({ projectId, dateFrom: monthFrom, dateTo: monthTo, folderId, folderScope, initialPage });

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
  const orderedIds = useMemo(() => allPhotos.map((photo) => photo.id), [allPhotos]);
  const groups = useMemo(() => groupPhotosByMonth(allPhotos), [allPhotos]);
  const isInitialLoading = isLoading && allPhotos.length === 0;

  const selection = useSelection({
    orderedIds,
    resetKey: `${projectId ?? "none"}:${folderId ?? "root"}:${folderScope}:${monthFrom ?? ""}:${monthTo ?? ""}`,
  });

  const { entries, heights } = usePhotoGridEntries({
    groups,
    mode,
    containerWidth,
    rowHeight,
  });
  const virtual = useVirtualWindow({
    scrollRef: galleryScrollRef,
    heights,
    gap: PHOTO_GRID_GAP,
    overscan: 8,
    enabled: containerWidth > 0,
  });
  const virtualRef = useRef(virtual);
  virtualRef.current = virtual;

  // 容器宽度：滚动内容区的可视宽度（去掉左右 padding）
  useLayoutEffect(() => {
    const element = gridWrapEl;
    if (!element) return;
    const update = () => setContainerWidth(element.clientWidth);
    update();
    const observer = typeof ResizeObserver !== "undefined" ? new ResizeObserver(update) : null;
    observer?.observe(element);
    return () => observer?.disconnect();
  }, [gridWrapEl]);

  const firstVisiblePhotoId = useCallback((): number | null => {
    for (let i = virtual.start; i < entries.length; i += 1) {
      const entry = entries[i];
      if (entry.type === "row") return entry.photos[0]?.id ?? null;
    }
    return allPhotos[0]?.id ?? null;
  }, [entries, virtual.start, allPhotos]);

  const captureAnchor = useCallback(() => {
    pendingAnchorPhotoId.current = firstVisiblePhotoId();
  }, [firstVisiblePhotoId]);

  // 容器宽度变化（例如 Inspector 推开画廊）后，按锚点照片恢复滚动位置
  useLayoutEffect(() => {
    const previous = prevContainerWidthRef.current;
    prevContainerWidthRef.current = containerWidth;
    if (previous !== 0 && containerWidth !== previous && pendingAnchorPhotoId.current != null) {
      const photoIndex = orderedIds.indexOf(pendingAnchorPhotoId.current);
      const entryIndex = photoIndex >= 0 ? entryIndexForPhoto(entries, photoIndex) : null;
      if (entryIndex != null) virtual.scrollToIndex(entryIndex);
      pendingAnchorPhotoId.current = null;
    }
  }, [containerWidth, entries, orderedIds]);

  // 切换月份筛选后回到顶部
  useEffect(() => {
    const element = galleryScrollRef.current;
    if (element) element.scrollTop = 0;
  }, [monthFrom, monthTo]);

  // 深链定位：目标照片进入已加载列表后，滚动到所在行
  useEffect(() => {
    if (targetPhotoId == null || targetAvailable === false) return;
    const photoIndex = orderedIds.indexOf(targetPhotoId);
    if (photoIndex < 0) return;
    const entryIndex = entryIndexForPhoto(entries, photoIndex);
    if (entryIndex != null) {
      virtualRef.current.scrollToIndex(entryIndex);
    }
  }, [entries, orderedIds, targetAvailable, targetPhotoId]);

  useEffect(() => {
    setBatchMessage(null);
  }, [projectId, folderId, folderScope, monthFrom, monthTo]);

  // Inspector 指向的照片被删除后自动关闭
  useEffect(() => {
    if (inspectorPhotoId != null && !orderedIds.includes(inspectorPhotoId)) {
      setInspectorPhotoId(null);
    }
  }, [inspectorPhotoId, orderedIds]);

  useEffect(() => {
    onVisibleMonthChange?.(visibleMonthKey);
  }, [onVisibleMonthChange, visibleMonthKey]);

  const batchDeleteMutation = useMutation({
    mutationFn: (queueOriginal: boolean) => {
      if (projectId == null) {
        throw new Error("未选择项目");
      }
      return api.projectPhotos.batchDeleteRecords(projectId, {
        photo_ids: [...selection.selectedIds],
        delete_original: queueOriginal,
      });
    },
    onSuccess: (result) => {
      selection.clear();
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

  const selectedCount = selection.count;
  const allLoadedSelected =
    orderedIds.length > 0 && orderedIds.every((id) => selection.selectedIds.has(id));
  const inspectorIndex = inspectorPhotoId != null ? orderedIds.indexOf(inspectorPhotoId) : -1;
  const inspectorPhoto = inspectorIndex >= 0 ? allPhotos[inspectorIndex] : null;
  const visibleMonth = visibleMonthKey ?? monthKey;
  const currentMonthPhotoIds = visibleMonth
    ? (groups.find((group) => group.key === visibleMonth)?.items ?? []).map((photo) => photo.id)
    : [];

  const openInspector = useCallback(
    (photo: PhotoTileData) => {
      captureAnchor();
      setInspectorPhotoId(photo.id);
    },
    [captureAnchor],
  );

  const openViewer = useCallback((photo: PhotoTileData) => {
    const index = orderedIds.indexOf(photo.id);
    if (index >= 0) setViewerIndex(index);
  }, [orderedIds]);

  const handleBatchDelete = (queueOriginal: boolean) => {
    if (!canDeletePhoto) return;
    if (selectedCount === 0 || batchDeleteMutation.isPending) return;
    const actionText = queueOriginal
      ? `移除 ${selectedCount} 张照片的库记录和缩略图，并把原图写入 NAS 垃圾箱清单（原图不会被直接删除）`
      : `移除 ${selectedCount} 张照片的库记录和缩略图（原图保留）`;
    if (!window.confirm(`确认${actionText}吗？`)) return;
    batchDeleteMutation.mutate(queueOriginal);
  };

  const renderToolbar = (): ReactNode => (
    <div className="space-y-2 px-4 pt-3">
      {targetPhotoId != null && (
        <div className="flex flex-wrap items-center justify-between gap-3 rounded-md border border-primary/30 bg-primary/5 px-4 py-2.5">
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

      <div className="flex flex-wrap items-center gap-2">
        <p className="text-body-sm text-mute">
          可浏览 <span className="font-semibold text-ink">{total.toLocaleString()}</span> 张
          {allPhotos.length < total ? ` · 已加载 ${allPhotos.length.toLocaleString()} 张` : ""}
        </p>
        {canDeletePhoto && orderedIds.length > 0 && (
          <button
            type="button"
            onClick={() => selection.setMany(orderedIds, !allLoadedSelected)}
            className="text-caption-sm text-link hover:text-link-pressed"
          >
            {allLoadedSelected ? "取消已加载全选" : "选择已加载全部"}
          </button>
        )}
        {canDeletePhoto && visibleMonth && currentMonthPhotoIds.length > 0 && (
          <button
            type="button"
            onClick={() => selection.setMany(currentMonthPhotoIds, true)}
            className="text-caption-sm text-link hover:text-link-pressed"
          >
            选择本月已加载（{currentMonthPhotoIds.length}）
          </button>
        )}
        {monthKey && (
          <button
            type="button"
            onClick={() => {
              onMonthFilterChange(null, null, null);
            }}
            className="inline-flex items-center gap-1 text-caption-sm text-link hover:text-link-pressed"
          >
            <X className="h-3 w-3" /> 清除月份筛选
          </button>
        )}

        <div className="ml-auto flex flex-wrap items-center gap-2">
          <div className="flex items-center rounded-md border border-hairline p-0.5" role="group" aria-label="浏览模式">
            <button type="button" onClick={() => { captureAnchor(); onModeChange("large"); }} aria-pressed={mode === "large"} className={segmentedButton(mode === "large")}>
              <LayoutGrid className="h-4 w-4" strokeWidth={1.5} aria-hidden="true" /> 大图
            </button>
            <button type="button" onClick={() => { captureAnchor(); onModeChange("compact"); }} aria-pressed={mode === "compact"} className={segmentedButton(mode === "compact")}>
              <Grid2X2 className="h-4 w-4" strokeWidth={1.5} aria-hidden="true" /> 紧凑
            </button>
          </div>
          {mode === "large" && (
            <div className="flex items-center rounded-md border border-hairline p-0.5" role="group" aria-label="缩略图大小">
              <button type="button" onClick={() => { captureAnchor(); onRowHeightChange(220); }} aria-pressed={rowHeight === 220} className={segmentedButton(rowHeight === 220)} aria-label="紧凑行高">
                <Rows3 className="h-4 w-4" strokeWidth={1.5} />
              </button>
              <button type="button" onClick={() => { captureAnchor(); onRowHeightChange(240); }} aria-pressed={rowHeight === 240} className={segmentedButton(rowHeight === 240)} aria-label="标准行高">
                <Rows4 className="h-4 w-4" strokeWidth={1.5} />
              </button>
              <button type="button" onClick={() => { captureAnchor(); onRowHeightChange(280); }} aria-pressed={rowHeight === 280} className={segmentedButton(rowHeight === 280)} aria-label="宽松行高">
                <LayoutGrid className="h-4 w-4" strokeWidth={1.5} />
              </button>
            </div>
          )}
          <button
            type="button"
            onClick={() => onImmersiveChange(!immersive)}
            aria-pressed={immersive}
            className={segmentedButton(immersive)}
            aria-label={immersive ? "退出沉浸模式" : "沉浸模式"}
            title={immersive ? "退出沉浸模式" : "沉浸模式"}
          >
            {immersive ? <Minimize2 className="h-4 w-4" strokeWidth={1.5} /> : <Maximize2 className="h-4 w-4" strokeWidth={1.5} />}
          </button>
        </div>
      </div>
      {batchMessage && <p className="text-caption-sm text-mute">{batchMessage}</p>}
    </div>
  );

  const renderSelectionToolbar = (): ReactNode => {
    if (selectedCount === 0) return null;
    return (
      <div className="fixed bottom-4 left-1/2 z-40 flex -translate-x-1/2 items-center gap-2 rounded-lg border border-hairline bg-canvas px-3 py-2 shadow-lg">
        <span className="text-body-sm font-medium text-ink">已选择 {selectedCount} 张（已加载）</span>
        {canDeletePhoto && (
          <>
            <button
              type="button"
              disabled={batchDeleteMutation.isPending}
              onClick={() => handleBatchDelete(false)}
              className="inline-flex h-8 items-center rounded-md border border-hairline px-3 text-btn-sm text-ink hover:bg-secondary-bg disabled:opacity-50"
            >
              删除记录
            </button>
            <button
              type="button"
              disabled={batchDeleteMutation.isPending}
              onClick={() => handleBatchDelete(true)}
              className="inline-flex h-8 items-center rounded-md border border-danger/40 px-3 text-btn-sm text-danger hover:bg-danger/10 disabled:opacity-50"
            >
              移除并写入 NAS 清单
            </button>
          </>
        )}
        <button
          type="button"
          onClick={selection.clear}
          className="inline-flex h-8 items-center rounded-md px-2 text-btn-sm text-mute hover:text-ink"
        >
          取消选择
        </button>
      </div>
    );
  };

  if (isError) {
    return (
      <div className="flex flex-1 flex-col items-center justify-center gap-3 py-24 text-mute">
        <ImageOff className="h-8 w-8" />
        <p className="text-body-sm">无法连接 API，请确认后端服务已启动</p>
      </div>
    );
  }

  if (!isLoading && allPhotos.length === 0 && targetPhotoId != null) {
    return (
      <div className="flex flex-1 flex-col items-center justify-center gap-4 py-24 text-mute">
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
      <div className="flex flex-1 flex-col items-center justify-center gap-4 py-24 text-mute">
        <div className="flex h-20 w-20 items-center justify-center rounded-full bg-secondary-bg">
          <ImageOff className="h-9 w-9 text-stone" />
        </div>
        <div className="text-center">
          <p className="text-heading-md font-semibold text-ink">还没有照片</p>
          <p className="mt-1 text-body-sm text-mute">点击上方「重新扫描」或先启动扫描导入照片</p>
        </div>
      </div>
    );
  }

  return (
    <div className="flex min-h-0 flex-1 flex-col">
      {renderToolbar()}
      <div className="flex min-h-0 flex-1">
        <div ref={galleryScrollRef} className="min-w-0 flex-1 overflow-y-auto px-4 pb-16">
          <div ref={setGridWrapEl}>
            {isInitialLoading ? (
              <div className="flex items-center justify-center gap-2 py-24 text-mute">
                <span className="h-5 w-5 animate-spin rounded-full border-2 border-hairline border-t-accent motion-reduce:animate-none" />
                <span className="text-body-sm">正在加载照片…</span>
              </div>
            ) : (
              <PhotoGrid
                entries={entries}
                start={virtual.start}
                end={virtual.end}
                offsetY={virtual.offsetY}
                totalHeight={virtual.totalHeight}
                selectMode={canDeletePhoto}
                selectedIds={selection.selectedIds}
                activePhotoId={inspectorPhotoId}
                onOpenPhoto={openInspector}
                onPreviewPhoto={openViewer}
                onToggleSelect={selection.toggle}
              />
            )}
          </div>
          {hasNextPage && (
            <div className="flex justify-center py-6">
              <button
                type="button"
                onClick={() => fetchNextPage()}
                disabled={isFetchingNextPage}
                className="inline-flex h-9 items-center gap-2 rounded-md border border-hairline px-4 text-btn-sm text-ink hover:bg-secondary-bg disabled:opacity-50"
              >
                {isFetchingNextPage ? "正在加载…" : "加载更多"}
              </button>
            </div>
          )}
        </div>

        {inspectorPhoto && (
          <PhotoInspector
            photo={inspectorPhoto}
            onClose={() => setInspectorPhotoId(null)}
            onPrev={inspectorIndex > 0 ? () => { captureAnchor(); setInspectorPhotoId(orderedIds[inspectorIndex - 1]); } : undefined}
            onNext={inspectorIndex >= 0 && inspectorIndex < orderedIds.length - 1 ? () => { captureAnchor(); setInspectorPhotoId(orderedIds[inspectorIndex + 1]); } : undefined}
            hasPrev={inspectorIndex > 0}
            hasNext={inspectorIndex >= 0 && inspectorIndex < orderedIds.length - 1}
          />
        )}
      </div>
      {renderSelectionToolbar()}
      {viewerIndex != null && allPhotos[viewerIndex] && (
        <PhotoViewer
          photo={allPhotos[viewerIndex]}
          index={viewerIndex}
          total={allPhotos.length}
          prevPhoto={viewerIndex > 0 ? allPhotos[viewerIndex - 1] : null}
          nextPhoto={viewerIndex < allPhotos.length - 1 ? allPhotos[viewerIndex + 1] : null}
          onClose={() => setViewerIndex(null)}
          onPrev={viewerIndex > 0 ? () => setViewerIndex(viewerIndex - 1) : undefined}
          onNext={viewerIndex < allPhotos.length - 1 ? () => setViewerIndex(viewerIndex + 1) : undefined}
        />
      )}
    </div>
  );
}
