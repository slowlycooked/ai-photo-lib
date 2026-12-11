export type GalleryMode = "large" | "compact";
export type GalleryRowHeight = 220 | 240 | 280;

export interface GalleryPreferences {
  mode: GalleryMode;
  rowHeight: GalleryRowHeight;
  immersive: boolean;
}

export const DEFAULT_GALLERY_PREFERENCES: GalleryPreferences = {
  mode: "large",
  rowHeight: 240,
  immersive: false,
};

const ROW_HEIGHTS: GalleryRowHeight[] = [220, 240, 280];

function storageKey(projectId: number | null) {
  return `ai-photo-lib:gallery:${projectId ?? "none"}`;
}

export function loadGalleryPreferences(projectId: number | null): GalleryPreferences {
  try {
    const raw = window.localStorage.getItem(storageKey(projectId));
    if (!raw) return { ...DEFAULT_GALLERY_PREFERENCES };
    const parsed = JSON.parse(raw) as Partial<GalleryPreferences> | null;
    const mode = parsed?.mode === "compact" ? "compact" : "large";
    const rowHeight = ROW_HEIGHTS.includes(parsed?.rowHeight as GalleryRowHeight)
      ? (parsed?.rowHeight as GalleryRowHeight)
      : DEFAULT_GALLERY_PREFERENCES.rowHeight;
    return { mode, rowHeight, immersive: parsed?.immersive === true };
  } catch {
    return { ...DEFAULT_GALLERY_PREFERENCES };
  }
}

export function saveGalleryPreferences(
  projectId: number | null,
  preferences: GalleryPreferences,
): void {
  try {
    window.localStorage.setItem(storageKey(projectId), JSON.stringify(preferences));
  } catch {
    // localStorage 不可用时仅本次会话生效
  }
}
