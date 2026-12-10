import { describe, expect, it } from "vitest";

import type { TagsResponse } from "@/api/types";
import {
  CLOUD_CATEGORIES,
  CLOUD_LIMIT,
  cloudHeightForWidth,
  estimateTextWidth,
  fontSizeFor,
  layoutCloud,
  mergeTopTags,
  type CloudItem,
  type CloudWord,
} from "./cloudLayout";

/** Deterministic measurer: full-width chars 1em, Latin 0.58em. */
const fakeMeasure = (text: string, fontSize: number) => estimateTextWidth(text, fontSize);

function buildItems(n: number): CloudItem[] {
  const categories = CLOUD_CATEGORIES;
  return Array.from({ length: n }, (_, index) => ({
    tag: `标签${index}`,
    // Heavy tail like real data: leader ~25k, 30th ~2k.
    count: Math.round(25000 / (1 + index * 0.9)),
    category: categories[index % categories.length],
  }));
}

function rectsOverlap(a: CloudWord, b: CloudWord): boolean {
  return (
    Math.abs(a.x - b.x) < (a.width + b.width) / 2 &&
    Math.abs(a.y - b.y) < (a.height + b.height) / 2
  );
}

describe("mergeTopTags", () => {
  it("flattens categories, keeps the max entry per tag and ranks by count", () => {
    const data: TagsResponse = {
      scene_tags: [
        { tag: "户外", count: 13078 },
        { tag: "公园", count: 2878 },
      ],
      object_tags: [{ tag: "树木", count: 7199 }],
      activity_tags: [],
      quality_tags: [{ tag: "清晰", count: 25129 }],
      // "清晰" is also a search keyword (same photos) and must not appear twice.
      search_keywords: [
        { tag: "清晰", count: 25129 },
        { tag: "人物", count: 23253 },
      ],
    };

    const merged = mergeTopTags(data);

    expect(merged.map((item) => item.tag)).toEqual(["清晰", "人物", "户外", "树木", "公园"]);
    expect(merged[0].category).toBe("quality_tags"); // first category wins on a tie
    expect(merged[2].category).toBe("scene_tags");
  });

  it("keeps the category with the higher count when they differ", () => {
    const data = {
      scene_tags: [{ tag: "海滩", count: 10 }],
      object_tags: [{ tag: "海滩", count: 40 }],
      activity_tags: [],
      quality_tags: [],
      search_keywords: [],
    } satisfies TagsResponse;

    expect(mergeTopTags(data)[0]).toEqual({ tag: "海滩", count: 40, category: "object_tags" });
  });

  it("limits to the cloud size and tolerates missing data", () => {
    expect(mergeTopTags(null)).toEqual([]);
    expect(mergeTopTags(undefined)).toEqual([]);
    expect(mergeTopTags(buildResponse(50)).length).toBe(CLOUD_LIMIT);
    expect(mergeTopTags(buildResponse(50), undefined, 5).length).toBe(5);
  });

  it("ignores empty tags and categories outside the displayed set", () => {
    const data: TagsResponse = {
      scene_tags: [{ tag: "", count: 99 }],
      object_tags: [],
      activity_tags: [],
      quality_tags: [],
      search_keywords: [{ tag: "夜景", count: 3 }],
      location_clues: [{ tag: "中国", count: 16000 }],
    };

    expect(mergeTopTags(data).map((item) => item.tag)).toEqual(["夜景"]);
  });

  function buildResponse(tagsPerCategory: number): TagsResponse {
    const make = (prefix: string) =>
      Array.from({ length: tagsPerCategory }, (_, index) => ({
        tag: `${prefix}${index}`,
        count: tagsPerCategory - index,
      }));
    return {
      scene_tags: make("s"),
      object_tags: make("o"),
      activity_tags: make("a"),
      quality_tags: make("q"),
      search_keywords: make("k"),
    };
  }
});

describe("fontSizeFor", () => {
  it("uses a sqrt scale so the long tail stays readable", () => {
    const size = (count: number) => fontSizeFor(count, 100, 25000, 12, 48);
    expect(size(25000)).toBe(48);
    expect(size(100)).toBe(12);
    // Half-way in sqrt space is 1/4 of the way in count space.
    expect(size(100 + (25000 - 100) / 4)).toBe(30);
    expect(size(6300)).toBeGreaterThan(size(3000));
  });

  it("falls back to the middle size when every count is equal", () => {
    expect(fontSizeFor(7, 7, 7, 10, 30)).toBe(20);
  });
});

describe("layoutCloud", () => {
  it("returns nothing for empty input or an empty box", () => {
    expect(layoutCloud([], { width: 900, height: 380 }, fakeMeasure)).toEqual([]);
    expect(layoutCloud(buildItems(5), { width: 0, height: 0 }, fakeMeasure)).toEqual([]);
  });

  it("centres a single word", () => {
    const [word] = layoutCloud(buildItems(1), { width: 600, height: 300 }, fakeMeasure);
    expect(word.x).toBe(300);
    expect(word.y).toBe(150);
    expect(word.weight).toBe(1);
  });

  it("places 30 words without overlaps inside the box, largest first at the centre", () => {
    const box = { width: 960, height: 400 };
    const items = buildItems(30);
    const words = layoutCloud(items, box, fakeMeasure);

    expect(words.length).toBe(30);
    expect(words.map((word) => word.tag)).toEqual(items.map((item) => item.tag));
    for (let i = 0; i < words.length; i += 1) {
      const word = words[i];
      expect(word.x - word.width / 2).toBeGreaterThanOrEqual(0);
      expect(word.y - word.height / 2).toBeGreaterThanOrEqual(0);
      expect(word.x + word.width / 2).toBeLessThanOrEqual(box.width);
      expect(word.y + word.height / 2).toBeLessThanOrEqual(box.height);
      for (let j = i + 1; j < words.length; j += 1) {
        expect(rectsOverlap(word, words[j])).toBe(false);
      }
    }
    // The leader sits at the centre and is the biggest word.
    expect(words[0].x).toBe(box.width / 2);
    expect(words[0].y).toBe(box.height / 2);
    expect(words[0].fontSize).toBe(Math.max(...words.map((word) => word.fontSize)));
    // Font size never increases as counts fall.
    for (let i = 1; i < words.length; i += 1) {
      expect(words[i].fontSize).toBeLessThanOrEqual(words[i - 1].fontSize);
    }
  });

  it("shrinks the layout until everything fits in a tiny box", () => {
    const box = { width: 320, height: 220 };
    const words = layoutCloud(buildItems(30), box, fakeMeasure);

    expect(words.length).toBe(30);
    for (let i = 0; i < words.length; i += 1) {
      expect(words[i].x + words[i].width / 2).toBeLessThanOrEqual(box.width);
      expect(words[i].y + words[i].height / 2).toBeLessThanOrEqual(box.height);
      for (let j = i + 1; j < words.length; j += 1) {
        expect(rectsOverlap(words[i], words[j])).toBe(false);
      }
    }
  });

  it("is deterministic", () => {
    const box = { width: 900, height: 380 };
    expect(layoutCloud(buildItems(30), box, fakeMeasure)).toEqual(
      layoutCloud(buildItems(30), box, fakeMeasure),
    );
  });
});

describe("estimateTextWidth", () => {
  it("treats CJK as one em and Latin as narrower", () => {
    expect(estimateTextWidth("户外", 20)).toBe(40);
    expect(estimateTextWidth("ab", 20)).toBeCloseTo(23.2);
    expect(estimateTextWidth("a b", 20)).toBeCloseTo(20 * (0.58 + 0.3 + 0.58));
  });
});

describe("cloudHeightForWidth", () => {
  it("is taller on narrow screens and capped on wide ones", () => {
    expect(cloudHeightForWidth(360)).toBe(306);
    expect(cloudHeightForWidth(600)).toBe(372);
    expect(cloudHeightForWidth(1400)).toBe(420);
    expect(cloudHeightForWidth(900)).toBeLessThan(cloudHeightForWidth(1400));
  });
});
