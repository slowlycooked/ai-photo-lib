import { request, qs } from "./client";

export interface PipelineConfiguration {
  pipeline_v31_enabled: boolean;
  vision_concurrency: number;
  maintenance_scheduler_v2_enabled: boolean;
  async_semantic_index_enabled: boolean;
  backfill_campaign_enabled: boolean;
  revision_fencing_enabled: boolean;
  ai_input_profile: string;
  index_queue_high_watermark: number;
  index_queue_low_watermark: number;
  heartbeat_interval_seconds: number;
}

export interface PipelineStatus {
  project_id: number;
  pipeline_version: string;
  analysis: Record<string, number>;
  indexing: {
    jobs: Record<string, number>;
    embeddings: Record<string, number>;
    ready_photos: number;
  };
  throughput: {
    analysis_per_hour: number | null;
    search_ready_per_hour: number | null;
  };
  total_photos: number;
  remaining_photos: number;
  estimated_hours_remaining: number | null;
  configuration: PipelineConfiguration;
}

export interface LatencyMetrics {
  p50: number | null;
  p95: number | null;
  p99: number | null;
  avg: number | null;
}

export interface PipelineMetrics {
  project_id: number;
  window_hours: number;
  job_count: number;
  success_count: number;
  failed_count: number;
  metrics_row_count: number;
  success_rate: number | null;
  processing_total_ms: LatencyMetrics;
  vlm_request_ms: LatencyMetrics;
  parse_attempts: LatencyMetrics;
  prompt_tokens: { avg: number | null; max: number | null };
  completion_tokens: { avg: number | null; max: number | null };
}

export interface BackfillCampaign {
  id: number;
  project_id: number;
  name: string;
  scope: string;
  target_schema_version: string;
  status: string;
  total_photos: number;
  pipeline_version: string;
  config_snapshot: Record<string, unknown> | null;
  created_at: string;
  started_at: string | null;
  paused_at: string | null;
  completed_at: string | null;
  updated_at: string;
}

export interface BackfillCampaignStatusResponse {
  campaign: BackfillCampaign;
  item_counts: Record<string, number>;
  job_counts: Record<string, number>;
}

export interface BackfillCampaignCreateRequest {
  name: string;
  scope: "all" | "legacy" | "selected";
  photo_ids?: number[];
  config_snapshot?: Record<string, unknown>;
}

export interface SemanticIndexStatus {
  project_id: number;
  semantic_index: Record<string, unknown>;
  pending: Record<string, number[]>;
  pending_photo_ids: number[];
  active_semantic_index_jobs: number;
  consistency: Record<string, unknown>;
}

export interface SemanticIndexReconcileResponse {
  project_id: number;
  scope: string;
  dry_run: boolean;
  selected_photo_ids: number[];
  jobs_created: number;
  reused_active: number;
  superseded_stale: number;
  skipped_stale: number;
  consistency: Record<string, unknown>;
}

export interface SemanticIndexReconcileRequest {
  scope: "missing" | "changed" | "failed";
  limit: number;
  dry_run: boolean;
}

export const projectPipelineApi = {
  status: (projectId: number, signal?: AbortSignal) =>
    request<PipelineStatus>(`/projects/${projectId}/ai/pipeline/status`, { signal }),

  metrics: (
    projectId: number,
    windowHours = 24,
    signal?: AbortSignal,
  ) =>
    request<PipelineMetrics>(
      `/projects/${projectId}/ai/pipeline/metrics${qs({ window_hours: windowHours })}`,
      { signal },
    ),

  workers: (projectId: number, signal?: AbortSignal) =>
    request<PipelineConfiguration>(`/projects/${projectId}/ai/pipeline/workers`, { signal }),

  indexStatus: (projectId: number, signal?: AbortSignal) =>
    request<SemanticIndexStatus>(
      `/projects/${projectId}/ai/index/status`,
      { signal },
    ),

  reconcileIndex: (projectId: number, body: SemanticIndexReconcileRequest) =>
    request<SemanticIndexReconcileResponse>(
      `/projects/${projectId}/ai/index/reconcile`,
      {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify(body),
      },
    ),

  campaigns: (projectId: number, signal?: AbortSignal) =>
    request<{ items: BackfillCampaign[] }>(
      `/projects/${projectId}/ai/backfill/campaigns`,
      { signal },
    ),

  campaign: (projectId: number, campaignId: number, signal?: AbortSignal) =>
    request<BackfillCampaignStatusResponse>(
      `/projects/${projectId}/ai/backfill/campaigns/${campaignId}`,
      { signal },
    ),

  createCampaign: (projectId: number, body: BackfillCampaignCreateRequest) =>
    request<BackfillCampaign>(`/projects/${projectId}/ai/backfill/campaigns`, {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify(body),
    }),

  pauseCampaign: (projectId: number, campaignId: number) =>
    request<BackfillCampaign>(
      `/projects/${projectId}/ai/backfill/campaigns/${campaignId}/pause`,
      { method: "POST" },
    ),

  resumeCampaign: (projectId: number, campaignId: number) =>
    request<BackfillCampaign>(
      `/projects/${projectId}/ai/backfill/campaigns/${campaignId}/resume`,
      { method: "POST" },
    ),

  drainCampaign: (projectId: number, campaignId: number) =>
    request<BackfillCampaign>(
      `/projects/${projectId}/ai/backfill/campaigns/${campaignId}/drain`,
      { method: "POST" },
    ),

  cancelCampaign: (projectId: number, campaignId: number) =>
    request<BackfillCampaign>(
      `/projects/${projectId}/ai/backfill/campaigns/${campaignId}/cancel`,
      { method: "POST" },
    ),

  retryCampaign: (projectId: number, campaignId: number) =>
    request<BackfillCampaign>(
      `/projects/${projectId}/ai/backfill/campaigns/${campaignId}/retry`,
      { method: "POST" },
    ),
};
