interface PhotoShareNavigator {
  canShare?: (data: ShareData) => boolean;
  share?: (data: ShareData) => Promise<void>;
}

interface OriginalPhoto {
  url: string;
  fileName: string;
  mimeType: string | null;
}

export function canSharePhoto(
  fileName: string,
  mimeType: string | null,
  nav: PhotoShareNavigator = navigator,
): boolean {
  if (typeof nav.share !== "function" || typeof nav.canShare !== "function") {
    return false;
  }
  const file = new File([new Uint8Array(1)], fileName, {
    type: mimeType || "application/octet-stream",
  });
  return nav.canShare({ files: [file] });
}

export async function shareOriginalPhoto(
  { url, fileName, mimeType }: OriginalPhoto,
  fetchPhoto: typeof fetch = fetch,
  nav: PhotoShareNavigator = navigator,
): Promise<void> {
  if (typeof nav.share !== "function") {
    throw new Error("File sharing is unavailable");
  }

  const response = await fetchPhoto(url, { credentials: "same-origin" });
  if (!response.ok) {
    throw new Error(`Photo download failed: ${response.status}`);
  }

  const blob = await response.blob();
  const file = new File([blob], fileName, {
    type: mimeType || blob.type || "application/octet-stream",
  });
  await nav.share({ files: [file], title: fileName });
}
