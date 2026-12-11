import { describe, expect, it } from "vitest";
import type { Photo } from "@/api";
import {
  DEFAULT_JUSTIFIED_OPTIONS,
  buildJustifiedRows,
  photoAspect,
  rowItemWidth,
  type JustifiedOptions,
} from "./justifiedLayout";

function photo(id: number, width: number | null, height: number | null): Photo {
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

const OPTIONS: JustifiedOptions = {
  containerWidth: 1000,
  ...DEFAULT_JUSTIFIED_OPTIONS,
};

describe("photoAspect", () => {
  it("使用真实宽高比，缺失时回退", () => {
    expect(photoAspect(photo(1, 3000, 2000))).toBe(1.5);
    expect(photoAspect(photo(2, null, null))).toBe(4 / 3);
    expect(photoAspect(photo(3, 0, 0))).toBe(4 / 3);
  });
});

describe("buildJustifiedRows", () => {
  it("空列表和非法容器宽度返回空", () => {
    expect(buildJustifiedRows([], OPTIONS)).toEqual([]);
    expect(buildJustifiedRows([photo(1, 100, 100)], { ...OPTIONS, containerWidth: 0 })).toEqual([]);
  });

  it("行高在范围内，行宽填满容器", () => {
    const items = [
      photo(1, 3000, 2000),
      photo(2, 2000, 3000),
      photo(3, 3000, 2000),
      photo(4, 3000, 2000),
      photo(5, 2000, 3000),
      photo(6, 3000, 2000),
      photo(7, 3000, 2000),
      photo(8, 3000, 2000),
    ];
    const rows = buildJustifiedRows(items, OPTIONS);
    expect(rows.length).toBeGreaterThan(1);
    for (const row of rows) {
      expect(row.height).toBeGreaterThanOrEqual(OPTIONS.minRowHeight);
      expect(row.height).toBeLessThanOrEqual(OPTIONS.maxRowHeight);
      if (row.align === "justify") {
        const total = row.items.reduce((sum, item) => sum + rowItemWidth(item, row, OPTIONS.gap), 0);
        const gaps = OPTIONS.gap * (row.items.length - 1);
        expect(total + gaps).toBeCloseTo(OPTIONS.containerWidth, 0);
      }
    }
  });

  it("末行左对齐且保持目标行高，不放大", () => {
    const rows = buildJustifiedRows([photo(1, 3000, 2000)], OPTIONS);
    expect(rows).toHaveLength(1);
    expect(rows[0].align).toBe("left");
    expect(rows[0].height).toBe(OPTIONS.targetRowHeight);
  });

  it("缺失宽高的照片使用回退比例且不崩溃", () => {
    const rows = buildJustifiedRows([photo(1, null, null), photo(2, null, null), photo(3, null, null)], OPTIONS);
    expect(rows.length).toBeGreaterThan(0);
    expect(rows.every((row) => row.items.every((item) => Number.isFinite(item.aspect)))).toBe(true);
  });

  it("单张超宽照片按容器宽度定高", () => {
    const rows = buildJustifiedRows([photo(1, 5000, 1000)], OPTIONS);
    expect(rows).toHaveLength(1);
    expect(rows[0].height).toBeCloseTo(OPTIONS.containerWidth / 5, 0);
  });

  it("极窄容器仍然产出布局", () => {
    const rows = buildJustifiedRows([photo(1, 3000, 2000), photo(2, 3000, 2000)], {
      ...OPTIONS,
      containerWidth: 120,
    });
    expect(rows.length).toBeGreaterThan(0);
    expect(rows.every((row) => row.height >= OPTIONS.minRowHeight)).toBe(true);
  });
});
