import { test, expect } from "@playwright/test";
import AxeBuilder from "@axe-core/playwright";
import { mockApi, photo } from "./fixtures/api";

// 对核心页面做严重/致命级可访问性扫描；颜色对比度单独跟进（见 summary）
async function scan(page: import("@playwright/test").Page, path: string) {
  await page.goto(path);
  const results = await new AxeBuilder({ page }).disableRules(["color-contrast"]).analyze();
  const serious = results.violations.filter((v) => v.impact === "serious" || v.impact === "critical");
  expect(serious.map((v) => `${v.id}:${v.nodes.length}`)).toEqual([]);
}

test.describe("可访问性扫描（serious/critical）", () => {
  test("照片页", async ({ page }) => {
    await mockApi(page, [], { photoLibrary: { items: [photo(1), photo(2), photo(3)] } });
    await scan(page, "/photos");
  });

  test("人物画廊", async ({ page }) => {
    await mockApi(page, [], {
      people: {
        people: [
          { id: 101, display_name: "爸爸", is_named: true, sample_count: 8, confirmed_sample_count: 5, auto_assigned_count: 2, review_pending_count: 1 },
        ],
      },
    });
    await scan(page, "/projects/1/people?view=gallery");
  });

  test("标签页", async ({ page }) => {
    await mockApi(page, [], {
      tags: {
        scene_tags: [{ tag: "户外", count: 100 }],
        object_tags: [{ tag: "树木", count: 90 }],
        activity_tags: [{ tag: "拍照", count: 80 }],
        quality_tags: [{ tag: "清晰", count: 70 }],
        search_keywords: [{ tag: "人物", count: 60 }],
        location_clues: [],
      },
    });
    await scan(page, "/tags");
  });
});
