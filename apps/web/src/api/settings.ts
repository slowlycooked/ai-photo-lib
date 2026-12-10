import { request } from "./client";
import type {
  AIModelDefaults,
  AppSettings,
  DebugSettingsResponse,
  DebugSettingsUpdate,
  SystemHealthResponse,
} from "./types";

export const settingsApi = {
  get: () => request<AppSettings>("/settings"),

  health: () => request<SystemHealthResponse>("/health/system"),

  getDebug: () => request<DebugSettingsResponse>("/settings/debug"),

  /** Read-only system defaults an unconfigured project inherits (admin). */
  getAIModelDefaults: (signal?: AbortSignal) =>
    request<AIModelDefaults>("/settings/ai-model-defaults", { signal }),

  updateDebug: (body: DebugSettingsUpdate) =>
    request<DebugSettingsResponse>("/settings/debug", {
      method: "PUT",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify(body),
    }),

  resetDebug: () =>
    request<DebugSettingsResponse>("/settings/debug", { method: "DELETE" }),
};
