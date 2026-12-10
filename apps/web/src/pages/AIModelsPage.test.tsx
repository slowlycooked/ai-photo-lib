import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { render, screen, waitFor, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { MemoryRouter, Route, Routes, useLocation } from "react-router-dom";
import { beforeEach, describe, expect, it, vi } from "vitest";
import type { ProjectEffectiveSettings } from "@/api";

const effectiveMock = vi.fn();
const defaultsMock = vi.fn();

vi.mock("@/api", async () => {
  const actual = await vi.importActual<typeof import("@/api")>("@/api");
  return {
    ...actual,
    api: {
      ...actual.api,
      projectSettings: {
        ...actual.api.projectSettings,
        effective: (...args: unknown[]) => effectiveMock(...args),
      },
      settings: {
        ...actual.api.settings,
        get: vi.fn().mockResolvedValue({}),
        getAIModelDefaults: (...args: unknown[]) => defaultsMock(...args),
      },
    },
  };
});

vi.mock("@/contexts/AuthContext", () => ({
  useAuth: () => ({ session: { username: "martin", role: "admin" }, logout: vi.fn() }),
}));

const projectContextState = vi.hoisted(() => ({
  currentProjectId: 7 as number | null,
}));

vi.mock("@/contexts/ProjectContext", () => ({
  useProjectContext: () => ({
    currentProjectId: projectContextState.currentProjectId,
    currentProject:
      projectContextState.currentProjectId === 7 ? { id: 7, name: "家庭照片库" } : null,
    setCurrentProjectId: vi.fn(),
    projects: [],
    isLoading: false,
  }),
}));

import { AIModelsPage } from "./AIModelsPage";
import { ProjectAISettingsPage } from "./ProjectAISettingsPage";
import { SettingsPage } from "./SettingsPage";

const SNAPSHOT: ProjectEffectiveSettings = {
  search: {},
  snapshot_version: 1,
  generated_at: "2026-12-10T00:30:00.000Z",
  project: { id: 7, name: "家庭照片库" },
  capabilities: [
    {
      capability: "vision",
      label: "图片理解",
      status: "configured",
      status_label: "配置已读取",
      model_id: "Qwen2.5-VL-7B-Instruct",
      provider: "llama-server",
      endpoint: "http://127.0.0.1:8082/v1/chat/completions",
      source: "project_override",
      source_label: "项目覆盖",
      source_detail: "项目视觉配置",
      parameters: [
        { key: "temperature", label: "温度", value: 0, unit: "", source: "system_default", detail: "与全局默认一致" },
        { key: "enabled", label: "启用重试", value: false, source: "project_override" },
        { key: "max_tokens", label: "最大输出", value: 2048, unit: "tokens", source: "project_override" },
        {
          key: "prompt_version",
          label: "Prompt 版本",
          value: null,
          missing_reason: "未找到生效的 Prompt 模板",
        },
        // Must never reach the page or the clipboard, whatever the server sends.
        { key: "api_key", label: "API Key", value: "sk-should-never-show", source: "project_override" },
      ],
      issues: [],
      notes: [],
    },
    {
      capability: "embedding",
      label: "向量检索",
      status: "not_configured",
      status_label: "未配置",
      model_id: null,
      parameters: [],
      issues: [],
      notes: ["项目尚未建立向量检索配置；运行时向量检索与索引会失败。"],
    },
    {
      capability: "query_planner",
      label: "查询理解",
      status: "configured",
      status_label: "配置已读取",
      model_id: "Qwen3.8-27B-Query-Planner",
      source: "fallback",
      source_label: "回退配置",
      source_detail: "项目绑定的 AI 服务不可用",
      parameters: [
        { key: "temperature", label: "温度", value: 0.1, unit: "", source: "project_override" },
      ],
      issues: [{ code: "bound_profile_unavailable", message: "项目绑定的 AI 服务 #3 不可用，已回退。" }],
      notes: [],
    },
  ],
};

const PLANNER_ISSUE = "项目绑定的 AI 服务 #3 不可用，已回退。";

const SYSTEM_DEFAULTS = {
  snapshot_version: 1,
  generated_at: "2026-12-10T00:30:00.000Z",
  planner_route: { profile_id: 3, name: "本地 Qwen3.8-27B", is_active: true },
  capabilities: [
    {
      capability: "vision",
      label: "图片理解",
      status: "configured",
      status_label: "配置已读取",
      model_id: "env-vision-model",
      source: "system_default",
      source_label: "系统默认",
      source_detail: "环境默认值",
      parameters: [{ key: "temperature", label: "温度", value: 0.1, unit: "", source: "system_default" }],
      issues: [],
      notes: [],
    },
  ],
  ai_services: [
    {
      id: 3,
      name: "本地 Qwen3.8-27B",
      capability: "query_planner",
      capability_label: "查询理解",
      provider: "llama-server",
      model_id: "Qwen3.8-27B-Query-Planner",
      endpoint: "http://127.0.0.1:18085/v1",
      timeout_seconds: 30,
      prompt_preset: "compact",
      enabled: true,
      is_default: true,
      visible_to_projects: true,
      has_api_key: true,
    },
  ],
};

function LocationProbe() {
  const location = useLocation();
  return <div data-testid="location">{location.pathname + location.search}</div>;
}

function renderPage(element: React.ReactNode, initialEntry = "/") {
  const client = new QueryClient({ defaultOptions: { queries: { retry: false } } });
  return render(
    <QueryClientProvider client={client}>
      <MemoryRouter initialEntries={[initialEntry]}>
        {element}
        <LocationProbe />
      </MemoryRouter>
    </QueryClientProvider>,
  );
}

const projectRoutes = (
  <Routes>
    <Route path="/projects/:projectId/settings/*" element={<ProjectAISettingsPage />} />
    <Route path="/settings/*" element={<SettingsPage />} />
  </Routes>
);

const projectPage = (projectId: number | null = 7, extra: Record<string, unknown> = {}) => (
  <AIModelsPage
    projectId={projectId}
    title="项目设置"
    subtitle="项目：家庭照片库"
    canViewSystemDefaults
    {...extra}
  />
);

describe("AI 模型页", () => {
  beforeEach(() => {
    projectContextState.currentProjectId = 7;
    effectiveMock.mockReset().mockResolvedValue(SNAPSHOT);
    defaultsMock.mockReset().mockResolvedValue(SYSTEM_DEFAULTS);
  });

  it("shows the model in effect and its source for every capability, without edit controls", async () => {
    renderPage(projectPage());

    expect(await screen.findByText("Qwen2.5-VL-7B-Instruct")).toBeInTheDocument();
    for (const label of ["图片理解", "向量检索", "查询理解"]) {
      expect(screen.getByRole("heading", { name: label, level: 3 })).toBeInTheDocument();
    }
    expect(screen.getAllByText("配置已读取").length).toBe(2);
    expect(screen.getByText("未配置")).toBeInTheDocument();
    expect(
      screen.getByText("项目尚未建立向量检索配置；运行时向量检索与索引会失败。"),
    ).toBeInTheDocument();
    expect(screen.getByText("项目视觉配置")).toBeInTheDocument();
    expect(screen.getByText(PLANNER_ISSUE)).toBeInTheDocument();
    expect(screen.getByText("如需调整，复制当前配置给开发 Agent。")).toBeInTheDocument();

    // Read-only: no control to save, reset, test, create, import or switch.
    expect(screen.queryByRole("combobox")).not.toBeInTheDocument();
    expect(
      screen.queryByRole("button", { name: /保存|重置|测试|切换|导入|新建|添加 AI 服务/ }),
    ).not.toBeInTheDocument();
    expect(effectiveMock).toHaveBeenCalledTimes(1);
  });

  it("expands the read-only parameter table on request and keeps real 0 and false", async () => {
    const user = userEvent.setup();
    renderPage(projectPage());

    await screen.findByText("Qwen2.5-VL-7B-Instruct");
    const row = screen.getByRole("heading", { name: "图片理解", level: 3 }).closest("li") as HTMLElement;
    const visionToggle = within(row).getByRole("button", { name: "查看参数" });
    expect(within(row).getByRole("region", { hidden: true })).not.toBeVisible();

    await user.click(visionToggle);

    const region = within(row).getByRole("region", { name: "图片理解" });
    expect(region).toBeVisible();
    expect(within(region).getByText("0")).toBeInTheDocument();
    expect(within(region).getByText("否")).toBeInTheDocument();
    expect(within(region).getByText("2048")).toBeInTheDocument();
    expect(within(region).getByText("tokens")).toBeInTheDocument();
    expect(within(region).getByText("未提供（未找到生效的 Prompt 模板）")).toBeInTheDocument();
    // The field whitelist keeps credentials off the page.
    expect(screen.queryByText("sk-should-never-show")).not.toBeInTheDocument();
    expect(within(region).queryByText("API Key")).not.toBeInTheDocument();
    expect(screen.getByRole("button", { name: "收起参数" })).toBeInTheDocument();
  });

  it("copies the current configuration as a handover text without credentials", async () => {
    const user = userEvent.setup();
    renderPage(projectPage());

    await screen.findByText("Qwen2.5-VL-7B-Instruct");
    await user.click(screen.getByRole("button", { name: "复制当前配置" }));

    // user-event provides the clipboard; read back what was written.
    const text = await navigator.clipboard.readText();
    expect(text).toContain("AI Photo Lib · 当前生效 AI 配置");
    expect(text).toContain("项目：#7 家庭照片库");
    expect(text).toContain("【图片理解】配置已读取");
    expect(text).toContain("模型 ID：Qwen2.5-VL-7B-Instruct");
    expect(text).toContain("来源：项目覆盖 · 项目视觉配置");
    expect(text).toContain("- 温度：0（系统默认）");
    expect(text).toContain("- 最大输出：2048 tokens（项目覆盖）");
    expect(text).toContain("- 启用重试：否（项目覆盖）");
    expect(text).toContain("- Prompt 版本：未提供（未找到生效的 Prompt 模板）");
    expect(text).toContain("【向量检索】未配置");
    expect(text).toContain("说明：项目尚未建立向量检索配置；运行时向量检索与索引会失败。");
    expect(text).toContain("【查询理解】配置已读取");
    expect(text).toContain("来源：回退配置 · 项目绑定的 AI 服务不可用");
    expect(text).toContain(`问题：${PLANNER_ISSUE}`);
    expect(text).not.toContain("sk-should-never-show");
    expect(text).not.toContain("API Key");
    expect(screen.getByRole("status")).toHaveTextContent("已复制当前配置");
  });

  it("re-reads the current project on refresh", async () => {
    const user = userEvent.setup();
    renderPage(projectPage());

    await screen.findByText("Qwen2.5-VL-7B-Instruct");
    await user.click(screen.getByRole("button", { name: "刷新配置" }));

    await waitFor(() => expect(effectiveMock).toHaveBeenCalledTimes(2));
    expect(effectiveMock.mock.calls[1][0]).toBe(7);
  });

  it("offers a retry after a failed read", async () => {
    const user = userEvent.setup();
    effectiveMock.mockRejectedValueOnce(new Error("API 服务不可用"));
    renderPage(projectPage());

    expect(await screen.findByText(/当前配置读取失败：API 服务不可用/)).toBeInTheDocument();
    await user.click(screen.getByRole("button", { name: "重试" }));

    expect(await screen.findByText("Qwen2.5-VL-7B-Instruct")).toBeInTheDocument();
  });

  it("says so instead of showing an empty page when the API build predates the snapshot", async () => {
    // An older API returns only the legacy per-field view.
    effectiveMock.mockResolvedValue({ search: {}, ai: {} });

    renderPage(projectPage());

    expect(
      await screen.findByText("暂无数据：当前 API 版本不返回模型快照，请升级 API 后刷新。"),
    ).toBeInTheDocument();
    expect(screen.getByRole("button", { name: "复制当前配置" })).toBeDisabled();
  });

  it("never shows the previous project's models while another project loads", async () => {
    const view = renderPage(projectPage(7));
    await screen.findByText("Qwen2.5-VL-7B-Instruct");

    effectiveMock.mockImplementation(() => new Promise(() => {}));
    view.rerender(
      <QueryClientProvider client={new QueryClient()}>
        <MemoryRouter>
          {projectPage(8)}
          <LocationProbe />
        </MemoryRouter>
      </QueryClientProvider>,
    );

    await waitFor(() =>
      expect(screen.getByRole("status", { name: "正在读取当前配置" })).toBeInTheDocument(),
    );
    expect(screen.queryByText("Qwen2.5-VL-7B-Instruct")).not.toBeInTheDocument();
    expect(screen.queryByText("项目视觉配置")).not.toBeInTheDocument();
  });

  it("opens the system defaults on request and loads them only then", async () => {
    const user = userEvent.setup();
    renderPage(projectPage());

    await screen.findByText("Qwen2.5-VL-7B-Instruct");
    expect(defaultsMock).not.toHaveBeenCalled();

    await user.click(screen.getByRole("button", { name: /系统默认/ }));

    expect(await screen.findByText("本地 Qwen3.8-27B", { selector: "span.font-medium" })).toBeInTheDocument();
    expect(defaultsMock).toHaveBeenCalledTimes(1);
    expect(screen.getByText("已配置（不显示）")).toBeInTheDocument();
  });

  it("hides the system defaults from project managers", async () => {
    renderPage(projectPage(7, { canViewSystemDefaults: false }));

    await screen.findByText("Qwen2.5-VL-7B-Instruct");
    expect(screen.queryByRole("button", { name: /系统默认/ })).not.toBeInTheDocument();
    expect(defaultsMock).not.toHaveBeenCalled();
  });
});

describe("旧设置链接", () => {
  beforeEach(() => {
    projectContextState.currentProjectId = 7;
    effectiveMock.mockReset().mockResolvedValue(SNAPSHOT);
    defaultsMock.mockReset().mockResolvedValue(SYSTEM_DEFAULTS);
  });

  it("an old embedding link opens the overview of the same project", async () => {
    renderPage(projectRoutes, "/projects/7/settings/embedding-ai");

    await waitFor(() =>
      expect(screen.getByTestId("location")).toHaveTextContent(
        "/projects/7/settings/ai-models?capability=embedding",
      ),
    );
    expect(await screen.findByText("项目视觉配置")).toBeInTheDocument();
  });

  it("an old vision link arrives with that capability expanded", async () => {
    renderPage(projectRoutes, "/projects/7/settings/vision-ai");

    await waitFor(() => expect(screen.getByRole("region", { name: "图片理解" })).toBeVisible());
    expect(within(screen.getByRole("region", { name: "图片理解" })).getByText("2048")).toBeInTheDocument();
  });

  it("the old search-tuning link opens query understanding", async () => {
    renderPage(projectRoutes, "/projects/7/settings/advanced");

    await waitFor(() =>
      expect(screen.getByTestId("location")).toHaveTextContent("capability=query_planner"),
    );
  });

  it("the old system AI service page becomes the 系统默认 area of the overview", async () => {
    renderPage(projectRoutes, "/settings/ai-services");

    await waitFor(() =>
      expect(screen.getByTestId("location")).toHaveTextContent(
        "/projects/7/settings/ai-models?section=system",
      ),
    );
    expect(await screen.findByText("系统默认路由：")).toBeInTheDocument();
    expect(screen.getByText("本地 Qwen3.8-27B", { selector: "span.font-medium" })).toBeInTheDocument();
  });

  it("an admin without a project sees the system defaults directly", async () => {
    projectContextState.currentProjectId = null;
    renderPage(projectRoutes, "/settings/ai-models");

    expect(await screen.findByText("系统默认路由：")).toBeInTheDocument();
    expect(screen.getByText("env-vision-model")).toBeInTheDocument();
    expect(screen.getByText(/未选择项目，以下为系统默认/)).toBeInTheDocument();
    expect(screen.getByTestId("location")).toHaveTextContent("/settings/ai-models");
  });

  it("with a project selected, /settings/ai-models opens that project", async () => {
    renderPage(projectRoutes, "/settings/ai-models");

    await waitFor(() =>
      expect(screen.getByTestId("location")).toHaveTextContent("/projects/7/settings/ai-models"),
    );
    expect(await screen.findByText("Qwen2.5-VL-7B-Instruct")).toBeInTheDocument();
  });
});
