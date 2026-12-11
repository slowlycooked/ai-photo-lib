import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { render, screen, waitFor } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { MemoryRouter, Route, Routes } from "react-router-dom";
import { beforeEach, describe, expect, it, vi } from "vitest";

import type {
  PipelineMetrics,
  PipelineStatus,
} from "@/api/projectPipeline";
import PipelineMonitorPage from "@/pages/PipelineMonitorPage";

const statusMock = vi.fn();
const metricsMock = vi.fn();
const campaignsMock = vi.fn();
const indexStatusMock = vi.fn();
const reconcileMock = vi.fn();

vi.mock("@/api", async () => {
  const actual = await vi.importActual<typeof import("@/api")>("@/api");
  return {
    ...actual,
    api: {
      ...actual.api,
      projectPipeline: {
        ...actual.api.projectPipeline,
        status: (...args: unknown[]) => statusMock(...args),
        metrics: (...args: unknown[]) => metricsMock(...args),
        campaigns: (...args: unknown[]) => campaignsMock(...args),
        indexStatus: (...args: unknown[]) => indexStatusMock(...args),
        reconcileIndex: (...args: unknown[]) => reconcileMock(...args),
      },
    },
  };
});

const status: PipelineStatus = {
  project_id: 1,
  pipeline_version: "3.1",
  analysis: { queued: 1 },
  indexing: { jobs: {}, embeddings: {}, ready_photos: 4 },
  throughput: { analysis_per_hour: 10, search_ready_per_hour: null },
  total_photos: 10,
  remaining_photos: 6,
  estimated_hours_remaining: null,
  configuration: {
    pipeline_v31_enabled: true,
    vision_concurrency: 2,
    maintenance_scheduler_v2_enabled: false,
    async_semantic_index_enabled: true,
    backfill_campaign_enabled: false,
    revision_fencing_enabled: true,
    ai_input_profile: "balanced",
    index_queue_high_watermark: 1000,
    index_queue_low_watermark: 300,
    heartbeat_interval_seconds: 30,
  },
};

const metrics: PipelineMetrics = {
  project_id: 1,
  window_hours: 24,
  job_count: 2,
  success_count: 1,
  failed_count: 1,
  metrics_row_count: 2,
  success_rate: 0.5,
  processing_total_ms: { p50: 1000, p95: 2000, p99: 3000, avg: 1500 },
  vlm_request_ms: { p50: 800, p95: 1600, p99: 1800, avg: 1000 },
  parse_attempts: { p50: 1, p95: 2, p99: 2, avg: 1.25 },
  prompt_tokens: { avg: 100, max: 200 },
  completion_tokens: { avg: 50, max: 80 },
};

const indexStatus = {
  project_id: 1,
  semantic_index: { analyzed_photos: 4 },
  pending: { missing: [101, 102], changed: [103], failed: [] },
  pending_photo_ids: [101, 102, 103],
  active_semantic_index_jobs: 2,
  consistency: { duplicate_documents: 0, all_zero: true },
};

function renderPage() {
  const client = new QueryClient({
    defaultOptions: { queries: { retry: false }, mutations: { retry: false } },
  });
  return render(
    <QueryClientProvider client={client}>
      <MemoryRouter initialEntries={["/projects/1/pipeline"]}>
        <Routes>
          <Route path="/projects/:projectId/pipeline" element={<PipelineMonitorPage />} />
        </Routes>
      </MemoryRouter>
    </QueryClientProvider>,
  );
}

describe("PipelineMonitorPage", () => {
  beforeEach(() => {
    statusMock.mockResolvedValue(status);
    metricsMock.mockResolvedValue(metrics);
    campaignsMock.mockResolvedValue({ items: [] });
    indexStatusMock.mockResolvedValue(indexStatus);
    reconcileMock.mockResolvedValue({
      project_id: 1,
      scope: "failed",
      dry_run: true,
      selected_photo_ids: [104],
      jobs_created: 0,
      reused_active: 0,
      superseded_stale: 0,
      skipped_stale: 0,
      consistency: { duplicate_documents: 0 },
    });
  });

  it("submits a dry-run reconcile for the selected scope", async () => {
    const user = userEvent.setup();
    renderPage();

    await screen.findByText("Index consistency");
    await user.selectOptions(screen.getByLabelText("Scope"), "failed");
    await user.click(screen.getByLabelText("Dry run"));
    await user.click(screen.getByRole("button", { name: "Reconcile index" }));

    await waitFor(() => expect(reconcileMock).toHaveBeenCalledWith(1, {
      scope: "failed",
      limit: 100,
      dry_run: true,
    }));
    await waitFor(() => expect(screen.getByRole("status")).toHaveTextContent("Selected 1 photos"));
  });
});
