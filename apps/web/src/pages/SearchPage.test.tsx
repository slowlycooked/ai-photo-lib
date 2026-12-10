import { fireEvent, render, screen, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { MemoryRouter, useLocation } from "react-router-dom";
import { beforeEach, describe, expect, it, vi } from "vitest";

const useSearchMock = vi.fn();

vi.mock("@/hooks/useSearch", () => ({
  useSearch: (...args: unknown[]) => useSearchMock(...args),
}));

vi.mock("@/contexts/AuthContext", () => ({
  useAuth: () => ({ session: { username: "martin", role: "admin" }, logout: vi.fn() }),
}));

vi.mock("@/contexts/ProjectContext", () => ({
  useProjectContext: () => ({
    currentProjectId: 4,
    currentProject: { id: 4, name: "Martin 的照片库" },
  }),
}));

import { SearchPage } from "./SearchPage";

function LocationProbe() {
  const location = useLocation();
  return (
    <div data-testid="location">
      {location.pathname + decodeURIComponent(location.search.replace(/\+/g, " "))}
    </div>
  );
}

function renderPage(initialEntry: string) {
  return render(
    <MemoryRouter initialEntries={[initialEntry]}>
      <SearchPage />
      <LocationProbe />
    </MemoryRouter>,
  );
}

const IDLE = {
  data: undefined,
  fetchNextPage: vi.fn(),
  hasNextPage: false,
  isFetchingNextPage: false,
  isLoading: false,
  isError: false,
  error: null,
  isFetchNextPageError: false,
  refetch: vi.fn(),
};

const LONG_SENTENCE = "2019 年我和苗苗在海边放风筝，那天傍晚风特别大";

describe("SearchPage", () => {
  beforeEach(() => {
    useSearchMock.mockReset().mockReturnValue(IDLE);
  });

  it("restores the query from the URL, so refresh and back/forward work", () => {
    renderPage(`/search?q=${encodeURIComponent(LONG_SENTENCE)}`);

    expect(screen.getByLabelText("搜索照片")).toHaveValue(LONG_SENTENCE);
    expect(useSearchMock.mock.calls[0][0]).toBe(LONG_SENTENCE);
    expect(useSearchMock.mock.calls[0][1]).toBe(4);
  });

  it("submits a pasted long sentence once, with its line breaks folded", () => {
    renderPage("/search");
    const box = screen.getByLabelText("搜索照片");

    fireEvent.change(box, { target: { value: "  2019 年\n我和苗苗   在海边放风筝  " } });
    fireEvent.keyDown(box, { key: "Enter" });

    expect(screen.getByTestId("location")).toHaveTextContent("/search?q=2019 年 我和苗苗 在海边放风筝");
    expect(box).toHaveValue("2019 年 我和苗苗 在海边放风筝");
  });

  it("does not search while an IME is confirming a candidate", () => {
    renderPage("/search?q=旧查询");
    const box = screen.getByLabelText("搜索照片");

    fireEvent.change(box, { target: { value: "苗苗" } });
    fireEvent.keyDown(box, { key: "Enter", isComposing: true });
    fireEvent.keyDown(box, { key: "Enter", keyCode: 229 });
    expect(screen.getByTestId("location")).toHaveTextContent("/search?q=旧查询");

    fireEvent.keyDown(box, { key: "Enter" });
    expect(screen.getByTestId("location")).toHaveTextContent("/search?q=苗苗");
  });

  it("shows the project and the applied filters as the scope, each removable", async () => {
    const user = userEvent.setup();
    renderPage("/search?filter=tag&tag_field=scene_tags&tag_value=海滩");

    const scope = screen.getByRole("list", { name: "搜索范围" });
    expect(within(scope).getByText("项目「Martin 的照片库」")).toBeInTheDocument();
    expect(within(scope).getByText("场景标签：海滩")).toBeInTheDocument();

    await user.click(within(scope).getByRole("button", { name: "移除筛选：场景标签：海滩" }));
    expect(screen.getByTestId("location")).toHaveTextContent("/search");
  });

  it("keeps the folder scope when a new sentence is searched", () => {
    renderPage("/search?q=海边&folder_id=12&folder_scope=direct");
    const box = screen.getByLabelText("搜索照片");

    fireEvent.change(box, { target: { value: "日落" } });
    fireEvent.keyDown(box, { key: "Enter" });

    expect(screen.getByTestId("location")).toHaveTextContent("/search?q=日落&folder_id=12&folder_scope=direct");
    const lastCall = useSearchMock.mock.calls[useSearchMock.mock.calls.length - 1];
    expect(lastCall?.[2]).toMatchObject({ folderId: 12, folderScope: "direct" });
  });

  it("offers the sentence box itself when there is nothing to show yet", () => {
    renderPage("/search");

    expect(screen.getByText(/可以输入一句完整的话/)).toBeInTheDocument();
    expect(screen.queryByRole("list", { name: "搜索范围" })).not.toBeInTheDocument();
    expect(useSearchMock).not.toHaveBeenCalled();
  });
});
