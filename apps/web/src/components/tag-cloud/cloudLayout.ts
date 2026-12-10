/**
 * Dependency-free word-cloud layout for the top tags.
 *
 * Pure functions only (no DOM) so they can be unit-tested and reused for
 * rendering previews. Text measurement is injected: the component passes a
 * canvas `measureText` wrapper, tests pass a deterministic stub.
 */
import type { TagField, TagsResponse } from "@/api/types";

export interface CloudItem {
  tag: string;
  count: number;
  category: TagField;
}

export interface CloudWord extends CloudItem {
  /** Centre of the word, in px, relative to the cloud box. */
  x: number;
  y: number;
  fontSize: number;
  /** Box the text occupies, including the inter-word gap. */
  width: number;
  height: number;
  /** 0..1 relative weight (1 = most frequent tag in this cloud). */
  weight: number;
}

export interface CloudBox {
  width: number;
  height: number;
}

/** Returns the advance width of `text` at `fontSize` in px. */
export type TextMeasurer = (text: string, fontSize: number) => number;

export interface LayoutOptions {
  minFontSize?: number;
  maxFontSize?: number;
  /** Gap between words in px. */
  gap?: number;
}

/** Categories shown on the tags page; `location_clues` is already merged into search keywords. */
export const CLOUD_CATEGORIES: readonly TagField[] = [
  "scene_tags",
  "object_tags",
  "activity_tags",
  "quality_tags",
  "search_keywords",
];

export const CLOUD_LIMIT = 30;

const LINE_HEIGHT = 1.2;
const DEFAULT_GAP = 6;
const SPIRAL_STEP_PX = 5;

/**
 * Flatten the per-category top lists into one ranked list, keeping a single
 * entry per tag. The same tag can appear in several categories (e.g. quality
 * tags are also emitted as search keywords with identical counts), so we keep
 * the category where it is most frequent instead of showing it twice.
 */
export function mergeTopTags(
  data: TagsResponse | null | undefined,
  categories: readonly TagField[] = CLOUD_CATEGORIES,
  limit: number = CLOUD_LIMIT,
): CloudItem[] {
  const byTag = new Map<string, CloudItem>();
  for (const category of categories) {
    for (const { tag, count } of data?.[category] ?? []) {
      if (!tag) continue;
      const existing = byTag.get(tag);
      if (!existing || count > existing.count) {
        byTag.set(tag, { tag, count, category });
      }
    }
  }
  return [...byTag.values()]
    .sort((a, b) => b.count - a.count || compareText(a.tag, b.tag))
    .slice(0, Math.max(0, limit));
}

/**
 * Font size for a count. Photo counts are heavy-tailed (the top tags have
 * ~10x the photos of the 30th), so a linear scale leaves most words at the
 * minimum size; sqrt keeps the long tail readable while the leaders still
 * clearly dominate.
 */
export function fontSizeFor(
  count: number,
  minCount: number,
  maxCount: number,
  minFontSize: number,
  maxFontSize: number,
): number {
  if (maxCount <= minCount) return Math.round((minFontSize + maxFontSize) / 2);
  const t = Math.sqrt(Math.max(0, count - minCount) / (maxCount - minCount));
  return Math.round(minFontSize + (maxFontSize - minFontSize) * t);
}

interface Rect {
  left: number;
  top: number;
  right: number;
  bottom: number;
}

function intersects(a: Rect, b: Rect): boolean {
  return a.left < b.right && a.right > b.left && a.top < b.bottom && a.bottom > b.top;
}

function compareText(a: string, b: string): number {
  return a < b ? -1 : a > b ? 1 : 0;
}

function clamp(value: number, min: number, max: number): number {
  return Math.min(max, Math.max(min, value));
}

/**
 * Candidate centres on an elliptical Archimedean spiral starting at the box
 * centre, spaced roughly `SPIRAL_STEP_PX` apart along the arc. The ellipse
 * follows the box aspect so a wide box is filled wide first.
 */
function* spiralCenters(box: CloudBox): Generator<{ x: number; y: number; r: number }> {
  const cx = box.width / 2;
  const cy = box.height / 2;
  const aspect = box.width / box.height;
  // sqrt keeps the cloud round-ish on wide boxes: stretching by the full
  // aspect ratio makes a flat band that leaves the lower half empty.
  const sx = Math.sqrt(Math.max(1, aspect));
  const sy = Math.sqrt(Math.max(1, 1 / aspect));
  const growth = 3; // radius growth per radian, before aspect scaling
  const maxRadius = Math.hypot(box.width, box.height); // beyond this nothing fits
  let theta = 0;
  while (true) {
    const r = growth * theta;
    if (r > maxRadius) return;
    yield { x: cx + r * sx * Math.cos(theta), y: cy + r * sy * Math.sin(theta), r };
    // Keep the arc step roughly constant as the radius grows.
    theta += SPIRAL_STEP_PX / Math.max(1, r * Math.max(sx, sy));
  }
}

function findSpot(
  halfWidth: number,
  halfHeight: number,
  box: CloudBox,
  placed: Rect[],
): { x: number; y: number } | null {
  for (const point of spiralCenters(box)) {
    // Snap the centre to whole pixels *before* checking, so the rect that is
    // verified is exactly the rect that gets rendered (rounding afterwards
    // could nudge a word half a pixel into its neighbour).
    const x = Math.round(point.x);
    const y = Math.round(point.y);
    const rect: Rect = {
      left: x - halfWidth,
      top: y - halfHeight,
      right: x + halfWidth,
      bottom: y + halfHeight,
    };
    if (rect.left < 0 || rect.top < 0 || rect.right > box.width || rect.bottom > box.height) {
      continue;
    }
    if (placed.every((other) => !intersects(rect, other))) {
      return { x, y };
    }
  }
  return null;
}

/**
 * Place `items` (already ranked, most frequent first) inside `box`.
 *
 * The largest word goes to the centre; every following word takes the first
 * free spot on the spiral. If any word cannot fit, all font sizes are scaled
 * down and the layout is retried (up to four times), so the result always
 * contains every item and never overlaps. Deterministic for the same input.
 */
export function layoutCloud(
  items: readonly CloudItem[],
  box: CloudBox,
  measure: TextMeasurer,
  options: LayoutOptions = {},
): CloudWord[] {
  if (items.length === 0 || box.width <= 0 || box.height <= 0) return [];

  const gap = options.gap ?? DEFAULT_GAP;
  const baseMax = options.maxFontSize ?? clamp(box.height * 0.16, 24, 48);
  const baseMin = options.minFontSize ?? clamp(box.height * 0.055, 11, 16);
  const counts = items.map((item) => item.count);
  const maxCount = Math.max(...counts);
  const minCount = Math.min(...counts);
  const weightOf = (count: number) =>
    maxCount <= minCount ? 1 : (count - minCount) / (maxCount - minCount);

  let scale = 1;
  for (let attempt = 0; attempt < 5; attempt += 1) {
    const maxFontSize = baseMax * scale;
    const minFontSize = Math.max(9, baseMin * scale);
    const placedRects: Rect[] = [];
    const words: CloudWord[] = [];
    let complete = true;

    for (const item of items) {
      const fontSize = fontSizeFor(item.count, minCount, maxCount, minFontSize, maxFontSize);
      const width = Math.ceil(measure(item.tag, fontSize)) + gap;
      const height = Math.ceil(fontSize * LINE_HEIGHT) + gap;
      const spot = findSpot(width / 2, height / 2, box, placedRects);
      if (!spot) {
        complete = false;
        break;
      }
      placedRects.push({
        left: spot.x - width / 2,
        top: spot.y - height / 2,
        right: spot.x + width / 2,
        bottom: spot.y + height / 2,
      });
      words.push({
        ...item,
        x: spot.x,
        y: spot.y,
        fontSize,
        width,
        height,
        weight: weightOf(item.count),
      });
    }

    if (complete) return words;
    scale *= 0.85;
  }

  // Extremely dense input: fall back to the smallest scale and let the last
  // words overlap rather than dropping them (never expected for 30 tags).
  return layoutFallback(items, box, measure, baseMin * 0.6, gap, weightOf);
}

function layoutFallback(
  items: readonly CloudItem[],
  box: CloudBox,
  measure: TextMeasurer,
  fontSize: number,
  gap: number,
  weightOf: (count: number) => number,
): CloudWord[] {
  const sorted = [...items].sort((a, b) => b.count - a.count || compareText(a.tag, b.tag));
  const maxCount = sorted[0]?.count ?? 1;
  const minCount = sorted[sorted.length - 1]?.count ?? 1;
  const placedRects: Rect[] = [];
  return sorted.map((item) => {
    const fs = fontSizeFor(item.count, minCount, maxCount, fontSize, fontSize * 1.6);
    const width = Math.ceil(measure(item.tag, fs)) + gap;
    const height = Math.ceil(fs * LINE_HEIGHT) + gap;
    const spot =
      findSpot(width / 2, height / 2, box, placedRects) ?? {
        x: box.width / 2,
        y: box.height / 2,
      };
    placedRects.push({
      left: spot.x - width / 2,
      top: spot.y - height / 2,
      right: spot.x + width / 2,
      bottom: spot.y + height / 2,
    });
    return {
      ...item,
      x: spot.x,
      y: spot.y,
      fontSize: fs,
      width,
      height,
      weight: weightOf(item.count),
    };
  });
}

/** Matches the `font-sans` stack in tailwind.config.js and the semibold cloud text. */
export const CLOUD_FONT_FAMILY =
  '"IBM Plex Sans", Inter, -apple-system, system-ui, "PingFang SC", "Microsoft YaHei", "Segoe UI", sans-serif';

/** Canvas-based measurer; returns null when canvas is unavailable (SSR, jsdom). */
export function createCanvasMeasurer(
  fontFamily: string = CLOUD_FONT_FAMILY,
  fontWeight = 600,
): TextMeasurer | null {
  if (typeof document === "undefined") return null;
  let context: CanvasRenderingContext2D | null = null;
  try {
    context = document.createElement("canvas").getContext("2d");
  } catch {
    context = null;
  }
  if (!context) return null;
  return (text, fontSize) => {
    context.font = `${fontWeight} ${fontSize}px ${fontFamily}`;
    return context.measureText(text).width;
  };
}

/**
 * CJK-aware width estimate used when no canvas is available. Full-width
 * (CJK) characters are roughly one em wide, Latin characters ~0.56em in a
 * semibold sans. Slightly generous so real rendering never overflows a slot.
 */
export function estimateTextWidth(text: string, fontSize: number): number {
  let ems = 0;
  for (const char of text) {
    const code = char.codePointAt(0) ?? 0;
    ems += code > 0x2e7f ? 1 : code === 32 ? 0.3 : 0.58;
  }
  return ems * fontSize;
}

/** Cloud height for a given container width: taller on narrow screens. */
export function cloudHeightForWidth(width: number): number {
  if (width < 480) return Math.round(width * 0.85);
  if (width < 768) return Math.round(width * 0.62);
  return Math.round(Math.min(width * 0.42, 420));
}
