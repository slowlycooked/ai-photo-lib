import { request } from "./client";
import type { ScanSchedule, ScanState, ScanStatus } from "./types";

export type ReindexScope = "all" | "missing_metadata" | "missing_location";

/** auto = decide per library root, incremental = request pruning, full = walk everything. */
export type ScanMode = "auto" | "incremental" | "full";

export interface StartScanOptions {
  rebuild?: boolean;
  mode?: ScanMode;
}

export interface ScanScheduleUpdate {
  enabled: boolean;
  days: number[];
  hour: number;
  minute: number;
  timezone: string;
  incremental_enabled: boolean;
  full_scan_interval_days: number;
}

export const projectScansApi = {
  start: (projectId: number, options: StartScanOptions = {}) => {
    const params = new URLSearchParams();
    if (options.rebuild) params.set("rebuild", "true");
    if (options.mode) params.set("mode", options.mode);
    const query = params.toString();
    return request<{ message: string; status: ScanStatus }>(
      `/projects/${projectId}/scan/start${query ? `?${query}` : ""}`,
      { method: "POST" },
    );
  },

  status: (projectId: number, signal?: AbortSignal) =>
    request<ScanStatus>(`/projects/${projectId}/scan/status`, { signal }),

  cancel: (projectId: number) =>
    request<ScanStatus>(`/projects/${projectId}/scan/cancel`, {
      method: "POST",
    }),

  reindex: (
    projectId: number,
    scope: ReindexScope = "missing_metadata",
  ) =>
    request<{ message: string; status: ScanStatus }>(
      `/projects/${projectId}/scan/reindex?scope=${scope}`,
      { method: "POST" },
    ),

  /** Per-library-root incremental-scan baseline (last full walk, suspect flag). */
  state: (projectId: number, signal?: AbortSignal) =>
    request<ScanState>(`/projects/${projectId}/scan/state`, { signal }),

  /** Drop the baseline; the next scan is a full walk (also clears a sticky suspect flag). */
  resetState: (projectId: number) =>
    request<{ project_id: number; deleted_rows: number }>(
      `/projects/${projectId}/scan/state/reset`,
      { method: "POST" },
    ),

  schedule: (projectId: number, signal?: AbortSignal) =>
    request<ScanSchedule>(`/projects/${projectId}/scan/schedule`, { signal }),

  updateSchedule: (projectId: number, body: ScanScheduleUpdate) =>
    request<ScanSchedule>(`/projects/${projectId}/scan/schedule`, {
      method: "PUT",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify(body),
    }),
};
