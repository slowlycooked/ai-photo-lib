import { act, renderHook, waitFor } from "@testing-library/react";
import { describe, expect, it, vi } from "vitest";
import { createQueryClientWrapper } from "@/test/queryClient";

const reviewPendingMock = vi.fn();
const peopleListMock = vi.fn();

vi.mock("react-router-dom", () => ({
  useParams: () => ({ projectId: "3" }),
  useSearchParams: () => [new URLSearchParams(), vi.fn()],
}));

vi.mock("@/contexts/ProjectContext", () => ({
  useProjectContext: () => ({ currentProject: { id: 3, name: "Test" } }),
}));

vi.mock("@/api", () => ({
  api: {
    projectPeople: {
      list: (...args: unknown[]) => peopleListMock(...args),
      reviewPending: (...args: unknown[]) => reviewPendingMock(...args),
    },
  },
}));

import { usePeopleReviewPage } from "./usePeopleReviewPage";

describe("usePeopleReviewPage", () => {
  it("sends workbench quality and similarity filters", async () => {
    peopleListMock.mockResolvedValue({ total: 0, items: [] });
    reviewPendingMock.mockResolvedValue({ total: 0, items: [] });

    const { wrapper } = createQueryClientWrapper();
    const { result } = renderHook(() => usePeopleReviewPage(), { wrapper });

    await waitFor(() => {
      expect(reviewPendingMock).toHaveBeenCalledWith(3, null, 40, 0, expect.any(AbortSignal), {
        min_quality: undefined,
        max_quality: undefined,
        min_similarity: undefined,
      });
    });
    expect(reviewPendingMock).toHaveBeenCalledTimes(1);

    act(() => {
      result.current.setMinQuality(0.6);
      result.current.setMinSimilarity(0.75);
    });

    await waitFor(() => {
      expect(reviewPendingMock).toHaveBeenLastCalledWith(3, null, 40, 0, expect.any(AbortSignal), {
        min_quality: 0.6,
        max_quality: undefined,
        min_similarity: 0.75,
      });
    });
    expect(reviewPendingMock).toHaveBeenCalledTimes(2);
  });
});
