import { useEffect, useState } from "react";
import { CheckCircle2, Loader2, AlertCircle, FolderSearch, XCircle, Clock, ShieldAlert } from "lucide-react";
import type { ScanSchedule, ScanScheduleUpdate, ScanState, ScanStatus } from "@/api";
import { ProjectTaskFailureDetails } from "@/components/tasks/ProjectTaskFailureDetails";

export interface StartScanRequest {
  rebuild: boolean;
  full: boolean;
}

// Messages that are normal lifecycle states, not errors.
const LABEL: Record<string, string> = {
  idle: "待扫描",
  scanning: "正在扫描照片目录…",
  rebuilding: "正在清理旧照片库索引…",
  "reindexing (all)": "正在重新提取元数据（全部）…",
  "reindexing (missing_metadata)": "正在重新提取元数据（缺失）…",
  "reindexing (missing_location)": "正在补全地点信息（仅缺失地点）…",
  done: "扫描完成",
  done_with_errors: "扫描完成（含错误）",
  cancelling: "正在取消…",
  cancelled: "已取消",
};

const STAGE_LABEL: Record<string, string> = {
  rebuild: "清理旧索引",
  discovery: "发现文件",
  prepare: "预处理",
  persist: "落库",
  verify: "验证增量基线",
  cleanup: "清理与重算",
  done: "完成",
};

// Why the scanner picked the current mode (Design-document/incremental-scan-design.md 5.2).
const MODE_REASON_LABEL: Record<string, string> = {
  rebuild: "重建索引",
  requested_full: "手动指定",
  incremental_disabled: "增量已关闭",
  no_fingerprint_state: "首次建立基线",
  fingerprint_version_mismatch: "指纹版本更新",
  integrity_suspect: "完整性存疑",
  full_walk_interval_elapsed: "周期全量",
  incremental_verify: "验证增量基线",
  incremental: "仅扫描变化目录",
};

const MODE_LABEL: Record<string, string> = {
  incremental: "增量扫描",
  incremental_verify: "验证扫描",
  full: "全量扫描",
  rebuild: "重建索引",
};

function describeScanMode(status: ScanStatus): string | null {
  const mode = status.scan_mode;
  if (!mode) return null;
  const reason = status.scan_mode_reason ? MODE_REASON_LABEL[status.scan_mode_reason] : null;
  if (mode === "incremental" && typeof status.dirs_pruned === "number" && typeof status.dirs_total === "number") {
    return `增量扫描 · 跳过 ${status.dirs_pruned}/${status.dirs_total} 个目录`;
  }
  return reason ? `${MODE_LABEL[mode] ?? mode}（${reason}）` : MODE_LABEL[mode] ?? mode;
}

interface ScanPanelProps {
  projectId: number | null;
  status: ScanStatus | undefined;
  isLoading: boolean;
  onStart: (request: StartScanRequest) => void;
  isPending: boolean;
  /** Network / API-level error from the start-scan mutation. */
  mutationError?: string | null;
  /** Per-root incremental-scan baseline (optional — suspect notice hidden when absent). */
  scanState?: ScanState;
  onResetState?: () => void;
  isResetStatePending?: boolean;
  /** Trigger re-extraction of EXIF metadata for photos already in the DB. */
  onReindex?: (scope: "all" | "missing_metadata" | "missing_location") => void;
  isReindexPending?: boolean;
  onCancel?: () => void;
  isCancelPending?: boolean;
  /** Scheduled-scan configuration (optional — section hidden when absent). */
  schedule?: ScanSchedule;
  isScheduleLoading?: boolean;
  onSaveSchedule?: (body: ScanScheduleUpdate) => void;
  isScheduleSavePending?: boolean;
  scheduleError?: string | null;
}

const WEEKDAYS: { value: number; label: string; title: string }[] = [
  { value: 1, label: "一", title: "周一" },
  { value: 2, label: "二", title: "周二" },
  { value: 3, label: "三", title: "周三" },
  { value: 4, label: "四", title: "周四" },
  { value: 5, label: "五", title: "周五" },
  { value: 6, label: "六", title: "周六" },
  { value: 7, label: "日", title: "周日" },
];

function formatTimeValue(hour: number, minute: number): string {
  return `${String(hour).padStart(2, "0")}:${String(minute).padStart(2, "0")}`;
}

function parseTimeValue(value: string): { hour: number; minute: number } | null {
  const match = /^(\d{2}):(\d{2})$/.exec(value);
  if (!match) return null;
  const hour = Number(match[1]);
  const minute = Number(match[2]);
  if (hour > 23 || minute > 59) return null;
  return { hour, minute };
}

export function ScanPanel({
  projectId,
  status,
  isLoading,
  onStart,
  isPending,
  mutationError,
  scanState,
  onResetState,
  isResetStatePending,
  onReindex,
  isReindexPending,
  onCancel,
  isCancelPending,
  schedule,
  isScheduleLoading,
  onSaveSchedule,
  isScheduleSavePending,
  scheduleError,
}: ScanPanelProps) {
  const [rebuild, setRebuild] = useState(false);
  const [full, setFull] = useState(false);
  const [scheduleEnabled, setScheduleEnabled] = useState(false);
  const [scheduleDays, setScheduleDays] = useState<number[]>([1]);
  const [scheduleTime, setScheduleTime] = useState("03:00");
  const [scheduleTimezone, setScheduleTimezone] = useState("Asia/Shanghai");
  const [incrementalEnabled, setIncrementalEnabled] = useState(true);
  const [fullScanIntervalDays, setFullScanIntervalDays] = useState(7);

  useEffect(() => {
    setRebuild(false);
    setFull(false);
  }, [projectId]);

  useEffect(() => {
    if (!schedule) return;
    setScheduleEnabled(schedule.enabled);
    setScheduleDays(schedule.days.length > 0 ? [...schedule.days].sort((a, b) => a - b) : [1]);
    setScheduleTime(formatTimeValue(schedule.hour, schedule.minute));
    setScheduleTimezone(schedule.timezone);
    setIncrementalEnabled(schedule.incremental_enabled ?? true);
    setFullScanIntervalDays(schedule.full_scan_interval_days ?? 7);
  }, [schedule]);

  if (isLoading) {
    return (
      <div className="flex items-center gap-2 text-mute text-body-sm px-1 py-3">
        <Loader2 className="w-4 h-4 animate-spin" />
        <span>加载中…</span>
      </div>
    );
  }

  if (!status) return null;

  // A status message that is not a known lifecycle state is a scan error.
  const statusError =
    !status.running && status.message && !(status.message in LABEL)
      ? status.message
      : null;

  const recentFiles = status.recent_files ?? [];
  const hasScanErrors = status.errors > 0;
  const stageLabel = status.current_stage ? STAGE_LABEL[status.current_stage] ?? status.current_stage : null;
  const displayLabel = status.running
    ? status.message === "cancelling"
      ? LABEL.cancelling
      : LABEL[status.message] ?? LABEL.scanning
    : hasScanErrors && status.message === "done"
      ? LABEL.done_with_errors
      : LABEL[status.message] ?? status.message;

  const showError = mutationError ?? statusError;
  const suspectRoots = scanState?.roots.filter((root) => root.status === "suspect") ?? [];
  const modeLine = describeScanMode(status);
  const startLabel = isPending ? "启动中…" : rebuild ? "重建并扫描" : full ? "全量扫描" : "重新扫描";
  const handleStart = () => {
    if (
      rebuild &&
      !window.confirm(
        "确认重建当前项目的照片库索引？\n\n旧照片记录、EXIF metadata、AI 标签、向量和人脸关联将被清除并重新扫描；原始照片不会被删除。",
      )
    ) {
      return;
    }
    onStart({ rebuild, full: rebuild || full });
    setRebuild(false);
    setFull(false);
  };
  const handleResetState = () => {
    if (!onResetState) return;
    if (
      !window.confirm(
        "确认重置扫描基线？\n\n将清除本项目的目录指纹与增量状态，下一次扫描会先做一次全量遍历；不会删除任何照片记录。",
      )
    ) {
      return;
    }
    onResetState();
  };

  const toggleScheduleDay = (day: number) => {
    setScheduleDays((prev) =>
      prev.includes(day) ? prev.filter((d) => d !== day) : [...prev, day].sort((a, b) => a - b),
    );
  };

  const handleSaveSchedule = () => {
    if (!onSaveSchedule) return;
    const parsed = parseTimeValue(scheduleTime);
    if (!parsed) return;
    onSaveSchedule({
      enabled: scheduleEnabled,
      days: scheduleDays,
      hour: parsed.hour,
      minute: parsed.minute,
      timezone: scheduleTimezone.trim() || "Asia/Shanghai",
      incremental_enabled: incrementalEnabled,
      full_scan_interval_days: fullScanIntervalDays,
    });
  };

  return (
    <div className="bg-canvas border border-hairline rounded-md p-4 space-y-3">
      {/* Title row */}
      <div className="flex flex-wrap items-center justify-between gap-3">
        <div className="flex items-center gap-2">
          {status.running ? (
            <Loader2 className="w-4 h-4 animate-spin text-primary" />
          ) : status.message === "cancelled" ? (
            <XCircle className="w-4 h-4 text-mute" />
          ) : status.message === "done" && !hasScanErrors ? (
            <CheckCircle2 className="w-4 h-4 text-green-600" />
          ) : showError || hasScanErrors ? (
            <AlertCircle className="w-4 h-4 text-amber-500" />
          ) : (
            <FolderSearch className="w-4 h-4 text-mute" />
          )}
          <span className="text-body-sm font-semibold text-ink">{displayLabel}</span>
        </div>

        {status.running && onCancel && (
          <button
            onClick={onCancel}
            disabled={isCancelPending}
            className="text-btn-sm font-bold text-danger hover:text-red-800 disabled:text-stone transition-colors"
          >
            {isCancelPending ? "取消中…" : "取消任务"}
          </button>
        )}

        {!status.running && (
          <div className="flex flex-wrap items-center justify-end gap-3">
            {onReindex && (
              <div className="flex items-center gap-3">
                <div className="flex items-center gap-1">
                  <button
                    onClick={() => onReindex("missing_metadata")}
                    disabled={isReindexPending || isPending}
                    title="仅对缺少拍摄日期的照片重新提取 EXIF 元数据"
                    className="text-btn-sm font-bold text-secondary hover:text-ink disabled:text-stone transition-colors"
                  >
                    {isReindexPending ? "处理中…" : "补全元数据"}
                  </button>
                  <button
                    onClick={() => onReindex("all")}
                    disabled={isReindexPending || isPending}
                    title="对所有照片重新提取 EXIF 元数据"
                    className="text-caption-sm text-mute hover:text-ink disabled:text-stone transition-colors px-1"
                  >
                    (全部)
                  </button>
                </div>
                <button
                  onClick={() => onReindex("missing_location")}
                  disabled={isReindexPending || isPending}
                  title="仅对已有 GPS 但缺少地点名的照片补全地点信息"
                  className="text-btn-sm font-bold text-emerald-700 hover:text-emerald-900 disabled:text-stone transition-colors"
                >
                  {isReindexPending ? "处理中…" : "补地点"}
                </button>
              </div>
            )}
            <button
              onClick={handleStart}
              disabled={isPending || isReindexPending}
              className="min-h-11 text-btn-sm font-bold text-primary transition-colors hover:text-primary-pressed focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-focus-outer disabled:text-stone"
            >
              {isPending ? "启动中…" : rebuild ? "重建并扫描" : full ? "全量扫描" : "重新扫描"}
            </button>
          </div>
        )}
      </div>

      {modeLine && (
        <p className="text-caption-sm text-mute px-1" data-testid="scan-mode-line">
          {modeLine}
        </p>
      )}

      {suspectRoots.length > 0 && (
        <div className="flex flex-wrap items-start justify-between gap-3 rounded-md border border-amber-300 bg-amber-50 px-3 py-2">
          <div className="flex items-start gap-2 min-w-0">
            <ShieldAlert className="w-4 h-4 text-amber-600 shrink-0 mt-0.5" />
            <div className="space-y-0.5 min-w-0">
              <p className="text-body-sm font-semibold text-amber-800">
                增量基线存疑（{suspectRoots.length} 个库根）
              </p>
              <p className="text-caption-sm leading-relaxed text-amber-700 break-all">
                验证扫描发现目录修改时间不可信，该库根已改为始终全量扫描。排查后可重置基线重新验证。
                {suspectRoots[0]?.suspect_reason ? ` 首条差异：${suspectRoots[0].suspect_reason}` : ""}
              </p>
            </div>
          </div>
          {onResetState && (
            <button
              type="button"
              onClick={handleResetState}
              disabled={isResetStatePending || status.running}
              className="min-h-11 text-btn-sm font-bold text-amber-800 hover:text-amber-900 disabled:text-stone transition-colors"
            >
              {isResetStatePending ? "重置中…" : "重置扫描基线"}
            </button>
          )}
        </div>
      )}

      {!status.running && (
        <label className="flex min-h-11 cursor-pointer items-start gap-3 rounded-md border border-hairline bg-surface-soft px-3 py-2.5">
          <input
            type="checkbox"
            checked={full}
            onChange={(event) => setFull(event.target.checked)}
            disabled={isPending || isReindexPending || rebuild}
            className="mt-0.5 h-5 w-5 shrink-0 accent-danger focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-focus-outer"
          />
          <span className="space-y-0.5">
            <span className="block text-body-sm font-semibold text-ink">全量扫描</span>
            <span className="block text-caption-sm leading-relaxed text-mute">
              仅本次扫描生效。遍历所有目录；未变化的文件仍跳过处理，不清除索引。手动扫描不会自动全量，需要时勾选此项。
            </span>
          </span>
        </label>
      )}

      {!status.running && (
        <label className="flex min-h-11 cursor-pointer items-start gap-3 rounded-md border border-hairline bg-surface-soft px-3 py-2.5">
          <input
            type="checkbox"
            checked={rebuild}
            onChange={(event) => {
              const checked = event.target.checked;
              setRebuild(checked);
              if (checked) setFull(true);
            }}
            disabled={isPending || isReindexPending}
            className="mt-0.5 h-5 w-5 shrink-0 accent-danger focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-focus-outer"
          />
          <span className="space-y-0.5">
            <span className="block text-body-sm font-semibold text-ink">重建照片库索引</span>
            <span className="block text-caption-sm leading-relaxed text-mute">
              仅本次扫描生效。清除当前项目旧照片记录、metadata、AI 标签、向量和人脸关联后重新扫描；不会删除原始照片。
            </span>
          </span>
        </label>
      )}

      {onSaveSchedule && (
        <section className="space-y-2.5 rounded-md border border-hairline bg-surface-soft px-3 py-2.5">
          <div className="flex flex-wrap items-center justify-between gap-3">
            <div className="flex items-center gap-2">
              <Clock className="w-4 h-4 text-mute" />
              <span className="text-body-sm font-semibold text-ink">定时增量扫描</span>
            </div>
            <label className="flex min-h-11 cursor-pointer items-center gap-2">
              <input
                type="checkbox"
                checked={scheduleEnabled}
                onChange={(event) => setScheduleEnabled(event.target.checked)}
                disabled={isScheduleSavePending}
                className="h-5 w-5 accent-danger focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-focus-outer"
              />
              <span className="text-body-sm font-semibold text-ink">启用</span>
            </label>
          </div>
          <p className="text-caption-sm leading-relaxed text-mute">
            在选中日期的指定时间（配置时区）自动触发一次扫描：只遍历有变化的目录，跳过大小与修改时间均未变化的文件；距上次全量超过设定天数时改为全量，当天已扫描过则不再重复。
          </p>
          {isScheduleLoading ? (
            <div className="flex items-center gap-2 text-mute text-caption-sm px-1 py-1.5">
              <Loader2 className="w-4 h-4 animate-spin" />
              <span>加载定时配置…</span>
            </div>
          ) : (
            <>
              <div className="flex flex-wrap items-center gap-1.5">
                {WEEKDAYS.map(({ value, label, title }) => {
                  const active = scheduleDays.includes(value);
                  return (
                    <button
                      key={value}
                      type="button"
                      title={title}
                      aria-pressed={active}
                      onClick={() => toggleScheduleDay(value)}
                      disabled={isScheduleSavePending}
                      className={[
                        "h-9 w-9 rounded-md border text-body-sm font-semibold transition-colors focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-focus-outer disabled:opacity-60",
                        active
                          ? "border-primary bg-primary text-white"
                          : "border-hairline bg-canvas text-ink hover:border-primary",
                      ].join(" ")}
                    >
                      {label}
                    </button>
                  );
                })}
              </div>
              <div className="flex flex-wrap items-center gap-3">
                <label className="flex min-h-11 cursor-pointer items-center gap-2">
                  <input
                    type="checkbox"
                    aria-label="启用增量扫描"
                    checked={incrementalEnabled}
                    onChange={(event) => setIncrementalEnabled(event.target.checked)}
                    disabled={isScheduleSavePending}
                    className="h-5 w-5 accent-danger focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-focus-outer"
                  />
                  <span className="text-caption-sm text-ink">启用增量扫描</span>
                </label>
                <label className="flex items-center gap-2 text-caption-sm text-mute">
                  每
                  <input
                    type="number"
                    aria-label="全量扫描间隔天数"
                    min={0}
                    max={365}
                    value={fullScanIntervalDays}
                    onChange={(event) => {
                      const parsed = Number(event.target.value);
                      setFullScanIntervalDays(Number.isFinite(parsed) ? parsed : 0);
                    }}
                    disabled={isScheduleSavePending || !incrementalEnabled}
                    className="h-11 w-20 rounded-md border border-hairline bg-canvas px-2 text-body-sm text-ink focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-focus-outer disabled:opacity-60"
                  />
                  天全量扫描一次
                  <span className="text-caption-sm text-mute">（仅计划扫描触发；0 = 关闭）</span>
                </label>
              </div>
              <div className="flex flex-wrap items-center gap-3">
                <input
                  type="time"
                  aria-label="扫描时间"
                  value={scheduleTime}
                  onChange={(event) => setScheduleTime(event.target.value)}
                  disabled={isScheduleSavePending}
                  className="h-11 rounded-md border border-hairline bg-canvas px-2 text-body-sm text-ink focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-focus-outer"
                />
                <input
                  type="text"
                  aria-label="时区"
                  value={scheduleTimezone}
                  onChange={(event) => setScheduleTimezone(event.target.value)}
                  disabled={isScheduleSavePending}
                  spellCheck={false}
                  className="h-11 w-44 rounded-md border border-hairline bg-canvas px-2 text-body-sm text-ink focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-focus-outer"
                />
                <button
                  onClick={handleSaveSchedule}
                  disabled={isScheduleSavePending || scheduleDays.length === 0 || !parseTimeValue(scheduleTime)}
                  className="min-h-11 text-btn-sm font-bold text-primary transition-colors hover:text-primary-pressed focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-focus-outer disabled:text-stone"
                >
                  {isScheduleSavePending ? "保存中…" : "保存定时配置"}
                </button>
              </div>
              {scheduleError && (
                <p className="text-caption-sm text-danger break-all">{scheduleError}</p>
              )}
            </>
          )}
        </section>
      )}

      {/* Error alert */}
      {showError && (
        <div className="flex items-start gap-2 rounded-md bg-red-50 border border-red-200 px-3 py-2">
          <AlertCircle className="w-4 h-4 text-red-500 shrink-0 mt-0.5" />
          <p className="text-caption-sm text-red-700 break-all">{showError}</p>
        </div>
      )}

      {/* Current file */}
      {status.running && status.current_path && (
        <p className="text-caption-sm text-mute truncate">
          {status.current_path.split("/").pop()}
        </p>
      )}

      <section className="grid grid-cols-2 gap-2 sm:grid-cols-3 xl:grid-cols-6">
        <div className="rounded-md border border-hairline bg-canvas px-3 py-2">
          <p className="text-caption-sm text-mute">当前阶段</p>
          <p className="text-body-sm font-semibold text-ink">{stageLabel ?? "-"}</p>
        </div>
        <div className="rounded-md border border-hairline bg-canvas px-3 py-2">
          <p className="text-caption-sm text-mute">已发现</p>
          <p className="text-body-sm font-semibold text-ink">{status.discovered_count ?? status.scanned}</p>
        </div>
        <div className="rounded-md border border-hairline bg-canvas px-3 py-2">
          <p className="text-caption-sm text-mute">已预处理</p>
          <p className="text-body-sm font-semibold text-ink">{status.prepared_count ?? 0}</p>
        </div>
        <div className="rounded-md border border-hairline bg-canvas px-3 py-2">
          <p className="text-caption-sm text-mute">已落库</p>
          <p className="text-body-sm font-semibold text-ink">{status.persisted_count ?? 0}</p>
        </div>
        <div className="rounded-md border border-hairline bg-canvas px-3 py-2">
          <p className="text-caption-sm text-mute">队列积压</p>
          <p className="text-body-sm font-semibold text-ink">{status.queue_depth ?? 0}</p>
        </div>
        <div className="rounded-md border border-hairline bg-canvas px-3 py-2">
          <p className="text-caption-sm text-mute">最近阶段耗时</p>
          <p className="text-body-sm font-semibold text-ink">
            {typeof status.last_stage_latency_ms === "number" ? `${status.last_stage_latency_ms} ms` : "-"}
          </p>
        </div>
        <div className="rounded-md border border-hairline bg-canvas px-3 py-2">
          <p className="text-caption-sm text-mute">跳过未变更</p>
          <p className="text-body-sm font-semibold text-ink">{status.skipped_unchanged ?? 0}</p>
        </div>
        {typeof status.dirs_total === "number" && (
          <div className="rounded-md border border-hairline bg-canvas px-3 py-2">
            <p className="text-caption-sm text-mute">剪枝目录 / 已知目录</p>
            <p className="text-body-sm font-semibold text-ink">
              {status.dirs_pruned ?? 0} / {status.dirs_total}
            </p>
          </div>
        )}
      </section>

      {recentFiles.length > 0 && (
        <section className="space-y-2 pt-1 border-t border-hairline">
          <div className="flex items-center gap-2">
            <FolderSearch className="w-4 h-4 text-primary" />
            <h3 className="text-body-sm font-semibold text-ink">最近文件进度</h3>
            <span className="text-caption-sm text-mute">{recentFiles.length} 条</span>
          </div>
          <div className="space-y-1.5 max-h-64 overflow-auto pr-1">
            {[...recentFiles].reverse().map((entry, index) => {
              const isFailed = entry.status === "failed";
              const fileName = entry.path.split("/").pop() || entry.path;
              return (
                <div
                  key={`${entry.timestamp}-${entry.path}-${index}`}
                  className="bg-canvas border border-hairline rounded-md px-4 py-2.5 space-y-0.5"
                >
                  <div className="flex items-center justify-between gap-2">
                    <p className="text-body-sm text-ink truncate" title={entry.path}>
                      {fileName}
                    </p>
                    <span
                      className={[
                        "text-caption-sm font-medium whitespace-nowrap",
                        isFailed ? "text-danger" : "text-green-700",
                      ].join(" ")}
                    >
                      {isFailed ? "失败" : "成功"}
                    </span>
                  </div>
                  <p className="text-caption-sm text-mute break-all">{entry.path}</p>
                  {entry.message && (
                    <p className="text-caption-sm text-danger whitespace-pre-wrap break-all">
                      {entry.message}
                    </p>
                  )}
                </div>
              );
            })}
          </div>
        </section>
      )}

      <ProjectTaskFailureDetails
        projectId={projectId}
        taskId={status.task_id}
        expectedCount={status.errors}
        title="扫描失败明细"
      />
    </div>
  );
}
