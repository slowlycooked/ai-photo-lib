import { useEffect, useMemo, useRef, useState, type CSSProperties } from "react";
import type { TagField } from "@/api/types";
import {
  CLOUD_FONT_FAMILY,
  cloudHeightForWidth,
  createCanvasMeasurer,
  estimateTextWidth,
  layoutCloud,
  type CloudBox,
  type CloudItem,
  type CloudWord,
} from "./cloudLayout";

interface TagCloudProps {
  items: CloudItem[];
  onTagClick: (category: TagField, tag: string) => void;
  /** Fixed box; when omitted the cloud measures its container. */
  box?: CloudBox;
  className?: string;
}

// Hover colour reveals the category, matching the chip colours used in the
// category sections below. Text itself stays in ink shades (see tierFor).
const CATEGORY_HOVER_CLASS: Record<TagField, string> = {
  scene_tags: "hover:text-accent",
  object_tags: "hover:text-success",
  activity_tags: "hover:text-purple-300",
  quality_tags: "hover:text-warning",
  search_keywords: "hover:text-accent",
  location_clues: "hover:text-accent",
};

const CATEGORY_LABEL: Record<TagField, string> = {
  scene_tags: "场景",
  object_tags: "物体",
  activity_tags: "活动",
  quality_tags: "质量",
  search_keywords: "关键词",
  location_clues: "地点",
};

/** Ink shade by weight: leaders in near-black, long tail in muted grey. */
function tierFor(weight: number): string {
  if (weight >= 0.55) return "text-ink";
  if (weight >= 0.25) return "text-body";
  return "text-mute";
}

function measurerFor() {
  return createCanvasMeasurer() ?? estimateTextWidth;
}

export function TagCloud({ items, onTagClick, box, className }: TagCloudProps) {
  const containerRef = useRef<HTMLDivElement>(null);
  const [measuredBox, setMeasuredBox] = useState<CloudBox | null>(box ?? null);
  const measurer = useMemo(measurerFor, []);

  useEffect(() => {
    if (box) {
      setMeasuredBox(box);
      return;
    }
    const element = containerRef.current;
    if (!element) return;

    const update = () => {
      const width = Math.floor(element.clientWidth);
      if (width > 0) setMeasuredBox({ width, height: cloudHeightForWidth(width) });
    };
    update();

    if (typeof ResizeObserver === "undefined") {
      window.addEventListener("resize", update);
      return () => window.removeEventListener("resize", update);
    }
    const observer = new ResizeObserver(update);
    observer.observe(element);
    return () => observer.disconnect();
  }, [box]);

  const words = useMemo(
    () => (measuredBox ? layoutCloud(items, measuredBox, measurer) : []),
    [items, measuredBox, measurer],
  );

  if (items.length === 0) return null;

  return (
    <div
      ref={containerRef}
      role="group"
      aria-label="热门标签"
      className={`relative w-full overflow-hidden ${className ?? ""}`}
      style={{ height: measuredBox?.height ?? 0 }}
    >
      {words.map((word) => (
        <CloudWordButton
          key={`${word.category}:${word.tag}`}
          word={word}
          onClick={() => onTagClick(word.category, word.tag)}
        />
      ))}
    </div>
  );
}

function CloudWordButton({
  word,
  onClick,
}: {
  word: CloudWord;
  onClick: () => void;
}) {
  const style: CSSProperties = {
    left: word.x,
    top: word.y,
    fontSize: word.fontSize,
    lineHeight: 1.2,
  };
  const label = `${word.tag}，${CATEGORY_LABEL[word.category]}标签，${word.count} 张照片`;
  return (
    <button
      type="button"
      onClick={onClick}
      title={label}
      aria-label={label}
      className={[
        "absolute -translate-x-1/2 -translate-y-1/2 whitespace-nowrap font-semibold cursor-pointer",
        "transition-colors duration-150 hover:underline hover:decoration-2 hover:underline-offset-4 focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-focus-outer rounded-sm",
        tierFor(word.weight),
        CATEGORY_HOVER_CLASS[word.category],
      ].join(" ")}
      style={style}
    >
      {word.tag}
    </button>
  );
}
