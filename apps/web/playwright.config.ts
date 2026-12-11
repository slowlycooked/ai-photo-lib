import { defineConfig } from "@playwright/test";

// E2E 走系统 Chrome（安装时跳过浏览器下载），API 全部在浏览器层 mock，不依赖后端。
export default defineConfig({
  testDir: "./e2e",
  timeout: 30_000,
  fullyParallel: true,
  use: {
    baseURL: "http://127.0.0.1:4174",
    channel: "chrome",
    headless: true,
  },
  webServer: {
    command: "npm run dev -- --port 4174 --strictPort",
    url: "http://127.0.0.1:4174",
    reuseExistingServer: true,
    stdout: "ignore",
    stderr: "pipe",
  },
});
