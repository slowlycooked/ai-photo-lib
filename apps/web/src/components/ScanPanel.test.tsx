import { render, screen } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { describe, expect, it, vi } from "vitest";

import { ScanPanel } from "./ScanPanel";
import type { ScanSchedule, ScanStatus } from "@/api";

const taskFailuresMock = vi.fn();

vi.mock("@/api", async () => {
  const actual = await vi.importActual<typeof import("@/api")>("@/api");
  return {
    ...actual,
    api: {
      ...actual.api,
      projectTasks: {
        ...actual.api.projectTasks,
        failures: (...args: unknown[]) => taskFailuresMock(...args),
      },
    },
  };
});

function buildStatus(overrides: Partial<ScanStatus> = {}): ScanStatus {
  return {
    task_id: 21,
    running: false,
    scanned: 10,
    discovered_count: 10,
    prepared_count: 10,
    persisted_count: 10,
    inserted: 1,
    updated: 2,
    errors: 0,
    skipped_unchanged: 0,
    current_stage: "done",
    current_path: null,
    queue_depth: 0,
    last_stage_latency_ms: 42,
    message: "done",
    recent_errors: [],
    recent_files: [],
    ...overrides,
  };
}

function buildSchedule(overrides: Partial<ScanSchedule> = {}): ScanSchedule {
  return {
    id: 3,
    project_id: 7,
    enabled: false,
    days: [1],
    hour: 3,
    minute: 0,
    timezone: "Asia/Shanghai",
    created_at: "2026-11-04T12:00:00Z",
    updated_at: "2026-11-04T12:00:00Z",
    ...overrides,
  };
}

describe("ScanPanel", () => {
  it("keeps rebuild off by default and confirms before a rebuild scan", async () => {
    taskFailuresMock.mockResolvedValue({ total: 0, items: [] });
    const user = userEvent.setup();
    const onStart = vi.fn();
    const confirmMock = vi.spyOn(window, "confirm").mockReturnValue(true);
    const queryClient = new QueryClient({ defaultOptions: { queries: { retry: false } } });
    render(
      <QueryClientProvider client={queryClient}>
        <ScanPanel
          projectId={7}
          status={buildStatus()}
          isLoading={false}
          onStart={onStart}
          isPending={false}
        />
      </QueryClientProvider>,
    );

    const rebuildToggle = screen.getByRole("checkbox", { name: /重建照片库索引/ });
    expect(rebuildToggle).not.toBeChecked();
    await user.click(rebuildToggle);
    await user.click(screen.getByRole("button", { name: "重建并扫描" }));

    expect(confirmMock).toHaveBeenCalledOnce();
    expect(onStart).toHaveBeenCalledWith(true);
    expect(rebuildToggle).not.toBeChecked();
    confirmMock.mockRestore();
  });

  it("starts a normal scan without confirmation when rebuild is off", async () => {
    taskFailuresMock.mockResolvedValue({ total: 0, items: [] });
    const user = userEvent.setup();
    const onStart = vi.fn();
    const confirmMock = vi.spyOn(window, "confirm");
    const queryClient = new QueryClient({ defaultOptions: { queries: { retry: false } } });
    render(
      <QueryClientProvider client={queryClient}>
        <ScanPanel
          projectId={7}
          status={buildStatus()}
          isLoading={false}
          onStart={onStart}
          isPending={false}
        />
      </QueryClientProvider>,
    );

    await user.click(screen.getByRole("button", { name: "重新扫描" }));

    expect(confirmMock).not.toHaveBeenCalled();
    expect(onStart).toHaveBeenCalledWith(false);
    confirmMock.mockRestore();
  });

  it("shows unified failure details for finished scans with errors", async () => {
    taskFailuresMock.mockResolvedValue({
      total: 1,
      items: [
        {
          key: "file_progress:result_payload:/tmp/a/bad.jpg:2026-01-01T00:00:00+00:00:decode failed",
          source: "file_progress",
          message: "decode failed",
          path: "/tmp/a/bad.jpg",
          status: "failed",
          timestamp: "2026-01-01T00:00:00Z",
          details: { payload: "result_payload" },
        },
      ],
    });

    const queryClient = new QueryClient({ defaultOptions: { queries: { retry: false } } });
    render(
      <QueryClientProvider client={queryClient}>
        <ScanPanel
          projectId={7}
          status={buildStatus({
            errors: 1,
            recent_errors: ["bad.jpg: decode failed"],
          })}
          isLoading={false}
          onStart={vi.fn()}
          isPending={false}
        />
      </QueryClientProvider>,
    );

    expect(screen.getByText("扫描完成（含错误）")).toBeInTheDocument();
    expect(await screen.findByText("扫描失败明细")).toBeInTheDocument();
    expect(screen.getByText("path=/tmp/a/bad.jpg")).toBeInTheDocument();
  });

  it("shows completed-with-errors when a finished scan has errors", () => {
    taskFailuresMock.mockResolvedValue({ total: 0, items: [] });
    const queryClient = new QueryClient({ defaultOptions: { queries: { retry: false } } });
    render(
      <QueryClientProvider client={queryClient}>
        <ScanPanel
          projectId={7}
          status={buildStatus({
            errors: 1,
            recent_errors: ["bad.jpg: decode failed"],
          })}
          isLoading={false}
          onStart={vi.fn()}
          isPending={false}
        />
      </QueryClientProvider>,
    );

    expect(screen.getByText("扫描完成（含错误）")).toBeInTheDocument();
  });

  it("shows stage counters and queue metrics", () => {
    taskFailuresMock.mockResolvedValue({ total: 0, items: [] });
    const queryClient = new QueryClient({ defaultOptions: { queries: { retry: false } } });
    render(
      <QueryClientProvider client={queryClient}>
        <ScanPanel
          projectId={7}
          status={buildStatus({
            running: true,
            message: "scanning",
            current_stage: "persist",
            discovered_count: 12,
            prepared_count: 9,
            persisted_count: 7,
            queue_depth: 3,
            last_stage_latency_ms: 87,
          })}
          isLoading={false}
          onStart={vi.fn()}
          isPending={false}
        />
      </QueryClientProvider>,
    );

    expect(screen.getByText("落库")).toBeInTheDocument();
    expect(screen.getByText("12")).toBeInTheDocument();
    expect(screen.getByText("9")).toBeInTheDocument();
    expect(screen.getByText("7")).toBeInTheDocument();
    expect(screen.getByText("3")).toBeInTheDocument();
    expect(screen.getByText("87 ms")).toBeInTheDocument();
  });

  it("shows the skipped-unchanged counter", () => {
    taskFailuresMock.mockResolvedValue({ total: 0, items: [] });
    const queryClient = new QueryClient({ defaultOptions: { queries: { retry: false } } });
    render(
      <QueryClientProvider client={queryClient}>
        <ScanPanel
          projectId={7}
          status={buildStatus({ skipped_unchanged: 46 })}
          isLoading={false}
          onStart={vi.fn()}
          isPending={false}
        />
      </QueryClientProvider>,
    );

    expect(screen.getByText("跳过未变更")).toBeInTheDocument();
    expect(screen.getByText("46")).toBeInTheDocument();
  });

  it("renders schedule state from the configured settings and saves edits", async () => {
    taskFailuresMock.mockResolvedValue({ total: 0, items: [] });
    const user = userEvent.setup();
    const onSaveSchedule = vi.fn();
    const queryClient = new QueryClient({ defaultOptions: { queries: { retry: false } } });
    render(
      <QueryClientProvider client={queryClient}>
        <ScanPanel
          projectId={7}
          status={buildStatus()}
          isLoading={false}
          onStart={vi.fn()}
          isPending={false}
          schedule={buildSchedule({ enabled: true, days: [1, 4], hour: 2, minute: 30 })}
          isScheduleLoading={false}
          onSaveSchedule={onSaveSchedule}
          isScheduleSavePending={false}
        />
      </QueryClientProvider>,
    );

    expect(screen.getByText("定时增量扫描")).toBeInTheDocument();
    const enabledToggle = screen.getByRole("checkbox", { name: "启用" });
    expect(enabledToggle).toBeChecked();
    expect(screen.getByTitle("周一")).toHaveAttribute("aria-pressed", "true");
    expect(screen.getByTitle("周四")).toHaveAttribute("aria-pressed", "true");
    expect(screen.getByTitle("周二")).toHaveAttribute("aria-pressed", "false");
    expect(screen.getByLabelText("扫描时间")).toHaveValue("02:30");
    expect(screen.getByLabelText("时区")).toHaveValue("Asia/Shanghai");

    await user.click(screen.getByTitle("周六"));
    await user.click(enabledToggle);
    await user.clear(screen.getByLabelText("扫描时间"));
    await user.type(screen.getByLabelText("扫描时间"), "05:15");
    await user.click(screen.getByRole("button", { name: "保存定时配置" }));

    expect(onSaveSchedule).toHaveBeenCalledWith({
      enabled: false,
      days: [1, 4, 6],
      hour: 5,
      minute: 15,
      timezone: "Asia/Shanghai",
    });
  });

  it("hides the schedule section when no save handler is provided", () => {
    taskFailuresMock.mockResolvedValue({ total: 0, items: [] });
    const queryClient = new QueryClient({ defaultOptions: { queries: { retry: false } } });
    render(
      <QueryClientProvider client={queryClient}>
        <ScanPanel
          projectId={7}
          status={buildStatus()}
          isLoading={false}
          onStart={vi.fn()}
          isPending={false}
        />
      </QueryClientProvider>,
    );

    expect(screen.queryByText("定时增量扫描")).not.toBeInTheDocument();
  });

  it("disables saving when no weekday is selected", async () => {
    taskFailuresMock.mockResolvedValue({ total: 0, items: [] });
    const user = userEvent.setup();
    const onSaveSchedule = vi.fn();
    const queryClient = new QueryClient({ defaultOptions: { queries: { retry: false } } });
    render(
      <QueryClientProvider client={queryClient}>
        <ScanPanel
          projectId={7}
          status={buildStatus()}
          isLoading={false}
          onStart={vi.fn()}
          isPending={false}
          schedule={buildSchedule({ days: [1] })}
          isScheduleLoading={false}
          onSaveSchedule={onSaveSchedule}
          isScheduleSavePending={false}
        />
      </QueryClientProvider>,
    );

    await user.click(screen.getByTitle("周一"));
    expect(screen.getByRole("button", { name: "保存定时配置" })).toBeDisabled();
  });
});
