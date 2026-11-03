import { type CSSProperties, type Key, type ReactNode, useEffect, useMemo, useState } from "react";

const DEFAULT_ITEM_HEIGHT = 1;
const ITEM_GAP_HEIGHT = 0.04;

interface MobileMasonryGridProps<TItem> {
  items: TItem[];
  getKey: (item: TItem) => Key;
  getItemHeight?: (item: TItem) => number | null | undefined;
  renderItem: (item: TItem) => ReactNode;
}

// Sorted descending: the first breakpoint whose minWidth matches wins.
const COLUMN_BREAKPOINTS: Array<{ minWidth: number; columns: number }> = [
  { minWidth: 1024, columns: 4 },
  { minWidth: 640, columns: 3 },
  { minWidth: 0, columns: 2 },
];

function getColumnCount(width: number) {
  for (const breakpoint of COLUMN_BREAKPOINTS) {
    if (width >= breakpoint.minWidth) {
      return breakpoint.columns;
    }
  }
  return COLUMN_BREAKPOINTS[COLUMN_BREAKPOINTS.length - 1].columns;
}

function getInitialColumnCount() {
  if (typeof window === "undefined") {
    return COLUMN_BREAKPOINTS[COLUMN_BREAKPOINTS.length - 1].columns;
  }
  return getColumnCount(window.innerWidth);
}

function useMobileMasonryColumnCount() {
  const [columnCount, setColumnCount] = useState(getInitialColumnCount);

  useEffect(() => {
    if (typeof window.matchMedia !== "function") {
      // Legacy fallback: recompute on resize.
      const updateColumnCount = () => {
        setColumnCount(getColumnCount(window.innerWidth));
      };
      updateColumnCount();
      window.addEventListener("resize", updateColumnCount);
      return () => window.removeEventListener("resize", updateColumnCount);
    }

    // matchMedia only fires exactly at breakpoint boundaries instead of on
    // every resize frame (orientation change, browser chrome show/hide, ...).
    const queries = COLUMN_BREAKPOINTS
      .filter((breakpoint) => breakpoint.minWidth > 0)
      .map((breakpoint) => ({
        breakpoint,
        mql: window.matchMedia(`(min-width: ${breakpoint.minWidth}px)`),
      }));

    const readColumns = () => {
      for (const { breakpoint, mql } of queries) {
        if (mql.matches) {
          setColumnCount(breakpoint.columns);
          return;
        }
      }
      setColumnCount(COLUMN_BREAKPOINTS[COLUMN_BREAKPOINTS.length - 1].columns);
    };

    readColumns();
    const listeners = queries.map(({ mql }) => {
      const handler = () => readColumns();
      mql.addEventListener("change", handler);
      return { mql, handler };
    });
    return () => {
      for (const { mql, handler } of listeners) {
        mql.removeEventListener("change", handler);
      }
    };
  }, []);

  return columnCount;
}

export function assignMobileMasonryColumns<TItem>(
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

export function MobileMasonryGrid<TItem>({
  items,
  getKey,
  getItemHeight,
  renderItem,
}: MobileMasonryGridProps<TItem>) {
  const columnCount = useMobileMasonryColumnCount();
  const columns = useMemo(
    () => assignMobileMasonryColumns(items, columnCount, getItemHeight),
    [columnCount, getItemHeight, items],
  );
  const style = { "--mobile-grid-columns": columnCount } as CSSProperties;

  return (
    <div className="mobile-grid" style={style}>
      {columns.map((column, columnIndex) => (
        <div key={columnIndex} className="mobile-grid-column">
          {column.map((item) => (
            <div key={getKey(item)}>{renderItem(item)}</div>
          ))}
        </div>
      ))}
    </div>
  );
}
