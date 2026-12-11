import { cleanup, render } from "@testing-library/react";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import type { Photo } from "@/api";
import { PhotoViewer } from "./PhotoViewer";

const imageSrcs = vi.hoisted(() => [] as { src: string; decoding: string }[]);

class MockImage {
  src = "";
  decoding = "";
  onload: (() => void) | null = null;
  onerror: (() => void) | null = null;

  constructor() {
    imageSrcs.push(this);
  }
}

vi.mock("@/api", () => ({
  api: {
    projectPhotos: {
      previewUrl: (_projectId: number, photoId: number) => `/preview/${photoId}`,
      originalUrl: (_projectId: number, photoId: number) => `/original/${photoId}`,
    },
  },
}));

function photo(id: number): Photo {
  return {
    id,
    project_id: 1,
    file_name: `photo-${id}.jpg`,
    mime_type: "image/jpeg",
    width: 100,
    height: 100,
    file_size: 1000,
    status: "indexed",
    thumbnail_path: null,
    created_at: "2026-01-01T00:00:00Z",
    updated_at: "2026-01-01T00:00:00Z",
  } as Photo;
}

function renderViewer(photoId: number, hasPrev = true, hasNext = true) {
  return render(
    <PhotoViewer
      photo={photo(photoId)}
      index={1}
      total={3}
      prevPhoto={hasPrev ? photo(1) : null}
      nextPhoto={hasNext ? photo(3) : null}
      onClose={vi.fn()}
      onPrev={hasPrev ? vi.fn() : undefined}
      onNext={hasNext ? vi.fn() : undefined}
    />,
  );
}

beforeEach(() => {
  imageSrcs.length = 0;
  vi.stubGlobal("Image", MockImage);
});

afterEach(() => {
  cleanup();
  vi.unstubAllGlobals();
});

describe("PhotoViewer", () => {
  it("preloads only the adjacent photos", () => {
    renderViewer(2);

    expect(imageSrcs.map((image) => image.src)).toEqual(["/preview/1", "/preview/3"]);
    expect(imageSrcs.every((image) => image.decoding === "async")).toBe(true);
  });

  it("does not preload when an adjacent photo is unavailable", () => {
    renderViewer(2, false, false);

    expect(imageSrcs).toHaveLength(0);
  });
});
