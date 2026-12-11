import { useCallback, useEffect, useMemo, useRef, useState, type RefObject } from "react";

export interface VirtualRange {
  start: number;
  end: number;
  offsetY: number;
  totalHeight: number;
}

export interface OffsetSnapshot {
  heights: number[];
  gap: number;
  offsets: number[];
  totalHeight: number;
  /** Number of leading entries copied from the previous snapshot. */
  stablePrefix: number;
}

export function computeOffsets(heights: number[], gap: number): { offsets: number[]; totalHeight: number } {
  if (heights.length === 0) return { offsets: [], totalHeight: 0 };
  const offsets: number[] = new Array(heights.length);
  let acc = 0;
  for (let i = 0; i < heights.length; i += 1) {
    offsets[i] = acc;
    acc += heights[i] + gap;
  }
  return { offsets, totalHeight: Math.max(0, acc - gap) };
}

/**
 * Photo pagination appends rows whose leading heights are stable. Reusing that
 * prefix turns the common O(n) append into O(new rows) while keeping the pure
 * function deterministic; any prefix or gap change safely invalidates it.
 */
export function computeOffsetsIncremental(
  heights: number[],
  gap: number,
  previous?: OffsetSnapshot | null,
): OffsetSnapshot {
  if (heights.length === 0) {
    return { heights, gap, offsets: [], totalHeight: 0, stablePrefix: 0 };
  }

  let stablePrefix = 0;
  if (previous?.gap === gap) {
    stablePrefix = Math.min(previous.heights.length, heights.length);
    for (let i = 0; i < stablePrefix; i += 1) {
      if (heights[i] !== previous.heights[i]) {
        stablePrefix = i;
        break;
      }
    }
  }
  const offsets = stablePrefix > 0
    ? previous!.offsets.slice(0, stablePrefix)
    : new Array<number>(heights.length);
  let acc = stablePrefix > 0
    ? offsets[stablePrefix - 1] + heights[stablePrefix - 1] + gap
    : 0;

  for (let i = stablePrefix; i < heights.length; i += 1) {
    offsets[i] = acc;
    acc += heights[i] + gap;
  }

  return {
    heights,
    gap,
    offsets,
    totalHeight: Math.max(0, acc - gap),
    stablePrefix,
  };
}

export function findRangeForScroll(
  offsets: number[],
  totalHeight: number,
  scrollTop: number,
  viewportHeight: number,
  overscan: number,
  gap: number,
): VirtualRange {
  if (offsets.length === 0) return { start: 0, end: 0, offsetY: 0, totalHeight: 0 };
  const clampedScroll = Math.max(0, scrollTop);
  const viewport = Math.max(0, viewportHeight);

  let low = 0;
  let high = offsets.length - 1;
  let start = offsets.length - 1;
  while (low <= high) {
    const mid = (low + high) >> 1;
    const itemBottom = mid + 1 < offsets.length ? offsets[mid + 1] : totalHeight + gap;
    if (itemBottom > clampedScroll - overscan) {
      start = mid;
      high = mid - 1;
    } else {
      low = mid + 1;
    }
  }

  let end = start;
  while (end < offsets.length && offsets[end] < clampedScroll + viewport + overscan) {
    end += 1;
  }

  return { start, end, offsetY: offsets[start], totalHeight };
}

interface UseVirtualWindowOptions {
  scrollRef: RefObject<HTMLDivElement | null>;
  /** 每个虚拟项的高度（不含 gap） */
  heights: number[];
  gap: number;
  overscan?: number;
  enabled?: boolean;
}

/**
 * 确定性虚拟窗口：行高可精确计算，因此无需测量 DOM。
 * 只在视口附近渲染虚拟项，DOM 数量不随数据总量增长。
 */
export function useVirtualWindow({
  scrollRef,
  heights,
  gap,
  overscan = 6,
  enabled = true,
}: UseVirtualWindowOptions) {
  const [scrollTop, setScrollTop] = useState(0);
  const [viewportHeight, setViewportHeight] = useState(0);
  const rafRef = useRef<number | null>(null);
  const offsetsRef = useRef<OffsetSnapshot | null>(null);

  useEffect(() => {
    const element = scrollRef.current;
    if (!element || !enabled) return;

    const measure = () => setViewportHeight(element.clientHeight);
    const onScroll = () => {
      if (rafRef.current != null) return;
      rafRef.current = window.requestAnimationFrame(() => {
        rafRef.current = null;
        setScrollTop(element.scrollTop);
      });
    };

    measure();
    element.addEventListener("scroll", onScroll, { passive: true });
    const observer = typeof ResizeObserver !== "undefined" ? new ResizeObserver(measure) : null;
    observer?.observe(element);
    return () => {
      element.removeEventListener("scroll", onScroll);
      observer?.disconnect();
      if (rafRef.current != null) {
        window.cancelAnimationFrame(rafRef.current);
        rafRef.current = null;
      }
    };
  }, [scrollRef, enabled]);

  const { offsets, totalHeight } = useMemo(() => {
    const snapshot = computeOffsetsIncremental(heights, gap, offsetsRef.current);
    offsetsRef.current = snapshot;
    return snapshot;
  }, [heights, gap]);
  const range = useMemo(
    () => findRangeForScroll(offsets, totalHeight, scrollTop, viewportHeight, overscan, gap),
    [offsets, totalHeight, scrollTop, viewportHeight, overscan, gap],
  );

  const scrollToIndex = useCallback(
    (index: number) => {
      const element = scrollRef.current;
      if (!element) return;
      const target = offsets[Math.max(0, Math.min(index, offsets.length - 1))];
      if (target != null) element.scrollTop = target;
    },
    [offsets, scrollRef],
  );

  return { ...range, scrollToIndex };
}
