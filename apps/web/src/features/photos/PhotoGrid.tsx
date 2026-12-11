import { memo } from "react";
import type { Photo } from "@/api";
import { PHOTO_GRID_GAP, type PhotoGridEntry } from "./photoGridLayout";
import { PhotoTile } from "./PhotoTile";

interface PhotoGridProps {
  entries: PhotoGridEntry[];
  /** 虚拟窗口 */
  start: number;
  end: number;
  offsetY: number;
  totalHeight: number;
  selectMode: boolean;
  selectedIds: Set<number>;
  activePhotoId?: number | null;
  onOpenPhoto: (photo: Photo, index: number) => void;
  onPreviewPhoto: (photo: Photo, index: number) => void;
  onToggleSelect: (photoId: number, checked: boolean, index: number, shiftKey: boolean) => void;
}

function PhotoGridImpl({
  entries,
  start,
  end,
  offsetY,
  totalHeight,
  selectMode,
  selectedIds,
  activePhotoId,
  onOpenPhoto,
  onPreviewPhoto,
  onToggleSelect,
}: PhotoGridProps) {
  const visible = entries.slice(start, end);

  return (
    <div style={{ height: totalHeight }} role="list" aria-label="照片网格">
      <div style={{ transform: `translateY(${offsetY}px)` }}>
        {visible.map((entry, position) => {
          const itemHeight = entry.height;
          if (entry.type === "month") {
            return (
              <div
                key={`month:${entry.key}`}
                data-month-key={entry.key}
                style={{ height: itemHeight, marginBottom: PHOTO_GRID_GAP }}
                className="flex items-center"
              >
                <h3 className="text-body-sm font-semibold text-ink">{entry.label}</h3>
              </div>
            );
          }
          return (
            <div
              key={`row:${entry.groupKey}:${entry.startIndex}`}
              className="flex"
              style={{ height: itemHeight, marginBottom: PHOTO_GRID_GAP, gap: PHOTO_GRID_GAP }}
            >
              {entry.photos.map((photo, photoIndex) => (
                <PhotoTile
                  key={photo.id}
                  photo={photo}
                  width={entry.widths[photoIndex]}
                  height={itemHeight}
                  selected={selectedIds.has(photo.id)}
                  selectMode={selectMode}
                  highlighted={activePhotoId === photo.id}
                  priority={entry.startIndex + photoIndex < 8}
                  onOpen={(target) => onOpenPhoto(target, entry.startIndex + photoIndex)}
                  onPreview={(target) => onPreviewPhoto(target, entry.startIndex + photoIndex)}
                  onToggleSelect={(photoId, checked, shiftKey) =>
                    onToggleSelect(photoId, checked, entry.startIndex + photoIndex, shiftKey)
                  }
                />
              ))}
            </div>
          );
        })}
      </div>
    </div>
  );
}

export const PhotoGrid = memo(PhotoGridImpl);
