import { memo, useMemo, useRef, useState } from "react";
import { ImageIcon, MapPin, Play } from "lucide-react";
import type { PhotoTileData } from "./justifiedLayout";
import { api } from "@/api";
import { formatLocationAddress, formatLocationSummary } from "@/lib/utils";

interface PhotoTileProps {
  photo: PhotoTileData;
  width: number;
  height: number;
  selected: boolean;
  selectMode: boolean;
  highlighted?: boolean;
  priority?: boolean;
  index: number;
  onOpen: (photo: PhotoTileData, index: number) => void;
  onPreview: (photo: PhotoTileData, index: number) => void;
  onToggleSelect: (
    photoId: number,
    checked: boolean,
    index: number,
    shiftKey: boolean,
  ) => void;
}

function PhotoTileImpl({
  photo,
  width,
  height,
  selected,
  selectMode,
  highlighted = false,
  priority = false,
  index,
  onOpen,
  onPreview,
  onToggleSelect,
}: PhotoTileProps) {
  const [loaded, setLoaded] = useState(false);
  const [errored, setErrored] = useState(false);
  const [retryNonce, setRetryNonce] = useState(0);
  const checkboxShiftRef = useRef(false);
  const locationSummary = useMemo(() => formatLocationSummary(photo, { short: true }), [photo]);
  const locationAddress = useMemo(() => formatLocationAddress(photo), [photo]);
  const gpsFallback =
    photo.gps_latitude != null && photo.gps_longitude != null
      ? `${photo.gps_latitude.toFixed(5)}, ${photo.gps_longitude.toFixed(5)}`
      : null;
  const thumbnailUrl =
    photo.thumbnailUrl ??
    (photo.project_id != null
      ? api.projectPhotos.thumbnailUrl(
          photo.project_id,
          photo.id,
          photo.updated_at,
          preferredThumbnailSize(width),
        )
      : "");
  const retryThumbnailUrl = retryNonce
    ? `${thumbnailUrl}${thumbnailUrl.includes("?") ? "&" : "?"}retry=${retryNonce}`
    : thumbnailUrl;
  const isVideo = photo.mime_type?.startsWith("video/") ?? false;

  return (
    <div
      id={`photo-${photo.id}`}
      data-photo-id={photo.id}
      className={[
        "group relative overflow-hidden bg-surface-card rounded-md",
        "focus:outline-none focus-visible:ring-2 focus-visible:ring-accent",
        highlighted ? "ring-2 ring-accent" : "",
      ].join(" ")}
      style={{ width, height }}
    >
      {selectMode && (
        <label
          className={[
            "absolute left-2 top-2 z-10 rounded-full bg-canvas/95 p-1 shadow-sm transition-opacity duration-150",
            selected ? "opacity-100" : "opacity-0 group-hover:opacity-100 focus-within:opacity-100",
          ].join(" ")}
          onClick={(e) => e.stopPropagation()}
        >
          <input
            type="checkbox"
            checked={selected}
            onClick={(e) => {
              e.stopPropagation();
              checkboxShiftRef.current = e.shiftKey;
            }}
            onChange={(e) =>
              onToggleSelect(photo.id, e.target.checked, index, checkboxShiftRef.current)
            }
            className="h-4 w-4"
            aria-label={`选择照片 ${photo.file_name}`}
          />
        </label>
      )}

      {isVideo && (
        <span
          className="absolute right-2 top-2 z-10 inline-flex h-8 w-8 items-center justify-center rounded-full bg-black/65 text-white shadow-md"
          title="视频"
          aria-hidden="true"
        >
          <Play className="h-4 w-4 fill-current" />
        </span>
      )}

      {errored ? (
        <button
          type="button"
          className="flex h-full w-full flex-col items-center justify-center gap-1 bg-secondary-bg"
          onClick={(event) => {
            event.stopPropagation();
            setLoaded(false);
            setErrored(false);
            setRetryNonce(Date.now());
          }}
        >
          <ImageIcon className="h-6 w-6 text-stone" />
          <span className="text-caption-sm text-stone">无法加载，点击重试</span>
        </button>
      ) : (
        <button
          type="button"
          aria-label={`${isVideo ? "查看视频" : "查看照片"} ${photo.file_name}`}
          onClick={() => onOpen(photo, index)}
          onKeyDown={(event) => {
            if (event.key === "Enter") {
              event.preventDefault();
              onOpen(photo, index);
            } else if (event.key === " ") {
              event.preventDefault();
              onPreview(photo, index);
            }
          }}
          className="block h-full w-full cursor-pointer focus:outline-none focus-visible:ring-2 focus-visible:ring-accent"
        >
          <img
            src={retryThumbnailUrl}
            alt=""
            ref={(image) => image?.setAttribute("fetchpriority", priority ? "high" : "auto")}
            className="block h-full w-full object-cover"
            style={{ opacity: loaded ? 1 : 0, transition: "opacity 0.2s" }}
            loading={priority ? "eager" : "lazy"}
            decoding="async"
            onLoad={() => setLoaded(true)}
            onError={() => setErrored(true)}
          />
        </button>
      )}

      {(locationSummary || gpsFallback) && (
        <div className="absolute bottom-2 right-2 max-w-[62%] overflow-hidden opacity-0 transition-opacity duration-150 group-hover:opacity-100">
          <span
            className="flex items-center gap-1.5 overflow-hidden rounded-full border border-white/12 bg-black/72 px-3 py-1 text-[11px] font-medium text-white shadow-sm backdrop-blur-sm"
            title={locationAddress ?? locationSummary ?? gpsFallback ?? ""}
          >
            <MapPin className="h-3.5 w-3.5 shrink-0" />
            <span className="min-w-0 truncate">{locationSummary ?? gpsFallback}</span>
          </span>
        </div>
      )}
    </div>
  );
}

export const PhotoTile = memo(PhotoTileImpl);

const THUMBNAIL_SIZES = [160, 320, 640, 1280] as const;
type ThumbnailSize = (typeof THUMBNAIL_SIZES)[number];

function preferredThumbnailSize(displayWidth: number): ThumbnailSize {
  const pixelRatio = typeof window === "undefined" ? 1 : window.devicePixelRatio || 1;
  const target = Math.ceil(displayWidth * pixelRatio);
  return THUMBNAIL_SIZES.find((size) => size >= target) ?? 1280;
}
