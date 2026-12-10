import { useState } from "react";
import { ChevronLeft, ChevronRight, Download, ImageIcon, Maximize2, Video, X } from "lucide-react";
import { api, type Photo } from "@/api";

interface PhotoDetailHeaderProps {
  photo: Photo;
  onClose: () => void;
  onPrev?: () => void;
  onNext?: () => void;
  hasPrev?: boolean;
  hasNext?: boolean;
}

export function PhotoDetailHeader({
  photo,
  onClose,
  onPrev,
  onNext,
  hasPrev,
  hasNext,
}: PhotoDetailHeaderProps) {
  const [loaded, setLoaded] = useState(false);
  const projectId = photo.project_id;
  const isVideo = photo.mime_type?.startsWith("video/") ?? false;
  const previewUrl = api.projectPhotos.previewUrl(projectId, photo.id);

  return (
    <div className="relative flex min-h-52 items-center justify-center bg-black">
      {!loaded && (
        <div className="absolute inset-0 flex items-center justify-center">
          {isVideo ? (
            <Video className="w-10 h-10 text-white/50" />
          ) : (
            <ImageIcon className="w-10 h-10 text-white/50" />
          )}
        </div>
      )}
      {isVideo ? (
        <video
          src={previewUrl}
          poster={api.projectPhotos.thumbnailUrl(projectId, photo.id, photo.updated_at)}
          controls
          playsInline
          preload="metadata"
          aria-label={`播放视频 ${photo.file_name}`}
          className="max-h-[70vh] max-w-full object-contain focus-visible:ring-2 focus-visible:ring-primary"
          onLoadedMetadata={() => setLoaded(true)}
        />
      ) : (
        <img
          src={previewUrl}
          alt={photo.file_name}
          className="max-h-[70vh] max-w-full object-contain"
          style={{ opacity: loaded ? 1 : 0, transition: "opacity 0.2s" }}
          onLoad={() => setLoaded(true)}
        />
      )}
      {hasPrev !== undefined && (
        <button
          type="button"
          onClick={onPrev}
          disabled={!hasPrev}
          className="absolute top-3 left-3 flex h-9 w-9 items-center justify-center rounded-full bg-black/60 shadow-md transition-colors hover:bg-black/80 disabled:opacity-40"
          aria-label="上一张"
          title="上一张"
        >
          <ChevronLeft className="h-4 w-4 text-white" />
        </button>
      )}
      {hasNext !== undefined && (
        <button
          type="button"
          onClick={onNext}
          disabled={!hasNext}
          className="absolute top-3 left-14 flex h-9 w-9 items-center justify-center rounded-full bg-black/60 shadow-md transition-colors hover:bg-black/80 disabled:opacity-40"
          aria-label="下一张"
          title="下一张"
        >
          <ChevronRight className="h-4 w-4 text-white" />
        </button>
      )}
      <button
        onClick={onClose}
        className="absolute top-3 right-3 w-9 h-9 rounded-full bg-black/60 flex items-center justify-center shadow-md hover:bg-black/80 transition-colors"
        aria-label="关闭"
      >
        <X className="w-4 h-4 text-white" />
      </button>
      <a
        href={api.projectPhotos.originalUrl(projectId, photo.id)}
        download={photo.file_name}
        onClick={(e) => e.stopPropagation()}
        className="absolute top-3 right-14 w-9 h-9 rounded-full bg-black/60 flex items-center justify-center shadow-md hover:bg-black/80 transition-colors"
        aria-label={isVideo ? "下载原视频" : "下载原图"}
        title={isVideo ? "下载原视频" : "下载原图"}
      >
        <Download className="w-4 h-4 text-white" />
      </a>
      <a
        href={api.projectPhotos.originalUrl(projectId, photo.id)}
        target="_blank"
        rel="noreferrer"
        onClick={(e) => e.stopPropagation()}
        className="absolute top-3 right-24 w-9 h-9 rounded-full bg-black/60 flex items-center justify-center shadow-md hover:bg-black/80 transition-colors"
        aria-label="在新窗口查看原图"
        title="在新窗口查看原图"
      >
        <Maximize2 className="w-4 h-4 text-white" />
      </a>
    </div>
  );
}
