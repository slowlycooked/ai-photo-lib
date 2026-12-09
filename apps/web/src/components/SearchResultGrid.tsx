import { useMemo, useState } from "react";
import { Download, Loader2, SearchX } from "lucide-react";
import { useSearch } from "@/hooks/useSearch";
import { useInfiniteScrollSentinel } from "@/hooks/useInfiniteScrollSentinel";
import type { SearchDebugPayload, SearchMode, SearchResultItem, TagField } from "@/api/types";
import { SearchDebugPanel } from "@/components/search/SearchDebugPanel";
import { SearchV3Overview } from "@/components/search/SearchV3Overview";
import { SearchPhotoLightbox } from "@/components/search/SearchPhotoLightbox";
import { SearchResultMasonry } from "@/components/search/SearchResultMasonry";
interface SearchResultGridProps {
  query: string;
  projectId?: number | null;
  mode?: SearchMode;
  debug?: boolean;
  tagField?: TagField | null;
  tagValue?: string | null;
  faceCountMin?: number | null;
  faceCountMax?: number | null;
  hasReviewPending?: boolean | null;
  hasUnnamedPeople?: boolean | null;
}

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

interface ParseChip {
  type: string;
  value: string;
}

/** 从真实 debug 负载里提炼查询解析 chips（只展示，不可删改） */
function buildParseChips(payload: SearchDebugPayload): ParseChip[] {
  const queryPlan = payload.query_plan ?? {};
  const intent = String(queryPlan.intent ?? payload.intent ?? "").trim();
  const exact = (queryPlan.exact_terms ?? payload.exact_terms ?? []).slice(0, 6);
  const expanded = (queryPlan.expanded_terms ?? payload.expanded_terms ?? []).slice(0, 6);
  const semantic = String(
    queryPlan.semantic_query_text ?? payload.semantic_query_text ?? "",
  ).trim();

  const chips: ParseChip[] = [];
  if (intent) chips.push({ type: "意图", value: intent });
  if (exact.length) chips.push({ type: "精确词", value: exact.join(" · ") });
  if (expanded.length) chips.push({ type: "扩展词", value: expanded.join(" · ") });
  if (semantic && semantic !== payload.original_query) {
    chips.push({ type: "语义文本", value: semantic });
  }
  return chips;
}

export function SearchResultGrid({
  query,
  projectId,
  mode = "hybrid",
  debug = false,
  tagField,
  tagValue,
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
  } = useSearch(query, projectId ?? null, {
    mode,
    debug,
    tagField,
    tagValue,
    faceCountMin,
    faceCountMax,
    hasReviewPending,
    hasUnnamedPeople,
  });

  const [previewItem, setPreviewItem] = useState<SearchResultItem | null>(null);
  const [deletedResultKeys, setDeletedResultKeys] = useState<Set<string>>(() => new Set());
  const sentinelRef = useInfiniteScrollSentinel<HTMLDivElement>({
    hasNextPage,
    isFetchingNextPage,
    fetchNextPage,
  });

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
  const total = Math.max(
    0,
    (data?.pages[0]?.total ?? 0) - (loadedItems.length - allItems.length),
  );
  const debugPayload = data?.pages[0]?.debug;
  // V3 groups its results: complete matches first, then possible matches.
  const firstPage = data?.pages[0];
  const isV3 = firstPage?.search_version === "v3";
  const matchedItems = useMemo(
    () => (isV3 ? allItems.filter((item) => item.match_group !== "partial_match") : allItems),
    [allItems, isV3],
  );
  const partialItems = useMemo(
    () => (isV3 ? allItems.filter((item) => item.match_group === "partial_match") : []),
    [allItems, isV3],
  );

  function handleDeleted(photoId: number) {
    setDeletedResultKeys((current) => {
      const next = new Set(current);
      next.add(`${projectId ?? "none"}:${photoId}`);
      return next;
    });
    setPreviewItem(null);
  }

  if (isLoading) {
    return (
      <div className="flex flex-col items-center justify-center py-24 gap-3 text-mute">
        <Loader2 className="w-8 h-8 animate-spin" />
        <p className="text-body-sm">搜索中…</p>
      </div>
    );
  }

  if (isError) {
    return (
      <div className="flex flex-col items-center justify-center py-24 gap-3 text-mute">
        <SearchX className="w-8 h-8" />
        <p className="text-body-sm">搜索失败：{(error as Error).message}</p>
      </div>
    );
  }

  if (allItems.length === 0) {
    return (
      <div className="space-y-4">
        {debug && debugPayload && <SearchDebugPanel payload={debugPayload} />}
        <SearchV3Overview response={firstPage} />
        <div className="flex flex-col items-center justify-center py-24 gap-4 text-mute">
          <div className="w-20 h-20 rounded-full bg-secondary-bg flex items-center justify-center">
            <SearchX className="w-9 h-9 text-stone" />
          </div>
          <div className="text-center">
            <p className="text-heading-md font-semibold text-ink">
              {isV3 ? "没有找到与查询相关的照片" : "没有找到匹配的照片"}
            </p>
            <p className="text-body-sm text-mute mt-1">
              试试其他关键词，或确认已完成 AI 分析
            </p>
          </div>
        </div>
      </div>
    );
  }

  function handleExport() {
    const data = buildExportJson({ query, projectId, mode, allItems, total, debugPayload });
    const safeQuery = query.replace(/[^\w\u4e00-\u9fa5]/g, "_").slice(0, 40);
    downloadJson(data, `search_debug_${safeQuery}_${Date.now()}.json`);
  }

  return (
    <div className="space-y-4">
      {debug && debugPayload && <SearchDebugPanel payload={debugPayload} />}
      <SearchV3Overview response={firstPage} />

      {!isV3 && debugPayload && buildParseChips(debugPayload).length > 0 && (
        <div className="flex flex-wrap items-center gap-2" aria-label="AI 查询解析">
          <span className="text-caption-md text-ash">AI 解析：</span>
          {buildParseChips(debugPayload).map((chip) => (
            <span
              key={chip.type}
              className="inline-flex items-center h-[26px] px-2.5 rounded-sm bg-accent-tint text-[#14444f] text-caption-md font-medium"
              title={chip.value}
            >
              <span className="text-[#14444f]/70 mr-1.5">{chip.type}</span>
              <span className="max-w-[280px] truncate">{chip.value}</span>
            </span>
          ))}
        </div>
      )}

      <div className="flex items-center justify-between gap-3">
        <p className="text-body-sm text-mute">
          {query && <>「{query}」</>}
          {isV3 ? (
            <>
              最佳匹配{" "}
              <span className="font-semibold text-ink tabular-nums" data-testid="v3-matched-count">
                {(firstPage?.matched_count ?? 0).toLocaleString()}
              </span>{" "}
              张
              {(firstPage?.partial_match_count ?? 0) > 0 && (
                <>
                  {" · "}可能相关{" "}
                  <span className="font-semibold text-ink tabular-nums">
                    {(firstPage?.partial_match_count ?? 0).toLocaleString()}
                  </span>{" "}
                  张
                </>
              )}
            </>
          ) : (
            <>
              共找到{" "}
              <span className="font-semibold text-ink tabular-nums">{total.toLocaleString()}</span> 张照片
            </>
          )}
          {allItems.length < total && (
            <span className="text-caption-md text-ash">（已加载 {allItems.length} 张）</span>
          )}
        </p>
        {debug && (
          <button
            onClick={handleExport}
            className="flex items-center gap-1.5 h-7 px-2.5 rounded-sm border border-hairline text-caption-md text-mute hover:text-ink hover:border-ash transition-colors"
            title="导出搜索参数与结果为 JSON"
          >
            <Download className="w-3.5 h-3.5" />
            导出 JSON
          </button>
        )}
      </div>

      {isV3 && matchedItems.length > 0 && (
        <h3 className="text-body-sm font-semibold text-ink" data-testid="v3-group-matched">最佳匹配</h3>
      )}
      <SearchResultMasonry
        items={isV3 ? matchedItems : allItems}
        debug={debug}
        onPreview={setPreviewItem}
      />
      {isV3 && partialItems.length > 0 && (
        <>
          <div className="flex items-center justify-between gap-3">
            <h3 className="text-body-sm font-semibold text-ink" data-testid="v3-group-partial">
              {matchedItems.length > 0 ? "其他可能相关的照片" : "可能相关的照片"}
            </h3>
            <span className="text-caption-md text-mute">部分条件无法确认</span>
          </div>
          <SearchResultMasonry items={partialItems} debug={debug} onPreview={setPreviewItem} />
        </>
      )}

      {previewItem && (
        <SearchPhotoLightbox
          item={previewItem}
          projectId={projectId}
          onDeleted={() => handleDeleted(previewItem.photo_id)}
          onClose={() => setPreviewItem(null)}
        />
      )}

      <div ref={sentinelRef} className="h-4" />

      {isFetchingNextPage && (
        <div className="flex justify-center py-6">
          <Loader2 className="w-5 h-5 animate-spin text-mute" />
        </div>
      )}
    </div>
  );
}
