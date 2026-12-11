import { memo } from "react";
import type { PhotoTileData } from "./justifiedLayout";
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
  onOpenPhoto: (photo: PhotoTileData, index: number) => void;
  onPreviewPhoto: (photo: PhotoTileData, index: number) => void;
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
    <div style={{ height: totalHeight }} role="group" aria-label="照片网格">
      <div style={{ transform: `translateY(${offsetY}px)` }}>
        {visible.map((entry, position) => {
          const itemHeight = entry.height;
          if (entry.type === "month") {
            const Heading = entry.testId ? "h2" : "h3";
            return (
              <div
                key={`month:${entry.key}`}
                data-month-key={entry.key}
                data-testid={entry.testId}
                style={{ height: itemHeight, marginBottom: PHOTO_GRID_GAP }}
                className="flex flex-col justify-center"
              >
                <div className="flex items-baseline justify-between gap-3">
                  {entry.label ? (
                    <Heading
                      id={entry.headerId}
                      className={[
                        "font-semibold text-ink",
                        entry.testId ? "text-body-md" : "text-body-sm",
                      ].join(" ")}
                    >
                      {entry.label}
                    </Heading>
                  ) : null}
                  {entry.note ? <span className="text-caption-md text-mute">{entry.note}</span> : null}
                </div>
                {entry.hint ? <p className="text-caption-md text-mute">{entry.hint}</p> : null}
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
