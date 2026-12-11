import { useState } from "react";
import { Check, Loader2, X } from "lucide-react";
import { Button } from "./Button";

interface SaveBarProps {
  onSave: () => Promise<unknown> | void;
  onDiscard?: () => void;
  saveLabel?: string;
  discardLabel?: string;
  successMessage?: string;
  disabled?: boolean;
}

export function SaveBar({
  onSave,
  onDiscard,
  saveLabel = "保存",
  discardLabel = "放弃更改",
  successMessage,
  disabled = false,
}: SaveBarProps) {
  const [saving, setSaving] = useState(false);
  const [message, setMessage] = useState<{ tone: "success" | "error"; text: string } | null>(null);

  const handleSave = async () => {
    if (saving || disabled) return;
    setSaving(true);
    setMessage(null);
    try {
      await onSave();
      setMessage(successMessage ? { tone: "success", text: successMessage } : null);
    } catch (error) {
      setMessage({ tone: "error", text: error instanceof Error ? error.message : "保存失败" });
    } finally {
      setSaving(false);
    }
  };

  return (
    <div className="flex flex-wrap items-center justify-between gap-3 border-t border-hairline pt-3">
      <div aria-live="polite">
        {message?.tone === "success" && (
          <p role="status" className="flex items-center gap-1.5 text-caption-sm font-medium text-success">
            <Check className="h-3.5 w-3.5" aria-hidden="true" />
            {message.text}
          </p>
        )}
        {message?.tone === "error" && (
          <p role="alert" className="flex items-center gap-1.5 text-caption-sm font-medium text-danger">
            <X className="h-3.5 w-3.5" aria-hidden="true" />
            {message.text}
          </p>
        )}
      </div>
      <div className="ml-auto flex items-center gap-2">
        {onDiscard && (
          <Button type="button" variant="ghost" size="sm" onClick={onDiscard} disabled={saving}>
            {discardLabel}
          </Button>
        )}
        <Button type="button" variant="primary" size="sm" onClick={handleSave} loading={saving} disabled={disabled}>
          {saving ? "正在保存" : saveLabel}
        </Button>
      </div>
    </div>
  );
}
