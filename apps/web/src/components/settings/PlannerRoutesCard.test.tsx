import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { render, screen, waitFor } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { beforeEach, describe, expect, it, vi } from "vitest";

import { PlannerRoutesCard } from "./PlannerRoutesCard";

const listMock = vi.fn();
const switchMock = vi.fn();
const compareMock = vi.fn();

vi.mock("@/api", () => ({
  api: {
    plannerRoutes: {
      list: (...args: unknown[]) => listMock(...args),
      switchActive: (...args: unknown[]) => switchMock(...args),
      compare: (...args: unknown[]) => compareMock(...args),
    },
  },
}));

vi.mock("@/hooks/useProjects", () => ({
  useProjects: () => ({
    data: { items: [{ id: 4, name: "Martin" }, { id: 3, name: "Chang" }] },
  }),
}));

vi.mock("@/contexts/ProjectContext", () => ({
  useProjectContext: () => ({ currentProjectId: 4 }),
}));

function route(
  id: number,
  name: string,
  model: string,
  overrides: Record<string, unknown> = {},
) {
  return {
    profile: {
      id,
      name,
      capability: "query_planner",
      provider: "llama-server",
      endpoint_url: `http://127.0.0.1:${18080 + id}/v1`,
      has_api_key: false,
      model_name: model,
      model_params_json: null,
      timeout_seconds: 20,
      enabled: true,
      visible_to_projects: true,
      is_default: false,
      created_at: "2026-12-09T00:00:00Z",
      updated_at: "2026-12-09T00:00:00Z",
    },
    is_active: false,
    prompt_preset: "full",
    reachable: true,
    model_listed: true,
    probe_latency_ms: 11,
    probe_detail: "",
    ...overrides,
  };
}

const ROUTE_8B = route(3, "本地 Qwen3-8B", "Qwen3-8B-Query-Planner", { is_active: true });
const ROUTE_27B = route(4, "本地 Qwen3.8-27B", "Qwen3.8-27B-Query-Planner", {
  prompt_preset: "compact",
});

function renderCard() {
  const client = new QueryClient({
    defaultOptions: { queries: { retry: false }, mutations: { retry: false } },
  });
  return render(
    <QueryClientProvider client={client}>
      <PlannerRoutesCard />
    </QueryClientProvider>,
  );
}

describe("PlannerRoutesCard", () => {
  beforeEach(() => {
    listMock.mockReset();
    switchMock.mockReset();
    compareMock.mockReset();
  });

  it("marks the active route and shows each route's health", async () => {
    listMock.mockResolvedValue({
      active_profile_id: 3,
      routes: [
        ROUTE_8B,
        {
          ...ROUTE_27B,
          reachable: false,
          model_listed: null,
          probe_latency_ms: null,
          probe_detail: "无法连接（ConnectError）",
        },
      ],
    });

    renderCard();

    const active = await screen.findByRole("radio", { name: "切换到 本地 Qwen3-8B" });
    expect(active).toBeChecked();
    expect(screen.getByRole("radio", { name: "切换到 本地 Qwen3.8-27B" })).not.toBeChecked();
    expect(screen.getAllByText("当前路由")).toHaveLength(1);
    expect(screen.getByText("在线 · 11 ms")).toBeInTheDocument();
    expect(screen.getByText("离线")).toBeInTheDocument();
    expect(screen.getByText(/精简提示词/)).toBeInTheDocument();
    expect(screen.getByText("无法连接（ConnectError）")).toBeInTheDocument();
  });

  it("switches the route when another route is selected", async () => {
    const user = userEvent.setup();
    listMock.mockResolvedValue({ active_profile_id: 3, routes: [ROUTE_8B, ROUTE_27B] });
    switchMock.mockResolvedValue({
      active_profile_id: 4,
      routes: [{ ...ROUTE_8B, is_active: false }, { ...ROUTE_27B, is_active: true }],
    });
    renderCard();

    await user.click(await screen.findByRole("radio", { name: "切换到 本地 Qwen3.8-27B" }));

    await waitFor(() => expect(switchMock).toHaveBeenCalledWith(4));
    expect(await screen.findByText("已切换到「本地 Qwen3.8-27B」，新的搜索立即生效")).toBeInTheDocument();
    expect(screen.getByRole("radio", { name: "切换到 本地 Qwen3.8-27B" })).toBeChecked();
  });

  it("reports a rejected switch", async () => {
    const user = userEvent.setup();
    listMock.mockResolvedValue({ active_profile_id: 3, routes: [ROUTE_8B, ROUTE_27B] });
    switchMock.mockRejectedValue(new Error("该路由已停用，请先启用再切换"));
    renderCard();

    await user.click(await screen.findByRole("radio", { name: "切换到 本地 Qwen3.8-27B" }));

    expect(
      await screen.findByText("切换失败：该路由已停用，请先启用再切换"),
    ).toBeInTheDocument();
  });

  it("runs one query through every route and shows both outcomes", async () => {
    const user = userEvent.setup();
    listMock.mockResolvedValue({ active_profile_id: 3, routes: [ROUTE_8B, ROUTE_27B] });
    compareMock.mockResolvedValue({
      query: "夜景",
      project_id: 4,
      planner_enabled: true,
      project_route_profile_id: 3,
      common_to_all: 380,
      same_order: false,
      overlap: [
        { profile_id: 3, shared: 380, unique: 36 },
        { profile_id: 4, shared: 380, unique: 40 },
      ],
      results: [
        {
          profile_id: 3,
          name: "本地 Qwen3-8B",
          model_name: "Qwen3-8B-Query-Planner",
          is_active: true,
          prompt_preset: "full",
          ok: true,
          error: null,
          total: 416,
          search_ms: 5100,
          planner: { model: "Qwen3-8B-Query-Planner", latency_ms: 3900, used_fallback: false },
          plan: {
            intent: "semantic_photo_search",
            semantic_query_text: "城市夜景",
            metadata_filters: {},
            term_groups: { must: ["夜景"], negative: [] },
          },
          photo_ids: [11, 12],
          items: [
            {
              photo_id: 11,
              thumbnail_url: "/api/projects/4/photos/11/thumbnail",
              taken_at: null,
              score: 1,
              matched_tags: ["夜景"],
              evidence_level: "A",
            },
          ],
        },
        {
          profile_id: 4,
          name: "本地 Qwen3.8-27B",
          model_name: "Qwen3.8-27B-Query-Planner",
          is_active: false,
          prompt_preset: "compact",
          ok: true,
          error: null,
          total: 420,
          search_ms: 4800,
          planner: {
            model: "Qwen3.8-27B-Query-Planner",
            latency_ms: 4100,
            used_fallback: true,
            fallback_reason: "planner_timeout_fallback",
          },
          plan: {
            intent: "semantic_photo_search",
            semantic_query_text: "夜景",
            metadata_filters: { place_terms: ["上海"] },
            term_groups: { must: ["夜景"], negative: [] },
          },
          photo_ids: [13],
          items: [],
        },
      ],
    });
    renderCard();

    const queryInput = await screen.findByRole("textbox", { name: "对比查询" });
    await user.clear(queryInput);
    await user.type(queryInput, "  夜景 ");
    await user.click(screen.getByRole("button", { name: "运行对比" }));

    await waitFor(() =>
      expect(compareMock).toHaveBeenCalledWith({ query: "夜景", project_id: 4, page_size: 12 }),
    );
    expect(await screen.findByText(/排序不同/)).toHaveTextContent(
      /第一页共同结果\s*380\s*张/,
    );
    const cards = screen.getAllByText("计划详情").map((element) => element.closest("div.rounded-xl"));
    expect(cards).toHaveLength(2);
    expect(cards[0]).toHaveTextContent("结果 416 张");
    expect(cards[0]).toHaveTextContent("与其他路由重合 380 · 独有 36");
    expect(cards[0]).toHaveTextContent("规划 3.9 s");
    expect(cards[0]).toHaveTextContent("未回退");
    expect(cards[0]).toHaveTextContent("城市夜景");
    expect(cards[1]).toHaveTextContent("结果 420 张");
    expect(cards[1]).toHaveTextContent("已回退到规则解析（planner_timeout_fallback）");
    expect(cards[1]).toHaveTextContent(/"place_terms":\s*\[\s*"上海"/);
    expect(screen.getByRole("img", { name: "结果照片 11" })).toHaveAttribute(
      "src",
      "/api/projects/4/photos/11/thumbnail",
    );
  });

  it("reports a failed comparison run", async () => {
    const user = userEvent.setup();
    listMock.mockResolvedValue({ active_profile_id: 3, routes: [ROUTE_8B, ROUTE_27B] });
    compareMock.mockRejectedValue(new Error("项目不存在"));
    renderCard();

    await user.click(await screen.findByRole("button", { name: "运行对比" }));

    expect(await screen.findByText("对比失败：项目不存在")).toBeInTheDocument();
  });

  it("hides the comparison when there is only one route", async () => {
    listMock.mockResolvedValue({ active_profile_id: 3, routes: [ROUTE_8B] });

    renderCard();

    expect(await screen.findByRole("radio", { name: "切换到 本地 Qwen3-8B" })).toBeInTheDocument();
    expect(screen.queryByRole("button", { name: "运行对比" })).not.toBeInTheDocument();
  });

  it("explains when no route exists and when listing fails", async () => {
    listMock.mockResolvedValue({ active_profile_id: null, routes: [] });
    const first = renderCard();
    expect(
      await screen.findByText(/还没有 Query Planner 路由/),
    ).toBeInTheDocument();
    first.unmount();

    listMock.mockRejectedValue(new Error("Network Error"));
    renderCard();
    expect(await screen.findByRole("alert")).toHaveTextContent(
      "无法读取 Planner 路由：Network Error",
    );
  });
});
