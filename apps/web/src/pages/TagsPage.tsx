import { useQuery } from "@tanstack/react-query";
import { useMemo, useState } from "react";
import { useNavigate } from "react-router-dom";
import { ArrowDownWideNarrow, ArrowUpWideNarrow, Loader2, Search, Tag, AlertCircle, TrendingUp, X } from "lucide-react";
import { api, type TagCount } from "@/api";
import type { TagField } from "@/api/types";
import { queryKeys } from "@/api/queryKeys";
import { useProjectContext } from "@/contexts/ProjectContext";
import { PageShell } from "@/app/PageShell";
import { TagCloud } from "@/components/tag-cloud/TagCloud";
import { CLOUD_LIMIT, mergeTopTags } from "@/components/tag-cloud/cloudLayout";

const SECTIONS = [
  { key: "scene_tags" as const, label: "场景标签", color: "bg-accent/10 text-accent hover:bg-accent/20" },
  { key: "object_tags" as const, label: "物体标签", color: "bg-success/10 text-success hover:bg-success/20" },
  { key: "activity_tags" as const, label: "活动标签", color: "bg-purple-500/10 text-purple-300 hover:bg-purple-500/20" },
  { key: "quality_tags" as const, label: "质量标签", color: "bg-warning/10 text-warning hover:bg-warning/20" },
  { key: "search_keywords" as const, label: "搜索关键词", color: "bg-primary/10 text-link hover:bg-primary/20" },
] as const;

const INITIAL_TAGS_PER_SECTION = 30;

function TagChip({
  tag,
  count,
  color,
  onClick,
}: {
  tag: string;
  count: number;
  color: string;
  onClick: () => void;
}) {
  return (
    <button
      onClick={onClick}
      className={[
        "inline-flex items-center gap-1.5 px-3 py-1.5 rounded-full text-caption-md font-medium transition-colors cursor-pointer",
        color,
      ].join(" ")}
    >
      {tag}
      <span className="opacity-60 text-caption-sm tabular-nums">{count}</span>
    </button>
  );
}

type SectionKey = (typeof SECTIONS)[number]["key"];
type SectionFilter = "all" | SectionKey;

function TagSection({
  title,
  tags,
  color,
  sectionKey,
  onTagClick,
  forceExpanded = false,
}: {
  title: string;
  tags: TagCount[];
  color: string;
  sectionKey: SectionKey;
  onTagClick: (field: SectionKey, tag: string) => void;
  forceExpanded?: boolean;
}) {
  const [expanded, setExpanded] = useState(false);
  if (tags.length === 0) return null;
  const visibleTags = expanded || forceExpanded ? tags : tags.slice(0, INITIAL_TAGS_PER_SECTION);
  const hiddenCount = tags.length - visibleTags.length;

  return (
    <section className="space-y-3">
      <div className="flex items-center gap-2">
        <Tag className="w-4 h-4 text-mute" />
        <h2 className="text-body-sm font-semibold text-ink">{title}</h2>
        <span className="text-caption-sm text-mute">{tags.length} 个</span>
      </div>
      <div className="flex flex-wrap gap-2">
        {visibleTags.map(({ tag, count }) => (
          <TagChip
            key={tag}
            tag={tag}
            count={count}
            color={color}
            onClick={() => onTagClick(sectionKey, tag)}
          />
        ))}
      </div>
      {tags.length > INITIAL_TAGS_PER_SECTION && (
        <button
          type="button"
          onClick={() => setExpanded((value) => !value)}
          className="text-body-sm font-medium text-link hover:text-link/80 transition-colors"
        >
          {expanded ? "收起" : `展开其余 ${hiddenCount} 个`}
        </button>
      )}
    </section>
  );
}

export function TagsPage() {
  const navigate = useNavigate();
  const { currentProjectId } = useProjectContext();
  const [search, setSearch] = useState("");
  const [activeSection, setActiveSection] = useState<SectionFilter>("all");
  const [sortAscending, setSortAscending] = useState(false);
  const [cloudOpen, setCloudOpen] = useState(true);
  const { data, isLoading, isError } = useQuery({
    queryKey: queryKeys.tags(currentProjectId),
    queryFn: ({ signal }) => currentProjectId !== null ? api.projectSearch.tags(currentProjectId, signal) : Promise.resolve(null),
    enabled: currentProjectId !== null,
    staleTime: 5 * 60_000,
    gcTime: 30 * 60_000,
  });

  const cloudItems = useMemo(() => mergeTopTags(data, undefined, CLOUD_LIMIT), [data]);
  const normalizedSearch = search.trim().toLowerCase();
  const filterTags = (tags: TagCount[]) =>
    [...tags]
      .filter(({ tag }) => !normalizedSearch || tag.toLowerCase().includes(normalizedSearch))
      .sort((a, b) => (sortAscending ? a.count - b.count : b.count - a.count));
  const visibleSections = SECTIONS.filter(
    ({ key }) => activeSection === "all" || activeSection === key,
  );
  const visibleTagCount = data
    ? visibleSections.reduce((sum, { key }) => sum + filterTags(data[key]).length, 0)
    : 0;

  const handleTagClick = (field: TagField, tag: string) => {
    navigate(
      `/search?filter=tag&tag_field=${field}&tag_value=${encodeURIComponent(tag)}`,
    );
  };

  const totalTags = data
    ? SECTIONS.reduce((sum, s) => sum + data[s.key].length, 0)
    : 0;

  return (
    <PageShell className="max-w-[1440px] mx-auto px-4 sm:px-6 py-6 space-y-8">
      <header className="space-y-4">
        <div className="flex flex-wrap items-baseline justify-between gap-2">
          <h1 className="text-heading-md font-semibold text-ink">标签浏览</h1>
          {data && (
            <p className="text-body-sm text-mute">
              共 {totalTags} 种标签
              {activeSection !== "all" || normalizedSearch ? `，当前显示 ${visibleTagCount} 个` : ""}
            </p>
          )}
        </div>

        <div className="flex flex-wrap items-center gap-2">
          <div className="relative">
            <Search
              className="pointer-events-none absolute left-2.5 top-1/2 h-4 w-4 -translate-y-1/2 text-ash"
              strokeWidth={1.5}
              aria-hidden="true"
            />
            <input
              type="search"
              value={search}
              onChange={(event) => setSearch(event.target.value)}
              placeholder="查找标签"
              aria-label="查找标签"
              className="h-9 w-56 rounded-sm border border-hairline bg-canvas pl-8 pr-8 text-body-sm text-ink placeholder:text-ash focus:outline-none focus:ring-2 focus:ring-focus-outer"
            />
            {search && (
              <button
                type="button"
                onClick={() => setSearch("")}
                className="absolute right-2 top-1/2 flex h-6 w-6 -translate-y-1/2 items-center justify-center rounded-full text-ash hover:bg-secondary-bg hover:text-ink"
                aria-label="清除标签搜索"
              >
                <X className="h-3.5 w-3.5" strokeWidth={1.5} />
              </button>
            )}
          </div>

          <div className="flex flex-wrap items-center gap-1" aria-label="标签类别">
            {([
              { key: "all" as const, label: "全部" },
              ...SECTIONS.map(({ key, label }) => ({ key, label })),
            ]).map(({ key, label }) => (
              <button
                key={key}
                type="button"
                onClick={() => setActiveSection(key)}
                aria-pressed={activeSection === key}
                className={[
                  "h-9 rounded-sm px-3 text-caption-md font-medium transition-colors",
                  activeSection === key
                    ? "bg-secondary-bg text-ink"
                    : "text-mute hover:bg-secondary-bg/60 hover:text-ink",
                ].join(" ")}
              >
                {label}
              </button>
            ))}
          </div>

          <button
            type="button"
            onClick={() => setSortAscending((value) => !value)}
            className="inline-flex h-9 items-center gap-1.5 rounded-sm border border-hairline px-3 text-caption-md font-medium text-ink hover:bg-secondary-bg"
            aria-label={sortAscending ? "按数量从低到高排序" : "按数量从高到低排序"}
            title={sortAscending ? "按数量从低到高排序" : "按数量从高到低排序"}
          >
            {sortAscending ? (
              <ArrowUpWideNarrow className="h-4 w-4" strokeWidth={1.5} />
            ) : (
              <ArrowDownWideNarrow className="h-4 w-4" strokeWidth={1.5} />
            )}
            数量
          </button>
        </div>
      </header>

      {isLoading && (
        <div className="flex flex-col items-center justify-center py-24 gap-3 text-mute">
          <Loader2 className="w-8 h-8 animate-spin" />
          <p className="text-body-sm">加载标签中…</p>
        </div>
      )}

      {isError && (
        <div className="flex flex-col items-center justify-center py-24 gap-3 text-mute">
          <AlertCircle className="w-8 h-8" />
          <p className="text-body-sm">无法加载标签，请检查 API 服务</p>
        </div>
      )}

      {data && totalTags === 0 && (
        <div className="flex flex-col items-center justify-center py-24 gap-4 text-mute">
          <div className="w-20 h-20 rounded-full bg-secondary-bg flex items-center justify-center">
            <Tag className="w-9 h-9 text-stone" />
          </div>
          <div className="text-center">
            <p className="text-heading-md font-semibold text-ink">还没有标签</p>
            <p className="text-body-sm text-mute mt-1">先在「任务」页面启动 AI 分析，标签将自动生成</p>
          </div>
        </div>
      )}

      {data && activeSection === "all" && !normalizedSearch && cloudItems.length > 0 && (
        <section className="space-y-3" aria-labelledby="tag-cloud-heading">
          <div className="flex items-center gap-2">
            <TrendingUp className="w-4 h-4 text-mute" />
            <h2 id="tag-cloud-heading" className="text-body-sm font-semibold text-ink">
              热门标签
            </h2>
            <span className="text-caption-sm text-mute">
              按照片数排序的前 {cloudItems.length} 个，点击浏览
            </span>
            <button
              type="button"
              onClick={() => setCloudOpen((value) => !value)}
              className="ml-auto text-caption-sm text-mute hover:text-ink"
              aria-expanded={cloudOpen}
            >
              {cloudOpen ? "收起" : "展开"}
            </button>
          </div>
          {cloudOpen && (
            <div className="rounded-lg border border-hairline bg-canvas px-4 py-5 sm:px-8 sm:py-6">
              <TagCloud items={cloudItems} onTagClick={handleTagClick} />
            </div>
          )}
        </section>
      )}

      {data &&
        visibleSections.map(({ key, label, color }) => (
          <TagSection
            key={`${currentProjectId}:${key}`}
            title={label}
            tags={filterTags(data[key])}
            color={color}
            sectionKey={key}
            onTagClick={handleTagClick}
            forceExpanded={Boolean(normalizedSearch)}
          />
        ))}

      {data && visibleTagCount === 0 && (
        <div className="flex flex-col items-center justify-center gap-3 py-16 text-center text-mute">
          <Search className="h-8 w-8" strokeWidth={1.5} aria-hidden="true" />
          <p className="text-body-sm">没有找到匹配的标签</p>
          <button
            type="button"
            onClick={() => {
              setSearch("");
              setActiveSection("all");
            }}
            className="text-caption-md font-medium text-link hover:text-link-pressed"
          >
            清除筛选
          </button>
        </div>
      )}
    </PageShell>
  );
}
