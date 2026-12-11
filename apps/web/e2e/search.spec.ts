import { expect, test } from "@playwright/test";
import { mockApi, photo } from "./fixtures/api";

test.describe("AI 搜索", () => {
  test("V3 结果分组、条件解释与共享详情", async ({ page }) => {
    const results = [photo(7), photo(8), photo(9)];
    const searchPayload = {
          query: "2019 海边",
          total: 3,
          page: 1,
          page_size: 50,
          items: results.map((item, index) => ({
            ...item,
            photo_id: item.id,
            thumbnail_url: `/api/projects/1/photos/${item.id}/thumbnail`,
            caption: "海边",
            matched_tags: ["海边"],
            score: 1 - index * 0.1,
            match_group: index === 0 ? "matched" : "partial_match",
          })),
          search_version: "v3",
          search_status: "complete",
          matched_count: 1,
          partial_match_count: 2,
          counts_exact: true,
          interpretation: {
            conditions: [
              {
                id: "c1",
                kind: "semantic",
                text: "海边",
                grounding_status: "not_applicable",
                requirement: "required",
              },
            ],
            logic: "c1",
            required_condition_ids: ["c1"],
            preference_ids: [],
            unbound: [],
          },
    };
    await mockApi(
      page,
      [{ test: (p) => p.endsWith("/search"), respond: (route) => route.fulfill({ json: searchPayload }) }],
      { photoLibrary: { items: results } },
    );

    await page.goto("/search?q=2019%20%E6%B5%B7%E8%BE%B9");

    await expect(page.getByTestId("v3-group-matched")).toContainText("完整匹配");
    await expect(page.getByTestId("v3-group-partial")).toContainText("可能相关");
    await expect(page.getByText("完整匹配 1 张，可能相关 2 张")).toBeVisible();

    // 条件解释默认折叠
    await page.getByRole("button", { name: /条件解释/ }).click();
    await expect(page.getByText("海边").first()).toBeVisible();

    // 打开共享 Inspector（含匹配依据）
    await page.locator('[data-testid="search-results-grid"] [data-photo-id="7"]').click();
    const inspector = page.getByRole("complementary", { name: "照片详情" });
    await expect(inspector).toBeVisible();
    await expect(inspector).toContainText("匹配依据");
  });
});
