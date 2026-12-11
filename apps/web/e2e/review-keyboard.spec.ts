import { expect, test } from "@playwright/test";
import { mockApi } from "./fixtures/api";

test.describe("全局人脸审核", () => {
  test("方向键切换目标人物，Enter 批量确认", async ({ page }) => {
    let confirmCalls = 0;
    await mockApi(
      page,
      [
        {
          test: (p) => p.endsWith("/review/batch-confirm"),
          respond: (route) => {
            confirmCalls += 1;
            return route.fulfill({
              json: { updated: 1, person: null, feedback_effects: { prototype_rebuilt: true, rebuilt_person_ids: [] } },
            });
          },
        },
      ],
      {
        people: {
          people: [
            { id: 101, display_name: "爸爸", is_named: true, sample_count: 8, confirmed_sample_count: 5, auto_assigned_count: 2, review_pending_count: 1, representative_face_detection_id: 301 },
            { id: 102, display_name: "张三", is_named: true, sample_count: 4, confirmed_sample_count: 2, auto_assigned_count: 2, review_pending_count: 2 },
          ],
        },
        review: [
          { person_id: 101, face_detection_id: 302, similarity_score: 0.69 },
          { person_id: 102, face_detection_id: 303, similarity_score: 0.66 },
        ],
      },
    );

    await page.goto("/projects/1/people/review");
    await expect(page.getByText("快捷键")).toBeVisible();
    await expect(page.getByText("当前目标", { exact: true }).first()).toBeVisible();

    // 焦点移入审核区（点击分页按钮），方向键切换目标
    await page.getByRole("button", { name: /显示原图|显示裁剪图/ }).click();
    await page.keyboard.press("ArrowRight");
    const activeCard = page.locator("article").filter({ hasText: "张三" });
    await expect(activeCard).toBeVisible();
    await expect(activeCard.getByText("当前目标", { exact: true })).toBeVisible();

    // Enter 确认归属（当前目标全部待确认人脸）
    await page.keyboard.press("Enter");
    await expect.poll(() => confirmCalls).toBe(1);
  });
});
