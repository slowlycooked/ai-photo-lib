#!/usr/bin/env node

import { chromium } from "@playwright/test";
import { mkdir, writeFile } from "node:fs/promises";
import { resolve } from "node:path";

const baseUrl = process.env.PERF_BASE_URL ?? "http://127.0.0.1:18088";
const projectId = Number(process.env.PERF_PROJECT_ID ?? 0);
const runs = Number(process.env.PERF_RUNS ?? 3);
const outputDir = resolve(process.env.PERF_OUTPUT_DIR ?? "../reports/ui-v2.1");
const storageStatePath = process.env.PERF_AUTH_STORAGE_STATE;

if (!Number.isInteger(projectId) || projectId <= 0) {
  console.error("PERF_PROJECT_ID is required");
  process.exit(2);
}

if (runs < 1 || runs > 10) {
  console.error("PERF_RUNS must be between 1 and 10");
  process.exit(2);
}

const environment = {
  base_url: baseUrl,
  project_id: projectId,
  runs,
  browser: "chromium",
  viewport: { width: 1440, height: 900 },
  auth: storageStatePath ? "storage-state" : "browser-default",
  started_at: new Date().toISOString(),
};

function percentile(values, fraction) {
  const sorted = [...values].sort((a, b) => a - b);
  const index = Math.min(sorted.length - 1, Math.ceil(sorted.length * fraction) - 1);
  return sorted[index] ?? null;
}

function summarize(name, samples) {
  const values = samples.map((sample) => sample.duration_ms);
  const max = samples.reduce(
    (current, sample) => (sample.dom_count > current.dom_count ? sample : current),
    samples[0],
  );
  return {
    scenario: name,
    samples,
    duration_ms: {
      p50: percentile(values, 0.5),
      p95: percentile(values, 0.95),
      max: Math.max(...values),
    },
    max_dom_count: max?.dom_count ?? 0,
  };
}

async function installObservers(page) {
  await page.addInitScript(() => {
    window.__perfSamples = { long_tasks: 0, lcp: null };
    new PerformanceObserver((list) => {
      window.__perfSamples.long_tasks += list.getEntries().filter((entry) => entry.duration > 50).length;
    }).observe({ type: "longtask", buffered: true });
    new PerformanceObserver((list) => {
      const entries = list.getEntries();
      window.__perfSamples.lcp = entries.at(-1)?.startTime ?? window.__perfSamples.lcp;
    }).observe({ type: "largest-contentful-paint", buffered: true });
  });
}

async function timedScenario(browser, name, run, action) {
  const context = await browser.newContext({
    viewport: environment.viewport,
    storageState: storageStatePath,
  });
  const page = await context.newPage();
  let requestCount = 0;
  page.on("request", (request) => {
    if (request.url().includes("/api/")) requestCount += 1;
  });
  await installObservers(page);

  const started = performance.now();
  try {
    await action(page);
    const duration = performance.now() - started;
    const metrics = await page.evaluate(() => ({
      dom_count: document.querySelectorAll("[data-photo-id]").length,
      long_tasks: window.__perfSamples.long_tasks,
      lcp_ms: window.__perfSamples.lcp,
    }));
    return {
      name,
      run,
      duration_ms: Number(duration.toFixed(2)),
      api_request_count: requestCount,
      ...metrics,
    };
  } finally {
    await context.close();
  }
}

async function waitForPhotos(page, minimum = 1) {
  await page.waitForFunction(
    (min) => document.querySelectorAll("[data-photo-id]").length >= min,
    minimum,
    { timeout: 30_000 },
  );
}

const browser = await chromium.launch({ channel: "chrome", headless: true });
const scenarios = new Map();

const record = (name, sample) => {
  const samples = scenarios.get(name) ?? [];
  samples.push(sample);
  scenarios.set(name, samples);
};

try {
  for (let run = 1; run <= runs; run += 1) {
    const photosUrl = `${baseUrl}/photos`;
    record("PERF-01 cold gallery", await timedScenario(browser, "PERF-01 cold gallery", run, async (page) => {
      await page.goto(photosUrl, { waitUntil: "load" });
      await waitForPhotos(page);
    }));

    record("PERF-02 hot gallery", await timedScenario(browser, "PERF-02 hot gallery", run, async (page) => {
      await page.goto(photosUrl, { waitUntil: "load" });
      await waitForPhotos(page);
    }));

    record("PERF-03 scroll gallery", await timedScenario(browser, "PERF-03 scroll gallery", run, async (page) => {
      await page.goto(photosUrl, { waitUntil: "load" });
      await waitForPhotos(page);
      for (let step = 0; step < 10; step += 1) {
        await page.mouse.wheel(0, 900);
        await page.waitForTimeout(100);
      }
    }));

    record("PERF-05 open inspector", await timedScenario(browser, "PERF-05 open inspector", run, async (page) => {
      await page.goto(photosUrl, { waitUntil: "load" });
      await waitForPhotos(page);
      await page.getByRole("button", { name: /查看(照片|视频)/ }).first().click();
      await page.getByRole("complementary", { name: "照片详情" }).waitFor({ timeout: 10_000 });
    }));

    record("PERF-06 viewer switch", await timedScenario(browser, "PERF-06 viewer switch", run, async (page) => {
      await page.goto(photosUrl, { waitUntil: "load" });
      await waitForPhotos(page);
      const tile = page.locator("[data-photo-id] button").first();
      await tile.dblclick();
      await page.getByRole("dialog", { name: "照片预览" }).waitFor({ timeout: 10_000 });
      await page.keyboard.press("ArrowRight");
      await page.keyboard.press("ArrowRight");
    }));

    record("PERF-07 search render", await timedScenario(browser, "PERF-07 search render", run, async (page) => {
      await page.goto(`${baseUrl}/search?q=${encodeURIComponent(process.env.PERF_QUERY ?? "photo")}`, { waitUntil: "load" });
      await page.waitForLoadState("networkidle");
    }));

    record("PERF-08 people workspace", await timedScenario(browser, "PERF-08 people workspace", run, async (page) => {
      await page.goto(`${baseUrl}/projects/${projectId}/people`, { waitUntil: "load" });
      await page.waitForLoadState("networkidle");
    }));
  }
} catch (error) {
  console.error("Real-service benchmark blocked:", error.message);
  await browser.close();
  process.exit(3);
}

await browser.close();

const report = {
  environment,
  generated_at: new Date().toISOString(),
  status: "MEASURED",
  scenarios: [...scenarios.entries()].map(([name, samples]) => summarize(name, samples)),
};

await mkdir(outputDir, { recursive: true });
await writeFile(resolve(outputDir, "benchmark-baseline.json"), `${JSON.stringify(report, null, 2)}\n`);
console.log(`Wrote ${resolve(outputDir, "benchmark-baseline.json")}`);
