import { test } from "@playwright/test";
import { mockApi, photo } from "./fixtures/api";

test("log all", async ({ page }) => {
  await mockApi(page, [], { photoLibrary: { items: [photo(100)] } });
  await page.route("**/*", (route) => {
    const u = route.request().url();
    if (u.includes("/api/")) console.log("LOGGER", u.replace("http://127.0.0.1:4174", ""));
    return route.fallback();
  });
  await page.goto("/photos");
  await page.waitForTimeout(1000);
  console.log("TILES", await page.evaluate(() => document.querySelectorAll("[data-photo-id]").length));
});
