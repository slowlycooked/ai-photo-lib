import { fireEvent, render } from "@testing-library/react";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import { getLatestObserverCallback, intersectingEntry, stubIntersectionObserver } from "@/test/intersectionObserver";

import { useInfiniteScrollSentinel } from "./useInfiniteScrollSentinel";

interface HarnessProps {
  fetchNextPage: () => Promise<unknown>;
  requireScrollDown?: boolean;
  scrollable?: boolean;
}

function Harness({ fetchNextPage, requireScrollDown = false, scrollable = true }: HarnessProps) {
  const sentinelRef = useInfiniteScrollSentinel<HTMLDivElement>({
    hasNextPage: true,
    isFetchingNextPage: false,
    fetchNextPage,
    requireScrollDown,
  });
  return (
    <div
      data-testid="scroller"
      style={scrollable ? { overflowY: "auto", height: "100px" } : undefined}
    >
      <div style={{ height: "2000px" }} />
      <div ref={sentinelRef} data-testid="sentinel" />
    </div>
  );
}

function triggerIntersection() {
  const callback = getLatestObserverCallback();
  expect(callback).not.toBeNull();
  callback!([intersectingEntry()], {} as IntersectionObserver);
}

describe("useInfiniteScrollSentinel", () => {
  beforeEach(() => {
    stubIntersectionObserver();
  });

  afterEach(() => {
    vi.unstubAllGlobals();
  });

  it("fetches the next page after the user scrolls down inside an inner scroll container", () => {
    const fetchNextPage = vi.fn(() => Promise.resolve());
    render(<Harness fetchNextPage={fetchNextPage} requireScrollDown />);

    // Sentinel visible but user has not scrolled yet: gate stays closed.
    triggerIntersection();
    expect(fetchNextPage).not.toHaveBeenCalled();

    // Scroll down inside the app-shell style overflow container, not the window.
    const scroller = document.querySelector('[data-testid="scroller"]') as HTMLElement;
    scroller.scrollTop = 120;
    fireEvent.scroll(scroller);

    triggerIntersection();
    expect(fetchNextPage).toHaveBeenCalledTimes(1);
  });

  it("does not fetch before any downward scroll when requireScrollDown is set", () => {
    const fetchNextPage = vi.fn(() => Promise.resolve());
    render(<Harness fetchNextPage={fetchNextPage} requireScrollDown />);

    triggerIntersection();
    triggerIntersection();

    expect(fetchNextPage).not.toHaveBeenCalled();
  });

  it("keeps the window fallback when no inner scroll container exists", () => {
    const fetchNextPage = vi.fn(() => Promise.resolve());
    render(<Harness fetchNextPage={fetchNextPage} scrollable={false} />);

    triggerIntersection();
    expect(fetchNextPage).toHaveBeenCalledTimes(1);
  });

  it("fetches immediately without the requireScrollDown gate", () => {
    const fetchNextPage = vi.fn(() => Promise.resolve());
    render(<Harness fetchNextPage={fetchNextPage} />);

    triggerIntersection();
    expect(fetchNextPage).toHaveBeenCalledTimes(1);
  });
});
