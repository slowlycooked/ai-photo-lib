import { useMemo } from "react";
import { useQuery } from "@tanstack/react-query";
import { AlertCircle, Loader2, X } from "lucide-react";
import { api } from "@/api";
import type { SearchResultItem } from "@/api/types";
import { queryKeys } from "@/api/queryKeys";
import { PhotoInspector } from "@/features/photos/PhotoInspector";
import { SearchMatchEvidence } from "@/components/search/SearchMatchEvidence";
import { buildPhotoEvidence, type SearchExplanation } from "@/lib/searchViewModel";

interface SearchResultInspectorProps {
  item: SearchResultItem;
  projectId: number | null | undefined;
  /** 当前查询的条件解释，用于命名匹配依据里的条件 */
  explanation?: SearchExplanation | null;
  onClose: () => void;
  onDeleted?: (photoId: number) => void;
  onPrev?: () => void;
  onNext?: () => void;
  hasPrev?: boolean;
  hasNext?: boolean;
}

/**
 * 搜索结果的非模态详情：按 photo_id 取详情，概览顶部展示匹配依据。
 */
export function SearchResultInspector({
  item,
  projectId,
  explanation,
  onClose,
  onDeleted,
  onPrev,
  onNext,
  hasPrev,
  hasNext,
}: SearchResultInspectorProps) {
  const { data: photo, isLoading, isError } = useQuery({
    queryKey: queryKeys.projectPhotoDetail(projectId ?? null, item.photo_id),
    queryFn: ({ signal }) => api.projectPhotos.get(projectId!, item.photo_id, signal),
    enabled: projectId != null,
    staleTime: 30_000,
  });
  const evidence = useMemo(() => buildPhotoEvidence(item, explanation ?? null), [item, explanation]);

  if (isLoading || !photo) {
    return (
      <aside
        aria-label="照片详情"
        className="flex min-h-0 flex-shrink-0 items-center justify-center gap-2 border-l border-hairline bg-canvas text-mute"
        style={{ width: "clamp(360px, 26vw, 420px)" }}
      >
        {isError ? (
          <>
            <AlertCircle className="h-5 w-5 text-danger" aria-hidden="true" />
            <span className="text-body-sm text-danger">无法加载照片详情</span>
            <button
              type="button"
              onClick={onClose}
              className="ml-2 flex h-8 w-8 items-center justify-center rounded-md hover:bg-secondary-bg"
              aria-label="关闭详情"
            >
              <X className="h-4 w-4" />
            </button>
          </>
        ) : (
          <>
            <Loader2 className="h-5 w-5 animate-spin motion-reduce:animate-none" aria-hidden="true" />
            <span className="text-body-sm">正在加载照片详情…</span>
          </>
        )}
      </aside>
    );
  }

  return (
    <PhotoInspector
      photo={photo}
      onClose={onClose}
      onDeleted={onDeleted}
      onPrev={onPrev}
      onNext={onNext}
      hasPrev={hasPrev}
      hasNext={hasNext}
      extraSection={
        <SearchMatchEvidence rows={evidence} matchedTags={item.matched_tags ?? []} />
      }
    />
  );
}
