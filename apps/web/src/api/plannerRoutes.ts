import { request } from "./client";
import type { AIServiceProfile } from "./admin";

/** One query planner route: a `query_planner` AI service profile plus its health. */
export interface PlannerRouteStatus {
  profile: AIServiceProfile;
  is_active: boolean;
  prompt_preset: string;
  reachable: boolean | null;
  model_listed: boolean | null;
  probe_latency_ms: number | null;
  probe_detail: string;
}

export interface PlannerRoutesResponse {
  active_profile_id: number | null;
  routes: PlannerRouteStatus[];
}

export interface PlannerRouteCompareItem {
  photo_id: number;
  thumbnail_url: string;
  taken_at: string | null;
  score: number;
  matched_tags: string[];
  evidence_level: string | null;
}

export interface PlannerRouteCompareResult {
  profile_id: number;
  name: string;
  model_name: string;
  is_active: boolean;
  prompt_preset: string;
  ok: boolean;
  error: string | null;
  total: number | null;
  search_ms: number | null;
  planner: Record<string, unknown>;
  plan: Record<string, unknown>;
  photo_ids: number[];
  items: PlannerRouteCompareItem[];
}

export interface PlannerRouteOverlap {
  profile_id: number;
  shared: number;
  unique: number;
}

export interface PlannerRouteCompareResponse {
  query: string;
  project_id: number;
  planner_enabled: boolean;
  project_route_profile_id: number | null;
  common_to_all: number;
  same_order: boolean | null;
  overlap: PlannerRouteOverlap[];
  results: PlannerRouteCompareResult[];
}

export interface PlannerRouteCompareRequest {
  query: string;
  project_id: number;
  page_size?: number;
}

const JSON_HEADERS = { "Content-Type": "application/json" };

export const plannerRoutesApi = {
  list: (signal?: AbortSignal) =>
    request<PlannerRoutesResponse>("/settings/planner-routes", { signal }),
  switchActive: (profileId: number) =>
    request<PlannerRoutesResponse>("/settings/planner-routes/active", {
      method: "PUT",
      headers: JSON_HEADERS,
      body: JSON.stringify({ profile_id: profileId }),
    }),
  compare: (body: PlannerRouteCompareRequest) =>
    request<PlannerRouteCompareResponse>("/settings/planner-routes/compare", {
      method: "POST",
      headers: JSON_HEADERS,
      body: JSON.stringify(body),
    }),
};
