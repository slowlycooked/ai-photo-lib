import { useEffect, useRef, useState } from "react";
import { Check, Copy } from "lucide-react";
import { copyText } from "@/lib/clipboard";

interface CopyButtonProps {
  /** Accessible name, e.g. "复制图片理解的模型 ID". */
  label: string;
  text: string;
  /** Text shown right after a successful copy. */
  copiedText?: string;
  className?: string;
}

/**
 * Small copy control that reports its result inline, so keyboard and screen
 * reader users learn that the value is on the clipboard.
 */
export function CopyButton({ label, text, copiedText = "已复制", className }: CopyButtonProps) {
  const [status, setStatus] = useState<"idle" | "copied" | "failed">("idle");
  const timerRef = useRef<number | null>(null);

  useEffect(() => {
    return () => {
      if (timerRef.current != null) {
        window.clearTimeout(timerRef.current);
      }
    };
  }, []);

  async function handleCopy() {
    const copied = await copyText(text);
    setStatus(copied ? "copied" : "failed");
    if (timerRef.current != null) {
      window.clearTimeout(timerRef.current);
    }
    timerRef.current = window.setTimeout(() => setStatus("idle"), 1600);
  }

  const Icon = status === "copied" ? Check : Copy;

  return (
    <button
      type="button"
      onClick={handleCopy}
      aria-label={label}
      className={[
        "inline-flex h-7 shrink-0 cursor-pointer items-center gap-1 rounded-sm border border-hairline px-2",
        "text-caption-md text-mute transition-colors hover:bg-secondary-bg hover:text-ink",
        "focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-focus-outer",
        status === "failed" ? "text-danger" : "",
        className ?? "",
      ]
        .filter(Boolean)
        .join(" ")}
    >
      <Icon className="h-3.5 w-3.5" aria-hidden="true" />
      <span aria-live="polite">
        {status === "copied" ? copiedText : status === "failed" ? "复制失败" : "复制"}
      </span>
    </button>
  );
}
