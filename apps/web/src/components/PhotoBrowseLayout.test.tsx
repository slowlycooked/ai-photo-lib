import { fireEvent, render, screen, within } from "@testing-library/react";
import { describe, expect, it, vi } from "vitest";

const folderTreeMock = vi.fn();

vi.mock("@/hooks/useFolders", () => ({
  useFolderTree: (...args: unknown[]) => folderTreeMock(...args),
}));

import { PhotoBrowseLayout } from "./PhotoBrowseLayout";

const tree = {
  root: {
    id: 1,
    name: "全部照片",
    photo_count_recursive: 10,
    children: [{ id: 2, name: "2024", photo_count_recursive: 4, children: [] }],
  },
};

describe("PhotoBrowseLayout", () => {
  it("opens the folder drawer and closes it after selecting a folder", () => {
    folderTreeMock.mockReturnValue({ data: tree, isLoading: false });
    const onSelectFolder = vi.fn();

    render(
      <PhotoBrowseLayout projectId={1} onSelectFolder={onSelectFolder}>
        <div>grid</div>
      </PhotoBrowseLayout>,
    );

    fireEvent.click(screen.getByRole("button", { name: "目录" }));
    const drawer = screen.getByRole("dialog", { name: "目录" });

    fireEvent.click(within(drawer).getByRole("button", { name: "全部照片" }));

    expect(onSelectFolder).toHaveBeenCalledWith(1, "subtree");
    expect(screen.queryByRole("dialog", { name: "目录" })).not.toBeInTheDocument();
  });
});
