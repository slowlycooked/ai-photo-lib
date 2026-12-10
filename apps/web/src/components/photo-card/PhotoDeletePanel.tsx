import type { UseMutationResult } from "@tanstack/react-query";
import { ChevronDown, MoreHorizontal, Trash2 } from "lucide-react";
import type { PhotoDeleteResponse } from "@/api/types";

interface PhotoDeletePanelProps {
  deleteMessage: string | null;
  deletePhotoMutation: UseMutationResult<PhotoDeleteResponse, Error, boolean>;
  onDeleteRecord: (queueOriginal: boolean) => void;
}

export function PhotoDeletePanel({
  deleteMessage,
  deletePhotoMutation,
  onDeleteRecord,
}: PhotoDeletePanelProps) {
  const busy = deletePhotoMutation.isPending;

  return (
    <details className="group rounded-md border border-hairline bg-canvas">
      <summary className="flex cursor-pointer list-none items-center gap-1.5 px-3 py-2 text-caption-md font-medium text-mute hover:text-ink [&::-webkit-details-marker]:hidden">
        <MoreHorizontal className="h-4 w-4" strokeWidth={1.5} aria-hidden="true" />
        更多操作
        <ChevronDown
          className="ml-auto h-3.5 w-3.5 transition-transform group-open:rotate-180"
          aria-hidden="true"
        />
      </summary>
      <div className="space-y-2 border-t border-hairline px-3 py-3">
        <button
          type="button"
          onClick={() => onDeleteRecord(false)}
          disabled={busy}
          className="inline-flex w-full items-center gap-1.5 rounded-md border border-hairline px-3 py-1.5 text-body-sm text-ink hover:bg-surface-card disabled:opacity-60"
        >
          <Trash2 className="w-3.5 h-3.5" aria-hidden="true" />
          移除库记录
        </button>
        <button
          type="button"
          onClick={() => onDeleteRecord(true)}
          disabled={busy}
          className="inline-flex w-full items-center gap-1.5 rounded-md border border-danger/40 px-3 py-1.5 text-body-sm text-danger hover:bg-danger/10 disabled:opacity-60"
        >
          <Trash2 className="w-3.5 h-3.5" aria-hidden="true" />
          移除并提交 NAS 垃圾箱清单
        </button>
        <p className="text-caption-sm text-mute">
          两种操作都会删除库记录和缩略图；原图只会写入 NAS 清单，应用不会直接删除。
        </p>
        {deleteMessage && <p className="text-caption-sm text-mute">{deleteMessage}</p>}
      </div>
    </details>
  );
}
