import { useEffect, useRef } from "react";

interface UseInfiniteScrollSentinelOptions {
  hasNextPage?: boolean;
  isFetchingNextPage: boolean;
  fetchNextPage: (options?: { cancelRefetch?: boolean }) => Promise<unknown>;
  rootMargin?: string;
  requireScrollDown?: boolean;
}

function getScrollParent(element: Element | null): Element | null {
  let el = element?.parentElement ?? null;
  while (el && el !== document.body) {
    const style = window.getComputedStyle(el);
    if (style.overflowY === "auto" || style.overflowY === "scroll") {
      return el;
    }
    el = el.parentElement;
  }
  return null;
}

/**
 * Infinite-scroll sentinel.
 *
 * The app shell scrolls inside a container (`<main class="overflow-y-auto">`),
 * not on the window, so the scroll listener and the IntersectionObserver root
 * must resolve the sentinel's nearest scrollable ancestor. Falls back to the
 * window when no inner scroll container exists.
 */
export function useInfiniteScrollSentinel<TElement extends Element>({
  hasNextPage,
  isFetchingNextPage,
  fetchNextPage,
  rootMargin = "200px",
  requireScrollDown = false,
}: UseInfiniteScrollSentinelOptions) {
  const sentinelRef = useRef<TElement>(null);
  const fetchLockRef = useRef(false);
  const hasScrolledDownRef = useRef(!requireScrollDown);

  useEffect(() => {
    if (!isFetchingNextPage) {
      fetchLockRef.current = false;
    }
  }, [isFetchingNextPage]);

  useEffect(() => {
    if (!sentinelRef.current || !hasNextPage) {
      return;
    }
    const sentinel = sentinelRef.current;
    const scrollParent = getScrollParent(sentinel);

    const readScrollPosition = () =>
      scrollParent ? scrollParent.scrollTop : window.scrollY;
    const lastScrollPosition = { value: readScrollPosition() };
    const onScroll = () => {
      if (!requireScrollDown) {
        return;
      }
      const currentScrollPosition = readScrollPosition();
      if (currentScrollPosition > lastScrollPosition.value) {
        hasScrolledDownRef.current = true;
      }
      lastScrollPosition.value = currentScrollPosition;
    };

    scrollParent?.addEventListener("scroll", onScroll, { passive: true });
    window.addEventListener("scroll", onScroll, { passive: true });

    const observer = new IntersectionObserver(
      (entries) => {
        if (
          !entries[0].isIntersecting ||
          isFetchingNextPage ||
          fetchLockRef.current ||
          (requireScrollDown && !hasScrolledDownRef.current)
        ) {
          return;
        }

        fetchLockRef.current = true;
        void fetchNextPage({ cancelRefetch: false }).finally(() => {
          fetchLockRef.current = false;
        });
      },
      { rootMargin, ...(scrollParent ? { root: scrollParent } : {}) },
    );

    observer.observe(sentinel);
    return () => {
      scrollParent?.removeEventListener("scroll", onScroll);
      window.removeEventListener("scroll", onScroll);
      observer.disconnect();
    };
  }, [fetchNextPage, hasNextPage, isFetchingNextPage, requireScrollDown, rootMargin]);

  return sentinelRef;
}
