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
      className="sticky top-0 hidden max-h-[calc(100vh-11rem)] min-w-[132px] shrink-0 self-start flex-col overflow-y-auto pb-4 pr-0.5 2xl:flex"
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
                    "w-full grid grid-cols-[64px_1fr] items-center gap-1.5 h-[26px] px-1 rounded-sm",
                    "text-caption-md transition-colors text-left",
                    isActive
                      ? "bg-secondary-bg text-ink font-medium"
                      : "text-mute hover:text-ink hover:bg-surface-card",
                  ].join(" ")}
                  title={`${item.year}年${item.month}月 — ${item.count} 张`}
                >
                  <span className="flex items-baseline justify-between gap-1">
                    <span>{item.month}月</span>
                    <span className="tabular-nums text-ash">{item.count}</span>
                  </span>
                  <span className="relative h-1 rounded-full">
                    <span
                      className={`absolute left-0 top-0 h-1 rounded-full ${isActive ? "bg-accent" : "bg-stone"}`}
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
