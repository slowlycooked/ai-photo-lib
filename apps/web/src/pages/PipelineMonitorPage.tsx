import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { useId } from "react";
import { useParams, Navigate } from "react-router-dom";
import { Activity, DatabaseZap, Pause, Play, RotateCcw, Square } from "lucide-react";
import { PageShell } from "@/app/PageShell";
import { api } from "@/api";
import type { BackfillCampaign } from "@/api/projectPipeline";

function MetricTile({ label, value }: { label: string; value: string }) {
  return (
    <div className="border-b border-hairline px-4 py-4 sm:px-6">
      <p className="text-caption-sm text-mute">{label}</p>
      <p className="mt-1 text-heading-md font-semibold tabular-nums text-ink">{value}</p>
    </div>
  );
}

function formatRate(value: number | null | undefined) {
  return value == null ? "Insufficient Data" : `${value.toFixed(1)} /h`;
}

function formatMs(value: number | null | undefined) {
  if (value == null) return "--";
  if (value >= 1000) return `${(value / 1000).toFixed(1)}s`;
  return `${Math.round(value)}ms`;
}

function formatEta(hours: number | null) {
  if (hours == null) return "Insufficient Data";
  if (hours < 24) return `${hours.toFixed(1)}h`;
  return `${(hours / 24).toFixed(1)}d`;
}

function CampaignRow({
  campaign,
  projectId,
  canControl,
  onAction,
  actionPending,
}: {
  campaign: BackfillCampaign;
  projectId: number;
  canControl: boolean;
  onAction: (action: "pause" | "resume" | "drain" | "cancel" | "retry", id: number) => void;
  actionPending: boolean;
}) {
  const ready = campaign.status === "running" || campaign.status === "created";
  const paused = campaign.status === "paused";
  return (
    <tr>
      <td className="px-4 py-3 sm:px-6">
        <div className="font-medium text-ink">{campaign.name}</div>
        <div className="mt-0.5 text-caption-sm text-mute">{campaign.scope}</div>
      </td>
      <td className="px-4 py-3 text-caption-sm text-mute">{campaign.status}</td>
      <td className="px-4 py-3 text-body-sm tabular-nums text-ink">
        {campaign.total_photos.toLocaleString()}
      </td>
      <td className="px-4 py-3">
        {canControl ? (
          <div className="flex flex-wrap gap-2">
            {ready && (
              <button
                type="button"
                className="inline-flex h-8 items-center gap-1.5 rounded-md border border-hairline px-2.5 text-caption-sm text-ink hover:bg-secondary-bg disabled:opacity-50"
                disabled={actionPending}
                onClick={() => onAction("pause", campaign.id)}
              >
                <Pause className="h-3.5 w-3.5" strokeWidth={1.5} />
                Pause
              </button>
            )}
            {paused && (
              <button
                type="button"
                className="inline-flex h-8 items-center gap-1.5 rounded-md border border-hairline px-2.5 text-caption-sm text-ink hover:bg-secondary-bg disabled:opacity-50"
                disabled={actionPending}
                onClick={() => onAction("resume", campaign.id)}
              >
                <Play className="h-3.5 w-3.5" strokeWidth={1.5} />
                Resume
              </button>
            )}
            {(ready || paused) && (
              <button
                type="button"
                className="inline-flex h-8 items-center gap-1.5 rounded-md border border-hairline px-2.5 text-caption-sm text-ink hover:bg-secondary-bg disabled:opacity-50"
                disabled={actionPending}
                onClick={() => onAction("drain", campaign.id)}
              >
                Drain
              </button>
            )}
            <button
              type="button"
              className="inline-flex h-8 items-center gap-1.5 rounded-md border border-hairline px-2.5 text-caption-sm text-ink hover:bg-secondary-bg disabled:opacity-50"
              disabled={actionPending}
              onClick={() => onAction("retry", campaign.id)}
            >
              <RotateCcw className="h-3.5 w-3.5" strokeWidth={1.5} />
              Retry
            </button>
            {campaign.status !== "cancelled" && (
              <button
                type="button"
                className="inline-flex h-8 items-center gap-1.5 rounded-md border border-hairline px-2.5 text-caption-sm text-ink hover:bg-secondary-bg disabled:opacity-50"
                disabled={actionPending}
                onClick={() => {
                  if (window.confirm(`Cancel campaign ${campaign.name}?`)) {
                    onAction("cancel", campaign.id);
                  }
                }}
              >
                <Square className="h-3.5 w-3.5" strokeWidth={1.5} />
                Cancel
              </button>
            )}
          </div>
        ) : (
          <span className="text-caption-sm text-mute">Read only</span>
        )}
      </td>
    </tr>
  );
}

export default function PipelineMonitorPage() {
  const { projectId } = useParams();
  const numericProjectId = Number(projectId);
  const queryClient = useQueryClient();
  const validProjectId = Number.isInteger(numericProjectId) && numericProjectId > 0;

  const statusQuery = useQuery({
    queryKey: ["pipeline-status", numericProjectId],
    queryFn: ({ signal }) => api.projectPipeline.status(numericProjectId, signal),
    refetchInterval: 10_000,
    enabled: validProjectId,
  });
  const metricsQuery = useQuery({
    queryKey: ["pipeline-metrics", numericProjectId],
    queryFn: ({ signal }) => api.projectPipeline.metrics(numericProjectId, 24, signal),
    refetchInterval: 30_000,
    enabled: validProjectId,
  });
  const indexStatusQuery = useQuery({
    queryKey: ["pipeline-index-status", numericProjectId],
    queryFn: ({ signal }) => api.projectPipeline.indexStatus(numericProjectId, signal),
    refetchInterval: 15_000,
    enabled: validProjectId,
  });
  const campaignsQuery = useQuery({
    queryKey: ["pipeline-campaigns", numericProjectId],
    queryFn: ({ signal }) => api.projectPipeline.campaigns(numericProjectId, signal),
    refetchInterval: 15_000,
    enabled: validProjectId,
  });

  const campaignAction = useMutation({
    mutationFn: ({
      action,
      campaignId,
    }: {
      action: "pause" | "resume" | "drain" | "cancel" | "retry";
      campaignId: number;
    }) => {
      const method = {
        pause: api.projectPipeline.pauseCampaign,
        resume: api.projectPipeline.resumeCampaign,
        drain: api.projectPipeline.drainCampaign,
        cancel: api.projectPipeline.cancelCampaign,
        retry: api.projectPipeline.retryCampaign,
      }[action];
      return method(numericProjectId, campaignId);
    },
    onSuccess: () => {
      void queryClient.invalidateQueries({
        queryKey: ["pipeline-campaigns", numericProjectId],
      });
      void queryClient.invalidateQueries({
        queryKey: ["pipeline-status", numericProjectId],
      });
    },
  });
  const reconcileAction = useMutation({
    mutationFn: (body: Parameters<typeof api.projectPipeline.reconcileIndex>[1]) =>
      api.projectPipeline.reconcileIndex(numericProjectId, body),
    onSuccess: () => {
      void queryClient.invalidateQueries({
        queryKey: ["pipeline-index-status", numericProjectId],
      });
      void queryClient.invalidateQueries({
        queryKey: ["pipeline-status", numericProjectId],
      });
    },
  });
  const reconcileIds = {
    form: useId(),
    scope: useId(),
    limit: useId(),
    dryRun: useId(),
  };

  const status = statusQuery.data;
  const metrics = metricsQuery.data;
  const campaigns = campaignsQuery.data?.items ?? [];
  const progress =
    status && status.total_photos > 0
      ? Math.min(100, Math.round((status.indexing.ready_photos / status.total_photos) * 100))
      : null;

  if (!validProjectId) {
    return <Navigate to="/photos" replace />;
  }

  return (
    <PageShell>
      <main className="mx-auto w-full max-w-7xl pb-16">
        <header className="border-b border-hairline px-4 py-5 sm:px-6">
          <div className="flex items-center gap-2.5">
            <Activity className="h-5 w-5 text-accent" strokeWidth={1.5} aria-hidden="true" />
            <h1 className="text-heading-md font-semibold text-ink">AI Processing Monitor</h1>
          </div>
        </header>

        {statusQuery.isLoading ? (
          <div className="px-4 py-12 text-body-sm text-mute sm:px-6" role="status">
            Loading pipeline…
          </div>
        ) : statusQuery.isError ? (
          <div className="px-4 py-10 sm:px-6">
            <p className="text-body-sm text-ink">Unable to load pipeline status.</p>
            <button
              type="button"
              className="mt-3 h-9 rounded-md border border-hairline px-3 text-body-sm text-ink hover:bg-secondary-bg"
              onClick={() => statusQuery.refetch()}
            >
              Retry
            </button>
          </div>
        ) : status ? (
          <>
            <section
              className="grid grid-cols-2 border-b border-hairline lg:grid-cols-4"
              aria-label="Processing summary"
            >
              <MetricTile label="Analysis throughput" value={formatRate(status.throughput.analysis_per_hour)} />
              <MetricTile label="Search ready" value={formatRate(status.throughput.search_ready_per_hour)} />
              <MetricTile label="Index backlog" value={(status.remaining_photos || 0).toLocaleString()} />
              <MetricTile label="ETA" value={formatEta(status.estimated_hours_remaining)} />
            </section>

            <section
              className="border-b border-hairline px-4 py-5 sm:px-6"
              aria-labelledby="index-title"
            >
              <div className="flex items-center gap-2">
                <DatabaseZap className="h-4 w-4 text-mute" strokeWidth={1.5} aria-hidden="true" />
                <h2 id="index-title" className="text-body-sm font-semibold text-ink">
                  Index consistency
                </h2>
              </div>
              <div className="mt-3 grid grid-cols-2 gap-x-6 gap-y-2 sm:grid-cols-4">
                {[
                  ["Missing", indexStatusQuery.data?.pending.missing.length],
                  ["Changed", indexStatusQuery.data?.pending.changed.length],
                  ["Failed", indexStatusQuery.data?.pending.failed.length],
                  ["Active jobs", indexStatusQuery.data?.active_semantic_index_jobs],
                ].map(([label, value]) => (
                  <div key={String(label)} className="flex items-baseline justify-between gap-2">
                    <span className="text-caption-sm text-mute">{label}</span>
                    <span className="text-body-sm tabular-nums text-ink">
                      {(value ?? 0).toLocaleString()}
                    </span>
                  </div>
                ))}
              </div>

              <form
                id={reconcileIds.form}
                aria-labelledby="index-title"
                className="mt-4 grid grid-cols-1 gap-3 sm:grid-cols-[minmax(0,180px)_minmax(0,140px)_auto]"
                onSubmit={(event) => {
                  event.preventDefault();
                  const data = new FormData(event.currentTarget);
                  reconcileAction.mutate({
                    scope: String(data.get("scope")) as "missing" | "changed" | "failed",
                    limit: Number(data.get("limit") || 100),
                    dry_run: data.get("dry_run") === "on",
                  });
                }}
              >
                <div className="flex flex-col gap-1">
                  <label htmlFor={reconcileIds.scope} className="text-caption-sm text-mute">
                    Scope
                  </label>
                  <select
                    id={reconcileIds.scope}
                    name="scope"
                    defaultValue="missing"
                    className="h-10 rounded-md border border-hairline bg-canvas px-2 text-body-sm text-ink"
                  >
                    <option value="missing">Missing</option>
                    <option value="changed">Changed</option>
                    <option value="failed">Failed</option>
                  </select>
                </div>
                <div className="flex flex-col gap-1">
                  <label htmlFor={reconcileIds.limit} className="text-caption-sm text-mute">
                    Limit
                  </label>
                  <input
                    id={reconcileIds.limit}
                    name="limit"
                    type="number"
                    min={1}
                    max={1000}
                    defaultValue={100}
                    className="h-10 rounded-md border border-hairline bg-canvas px-2 text-body-sm tabular-nums text-ink"
                  />
                </div>
                <div className="flex items-end gap-3">
                  <label
                    htmlFor={reconcileIds.dryRun}
                    className="inline-flex min-h-10 items-center gap-2 text-body-sm text-ink"
                  >
                    <input
                      id={reconcileIds.dryRun}
                      name="dry_run"
                      type="checkbox"
                      className="h-4 w-4 accent-[rgb(var(--c-accent))]"
                    />
                    Dry run
                  </label>
                  <button
                    type="submit"
                    disabled={reconcileAction.isPending}
                    className="inline-flex h-10 items-center rounded-md border border-hairline px-3 text-body-sm text-ink hover:bg-secondary-bg disabled:opacity-50"
                  >
                    Reconcile index
                  </button>
                </div>
              </form>

              <div className="mt-3 min-h-5" role="status">
                {reconcileAction.data && (
                  <p className="text-caption-sm text-mute">
                    {reconcileAction.data.dry_run ? "Dry run" : "Reconcile"} · scope {reconcileAction.data.scope} ·
                    Selected {reconcileAction.data.selected_photo_ids.length} photos · Created {reconcileAction.data.jobs_created}
                  </p>
                )}
                {reconcileAction.isError && (
                  <p className="text-caption-sm text-ink">{String(reconcileAction.error)}</p>
                )}
              </div>
            </section>

            <section className="border-b border-hairline px-4 py-5 sm:px-6" aria-labelledby="backfill-progress">
              <div className="flex items-center justify-between gap-3">
                <h2 id="backfill-progress" className="text-body-sm font-semibold text-ink">
                  Backfill progress
                </h2>
                <span className="text-body-sm tabular-nums text-mute">
                  {status.indexing.ready_photos.toLocaleString()} / {status.total_photos.toLocaleString()}
                </span>
              </div>
              <div className="mt-3 h-2 overflow-hidden rounded-full bg-secondary-bg">
                <div
                  className="h-full rounded-full bg-accent"
                  style={{ width: `${progress ?? 0}%` }}
                  role="progressbar"
                  aria-valuemin={0}
                  aria-valuemax={100}
                  aria-valuenow={progress ?? 0}
                  aria-label="Semantic search ready progress"
                />
              </div>
            </section>

            <section className="border-b border-hairline px-4 py-5 sm:px-6" aria-labelledby="latency-title">
              <h2 id="latency-title" className="text-body-sm font-semibold text-ink">
                Latency breakdown
              </h2>
              <div className="mt-3 grid grid-cols-2 gap-x-6 gap-y-2 sm:grid-cols-4">
                {[
                  { label: "Processing P50", value: metrics?.processing_total_ms.p50 },
                  { label: "Processing P95", value: metrics?.processing_total_ms.p95 },
                  { label: "VLM P50", value: metrics?.vlm_request_ms.p50 },
                  { label: "VLM P95", value: metrics?.vlm_request_ms.p95 },
                ].map((item) => (
                  <div key={item.label} className="flex items-baseline justify-between gap-2">
                    <span className="text-caption-sm text-mute">{item.label}</span>
                    <span className="text-body-sm font-medium tabular-nums text-ink">{formatMs(item.value)}</span>
                  </div>
                ))}
              </div>
            </section>

            <section className="border-b border-hairline px-4 py-5 sm:px-6" aria-labelledby="runtime-title">
              <h2 id="runtime-title" className="text-body-sm font-semibold text-ink">
                Runtime configuration
              </h2>
              <dl className="mt-3 grid grid-cols-2 gap-x-6 gap-y-2 sm:grid-cols-3">
                {[
                  ["Vision workers", status.configuration.vision_concurrency],
                  ["Input profile", status.configuration.ai_input_profile],
                  ["Async index", status.configuration.async_semantic_index_enabled ? "On" : "Off"],
                  ["Fencing", status.configuration.revision_fencing_enabled ? "On" : "Off"],
                  ["Maintenance v2", status.configuration.maintenance_scheduler_v2_enabled ? "On" : "Off"],
                  ["Heartbeat", `${status.configuration.heartbeat_interval_seconds}s`],
                ].map(([label, value]) => (
                  <div key={String(label)} className="flex items-baseline justify-between gap-2">
                    <dt className="text-caption-sm text-mute">{label}</dt>
                    <dd className="text-body-sm tabular-nums text-ink">{String(value)}</dd>
                  </div>
                ))}
              </dl>
            </section>
          </>
        ) : null}

        <section aria-labelledby="campaigns-title">
          <div className="flex items-center justify-between gap-3 px-4 py-5 sm:px-6">
            <h2 id="campaigns-title" className="text-body-sm font-semibold text-ink">
              Backfill campaigns
            </h2>
            {campaignAction.isError && (
              <p className="text-caption-sm text-ink">{String(campaignAction.error)}</p>
            )}
          </div>
          {campaignsQuery.isLoading ? (
            <p className="px-4 pb-5 text-body-sm text-mute sm:px-6">Loading campaigns…</p>
          ) : campaigns.length === 0 ? (
            <p className="px-4 pb-5 text-body-sm text-mute sm:px-6">No campaigns</p>
          ) : (
            <div className="overflow-x-auto">
              <table className="w-full border-collapse text-left">
                <thead>
                  <tr className="border-y border-hairline text-caption-sm text-mute">
                    <th scope="col" className="px-4 py-2 font-medium sm:px-6">Campaign</th>
                    <th scope="col" className="px-4 py-2 font-medium">Status</th>
                    <th scope="col" className="px-4 py-2 font-medium">Targets</th>
                    <th scope="col" className="px-4 py-2 font-medium">Actions</th>
                  </tr>
                </thead>
                <tbody>
                  {campaigns.map((campaign) => (
                    <CampaignRow
                      key={campaign.id}
                      campaign={campaign}
                      projectId={numericProjectId}
                      canControl={status?.configuration.backfill_campaign_enabled === true}
                      actionPending={campaignAction.isPending}
                      onAction={(action, campaignId) => campaignAction.mutate({ action, campaignId })}
                    />
                  ))}
                </tbody>
              </table>
            </div>
          )}
        </section>
      </main>
    </PageShell>
  );
}
