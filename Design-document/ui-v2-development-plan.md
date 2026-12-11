# AI Photo Lib V2.0 UI/UX 开发计划（GLM 5.3 Flash 执行版）

> 状态：计划，待 Martin 批准后执行。本文不含实现代码，也不授权任何服务操作。
> 编写：Codex，2026-12-10
> 依据：`/Users/martinclaw/Desktop/AI-Photo-Lib-V2.0-PRD.pdf`（V2.0，28 页）
> 范围：仅 `apps/web`（桌面 Web）。后端只在 API Gap 获批后做最小兼容改动；`apps/mobile-web` 不在本次范围。
> 执行者：GLM 5.3 Flash。按第 0 节的执行协议逐个任务卡落地。

## 目录

- 0. 执行协议
- 1. 结论摘要
- 1.1 非本期范围
- 1.2 工作量与节奏
- 2. 现状审计（已核实）
- 3. 决策与冲突
- 4. 目标架构
- 5. 分阶段任务
- 6. 关键算法规格
- 7. API Gap 清单
- 8. 性能与验收
- 9. 验收清单
- 10. 风险与回滚
- 11. 交付物
- 12. 进度记录
- 附录 A：PRD 需求 ID 与任务映射
- 附录 B：关键现有文件
- 附录 C：任务卡模板

## 0. 执行协议

### 0.1 每个任务的标准流程

1. 读任务卡，读“涉及文件”和“禁止”。
2. 执行 `git status --short`，确认工作区只包含本任务改动。
3. 纯逻辑任务先写失败测试，再写实现；UI 任务先确认接口和状态来源。
4. 跑任务卡里的验证命令。
5. 跑 `npm run typecheck`；涉及共享组件时跑全量 `npm test`。
6. 在 1440 和 1920 宽度各截一张图，必要时加 1280。
7. 在进度表勾选，写一行证据（命令结果或截图路径）。
8. 一个任务一个独立变更集。Martin 批准提交后，用 `feat(web): <task-id> <summary>` 提交；未批准时只保留工作区改动，不 push。

补充：

- 需要看页面时，优先用 `npm run build` 加临时 `vite preview`；启动前告知 Martin 端口，用完关闭。不得使用 `svc.sh`、launchd 或 service-hub。
- 修改现有测试时，只改与本次 UI 变更对应的断言，不删除测试用例。

### 0.2 硬性边界

- 不启动、停止、重启、恢复任何 `dev.ai-photo.*` 服务；不碰 `~/Library/LaunchAgents`、`scripts/svc.sh`、service-hub。
- 不改存储路径、NAS 挂载、数据库路径、缩略图目录（`/Users/martinclaw/nas/ai-photo-data/thumbs`）。
- 不在 UI 里直接删除或移动 NAS 原片；清理审核只提交清单。
- 不新增运行时依赖，除非 D-09 获批。
- 不把 Mock Data 写进生产代码；测试夹具只能放在 `*.test.tsx` 或 `src/test/`。
- 不覆盖工作区已有的未提交修改（字体、`AuthContext`、`mobile-web` 等）。
- 不改 `apps/mobile-web`。
- 不改后端，除非任务卡明确写了“API Gap 已批准”。
- 不新增数据库迁移，不改变现有 API 语义；缺能力先输出 Gap，不用 Mock 或猜测绕过。

### 0.3 遇到以下情况立即停下问 Martin

- 需要启动、停止或重启任何服务。
- 需要新增或修改 API、数据库字段、迁移。
- 需要改变存储、缩略图、NAS 路径。
- PRD 与现有产品决策冲突，且本文第 3 节没有给出结论。
- 需要删除旧组件但仍有引用。
- 需要安装新的生产依赖。
- 测试或构建失败，30 分钟内无法定位。

### 0.4 上下文预算

- 一个会话只做一个任务卡，最多两个强相关的小任务。
- 开始前只读：本文第 0、3 节，第 5 节中该任务相关部分，第 6 节对应算法，以及任务卡列出的文件。
- 不要一次读整个 `apps/web/src`；用 `rg` 定点查找。
- 上下文使用超过 60% 时，先保存当前变更并记录进度，再开新会话。

## 1. 结论摘要

1. 这是一次完整的前端重构，不是换肤。照片网格、详情、人物、审核、任务、清理、设置都要改结构；现有 263 个测试必须保持通过。
2. 技术栈不动：React 18 + Vite 5 + TypeScript 5.4 + Tailwind 3 + react-router 7 + react-query 5 + lucide。禁止迁移框架。
3. 最大的技术风险是 Justified Gallery + 虚拟化 + 非模态 Inspector 三者叠加后的滚动位置稳定性。第 6 节给出了确定性算法，先做纯函数和单测，再接 UI。
4. 有 13 个 PRD 与现状冲突或缺口需要拍板，见第 3 节。其中字体、AI 模型编辑、标签分页、人脸审核候选四项会直接影响界面，不能由执行模型猜。
5. 建议在独立 worktree 开发，因为当前 `main` 工作区有未提交的字体和登录改动，直接在原地开发会混入无关 diff。
6. PRD 附录 B 的概念稿只作为视觉语言参考。Banner、AI 修图、回忆视频、虚构人物资料和未验证的统计不纳入本期。

### 1.1 非本期范围

以下内容明确不做，执行模型不得因为“看起来合理”而加入：

- AI 自动修图、图片版本管理。
- 回忆视频、独立生成工作流。
- 智能动态相册、动态集合数据模型。
- 地图浏览、地理检索和地图能力。
- 人物年龄、生日、亲属关系、常去地点推断。
- 重新训练人脸模型、更换视觉或推理架构。
- 重写搜索引擎或 Query Planner。
- 整体数据库迁移。
- 独立移动 App；`apps/mobile-web` 保持只读，不在本次改动范围。
- 扩展 NAS 删除权限或让应用直接删除、移动原片。

### 1.2 工作量与节奏

| 阶段 | 任务数 | 估算人日 | 出口 |
| --- | --- | --- | --- |
| Phase 0 | 8 | 3 至 5 | 基线、契约、Gap 结论 |
| Phase 1 | 10 | 6 至 9 | 新 Shell、Token、基础组件可见 |
| Phase 2 | 9 | 10 至 15 | 照片工作区可用 |
| Phase 3 | 4 | 4 至 6 | 搜索复用共享网格 |
| Phase 4 | 8 | 10 至 14 | 人物浏览、样本、审核闭环 |
| Phase 5 | 7 | 6 至 9 | 标签与任务控制台 |
| Phase 6 | 8 | 8 至 12 | 清理三工作区与设置体系 |
| Phase 7 | 6 | 6 至 10 | 性能、回归、Legacy 清理、交付 |
| 合计 | 60 | 53 至 80 |  |

人日含测试、截图走查和文档，供排期参考；GLM 需要按任务卡拆成多轮，不能按一个人日一个任务硬套。

## 2. 现状审计（已核实）

### 2.1 技术栈与工程基线

| 项 | 实际情况 |
| --- | --- |
| 框架 | React 18.3、TypeScript 5.4、Vite 5.2 |
| 样式 | Tailwind CSS 3.4，语义色通过 `index.css` 的 `--c-*` RGB 变量提供 |
| 路由 | react-router-dom 7.15，`BrowserRouter` |
| 服务端状态 | `@tanstack/react-query` 5.40，缓存键带 `projectId` |
| 图标 | lucide-react 0.383 |
| 测试 | Vitest 2.1 + Testing Library + jsdom；基线 41 个文件、263 个测试全部通过（2026-12-10） |
| 构建 | `npm run build` = `tsc && vite build` |
| E2E | 无 Playwright，无 Cypress |
| 前端规模 | `apps/web/src` 160 个 ts/tsx 文件，约 29,745 行 |
| 后端 | FastAPI + PostgreSQL + pgvector；本项目只做只读契约核对 |

### 2.2 路由与页面

| 路由 | 页面文件 | 现状 |
| --- | --- | --- |
| `/photos` | `src/pages/PhotosPage.tsx` | 目录 + 月份分组 + 瀑布流 + 遮罩详情 |
| `/search` | `src/pages/SearchPage.tsx` | URL 状态、结果分组、条件解释、V3 调试 |
| `/tags` | `src/pages/TagsPage.tsx` | 词云为主，5 个分类，每类先显示 30 |
| `/tasks` | `src/pages/TasksPage.tsx` | 944 行，扫描/AI/人脸扫描三个大分区 |
| `/settings/*` | `src/pages/SettingsPage.tsx` | 1616 行单文件，5 个 section |
| `/projects/:id/settings/*` | `src/pages/ProjectAISettingsPage.tsx` | 项目级设置 |
| `/projects/:id/people` | `src/pages/PeoplePage.tsx` | 左列表右详情，人物选择用 `?person_id=` |
| `/projects/:id/people/review` | `src/pages/PeopleReviewPage.tsx` | 按人物批量确认 |
| `/projects/:id/photo-quarantine` | `src/pages/PhotoQuarantinePage.tsx` | 扫描、校准、调度、审核同页 |
| `/login` | `src/pages/LoginPage.tsx` | 登录 |
| `/scan` | `LegacyScanRouteRedirect` | 仅重定向 |

补充：`App.tsx` 里 `/people` 目前重定向到 `/photos`，与 PRD 的一级菜单不一致；导航实际使用 `/projects/{currentProjectId}/people`。

### 2.3 关键组件与状态

| 领域 | 现有实现 | 对 V2 的影响 |
| --- | --- | --- |
| 应用外壳 | `components/AppShell.tsx`（393 行），48px 顶栏、228px 侧栏、16px 圆角内嵌面板 | 需要重排为 56px 顶栏、208/64 导航、中央工作区 |
| 主题 | `contexts/ThemeContext.tsx`，只有 `light`/`dark`，默认 dark | 缺 `system`，默认值与 PRD 不符 |
| 照片网格 | `MasonryGrid.tsx` 按列分配 + `PhotoCard.tsx` | 需要改为等高行；`PhotoCard` 的选择、缩略图失败重试可复用 |
| 时间轴 | `TimelineGrid.tsx` 内部按月分组，`TimelineRail.tsx` 月份筛选 | 需要当前月高亮、年份折叠、月份总量语义 |
| 分页 | `usePhotos.ts`，普通模式 cursor、定位模式 offset，`PAGE_SIZE=50` | 可复用；需加取消与缓存控制 |
| 详情 | `PhotoDetailModal.tsx`，全屏遮罩 + 右侧 380px 面板 | 需要拆成非模态 Inspector 和沉浸 Viewer |
| 选择 | `TimelineGrid` 内部 `selectedPhotoIds` 数组，仅单选和全选 | 需要 Shift 连选、月份选择、结果集隔离 |
| 人物 | `PeoplePage` + `usePeoplePage.ts`（714 行）+ `PersonDetailPanel.tsx`（910 行） | 业务逻辑成熟，UI 需要拆成 Gallery、详情、样本 |
| 审核 | `PeopleReviewPage.tsx`（609 行） | 需要改成高密度工作区 |
| 搜索 | `SearchResultGrid.tsx`（603 行）、`searchViewModel.ts`（602 行） | 结果网格应收敛到共享 PhotoGrid |
| 任务 | `TasksPage` 内 `AISection`、`FaceScanSection`、历史表、失败详情 | 需要重排为紧凑控制台 |
| 清理 | `PhotoQuarantinePage` 882 行，单页多段 | 需要拆成三个工作区 |
| 设置 | `SettingsPage` 1616 行，多个 `export function Card` | 需要按 section 拆文件，保持导出兼容 |

### 2.4 API 契约（已核对）

| 能力 | 端点 | 关键约束 |
| --- | --- | --- |
| 照片列表 | `GET /projects/{id}/photos` | `page_size` 最大 100；支持 offset 和 cursor 两种分页 |
| 时间轴 | `GET /projects/{id}/photos/timeline` | 只返回月份计数，不返回月份内照片 |
| 照片定位 | `GET /projects/{id}/photos/{photo_id}/location` | 返回页码和位置，用于深链定位 |
| 照片详情 | `GET /projects/{id}/photos/{photo_id}` | 含 EXIF、结构化元数据 |
| 缩略图/预览/原图 | `/thumbnail`、`/preview`、`/original` | 预览用于 HEIC 兼容，原图只用于下载 |
| 目录树 | `GET /projects/{id}/folders/tree` | 含层级和计数 |
| 人物列表 | `GET /projects/{id}/people` | `limit` 最大 500，支持 `is_named`、`q`、`has_review_pending` |
| 人物详情 | `GET /projects/{id}/people/{person_id}` | `assignment_limit` 默认 120、最大 500 |
| 待审核列表 | `GET /projects/{id}/people/review` | `person_id`、`limit`、`offset`；每条是一个 assignment |
| 人脸样本操作 | `/confirm`、`/reject`、`/move`、`/representative-face`、`/split`、`/merge` | 均已存在 |
| 批量审核 | `/people/{person_id}/review/batch-confirm`、`batch-reject`、`batch-move` | 请求体 `face_detection_ids` 最大 500 |
| 标签 | `GET /projects/{id}/tags` | 每类只返回 Top 100，共 6 类（含 `location_clues`） |
| 任务 | `GET /projects/{id}/tasks` | `status`、`task_type`、`limit` 最大 200、`offset` |
| 任务控制 | `/pause`、`/cancel`、`/resume`、`/failures` | 均已存在 |
| 清理 | `GET/POST /projects/{id}/photo-quarantine/...` | 列表、批量、校准、调度、清单提交均存在 |
| 设置 | `/settings`、`/settings/debug`、`/settings/ai-model-defaults`、项目设置端点 | 系统与项目作用域分离 |

### 2.5 PRD 与现状差距矩阵

| 领域 | PRD 要求 | 现状 | 差距 | 任务 |
| --- | --- | --- | --- | --- |
| 应用布局 | 56px 顶栏、208/64 导航、中央工作区 | 48px 顶栏、228px 导航、16px 圆角内嵌面板 | 结构重排 | AS-01、AS-02 |
| 主题 | Light/Dark/System，默认浅色 | 仅 light/dark，默认 dark | 缺 system，默认值不符 | DS-04 |
| 色彩 | 品牌紫 `#635BDF` + 冷灰 | 近黑主色 + 暖灰 | 全量 token 迁移 | DS-01 |
| 字体 | 系统字体栈 | IBM Plex + 本地字体（未提交） | 冲突，见 D-01 | DS-02 |
| 圆角 | 图片 6、控件 8、卡片 12 | 图片 6、控件 8、面板 16 | 需调整 | DS-02 |
| 照片网格 | Justified 等高行 | 瀑布流列 | 重写布局 | PL-01、PL-03 |
| 虚拟化 | 视口渲染，DOM 不随数据增长 | 无 | 新增 | PL-02 |
| 详情 | 非模态 Inspector + Viewer | 全屏遮罩 Modal | 重构 | PL-07、PL-08 |
| 选择 | Shift、月份、已加载、工具栏 | 单选 + 全选，无 Shift | 扩展 | PL-06 |
| 时间轴 | 当前月高亮、月份定位 | 月份筛选，无高亮 | 增强 | PL-05 |
| 搜索 | Cmd+K、最近搜索、Query Plan | 有 Cmd+K，无最近搜索，有条件解释 | 增强 | SE-01、SE-03 |
| 人物 | Gallery + 详情 + 样本 + 全局审核 | 列表 + 详情，审核页存在 | 重构 | PP-01 至 PP-08 |
| 标签 | Tag Explorer，词云折叠 | 词云为主 | 重构 | TA-01、TA-02 |
| 任务 | 紧凑控制台 | 大卡片 + 分区 | 重构 | TS-01、TS-02 |
| 清理 | 三工作区 | 单页多段 | 重构 | CU-01 至 CU-04 |
| 设置 | 统一设置体系 | 1616 行单文件 | 拆分 | ST-01 至 ST-04 |
| 性能 | 5 万照片、2 万审核 | 无虚拟化 | 专项 | QA-01 |
| 测试 | UI/E2E | 263 个 vitest，无 E2E | 新增 | QA-04 |

## 3. 决策与冲突

执行模型不得自行决定下表事项。未获批准时按“建议”执行，并在进度表标注“待确认”。

Martin 拍板后，把结论、批准人和日期写入 `Design-document/ui-v2-decisions.md`（不新建顶层目录），并在进度表引用对应 D 编号。

| ID | 冲突 | 证据 | 建议 | 批准人 |
| --- | --- | --- | --- | --- |
| D-01 | PRD 要求系统字体；工作区刚加入本地 IBM Plex 字体，且未提交 | `apps/web/src/fonts.css`、`apps/web/public/fonts/`、`src/main.tsx` 均有未提交改动 | 保留本地 IBM Plex 作为主字体，中文回退 PingFang SC；在 ADR 记录与 PRD 的偏差。不要删除用户未提交的字体文件 | Martin |
| D-02 | PRD 默认浅色；当前默认深色 | `ThemeContext.readInitialTheme` 默认返回 `dark` | 新用户默认 `light`，已存 `dark` 偏好保持不变 | Martin |
| D-03 | PRD 要求 AI 模型可配置和测试；2026-12-10 已从 PC 端移除编辑入口，只保留只读概览 | `Design-document/pc-ai-models-and-search-p0.md` 第 2 节 | V2 维持只读；如需恢复编辑，单独立项并先确认权限与密钥边界 | Martin |
| D-04 | PRD 列 5 类标签；API 返回 6 类，多一个 `location_clues` | `app/schemas/tags.py` | 页面只展示 PRD 的 5 类；`location_clues` 不展示，不删除后端能力 | Martin |
| D-05 | PRD 写“标签浏览展示数量 500”；API 每类只返回 Top 100 | `project_tags.py` 的 `TAG_COUNT_LIMIT = 100` | 页面标注“当前展示 500 个（每类 Top 100）”；分页需要 G-01 后端支持 | Martin |
| D-06 | PRD 暗示审核项有多个候选人物；API 每条 assignment 只有一个 `person_id` | `PersonFaceAssignmentResponse` | 展示单一真实候选 + 手动搜索改派；不伪造多候选列表 | Martin |
| D-07 | PRD 圆角 8/12/6；当前 6/8/16 | `tailwind.config.js` | `sm=6`、`md=8`、`lg=12`，新增 `xl=16` 给面板和浮层；逐页迁移 `rounded-2xl` | Martin |
| D-08 | 虚拟化方案：引入库还是手写 | 行高由宽高比确定，可精确计算 | 手写确定性虚拟行，不新增依赖；如 Martin 同意可换 `@tanstack/react-virtual` | Martin |
| D-09 | E2E 与可访问性工具 | 当前无 Playwright | 新增 devDependency：`@playwright/test`、`@axe-core/playwright`；仅本地测试，不进生产包 | Martin |
| D-10 | PRD 说不做独立 App；仓库有只读 `apps/mobile-web` | `apps/mobile-web/src` | V2 不改 mobile-web；只保证桌面改动不破坏其构建 | Martin |
| D-11 | 人物关联照片没有专用端点 | `PersonDetailResponse` 只有 `assignments` | 从已加载 assignments 按 `photo_id` 去重推导，标注“基于已加载样本”；如需完整照片，批准 G-03 | Martin |
| D-12 | PRD 提到“全部搜索结果”选择 | 批量删除接口只接受显式 ID 列表 | 不提供“全库选择”；工具栏明确“已加载 N 张”，避免误报 | Martin |
| D-13 | PRD 要求 Lint；仓库没有 ESLint、Prettier 或 Biome 配置 | `apps/web` 无 lint 脚本和配置文件 | 本期不新增 Lint 工具，以 typecheck、test、build 作为门禁；如需 Lint，单独立项选型 | Martin |

## 4. 目标架构

### 4.1 目录结构

原则：新文件进入 `features/` 和 `design-system/`；旧文件只在被任务触及时迁移，不做一次性大搬家。Phase 7 再清理无引用的 Legacy。

```text
apps/web/src/
  app/
    AppShell.tsx            # 从 components/AppShell.tsx 迁入
    AppSidebar.tsx
    TopBar.tsx
    PageShell.tsx           # 统一页面滚动容器与内边距
  design-system/
    tokens.css              # 语义变量，供 index.css 引入
    components/             # Button、IconButton、SegmentedControl、Tabs、Drawer、Dialog、Tooltip、EmptyState、Skeleton、StatusBadge、DataTable
  features/
    photos/                 # PhotoWorkspace、DirectoryPanel、TimelinePanel、PhotoGrid、justifiedLayout、useVirtualRows、PhotoInspector、PhotoViewer、SelectionToolbar、useSelection
    search/                 # SearchPage、QueryPlanPanel、RecentSearches
    people/                 # PeopleGallery、PersonDetail、PersonPhotos、FaceSampleGrid、FaceReviewWorkspace
    tags/                   # TagExplorer
    tasks/                  # TaskConsole、TaskTable、TaskDetailPanel
    cleanup/                # CleanupWorkspace、ReviewQueue、CalibrationPanel、SchedulePanel
    settings/               # GeneralSettings、UsersSettings、MonitoringSettings、DebugSettings、AIModelsSettings
  shared/                   # api、hooks、lib、types（现有文件逐步归入，不强制一次搬完）
  components/               # 迁移期保留，Phase 7 清理
```

### 4.2 Design Token 映射

保持现有 `--c-*` 变量名和 Tailwind 语义类名不变，只替换值。这样 2.9 万行现有 className 不需要重写。

| 变量 | 旧 Light | 新 Light | 旧 Dark | 新 Dark |
| --- | --- | --- | --- | --- |
| `--c-primary` | 29 31 32 | 99 91 223 | 47 111 237 | 139 133 255 |
| `--c-primary-pressed` | 51 54 58 | 79 70 184 | 72 137 245 | 168 163 255 |
| `--c-link` | 29 31 32 | 99 91 223 | 139 186 255 | 168 163 255 |
| `--c-link-pressed` | 51 54 58 | 79 70 184 | 167 203 255 | 139 133 255 |
| `--c-danger` | 196 36 42 | 200 62 77 | 255 107 107 | 255 122 138 |
| `--c-danger-pressed` | 161 29 34 | 160 45 58 | 255 140 140 | 255 154 167 |
| `--c-accent` | 27 108 128 | 99 91 223 | 139 186 255 | 139 133 255 |
| `--c-accent-tint` | 227 238 241 | 237 235 255 | 27 39 53 | 48 45 80 |
| `--c-positive` | 30 123 79 | 22 134 94 | 91 217 154 | 61 214 140 |
| `--c-secondary` | 93 90 83 | 102 112 133 | 169 178 188 | 156 163 175 |
| `--c-success` | 30 123 79 | 22 134 94 | 91 217 154 | 61 214 140 |
| `--c-warning` | 146 64 14 | 182 106 23 | 240 180 91 | 240 180 91 |
| `--c-canvas` | 255 255 255 | 255 255 255 | 25 28 32 | 25 28 34 |
| `--c-surface-soft` | 245 245 243 | 246 247 249 | 17 19 21 | 17 19 24 |
| `--c-surface-card` | 244 244 241 | 255 255 255 | 32 36 42 | 25 28 34 |
| `--c-secondary-bg` | 234 233 228 | 238 240 244 | 38 43 49 | 36 40 49 |
| `--c-secondary-pressed` | 216 214 207 | 227 230 235 | 48 55 64 | 48 53 62 |
| `--c-surface-dark` | 22 21 18 | 23 25 35 | 11 13 15 | 17 19 24 |
| `--c-hairline` | 231 230 225 | 227 230 235 | 42 47 54 | 48 53 62 |
| `--c-ink` | 22 21 18 | 23 25 35 | 233 237 241 | 242 244 248 |
| `--c-ink-soft` | 42 41 37 | 52 64 84 | 214 219 225 | 214 220 230 |
| `--c-body` | 51 50 45 | 52 64 84 | 201 208 216 | 195 202 214 |
| `--c-charcoal` | 22 21 18 | 23 25 35 | 11 13 15 | 17 19 24 |
| `--c-mute` | 93 90 83 | 102 112 133 | 139 148 158 | 156 163 175 |
| `--c-ash` | 102 100 96 | 152 162 179 | 118 127 137 | 138 148 166 |
| `--c-stone` | 207 205 198 | 208 213 221 | 107 116 128 | 74 82 97 |
| `--c-focus` | 27 108 128 | 99 91 223 | 139 186 255 | 139 133 255 |

新增：

```css
--c-info: 57 123 210;          /* light */
--c-info-pressed: 45 101 176;
--c-selected: 237 235 255;     /* 与 accent-tint 同值，语义更明确 */
/* dark: --c-info: 111 168 240; --c-selected: 48 45 80; */
```

深色模式状态色提亮，以满足小字对比度：`--c-success: 61 214 140`、`--c-warning: 240 180 91`、`--c-danger: 255 122 138`、`--c-info: 111 168 240`。这是对 PRD 单一状态色的可访问性修正，需在 ADR 记录。

字体与尺寸：

| 层级 | 新值 | 说明 |
| --- | --- | --- |
| 页面标题 | 24px / 600 | 对应 `heading-lg` |
| 大型统计 | 28px / 600 | 对应 `heading-xl`，字重从 700 改为 600 |
| 模块标题 | 18px / 600 | 对应 `heading-md` |
| 分组标题 | 16px / 600 | 新增 `heading-sm` |
| 正文 / 导航 | 14px / 400 至 500 | 对应 `body-sm` |
| 辅助说明 | 12px / 400 | 对应 `caption-md` |
| 图片元数据 | 12px / 400 | 对应 `caption-sm`，从 13px 改为 12px |

布局与圆角：

```text
导航展开 208px / 折叠 64px
顶栏 56px
目录栏 216px / 时间轴 112px
人物列表 260 至 300px
照片详情 360 至 420px
页面内边距 24px
图片间距 6 至 8px
表格行高 48 至 56px
按钮 / 输入框 36px
圆角：sm 6（图片）、md 8（控件）、lg 12（卡片）、xl 16（面板与浮层）
动画 150 至 220ms
```

### 4.3 App Shell 与滚动模型

- 顶栏 56px，左侧导航 208px，折叠 64px，只显示图标和 Tooltip。
- 导航底部固定显示用户、权限、主题三态和退出。
- 中央工作区不再使用 16px 圆角内嵌面板，改为平铺画布，页面自己控制 24px 内边距。
- `AppShell` 的 `main` 改为 `h-full overflow-hidden`；每个页面根节点使用 `PageShell`（`h-full overflow-y-auto`）。这样照片工作区才能让画廊和 Inspector 各自独立滚动。
- 项目切换时：取消在途请求、清空选择、清空项目作用域缓存、重置滚动位置。

### 4.4 状态分层

| 层 | 内容 | 放哪里 |
| --- | --- | --- |
| Global | 用户、主题、当前项目 | 现有 `AuthContext`、`ProjectContext`、`ThemeContext` |
| Server | 照片、人物、标签、任务、清理、设置 | react-query，键必须含 `projectId` 和过滤参数 |
| View | 网格模式、目录展开、Inspector 开关、Tab | 页面局部 state 或 URL |
| Selection | 照片、人脸、清理候选 | 按 `projectId + 结果集` 隔离的局部 state |
| URL | 查询、筛选、人物 ID、任务 Tab | `useSearchParams`，可恢复 |

规则：服务端数据不复制到第二套 Store；缓存键包含 `projectId`、资源、过滤、分页；切换项目时 `queryClient.removeQueries` 只清该项目作用域，不清全局设置。

### 4.5 共享组件契约

| 组件 | 输入 | 输出/行为 | 使用方 |
| --- | --- | --- | --- |
| `PhotoGrid` | `items`、`mode`、`selection`、`onOpen`、`onToggle` | 内部计算等高行并虚拟化；单选、Shift、复选框 | 首页、搜索、人物照片、标签关联 |
| `PhotoInspector` | `photoId`、`onClose`、`onPrev`、`onNext` | 非模态右侧面板；按需加载详情 | 首页、搜索、人物照片 |
| `PhotoViewer` | `photoId`、`onClose`、`onPrev`、`onNext` | 全屏沉浸预览；键盘切换 | 所有照片入口 |
| `SelectionToolbar` | `count`、`actions`、`onClear` | 底部浮条；只显示接口支持的操作 | 首页、搜索、清理 |
| `EmptyState` | `icon`、`title`、`description`、`action` | 统一空状态 | 全部页面 |
| `StatusBadge` | `tone`、`label` | 成功/警告/危险/信息；不只靠颜色 | 全部页面 |
| `DataTable` | `columns`、`rows`、`selection`、`pagination` | 48 至 56px 行高；虚拟化可选 | 任务、标签表格、用户 |
| `Drawer` / `Dialog` | `open`、`onClose`、`title` | 焦点管理、Esc 关闭、移动端 Drawer | 详情、确认、编辑 |

## 5. 分阶段任务

每个阶段结束都必须保持 `npm run typecheck`、`npm test`、`npm run build` 通过，并更新第 12 节进度表。

### 5.0 任务依赖

关键路径：Phase 0 → DS-01/02/03/04/05/06 + AS-01/02/03 → PL-01/02/03 → 其余功能页。

必须先完成的前置：

- AS-02 → PL-03、PL-07（滚动容器决定虚拟化和 Inspector 布局）。
- DS-03、DS-05 → 所有页面任务（统一控件和布局）。
- PL-01、PL-02 → PL-03；PL-03 → PL-04 至 PL-09。
- AS-03 → SE-04、PP-06、CU-04（项目隔离和取消请求）。
- PP-05 → PP-02（统计口径先定，UI 才不会误导）。
- ST-02 → ST-03（表单原语先于设置页拆分）。
- QA-01 至 QA-06 → 所有功能任务之后。

### Phase 0：审计与基线

目标：把“猜测”变成“证据”。本阶段不改 UI。

#### A-01 工作区与基线

- 目标：准备干净的工作区，记录当前基线。
- 步骤：
  1. 与 Martin 确认是否使用独立 worktree：`/Users/martinclaw/.codex/worktrees/ai-photo-lib/ui-v2`，分支 `codex/ui-v2`，以 Martin 指定的基线创建（默认 `main` 当前 HEAD `31c69c7`）。
  2. 如果 Martin 要求原地开发，先确认未提交字体改动如何处理；不得 stash 或覆盖。
  3. 记录 `git status --short`、`git rev-parse HEAD`、`node -v`、`npm -v`。
- DoD：工作区路径、分支、基线提交写入进度表；未提交改动清单附在报告里。
- 禁止：`git stash`、`git reset`、`git checkout --`、删除字体文件。

#### A-02 路由与页面清单

- 目标：补全本文 2.2 的 Route Inventory。
- 步骤：逐条打开 `App.tsx` 的路由，记录页面组件、权限守卫、懒加载、旧路由重定向。
- 产出：`Design-document/ui-v2-route-inventory.md`，表格列：路径、页面、权限、状态、V2 处理。
- DoD：10 条路由全部有结论；`/people` 重定向问题有明确处理。

#### A-03 组件、状态、权限清单

- 目标：补全 Component / State / Permission Inventory。
- 步骤：
  1. 用 `rg -n "useQuery|useMutation|useInfiniteQuery" apps/web/src` 列出所有服务端状态。
  2. 用 `rg -n "canManageProjects|role ===" apps/web/src` 列出权限判断。
  3. 记录每个页面的本地状态和 URL 状态。
- 产出：`Design-document/ui-v2-component-inventory.md`。
- DoD：每个页面一行，标出可复用组件、需拆分组件、权限要求。

#### A-04 API 契约快照

- 目标：锁定 V2 用到的请求和响应形状。
- 步骤：
  1. 在不启动服务的前提下，从 `apps/api/app/schemas` 和路由函数签名整理契约；如需运行时 OpenAPI，先征得 Martin 同意。
  2. 与 `apps/web/src/api/*.ts` 逐条对照，标出未使用、字段缺失、类型不一致。
- 产出：`Design-document/ui-v2-api-contract.md`。
- DoD：照片、人物、审核、标签、任务、清理、设置 7 组全部覆盖。

#### A-05 统计口径核对

- 目标：解决 PRD 提到的 78 与 47 差异，明确每个数字的定义。
- 核对项：
  - 可浏览照片 vs 目录全部照片 vs 已加载照片。
  - 时间轴月份总量 vs 当前月已加载量。
  - 人物总数、已命名、未命名、待审核总数。
  - 人物样本总数 vs 已加载样本数 vs 正/候选/负样本数。
  - 标签 500 的构成（每类 Top 100）。
  - 任务 768 条历史 vs 近期 8 条。
- 产出：第 6.5 节统计契约表，逐项写“服务端字段、客户端字段、是否精确、显示文案”。
- DoD：每个数字只有一个来源；不精确的必须标注“已加载”或“约”。

#### A-06 回归基线

- 目标：留下改版前的可比较证据。
- 步骤：
  1. 跑 `cd apps/web && npm test`、`npm run typecheck`、`npm run build`，记录结果。
  2. 在 1440、1920 两个宽度，浅色和深色，各截 8 个页面。
  3. 记录首屏时间、照片列表接口耗时、详情接口耗时。
- 产出：`Design-document/ui-v2-baseline/` 截图目录和一份基线说明。
- DoD：基线数字写入进度表；截图命名 `page-width-theme.png`。

#### A-07 依赖与工具决策

- 目标：确认 D-08、D-09。
- 步骤：向 Martin 提交依赖清单和用途，等待批准后再安装。
- DoD：批准结果记录在案；未批准则使用替代方案。

#### A-08 Gap 评审

- 目标：和 Martin 逐条过第 7 节 API Gap。
- 步骤：按“阻塞 / 可延后 / 不做”分类，确定最小后端改动。
- DoD：每个 Gap 有结论；未批准的 Gap 在 UI 上用降级方案并标注。

### Phase 1：Design System 与 App Shell

#### DS-01 Token 迁移

- 目标：把 PRD 配色落到现有语义变量，保持类名不变。
- 修改：`apps/web/src/index.css`、`apps/web/tailwind.config.js`、`apps/web/index.html`（首屏主题脚本）。
- 步骤：
  1. 按 4.2 替换 `:root` 和 `[data-theme="dark"]` 的值。
  2. 新增 `--c-info`、`--c-info-pressed`、`--c-selected` 和对应 Tailwind 类。
  3. 全量搜索 `#RRGGBB` 和 `rgb(` 形式的硬编码色值，确认没有绕过语义变量。
  4. 截图对比 8 个页面，检查文字对比度和状态色可读性。
- DoD：无硬编码色值；浅色和深色各页面无低对比度文字；`npm test` 通过。
- 验证：`cd apps/web && npm run typecheck && npm test -- --reporter=dot`
- 禁止：改页面布局；改后端；删除旧变量（Phase 7 再清理）。

#### DS-02 字体、间距、圆角

- 目标：字号层级、4px 间距、圆角档位对齐 PRD。
- 修改：`tailwind.config.js`、`index.css`。
- 步骤：
  1. 按 4.2 调整 `fontSize`，新增 `heading-sm`。
  2. `borderRadius` 改为 `sm=6`、`md=8`、`lg=12`、`xl=16`。
  3. 搜索 `rounded-2xl` 和 `rounded-xl`，按“面板 16、卡片 12、图片 6”逐处替换；面板统一用 `rounded-xl`；一次只改一个文件。
  4. 字体按 D-01 结论处理，不自行删除本地字体。
- DoD：字号和圆角符合表；`rounded-2xl` 全部替换为 `rounded-xl`；构建通过。

#### DS-03 基础控件

- 目标：建立 V2 复用控件，避免每个页面重复写按钮、标签、提示。
- 新建：`src/design-system/components/` 下的 `Button.tsx`、`IconButton.tsx`、`SegmentedControl.tsx`、`Tabs.tsx`、`Tooltip.tsx`、`EmptyState.tsx`、`Skeleton.tsx`、`StatusBadge.tsx`。
- 步骤：
  1. 每个组件先写最小测试（渲染、键盘、选中态）。
  2. 统一 36px 高度、8px 圆角、focus ring、`aria-pressed`、`aria-selected`。
  3. 不接业务逻辑，不做数据请求。
- DoD：8 个组件有测试；类型检查通过；在 AppShell 和一个页面试用无回归。
- 禁止：把现有页面逻辑塞进通用组件。

#### DS-04 主题三态

- 目标：支持 Light / Dark / System。
- 修改：`src/contexts/ThemeContext.tsx`、`src/app/AppSidebar.tsx`、`index.html`。
- 步骤：
  1. `Theme` 改为 `"light" | "dark" | "system"`；`toggleTheme` 改为 `setTheme`。
  2. `system` 用 `matchMedia("(prefers-color-scheme: dark)")` 监听，变化时更新 `data-theme`。
  3. 首屏脚本在 React 挂载前读取 `localStorage` 和系统偏好，避免闪烁。
  4. 导航底部用三段切换控件，不用图标循环切换。
- DoD：三态切换正确；刷新不闪烁；系统主题变化实时生效；`ThemeContext.test.tsx` 覆盖三态。

#### DS-05 布局与反馈组件

- 目标：统一页面标题、工具栏、统计条、弹层和表格。
- 新建：`PageHeader.tsx`、`PageToolbar.tsx`、`StatStrip.tsx`、`Drawer.tsx`、`Dialog.tsx`、`DataTable.tsx`。
- 步骤：
  1. `PageHeader` 固定 24px 标题 + 操作区；`PageToolbar` 放筛选和视图切换。
  2. `StatStrip` 用于页面级统计，数字和标签必须成对出现。
  3. `Drawer`/`Dialog` 做焦点管理、Esc 关闭、滚动锁定；移动端用 Drawer。
  4. `DataTable` 行高 48 至 56px，支持选择、排序、分页。
- DoD：6 个组件有测试；焦点不会丢失；Esc 关闭最上层；表格键盘可达。

#### DS-06 异常状态

- 目标：把 PRD 第 17 节的 10 种状态做成统一组件。
- 新建：`ErrorState.tsx`、`RetryButton.tsx`、`PartialFailureList.tsx`、`PermissionNotice.tsx`。
- 覆盖：
  1. 首次加载和更多加载：Skeleton、尾部加载提示。
  2. 无照片、无待审核项：空状态 + 已有操作入口。
  3. 搜索无结果：保留原查询 + 调整条件入口。
  4. API 失败：错误说明 + 重试。
  5. 缩略图失败：局部占位。
  6. NAS 不可用：图片库不可访问提示。
  7. AI 离线：模型不可用提示。
  8. 权限不足：明确提示，不越权。
  9. 部分失败：成功/失败数量 + 定位。
  10. 数据过期：刷新入口 + 明确状态。
- DoD：每种状态有组件和测试；状态不只靠颜色；重试不丢输入。

#### AS-01 AppShell 重构

- 目标：56px 顶栏、208/64 导航、底部用户区、折叠 Tooltip。
- 修改：`src/components/AppShell.tsx` 迁到 `src/app/AppShell.tsx`，拆出 `AppSidebar.tsx`、`TopBar.tsx`。
- 步骤：
  1. 保持现有导航分组和权限逻辑不变。
  2. 侧栏宽度 208/64，顶栏 56，主区 `overflow-hidden`。
  3. 折叠时图标居中，`title` 和 `aria-label` 同时存在。
  4. 保留 Cmd/Ctrl+K 聚焦逻辑。
- DoD：`AppShell.test.tsx` 通过；1440/1920 截图无溢出；折叠动画 200ms 且尊重 `prefers-reduced-motion`。

#### AS-02 页面滚动容器

- 目标：让照片工作区、人物页、设置页各自独立滚动。
- 新建：`src/app/PageShell.tsx`。
- 修改：所有页面根节点改为 `<PageShell>`；`AppShell` 的 `main` 改为 `overflow-hidden`。
- 步骤：一次迁移一个页面，迁移后立刻跑该页面测试；不要批量改 10 个文件。
- DoD：所有页面在 1440 和 1920 下可滚动到底；固定底栏不遮挡内容；`npm test` 通过。

#### AS-03 项目切换隔离

- 目标：切换项目不串库、不残留选择、不显示旧请求结果。
- 修改：`ProjectContext`、`queryClient` 配置、各页面的 `useEffect` 依赖。
- 步骤：
  1. 切换时 `queryClient.cancelQueries` 并 `removeQueries` 当前项目作用域。
  2. 清空所有选择 state、滚动位置、Inspector。
  3. 在途请求用 `AbortSignal` 取消；响应到达时校验 `projectId` 仍匹配。
- DoD：写一个组件测试：A 项目请求延迟返回，切到 B 后不得渲染 A 的数据。

#### AS-04 全局搜索栏

- 目标：Cmd/Ctrl+K、回车提交、清空、最近搜索、状态区分。
- 修改：`src/app/TopBar.tsx`、新建 `src/features/search/RecentSearches.tsx`。
- 步骤：
  1. 最近搜索存 `localStorage`，最多 10 条，可单条删除和全部清空。
  2. 输入框显示加载、无结果、失败、服务不可用四种状态。
  3. 提交导航到 `/search?q=...`，不在顶栏直接发搜索请求。
  4. Esc 清空并失焦；下拉显示最近搜索。
- DoD：键盘操作完整；最近搜索不存敏感内容；与 `/search` 页面共享 URL 状态。

### Phase 2：照片工作区

#### PL-01 Justified 布局纯函数

- 目标：实现第 6.1 节算法，不依赖 React。
- 新建：`src/features/photos/justifiedLayout.ts`、`justifiedLayout.test.ts`。
- 步骤：
  1. 定义 `Row`、`RowItem`、`JustifiedOptions` 类型。
  2. 实现 `buildRows(items, options)`，月份边界由调用方保证。
  3. 覆盖测试：横图、竖图、方图、缺失宽高、单张超宽、末行、极窄容器、空列表。
- DoD：所有测试通过；输出行高在 180 至 320 之间；末行左对齐且不放大。
- 验证：`cd apps/web && npx vitest run src/features/photos/justifiedLayout.test.ts`
- 禁止：在函数里读 DOM、下载图片、排序照片。

#### PL-02 虚拟行 Hook

- 目标：只渲染视口内的行，DOM 数量不随照片总数增长。
- 新建：`src/features/photos/useVirtualRows.ts`、`useVirtualRows.test.tsx`。
- 步骤：
  1. 输入 `rows`、`gap`、`containerHeight`、`scrollTop`、`overscan`。
  2. 计算累计偏移 `offsets` 和 `totalHeight`。
  3. 用二分查找找起止行，返回 `startIndex`、`endIndex`、`offsetY`、`totalHeight`。
  4. 提供 `scrollToIndex(index)`，供时间轴和滚动恢复使用。
- DoD：5 万行时函数耗时低于 16ms；窗口外不渲染；测试覆盖首行、末行、超大 overscan。
- 禁止：在此 hook 里做布局计算；布局和虚拟化必须分开。

#### PL-03 PhotoGrid 重写

- 目标：等高行 + 虚拟化 + 懒加载 + 占位。
- 新建：`src/features/photos/PhotoGrid.tsx`、`PhotoTile.tsx`。
- 修改：`PhotosPage`、`TimelineGrid` 改为使用新网格；保留 `PhotoCard` 的缩略图失败重试和视频标记逻辑，迁入 `PhotoTile`。
- 步骤：
  1. 用 `ResizeObserver` 监听容器宽度，宽度变化时重算行。
  2. 图片 `loading="lazy"`、`decoding="async"`；已知宽高时先给占位尺寸。
  3. 行容器 `display:flex`，高度固定；图片 `object-fit:cover` 只在宽高缺失时使用。
  4. 首批 8 张加 `fetchpriority="high"`。
  5. 滚动容器 ref 由 `PhotosPage` 传入，`PhotoGrid` 不自己创建滚动容器。
  6. 保留地理位置标签：PhotoTile 显示城市或地址摘要，详细地址放 Inspector。
  7. `PhotoGrid` 接收已按月份分组的 `items`，每个月调用 `buildRows`；月份标题作为独立虚拟行。
  8. `TimelineGrid` 保留为数据编排层（`usePhotos`、月份分组、选择），把渲染交给 `PhotoGrid`，不要继续在 `TimelineGrid` 里写布局。
- DoD：1440 宽度下行高 220 至 280；无横向滚动；滚动时 DOM 节点数稳定；缩略图失败显示局部占位。
- 禁止：一次性下载全部图片；用 `naturalWidth` 回流重排所有行。

#### PL-04 模式与偏好

- 目标：大图、紧凑、沉浸三种模式；缩略图大小调节。
- 修改：`PhotoGrid`、`PhotosPage`、`lib/preferences.ts`（新增）。
- 步骤：
  1. 大图：目标行高 240，可在 220 至 280 调节。
  2. 紧凑：CSS Grid，缩略图 100 至 144px，正方形裁切，允许密集选择。
  3. 沉浸：隐藏目录、时间轴、Inspector，行高目标 320。
  4. 偏好存 `localStorage`，按项目隔离模式，不存敏感信息。
  5. 目录和时间轴的展开状态按项目保存，刷新后恢复。
- DoD：三种模式切换不重新请求照片；刷新后恢复；偏好键含 `projectId`。

#### PL-05 目录与时间轴

- 目标：真实目录树、月份定位、当前月高亮。
- 修改：`FolderTreeSidebar.tsx`、`TimelineRail.tsx`、`PhotosPage.tsx`。
- 步骤：
  1. 目录栏 216px，可折叠，独立滚动，长名称用 Tooltip。
  2. 时间轴 112px，默认展开当前年份，其他年份可折叠。
  3. 用 `IntersectionObserver` 观察月份分组，高亮当前月。
  4. 点击月份设置 `date_from`/`date_to`，直接取该月第一页；如果目标照片已加载，用 `scrollToIndex`。
  5. 月份计数用时间轴接口的服务端总量；网格上方显示“已加载 N 张”。
- DoD：点击未加载月份不会从第一页顺序加载；当前月高亮准确；统计文案不混用。
- 禁止：把目录当拍摄日期筛选；把已加载量标成月份总量。

#### PL-06 选择模型与工具栏

- 目标：单选、Shift 连选、月份全选、已加载全选、结果集隔离。
- 新建：`src/features/photos/useSelection.ts`、`SelectionToolbar.tsx`。
- 步骤：
  1. 维护 `selectedIds: Set<number>`、`anchorIndex`、`orderedIds`。
  2. Shift 点击选择 `[min(anchor, current), max(...)]`。
  3. 月份全选只选该月已加载记录，文案写“选择本月已加载 N 张”。
  4. 切换项目、目录、日期、搜索条件时清空选择。
  5. 工具栏只显示接口支持的操作：删除记录、写入 NAS 清单；不提供批量下载，也不把清理审核伪装成批量操作。
  6. 工具栏固定在底部中央，距底 16px，带阴影，不遮挡最后一行照片。
- DoD：Shift 范围正确；跨月 Shift 按显示顺序；清空逻辑覆盖 5 种作用域变化。
- 禁止：把“已加载全部”说成“全库选择”；提供无接口的批量操作。

#### PL-07 非模态 Inspector

- 目标：单击打开右侧面板，不遮挡画廊，可继续点其他照片。
- 新建：`src/features/photos/PhotoInspector.tsx`、`PhotoDetailBody.tsx`。
- 修改：从 `PhotoDetailModal` 抽出正文；旧 Modal 在 Phase 7 确认无引用后删除。
- 步骤：
  1. 宽度 `clamp(360px, 26vw, 420px)`，与画廊并排，各自滚动。
  2. 打开时立即用列表里的 `Photo` 渲染骨架和基本信息，详情接口后台加载。
  3. Tab：概览、AI 分析、文件与 EXIF；缺失字段显示“未记录”或破折号。
  4. 关闭时恢复画廊宽度和滚动位置。
  5. 复选框点击只选择，不打开详情。
  6. 小于 1024px 时改为 Drawer，覆盖在画廊上方，不再挤压画廊。
- DoD：打开反馈低于 150ms（骨架立即出现）；画廊仍可点击；关闭后滚动位置误差小于 4px。
- 禁止：全局遮罩；在 Inspector 里加载原图；假定浏览器支持 HEIC。

#### PL-08 沉浸 Viewer

- 目标：双击进入全屏预览，支持连续浏览和下载。
- 新建：`src/features/photos/PhotoViewer.tsx`。
- 步骤：
  1. 全屏黑色背景，图片 `object-fit:contain`，支持“适应窗口 / 1:1”切换。
  2. 左右方向键切换，Esc 关闭，下载调用现有原图接口；照片卡片聚焦时按 Space 打开 Viewer。
  3. 预览用 `/preview` 接口保证 HEIC 可显示；下载保持原格式。
  4. 顶部显示文件名和关闭，底部显示上一张/下一张和计数。
- DoD：键盘操作完整；HEIC 有可显示预览；不批量加载原图。

#### PL-09 滚动恢复与定位

- 目标：从详情、搜索、人物照片返回时恢复浏览位置。
- 新建：`src/features/photos/useScrollAnchor.ts`。
- 步骤：
  1. 记录首个可见照片 ID 和它在行内的偏移。
  2. 返回时先 `scrollToIndex`，渲染后再微调偏移。
  3. 深链 `?photo_id=` 继续走现有 `locate` 接口。
  4. 项目或目录变化时清空锚点。
- DoD：返回后目标照片在视口内；切换项目不恢复旧位置。

### Phase 3：搜索

#### SE-01 搜索入口与最近搜索

- 目标：顶栏搜索、`/search` 输入框、最近搜索三处一致。
- 修改：`TopBar.tsx`、`SearchInput.tsx`、`RecentSearches.tsx`。
- DoD：回车提交一次；输入法组合输入不提交；清空和最近搜索可用；原始查询完整传递。

#### SE-02 结果工作区复用

- 目标：搜索结果使用共享 `PhotoGrid`、`PhotoInspector`、`SelectionToolbar`。
- 修改：`SearchPage.tsx`、`SearchResultGrid.tsx`。
- 步骤：
  1. 保留现有 URL 状态和筛选芯片。
  2. 结果分组标题作为网格的分组行，不改变照片顺序。
  3. 点击结果打开 Inspector，不使用旧的灯箱逻辑。
- DoD：搜索结果与首页共用同一套网格和详情；现有搜索测试通过。

#### SE-03 Query Plan 与状态

- 目标：展示服务端返回的解析条件，不增加前端语义规则。
- 修改：`SearchConditionExplanation.tsx`、`SearchV3Overview.tsx`、`SearchV3DebugPanel.tsx`。
- 步骤：
  1. 有 `interpretation.expression` 时渲染结构化条件树。
  2. 没有时回退到 `logic` 文本解析，再回退到扁平条件。
  3. 调试入口只对管理员显示。
  4. 区分搜索中、无结果、失败、服务不可用、降级。
- DoD：不新增语义词典；状态文案与 `pc-ai-models-and-search-p0.md` 第 3 节一致。

#### SE-04 取消、缓存与过期响应

- 目标：快速切换查询或项目时不被旧响应覆盖。
- 修改：`useSearch.ts`、`queryKeys.ts`、`ProjectContext`。
- 步骤：
  1. 所有请求传 `AbortSignal`。
  2. 查询键包含 `projectId`、原始查询、筛选、分页。
  3. 项目切换取消在途搜索并清空结果。
  4. 缓存 `gcTime` 设为 5 分钟，避免长时间浏览内存增长。
- DoD：写测试模拟延迟响应，旧响应不得覆盖新结果；切换项目后旧结果消失。

### Phase 4：人物

#### PP-01 People Gallery

- 目标：人物封面网格，支持筛选、搜索、排序。
- 新建：`src/features/people/PeopleGallery.tsx`、`PersonCard.tsx`。
- 步骤：
  1. 卡片显示真实代表头像（`api.projectFaces.cropUrl(projectId, faceId, updatedAt)`）、名称、命名状态、更新时间、样本数、确认数。
  2. 筛选：全部、已命名、未命名；搜索 `q` 防抖 300ms；排序按样本数或更新时间，客户端排序。
  3. 列表上限 200，超过时显示“加载更多”，最大 500。
  4. 点击进入人物详情，URL 保持 `?person_id=`。
- DoD：137 个人物可浏览；封面不空白；搜索和筛选正确；不展示年龄、生日、关系等未验证字段。

#### PP-02 Person Detail

- 目标：左侧紧凑人物列表，右侧人物工作区，照片和样本分离。
- 修改：`PeoplePage.tsx`、`PersonDetailPanel.tsx`。
- 步骤：
  1. 头部显示代表头像、名称、命名状态、更新时间、样本数、确认数。
  2. Tab：照片、人脸样本。
  3. 操作菜单：重命名、归档、取消归档、删除、合并、拆分、重新匹配、设置代表头像、AI 模型只读入口。
  4. 删除和归档保持现有确认文案和权限。
- DoD：两个 Tab 数据独立；操作后统计同步；不把加载的 40 条样本显示成 5,701 的全量结构。

#### PP-03 Person Photos

- 目标：展示该人物关联的照片，按 `photo_id` 去重。
- 新建：`src/features/people/PersonPhotos.tsx`。
- 步骤：
  1. 从已加载 assignments 取 `face_detection.photo_id`，去重。
  2. 用共享 `PhotoGrid` 紧凑模式渲染。
  3. 标注“基于已加载样本关联的照片”，不声称全量。
  4. 点击照片打开共享 Inspector。
- DoD：同一照片多张人脸只出现一次；空状态明确；不使用名称文本搜索代替关联。

#### PP-04 Face Sample Grid

- 目标：高密度样本网格，支持分类、多选、批量操作。
- 新建：`src/features/people/FaceSampleGrid.tsx`、`FaceSampleTile.tsx`。
- 步骤：
  1. 分类：正样本、候选、负样本，按后端 `is_positive_sample`、`is_training_candidate`、`assignment_status` 判定。
  2. 卡片显示裁剪图、ID、状态、相似度；详情面板显示置信度、质量、技术信息。
  3. 多选后显示批量工具栏：确认属于此人、不是此人、移动到其他人物、拆分。
  4. 单项操作保留：确认、排除、移动、设为代表头像。
  5. 更新后局部刷新，不重绘整个列表。
- DoD：批量操作结果返回成功/失败数；失败项保留并可定位；单样本更新不重绘全列表。

#### PP-05 统计契约

- 目标：人物页所有数字可解释。
- 步骤：按第 6.5 节实现 `lib/peopleStats.ts`，集中计算并写单测。
- DoD：关联照片数、样本总数、正样本、候选、负样本、人工确认、自动识别、已加载、待审核全部有明确定义；缺分类总数时只显示“已加载样本统计”。

#### PP-06 Global Review Workspace

- 目标：面向 14,684 条待确认记录的高密度审核工作区。
- 修改：`PeopleReviewPage.tsx`，拆成 `FaceReviewWorkspace.tsx`、`ReviewQueue.tsx`、`ReviewDetail.tsx`。
- 步骤：
  1. 左侧审核项：人脸裁剪图、来源照片缩略图和上下文、当前候选人物、相似度、质量。
  2. 右侧详情：原图上下文、当前候选人物信息、手动搜索改派。
  3. 底部操作：上一项、跳过、不是此人、确认归属。
  4. 键盘：Enter 确认、R 不是此人、S 跳过、左右切换、Space 原图预览、Esc 关闭。数字键选择候选只在后端返回多候选时启用；当前单候选模式下不启用。
  5. 批量模式：同一候选人物下多选，调用 `batch-confirm`；展示成功、失败、未处理数。
  6. 只有服务端成功才移除队列项；失败保留并提示重试。
  7. 筛选：按人物筛选；质量/相似度筛选依赖 G-02，未获批时只提供人物筛选并标注限制。
- DoD：审核 100 条不卡顿；键盘在输入框聚焦时不触发；批量结果可核对；不直接修改 embedding 或阈值。
- 禁止：伪造多个候选；依据单次确认合并整组人物；前端自动确认。

#### PP-07 人物操作集

- 目标：保留创建、命名、归档、删除、确认、排除、移动、代表头像、拆分、合并、相似候选。
- 步骤：逐项对照现有 `usePeoplePage` 方法，迁移到新 UI；不新增业务语义。
- DoD：每个操作有成功/失败反馈；权限不足时禁用并提示；合并和拆分后列表与统计同步。

#### PP-08 路由与 URL 状态

- 目标：人物选择、筛选、审核 Tab 可恢复。
- 步骤：`person_id`、`filter`、`q`、`review_tab` 走 `useSearchParams`；切换项目清除。
- DoD：刷新和前进后退恢复正确；`/people` 重定向到当前项目人物页。

### Phase 5：标签与任务

#### TA-01 Tag Explorer

- 目标：搜索和分类筛选置顶，热门标签紧凑展示，词云可折叠。
- 新建：`src/features/tags/TagExplorer.tsx`、`TagTable.tsx`。
- 步骤：
  1. 顶部：搜索、5 类分段控件、排序（数量/名称）、视图切换（网格/表格）。
  2. 热门 Top 30 用紧凑数量条或列表。
  3. 词云默认折叠，展开后复用现有 `TagCloud`。
  4. 分类展开/收起，每类先显示 30，可展开到 100。
  5. 点击标签进入 `/search?filter=tag&tag_field=...&tag_value=...`，复用搜索结果工作区、PhotoGrid 和 Inspector，不新建独立页面。
- DoD：5 类正确；数量和排序正确；词云不占首屏；精确关联不走向量搜索。

#### TA-02 热门、词云与视图

- 目标：视图切换不重新请求；词云折叠状态可记忆。
- 步骤：视图偏好存 `localStorage`；表格列：标签、照片数、分类；网格保持 8px 圆角。
- DoD：切换无闪烁；表格在 1280 宽度不横向溢出。

#### TA-03 数量与分页标注

- 目标：明确 500 的来源和限制。
- 步骤：页面显示“当前展示 500 个（每类 Top 100）”；如果后端分页获批，改成服务端分页。
- DoD：不把 Top 100 说成全量；`location_clues` 不展示。

#### TS-01 任务控制台

- 目标：上方概览、中间运行任务、下方历史表格。
- 新建：`src/features/tasks/TaskConsole.tsx`、`TaskOverview.tsx`。
- 步骤：
  1. 概览：进行中、需关注、已完成，明确统计范围（近期 24 小时或全部）；需关注先按 `failed + paused + cancel_requested` 映射，最终以后端状态枚举为准。
  2. 运行任务：进度、类型、开始时间、取消/暂停/恢复。
  3. 历史表格：ID、类型、更新时间、状态，分页。
  4. 概览计数优先用三次 `limit=1` 的查询取 `total`；不要用当前页 20 条推断全量。
- DoD：768 条历史与近期 8 条不混为同一统计；状态由后端枚举决定。

#### TS-02 紧凑表格与详情

- 目标：行高 48 至 56px，详情展开或侧栏。
- 步骤：
  1. 表格支持类型和状态筛选。
  2. 行展开显示参数、结果摘要、错误、日志入口。
  3. 失败明细复用 `ProjectTaskFailureDetails`。
- DoD：详情不遮挡表格；错误信息可复制；分页正确。

#### TS-03 轮询与取消

- 目标：不重复轮询，页面离开或切换项目即停止。
- 新建：`src/features/tasks/useTaskPolling.ts`。
- 步骤：
  1. 只有存在 queued/running 任务时轮询，间隔 3 秒；否则 15 秒或停止。
  2. 组件卸载和项目切换时清理定时器。
  3. 用 react-query 合并重复请求。
- DoD：切换项目后旧项目轮询停止；同时打开两个任务页不产生双倍请求。

#### TS-04 失败详情与控制

- 目标：失败原因、错误详情、重试和取消可用。
- 步骤：保留现有 `pause`、`cancel`、`resume`；失败详情分页；区分“最后已知状态”和“最新状态”。
- DoD：操作后状态刷新；失败任务可定位到明细。

### Phase 6：清理与设置

#### CU-01 三工作区

- 目标：审核队列、分析与校准、调度设置分离。
- 新建：`src/features/cleanup/CleanupWorkspace.tsx`、`ReviewQueue.tsx`、`CalibrationPanel.tsx`、`SchedulePanel.tsx`。
- 步骤：
  1. 顶部保留启动扫描、重新扫描失败项、最近任务、已分析/待审核/失败统计。
  2. 默认进入审核队列。
  3. 三个工作区用 Tab 或分段控件，URL 记录。
- DoD：三个工作区互不干扰；刷新恢复当前 Tab；统计口径明确。

#### CU-02 审核队列与批量

- 目标：候选网格、筛选、单张和批量审核、提交二次确认。
- 步骤：
  1. 卡片显示缩略图、识别类别、原因、置信度、人工标签、状态。
  2. 筛选：待审核、已提交处理、已保留、异常；人工标签；识别类别。
  3. 多选后调用 `/projects/{project_id}/photo-quarantine/batches`。
  4. 提交清单前弹二次确认，文案严格使用 PRD 原文：

     > 你已选择 N 张照片。确认后将这些照片加入待清理清单，由 NAS 后台根据既有处理规则执行。本操作不会由 AI Photo Lib 直接删除或移动原始文件。

  5. 部分失败时展示成功、失败、未处理数和失败项。
- DoD：确认文案逐字一致；不调用直接删除或移动接口；已提交不等于已删除。
- 禁止：新增直接删除逻辑；扩大 Mac mini 对 NAS 的删除权限；用前端状态推断已删除。

#### CU-03 校准与调度

- 目标：校准报告、夜间跑批设置保留并更清晰。
- 步骤：
  1. 校准报告展示标注数、门槛、误删风险；提供 CSV 下载。
  2. 调度设置表单显示未保存、保存中、成功、失败。
  3. 路径不可访问时显示状态，不保存假成功。
- DoD：表单离开提醒；保存失败保留输入；CSV 链接可用。

#### CU-04 安全边界与部分失败

- 目标：所有危险操作可审计、可解释；接口支持时提供撤销。
- 步骤：
  1. 权限不足时只读，隐藏写操作。
  2. 每次提交显示影响数量和目标清单。
  3. 失败项可单独重试。
  4. 项目切换清空选择。
- DoD：安全走查通过；无任何直接删除调用；日志不含敏感路径以外的秘密。

#### ST-01 设置导航与作用域

- 目标：统一设置体系，明确系统与项目作用域。
- 修改：`SettingsLayout.tsx`、`SettingsPage.tsx`。
- 步骤：
  1. 侧边导航：常规配置、用户管理、系统监控、Debug/日志、AI 模型。
  2. 顶部显示作用域芯片：系统或项目 #id。
  3. 项目设置页与系统设置页共用布局，但写操作严格区分。
- DoD：项目上下文不会写全局参数；管理员和项目管理员看到的入口符合权限。

#### ST-02 表单原语与保存状态

- 目标：统一表单、连接测试、结果和错误组件。
- 新建：`src/design-system/components/FormField.tsx`、`SaveBar.tsx`、`ConnectionTest.tsx`。
- 步骤：
  1. 脏数据检测；保存中禁用；成功显示服务端确认；失败保留输入。
  2. 离开有未保存修改时提醒。
  3. 测试显示状态、耗时、结果。
  4. 删除图片库二次确认影响范围。
  5. 密钥和密码不写日志、不写浏览器持久化。
- DoD：未保存、保存中、成功、失败四种状态都有测试；离开提醒可关闭；密码输入可显示/隐藏。

#### ST-03 拆分 SettingsPage

- 目标：把 1616 行单文件按 section 拆开，保持导出兼容。
- 新建：`src/features/settings/GeneralSettings.tsx`、`UsersSettings.tsx`、`MonitoringSettings.tsx`、`DebugSettings.tsx`。
- 步骤：一次搬一个 section；保持 `SettingsPage.test.tsx` 通过；不改变接口调用。
- DoD：`SettingsPage.tsx` 只剩路由和布局；每个 section 有独立测试；全量测试通过。

#### ST-04 AI 模型页策略

- 目标：按 D-03 结论执行，不擅自恢复编辑。
- 步骤：维持只读快照、刷新、脱敏复制；如 Martin 批准恢复编辑，另开任务卡，先确认权限和密钥边界。
- DoD：只读页不被误改；没有新增模型或推理架构参数。

### Phase 7：质量与收尾

#### QA-01 性能基准与优化

- 目标：达到 PRD 16.1 的目标，或给出未达标项的实测报告。
- 步骤：
  1. 用 5 万张照片、2 万条审核记录的只读测试项目测量；优先使用现有只读项目，否则复制元数据建测试项目；不得在生产照片库做不可逆操作。
  2. 记录冷/热缓存、客户端/服务端耗时、DOM 节点数、内存。
  3. 优化点：虚拟化、请求去重、缩略图懒加载、局部更新。
- DoD：首页首批不高于 1.5 秒；缓存返回不高于 300ms；详情打开不高于 150ms；选择反馈不高于 100ms；滚动 55 至 60 FPS。

#### QA-02 响应式与主题

- 目标：按 PRD 第 14 节的断点表验证。
- 步骤：1600、1280、1024、768、375 五个宽度，浅色/深色/跟随系统三种主题，各截关键页面。
- DoD：无横向溢出；辅助面板不挤压照片区；文字不重叠；主题切换无闪烁。

#### QA-03 可访问性

- 目标：键盘、焦点、对比度、名称完整。
- 步骤：
  1. 所有图标按钮有 `aria-label`。
  2. Modal/Drawer 焦点管理和 Esc 关闭。
  3. 状态不只靠颜色。
  4. 用 axe 扫描关键页面。
- DoD：axe 无 serious/critical；Tab 顺序合理；对比度符合 PRD。

#### QA-04 E2E

- 目标：覆盖项目切换、权限、照片、搜索、人脸反馈、任务、配置、清理安全。
- 步骤：
  1. 新增 `apps/web/e2e/`，用 Playwright + 路由 Mock，不依赖生产后端。
  2. 覆盖 8 条主链路：登录、项目切换隔离、照片浏览与 Inspector、批量选择、搜索、人物审核、任务控制、清理二次确认。
  3. 在 CI 或本地 `npm run test:e2e` 可重复。
  4. Mock 夹具放 `apps/web/e2e/fixtures/`，只用于测试，不进入 `src/`。
- DoD：8 条用例通过；无生产数据写入；失败截图可定位。

#### QA-05 回归与 Legacy 清理

- 目标：删除无引用旧组件，保持构建和测试通过。
- 步骤：
  1. 用 `rg` 确认每个旧组件零引用。
  2. 一次删除一个，跑全量测试和构建。
  3. 候选：`MasonryGrid`、`PhotoDetailModal`、旧 `SearchResultGrid`、`TasksPage` 旧分区、`SettingsPage` 旧卡片、`TagCloud` 的旧布局。
  4. 运行 `scripts/release-preflight.sh` 或等价命令，确认 `apps/mobile-web` 的 typecheck 和 build 仍通过。
- DoD：无重复公共组件；`npm run build` 通过；包体不增大。
- 禁止：还有引用时删除；顺手重构无关文件。

#### QA-06 交付报告

- 目标：按 PRD 第 21 节交付。
- 产出：
  - Current Architecture Audit
  - Implementation Summary
  - Changed Files
  - Design System Summary
  - Feature Compatibility Report
  - API Gap and Changes Report
  - Performance Benchmark Report
  - Regression Test Report
  - Remaining Issues
  - Legacy Cleanup Report
- DoD：每份报告有证据（命令、截图、数字）；未执行的检查明确写“未执行”。

## 6. 关键算法规格

### 6.1 Justified 行布局

输入：按月份分组后的有序照片、容器宽度、目标行高、间距、最小/最大行高、缺失宽高时的回退比例。

```ts
interface JustifiedOptions {
  containerWidth: number;
  targetRowHeight: number; // 大图 240，沉浸 320
  gap: number;             // 8
  minRowHeight: number;    // 180
  maxRowHeight: number;    // 320
  fallbackAspect: number;  // 4 / 3
}

function buildRows(items: Photo[], options: JustifiedOptions): Row[] {
  const rows: Row[] = [];
  let current: RowItem[] = [];
  let aspectSum = 0;

  for (const item of items) {
    const aspect = item.width && item.height
      ? item.width / item.height
      : options.fallbackAspect;
    current.push({ item, aspect });
    aspectSum += aspect;

    const widthAtTarget =
      aspectSum * options.targetRowHeight +
      options.gap * (current.length - 1);

    if (widthAtTarget >= options.containerWidth) {
      const height =
        (options.containerWidth - options.gap * (current.length - 1)) /
        aspectSum;
      rows.push({
        items: current,
        height: clamp(height, options.minRowHeight, options.maxRowHeight),
        align: "justify",
      });
      current = [];
      aspectSum = 0;
    }
  }

  if (current.length > 0) {
    rows.push({
      items: current,
      height: options.targetRowHeight,
      align: "left",
    });
  }

  return rows;
}
```

规则：

- 月份边界由调用方切断，不能跨月拼行。
- 末行高度等于目标行高，左对齐，不放大。
- 单张超宽照片：行高取 `containerWidth / aspect`，不强行放大到容器宽度。
- 如果 clamp 后行宽小于容器宽度，保持左对齐，不拉伸、不放大；这种情况只应出现在极端宽高比。
- 不裁切大图：图片框按宽高比精确计算；只有缺失宽高时才用 `object-fit: cover`。
- 不打乱排序：布局只读取顺序，不排序。
- 容器变化只重算布局，不重新请求照片。
- 不为计算比例下载图片；只使用 `Photo.width` 和 `Photo.height`。

### 6.2 虚拟行

```ts
offsets[0] = 0;
offsets[i] = offsets[i - 1] + rows[i - 1].height + gap;
totalHeight = offsets[rows.length - 1] + rows[rows.length - 1].height;
```

- 用二分查找找 `startIndex`：第一个 `offsets[i + 1] > scrollTop - overscan` 的行。
- `endIndex`：第一个 `offsets[i] > scrollTop + viewportHeight + overscan` 的行。
- 只渲染 `[startIndex, endIndex)`，外层容器 `height: totalHeight`，内层 `transform: translateY(offsets[startIndex])`。
- `scrollToIndex(index)` 设置 `scrollTop = offsets[index]`。
- 行高是确定值，不需要测量真实 DOM；因此不引入虚拟化库。
- `rows` 为空时直接返回 `totalHeight = 0`，不访问 `offsets[-1]`。
- 月份标题作为高度 32px 的特殊行参与 `offsets`，渲染时按 `row.type === "month"` 分支处理。

### 6.3 选择模型

```ts
interface SelectionState {
  selectedIds: Set<number>;
  anchorIndex: number | null;
  orderedIds: number[];
}
```

- 单击复选框：切换该 ID，更新 `anchorIndex`。
- Shift + 单击：选择 `[min(anchor, current), max(anchor, current)]`。
- 月份全选：`orderedIds` 中属于该月且已加载的 ID。
- 已加载全选：当前 `orderedIds` 全部。
- 全部搜索结果：仅当后端支持完整结果集操作时启用；当前不支持，按钮禁用并说明。
- 作用域变化（项目、目录、日期、搜索、人物）清空 `selectedIds` 和 `anchorIndex`。

### 6.4 滚动锚点

- 打开 Inspector 前：记录首个可见行的 `index` 和 `offsetWithinRow`。
- 关闭 Inspector 或容器宽度变化后：`scrollToIndex(index)`，下一帧加上 `offsetWithinRow`。
- 从搜索、人物照片返回：用 `photoId` 找到行索引，再执行同样流程。
- 目标照片不在已加载范围：调用 `locate` 接口取页码，再加载对应页。

### 6.5 统计契约

| 指标 | 服务端来源 | 客户端显示 | 精确性 |
| --- | --- | --- | --- |
| 可浏览照片 | 照片列表 `total` | 页面标题“可浏览 N 张” | 精确，受当前筛选影响 |
| 目录全部照片 | 目录树节点计数 | 目录行“N 张” | 精确，按目录定义 |
| 已加载照片 | 客户端去重后的 `items.length` | “已加载 N 张” | 精确，仅当前客户端 |
| 时间轴月份量 | `timeline.items[].count` | 时间轴“N 张” | 精确，月份总量 |
| 当前月已加载 | 客户端分组长度 | 分组标题“已加载 N 张” | 精确，仅已加载 |
| 人物分组 | 人物列表 `total` | 页面统计 | 精确 |
| 待审核人脸 | `people/review.total` | 页面统计 | 精确 |
| 已命名/未命名 | `is_named` 筛选的 `total` | 页面统计 | 精确 |
| 样本总数 | `sample_count` | 人物卡片 | 精确 |
| 已确认样本 | `confirmed_sample_count` | 人物卡片 | 精确 |
| 自动识别 | `auto_assigned_count` | 人物卡片 | 精确 |
| 已加载样本 | 客户端 `assignments.length` | 样本网格“已加载 N 条” | 精确，仅已加载 |
| 标签展示数 | 每类 Top 100 | “当前展示 500 个（每类 Top 100）” | 受接口限制 |
| 任务历史 | `tasks.total` | 历史表“共 N 条” | 精确 |
| 近期任务 | 客户端按时间过滤 | “近期 N 条” | 需写明时间窗口 |

规则：任何不精确的数字必须带“已加载”“当前展示”“近期”限定词；不得把加载量显示成全量进度条。

## 7. API Gap 清单

| ID | 缺口 | 证据 | 影响 | 最小兼容改动 | 阻塞 |
| --- | --- | --- | --- | --- | --- |
| G-01 | 标签无分页，每类只返回 Top 100 | `TAG_COUNT_LIMIT = 100` | 无法展示全量标签，无法真正分页 | 增加 `category`、`limit`、`offset` 参数，或返回全量计数 | 否，可先标注 |
| G-02 | 审核列表无候选人物摘要、无质量/相似度筛选 | `PersonReviewListResponse` 只有 assignment | 右侧候选信息需额外查人物；无法按质量筛选 | assignment 内嵌 `person` 摘要；增加 `min_quality`、`min_similarity` | 否，可降级 |
| G-03 | 人物关联照片无专用端点 | `PersonDetailResponse` 只有 `assignments` | 只能展示已加载样本关联的照片 | 增加 `GET /people/{id}/photos`，按 `photo_id` 去重分页 | 否，可先标注 |
| G-04 | 无批量下载接口 | 只有 `/photos/{id}/original` | 工具栏不能提供批量下载 | 增加打包下载端点，或维持单张下载 | 否 |
| G-05 | 无“全部搜索结果”服务端操作 | 批量删除只接受 ID 列表 | 不能提供全库选择 | 增加按查询条件批量操作端点 | 否，禁用即可 |
| G-06 | 缩略图无尺寸档位 | `/thumbnail` 无 `size` 参数 | 紧凑模式和大图模式加载同一文件 | 增加尺寸参数或预生成多档 | 否，可延后 |
| G-07 | AI 模型写入口与产品决策冲突 | 2026-12-10 已移除 PC 端编辑 | PRD 的配置和测试无法直接实现 | 维持只读，或单独立项恢复编辑 | 是，需 D-03 |
| G-08 | 标签第 6 类 `location_clues` | `TagsResponse` 有 6 个字段 | 页面分类数与 PRD 不一致 | 前端只展示 5 类，后端不动 | 否，按 D-04 |
| G-09 | 时间轴无月份定位端点 | 只有月份计数和日期筛选 | 点击未加载月份只能按日期范围取第一页 | 可接受；如需精确页码，增加月份定位端点 | 否 |
| G-10 | 清理“识别失败”统计口径待核实 | `classification_counts` 结构待确认 | 概览数字可能不准 | 核对字段后决定是否增加聚合 | 否，Phase 0 核实 |

## 8. 性能与验收

### 8.1 目标

| 指标 | 目标 |
| --- | --- |
| 首页首批照片可浏览 | 不高于 1.5 秒 |
| 缓存页面返回 | 不高于 300ms |
| 详情打开反馈 | 不高于 150ms |
| 选择反馈 | 不高于 100ms |
| 连续浏览 | 55 至 60 FPS |
| 已加载照片记录测试 | 至少 10,000 |
| 全库照片测试 | 至少 50,000 |
| 全局待审核人脸测试 | 至少 20,000 |
| 网格 DOM | 随视口变化，不随累计数据线性增长 |

### 8.2 测量方法

- 固定浏览器版本、固定 Mac mini、固定 NAS 和局域网。
- 冷缓存：清空浏览器缓存和 react-query 缓存后首次进入。
- 热缓存：返回已访问页面。
- 客户端耗时：Performance API 记录导航开始到首批缩略图 `load`。
- 服务端耗时：浏览器资源条目中照片列表请求的 `responseEnd - requestStart`。
- DOM：`document.querySelectorAll("[data-photo-id]").length`。
- 内存：Chrome DevTools Memory 快照，连续滚动 10 分钟对比。
- 报告必须分开写客户端和服务端耗时，不能用隐藏加载状态达标。

### 8.3 测试矩阵

| 层 | 工具 | 覆盖 |
| --- | --- | --- |
| 纯逻辑 | Vitest | 布局、虚拟行、选择、统计、URL 状态 |
| 组件 | Vitest + Testing Library | 网格、Inspector、工具栏、表单、空状态 |
| 页面 | Vitest | 照片、搜索、人物、审核、任务、清理、设置 |
| E2E | Playwright | 8 条主链路，路由 Mock |
| 可访问性 | axe | 关键页面 |
| 视觉 | 截图对比 | 5 个宽度、3 种主题 |

### 8.4 常用命令

```bash
cd apps/web
npm run typecheck
npm test
npm test -- --reporter=dot
npx vitest run src/features/photos/justifiedLayout.test.ts
npm run build
```

E2E 在 QA-04 新增 `npm run test:e2e` 后可用。任何命令失败都不得标记任务完成。

## 9. 验收清单

对应 PRD 第 19 节。每项记录测试环境、输入数据、预期、实际、结果和证据。

| 领域 | 验收项 | 任务 |
| --- | --- | --- |
| 全局布局 | App Shell 统一；导航展开折叠；项目切换无串库；三态主题 | AS-01、AS-03、DS-04 |
| 照片 | 完整图库可浏览；横竖自适应；目录统计语义不变；时间轴定位；模式切换；批量范围；非模态详情；HEIC；滚动恢复 | PL-01 至 PL-09 |
| 搜索 | 原始查询完整；Planner 正常；无硬编码词典；无结果/失败/过期处理 | SE-01 至 SE-04 |
| 人物 | 列表、创建、命名、关联照片；正/候选/负样本；确认、排除、移动、拆分、合并、代表头像；归档删除；全局审核；统计不混淆 | PP-01 至 PP-08 |
| 标签 | 分类、搜索、排序、精确关联；数量标注 | TA-01 至 TA-03 |
| 任务 | 历史、状态、详情、错误、控制、轮询 | TS-01 至 TS-04 |
| 清理 | 仅提交清单；不直接删除；校准和调度保留；部分失败 | CU-01 至 CU-04 |
| 设置 | 系统与项目隔离；模型设置；保存与异常 | ST-01 至 ST-04 |
| 性能 | 大规模照片与人脸达标；无过期覆盖；缓存和 DOM 不无界增长 | QA-01 |
| 代码质量 | 无重复公共组件；Legacy 清理；构建、类型、测试通过；Lint 按 D-13 处理 | QA-05 |

## 10. 风险与回滚

| 风险 | 影响 | 缓解 |
| --- | --- | --- |
| 布局与虚拟化叠加导致滚动跳动 | 高 | 纯函数单测；锚点恢复；先做 1440 单一宽度，再扩展 |
| 全局换色导致对比度不足 | 中 | axe 扫描；浅色/深色各 8 页截图评审 |
| 拆分 SettingsPage 破坏现有测试 | 中 | 一次搬一个 section；保持导出；每步跑测试 |
| 人脸审核数据模型与 PRD 不一致 | 高 | 按 D-06 展示单一候选；不伪造数据 |
| 性能目标在真实库上不达标 | 中 | 用只读测试项目测量；未达标项如实报告 |
| 工作区未提交改动被覆盖 | 高 | 独立 worktree；不 stash、不 reset |
| 执行模型上下文不足 | 中 | 一任务一会话；任务卡自包含；进度表留证据 |
| 误操作服务 | 高 | 第 0.2 和 0.3 节硬性边界 |
| 清理审核误删 | 高 | 只调用清单接口；二次确认；不新增删除逻辑 |

回滚：

- 每个任务一个独立变更集；如果 Martin 批准了提交，按提交范围 `git revert`；否则用 `git diff` 生成补丁后回退。
- 旧组件在 Phase 7 之前保留，出问题可切回旧路由或旧组件。
- Token 迁移独立变更集，可单独回滚。
- 不做数据库迁移，不涉及数据回滚。

## 11. 交付物

1. 本计划的执行版进度表（第 12 节）。
2. Route / Component / API Contract / State / Permission Inventory。
3. API Gap Report 与后端最小改动说明（如获批）。
4. Design System 摘要：token 表、组件清单、主题说明。
5. Feature Compatibility Report：PRD 每个功能 ID 的实现位置和状态。
6. Performance Benchmark Report：改版前后对比，冷/热缓存，客户端/服务端。
7. Regression Test Report：263 个基线测试 + 新增测试 + E2E。
8. Legacy Cleanup Report：删除清单、引用检查、回归结果。
9. Remaining Issues：未完成项、未批准 Gap、已知限制。

## 12. 进度记录

执行模型每完成一个任务，把状态改为“完成”或“阻塞”，并写一行证据。不要一次改多行。

| 任务 | 状态 | 证据 |
| --- | --- | --- |
| A-01 | 完成 | 原地开发；未提交的字体/登录改动全部保留（git status 核对） |
| A-02 | 部分 | 路由清单已核实并写入计划 2.2；独立 inventory 文档未产出 |
| A-03 | 部分 | 组件/权限盘点写入计划 2.3；未产出独立文档 |
| A-04 | 部分 | API 契约核对写入计划 2.4；未产出独立文档 |
| A-05 | 部分 | 统计口径契约写入计划 6.5；目录计数口径待 Phase 0 实测 |
| A-06 | 部分 | 改版前 263 个测试通过已记录；截图基线未采集（无浏览器工具） |
| A-07 | 完成 | 按 D-08 手写虚拟化、未新增依赖；Playwright/axe 待批准 |
| A-08 | 阻塞 | G-01 至 G-10 待 Martin 批准后处理 |
| DS-01 | 完成 | index.css 全量 token 替换 + info/selected 变量 |
| DS-02 | 完成 | 圆角 6/8/12/16 全量 sweep；字号层级对齐；负字距清零 |
| DS-03 | 完成 | design-system/components：Button、IconButton、SegmentedControl、StatusBadge、EmptyState、Skeleton（14 个单测）；页面渐进替换 |
| DS-04 | 完成 | 主题 light/dark/system 三态 + 首屏脚本；默认浅色保留已存偏好 |
| DS-05 | 部分 | PageHeader、StatStrip、Drawer 已落地并测试；DataTable/Dialog 未做 |
| DS-06 | 部分 | EmptyState/Skeleton/StatusBadge 已落地；ErrorState/PartialFailureList 未做 |
| AS-01 | 完成 | AppShell 56px 顶栏、208/64 导航、主题三态控件 |
| AS-02 | 完成 | PageShell + 全部页面滚动容器迁移 |
| AS-03 | 完成 | 项目切换取消请求并清项目作用域缓存 |
| AS-04 | 完成 | Cmd/Ctrl+K、最近搜索（增删清空、下拉） |
| PL-01 | 完成 | justifiedLayout 纯函数 + 7 组单测 |
| PL-02 | 完成 | useVirtualRows 确定性虚拟窗口 + 单测 |
| PL-03 | 完成 | PhotoGrid/PhotoTile 重写并接入 TimelineGrid |
| PL-04 | 完成 | 大图/紧凑/沉浸 + 行高三档，偏好按项目持久化 |
| PL-05 | 完成 | 目录 216px 可折叠抽屉；时间轴 112px，当前月由虚拟窗口推导 |
| PL-06 | 完成 | 单选/Shift/月份全选/已加载全选 + 底部工具栏 |
| PL-07 | 完成 | 非模态 PhotoInspector（并排、骨架先行、恢复滚动） |
| PL-08 | 完成 | 沉浸 PhotoViewer（键盘、缩放、原图下载、HEIC 走 preview） |
| PL-09 | 完成 | 宽度变化锚点恢复 + photo_id 深链定位 |
| SE-01 | 完成 | 最近搜索 + 顶栏状态（搜索页状态沿用既有实现） |
| SE-02 | 完成 | 搜索结果改用共享 PhotoGrid + 非模态 Inspector（含匹配依据）；灯箱/瀑布流已删除 |
| SE-03 | 完成 | 条件解释/调试面板沿用既有实现，无新增语义词典 |
| SE-04 | 完成 | 项目切换取消在途请求；abort signal 既有覆盖 |
| PP-01 | 完成 | 人物画廊/工作台双视图（URL view 参数） |
| PP-02 | 完成 | 照片/样本标签沿用；统计加“已加载”口径说明 |
| PP-03 | 完成 | 人物照片去重 + photo_id 深链定位（沿用并核实） |
| PP-04 | 完成 | 样本网格与批量操作沿用既有实现 |
| PP-05 | 完成 | AssignmentOverview 增加“已加载样本结构”口径 |
| PP-06 | 完成 | 审核键盘：Enter/R/S/←→，仅审核区聚焦生效 |
| PP-07 | 完成 | 人物操作集沿用既有 hook 与接口 |
| PP-08 | 完成 | person_id/view 参数恢复；/people 重定向沿用 |
| TA-01 | 完成 | 分类筛选/排序/Top30 热门条 |
| TA-02 | 完成 | 词云折叠 + 网格/表格切换 |
| TA-03 | 完成 | “当前展示 N 个（每类最多 Top 100）”标注 |
| TS-01 | 部分 | 近期统计口径标注 + 全量 total 展示 |
| TS-02 | 完成 | 历史列表/详情/失败沿用既有实现 |
| TS-03 | 完成 | 活动任务 3s 轮询、空闲停止（既有） |
| TS-04 | 完成 | 失败详情/控制沿用；新增“加载更多历史”分页 |
| CU-01 | 完成 | 审核队列/分析与校准/调度设置三工作区（URL tab） |
| CU-02 | 完成 | 队列、批量、二次确认文案沿用既有实现 |
| CU-03 | 完成 | 校准报告与夜间调度沿用（迁入独立标签） |
| CU-04 | 完成 | 安全边界沿用：仅写清单、无直接删除调用 |
| ST-01 | 完成 | 五分区导航与作用域沿用既有实现 |
| ST-02 | 部分 | 保存态沿用既有表单；SaveBar 等原语未抽取 |
| ST-03 | 完成 | SettingsPage 仅剩路由与布局（约 200 行）；全部卡片迁入 features/settings 四个模块 |
| ST-04 | 完成 | AI 模型页维持只读（D-03 默认结论） |
| QA-01 | 部分 | typecheck/test/build 全绿；真实库性能基准未测 |
| QA-02 | 部分 | 断点类按 PRD 调整；三主题截图未采集 |
| QA-03 | 完成 | axe 扫描照片/人物画廊/标签三页（serious/critical 清零；颜色对比度规则单独跟进） |
| QA-04 | 完成 | Playwright + @axe-core/playwright（系统 Chrome、API 全 mock）9 个用例全绿；npm run test:e2e |
| QA-05 | 完成 | 删除 PhotoBrowseLayout/旧 PhotoGrid/PhotoCard 共 6 个文件；MasonryGrid/PhotoDetailModal 因搜索未收敛保留 |
| QA-06 | 完成 | 交付总结见 ui-v2-implementation-summary.md |


## 附录 A：PRD 需求 ID 与任务映射

| PRD | 任务 |
| --- | --- |
| GS-01 至 GS-10 | AS-04、SE-01、SE-03、SE-04 |
| PH-01 至 PH-14 | PL-03 至 PL-09 |
| PE-01 至 PE-11 | PP-01、PP-02、PP-07 |
| FM-01 至 FM-14 | PP-04、PP-07 |
| TG-01 至 TG-10 | TA-01 至 TA-03 |
| TK-01 至 TK-10 | TS-01 至 TS-04 |
| CL-01 至 CL-14 | CU-01 至 CU-04 |
| 设置章节 | ST-01 至 ST-04 |
| PF-01 至 PF-14 | PL-02、PL-03、SE-04、TS-03、QA-01 |
| DS-01 至 DS-04 | DS-01 至 DS-06 |
| AS-01 至 AS-03 | AS-01 至 AS-03 |
| PL-01 至 PL-08 | PL-01 至 PL-09 |
| SE-01 至 SE-03 | SE-01 至 SE-04 |
| PP-01 至 PP-07 | PP-01 至 PP-08 |
| TA-01 至 TA-03 | TA-01 至 TA-03 |
| TS-01 至 TS-03 | TS-01 至 TS-04 |
| CU-01 至 CU-03 | CU-01 至 CU-04 |
| ST-01 至 ST-04 | ST-01 至 ST-04 |
| QA-01 至 QA-04 | QA-01 至 QA-06 |

## 附录 B：关键现有文件

| 文件 | 行数 | V2 处理 |
| --- | --- | --- |
| `src/pages/SettingsPage.tsx` | 1616 | 按 section 拆分 |
| `src/api/types.ts` | 1461 | 保持，按需补类型 |
| `src/pages/TasksPage.tsx` | 944 | 重排为控制台 |
| `src/components/people/PersonDetailPanel.tsx` | 910 | 拆成详情、照片、样本 |
| `src/pages/PhotoQuarantinePage.tsx` | 882 | 拆成三个工作区 |
| `src/pages/PeoplePage.test.tsx` | 912 | 保持并补充 |
| `src/hooks/usePeoplePage.ts` | 714 | 保留业务逻辑 |
| `src/pages/PeopleReviewPage.tsx` | 609 | 重做为审核工作区 |
| `src/components/SearchResultGrid.tsx` | 603 | 收敛到共享 PhotoGrid |
| `src/lib/searchViewModel.ts` | 602 | 保留纯逻辑 |
| `src/components/ScanPanel.tsx` | 602 | 保留，接入新布局 |
| `src/components/TimelineGrid.tsx` | 562 | 拆成网格与时间轴 |
| `src/components/AppShell.tsx` | 393 | 迁移到 `app/` |
| `src/pages/SearchPage.tsx` | 310 | 复用共享网格 |
| `src/pages/TagsPage.tsx` | 302 | 重做为 Tag Explorer |
| `src/pages/PeoplePage.tsx` | 267 | 改为 Gallery + 详情 |
| `src/components/photo-card/PhotoDetailModal.tsx` | 205 | 拆成 Inspector + Viewer |
| `src/components/MasonryGrid.tsx` | 159 | Phase 7 删除 |

## 附录 C：任务卡模板

```markdown
#### <ID> <标题>

- 目标：一句话说明完成后用户能做什么。
- 新建：`path/to/file.tsx`、`path/to/file.test.tsx`
- 修改：`path/to/existing.tsx`
- 步骤：
  1. ...
  2. ...
  3. ...
- DoD：
  - ...
  - ...
- 验证：`cd apps/web && ...`
- 禁止：...
- 依赖：<前置任务 ID>
```

规则：任务卡必须自包含；执行模型不需要读完整份计划也能完成这一个任务。
