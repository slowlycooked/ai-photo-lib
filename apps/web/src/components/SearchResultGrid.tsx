import { useEffect, useId, useMemo, useState, type ReactNode } from "react";
import { AlertTriangle, Download, Loader2, PencilLine, RefreshCw, SearchX } from "lucide-react";
import { useSearch } from "@/hooks/useSearch";
import { useInfiniteScrollSentinel } from "@/hooks/useInfiniteScrollSentinel";
import { MasonryGrid } from "@/components/MasonryGrid";
import type {
  FolderScope,
  SearchDebugPayload,
  SearchMode,
  SearchResultItem,
  TagField,
} from "@/api/types";
import {
  ConditionExplanationPanel,
  ConditionExplanationToggle,
} from "@/components/search/SearchConditionExplanation";
import { SearchDebugPanel } from "@/components/search/SearchDebugPanel";
import { SearchPhotoLightbox } from "@/components/search/SearchPhotoLightbox";
import { SearchResultMasonry } from "@/components/search/SearchResultMasonry";
import type { ResultGroup, ResultGroupKey } from "@/lib/searchViewModel";
import {
  buildResultGroups,
  buildSearchExplanation,
  describeEmptyResult,
  describeSearchStatus,
} from "@/lib/searchViewModel";

interface SearchResultGridProps {
  query: string;
  projectId?: number | null;
  mode?: SearchMode;
  debug?: boolean;
  /** Secondary entry for retrieval mode and technical tracing (managers). */
  canDebug?: boolean;
  onDebugChange?: (next: boolean) => void;
  onModeChange?: (next: SearchMode) => void;
  /** Query scope: current project and the applied user filters. */
  scope?: ReactNode;
  /** Puts the cursor back in the search box ("修改查询"). */
  onEditQuery?: () => void;
  tagField?: TagField | null;
  tagValue?: string | null;
  folderId?: number | null;
  folderScope?: FolderScope;
  faceCountMin?: number | null;
  faceCountMax?: number | null;
  hasReviewPending?: boolean | null;
  hasUnnamedPeople?: boolean | null;
}

const MODE_OPTIONS: Array<{ value: SearchMode; label: string }> = [
  { value: "auto", label: "自动" },
  { value: "hybrid", label: "混合" },
  { value: "keyword", label: "关键词" },
  { value: "vector", label: "向量" },
];

const QUIET_BUTTON =
  "inline-flex h-8 cursor-pointer items-center gap-1.5 rounded-sm border border-hairline px-2.5 text-caption-md font-medium text-ink transition-colors hover:bg-secondary-bg focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-focus-outer disabled:cursor-not-allowed disabled:opacity-50";

const SKELETON_ASPECTS = [0.75, 1.33, 1, 0.8, 0.75, 1.33, 1, 0.8, 0.75, 1.33, 1, 0.8];

function buildExportJson({
  query,
  projectId,
  mode,
  allItems,
  total,
  debugPayload,
}: {
  query: string;
  projectId: number | null | undefined;
  mode: string;
  allItems: SearchResultItem[];
  total: number;
  debugPayload: SearchDebugPayload | null | undefined;
}) {
  return {
    exported_at: new Date().toISOString(),
    query: {
      query,
      mode,
      project_id: projectId ?? null,
    },
    total,
    loaded_count: allItems.length,
    debug: debugPayload ?? null,
    results: allItems.map((item, idx) => ({
      rank: idx + 1,
      photo_id: item.photo_id,
      file_name: item.file_name,
      caption: item.caption ?? null,
      taken_at: item.taken_at ?? null,
      location: {
        country_name: item.country_name ?? null,
        admin1: item.admin1 ?? null,
        admin2: item.admin2 ?? null,
        city: item.city ?? null,
        district: item.district ?? null,
        formatted_address: item.formatted_address ?? null,
      },
      width: item.width ?? null,
      height: item.height ?? null,
      scores: {
        final: item.score,
        rrf: item.rrf_score ?? null,
        keyword: item.keyword_score ?? null,
        vector: item.vector_score ?? null,
      },
      field_scores: item.field_scores ?? null,
      match_source: item.match_source ?? null,
      matched_tags: item.matched_tags,
      explain: item.explain ?? null,
      match_group: item.match_group ?? null,
      matched_conditions: item.matched_conditions ?? null,
    })),
  };
}

function downloadJson(data: unknown, filename: string) {
  const blob = new Blob([JSON.stringify(data, null, 2)], { type: "application/json" });
  const url = URL.createObjectURL(blob);
  const a = document.createElement("a");
  a.href = url;
  a.download = filename;
  a.click();
  URL.revokeObjectURL(url);
}

function formatCount(value: number): string {
  return value.toLocaleString();
}

const GROUP_TEST_ID: Record<ResultGroupKey, string> = {
  matched: "v3-group-matched",
  partial_match: "v3-group-partial",
  candidates: "v3-group-candidates",
};

/** "共 N 张" when precise, otherwise what was loaded and why that is all. */
function groupCountText(group: ResultGroup): string {
  const shown = formatCount(group.items.length);
  if (group.count == null) {
    return `已加载 ${shown} 张`;
  }
  if (!group.countExact) {
    return `已加载 ${shown} 张，数量不是精确计数`;
  }
  return group.items.length < group.count
    ? `已加载 ${shown} / 共 ${formatCount(group.count)} 张`
    : `共 ${formatCount(group.count)} 张`;
}

function ResultGroupSection({
  group,
  headingId,
  debug,
  onPreview,
}: {
  group: ResultGroup;
  headingId: string;
  debug: boolean;
  onPreview: (item: SearchResultItem) => void;
}) {
  return (
    <section
      aria-labelledby={headingId}
      className="space-y-2"
      data-testid={GROUP_TEST_ID[group.key]}
    >
      <div className="flex flex-wrap items-baseline justify-between gap-x-3 gap-y-1">
        <h2 id={headingId} className="text-body-md font-semibold text-ink">
          {group.title}
        </h2>
        <span className="text-caption-md text-mute">{groupCountText(group)}</span>
      </div>
      {group.hint ? <p className="text-caption-md text-mute">{group.hint}</p> : null}
      <SearchResultMasonry
        items={group.items}
        debug={debug}
        onPreview={onPreview}
        showMatchState={group.key === "candidates"}
      />
    </section>
  );
}

/**
 * Results of one search: status and count precision, the condition
 * explanation, the result groups the server assigned, and the lightbox.
 *
 * A V2 response (or a tag filter) has no groups and is shown as one list.
 * Failed requests keep the query and the filters and offer a retry; a failed
 * follow-up page keeps everything already loaded.
 */
export function SearchResultGrid({
  query,
  projectId,
  mode = "auto",
  debug = false,
  canDebug = false,
  onDebugChange,
  onModeChange,
  scope,
  onEditQuery,
  tagField,
  tagValue,
  folderId,
  folderScope = "subtree",
  faceCountMin,
  faceCountMax,
  hasReviewPending,
  hasUnnamedPeople,
}: SearchResultGridProps) {
  const {
    data,
    fetchNextPage,
    hasNextPage,
    isFetchingNextPage,
    isLoading,
    isError,
    error,
    refetch,
    isFetchNextPageError,
    cancel,
  } = useSearch(query, projectId ?? null, {
    mode,
    debug,
    folderId,
    folderScope,
    tagField,
    tagValue,
    faceCountMin,
    faceCountMax,
    hasReviewPending,
    hasUnnamedPeople,
  });

  const [previewItem, setPreviewItem] = useState<SearchResultItem | null>(null);
  const [deletedResultKeys, setDeletedResultKeys] = useState<Set<string>>(() => new Set());
  const [explanationOpen, setExplanationOpen] = useState(false);
  const [cancelled, setCancelled] = useState(false);
  const [elapsedSeconds, setElapsedSeconds] = useState(0);
  const explanationPanelId = `${useId()}-explanation`;
  const matchedHeadingId = `${useId()}-matched`;
  const partialHeadingId = `${useId()}-partial`;
  const candidateHeadingId = `${useId()}-candidates`;
  const sentinelRef = useInfiniteScrollSentinel<HTMLDivElement>({
    hasNextPage,
    isFetchingNextPage,
    fetchNextPage,
  });

  const requestKey = [
    query,
    projectId ?? null,
    mode,
    debug,
    folderId ?? null,
    folderScope,
    tagField ?? null,
    tagValue ?? null,
    faceCountMin ?? null,
    faceCountMax ?? null,
    hasReviewPending ?? null,
    hasUnnamedPeople ?? null,
  ].join("|");

  useEffect(() => {
    setCancelled(false);
  }, [requestKey]);

  useEffect(() => {
    if (!isLoading) {
      setElapsedSeconds(0);
      return;
    }
    const startedAt = Date.now();
    const timer = window.setInterval(() => {
      setElapsedSeconds(Math.floor((Date.now() - startedAt) / 1000));
    }, 500);
    return () => window.clearInterval(timer);
  }, [isLoading, requestKey]);

  const loadedItems = useMemo(() => {
    const loaded = data?.pages.flatMap((page) => page.items) ?? [];
    const uniqueByPhotoId = new Map<number, SearchResultItem>();
    for (const item of loaded) {
      if (!uniqueByPhotoId.has(item.photo_id)) {
        uniqueByPhotoId.set(item.photo_id, item);
      }
    }
    return Array.from(uniqueByPhotoId.values());
  }, [data]);
  const allItems = useMemo(
    () => loadedItems.filter(
      (item) => !deletedResultKeys.has(`${projectId ?? "none"}:${item.photo_id}`),
    ),
    [deletedResultKeys, loadedItems, projectId],
  );
  // Photos deleted in this session do not count towards what was found.
  const removedCount = loadedItems.length - allItems.length;
  const firstPage = data?.pages[0];
  const reported = useMemo(() => {
    if (!firstPage) return undefined;
    return {
      ...firstPage,
      total: Math.max(0, firstPage.total - removedCount),
      matched_count: firstPage.matched_count == null ? undefined : Math.max(0, firstPage.matched_count - removedCount),
    };
  }, [firstPage, removedCount]);
  const debugPayload = firstPage?.debug;
  const groups = useMemo(() => buildResultGroups(reported, allItems), [reported, allItems]);
  const status = describeSearchStatus(reported, allItems.length);
  const explanation = useMemo(
    () => buildSearchExplanation(firstPage?.interpretation),
    [firstPage?.interpretation],
  );
  const warnings = firstPage?.warnings ?? [];

  function handleDeleted(photoId: number) {
    setDeletedResultKeys((current) => {
      const next = new Set(current);
      next.add(`${projectId ?? "none"}:${photoId}`);
      return next;
    });
    setPreviewItem(null);
  }

  function handleExport() {
    const payload = buildExportJson({
      query,
      projectId,
      mode,
      allItems,
      total: reported?.total ?? 0,
      debugPayload,
    });
    const safeQuery = query.replace(/[^\w\u4e00-\u9fa5]/g, "_").slice(0, 40);
    downloadJson(payload, `search_debug_${safeQuery}_${Date.now()}.json`);
  }

  if (cancelled) {
    return (
      <div
        className="flex flex-col items-center justify-center gap-3 py-20 text-center"
        role="status"
      >
        <SearchX className="h-8 w-8 text-mute" aria-hidden="true" />
        <p className="text-body-sm text-ink">已取消搜索</p>
        <p className="text-caption-md text-mute">查询与筛选已保留，可以直接重试。</p>
        <div className="flex flex-wrap items-center justify-center gap-2">
          <button
            type="button"
            onClick={() => {
              setCancelled(false);
              refetch();
            }}
            className={QUIET_BUTTON}
          >
            <RefreshCw className="h-3.5 w-3.5" aria-hidden="true" />
            重试
          </button>
          <button type="button" onClick={() => onEditQuery?.()} className={QUIET_BUTTON}>
            <PencilLine className="h-3.5 w-3.5" aria-hidden="true" />
            修改查询
          </button>
        </div>
      </div>
    );
  }

  if (isLoading) {
    const label = query ? `“${query}”` : "标签筛选";
    return (
      <div className="space-y-4" role="status" aria-live="polite">
        <div>
          <h2 className="text-body-md font-semibold text-ink [overflow-wrap:anywhere]">{label}</h2>
          <p className="mt-1 text-caption-md text-mute">
            正在搜索{elapsedSeconds > 0 ? `，已等待 ${elapsedSeconds} 秒` : "…"}
            {elapsedSeconds >= 3 ? "，可以取消后重试" : ""}
          </p>
        </div>
        <MasonryGrid
          items={SKELETON_ASPECTS.map((_, index) => index)}
          getKey={(index) => index}
          getItemHeight={(index) => SKELETON_ASPECTS[index]}
          renderItem={(index) => (
            <div
              className="animate-pulse rounded-md bg-secondary-bg"
              style={{ aspectRatio: String(1 / SKELETON_ASPECTS[index]) }}
            />
          )}
        />
        {elapsedSeconds >= 3 ? (
          <div className="flex flex-wrap items-center gap-2">
            <button
              type="button"
              onClick={() => {
                cancel?.();
                setCancelled(true);
              }}
              className={QUIET_BUTTON}
            >
              取消搜索
            </button>
            <button type="button" onClick={() => onEditQuery?.()} className={QUIET_BUTTON}>
              <PencilLine className="h-3.5 w-3.5" aria-hidden="true" />
              修改查询
            </button>
          </div>
        ) : null}
      </div>
    );
  }

  if (isError && !data) {
    return (
      <div
        className="flex flex-col items-center justify-center gap-3 py-20 text-center"
        role="alert"
      >
        <SearchX className="h-8 w-8 text-mute" aria-hidden="true" />
        <p className="text-body-sm text-ink">搜索失败：{error instanceof Error ? error.message : "未知错误"}</p>
        <p className="text-caption-md text-mute">查询与筛选已保留，可以直接重试。</p>
        <button type="button" onClick={() => refetch()} className={QUIET_BUTTON}>
          <RefreshCw className="h-3.5 w-3.5" aria-hidden="true" />
          重试
        </button>
      </div>
    );
  }

  const emptyMessage = describeEmptyResult(reported);
  const emptyHint =
    reported?.counts_exact === false
      ? "可以放宽或改写查询，在更大的范围里找。"
      : "换个说法，或减少条件再试。";

  return (
    <div className="space-y-4">
      <header className="space-y-2">
        <div className="flex flex-wrap items-center gap-x-3 gap-y-2">
          {scope}
          {/* An empty result states its reason once, in the empty block below. */}
          {status.message && allItems.length > 0 ? (
            <p
              role="status"
              className={
                status.tone === "notice"
                  ? "flex min-w-0 items-center gap-1.5 text-body-sm text-warning [overflow-wrap:anywhere]"
                  : "min-w-0 text-body-sm text-ink [overflow-wrap:anywhere]"
              }
            >
              {status.tone === "notice" ? (
                <AlertTriangle className="h-3.5 w-3.5 shrink-0" aria-hidden="true" />
              ) : null}
              <span>{status.message}</span>
            </p>
          ) : null}
          {status.detail ? <span className="text-caption-md text-mute">{status.detail}</span> : null}
          <div className="ml-auto flex flex-wrap items-center gap-2">
            {explanation ? (
              <ConditionExplanationToggle
                open={explanationOpen}
                onToggle={() => setExplanationOpen((open) => !open)}
                panelId={explanationPanelId}
                problemCount={explanation.unbound.length}
              />
            ) : null}
            {canDebug && onDebugChange ? (
              <button
                type="button"
                onClick={() => onDebugChange(!debug)}
                aria-pressed={debug}
                title="检索模式与搜索追踪，供排查使用"
                className={QUIET_BUTTON}
              >
                调试
              </button>
            ) : null}
          </div>
        </div>

        {explanationOpen && explanation ? (
          <div id={explanationPanelId}>
            <ConditionExplanationPanel
              explanation={explanation}
              projectId={projectId ?? null}
              onEditQuery={() => onEditQuery?.()}
            />
          </div>
        ) : null}
      </header>

      {debug ? (
        <div className="space-y-2 rounded-md border border-warning/40 bg-warning/10 p-2 text-warning">
          <div className="flex flex-wrap items-center gap-2">
            {onModeChange ? (
              <label className="flex items-center gap-1.5 text-caption-md">
                检索模式
                <select
                  value={mode}
                  onChange={(event) => onModeChange(event.target.value as SearchMode)}
                  className="h-8 rounded-sm border border-warning/30 bg-canvas/80 px-2 text-caption-md text-warning focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-focus-outer"
                >
                  {MODE_OPTIONS.map((option) => (
                    <option key={option.value} value={option.value}>
                      {option.label}
                    </option>
                  ))}
                </select>
              </label>
            ) : null}
            <button type="button" onClick={handleExport} className={QUIET_BUTTON}>
              <Download className="h-3.5 w-3.5" aria-hidden="true" />
              导出 JSON
            </button>
          </div>
        </div>
      ) : null}

      {debug && debugPayload ? <SearchDebugPanel payload={debugPayload} /> : null}

      {warnings.length > 0 ? (
        <ul className="space-y-0.5 text-caption-md text-mute">
          {warnings.map((warning) => (
            <li key={warning}>{warning}</li>
          ))}
        </ul>
      ) : null}

      {allItems.length === 0 ? (
        <div className="flex flex-col items-center justify-center gap-3 py-20 text-center">
          <div className="flex h-20 w-20 items-center justify-center rounded-full bg-secondary-bg">
            <SearchX className="h-9 w-9 text-stone" aria-hidden="true" />
          </div>
          <p className="text-heading-md font-semibold text-ink" role="status">
            {emptyMessage}
          </p>
          <p className="text-body-sm text-mute">{emptyHint}</p>
          <button type="button" onClick={() => onEditQuery?.()} className={QUIET_BUTTON}>
            <PencilLine className="h-3.5 w-3.5" aria-hidden="true" />
            修改查询
          </button>
        </div>
      ) : groups.length === 0 ? (
        <SearchResultMasonry items={allItems} debug={debug} onPreview={setPreviewItem} />
      ) : (
        groups.map((group) => (
          <ResultGroupSection
            key={group.key}
            group={group}
            headingId={
              group.key === "matched"
                ? matchedHeadingId
                : group.key === "partial_match"
                  ? partialHeadingId
                  : candidateHeadingId
            }
            debug={debug}
            onPreview={setPreviewItem}
          />
        ))
      )}

      {previewItem ? (
        <SearchPhotoLightbox
          item={previewItem}
          projectId={projectId}
          explanation={explanation}
          onDeleted={() => handleDeleted(previewItem.photo_id)}
          onClose={() => setPreviewItem(null)}
        />
      ) : null}

      <div ref={sentinelRef} className="h-4" />

      {isFetchingNextPage ? (
        <div className="flex items-center justify-center gap-2 py-6 text-mute" role="status">
          <Loader2 className="h-5 w-5 animate-spin motion-reduce:animate-none" aria-hidden="true" />
          <span className="text-caption-md">正在加载更多…</span>
        </div>
      ) : null}

      {isFetchNextPageError ? (
        <div
          className="flex flex-wrap items-center justify-center gap-3 py-4 text-caption-md text-danger"
          role="alert"
        >
          <span>加载更多失败，已加载的照片仍在。</span>
          <button
            type="button"
            onClick={() => fetchNextPage({ cancelRefetch: false })}
            className={QUIET_BUTTON}
          >
            重试
          </button>
        </div>
      ) : null}
    </div>
  );
}
