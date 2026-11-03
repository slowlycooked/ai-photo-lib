import { useState } from "react";
import { useSearchParams } from "react-router-dom";
import { SearchResultGrid } from "@/components/SearchResultGrid";
import { SearchX, Tag } from "lucide-react";
import { useProjectContext } from "@/contexts/ProjectContext";
import type { TagField } from "@/api/types";

const TAG_FIELD_LABELS: Record<string, string> = {
  scene_tags: "场景标签",
  object_tags: "物体标签",
  activity_tags: "活动标签",
  quality_tags: "质量标签",
  search_keywords: "搜索关键词",
  location_clues: "位置线索",
};

export function SearchPage() {
  const [params] = useSearchParams();
  const query = params.get("q") ?? "";
  const filter = params.get("filter");
  const tagField = params.get("tag_field") as TagField | null;
  const tagValue = params.get("tag_value");
  const { currentProjectId } = useProjectContext();
  const [showParse, setShowParse] = useState(false);

  const isTagFilter = filter === "tag" && tagField != null && tagValue != null;

  if (!query && !isTagFilter) {
    return (
      <main className="max-w-[1440px] mx-auto px-4 sm:px-6 py-24 flex flex-col items-center gap-4 text-mute">
        <SearchX className="w-10 h-10" strokeWidth={1.5} />
        <p className="text-body-sm">在顶部搜索框输入关键词开始搜索</p>
      </main>
    );
  }

  return (
    <main className="max-w-[1440px] mx-auto px-4 sm:px-6 py-6 space-y-5">
      {isTagFilter ? (
        /* 标签筛选模式：标签 chip 条 */
        <div className="flex flex-wrap items-center gap-2.5">
          <Tag className="w-4 h-4 text-mute flex-shrink-0" strokeWidth={1.5} />
          <span className="text-body-sm text-mute">
            {tagField ? TAG_FIELD_LABELS[tagField] ?? tagField : "标签"}
          </span>
          <span className="inline-flex items-center h-7 px-2.5 rounded-sm bg-accent-tint text-accent text-body-sm font-medium">
            {tagValue}
          </span>
        </div>
      ) : (
        /* 搜索模式：查询条 + 解析开关 */
        <div className="query-strip">
          <div className="flex items-center gap-3 h-11 px-4 border border-hairline rounded-sm bg-surface-card">
            <span className="text-[16px] text-ink font-medium truncate">「{query}」</span>
            <span className="ml-auto flex items-center gap-4 flex-shrink-0">
              <span className="hidden sm:inline text-caption-md text-ash">语义模式 · 自动</span>
              <label className="flex items-center gap-1.5 text-caption-md text-mute cursor-pointer select-none">
                <input
                  type="checkbox"
                  checked={showParse}
                  onChange={(e) => setShowParse(e.target.checked)}
                  className="rounded"
                  aria-label="显示 AI 查询解析"
                />
                AI 解析
              </label>
            </span>
          </div>
        </div>
      )}

      <SearchResultGrid
        query={isTagFilter ? "" : query}
        projectId={currentProjectId}
        mode="auto"
        debug={isTagFilter ? false : showParse}
        tagField={isTagFilter ? tagField : undefined}
        tagValue={isTagFilter ? tagValue : undefined}
      />
    </main>
  );
}
