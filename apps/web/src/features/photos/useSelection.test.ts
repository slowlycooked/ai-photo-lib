import { act, renderHook } from "@testing-library/react";
import { describe, expect, it } from "vitest";
import { computeShiftSelection, useSelection } from "./useSelection";

describe("computeShiftSelection", () => {
  it("正向范围全选", () => {
    expect(computeShiftSelection([1, 2, 3, 4, 5], 1, 3, true)).toEqual({
      add: [2, 3, 4],
      remove: [],
    });
  });

  it("反向范围全选", () => {
    expect(computeShiftSelection([1, 2, 3, 4, 5], 3, 1, true)).toEqual({
      add: [2, 3, 4],
      remove: [],
    });
  });

  it("Shift 取消选择", () => {
    expect(computeShiftSelection([1, 2, 3, 4, 5], 0, 2, false)).toEqual({
      add: [],
      remove: [1, 2, 3],
    });
  });

  it("越界索引被钳制", () => {
    expect(computeShiftSelection([1, 2], 5, -3, true)).toEqual({ add: [1, 2], remove: [] });
  });
});

describe("useSelection", () => {
  it("toggle 支持 shift 范围选择并记录锚点", () => {
    const { result, rerender } = renderHook(() =>
      useSelection({ orderedIds: [1, 2, 3, 4, 5], resetKey: "a" }),
    );

    act(() => result.current.toggle(2, true, 1, false));
    expect(result.current.selectedIds).toEqual(new Set([2]));

    rerender();
    act(() => result.current.toggle(4, true, 3, true));
    expect(result.current.selectedIds).toEqual(new Set([2, 3, 4]));

    act(() => result.current.toggle(1, false, 0, true));
    // Shift 取消以锚点(1)为基准的范围 [0..1] -> 移除 1、2
    expect(result.current.selectedIds).toEqual(new Set([3, 4]));
  });

  it("resetKey 变化时清空选择", () => {
    const { result, rerender } = renderHook(
      ({ resetKey }: { resetKey: string }) => useSelection({ orderedIds: [1, 2, 3], resetKey }),
      { initialProps: { resetKey: "a" } },
    );

    act(() => result.current.toggle(1, true, 0, false));
    expect(result.current.count).toBe(1);

    rerender({ resetKey: "b" });
    expect(result.current.count).toBe(0);
  });

  it("setMany 批量增删", () => {
    const { result } = renderHook(() => useSelection({ orderedIds: [1, 2, 3], resetKey: "a" }));
    act(() => result.current.setMany([1, 2], true));
    expect(result.current.selectedIds).toEqual(new Set([1, 2]));
    act(() => result.current.setMany([1], false));
    expect(result.current.selectedIds).toEqual(new Set([2]));
  });
});
