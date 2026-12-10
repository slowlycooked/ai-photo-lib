import { type CSSProperties, type Key, type ReactNode, type RefObject, useLayoutEffect, useMemo, useRef, useState } from "react";

const DEFAULT_ITEM_HEIGHT = 1;
const ITEM_GAP_HEIGHT = 0.04;

interface MasonryGridProps<TItem> {
  items: TItem[];
  getKey: (item: TItem) => Key;
  getItemHeight?: (item: TItem) => number | null | undefined;
  renderItem: (item: TItem) => ReactNode;
  className?: string;
  density?: "comfortable" | "compact";
}

export type MasonryDensity = "comfortable" | "compact";

export function getMasonryColumnCount(width: number, density: MasonryDensity = "comfortable") {
  const extra = density === "compact" ? 1 : 0;
  if (width >= 1280) {
    return 5 + extra;
  }
  if (width >= 1024) {
    return 4 + extra;
  }
  if (width >= 640) {
    return 3 + extra;
  }
  return 2;
}

function useMasonryColumnCount(
  containerRef: RefObject<HTMLDivElement>,
  density: MasonryDensity,
) {
  const [columnCount, setColumnCount] = useState<number | null>(null);

  useLayoutEffect(() => {
    const updateColumnCount = () => {
      const width = containerRef.current?.getBoundingClientRect().width ?? window.innerWidth;
      setColumnCount(getMasonryColumnCount(width, density));
    };

    updateColumnCount();
    if (typeof ResizeObserver !== "undefined" && containerRef.current) {
      const observer = new ResizeObserver(updateColumnCount);
      observer.observe(containerRef.current);
      return () => observer.disconnect();
    }

    window.addEventListener("resize", updateColumnCount);
    return () => window.removeEventListener("resize", updateColumnCount);
  }, [containerRef, density]);

  return columnCount;
}

export function assignMasonryColumns<TItem>(
  items: TItem[],
  columnCount: number,
  getItemHeight?: (item: TItem) => number | null | undefined,
) {
  const safeColumnCount = Math.max(1, columnCount);
  const columns = Array.from({ length: safeColumnCount }, () => [] as TItem[]);
  const heights = Array.from({ length: safeColumnCount }, () => 0);

  for (const item of items) {
    const targetColumn = heights.indexOf(Math.min(...heights));
    const rawHeight = getItemHeight?.(item) ?? DEFAULT_ITEM_HEIGHT;
    const itemHeight = Number.isFinite(rawHeight) && rawHeight > 0 ? rawHeight : DEFAULT_ITEM_HEIGHT;

    columns[targetColumn].push(item);
    heights[targetColumn] += itemHeight + ITEM_GAP_HEIGHT;
  }

  return columns;
}

export function MasonryGrid<TItem>({
  items,
  getKey,
  getItemHeight,
  renderItem,
  className,
  density = "comfortable",
}: MasonryGridProps<TItem>) {
  const containerRef = useRef<HTMLDivElement>(null);
  const columnCount = useMasonryColumnCount(containerRef, density);
  const columns = useMemo(
    // Measure before mounting cards so a wide grid does not mount them twice.
    () => columnCount == null ? [] : assignMasonryColumns(items, columnCount, getItemHeight),
    [columnCount, getItemHeight, items],
  );
  const style = { "--masonry-columns": columnCount ?? 2 } as CSSProperties;

  return (
    <div ref={containerRef} className={["masonry-grid", className].filter(Boolean).join(" ")} style={style}>
      {columns.map((column, columnIndex) => (
        <div key={columnIndex} className="masonry-column">
          {column.map((item) => (
            <div key={getKey(item)}>{renderItem(item)}</div>
          ))}
        </div>
      ))}
    </div>
  );
}
