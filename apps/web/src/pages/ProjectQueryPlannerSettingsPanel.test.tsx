import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { render, screen } from "@testing-library/react";
import { describe, expect, it, vi } from "vitest";

import ProjectQueryPlannerSettingsPanel from "./ProjectQueryPlannerSettingsPanel";

const getQueryPlannerMock = vi.fn();
const effectiveMock = vi.fn();
const updateQueryPlannerMock = vi.fn();
const resetQueryPlannerMock = vi.fn();
const testQueryPlannerMock = vi.fn();
const listAIProfilesMock = vi.fn();

vi.mock("@/api", () => ({
  api: {
    projectSettings: {
      getQueryPlanner: (...args: unknown[]) => getQueryPlannerMock(...args),
      effective: (...args: unknown[]) => effectiveMock(...args),
      updateQueryPlanner: (...args: unknown[]) => updateQueryPlannerMock(...args),
      resetQueryPlanner: (...args: unknown[]) => resetQueryPlannerMock(...args),
      testQueryPlanner: (...args: unknown[]) => testQueryPlannerMock(...args),
    },
    admin: {
      listAIProfiles: (...args: unknown[]) => listAIProfilesMock(...args),
    },
  },
}));

const ROW = {
  id: 2,
  project_id: 4,
  ai_service_profile_id: null,
  enabled: true,
  provider: "llama-server",
  endpoint_url: "http://127.0.0.1:18084/v1",
  api_key: "",
  model_name: "Qwen3-8B-Query-Planner",
  temperature: 0,
  top_p: 0.8,
  max_tokens: 512,
  timeout_seconds: 20,
  json_parse_strategy: "strict_json_then_extract",
  planner_version: "llm_query_planner_v2",
  prompt_template: "",
  system_prompt: "",
  fallback_mode: "rule_fallback",
  created_at: "2026-12-09T00:00:00Z",
  updated_at: "2026-12-09T00:00:00Z",
};

function effectiveAi(routeSource: string, profileName: string, modelName: string) {
  return {
    search: {},
    ai: {
      query_planner: {
        profile_name: { value: profileName, source: "system_planner_route" },
        route_source: { value: routeSource, source: "system_planner_route" },
        model_name: { value: modelName, source: "system_planner_route" },
        endpoint_url: {
          value: "http://127.0.0.1:18085/v1",
          source: "system_planner_route",
        },
        provider: { value: "llama-server", source: "system_planner_route" },
        enabled: { value: true, source: "project_query_planner_settings" },
      },
    },
  };
}

function renderPanel() {
  const client = new QueryClient({
    defaultOptions: { queries: { retry: false }, mutations: { retry: false } },
  });
  return render(
    <QueryClientProvider client={client}>
      <ProjectQueryPlannerSettingsPanel projectId={4} />
    </QueryClientProvider>,
  );
}

describe("ProjectQueryPlannerSettingsPanel planner route", () => {
  it("shows the system route the project follows and the model it actually uses", async () => {
    getQueryPlannerMock.mockResolvedValue(ROW);
    listAIProfilesMock.mockResolvedValue({ total: 0, items: [] });
    effectiveMock.mockResolvedValue(
      effectiveAi("system_route", "本地 Qwen3.8-27B", "Qwen3.8-27B-Query-Planner"),
    );

    renderPanel();

    expect(
      await screen.findByText(/跟随系统路由「本地 Qwen3.8-27B」/),
    ).toBeInTheDocument();
    expect(
      screen.getByRole("option", { name: "跟随系统路由（当前：本地 Qwen3.8-27B）" }),
    ).toBeInTheDocument();
    // The row still says 8B; what a search uses is the route's model.
    expect(screen.getByText("Qwen3.8-27B-Query-Planner")).toBeInTheDocument();
    expect(
      screen.getByText(/只在本项目使用自己的 Planner 配置时生效/),
    ).toBeInTheDocument();
  });

  it("explains when the project uses its own planner config", async () => {
    getQueryPlannerMock.mockResolvedValue({
      ...ROW,
      model_name: "my-own-planner",
      endpoint_url: "http://127.0.0.1:18099/v1",
    });
    listAIProfilesMock.mockResolvedValue({ total: 0, items: [] });
    effectiveMock.mockResolvedValue(
      effectiveAi("project_custom", "", "my-own-planner"),
    );

    renderPanel();

    expect(
      await screen.findByText(/本项目使用自己配置的 Planner，不跟随系统路由/),
    ).toBeInTheDocument();
    expect(
      screen.getByRole("option", { name: "使用项目内 Planner 配置（不跟随系统路由）" }),
    ).toBeInTheDocument();
    expect(
      screen.queryByText(/只在本项目使用自己的 Planner 配置时生效/),
    ).not.toBeInTheDocument();
  });
});
