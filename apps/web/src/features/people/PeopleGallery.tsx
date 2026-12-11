import { Users } from "lucide-react";
import type { PersonSummary } from "@/api";
import { api } from "@/api";
import { formatDateTime } from "@/components/people/formatDateTime";

interface PeopleGalleryProps {
  projectId: number;
  faceCropEnabled: boolean;
  people: PersonSummary[];
  loading: boolean;
  error: Error | null;
  onSelect: (personId: number) => void;
}

function StatusBadge({ isNamed }: { isNamed: boolean }) {
  return (
    <span
      className={[
        "inline-flex items-center rounded-full px-2 py-0.5 text-caption-sm font-medium",
        isNamed ? "bg-success/10 text-success" : "bg-secondary-bg text-mute",
      ].join(" ")}
    >
      {isNamed ? "已命名" : "未命名"}
    </span>
  );
}

export function PeopleGallery({ projectId, faceCropEnabled, people, loading, error, onSelect }: PeopleGalleryProps) {
  if (loading && people.length === 0) {
    return (
      <div className="grid grid-cols-[repeat(auto-fill,minmax(180px,1fr))] gap-3" aria-label="正在加载人物">
        {Array.from({ length: 8 }).map((_, index) => (
          <div key={index} className="overflow-hidden rounded-md border border-hairline bg-canvas">
            <div className="aspect-square animate-pulse bg-secondary-bg motion-reduce:animate-none" />
            <div className="space-y-2 p-3">
              <div className="h-4 w-2/3 animate-pulse rounded-sm bg-secondary-bg motion-reduce:animate-none" />
              <div className="h-3 w-1/2 animate-pulse rounded-sm bg-secondary-bg motion-reduce:animate-none" />
            </div>
          </div>
        ))}
      </div>
    );
  }

  if (error) {
    return (
      <div className="rounded-md border border-danger/30 bg-danger/5 p-4 text-body-sm text-danger" role="alert">
        人物列表加载失败：{error.message}
      </div>
    );
  }

  if (people.length === 0) {
    return (
      <div className="flex flex-col items-center gap-3 rounded-md border border-dashed border-hairline p-10 text-center text-mute">
        <Users className="h-8 w-8 text-stone" aria-hidden="true" />
        <p className="text-body-sm">没有符合条件的人物</p>
      </div>
    );
  }

  return (
    <div className="grid grid-cols-[repeat(auto-fill,minmax(180px,1fr))] gap-3" role="list" aria-label="人物画廊">
      {people.map((person) => {
        const coverUrl =
          faceCropEnabled && person.representative_face_detection_id
            ? api.projectFaces.cropUrl(
                projectId,
                person.representative_face_detection_id,
                person.updated_at,
              )
            : null;
        return (
          <button
            key={person.id}
            type="button"
            role="listitem"
            onClick={() => onSelect(person.id)}
            className="group overflow-hidden rounded-md border border-hairline bg-canvas text-left transition-colors hover:bg-surface-card focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-focus-outer"
          >
            <div className="aspect-square w-full overflow-hidden bg-secondary-bg">
              {coverUrl ? (
                <img
                  src={coverUrl}
                  alt={`${person.display_name || "未命名人物"} 的代表头像`}
                  loading="lazy"
                  decoding="async"
                  className="h-full w-full object-cover"
                />
              ) : (
                <div className="flex h-full w-full items-center justify-center text-stone">
                  <Users className="h-8 w-8" aria-hidden="true" />
                </div>
              )}
            </div>
            <div className="space-y-1 p-3">
              <div className="flex items-center justify-between gap-2">
                <span className="min-w-0 truncate text-body-sm font-semibold text-ink">
                  {person.display_name || "未命名人物"}
                </span>
                <StatusBadge isNamed={person.is_named} />
              </div>
              <div className="flex flex-wrap items-center gap-x-3 gap-y-0.5 text-caption-sm text-mute">
                <span>样本 <strong className="tabular-nums text-ink">{person.sample_count.toLocaleString()}</strong></span>
                <span>已确认 <strong className="tabular-nums text-ink">{person.confirmed_sample_count.toLocaleString()}</strong></span>
                {person.review_pending_count > 0 && (
                  <span className="text-warning">待确认 <strong className="tabular-nums">{person.review_pending_count.toLocaleString()}</strong></span>
                )}
              </div>
              <p className="text-caption-sm text-ash">更新于 {formatDateTime(person.updated_at)}</p>
            </div>
          </button>
        );
      })}
    </div>
  );
}
