import { useEffect, useMemo, useState } from "react";
import { Search, X, Images, Tag, ListTodo, Settings, Users, LogOut, Trash2, Menu } from "lucide-react";
import { NavLink, useNavigate, useSearchParams, useLocation } from "react-router-dom";
import { ProjectSelector } from "./ProjectSelector";
import { useProjectContext } from "@/contexts/ProjectContext";
import { useAuth } from "@/contexts/AuthContext";
import type { ReactNode } from "react";

/**
 * framed-sheet 外壳：石色相框（侧栏 + 顶栏）+ 内缩 8px 的白色工作面板。
 * 相框与面板之间无分割线，靠色调分层；色彩只落在数据与状态上。
 */

function BrandMark() {
  return (
    <svg width="20" height="20" viewBox="0 0 20 20" aria-hidden="true">
      <rect x="2.4" y="2.4" width="15.2" height="15.2" rx="4.5" fill="none" stroke="#1d1f20" strokeWidth="1.6" />
      <circle cx="10" cy="10" r="3.2" fill="#1b6c80" />
    </svg>
  );
}

export function AppShell({ children }: { children: ReactNode }) {
  const { currentProjectId } = useProjectContext();
  const auth = useAuth();
  const [params] = useSearchParams();
  const location = useLocation();
  const navigate = useNavigate();
  const [menuOpen, setMenuOpen] = useState(false);

  const navItems = useMemo(
    () => {
      const items = [
        { to: "/photos", label: "照片", icon: Images },
        {
          to: currentProjectId != null ? `/projects/${currentProjectId}/people` : "/photos",
          label: "人物",
          icon: Users,
        },
        { to: "/tags", label: "标签", icon: Tag },
        { to: "/tasks", label: "任务", icon: ListTodo },
      ];
      if (currentProjectId != null) {
        items.push({
          to: `/projects/${currentProjectId}/photo-quarantine`,
          label: "待删除",
          icon: Trash2,
        });
      }
      if (auth.session?.role === "admin") {
        items.push({ to: "/settings", label: "设置", icon: Settings });
      } else if (auth.session?.role === "project_manager" && currentProjectId != null) {
        items.push({
          to: `/projects/${currentProjectId}/settings/vision-ai`,
          label: "项目设置",
          icon: Settings,
        });
      }
      return items;
    },
    [auth.session?.role, currentProjectId],
  );

  const isSettingsRoute =
    location.pathname.startsWith("/settings") ||
    /^\/projects\/\d+\/settings(\/|$)/.test(location.pathname);

  // 顶栏搜索：与 /search 页面共享 URL 状态
  const urlQuery = location.pathname === "/search" ? (params.get("q") ?? "") : "";
  const [input, setInput] = useState(urlQuery);

  useEffect(() => {
    if (location.pathname === "/search") {
      setInput(params.get("q") ?? "");
    } else {
      setInput("");
    }
  }, [location.pathname, params]);

  useEffect(() => {
    setMenuOpen(false);
  }, [location.pathname]);

  const handleSubmit = (e: React.FormEvent) => {
    e.preventDefault();
    const q = input.trim();
    if (q) navigate(`/search?q=${encodeURIComponent(q)}`);
  };

  const handleClear = () => {
    setInput("");
    if (location.pathname === "/search") navigate("/search");
  };

  const handleLogout = async () => {
    await auth.logout();
    navigate("/login", { replace: true });
  };

  const navList = (
    <nav className="flex flex-col gap-0.5" aria-label="主导航">
      {navItems.map(({ to, label, icon: Icon }) => (
        <NavLink
          key={`${label}:${to}`}
          to={to}
          className={({ isActive }) =>
            [
              "flex items-center gap-2.5 h-[34px] px-2.5 rounded-sm transition-colors text-body-sm",
              isActive || (label === "设置" && isSettingsRoute) || (label === "项目设置" && isSettingsRoute)
                ? "bg-secondary-bg text-ink font-medium"
                : "text-mute hover:text-ink hover:bg-secondary-bg/60",
            ].join(" ")
          }
        >
          <Icon className="w-4 h-4 flex-shrink-0" strokeWidth={1.5} />
          {label}
        </NavLink>
      ))}
    </nav>
  );

  const sidebarInner = (
    <>
      <div className="flex items-center gap-2 px-2 pt-0.5 pb-3">
        <BrandMark />
        <span className="text-[15px] font-semibold text-ink tracking-tight">AI 照片库</span>
      </div>
      <ProjectSelector />
      <div className="mt-1">{navList}</div>
      <div className="mt-auto pt-4 border-t border-hairline">
        <div className="flex items-center gap-2.5 h-10 px-2">
          <span
            className="w-[26px] h-[26px] rounded-full bg-accent-tint text-accent flex items-center justify-center text-xs font-semibold"
            aria-hidden="true"
          >
            {auth.session?.username?.[0]?.toUpperCase() ?? "M"}
          </span>
          <span className="min-w-0">
            <span className="block text-body-sm font-medium text-ink leading-tight truncate">
              {auth.session?.username ?? "未登录"}
            </span>
            <span className="block text-caption-md text-ash leading-tight">
              {auth.session?.role === "admin" ? "管理员" : "项目管理"}
            </span>
          </span>
          <button
            type="button"
            onClick={handleLogout}
            className="ml-auto w-[30px] h-[30px] flex items-center justify-center rounded-sm text-mute hover:text-ink hover:bg-secondary-bg transition-colors"
            aria-label="退出登录"
            title="退出登录"
          >
            <LogOut className="w-4 h-4" strokeWidth={1.5} />
          </button>
        </div>
      </div>
    </>
  );

  return (
    <div className="flex h-screen overflow-hidden bg-surface-soft">
      {/* 桌面侧栏：与顶栏同一块相框底色，无分割线 */}
      <aside
        className="hidden lg:flex w-[228px] flex-col flex-shrink-0 px-3 pt-3.5 pb-3 overflow-y-auto"
        aria-label="侧边导航"
      >
        {sidebarInner}
      </aside>

      {/* 手机抽屉 */}
      {menuOpen && (
        <>
          <div
            className="fixed inset-0 z-40 bg-black/20 lg:hidden"
            onClick={() => setMenuOpen(false)}
            aria-hidden="true"
          />
          <aside
            className="fixed inset-y-0 left-0 z-50 w-[min(78vw,300px)] bg-surface-soft px-3 pt-3.5 pb-3 overflow-y-auto shadow-lg lg:hidden"
            aria-label="侧边导航"
          >
            <div className="flex items-center justify-between">
              <div className="flex items-center gap-2 px-2 pb-3">
                <BrandMark />
                <span className="text-[15px] font-semibold text-ink">AI 照片库</span>
              </div>
              <button
                type="button"
                className="w-8 h-8 flex items-center justify-center rounded-sm text-mute hover:text-ink hover:bg-secondary-bg"
                onClick={() => setMenuOpen(false)}
                aria-label="关闭菜单"
              >
                <X className="w-4 h-4" />
              </button>
            </div>
            {sidebarInner}
          </aside>
        </>
      )}

      {/* 主列：顶栏 + 工作面板 */}
      <div className="flex min-w-0 flex-1 flex-col">
        <header className="flex h-12 items-center gap-3 pl-3 pr-4 flex-shrink-0">
          <button
            type="button"
            className="w-8 h-8 flex items-center justify-center rounded-sm text-mute hover:text-ink hover:bg-secondary-bg lg:hidden"
            onClick={() => setMenuOpen(true)}
            aria-label="打开菜单"
          >
            <Menu className="w-[18px] h-[18px]" strokeWidth={1.5} />
          </button>

          <form onSubmit={handleSubmit} className="flex-1 max-w-[460px] mx-auto" role="search">
            <div className="relative flex items-center">
              <Search className="absolute left-3 w-4 h-4 text-ash pointer-events-none" strokeWidth={1.5} />
              <input
                type="search"
                value={input}
                onChange={(e) => setInput(e.target.value)}
                placeholder="搜索照片、人物、地点…"
                className={[
                  "w-full h-8 pl-9 pr-12 rounded-sm bg-canvas text-body-sm text-ink",
                  "placeholder:text-ash border border-hairline",
                  "focus:outline-none focus:ring-2 focus:ring-focus-outer focus:border-transparent",
                  "transition-shadow",
                ].join(" ")}
              />
              {input ? (
                <button
                  type="button"
                  onClick={handleClear}
                  className="absolute right-2 w-6 h-6 flex items-center justify-center rounded-full hover:bg-secondary-bg text-ash hover:text-ink transition-colors"
                  aria-label="清除搜索"
                >
                  <X className="w-3.5 h-3.5" />
                </button>
              ) : (
                <span
                  className="absolute right-2.5 hidden sm:inline-block px-1.5 py-px rounded-sm border border-hairline font-mono text-[11px] text-ash pointer-events-none"
                  aria-hidden="true"
                >
                  ⌘K
                </span>
              )}
            </div>
          </form>
        </header>

        {/* 白色工作面板：右/下内缩 8px，圆角 16，1px 边，无阴影 */}
        <div className="min-h-0 flex-1 pr-2 pb-2">
          <main className="h-full overflow-y-auto rounded-lg border border-hairline bg-canvas">{children}</main>
        </div>
      </div>
    </div>
  );
}
