import { useMemo } from "react";
import { useTimeline } from "@/hooks/usePhotos";
import type { FolderScope } from "@/api";

interface TimelineRailProps {
  projectId?: number | null;
  folderId?: number | null;
  folderScope?: FolderScope;
  activeKey?: string | null;
  onSelect: (key: string, dateFrom: string, dateTo: string) => void;
}

function formatTimelineCount(count: number) {
  return new Intl.NumberFormat("zh-CN", {
    notation: "compact",
    maximumFractionDigits: 1,
  }).format(count);
}

/**
 * 时间线导轨：按年分组的月份密度条。
 * 密度条宽度 = 该月张数 / 展示范围内最大月张数；当前选中月份用唯一强调色。
 */
export function TimelineRail({
  projectId,
  folderId,
  folderScope,
  activeKey,
  onSelect,
}: TimelineRailProps) {
  const { data, isLoading } = useTimeline(projectId, folderId, folderScope);

  const byYear = useMemo(() => {
    const items = data?.items ?? [];
    const map = new Map<number, typeof items>();
    for (const item of items) {
      const bucket = map.get(item.year) ?? [];
      bucket.push(item);
      map.set(item.year, bucket);
    }
    return map;
  }, [data]);

  const maxCount = useMemo(
    () => Math.max(1, ...(data?.items.map((item) => item.count) ?? [1])),
    [data],
  );

  if (isLoading) return null;
  if (!data?.items.length) return null;

  const years = [...byYear.keys()].sort((a, b) => b - a);

  return (
    <nav
      className="sticky top-0 hidden h-full max-h-none w-36 shrink-0 flex-col overflow-y-auto px-2 pb-4 2xl:flex"
      aria-label="时间线"
    >
      {years.map((year) => {
        const months = byYear.get(year)!;
        return (
          <div key={year} className="mb-2">
            <p className="text-caption-md text-ash mb-1 px-1 font-medium">{year}</p>
            {months.map((item) => {
              const isActive = item.key === activeKey;
              // date_from = first day of month, date_to = first day of next month
              const dateFrom = `${item.year}-${String(item.month).padStart(2, "0")}-01`;
              const nextMonth = item.month === 12 ? 1 : item.month + 1;
              const nextYear = item.month === 12 ? item.year + 1 : item.year;
              const dateTo = `${nextYear}-${String(nextMonth).padStart(2, "0")}-01`;
              const width = Math.max(6, Math.round((item.count / maxCount) * 100));

              return (
                <button
                  key={item.key}
                  onClick={() => onSelect(item.key, dateFrom, dateTo)}
                  className={[
                    "w-full space-y-1 rounded-sm px-1.5 py-1.5",
                    "text-caption-md transition-colors text-left",
                    isActive
                      ? "bg-secondary-bg text-ink font-medium"
                      : "text-mute hover:text-ink hover:bg-surface-card",
                  ].join(" ")}
                  title={`${item.year}年${item.month}月 — ${item.count} 张`}
                >
                  <span className="flex items-baseline justify-between gap-2">
                    <span>{item.month}月</span>
                    <span className="shrink-0 tabular-nums text-ash">{formatTimelineCount(item.count)}</span>
                  </span>
                  <span className="block h-1.5 rounded-full bg-hairline">
                    <span
                      className={`block h-1.5 rounded-full ${isActive ? "bg-accent" : "bg-secondary"}`}
                      style={{ width: `${width}%` }}
                    />
                  </span>
                </button>
              );
            })}
          </div>
        );
      })}
    </nav>
  );
}
