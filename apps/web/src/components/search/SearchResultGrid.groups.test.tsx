import { act, fireEvent, render, screen, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { MemoryRouter } from "react-router-dom";
import type { ReactNode } from "react";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import { stubIntersectionObserver } from "@/test/intersectionObserver";

import { SearchResultGrid } from "../SearchResultGrid";
import { SearchCard } from "./SearchCard";
import type { SearchDebugPayload, SearchResponse, SearchResultItem, SearchV3Interpretation } from "@/api/types";

const useSearchMock = vi.fn();
const masonryMock = vi.fn();

vi.mock("@/hooks/useSearch", () => ({
  useSearch: (...args: unknown[]) => useSearchMock(...args),
}));

vi.mock("@/components/search/SearchResultMasonry", () => ({
  SearchResultMasonry: (props: {
    items: SearchResultItem[];
    onPreview: (item: SearchResultItem) => void;
    showMatchState?: boolean;
  }) => {
    masonryMock(props.items.map((item) => item.photo_id), props.showMatchState === true);
    return (
      <div data-testid="search-masonry">
        {props.items.map((item) => (
          <button key={item.photo_id} onClick={() => props.onPreview(item)}>
            photo-{item.photo_id}
          </button>
        ))}
      </div>
    );
  },
}));

vi.mock("@/components/search/SearchDebugPanel", () => ({
  SearchDebugPanel: () => <div data-testid="debug-panel" />,
}));

vi.mock("@/components/search/SearchPhotoLightbox", () => ({
  SearchPhotoLightbox: () => <div data-testid="lightbox" />,
}));

// The explanation links to the People page; a plain anchor keeps the grid
// testable without a router while preserving the href.
vi.mock("react-router-dom", async () => {
  const actual = await vi.importActual<typeof import("react-router-dom")>("react-router-dom");
  return {
    ...actual,
    Link: ({ to, children }: { to: string; children: ReactNode }) => <a href={to}>{children}</a>,
  };
});

const INTERPRETATION: SearchV3Interpretation = {
  conditions: [
    { id: "c1", kind: "metadata", text: "2019 年", grounding_status: "resolved", requirement: "required" },
    {
      id: "c2",
      kind: "entity",
      text: "我",
      grounding_status: "unknown",
      requirement: "required",
      code: "self_person_not_configured",
    },
    { id: "c3", kind: "semantic", text: "海边", grounding_status: "resolved", requirement: "required" },
    { id: "c4", kind: "semantic", text: "有人", grounding_status: "resolved", requirement: "excluded" },
    { id: "c5", kind: "metadata", text: "周末", grounding_status: "resolved", requirement: "preference" },
  ],
  logic: "(((c1 OR c3) AND c2) AND NOT (c4))",
  required_condition_ids: ["c1", "c2", "c3", "c4"],
  preference_ids: ["c5"],
  unbound: [{ condition_id: "c2", entity_type: "person", reference: "我", code: "self_person_not_configured" }],
};

function photo(photoId: number, group: "matched" | "partial_match"): SearchResultItem {
  return { photo_id: photoId, matched_tags: [], score: 1, match_group: group } as unknown as SearchResultItem;
}

function v3Page(overrides: Partial<SearchResponse> = {}): SearchResponse {
  return {
    query: "2019 年我和苗苗在海边放风筝",
    total: 3,
    page: 1,
    page_size: 50,
    items: [photo(1, "matched"), photo(2, "matched"), photo(3, "partial_match")],
    search_version: "v3",
    search_status: "complete",
    matched_count: 2,
    partial_match_count: 1,
    counts_exact: true,
    partial_count_exact: false,
    interpretation: INTERPRETATION,
    ...overrides,
  };
}

function searchResult(overrides: Record<string, unknown> = {}) {
  return {
    data: undefined,
    fetchNextPage: vi.fn(),
    hasNextPage: false,
    isFetchingNextPage: false,
    isLoading: false,
    isError: false,
    error: null,
    isFetchNextPageError: false,
    refetch: vi.fn(),
    ...overrides,
  };
}

function statusText() {
  return screen.getByRole("status").textContent ?? "";
}

describe("SearchResultGrid · 分组与状态", () => {
  beforeEach(() => {
    useSearchMock.mockReset();
    masonryMock.mockReset();
    stubIntersectionObserver();
  });

  afterEach(() => {
    vi.unstubAllGlobals();
  });

  it("shows the query and a placeholder immediately, then offers cancel", () => {
    vi.useFakeTimers();
    const cancel = vi.fn();
    useSearchMock.mockReturnValue(searchResult({ isLoading: true, cancel }));

    render(<SearchResultGrid query="上海夜景" projectId={4} />);

    expect(screen.getByRole("heading", { name: "“上海夜景”" })).toBeInTheDocument();
    expect(screen.getByText(/正在搜索/)).toBeInTheDocument();
    expect(document.querySelectorAll(".animate-pulse").length).toBeGreaterThan(0);

    act(() => {
      vi.advanceTimersByTime(3500);
    });

    fireEvent.click(screen.getByRole("button", { name: "取消搜索" }));
    expect(cancel).toHaveBeenCalledTimes(1);
    expect(screen.getByText("已取消搜索")).toBeInTheDocument();

    vi.useRealTimers();
  });

  it("shows full matches first, then possible matches, each with only its own photos", () => {
    useSearchMock.mockReturnValue(searchResult({ data: { pages: [v3Page()] } }));

    render(<SearchResultGrid query="2019 年" projectId={4} />);

    const matched = screen.getByRole("heading", { name: "完整匹配", level: 2 });
    const partial = screen.getByRole("heading", { name: "可能相关", level: 2 });
    expect(matched.compareDocumentPosition(partial) & Node.DOCUMENT_POSITION_FOLLOWING).toBeTruthy();
    expect(within(matched.closest("section") as HTMLElement).getByText("共 2 张")).toBeInTheDocument();
    expect(within(partial.closest("section") as HTMLElement).getByText("部分条件无法确认")).toBeInTheDocument();
    expect(masonryMock.mock.calls).toEqual([
      [[1, 2], false],
      [[3], false],
    ]);
    expect(statusText()).toContain("完整匹配 2 张，可能相关 1 张");
  });

  it("says when nothing satisfies every condition and shows the possible matches alone", () => {
    useSearchMock.mockReturnValue(
      searchResult({
        data: {
          pages: [
            v3Page({ items: [photo(9, "partial_match")], matched_count: 0, partial_match_count: 40 }),
          ],
        },
      }),
    );

    render(<SearchResultGrid query="没有人的雪山" projectId={4} />);

    expect(statusText()).toContain("本次搜索未找到满足全部条件的照片");
    expect(screen.queryByRole("heading", { name: "完整匹配" })).not.toBeInTheDocument();
    const partial = screen.getByRole("heading", { name: "可能相关", level: 2 });
    // The count of possible matches is never presented as precise.
    expect(within(partial.closest("section") as HTMLElement).getByText("已加载 1 张，数量不是精确计数")).toBeInTheDocument();
  });

  it("tells a limited range apart from a real zero and offers to change the query", async () => {
    const user = userEvent.setup();
    const onEditQuery = vi.fn();
    useSearchMock.mockReturnValue(
      searchResult({
        data: {
          pages: [
            v3Page({ items: [], matched_count: 0, partial_match_count: 0, counts_exact: false }),
          ],
        },
      }),
    );

    render(<SearchResultGrid query="雪山" projectId={4} onEditQuery={onEditQuery} />);

    expect(statusText()).toContain("已检索范围内暂无结果");
    await user.click(screen.getByRole("button", { name: "修改查询" }));
    expect(onEditQuery).toHaveBeenCalledTimes(1);
  });

  it("a degraded search shows only the candidates and their state", () => {
    useSearchMock.mockReturnValue(searchResult({ data: { pages: [v3Page({ search_status: "degraded" })] } }));

    render(<SearchResultGrid query="夜景" projectId={4} />);

    expect(statusText()).toContain("当前为简化搜索，部分条件无法验证");
    expect(screen.queryByRole("heading", { name: "完整匹配" })).not.toBeInTheDocument();
    expect(screen.getByRole("heading", { name: "候选照片", level: 2 })).toBeInTheDocument();
    expect(masonryMock.mock.calls).toEqual([[[1, 2, 3], true]]);
  });

  it("a V2 response stays one plain list", () => {
    useSearchMock.mockReturnValue(
      searchResult({
        data: {
          pages: [
            {
              query: "海边",
              total: 2,
              page: 1,
              page_size: 50,
              items: [photo(1, "matched"), photo(2, "partial_match")],
            } as unknown as SearchResponse,
          ],
        },
      }),
    );

    render(<SearchResultGrid query="海边" projectId={4} />);

    expect(screen.queryByRole("heading", { level: 2 })).not.toBeInTheDocument();
    expect(masonryMock.mock.calls).toEqual([[[1, 2], false]]);
    expect(statusText()).toContain("共找到 2 张照片");
    expect(screen.queryByRole("button", { name: /条件解释/ })).not.toBeInTheDocument();
  });
});

describe("SearchResultGrid · 条件解释与调试", () => {
  beforeEach(() => {
    useSearchMock.mockReset();
    masonryMock.mockReset();
    stubIntersectionObserver();
  });

  afterEach(() => {
    vi.unstubAllGlobals();
  });

  it("explains the conditions on request: OR, 排除 and the preference apart", async () => {
    const user = userEvent.setup();
    useSearchMock.mockReturnValue(searchResult({ data: { pages: [v3Page()] } }));

    render(<SearchResultGrid query="2019 年" projectId={4} />);

    const toggle = screen.getByRole("button", { name: /条件解释/ });
    expect(toggle).toHaveAttribute("aria-expanded", "false");
    expect(screen.queryByText("同时满足")).not.toBeInTheDocument();

    await user.click(toggle);

    expect(toggle).toHaveAttribute("aria-expanded", "true");
    const panel = document.getElementById(toggle.getAttribute("aria-controls") ?? "");
    expect(panel).not.toBeNull();
    const scope = within(panel as HTMLElement);
    expect(scope.getByText("同时满足")).toBeInTheDocument();
    expect(scope.getByText("任一满足")).toBeInTheDocument();
    expect(scope.getByText("排除")).toBeInTheDocument();
    // "最好在周末" is a preference: shown, but not as a condition to satisfy.
    expect(scope.getByText("周末").closest("li")).toBeInTheDocument();
    expect(scope.getByText("只影响排序，不决定照片是否匹配")).toBeInTheDocument();
    // The server could not bind "我": say so before offering a way out.
    expect(scope.getByText("还没有把「我」对应到人物身份。")).toBeInTheDocument();
    expect(scope.getByRole("link", { name: "去人物页绑定身份" })).toHaveAttribute(
      "href",
      "/projects/4/people",
    );
  });

  it("keeps retrieval mode and tracing behind the secondary debug entry", async () => {
    const user = userEvent.setup();
    const onDebugChange = vi.fn();
    const onModeChange = vi.fn();
    useSearchMock.mockReturnValue(
      searchResult({
        data: {
          pages: [
            v3Page({
              debug: {
                original_query: "q",
                normalized_query: "q",
                exact_terms: [],
                expanded_terms: [],
                broad_terms: [],
                intent: "",
                mode: "hybrid",
                embedding_model: "",
                embedding_dimension: 0,
                keyword_candidates: 0,
                vector_candidates: 0,
                merged_candidates: 0,
              } as SearchDebugPayload,
            }),
          ],
        },
      }),
    );

    const { rerender } = render(
      <SearchResultGrid
        query="2019 年"
        projectId={4}
        canDebug
        debug={false}
        onDebugChange={onDebugChange}
        onModeChange={onModeChange}
      />,
    );

    // First screen: nothing technical.
    expect(screen.queryByRole("button", { name: "调试" })).toBeInTheDocument();
    expect(screen.queryByTestId("debug-panel")).not.toBeInTheDocument();
    expect(screen.queryByRole("combobox")).not.toBeInTheDocument();

    await user.click(screen.getByRole("button", { name: "调试" }));
    expect(onDebugChange).toHaveBeenCalledWith(true);

    rerender(
      <SearchResultGrid
        query="2019 年"
        projectId={4}
        canDebug
        debug
        onDebugChange={onDebugChange}
        onModeChange={onModeChange}
      />,
    );
    expect(screen.getByTestId("debug-panel")).toBeInTheDocument();
    expect(screen.getByRole("button", { name: "调试" })).toHaveAttribute("aria-pressed", "true");

    await user.selectOptions(screen.getByRole("combobox", { name: "检索模式" }), "keyword");
    expect(onModeChange).toHaveBeenCalledWith("keyword");
  });

  it("hides the debug entry from users who only view the project", () => {
    useSearchMock.mockReturnValue(searchResult({ data: { pages: [v3Page()] } }));

    render(<SearchResultGrid query="2019 年" projectId={4} />);

    expect(screen.queryByRole("button", { name: "调试" })).not.toBeInTheDocument();
    expect(screen.queryByTestId("debug-panel")).not.toBeInTheDocument();
  });
});

describe("SearchResultGrid · 失败处理", () => {
  beforeEach(() => {
    useSearchMock.mockReset();
    masonryMock.mockReset();
    stubIntersectionObserver();
  });

  afterEach(() => {
    vi.unstubAllGlobals();
  });

  it("keeps the query and the filters and offers a retry when the search fails", async () => {
    const user = userEvent.setup();
    const refetch = vi.fn();
    useSearchMock.mockReturnValue(
      searchResult({ data: undefined, isError: true, error: new Error("服务暂时不可用"), refetch }),
    );

    render(<SearchResultGrid query="海边" projectId={4} tagField="scene_tags" tagValue="海滩" />);

    expect(screen.getByRole("alert")).toHaveTextContent("搜索失败：服务暂时不可用");
    // The query and the filters are still what the page was asked for.
    expect(useSearchMock.mock.calls[0][0]).toBe("海边");
    expect(useSearchMock.mock.calls[0][2]).toMatchObject({ tagField: "scene_tags", tagValue: "海滩" });

    await user.click(screen.getByRole("button", { name: "重试" }));
    expect(refetch).toHaveBeenCalledTimes(1);
  });

  it("keeps the loaded photos when a follow-up page fails", async () => {
    const user = userEvent.setup();
    const fetchNextPage = vi.fn();
    useSearchMock.mockReturnValue(
      searchResult({
        data: { pages: [v3Page()] },
        hasNextPage: true,
        isFetchNextPageError: true,
        fetchNextPage,
      }),
    );

    render(<SearchResultGrid query="2019 年" projectId={4} />);

    expect(screen.getByRole("button", { name: "photo-1" })).toBeInTheDocument();
    expect(screen.getByRole("alert")).toHaveTextContent("加载更多失败，已加载的照片仍在。");

    await user.click(screen.getByRole("button", { name: "重试" }));
    expect(fetchNextPage).toHaveBeenCalledTimes(1);
    expect(screen.getByRole("button", { name: "photo-2" })).toBeInTheDocument();
  });
});

describe("SearchCard · 键盘", () => {
  it("opens the preview with Enter or Space and is reachable by Tab", () => {
    const onPreview = vi.fn();
    render(
      <MemoryRouter>
        <SearchCard item={photo(7, "matched")} onPreview={onPreview} />
      </MemoryRouter>,
    );

    const trigger = screen.getByRole("button", { name: "预览 undefined" });
    trigger.focus();
    expect(document.activeElement).toBe(trigger);

    fireEvent.keyDown(trigger, { key: "Enter" });
    fireEvent.keyDown(trigger, { key: " " });
    expect(onPreview).toHaveBeenCalledTimes(2);
    expect(onPreview).toHaveBeenLastCalledWith(expect.objectContaining({ photo_id: 7 }));
  });

  it("states what the server could confirm for a candidate of a degraded search", () => {
    render(
      <MemoryRouter>
        <SearchCard item={photo(7, "partial_match")} showMatchState />
      </MemoryRouter>,
    );
    expect(screen.getByText("部分条件待确认")).toBeInTheDocument();
  });
});
