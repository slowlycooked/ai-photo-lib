import { expect, test } from "@playwright/test";
import { mockApi, photo, photoListOverride } from "./fixtures/api";

test.describe("照片工作区", () => {
  test("浏览、打开非模态详情并切换目标照片", async ({ page }) => {
    const items = Array.from({ length: 24 }, (_, i) =>
      photo(100 + i, 1, i % 2 === 0 ? 3000 : 2000, i % 2 === 0 ? 2000 : 3000),
    );
    await mockApi(page, [photoListOverride(items)], { photoLibrary: { items } });

    await page.goto("/photos");

    await expect(page.getByText("可浏览")).toContainText("24");
    await expect(page.locator('[data-testid="search-results-grid"], [data-photo-id]').first()).toBeVisible();

    await page.locator('[data-photo-id="100"]').click();
    const inspector = page.getByRole("complementary", { name: "照片详情" });
    await expect(inspector).toBeVisible();
    await expect(inspector).toContainText("IMG_100.jpg");

    // 非模态：画廊仍可点击，详情随之切换
    await page.locator('[data-photo-id="101"]').click();
    await expect(inspector).toContainText("IMG_101.jpg");

    // Esc 关闭详情
    await page.keyboard.press("Escape");
    await expect(inspector).toBeHidden();
  });
});
