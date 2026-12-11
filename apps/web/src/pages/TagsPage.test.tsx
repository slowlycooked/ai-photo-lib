import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { render, screen, waitFor } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { MemoryRouter, Route, Routes, useLocation } from "react-router-dom";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";

import type { TagsResponse } from "@/api/types";
import { TagsPage } from "@/pages/TagsPage";

const tagsMock = vi.fn();
const useProjectContextMock = vi.fn();

vi.mock("@/api", async () => {
  const actual = await vi.importActual<typeof import("@/api")>("@/api");
  return {
    ...actual,
    api: {
      ...actual.api,
      projectSearch: {
        ...actual.api.projectSearch,
        tags: (...args: unknown[]) => tagsMock(...args),
      },
    },
  };
});

vi.mock("@/contexts/ProjectContext", () => ({
  useProjectContext: () => useProjectContextMock(),
}));

const tagsResponse: TagsResponse = {
  scene_tags: [
    { tag: "户外", count: 13078 },
    { tag: "公园", count: 2878 },
  ],
  object_tags: [{ tag: "树木", count: 7199 }],
  activity_tags: [{ tag: "拍照", count: 4973 }],
  quality_tags: [{ tag: "清晰", count: 25129 }],
  search_keywords: [
    { tag: "清晰", count: 25129 },
    { tag: "人物", count: 23253 },
  ],
};

function SearchProbe() {
  const location = useLocation();
  return <div data-testid="search-probe">{`${location.pathname}${location.search}`}</div>;
}

function renderTagsPage() {
  const queryClient = new QueryClient({ defaultOptions: { queries: { retry: false } } });
  return render(
    <QueryClientProvider client={queryClient}>
      <MemoryRouter initialEntries={["/tags"]}>
        <Routes>
          <Route path="/tags" element={<TagsPage />} />
          <Route path="/search" element={<SearchProbe />} />
        </Routes>
      </MemoryRouter>
    </QueryClientProvider>,
  );
}

describe("TagsPage word cloud", () => {
  beforeEach(() => {
    tagsMock.mockReset().mockResolvedValue(tagsResponse);
    useProjectContextMock.mockReset().mockReturnValue({ currentProjectId: 4 });
    // jsdom has no layout engine; give the cloud a desktop-sized container.
    Object.defineProperty(HTMLElement.prototype, "clientWidth", {
      configurable: true,
      get: () => 960,
    });
    // jsdom does not implement canvas; make the fallback path explicit and quiet.
    Object.defineProperty(HTMLCanvasElement.prototype, "getContext", {
      configurable: true,
      value: () => null,
    });
  });

  afterEach(() => {
    vi.restoreAllMocks();
  });

  it("renders one cloud word per merged top tag, ranked and deduplicated", async () => {
    renderTagsPage();

    // 词云默认折叠，测试先展开
    await screen.findByText("热门 Top 30");
    await userEvent.click(screen.getByRole("button", { name: "展开" }));

    const cloud = await screen.findByRole("group", { name: "热门标签" });
    const buttons = cloud.querySelectorAll("button");
    const labels = Array.from(buttons).map((button) => button.textContent);
    expect(labels).toEqual(["清晰", "人物", "户外", "树木", "拍照", "公园"]);
    expect(
      screen.getByRole("button", { name: "清晰，质量标签，25129 张照片" }),
    ).toBeInTheDocument();
    expect(screen.getByRole("button", { name: "户外，场景标签，13078 张照片" })).toBeInTheDocument();
    // The per-category sections are still there for browsing.
    expect(screen.getByRole("heading", { name: "场景标签" })).toBeInTheDocument();
  });

  it("navigates to the tag search with the word's category when clicked", async () => {
    renderTagsPage();

    await screen.findByText("热门 Top 30");
    await userEvent.click(screen.getByRole("button", { name: "展开" }));
    const word = await screen.findByRole("button", { name: "树木，物体标签，7199 张照片" });
    await userEvent.click(word);

    await waitFor(() =>
      expect(screen.getByTestId("search-probe")).toHaveTextContent(
        "/search?filter=tag&tag_field=object_tags&tag_value=%E6%A0%91%E6%9C%A8",
      ),
    );
  });

  it("does not render the cloud when the project has no tags", async () => {
    tagsMock.mockResolvedValue({
      scene_tags: [],
      object_tags: [],
      activity_tags: [],
      quality_tags: [],
      search_keywords: [],
    });

    renderTagsPage();

    await screen.findByText("还没有标签");
    expect(screen.queryByRole("group", { name: "热门标签" })).not.toBeInTheDocument();
  });
});
