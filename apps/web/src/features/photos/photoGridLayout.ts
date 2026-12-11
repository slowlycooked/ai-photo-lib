import { useMemo } from "react";
import type { ReactNode } from "react";
import { buildJustifiedRows, DEFAULT_JUSTIFIED_OPTIONS, type PhotoTileData } from "./justifiedLayout";
import type { GalleryRowHeight } from "./galleryPreferences";

export interface PhotoGridGroup {
  key: string;
  /** 为空时不渲染分组标题（例如无分组的搜索结果） */
  label?: string;
  items: PhotoTileData[];
  /** 分组标题右侧的计数说明（搜索结果用） */
  headerNote?: ReactNode;
  headerHint?: string;
  /** 测试与无障碍定位用（同时把标题升级为 h2） */
  testId?: string;
  /** 分组标题 id，供 aria-labelledby */
  headerId?: string;
}

export type PhotoGridEntry =
  | {
      type: "month";
      key: string;
      label?: string;
      testId?: string;
      headerId?: string;
      note?: ReactNode;
      hint?: string;
      height: number;
    }
  | {
      type: "row";
      groupKey: string;
      startIndex: number;
      photos: PhotoTileData[];
      height: number;
      widths: number[];
    };

export const PHOTO_GRID_GAP = 8;
export const MONTH_HEADER_HEIGHT = 40;

interface LayoutOptions {
  groups: PhotoGridGroup[];
  mode: "large" | "compact";
  containerWidth: number;
  rowHeight: GalleryRowHeight;
  compactSize?: number;
}

/**
 * 网格布局纯推导：月份标题 + 等高行（或紧凑方块行）。
 * 供 PhotoGrid 渲染和工作区虚拟化共用，保证 DOM 与偏移一致。
 */
export function usePhotoGridEntries({
  groups,
  mode,
  containerWidth,
  rowHeight,
  compactSize = 132,
}: LayoutOptions) {
  return useMemo<{ entries: PhotoGridEntry[]; heights: number[] }>(() => {
    const entries: PhotoGridEntry[] = [];
    let orderedIndex = 0;
    for (const group of groups) {
      const hasHeader = Boolean(group.label) || Boolean(group.testId) || Boolean(group.headerNote) || Boolean(group.headerHint);
      if (hasHeader) {
        entries.push({
          type: "month",
          key: group.key,
          label: group.label,
          testId: group.testId,
          headerId: group.headerId,
          note: group.headerNote,
          hint: group.headerHint,
          height:
            MONTH_HEADER_HEIGHT +
            (group.headerNote ? 22 : 0) +
            (group.headerHint ? 18 : 0),
        });
      }
      if (group.items.length === 0 || containerWidth <= 0) {
        continue;
      }
      if (mode === "compact") {
        const columns = Math.max(2, Math.floor((containerWidth + PHOTO_GRID_GAP) / (compactSize + PHOTO_GRID_GAP)));
        for (let i = 0; i < group.items.length; i += columns) {
          const photos = group.items.slice(i, i + columns);
          entries.push({
            type: "row",
            groupKey: group.key,
            startIndex: orderedIndex + i,
            photos,
            height: compactSize,
            widths: photos.map(() => compactSize),
          });
        }
      } else {
        const rows = buildJustifiedRows(group.items, {
          containerWidth,
          targetRowHeight: rowHeight,
          gap: PHOTO_GRID_GAP,
          minRowHeight: 180,
          maxRowHeight: 320,
          fallbackAspect: DEFAULT_JUSTIFIED_OPTIONS.fallbackAspect,
        });
        let offset = 0;
        for (const row of rows) {
          const photos = row.items.map((item) => item.photo);
          entries.push({
            type: "row",
            groupKey: group.key,
            startIndex: orderedIndex + offset,
            photos,
            height: row.height,
            widths: row.items.map((item) => item.aspect * row.height),
          });
          offset += photos.length;
        }
      }
      orderedIndex += group.items.length;
    }
    const heights = entries.map((entry) => entry.height);
    return { entries, heights };
  }, [groups, mode, containerWidth, rowHeight, compactSize]);
}
