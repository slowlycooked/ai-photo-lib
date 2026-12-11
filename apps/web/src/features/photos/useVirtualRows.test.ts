import { describe, expect, it } from "vitest";
import { computeOffsets, computeOffsetsIncremental, findRangeForScroll } from "./useVirtualRows";

describe("computeOffsets", () => {
  it("空列表返回 0，不访问越界下标", () => {
    expect(computeOffsets([], 8)).toEqual({ offsets: [], totalHeight: 0 });
  });

  it("按 gap 累计偏移和总高度", () => {
    const { offsets, totalHeight } = computeOffsets([100, 200, 50], 8);
    expect(offsets).toEqual([0, 108, 316]);
    expect(totalHeight).toBe(366);
  });
});

describe("computeOffsetsIncremental", () => {
  it("reuses the stable prefix when pages are appended", () => {
    const first = computeOffsetsIncremental([100, 200], 8);
    const second = computeOffsetsIncremental([100, 200, 50, 75], 8, first);

    expect(second.stablePrefix).toBe(2);
    expect(second.offsets).toEqual([0, 108, 316, 374]);
    expect(second.totalHeight).toBe(449);
  });

  it("rebuilds when an existing height changes", () => {
    const first = computeOffsetsIncremental([100, 200, 50], 8);
    const second = computeOffsetsIncremental([100, 210, 50], 8, first);

    expect(second.stablePrefix).toBe(1);
    expect(second.offsets).toEqual([0, 108, 326]);
    expect(second.totalHeight).toBe(376);
  });

  it("rebuilds when gap changes", () => {
    const first = computeOffsetsIncremental([100, 200], 8);
    const second = computeOffsetsIncremental([100, 200], 12, first);

    expect(second.stablePrefix).toBe(0);
    expect(second.offsets).toEqual([0, 112]);
    expect(second.totalHeight).toBe(312);
  });
});

describe("findRangeForScroll", () => {
  const heights = Array.from({ length: 100 }, (_, i) => 100);
  const { offsets, totalHeight } = computeOffsets(heights, 8);

  it("顶部渲染前若干行", () => {
    const range = findRangeForScroll(offsets, totalHeight, 0, 500, 6, 8);
    expect(range.start).toBe(0);
    // 视口 500 + overscan 6*108，可覆盖约 5 行
    expect(range.end).toBeGreaterThanOrEqual(5);
    expect(range.offsetY).toBe(0);
  });

  it("中部只渲染窗口附近", () => {
    const range = findRangeForScroll(offsets, totalHeight, 10800, 500, 6, 8);
    expect(range.start).toBeGreaterThan(90);
    expect(range.end - range.start).toBeLessThanOrEqual(12);
    expect(range.offsetY).toBe(offsets[range.start]);
  });

  it("超大 overscan 也不会越界", () => {
    const range = findRangeForScroll(offsets, totalHeight, 0, 500, 10_000, 8);
    expect(range.start).toBe(0);
    expect(range.end).toBeLessThanOrEqual(offsets.length);
    const fullRange = findRangeForScroll(offsets, totalHeight, 0, 500, 20_000, 8);
    expect(fullRange.start).toBe(0);
    expect(fullRange.end).toBe(offsets.length);
  });

  it("空 offsets 安全", () => {
    expect(findRangeForScroll([], 0, 100, 500, 6, 8)).toEqual({ start: 0, end: 0, offsetY: 0, totalHeight: 0 });
  });
});
