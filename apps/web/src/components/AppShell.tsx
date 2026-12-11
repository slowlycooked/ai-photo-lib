import { useEffect, useMemo, useRef, useState } from "react";
import {
  Search,
  X,
  Images,
  Tag,
  ListTodo,
  Gauge,
  Settings,
  Users,
  LogOut,
  Trash2,
  Menu,
  PanelLeftClose,
  PanelLeftOpen,
  Sun,
  Moon,
  Monitor,
  type LucideIcon,
} from "lucide-react";
import { NavLink, useNavigate, useSearchParams, useLocation } from "react-router-dom";
import { ProjectSelector } from "./ProjectSelector";
import { useProjectContext } from "@/contexts/ProjectContext";
import { useAuth } from "@/contexts/AuthContext";
import { useTheme, type ThemePreference } from "@/contexts/ThemeContext";
import { AI_MODELS_SECTION } from "@/lib/settingsPaths";
import {
  addRecentSearch,
  clearRecentSearches,
  loadRecentSearches,
  removeRecentSearch,
} from "@/features/search/recentSearches";
import type { ReactNode } from "react";

/**
 * App Shell：56px 顶栏 + 208/64 导航 + 中央工作区。
 * 页面通过 PageShell 自己管理滚动；外壳只负责布局，不出现内嵌卡片边框。
 */

const NAV_COLLAPSED_KEY = "ai-photo-lib:nav-collapsed";

function readNavCollapsed(): boolean {
  try {
    return localStorage.getItem(NAV_COLLAPSED_KEY) === "1";
  } catch {
    return false;
  }
}

const THEME_OPTIONS: Array<{ value: ThemePreference; label: string; icon: LucideIcon }> = [
  { value: "light", label: "浅色", icon: Sun },
  { value: "dark", label: "深色", icon: Moon },
  { value: "system", label: "跟随系统", icon: Monitor },
];

function themeLabel(theme: ThemePreference) {
  return THEME_OPTIONS.find((option) => option.value === theme)?.label ?? theme;
}

function nextThemePreference(theme: ThemePreference): ThemePreference {
  const index = THEME_OPTIONS.findIndex((option) => option.value === theme);
  return THEME_OPTIONS[(index + 1) % THEME_OPTIONS.length].value;
}

function BrandMark() {
  return (
    <svg width="20" height="20" viewBox="0 0 20 20" className="text-ink" aria-hidden="true">
      <rect x="2.4" y="2.4" width="15.2" height="15.2" rx="4.5" fill="none" stroke="currentColor" strokeWidth="1.6" />
      <circle cx="10" cy="10" r="3.2" fill="rgb(var(--c-accent))" />
    </svg>
  );
}

export function AppShell({ children }: { children: ReactNode }) {
  const { currentProjectId } = useProjectContext();
  const auth = useAuth();
  const { theme, resolvedTheme, setTheme } = useTheme();
  const [params] = useSearchParams();
  const location = useLocation();
  const navigate = useNavigate();
  const [menuOpen, setMenuOpen] = useState(false);
  const [navCollapsed, setNavCollapsed] = useState(readNavCollapsed);
  const searchInputRef = useRef<HTMLInputElement>(null);
  const [recents, setRecents] = useState<string[]>([]);
  const [recentsOpen, setRecentsOpen] = useState(false);

  useEffect(() => {
    const handleKeyDown = (event: KeyboardEvent) => {
      if ((event.metaKey || event.ctrlKey) && event.key.toLowerCase() === "k") {
        event.preventDefault();
        searchInputRef.current?.focus();
      }
    };
    window.addEventListener("keydown", handleKeyDown);
    return () => window.removeEventListener("keydown", handleKeyDown);
  }, []);

  const toggleNavCollapsed = () => {
    setNavCollapsed((prev) => {
      const next = !prev;
      try {
        localStorage.setItem(NAV_COLLAPSED_KEY, next ? "1" : "0");
      } catch {
        /* localStorage 不可用时仅本次会话生效 */
      }
      return next;
    });
  };

  const navGroups = useMemo(
    () => {
      const daily: Array<{ to: string; label: string; icon: LucideIcon }> = [
        { to: "/photos", label: "照片", icon: Images },
        {
          to: currentProjectId != null ? `/projects/${currentProjectId}/people` : "/photos",
          label: "人物",
          icon: Users,
        },
        { to: "/tags", label: "标签", icon: Tag },
      ];
      const management: Array<{ to: string; label: string; icon: LucideIcon }> = [
        { to: "/tasks", label: "任务", icon: ListTodo },
      ];
      if (currentProjectId != null) {
        management.push({
          to: `/projects/${currentProjectId}/photo-quarantine`,
          label: "清理审核",
          icon: Trash2,
        });
      }
      if (auth.session?.role === "admin") {
        management.push({ to: "/settings", label: "设置", icon: Settings });
        if (currentProjectId != null) {
          management.push({
            to: `/projects/${currentProjectId}/pipeline`,
            label: "Pipeline",
            icon: Gauge,
          });
        }
      } else if (auth.session?.role === "project_manager" && currentProjectId != null) {
        management.push({
          to: `/projects/${currentProjectId}/settings/${AI_MODELS_SECTION}`,
          label: "AI 模型",
          icon: Settings,
        });
      }
      return [
        { label: "日常", items: daily },
        { label: "管理", items: management },
      ];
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
    if (q) {
      setRecents(addRecentSearch(q));
      setRecentsOpen(false);
      navigate(`/search?q=${encodeURIComponent(q)}`);
    }
  };

  const handleClear = () => {
    setInput("");
    if (location.pathname === "/search") navigate("/search");
  };

  const handleLogout = async () => {
    await auth.logout();
    navigate("/login", { replace: true });
  };

  const handleRecentSelect = (query: string) => {
    setInput(query);
    setRecents(addRecentSearch(query));
    setRecentsOpen(false);
    navigate(`/search?q=${encodeURIComponent(query)}`);
  };

  const renderNavList = (collapsed: boolean) => (
    <nav className="flex flex-col gap-0.5" aria-label="主导航">
      {navGroups.map((group, groupIndex) => (
        <div key={group.label}>
          {collapsed ? (
            groupIndex > 0 ? <div className="my-2 border-t border-hairline" /> : null
          ) : (
            <p
              className={`px-2.5 pb-1 text-[11px] font-medium uppercase tracking-wide text-ash ${
                groupIndex > 0 ? "mt-2 border-t border-hairline pt-2" : "pt-1"
              }`}
            >
              {group.label}
            </p>
          )}
          <div className="flex flex-col gap-0.5">
            {group.items.map(({ to, label, icon: Icon }) => (
              <NavLink
                key={`${label}:${to}`}
                to={to}
                title={collapsed ? label : undefined}
                aria-label={collapsed ? label : undefined}
                className={({ isActive }) =>
                  [
                    "flex items-center h-[34px] rounded-md transition-colors text-body-sm",
                    collapsed ? "justify-center w-9 mx-auto" : "gap-2.5 px-2.5",
                    isActive || (label === "设置" && isSettingsRoute) || (label === "AI 模型" && isSettingsRoute)
                      ? "bg-selected text-ink font-medium"
                      : "text-mute hover:text-ink hover:bg-secondary-bg/60",
                  ].join(" ")
                }
              >
                <Icon className="w-4 h-4 flex-shrink-0" strokeWidth={1.5} />
                {collapsed ? null : label}
              </NavLink>
            ))}
          </div>
        </div>
      ))}
    </nav>
  );

  const renderThemeSwitch = (collapsed: boolean) => {
    if (collapsed) {
      const next = nextThemePreference(theme);
      const nextLabel = themeLabel(next);
      return (
        <button
          type="button"
          onClick={() => setTheme(next)}
          className="w-[30px] h-[30px] flex items-center justify-center rounded-md text-mute hover:text-ink hover:bg-secondary-bg transition-colors"
          aria-label={`主题：${themeLabel(theme)}，切换到${nextLabel}`}
          title={`主题：${themeLabel(theme)}，切换到${nextLabel}`}
        >
          {theme === "system" ? (
            <Monitor className="w-4 h-4" strokeWidth={1.5} />
          ) : resolvedTheme === "dark" ? (
            <Moon className="w-4 h-4" strokeWidth={1.5} />
          ) : (
            <Sun className="w-4 h-4" strokeWidth={1.5} />
          )}
        </button>
      );
    }
    return (
      <div className="flex items-center rounded-md border border-hairline p-0.5" role="radiogroup" aria-label="主题">
        {THEME_OPTIONS.map(({ value, label, icon: Icon }) => (
          <button
            key={value}
            type="button"
            role="radio"
            aria-checked={theme === value}
            onClick={() => setTheme(value)}
            title={`主题：${label}`}
            aria-label={`主题：${label}`}
            className={[
              "flex h-7 w-7 items-center justify-center rounded-sm transition-colors",
              theme === value ? "bg-secondary-bg text-ink" : "text-mute hover:text-ink hover:bg-secondary-bg/60",
            ].join(" ")}
          >
            <Icon className="w-4 h-4" strokeWidth={1.5} />
          </button>
        ))}
      </div>
    );
  };

  const renderSidebarInner = (collapsed: boolean, showBrand = true) => (
    <>
      {showBrand &&
        (collapsed ? (
          <div className="flex flex-col items-center gap-1 pb-3">
            <BrandMark />
            <button
              type="button"
              onClick={toggleNavCollapsed}
              className="w-9 h-9 flex items-center justify-center rounded-md text-mute hover:text-ink hover:bg-secondary-bg transition-colors"
              aria-label="展开侧栏"
              title="展开侧栏"
            >
              <PanelLeftOpen className="w-4 h-4" strokeWidth={1.5} />
            </button>
          </div>
        ) : (
          <div className="flex items-center gap-2 px-2 pt-0.5 pb-3">
            <BrandMark />
            <span className="text-[15px] font-semibold text-ink">AI 照片库</span>
            <button
              type="button"
              onClick={toggleNavCollapsed}
              className="ml-auto w-7 h-7 flex items-center justify-center rounded-md text-ash hover:text-ink hover:bg-secondary-bg transition-colors"
              aria-label="收起侧栏"
              title="收起侧栏"
            >
              <PanelLeftClose className="w-4 h-4" strokeWidth={1.5} />
            </button>
          </div>
        ))}
      <ProjectSelector collapsed={collapsed} />
      <div className="mt-1 min-h-0 flex-1 overflow-y-auto">{renderNavList(collapsed)}</div>
      {collapsed ? (
        <div className="mt-auto pt-3 border-t border-hairline flex flex-col items-center gap-1">
          <span
            className="w-[26px] h-[26px] rounded-full bg-accent-tint text-accent flex items-center justify-center text-xs font-semibold"
            title={`${auth.session?.username ?? "未登录"}（${
              auth.session?.role === "admin" ? "管理员" : "项目管理"
            }）`}
          >
            {auth.session?.username?.[0]?.toUpperCase() ?? "M"}
          </span>
          {renderThemeSwitch(true)}
          <button
            type="button"
            onClick={handleLogout}
            className="w-[30px] h-[30px] flex items-center justify-center rounded-md text-mute hover:text-ink hover:bg-secondary-bg transition-colors"
            aria-label="退出登录"
            title="退出登录"
          >
            <LogOut className="w-4 h-4" strokeWidth={1.5} />
          </button>
        </div>
      ) : (
        <div className="mt-auto pt-3 border-t border-hairline px-1 flex flex-col gap-1.5">
          <div className="flex items-center gap-2.5 h-10 px-1">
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
          </div>
          <div className="flex items-center justify-between">
            {renderThemeSwitch(false)}
            <button
              type="button"
              onClick={handleLogout}
              className="w-[30px] h-[30px] flex items-center justify-center rounded-md text-mute hover:text-ink hover:bg-secondary-bg transition-colors"
              aria-label="退出登录"
              title="退出登录"
            >
              <LogOut className="w-4 h-4" strokeWidth={1.5} />
            </button>
          </div>
        </div>
      )}
    </>
  );

  return (
    <div className="flex h-screen overflow-hidden bg-surface-soft">
      {/* 桌面侧栏：208px 展开 / 64px 折叠 */}
      <aside
        className={[
          "hidden lg:flex flex-col flex-shrink-0 pt-3.5 pb-3",
          "transition-[width] duration-200 motion-reduce:transition-none",
          navCollapsed ? "w-16 px-2" : "w-[208px] px-3",
        ].join(" ")}
        aria-label="侧边导航"
      >
        {renderSidebarInner(navCollapsed)}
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
                className="w-8 h-8 flex items-center justify-center rounded-md text-mute hover:text-ink hover:bg-secondary-bg"
                onClick={() => setMenuOpen(false)}
                aria-label="关闭菜单"
              >
                <X className="w-4 h-4" />
              </button>
            </div>
            {renderSidebarInner(false, false)}
          </aside>
        </>
      )}

      {/* 主列：顶栏 + 工作区 */}
      <div className="flex min-w-0 flex-1 flex-col">
        <header className="flex h-14 items-center gap-3 pl-3 pr-4 flex-shrink-0">
          <button
            type="button"
            className="w-8 h-8 flex items-center justify-center rounded-md text-mute hover:text-ink hover:bg-secondary-bg lg:hidden"
            onClick={() => setMenuOpen(true)}
            aria-label="打开菜单"
          >
            <Menu className="w-[18px] h-[18px]" strokeWidth={1.5} />
          </button>

          {location.pathname !== "/search" ? (
          <div
            className="relative flex-1 max-w-[460px] mx-auto"
            onBlur={(e) => {
              if (!e.currentTarget.contains(e.relatedTarget as Node | null)) setRecentsOpen(false);
            }}
          >
            <form onSubmit={handleSubmit} role="search" aria-label="顶栏搜索">
              <div className="relative flex items-center">
                <Search className="absolute left-3 w-4 h-4 text-ash pointer-events-none" strokeWidth={1.5} />
                <input
                  ref={searchInputRef}
                  type="search"
                  value={input}
                  onChange={(e) => setInput(e.target.value)}
                  onFocus={() => {
                    const items = loadRecentSearches();
                    setRecents(items);
                    setRecentsOpen(items.length > 0);
                  }}
                  onKeyDown={(e) => {
                    if (e.key === "Escape") setRecentsOpen(false);
                  }}
                  placeholder="搜索照片、人物、地点或标签…"
                  className={[
                    "w-full h-9 pl-9 pr-12 rounded-md bg-canvas text-body-sm text-ink",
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
            {recentsOpen && recents.length > 0 && (
              <div className="absolute left-0 right-0 top-full mt-1 z-30 rounded-lg border border-hairline bg-canvas shadow-lg py-1">
                <div className="flex items-center justify-between px-3 py-1">
                  <span className="text-caption-md text-ash">最近搜索</span>
                  <button
                    type="button"
                    className="text-caption-sm text-mute hover:text-ink"
                    onClick={() => {
                      setRecents(clearRecentSearches());
                      setRecentsOpen(false);
                    }}
                  >
                    清空
                  </button>
                </div>
                <ul>
                  {recents.map((item) => (
                    <li key={item} className="group flex items-center">
                      <button
                        type="button"
                        className="flex-1 min-w-0 text-left px-3 py-1.5 text-body-sm text-ink hover:bg-secondary-bg truncate"
                        onMouseDown={(e) => {
                          e.preventDefault();
                          handleRecentSelect(item);
                        }}
                      >
                        {item}
                      </button>
                      <button
                        type="button"
                        className="mr-2 w-6 h-6 flex items-center justify-center rounded-full text-ash hover:text-ink hover:bg-secondary-bg opacity-0 group-hover:opacity-100 focus:opacity-100"
                        aria-label={`删除最近搜索 ${item}`}
                        onMouseDown={(e) => {
                          e.preventDefault();
                          setRecents(removeRecentSearch(item, recents));
                        }}
                      >
                        <X className="w-3.5 h-3.5" />
                      </button>
                    </li>
                  ))}
                </ul>
              </div>
            )}
            </div>
          ) : (
            <div className="flex-1" aria-hidden="true" />
          )}
        </header>

        <main className="min-h-0 flex-1 overflow-hidden">{children}</main>
      </div>
    </div>
  );
}
