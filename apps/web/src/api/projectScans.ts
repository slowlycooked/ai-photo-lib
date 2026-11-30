import { request } from "./client";
import type { ScanSchedule, ScanStatus } from "./types";

export type ReindexScope = "all" | "missing_metadata" | "missing_location";

export interface ScanScheduleUpdate {
  enabled: boolean;
  days: number[];
  hour: number;
  minute: number;
  timezone: string;
}

export const projectScansApi = {
  start: (projectId: number, rebuild = false) =>
    request<{ message: string; status: ScanStatus }>(
      `/projects/${projectId}/scan/start${rebuild ? "?rebuild=true" : ""}`,
      { method: "POST" },
    ),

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

  schedule: (projectId: number, signal?: AbortSignal) =>
    request<ScanSchedule>(`/projects/${projectId}/scan/schedule`, { signal }),

  updateSchedule: (projectId: number, body: ScanScheduleUpdate) =>
    request<ScanSchedule>(`/projects/${projectId}/scan/schedule`, {
      method: "PUT",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify(body),
    }),
};
