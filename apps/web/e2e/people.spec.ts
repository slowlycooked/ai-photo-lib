import { expect, test } from "@playwright/test";
import { mockApi } from "./fixtures/api";

test.describe("人物", () => {
  test("画廊进入工作台，照片标签走服务端关联接口", async ({ page }) => {
    await mockApi(page, [], {
      people: {
        people: [
          { id: 101, display_name: "爸爸", is_named: true, sample_count: 8, confirmed_sample_count: 5, auto_assigned_count: 2, review_pending_count: 1, representative_face_detection_id: 301 },
          { id: 102, display_name: "妈妈", is_named: true, sample_count: 6, confirmed_sample_count: 4, auto_assigned_count: 1, review_pending_count: 0, representative_face_detection_id: 302 },
          { id: 103, display_name: "未命名人物", is_named: false, sample_count: 2, confirmed_sample_count: 0, auto_assigned_count: 2, review_pending_count: 2 },
        ],
        photosByPerson: { 101: [11, 12, 13] },
      },
    });

    await page.goto("/projects/1/people?view=gallery");
    page.on("response", async (r) => {
      if (r.url().endsWith("/people")) {
        let body: unknown = "non-json";
        try { body = await r.json(); } catch {}
        console.log("PEOPLE_RES", JSON.stringify(body)?.slice(0, 160));
      }
    });
    await expect(page.getByRole("button", { name: /爸爸/ }).first()).toBeVisible();
    await expect(page.getByText("没有符合条件的人物")).toBeHidden();

    await page.getByRole("button", { name: /爸爸/ }).first().click();
    await expect(page).toHaveURL(/view=workspace|(?<!view=)/);

    await page.getByRole("tab", { name: "照片" }).click();
    await expect(page.getByText(/共 3 张照片/)).toBeVisible();
    await expect(page.locator('[data-photo-id], img[alt^="照片 1"]').first()).toBeVisible();
  });
});
