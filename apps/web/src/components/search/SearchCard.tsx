import { useState } from "react";
import { Link } from "react-router-dom";
import { Calendar, FolderSearch, ImageIcon, MapPin, ZoomIn } from "lucide-react";
import type { SearchResultItem } from "@/api/types";
import { formatLocationAddress, formatLocationSummary } from "@/lib/utils";

interface SearchCardProps {
  item: SearchResultItem;
  debug?: boolean;
  onPreview?: (item: SearchResultItem) => void;
  /** In a flat list, say which state the server assigned to this photo. */
  showMatchState?: boolean;
}

export function SearchCard({ item, debug, onPreview, showMatchState = false }: SearchCardProps) {
  const [loaded, setLoaded] = useState(false);
  const [failed, setFailed] = useState(false);
  const [retryNonce, setRetryNonce] = useState(0);
  const locationSummary = formatLocationSummary(item, { short: true });
  const locationAddress = formatLocationAddress(item);
  const takenAtLabel = item.taken_at
    ? new Date(item.taken_at).toLocaleDateString("zh-CN", {
        year: "numeric",
        month: "short",
        day: "numeric",
      })
    : null;

  return (
    <div className="break-inside-avoid mb-3">
      <div className="bg-canvas rounded-md overflow-hidden border border-hairline hover:shadow-md transition-shadow">
        <div
          style={{ aspectRatio: item.width && item.height ? `${item.width}/${item.height}` : "4/3" }}
          onClick={() => onPreview?.(item)}
          role="button"
          aria-label={`预览 ${item.file_name}`}
          tabIndex={0}
          onKeyDown={(e) => {
            if (e.key === "Enter" || e.key === " ") {
              e.preventDefault();
              onPreview?.(item);
            }
          }}
          className="relative bg-surface-card cursor-zoom-in group focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-inset focus-visible:ring-focus-outer"
        >
          {!loaded && (
            <div className="absolute inset-0 flex items-center justify-center">
              <ImageIcon className="w-8 h-8 text-stone" />
            </div>
          )}
          {failed ? (
            <button
              type="button"
              onClick={(event) => {
                event.stopPropagation();
                setLoaded(false);
                setFailed(false);
                setRetryNonce(Date.now());
              }}
              className="absolute inset-0 flex flex-col items-center justify-center gap-1 text-caption-sm text-stone"
            >
              <ImageIcon className="h-6 w-6" aria-hidden="true" />
              无法加载，点击重试
            </button>
          ) : (
            <img
              src={retryNonce ? `${item.thumbnail_url}${item.thumbnail_url.includes("?") ? "&" : "?"}retry=${retryNonce}` : item.thumbnail_url}
              alt={item.file_name}
              className="block w-full h-full object-cover"
              style={{ opacity: loaded ? 1 : 0, transition: "opacity 0.2s" }}
              onLoad={() => setLoaded(true)}
              onError={() => setFailed(true)}
            />
          )}
          <div className="absolute inset-0 bg-black/0 group-hover:bg-black/20 transition-colors flex items-center justify-center">
            <ZoomIn className="w-6 h-6 text-white opacity-0 group-hover:opacity-100 transition-opacity drop-shadow" />
          </div>
        </div>

        <div className="p-3 space-y-2">
          {item.caption && <p className="text-body-sm text-ink line-clamp-1">{item.caption}</p>}

          {showMatchState && item.match_group ? (
            <p
              className={`text-caption-md font-medium ${
                item.match_group === "matched" ? "text-success" : "text-warning"
              }`}
            >
              {item.match_group === "matched" ? "条件已满足" : "部分条件待确认"}
            </p>
          ) : null}

          {(locationSummary || takenAtLabel) && (
            <div className="flex flex-wrap gap-1.5">
              {locationSummary && (
                <span className="inline-flex items-center gap-1 rounded-full bg-success/10 px-2.5 py-1 text-[11px] font-medium text-success">
                  <MapPin className="h-3.5 w-3.5" />
                  <span className="max-w-[180px] truncate" title={locationAddress ?? locationSummary}>
                    {locationSummary}
                  </span>
                </span>
              )}
              {takenAtLabel && (
                <span className="inline-flex items-center gap-1 rounded-full bg-surface-card px-2.5 py-1 text-[11px] font-medium text-mute">
                  <Calendar className="h-3.5 w-3.5" />
                  {takenAtLabel}
                </span>
              )}
            </div>
          )}

          {item.matched_tags.length > 0 && (
            <div className="flex flex-wrap gap-1">
              {item.matched_tags.slice(0, 3).map((tag) => (
                <span
                  key={tag}
                  className="px-2 py-0.5 rounded-full bg-primary/10 text-link text-caption-md font-medium"
                >
                  {tag}
                </span>
              ))}
            </div>
          )}

          <div className="flex items-center justify-between gap-2">
            <p className="min-w-0 truncate text-caption-sm text-ash">{item.file_name}</p>
            <Link
              to={`/photos?photo_id=${item.photo_id}`}
              aria-label={`在原文件夹中查看 ${item.file_name}`}
              title="在原文件夹中查看"
              className="inline-flex h-7 w-7 shrink-0 items-center justify-center rounded-sm text-mute hover:bg-secondary-bg hover:text-ink"
            >
              <FolderSearch className="h-3.5 w-3.5" />
            </Link>
          </div>
          {item.face_count != null && item.face_count > 0 && (
            <p className="text-caption-sm text-mute">人脸 {item.face_count}</p>
          )}

          {debug && (
            <div className="text-[10px] font-mono text-mute space-y-0.5 border-t border-dashed border-hairline pt-1">
              {(item.taken_at || item.camera_make || item.camera_model || item.iso != null || item.gps_latitude != null) && (
                <div className="text-[9px] text-teal-700 dark:text-teal-300 space-y-0">
                  {item.taken_at && <div>📅 {new Date(item.taken_at).toLocaleDateString("zh-CN")}</div>}
                  {locationSummary && <div>📍 {locationSummary}</div>}
                  {(item.camera_make || item.camera_model) && (
                    <div>📷 {[item.camera_make, item.camera_model].filter(Boolean).join(" ")}</div>
                  )}
                  {item.iso != null && <div>ISO {item.iso}</div>}
                  {item.gps_latitude != null && <div>📍 GPS</div>}
                </div>
              )}
              {item.match_source?.includes("metadata") && (
                <div className="text-teal-600 dark:text-teal-400 font-semibold">metadata match</div>
              )}
              {(item.rrf_score != null || item.vector_score != null) && (
                <>
                  {item.rrf_score != null && <div>rrf: {item.rrf_score.toFixed(5)}</div>}
                  {item.keyword_score != null && <div>kw: {item.keyword_score.toFixed(4)}</div>}
                  {item.vector_score != null && <div>vec: {item.vector_score.toFixed(4)}</div>}
                  {item.field_scores && (
                    <div>
                      {Object.entries(item.field_scores)
                        .map(([k, v]) => `${k}:${(v as number).toFixed(3)}`)
                        .join(" ")}
                    </div>
                  )}
                </>
              )}
              {item.explain?.keyword && (
                <div className="text-[9px] text-accent dark:text-blue-400">
                  kw_rank:{item.explain.keyword.rank ?? "?"}{" "}
                  fields:{Object.keys(item.explain.keyword.matched_fields ?? {}).join(",")}
                </div>
              )}
              {item.explain?.vector && (
                <div className="text-[11px] text-mute">
                  vec_rank:{item.explain.vector.rank ?? "?"}{" "}
                  {Object.entries(item.explain.vector.field_scores ?? {})
                    .map(([k, v]) => `${k}:${(v as number).toFixed(3)}`)
                    .join(" ")}
                </div>
              )}
              {item.match_source && (
                <div className="text-[9px] text-stone">{item.match_source.join(" ")}</div>
              )}
            </div>
          )}
        </div>
      </div>
    </div>
  );
}
