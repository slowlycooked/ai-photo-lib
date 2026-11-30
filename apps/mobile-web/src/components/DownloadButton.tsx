import { useState } from "react";
import { api } from "@/api";
import { canSharePhoto, shareOriginalPhoto } from "./photoSharing";

export function DownloadButton({
  projectId,
  photoId,
  fileName,
  mimeType,
}: {
  projectId: number;
  photoId: number;
  fileName: string;
  mimeType: string | null;
}) {
  const [isSaving, setIsSaving] = useState(false);
  const [hint, setHint] = useState<string | null>(null);

  const savePhoto = async () => {
    if (!canSharePhoto(fileName, mimeType)) {
      setHint("请长按上方图片，选择“存储到照片”。");
      return;
    }

    setIsSaving(true);
    setHint(null);
    try {
      await shareOriginalPhoto({
        url: api.photos.originalUrl(projectId, photoId),
        fileName,
        mimeType,
      });
    } catch (error) {
      if (error instanceof DOMException && error.name === "AbortError") return;
      setHint("原图保存失败，请重试；也可长按上方图片保存。");
    } finally {
      setIsSaving(false);
    }
  };

  return (
    <div className="flex max-w-56 flex-col items-end gap-1">
      <button
        type="button"
        disabled={isSaving}
        onClick={savePhoto}
        className="inline-flex h-11 items-center justify-center rounded-xl bg-mobileAccent px-4 text-sm font-semibold text-white active:bg-mobileAccentPressed disabled:opacity-60"
      >
        {isSaving ? "正在准备原图…" : "保存到相册"}
      </button>
      {hint && <p role="status" className="text-right text-xs leading-5 text-mobileMute">{hint}</p>}
    </div>
  );
}
