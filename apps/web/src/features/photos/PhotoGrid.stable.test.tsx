import { memo } from "react";
import { render } from "@testing-library/react";
import { describe, expect, it, vi } from "vitest";
import type { Photo } from "@/api";
import { PHOTO_GRID_GAP, usePhotoGridEntries } from "./photoGridLayout";
import { PhotoGrid } from "./PhotoGrid";

const tileRenderCounts = vi.hoisted(() => new Map<number, number>());

vi.mock("./PhotoTile", () => ({
  PhotoTile: memo((props: { photo: Photo }) => {
    tileRenderCounts.set(props.photo.id, (tileRenderCounts.get(props.photo.id) ?? 0) + 1);
    return <div data-testid={`tile-${props.photo.id}`} />;
  }),
}));

function photo(id: number): Photo {
  return {
    id,
    project_id: 1,
    file_name: `photo-${id}`,
    mime_type: "image/jpeg",
    width: 3000,
    height: 2000,
    file_size: 1000,
    status: "indexed",
    thumbnail_path: null,
    created_at: "2026-01-01T00:00:00Z",
    updated_at: "2026-01-01T00:00:00Z",
  } as Photo;
}

const stableItems = [photo(1), photo(2)];

const stableHandlers = {
  onOpenPhoto: vi.fn(),
  onPreviewPhoto: vi.fn(),
  onToggleSelect: vi.fn(),
};

function Harness({ selectedIds }: { selectedIds: Set<number> }) {
  const { entries, heights } = usePhotoGridEntries({
    groups: [{ key: "2026-01", label: "2026年1月", items: stableItems }],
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
      selectMode
      selectedIds={selectedIds}
      {...stableHandlers}
    />
  );
}

describe("PhotoGrid render stability", () => {
  it("does not rerender an unchanged tile when selection changes elsewhere", () => {
    tileRenderCounts.clear();
    const view = render(<Harness selectedIds={new Set()} />);
    view.rerender(<Harness selectedIds={new Set([2])} />);

    expect(tileRenderCounts.get(2)).toBe(2);
    expect(tileRenderCounts.get(1)).toBe(1);
  });
});
