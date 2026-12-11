import { fireEvent, render, screen } from "@testing-library/react";
import { describe, expect, it, vi } from "vitest";
import type { Photo } from "@/api";
import { MONTH_HEADER_HEIGHT, PHOTO_GRID_GAP, usePhotoGridEntries } from "./photoGridLayout";
import { PhotoGrid } from "./PhotoGrid";

function photo(id: number, width: number, height: number): Photo {
  return {
    id,
    project_id: 1,
    file_name: `photo-${id}`,
    mime_type: "image/jpeg",
    width,
    height,
    taken_at: "2026-01-01T00:00:00Z",
    file_size: 1000,
    status: "indexed",
    thumbnail_path: null,
    created_at: "2026-01-01T00:00:00Z",
    updated_at: "2026-01-01T00:00:00Z",
  } as Photo;
}

const groups = [
  { key: "2026-01", label: "2026年1月", items: [photo(1, 3000, 2000), photo(2, 2000, 3000)] },
  { key: "2025-12", label: "2025年12月", items: [photo(3, 3000, 2000)] },
];

interface HarnessProps {
  selectMode?: boolean;
  onToggleSelect?: (...args: unknown[]) => void;
}

function Harness({ selectMode = true, onToggleSelect }: HarnessProps) {
  const { entries, heights } = usePhotoGridEntries({
    groups,
    mode: "large",
    containerWidth: 1000,
    rowHeight: 240,
  });
  const totalHeight = heights.reduce((sum, height) => sum + height + PHOTO_GRID_GAP, 0);
  return (
    <PhotoGrid
      entries={entries}
      start={0}
      end={entries.length}
      offsetY={0}
      totalHeight={totalHeight}
      selectMode={selectMode}
      selectedIds={new Set([2])}
      onOpenPhoto={vi.fn()}
      onPreviewPhoto={vi.fn()}
      onToggleSelect={onToggleSelect ?? vi.fn()}
    />
  );
}

describe("PhotoGrid", () => {
  it("渲染月份标题和照片瓦片", () => {
    render(<Harness />);
    expect(screen.getByText("2026年1月")).toBeInTheDocument();
    expect(screen.getByText("2025年12月")).toBeInTheDocument();
    expect(screen.getByRole("button", { name: "查看照片 photo-1" })).toBeInTheDocument();
    expect(screen.getByRole("button", { name: "查看照片 photo-3" })).toBeInTheDocument();
    expect(
      screen.getByRole("button", { name: "查看照片 photo-1" }).querySelector("img"),
    ).toHaveAttribute("fetchpriority", "high");
    const thumbnail = screen.getByRole("button", { name: "查看照片 photo-1" }).querySelector("img");
    expect(thumbnail).toHaveAttribute("src");
    const size = Number(new URL(thumbnail!.getAttribute("src") || "", "http://localhost").searchParams.get("size"));
    expect([160, 320, 640, 1280]).toContain(size);
  });

  it("月份标题高度为 40px token", () => {
    render(<Harness />);
    expect(MONTH_HEADER_HEIGHT).toBe(40);
    expect(screen.getByText("2026年1月").closest("[data-month-key]")).toHaveStyle({ height: "40px" });
  });

  it("复选框触发带索引和 shift 状态的回调", () => {
    const onToggleSelect = vi.fn();
    render(<Harness onToggleSelect={onToggleSelect} />);
    const checkbox = screen.getByLabelText("选择照片 photo-1");
    fireEvent.click(checkbox, { shiftKey: true });
    expect(onToggleSelect).toHaveBeenCalledWith(1, true, 0, true);
  });
});
