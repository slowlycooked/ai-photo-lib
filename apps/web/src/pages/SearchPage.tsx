import { useEffect, useMemo, useRef, useState } from "react";
import { PageShell } from "@/app/PageShell";
import { Bookmark, X } from "lucide-react";
import { useSearchParams } from "react-router-dom";
import {
  deleteSavedSearch,
  listSavedSearches,
  saveCurrentSearch,
} from "@/lib/savedSearches";
import { SearchResultGrid } from "@/components/SearchResultGrid";
import { SearchInput } from "@/components/search/SearchInput";
import { SearchScopeChips, type ScopeChip } from "@/components/search/SearchScopeChips";
import { useProjectContext } from "@/contexts/ProjectContext";
import { useAuth } from "@/contexts/AuthContext";
import { canManageProjects } from "@/lib/permissions";
import type { FolderScope, SearchMode, TagField } from "@/api/types";

const TAG_FIELD_LABELS: Record<string, string> = {
  scene_tags: "场景标签",
  object_tags: "物体标签",
  activity_tags: "活动标签",
  quality_tags: "质量标签",
  search_keywords: "搜索关键词",
  location_clues: "位置线索",
};

const SEARCH_MODES: SearchMode[] = ["auto", "keyword", "vector", "hybrid"];
/** Filters that stay when a new sentence replaces the previous one. */
const KEPT_FILTER_KEYS = [
  "folder_id",
  "folder_scope",
  "face_count_min",
  "face_count_max",
  "has_review_pending",
  "has_unnamed_people",
] as const;

const EXAMPLE_QUERY = "2019 年我和苗苗在海边放风筝";

function parseMode(value: string | null): SearchMode {
  return SEARCH_MODES.includes(value as SearchMode) ? (value as SearchMode) : "auto";
}

function parseCount(value: string | null): number | null {
  const parsed = Number(value);
  return value != null && value !== "" && Number.isInteger(parsed) && parsed >= 0 ? parsed : null;
}

function parseFlag(value: string | null): boolean | null {
  if (value === "true") return true;
  if (value === "false") return false;
  return null;
}

/** Line breaks and repeated spaces of a pasted sentence become one space. */
function normalizeQuery(text: string): string {
  return text.replace(/\s+/g, " ").trim();
}

/**
 * Desktop search: a wide box for whole sentences, then the scope and status
 * of the search above the photos. The URL (`/search?q=…` plus the filter
 * parameters) is the only state, so a refresh and back/forward restore it.
 */
export function SearchPage() {
  const [searchParams, setSearchParams] = useSearchParams();
  const { currentProjectId, currentProject } = useProjectContext();
  const { session } = useAuth();

  const query = searchParams.get("q") ?? "";
  const tagField = searchParams.get("tag_field") as TagField | null;
  const tagValue = searchParams.get("tag_value");
  const isTagFilter = searchParams.get("filter") === "tag" && tagField != null && tagValue != null;
  const folderId = parseCount(searchParams.get("folder_id"));
  const folderScope: FolderScope = searchParams.get("folder_scope") === "direct" ? "direct" : "subtree";
  const faceCountMin = parseCount(searchParams.get("face_count_min"));
  const faceCountMax = parseCount(searchParams.get("face_count_max"));
  const hasReviewPending = parseFlag(searchParams.get("has_review_pending"));
  const hasUnnamedPeople = parseFlag(searchParams.get("has_unnamed_people"));
  const mode = parseMode(searchParams.get("mode"));

  const [input, setInput] = useState(query);
  const [debug, setDebug] = useState(false);
  const inputRef = useRef<HTMLTextAreaElement>(null);
  const resultsScrollRef = useRef<HTMLDivElement | null>(null);
  const hasResults = query.length > 0 || isTagFilter;
  const [savedTick, setSavedTick] = useState(0);
  const [savedNotice, setSavedNotice] = useState<string | null>(null);
  const savedList = useMemo(
    () => listSavedSearches(currentProjectId),
    // eslint-disable-next-line react-hooks/exhaustive-deps
    [currentProjectId, savedTick],
  );

  function handleSaveSearch() {
    const name = (
      isTagFilter
        ? `${TAG_FIELD_LABELS[tagField as string] ?? tagField}：${tagValue}`
        : query
    ).slice(0, 24);
    const next = saveCurrentSearch(currentProjectId, name || "未命名", searchParams.toString());
    setSavedNotice(`已保存「${next[0]?.name ?? name}」`);
    setSavedTick((tick) => tick + 1);
  }

  function handleDeleteSaved(id: string) {
    deleteSavedSearch(id);
    setSavedTick((tick) => tick + 1);
  }

  function renderSavedSearches() {
    return (
      <>
        {savedList.map((item) => (
          <span
            key={item.id}
            className="inline-flex items-center gap-1 rounded-full border border-hairline bg-canvas py-1 pl-3 pr-1.5 text-caption-md text-ink"
          >
            <button
              type="button"
              onClick={() => setSearchParams(new URLSearchParams(item.search))}
              className="max-w-[12rem] truncate hover:text-link"
            >
              {item.name}
            </button>
            <button
              type="button"
              onClick={() => handleDeleteSaved(item.id)}
              aria-label={`删除智能相册 ${item.name}`}
              className="flex h-5 w-5 items-center justify-center rounded-full text-ash hover:bg-secondary-bg hover:text-danger"
            >
              <X className="h-3 w-3" strokeWidth={1.5} />
            </button>
          </span>
        ))}
      </>
    );
  }

  // The URL is the source of truth: arriving, going back or following a link
  // puts its query into the box.
  useEffect(() => {
    setInput(query);
  }, [query]);

  function removeParams(keys: string[]) {
    const next = new URLSearchParams(searchParams);
    for (const key of keys) {
      next.delete(key);
    }
    setSearchParams(next, { replace: true });
  }

  function handleSubmit() {
    const next = normalizeQuery(input);
    if (!next) return;
    const params = new URLSearchParams();
    params.set("q", next);
    // A new sentence keeps the scope; it replaces a tag filter.
    for (const key of KEPT_FILTER_KEYS) {
      const value = searchParams.get(key);
      if (value != null) {
        params.set(key, value);
      }
    }
    if (mode !== "auto") {
      params.set("mode", mode);
    }
    setSearchParams(params);
  }

  function handleClear() {
    setInput("");
    if (hasResults) {
      setSearchParams({});
    }
    inputRef.current?.focus();
  }

  function focusSearch() {
    const node = inputRef.current;
    if (!node) return;
    node.focus();
    if (typeof node.scrollIntoView === "function") {
      node.scrollIntoView({ block: "nearest" });
    }
  }

  function changeMode(next: SearchMode) {
    const params = new URLSearchParams(searchParams);
    if (next === "auto") {
      params.delete("mode");
    } else {
      params.set("mode", next);
    }
    setSearchParams(params, { replace: true });
  }

  const chips: ScopeChip[] = [];
  chips.push({
    key: "project",
    label: `项目「${currentProject?.name ?? (currentProjectId != null ? `#${currentProjectId}` : "未选择")}」`,
  });
  if (isTagFilter) {
    chips.push({
      key: "tag",
      label: `${TAG_FIELD_LABELS[tagField as string] ?? tagField}：${tagValue}`,
      onRemove: () => removeParams(["filter", "tag_field", "tag_value"]),
    });
  }
  if (folderId != null) {
    chips.push({
      key: "folder",
      label: `目录 #${folderId}${folderScope === "direct" ? "（仅该目录）" : "（含子目录）"}`,
      onRemove: () => removeParams(["folder_id", "folder_scope"]),
    });
  }
  if (faceCountMin != null) {
    chips.push({
      key: "face_count_min",
      label: `人数不少于 ${faceCountMin}`,
      onRemove: () => removeParams(["face_count_min"]),
    });
  }
  if (faceCountMax != null) {
    chips.push({
      key: "face_count_max",
      label: `人数不超过 ${faceCountMax}`,
      onRemove: () => removeParams(["face_count_max"]),
    });
  }
  if (hasReviewPending != null) {
    chips.push({
      key: "has_review_pending",
      label: hasReviewPending ? "含待审核人脸" : "不含待审核人脸",
      onRemove: () => removeParams(["has_review_pending"]),
    });
  }
  if (hasUnnamedPeople != null) {
    chips.push({
      key: "has_unnamed_people",
      label: hasUnnamedPeople ? "含未命名人物" : "不含未命名人物",
      onRemove: () => removeParams(["has_unnamed_people"]),
    });
  }

  return (
    <PageShell scrollRef={resultsScrollRef} className="mx-auto max-w-[1440px] space-y-5 px-4 py-5 sm:px-6">
      <div className={hasResults ? "" : "mx-auto max-w-3xl pt-[10vh] space-y-4"}>
        <SearchInput
          value={input}
          onChange={setInput}
          onSubmit={handleSubmit}
          onClear={handleClear}
          inputRef={inputRef}
          autoFocus={!hasResults}
        />
        {!hasResults ? (
          <p className="text-center text-body-sm text-mute">
            可以输入一句完整的话，例如：{EXAMPLE_QUERY}
          </p>
        ) : null}
        {!hasResults && savedList.length > 0 ? (
          <div className="space-y-2 text-left">
            <p className="text-caption-md font-medium text-ink">智能相册</p>
            <div className="flex flex-wrap gap-2">{renderSavedSearches()}</div>
          </div>
        ) : null}
      </div>

      {hasResults ? (
        <>
          <div className="flex flex-wrap items-center gap-2">
            <button
              type="button"
              onClick={handleSaveSearch}
              className="inline-flex h-8 items-center gap-1.5 rounded-sm border border-hairline px-2.5 text-caption-md font-medium text-ink hover:bg-secondary-bg"
            >
              <Bookmark className="h-3.5 w-3.5" strokeWidth={1.5} aria-hidden="true" />
              保存当前搜索
            </button>
            {renderSavedSearches()}
            {savedNotice ? (
              <span className="text-caption-md text-success" role="status">
                {savedNotice}
              </span>
            ) : null}
          </div>
          <SearchResultGrid
            query={isTagFilter ? "" : query}
            projectId={currentProjectId}
            mode={mode}
            debug={debug}
            canDebug={canManageProjects(session)}
            onDebugChange={setDebug}
            onModeChange={changeMode}
            scope={<SearchScopeChips chips={chips} />}
            onEditQuery={focusSearch}
            tagField={isTagFilter ? tagField : undefined}
            tagValue={isTagFilter ? tagValue : undefined}
            folderId={folderId}
            folderScope={folderScope}
            faceCountMin={faceCountMin}
            faceCountMax={faceCountMax}
            hasReviewPending={hasReviewPending}
            hasUnnamedPeople={hasUnnamedPeople}
            scrollRef={resultsScrollRef}
          />
        </>
      ) : null}
    </PageShell>
  );
}
