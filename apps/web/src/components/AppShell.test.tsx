import { render, screen } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { afterEach, describe, expect, it, vi } from "vitest";
import { MemoryRouter } from "react-router-dom";
import type { ReactNode } from "react";
import { AppShell } from "./AppShell";

vi.mock("@/contexts/AuthContext", () => ({
  useAuth: () => ({
    session: { username: "martin", role: "admin" },
    logout: vi.fn(),
  }),
}));

vi.mock("@/contexts/ProjectContext", () => ({
  useProjectContext: () => ({
    projects: [{ id: 1, name: "家庭照片库", is_default: true }],
    isLoading: false,
    currentProjectId: 1,
    currentProject: { id: 1, name: "家庭照片库", is_default: true },
    setCurrentProjectId: vi.fn(),
  }),
}));

vi.mock("./ProjectSelector", () => ({
  ProjectSelector: ({ collapsed }: { collapsed?: boolean }) => (
    <div data-testid="project-selector" data-collapsed={collapsed ? "true" : "false"} />
  ),
}));

function renderShell(children: ReactNode = <div>content</div>) {
  return render(<MemoryRouter initialEntries={["/photos"]}><AppShell>{children}</AppShell></MemoryRouter>);
}

function desktopAside() {
  return document.querySelector('aside[aria-label="侧边导航"]');
}

describe("AppShell 侧栏收展", () => {
  afterEach(() => {
    localStorage.clear();
  });

  it("默认展开：显示标签与收起按钮", () => {
    renderShell();
    expect(desktopAside()?.className).toContain("w-[208px]");
    expect(screen.getByText("照片")).toBeVisible();
    expect(screen.getByRole("button", { name: "收起侧栏" })).toBeVisible();
  });

  it("点击收起：变为图标栏，隐藏标签并写入 localStorage", async () => {
    const user = userEvent.setup();
    renderShell();

    await user.click(screen.getByRole("button", { name: "收起侧栏" }));

    const aside = desktopAside();
    expect(aside?.className).toContain("w-16");
    expect(screen.queryByText("照片")).toBeNull();
    // 图标项保留可访问名称
    expect(screen.getByRole("link", { name: "照片" })).toBeVisible();
    expect(screen.getByRole("button", { name: "展开侧栏" })).toBeVisible();
    expect(localStorage.getItem("ai-photo-lib:nav-collapsed")).toBe("1");
  });

  it("localStorage 记忆折叠状态：刷新后仍为图标栏，可再次展开", async () => {
    localStorage.setItem("ai-photo-lib:nav-collapsed", "1");
    const user = userEvent.setup();
    renderShell();

    expect(desktopAside()?.className).toContain("w-16");
    expect(screen.queryByText("照片")).toBeNull();

    await user.click(screen.getByRole("button", { name: "展开侧栏" }));
    expect(desktopAside()?.className).toContain("w-[208px]");
    expect(screen.getByText("照片")).toBeVisible();
    expect(localStorage.getItem("ai-photo-lib:nav-collapsed")).toBe("0");
  });
});
