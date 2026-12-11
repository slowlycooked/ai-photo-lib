import { useEffect, useState } from "react";
import { ChevronLeft, ChevronRight, Download, Maximize2, Minimize2, X } from "lucide-react";
import type { Photo } from "@/api";
import { api } from "@/api";

interface PhotoViewerProps {
  photo: Photo;
  index: number;
  total: number;
  prevPhoto?: Photo | null;
  nextPhoto?: Photo | null;
  onClose: () => void;
  onPrev?: () => void;
  onNext?: () => void;
}

/**
 * 沉浸式原图预览：HEIC 走 preview 派生，下载保持原格式。
 * 左右方向键连续浏览，Esc 关闭，Space 切换适应窗口 / 1:1。
 */
export function PhotoViewer({
  photo,
  index,
  total,
  prevPhoto,
  nextPhoto,
  onClose,
  onPrev,
  onNext,
}: PhotoViewerProps) {
  const [actualSize, setActualSize] = useState(false);
  const previewUrl = api.projectPhotos.previewUrl(photo.project_id, photo.id);
  const originalUrl = api.projectPhotos.originalUrl(photo.project_id, photo.id);

  // Two previews are enough for keyboard browsing. Never fan out requests for
  // the full loaded collection just because Viewer was opened.
  useEffect(() => {
    const preload = (target: Photo | null | undefined) => {
      if (!target || target.project_id == null) return;
      const image = new Image();
      image.decoding = "async";
      image.src = api.projectPhotos.previewUrl(target.project_id, target.id);
    };
    preload(prevPhoto);
    preload(nextPhoto);
  }, [nextPhoto, prevPhoto]);

  useEffect(() => {
    const handleKeyDown = (event: KeyboardEvent) => {
      if (event.key === "Escape") {
        event.preventDefault();
        onClose();
      } else if (event.key === "ArrowLeft") {
        event.preventDefault();
        onPrev?.();
      } else if (event.key === "ArrowRight") {
        event.preventDefault();
        onNext?.();
      } else if (event.key === " ") {
        event.preventDefault();
        setActualSize((current) => !current);
      }
    };
    window.addEventListener("keydown", handleKeyDown);
    return () => window.removeEventListener("keydown", handleKeyDown);
  }, [onClose, onNext, onPrev]);

  return (
    <div className="fixed inset-0 z-50 flex flex-col bg-black/95" role="dialog" aria-modal="true" aria-label="照片预览">
      <header className="flex h-14 items-center justify-between px-4 text-white">
        <div className="min-w-0">
          <p className="truncate text-body-sm font-medium">{photo.file_name}</p>
          <p className="text-caption-sm text-white/60">
            {index + 1} / {total}
          </p>
        </div>
        <div className="flex items-center gap-1">
          <button
            type="button"
            onClick={() => setActualSize((current) => !current)}
            className="flex h-9 w-9 items-center justify-center rounded-md text-white/80 hover:bg-white/10 hover:text-white"
            aria-label={actualSize ? "适应窗口" : "按原始尺寸查看"}
            title={actualSize ? "适应窗口" : "按原始尺寸查看"}
          >
            {actualSize ? <Minimize2 className="h-4 w-4" /> : <Maximize2 className="h-4 w-4" />}
          </button>
          <a
            href={originalUrl}
            download={photo.file_name}
            className="flex h-9 w-9 items-center justify-center rounded-md text-white/80 hover:bg-white/10 hover:text-white"
            aria-label="下载原图"
            title="下载原图"
          >
            <Download className="h-4 w-4" />
          </a>
          <button
            type="button"
            onClick={onClose}
            className="flex h-9 w-9 items-center justify-center rounded-md text-white/80 hover:bg-white/10 hover:text-white"
            aria-label="关闭预览"
            title="关闭预览 (Esc)"
          >
            <X className="h-5 w-5" />
          </button>
        </div>
      </header>

      <div className="relative flex min-h-0 flex-1 items-center justify-center px-4 pb-16">
        <img
          src={previewUrl}
          alt={photo.file_name}
          className={[
            actualSize ? "max-h-none max-w-none" : "max-h-full max-w-full",
            "object-contain",
          ].join(" ")}
        />
        <button
          type="button"
          onClick={() => onPrev?.()}
          disabled={!onPrev}
          className="absolute left-4 top-1/2 flex h-11 w-11 -translate-y-1/2 items-center justify-center rounded-full bg-white/10 text-white hover:bg-white/20 disabled:opacity-30"
          aria-label="上一张"
        >
          <ChevronLeft className="h-6 w-6" />
        </button>
        <button
          type="button"
          onClick={() => onNext?.()}
          disabled={!onNext}
          className="absolute right-4 top-1/2 flex h-11 w-11 -translate-y-1/2 items-center justify-center rounded-full bg-white/10 text-white hover:bg-white/20 disabled:opacity-30"
          aria-label="下一张"
        >
          <ChevronRight className="h-6 w-6" />
        </button>
      </div>
    </div>
  );
}
