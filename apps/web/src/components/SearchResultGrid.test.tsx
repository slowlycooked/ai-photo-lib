import { fireEvent, render, screen } from "@testing-library/react";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import { MemoryRouter } from "react-router-dom";
import { getLatestObserverCallback, intersectingEntry, stubIntersectionObserver } from "@/test/intersectionObserver";

import { SearchResultGrid } from "./SearchResultGrid";
import { SearchCard } from "./search/SearchCard";
import type { SearchResultItem } from "@/api/types";

const useSearchMock = vi.fn();
const masonryMock = vi.fn();

vi.mock("@/hooks/useSearch", () => ({
  useSearch: (...args: unknown[]) => useSearchMock(...args),
}));

vi.mock("@/components/search/SearchResultMasonry", () => ({
  SearchResultMasonry: (props: {
    items: SearchResultItem[];
    onPreview: (item: SearchResultItem) => void;
  }) => {
    masonryMock(props.items.map((item) => item.photo_id));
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
  SearchPhotoLightbox: ({ onDeleted }: { onDeleted?: () => void }) => (
    <button data-testid="lightbox" onClick={onDeleted}>delete-photo</button>
  ),
}));

describe("SearchResultGrid", () => {
  beforeEach(() => {
    useSearchMock.mockReset();
    masonryMock.mockReset();
    stubIntersectionObserver();
  });

  afterEach(() => {
    vi.unstubAllGlobals();
  });

  it("deduplicates search results with the same photo_id from different pages", () => {
    useSearchMock.mockReturnValue({
      data: {
        pages: [
          { total: 3, page: 1, page_size: 50, items: [{ photo_id: 1 }, { photo_id: 2 }] },
          { total: 3, page: 2, page_size: 50, items: [{ photo_id: 2 }, { photo_id: 3 }] },
        ],
      },
      fetchNextPage: vi.fn(),
      hasNextPage: false,
      isFetchingNextPage: false,
      isLoading: false,
      isError: false,
      error: null,
    });

    render(<SearchResultGrid query="海边" projectId={1} />);

    expect(screen.getByTestId("search-masonry")).toBeInTheDocument();
    expect(masonryMock).toHaveBeenCalledWith([1, 2, 3]);
  });

  it("removes a deleted photo from the current search results", () => {
    useSearchMock.mockReturnValue({
      data: {
        pages: [{ total: 2, page: 1, page_size: 50, items: [{ photo_id: 1 }, { photo_id: 2 }] }],
      },
      fetchNextPage: vi.fn(),
      hasNextPage: false,
      isFetchingNextPage: false,
      isLoading: false,
      isError: false,
      error: null,
    });

    render(<SearchResultGrid query="海边" projectId={1} />);

    fireEvent.click(screen.getByText("photo-1"));
    fireEvent.click(screen.getByTestId("lightbox"));

    expect(screen.queryByText("photo-1")).not.toBeInTheDocument();
    expect(screen.getByText("photo-2")).toBeInTheDocument();
    expect(screen.getByText(/共找到/)).toHaveTextContent("1 张照片");
  });

  it("groups V3 results into complete matches and possible matches", () => {
    useSearchMock.mockReturnValue({
      data: {
        pages: [
          {
            total: 3,
            page: 1,
            page_size: 50,
            search_version: "v3",
            search_status: "complete",
            matched_count: 1,
            partial_match_count: 2,
            counts_exact: true,
            items: [
              { photo_id: 7, match_group: "matched" },
              { photo_id: 8, match_group: "partial_match" },
              { photo_id: 9, match_group: "partial_match" },
            ],
            interpretation: {
              conditions: [
                { id: "c1", kind: "semantic", text: "海边", grounding_status: "not_applicable", requirement: "required" },
              ],
              logic: "c1",
              required_condition_ids: ["c1"],
              preference_ids: [],
              unbound: [],
            },
          },
        ],
      },
      fetchNextPage: vi.fn(),
      hasNextPage: false,
      isFetchingNextPage: false,
      isLoading: false,
      isError: false,
      error: null,
    });

    render(<SearchResultGrid query="q" projectId={1} />);

    expect(screen.getByTestId("v3-group-matched")).toHaveTextContent("最佳匹配");
    expect(screen.getByTestId("v3-group-partial")).toHaveTextContent("其他可能相关的照片");
    expect(masonryMock.mock.calls.map((call) => call[0])).toEqual([[7], [8, 9]]);
    expect(screen.getByTestId("v3-matched-count")).toHaveTextContent("1");
    expect(screen.queryByText(/共找到/)).not.toBeInTheDocument();
    expect(screen.getByText("画面", { exact: false })).toBeInTheDocument();
  });

  it("says so when a V3 search only found possible matches and explains unbound entities", () => {
    useSearchMock.mockReturnValue({
      data: {
        pages: [
          {
            total: 1,
            page: 1,
            page_size: 50,
            search_version: "v3",
            search_status: "complete",
            matched_count: 0,
            partial_match_count: 1,
            counts_exact: false,
            items: [{ photo_id: 8, match_group: "partial_match" }],
            interpretation: {
              conditions: [
                {
                  id: "me",
                  kind: "entity",
                  text: "self",
                  grounding_status: "unresolved",
                  requirement: "required",
                  code: "self_person_not_configured",
                },
              ],
              logic: "me",
              required_condition_ids: ["me"],
              preference_ids: [],
              unbound: [{ condition_id: "me", entity_type: "person", reference: "self", code: "self_person_not_configured" }],
            },
          },
        ],
      },
      fetchNextPage: vi.fn(),
      hasNextPage: false,
      isFetchingNextPage: false,
      isLoading: false,
      isError: false,
      error: null,
    });

    render(<SearchResultGrid query="q" projectId={1} />);

    expect(screen.getByText("未找到满足全部条件的照片，以下照片可能相关。")).toBeInTheDocument();
    expect(screen.getByText("尚未配置“我”对应的人物身份。")).toBeInTheDocument();
    expect(screen.getByTestId("v3-group-partial")).toHaveTextContent("可能相关的照片");
    expect(screen.queryByTestId("v3-group-matched")).not.toBeInTheDocument();
    expect(screen.getByText(/不是全库精确计数/)).toBeInTheDocument();
  });

  it("prevents duplicate fetchNextPage calls while one is in flight", async () => {
    let resolveFetch = () => {};
    const fetchNextPage = vi.fn(
      () =>
        new Promise<void>((resolve) => {
          resolveFetch = resolve;
        }),
    );

    useSearchMock.mockReturnValue({
      data: {
        pages: [{ total: 100, page: 1, page_size: 50, items: [{ photo_id: 1 }] }],
      },
      fetchNextPage,
      hasNextPage: true,
      isFetchingNextPage: false,
      isLoading: false,
      isError: false,
      error: null,
    });

    render(<SearchResultGrid query="海边" projectId={1} />);

    const callback = getLatestObserverCallback();
    expect(callback).not.toBeNull();

    callback!([intersectingEntry()], {} as IntersectionObserver);
    callback!([intersectingEntry()], {} as IntersectionObserver);

    expect(fetchNextPage).toHaveBeenCalledTimes(1);

    resolveFetch();
    await Promise.resolve();

    callback!([intersectingEntry()], {} as IntersectionObserver);
    expect(fetchNextPage).toHaveBeenCalledTimes(2);
  });
});

describe("SearchCard", () => {
  it("links a result back to its photo-library location", () => {
    const item = {
      photo_id: 42,
      file_name: "beach.jpg",
      thumbnail_url: "/thumbnail.jpg",
      updated_at: "2026-08-26T00:00:00Z",
      taken_at: null,
      width: 400,
      height: 300,
      caption: null,
      matched_tags: [],
      score: 1,
    } satisfies SearchResultItem;

    render(
      <MemoryRouter>
        <SearchCard item={item} />
      </MemoryRouter>,
    );

    expect(
      screen.getByRole("link", { name: "在原文件夹中查看 beach.jpg" }),
    ).toHaveAttribute("href", "/photos?photo_id=42");
  });
});
