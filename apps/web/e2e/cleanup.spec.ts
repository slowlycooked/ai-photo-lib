import { expect, test } from "@playwright/test";
import { mockApi } from "./fixtures/api";

test.describe("清理审核", () => {
  test("三工作区切换与安全边界文案", async ({ page }) => {
    await mockApi(
      page,
      [],
      {
        quarantine: {
          calibration: {
            labeled_total: 42,
            target_sample_size: 300,
            minimum_per_label: 10,
            false_positive: 1,
            precision: 0.9,
            recall: 0.8,
            ready_for_auto_move: false,
            categories: [],
          },
        },
      },
    );

    await page.goto("/projects/1/photo-quarantine");

    // 安全边界文案（PRD 原文关键句）
    await expect(page.getByText(/页面只写入删除清单/)).toBeVisible();

    await page.getByRole("tab", { name: "分析与校准" }).click();
    await expect(page.getByText("已标注", { exact: true })).toBeVisible();

    await page.getByRole("tab", { name: "调度设置" }).click();
    await expect(page.getByText("夜间跑批设置")).toBeVisible();
    await expect(page.getByRole("button", { name: /保存设置/ })).toBeVisible();
  });
});
