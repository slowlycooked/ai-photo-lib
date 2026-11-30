import { useEffect, useState } from "react";
import { ExternalLink, Loader2, X } from "lucide-react";
import { api } from "@/api";

/**
 * Lightbox for previewing the original photo behind a face detection.
 * Shared by the person detail panel and the people review page.
 */
export function OriginalPhotoLightbox({
  projectId,
  photoId,
  faceId,
  onClose,
}: {
  projectId: number;
  photoId: number;
  faceId: number;
  onClose: () => void;
}) {
  const [imgLoaded, setImgLoaded] = useState(false);
  const [imgError, setImgError] = useState<string | null>(null);

  useEffect(() => {
    function handleKey(e: KeyboardEvent) {
      if (e.key === "Escape") onClose();
    }
    window.addEventListener("keydown", handleKey);
    return () => window.removeEventListener("keydown", handleKey);
  }, [onClose]);

  return (
    <div
      className="fixed inset-0 z-50 flex items-center justify-center p-4"
      style={{ backgroundColor: "rgba(0,0,0,0.85)" }}
      onClick={onClose}
    >
      <div
        className="relative max-w-[92vw] max-h-[92vh] flex flex-col items-center"
        role="dialog"
        aria-modal="true"
        aria-label="查看人脸原图"
        onClick={(e) => e.stopPropagation()}
      >
        <button
          type="button"
          onClick={onClose}
          className="absolute top-3 right-3 z-10 flex h-11 w-11 items-center justify-center rounded-full bg-black/60 transition-colors hover:bg-black/80 focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-white motion-reduce:transition-none"
          aria-label="关闭预览"
        >
          <X className="h-5 w-5 text-white" aria-hidden="true" />
        </button>

        {!imgLoaded && (
          <div className="flex items-center justify-center" style={{ minWidth: 220, minHeight: 220 }}>
            {imgError ? (
              <div className="max-w-[320px] text-center text-white/85 text-sm px-4">{imgError}</div>
            ) : (
              <Loader2 className="h-8 w-8 animate-spin text-white/70 motion-reduce:animate-none" aria-hidden="true" />
            )}
          </div>
        )}

        <img
          src={api.projectPhotos.previewUrl(projectId, photoId)}
          alt={`人脸 ${faceId} 的原始照片`}
          decoding="async"
          className="rounded-md object-contain shadow-2xl"
          style={{
            maxWidth: "92vw",
            maxHeight: "84vh",
            opacity: imgLoaded ? 1 : 0,
            transition: "opacity 0.2s",
          }}
          onLoad={() => {
            setImgLoaded(true);
            setImgError(null);
          }}
          onError={() => {
            setImgLoaded(false);
            setImgError("原图预览加载失败，请确认文件仍在磁盘或稍后重试");
          }}
        />

        <div className="mt-3 flex items-center gap-3 rounded-md bg-black/60 px-3 py-1.5 text-white text-xs">
          <span>
            face #{faceId} · photo #{photoId}
          </span>
          <a
            href={api.projectPhotos.originalUrl(projectId, photoId)}
            target="_blank"
            rel="noreferrer"
            className="inline-flex items-center gap-1 rounded-md border border-white/30 px-2 py-1 text-white transition-colors hover:bg-white/15 focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-white"
            aria-label={`在新标签页打开 face ${faceId} 的原始照片`}
          >
            <ExternalLink className="h-3.5 w-3.5" aria-hidden="true" />
            新标签页打开原图
          </a>
        </div>
      </div>
    </div>
  );
}
