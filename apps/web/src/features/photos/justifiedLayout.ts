import type { Photo } from "@/api";

export interface JustifiedRowItem {
  photo: Photo;
  aspect: number;
}

export interface JustifiedRow {
  items: JustifiedRowItem[];
  height: number;
  align: "justify" | "left";
}

export interface JustifiedOptions {
  containerWidth: number;
  targetRowHeight: number;
  gap: number;
  minRowHeight: number;
  maxRowHeight: number;
  /** 缺失宽高时的回退比例 */
  fallbackAspect: number;
}

export const DEFAULT_JUSTIFIED_OPTIONS: Omit<JustifiedOptions, "containerWidth"> = {
  targetRowHeight: 240,
  gap: 8,
  minRowHeight: 180,
  maxRowHeight: 320,
  fallbackAspect: 4 / 3,
};

function clamp(value: number, min: number, max: number) {
  return Math.min(max, Math.max(min, value));
}

export function photoAspect(photo: Photo, fallbackAspect = DEFAULT_JUSTIFIED_OPTIONS.fallbackAspect): number {
  if (photo.width && photo.height && photo.width > 0 && photo.height > 0) {
    return photo.width / photo.height;
  }
  return fallbackAspect;
}

function innerWidth(containerWidth: number, itemCount: number, gap: number) {
  return containerWidth - gap * (itemCount - 1);
}

/**
 * 等高行布局：按给定顺序消费照片，行内按宽高比分摊容器宽度。
 * 末行左对齐、不放大；单张超宽照片按容器宽度定高。
 */
export function buildJustifiedRows(
  items: Photo[],
  options: JustifiedOptions,
): JustifiedRow[] {
  const { containerWidth, targetRowHeight, gap, minRowHeight, maxRowHeight, fallbackAspect } = options;
  if (items.length === 0 || containerWidth <= 0) return [];

  const rows: JustifiedRow[] = [];
  let current: JustifiedRowItem[] = [];
  let aspectSum = 0;

  for (const photo of items) {
    const aspect = photoAspect(photo, fallbackAspect);
    current.push({ photo, aspect });
    aspectSum += aspect;

    const widthAtTarget = aspectSum * targetRowHeight + gap * (current.length - 1);
    if (widthAtTarget >= containerWidth) {
      const height = innerWidth(containerWidth, current.length, gap) / aspectSum;
      rows.push({
        items: current,
        height: clamp(height, minRowHeight, maxRowHeight),
        align: "justify",
      });
      current = [];
      aspectSum = 0;
    }
  }

  if (current.length > 0) {
    rows.push({ items: current, height: targetRowHeight, align: "left" });
  }
  return rows;
}

export function rowItemWidth(item: JustifiedRowItem, row: JustifiedRow, gap: number): number {
  return item.aspect * row.height;
}
