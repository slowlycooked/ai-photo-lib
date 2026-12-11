import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { render, screen, waitFor } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { MemoryRouter, Route, Routes } from "react-router-dom";
import { beforeEach, describe, expect, it, vi } from "vitest";

import type { PersonBatchActionResponse, PersonBatchMoveResponse, PersonListResponse, PersonReviewListResponse } from "@/api";
import { PeopleReviewPage } from "@/pages/PeopleReviewPage";

const peopleMock = vi.fn();
const reviewPendingMock = vi.fn();
const batchConfirmReviewMock = vi.fn();
const batchRejectReviewMock = vi.fn();
const batchMoveReviewMock = vi.fn();
const useProjectContextMock = vi.fn();

vi.mock("@/api", async () => {
  const actual = await vi.importActual<typeof import("@/api")>("@/api");
  return {
    ...actual,
    api: {
      ...actual.api,
      projectPeople: {
        ...actual.api.projectPeople,
        list: (...args: unknown[]) => peopleMock(...args),
        reviewPending: (...args: unknown[]) => reviewPendingMock(...args),
        batchConfirmReview: (...args: unknown[]) => batchConfirmReviewMock(...args),
        batchRejectReview: (...args: unknown[]) => batchRejectReviewMock(...args),
        batchMoveReview: (...args: unknown[]) => batchMoveReviewMock(...args),
      },
    },
  };
});

vi.mock("@/contexts/ProjectContext", () => ({
  useProjectContext: () => useProjectContextMock(),
}));

const peopleResponse: PersonListResponse = {
  total: 3,
  items: [
    {
      id: 101,
      project_id: 1,
      display_name: "爸爸",
      normalized_name: "爸爸",
      is_named: true,
      representative_face_detection_id: 301,
      sample_count: 2,
      confirmed_sample_count: 1,
      auto_assigned_count: 0,
      review_pending_count: 2,
      created_by: "user",
      created_at: "2026-05-26T00:00:00Z",
      updated_at: "2026-05-26T00:00:00Z",
    },
    {
      id: 102,
      project_id: 1,
      display_name: "妈妈",
      normalized_name: "妈妈",
      is_named: true,
      representative_face_detection_id: 302,
      sample_count: 1,
      confirmed_sample_count: 1,
      auto_assigned_count: 0,
      review_pending_count: 0,
      created_by: "user",
      created_at: "2026-05-26T00:00:00Z",
      updated_at: "2026-05-26T00:00:00Z",
    },
    {
      id: 103,
      project_id: 1,
      display_name: "人物 3",
      normalized_name: "人物 3",
      is_named: false,
      representative_face_detection_id: null,
      sample_count: 0,
      confirmed_sample_count: 0,
      auto_assigned_count: 0,
      review_pending_count: 1,
      created_by: "system",
      created_at: "2026-05-26T00:00:00Z",
      updated_at: "2026-05-26T00:00:00Z",
    },
  ],
};

function buildReviewResponse(page: number): PersonReviewListResponse {
  if (page === 2) {
    return {
      total: 41,
      items: [
        {
          id: 903,
          project_id: 1,
          person_id: 103,
          face_detection_id: 503,
          assignment_status: "review_pending",
          assignment_source: "similarity_match",
          confidence: 0.72,
          similarity_score: 0.7,
          is_positive_sample: false,
          is_training_candidate: true,
          created_at: "2026-05-26T00:00:00Z",
          updated_at: "2026-05-26T00:00:00Z",
          face_detection: {
            id: 503,
            project_id: 1,
            photo_id: 13,
            bbox_x: 10,
            bbox_y: 10,
            bbox_w: 20,
            bbox_h: 20,
            detection_confidence: 0.9,
            face_quality_score: 0.8,
            face_crop_path: "/tmp/face-503.jpg",
            face_crop_hash: "hash-503",
            status: "embedded",
            error_message: null,
            detected_at: null,
            created_at: "2026-05-26T00:00:00Z",
            updated_at: "2026-05-26T00:00:00Z",
          },
        },
      ],
    };
  }

  return {
    total: 41,
    items: [
      {
        id: 901,
        project_id: 1,
        person_id: 101,
        face_detection_id: 501,
        assignment_status: "review_pending",
        assignment_source: "similarity_match",
        confidence: 0.74,
        similarity_score: 0.71,
        is_positive_sample: false,
        is_training_candidate: true,
        created_at: "2026-05-26T00:00:00Z",
        updated_at: "2026-05-26T00:00:00Z",
        face_detection: {
          id: 501,
          project_id: 1,
          photo_id: 11,
          bbox_x: 10,
          bbox_y: 10,
          bbox_w: 20,
          bbox_h: 20,
          detection_confidence: 0.9,
          face_quality_score: 0.8,
          face_crop_path: "/tmp/face-501.jpg",
          face_crop_hash: "hash-501",
          status: "embedded",
          error_message: null,
          detected_at: null,
          created_at: "2026-05-26T00:00:00Z",
          updated_at: "2026-05-26T00:00:00Z",
        },
      },
      {
        id: 902,
        project_id: 1,
        person_id: 101,
        face_detection_id: 502,
        assignment_status: "review_pending",
        assignment_source: "similarity_match",
        confidence: 0.75,
        similarity_score: 0.72,
        is_positive_sample: false,
        is_training_candidate: true,
        created_at: "2026-05-26T00:00:00Z",
        updated_at: "2026-05-26T00:00:00Z",
        face_detection: {
          id: 502,
          project_id: 1,
          photo_id: 12,
          bbox_x: 10,
          bbox_y: 10,
          bbox_w: 20,
          bbox_h: 20,
          detection_confidence: 0.9,
          face_quality_score: 0.8,
          face_crop_path: "/tmp/face-502.jpg",
          face_crop_hash: "hash-502",
          status: "embedded",
          error_message: null,
          detected_at: null,
          created_at: "2026-05-26T00:00:00Z",
          updated_at: "2026-05-26T00:00:00Z",
        },
      },
    ],
  };
}

function renderPage(initialEntry = "/projects/1/people/review") {
  const client = new QueryClient({
    defaultOptions: {
      queries: { retry: false },
      mutations: { retry: false },
    },
  });

  return render(
    <QueryClientProvider client={client}>
      <MemoryRouter initialEntries={[initialEntry]}>
        <Routes>
          <Route path="/photos" element={<div>Photos Landing</div>} />
          <Route path="/projects/:projectId/people/review" element={<PeopleReviewPage />} />
        </Routes>
      </MemoryRouter>
    </QueryClientProvider>,
  );
}

describe("PeopleReviewPage", () => {
  beforeEach(() => {
    if (typeof window.localStorage?.removeItem === "function") {
      window.localStorage.removeItem("people-manual-archive-v1:1");
    }

    peopleMock.mockReset();
    reviewPendingMock.mockReset();
    batchConfirmReviewMock.mockReset();
    batchRejectReviewMock.mockReset();
    batchMoveReviewMock.mockReset();
    useProjectContextMock.mockReset();

    useProjectContextMock.mockReturnValue({
      projects: [{ id: 1, name: "Project A", is_default: true }],
      isLoading: false,
      currentProjectId: 1,
      currentProject: { id: 1, name: "Project A", is_default: true },
      setCurrentProjectId: vi.fn(),
    });

    peopleMock.mockResolvedValue(peopleResponse);
    reviewPendingMock.mockImplementation((projectId: number, personId: number | null, limit: number, offset: number) => {
      const page = offset >= 40 ? 2 : 1;
      return Promise.resolve(buildReviewResponse(page));
    });

    const batchActionResponse: PersonBatchActionResponse = {
      updated: 2,
      person: peopleResponse.items[0],
      feedback_effects: {
        prototype_rebuilt: true,
        rebuilt_person_ids: [101],
        unknown_rematch_requested: true,
        unknown_rematch_scope: "person",
        unknown_rematch_person_id: 101,
        unknown_rematch_task_id: 77,
        unknown_rematch_task_created: true,
      },
      request_id: "req-1",
      operator: "web_review_page",
      attempts: 1,
    };
    const batchMoveResponse: PersonBatchMoveResponse = {
      updated: 2,
      source_person: peopleResponse.items[0],
      target_person: peopleResponse.items[1],
      feedback_effects: {
        prototype_rebuilt: true,
        rebuilt_person_ids: [101, 102],
        unknown_rematch_requested: true,
        unknown_rematch_scope: "person",
        unknown_rematch_person_id: 102,
        unknown_rematch_task_id: 88,
        unknown_rematch_task_created: false,
      },
      request_id: "req-2",
      operator: "web_review_page",
      attempts: 1,
    };

    batchConfirmReviewMock.mockResolvedValue(batchActionResponse);
    batchRejectReviewMock.mockResolvedValue(batchActionResponse);
    batchMoveReviewMock.mockResolvedValue(batchMoveResponse);
  });

  it("renders grouped review-pending faces by person", async () => {
    renderPage();

    expect((await screen.findAllByRole("heading", { name: "爸爸" })).length).toBeGreaterThan(0);
    expect(screen.getByText(/当前页待确认 2 张/)).toBeInTheDocument();
    expect(screen.getByTitle("face #501")).toBeInTheDocument();
    expect(screen.getByTitle("face #502")).toBeInTheDocument();
    expect(screen.getByRole("button", { name: "归档人物" })).toBeInTheDocument();
    expect(screen.getByRole("button", { name: "删除人物" })).toBeInTheDocument();
  });

  it("opens the original photo lightbox from a face card", async () => {
    const user = userEvent.setup();
    renderPage();

    await screen.findAllByRole("heading", { name: "爸爸" });
    await user.click(screen.getByRole("button", { name: "查看 face 501 的原始照片" }));

    const dialog = await screen.findByRole("dialog", { name: "查看人脸原图" });
    expect(dialog).toBeInTheDocument();
    expect(screen.getByText("face #501 · photo #11")).toBeInTheDocument();
    expect(
      screen.getByRole("link", { name: "在新标签页打开 face 501 的原始照片" }),
    ).toHaveAttribute("href", "/api/projects/1/photos/11/original");

    await user.click(screen.getByRole("button", { name: "关闭预览" }));
    expect(screen.queryByRole("dialog", { name: "查看人脸原图" })).not.toBeInTheDocument();
  });

  it("filters review-pending faces to a person from the query string", async () => {
    renderPage("/projects/1/people/review?person_id=101");

    expect((await screen.findAllByRole("heading", { name: "爸爸" })).length).toBeGreaterThan(0);
    expect(screen.getByText(/只看 爸爸/)).toBeInTheDocument();
    expect(screen.getByRole("link", { name: "返回当前人物" })).toHaveAttribute(
      "href",
      "/projects/1/people?person_id=101",
    );
    expect(screen.getByRole("link", { name: "查看全部待确认" })).toHaveAttribute(
      "href",
      "/projects/1/people/review",
    );
    expect(reviewPendingMock).toHaveBeenCalledWith(1, 101, 500, 0, expect.any(AbortSignal), {
      min_quality: undefined,
      max_quality: undefined,
      min_similarity: undefined,
    });
  });

  it("does not display review-pending faces for archived people", async () => {
    window.localStorage.setItem("people-manual-archive-v1:1", JSON.stringify([101]));
    renderPage();

    expect(await screen.findByText("当前没有待确认人脸")).toBeInTheDocument();
    expect(screen.queryByRole("heading", { name: "爸爸" })).not.toBeInTheDocument();
    expect(screen.queryByTitle("face #501")).not.toBeInTheDocument();
    expect(screen.queryByTitle("face #502")).not.toBeInTheDocument();
    expect(screen.queryByText("已归档（不再管理）")).not.toBeInTheDocument();
  });

  it("moves to the next page and requests the next offset", async () => {
    const user = userEvent.setup();
    renderPage();

    await screen.findByText("第 1 / 2 页");
    await user.click(screen.getByRole("button", { name: "下一页" }));

    await waitFor(() => {
      expect(screen.getByText("第 2 / 2 页")).toBeInTheDocument();
    });
    expect((await screen.findAllByTitle("人物 #103")).length).toBeGreaterThan(0);
    expect(screen.getByRole("button", { name: "批量确认" })).toBeInTheDocument();
    expect(reviewPendingMock).toHaveBeenLastCalledWith(1, null, 40, 40, expect.any(AbortSignal), {
      min_quality: undefined,
      max_quality: undefined,
      min_similarity: undefined,
    });
  });

  it("triggers batch confirm for the grouped faces", async () => {
    const user = userEvent.setup();
    renderPage();

    await screen.findAllByRole("heading", { name: "爸爸" });
    await user.click(screen.getByRole("button", { name: "批量确认" }));

    await waitFor(() => {
      expect(batchConfirmReviewMock).toHaveBeenCalledWith(
        1,
        101,
        expect.objectContaining({
          face_detection_ids: [501, 502],
          operator: "web_review_page",
          max_retries: 3,
        }),
      );
    });
    expect(await screen.findByText(/批量确认成功：updated=2 attempts=1/)).toBeInTheDocument();
    expect(screen.getByText(/prototype=rebuild\(person=101\)/)).toBeInTheDocument();
    expect(screen.getByText(/rematch=person\/queued\(task=77\)/)).toBeInTheDocument();
  });

  it("rejects only selected review-pending faces", async () => {
    const user = userEvent.setup();
    renderPage();

    await screen.findAllByRole("heading", { name: "爸爸" });
    await user.click(screen.getByRole("button", { name: "选择人脸 2" }));
    await user.click(screen.getByRole("button", { name: "排除已选 (1)" }));

    await waitFor(() => {
      expect(batchRejectReviewMock).toHaveBeenCalledWith(
        1,
        101,
        expect.objectContaining({
          face_detection_ids: [502],
          operator: "web_review_page",
          max_retries: 3,
        }),
      );
    });
  });

  it("triggers batch move with the selected target person", async () => {
    const user = userEvent.setup();
    renderPage();

    await screen.findAllByRole("heading", { name: "爸爸" });
    await user.click(screen.getByRole("button", { name: "移动到..." }));
    await user.selectOptions(screen.getByRole("combobox", { name: "移动目标人物" }), "102");
    await user.click(screen.getByRole("button", { name: "批量移动" }));

    await waitFor(() => {
      expect(batchMoveReviewMock).toHaveBeenCalledWith(
        1,
        101,
        expect.objectContaining({
          face_detection_ids: [501, 502],
          target_person_id: 102,
          operator: "web_review_page",
          max_retries: 3,
        }),
      );
    });
    expect(await screen.findByText(/批量移动成功：updated=2 attempts=1/)).toBeInTheDocument();
    expect(screen.getByText(/prototype=rebuild\(person=101,102\)/)).toBeInTheDocument();
    expect(screen.getByText(/rematch=person\/reused\(task=88\)/)).toBeInTheDocument();
  });

  it("redirects invalid project routes back to /photos", async () => {
    renderPage("/projects/not-a-number/people/review");

    expect(await screen.findByText("Photos Landing")).toBeInTheDocument();
  });
});
