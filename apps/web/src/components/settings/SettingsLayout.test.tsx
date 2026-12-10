import { render, screen } from "@testing-library/react";
import { MemoryRouter } from "react-router-dom";
import { beforeEach, describe, expect, it, vi } from "vitest";

import { SettingsLayout } from "./SettingsLayout";

const authState = vi.hoisted(() => ({ role: null as string | null }));

vi.mock("@/contexts/AuthContext", () => ({
  useAuth: () => ({ session: authState.role ? { username: "martin", role: authState.role } : null }),
}));

function renderLayout(initialEntry: string, currentProjectId: number | null, showProjectLink = false) {
  return render(
    <MemoryRouter initialEntries={[initialEntry]}>
      <SettingsLayout title="项目设置" currentProjectId={currentProjectId} showProjectSettingsLink={showProjectLink}>
        <div>AI 模型内容</div>
      </SettingsLayout>
    </MemoryRouter>,
  );
}

describe("SettingsLayout", () => {
  beforeEach(() => {
    authState.role = "project_manager";
  });

  it("keeps a single AI 模型 entry for project managers and hides admin-only pages", () => {
    renderLayout("/projects/7/settings/ai-models", 7);

    const entry = screen.getByRole("link", { name: "AI 模型" });
    expect(entry).toHaveAttribute("href", "/projects/7/settings/ai-models");
    expect(entry).toHaveAttribute("aria-current", "page");
    // The edit pages the overview replaced are gone, and so are the system
    // pages a project manager cannot open.
    for (const label of ["视觉 AI", "Embedding AI", "Planner AI", "高级搜索参数", "常规配置", "用户管理", "系统监控", "Debug / 日志"]) {
      expect(screen.queryByRole("link", { name: label })).not.toBeInTheDocument();
    }
    expect(screen.getAllByText("当前项目").length).toBeGreaterThan(0);
    expect(screen.getAllByText("#7").length).toBeGreaterThan(0);
  });

  it("shows admins the system pages next to the same single entry", () => {
    authState.role = "admin";
    renderLayout("/settings/general", 7, true);

    for (const label of ["常规配置", "用户管理", "系统监控", "Debug / 日志"]) {
      expect(screen.getByRole("link", { name: label })).toBeInTheDocument();
    }
    expect(screen.getAllByRole("link", { name: "AI 模型" })).toHaveLength(1);
    expect(screen.getByRole("link", { name: "AI 模型" })).toHaveAttribute(
      "href",
      "/projects/7/settings/ai-models",
    );
    expect(screen.queryByRole("link", { name: "AI 服务" })).not.toBeInTheDocument();
    expect(screen.getByRole("link", { name: "项目设置" })).toHaveAttribute(
      "href",
      "/projects/7/settings/ai-models",
    );
  });

  it("points the entry at the system defaults when no project is selected", () => {
    authState.role = "admin";
    renderLayout("/settings/ai-models", null);

    expect(screen.getByRole("link", { name: "AI 模型" })).toHaveAttribute("href", "/settings/ai-models");
    expect(screen.getAllByText("未选择").length).toBeGreaterThan(0);
  });
});
