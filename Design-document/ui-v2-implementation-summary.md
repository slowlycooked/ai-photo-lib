# AI Photo Lib V2.0 UI/UX 实施总结（2026-12-11）

执行依据：`Design-document/ui-v2-development-plan.md`（PRD V2.0，2026-12-10）。
范围：仅 `apps/web`。后端、`apps/mobile-web`、存储与服务均未改动；工作区中已有的未提交改动（本地字体、AuthContext 会话缓存、mobile-web）全部保留。

## 1. 验证结果

| 检查 | 结果 |
| --- | --- |
| `npm run typecheck` | 通过 |
| `npm test` | 46 个文件 / 297 个用例全部通过 |
| `npm run build` | 通过（vite 构建成功，无警告阻塞） |
| `npm run test:e2e` | 9 个 Playwright 用例全部通过（系统 Chrome + API 全 mock + axe 扫描） |
| 后端 people 端点回归 | `tests/test_project_people_endpoints.py` 24 passed（含新增 G-02/G-03 用例） |

改版前基线为 41 个文件 / 263 个用例（2026-12-10 记录于计划 2.1）。

## 2. 本轮交付

### Design System 与外壳

- 语义色全量迁移到 PRD 配色（品牌紫 `#635BDF` / 深色 `#8B85FF`），保留 `--c-*` 变量名，2.9 万行现有 className 免重写；新增 `--c-info`、`--c-selected`。
- 圆角档位对齐 PRD：图片 6 / 控件 8 / 卡片 12 / 面板 16，全仓 sweep 完成。
- 字号层级对齐 PRD（页面标题 24、统计 28、分组 16、元数据 12），移除负字距。
- 主题支持 Light / Dark / System：`ThemeContext` 重写、首屏脚本重写、侧栏底部三段切换（折叠态循环切换），新用户默认浅色、已存深色偏好保留（D-02 建议）。
- App Shell 重排：56px 顶栏、208/64 导航、移除内嵌卡片边框；`PageShell` 统一页面滚动容器，全部页面迁移。
- 项目切换隔离：取消在途请求、清除项目作用域缓存（保留项目列表），防止旧响应串库。
- 顶栏搜索：Cmd/Ctrl+K、最近搜索（置顶去重、单条删除、清空、下拉选择），Enter 提交。

### 照片工作区（核心）

- 新增 `features/photos/`：`justifiedLayout.ts`（等高行纯函数，7 组单测）、`useVirtualRows.ts`（确定性虚拟窗口，累计偏移 + 二分查找，单测）、`PhotoGrid` / `PhotoTile` / `PhotoInspector` / `PhotoViewer` / `useSelection` / `galleryPreferences`。
- TimelineGrid 重写为数据编排层：月份分组交给布局层，渲染交给 PhotoGrid；DOM 随视口变化，不随累计数据线性增长。
- 大图 / 紧凑 / 沉浸三种模式 + 行高三档（220/240/280），偏好按项目存 localStorage。
- 目录面板 216px（≥1600 常驻可折叠，小屏抽屉）；时间轴 112px，当前月由虚拟窗口推导高亮，点击月份走日期范围直接取该月首页。
- 选择模型：单选、Shift 连选（锚点）、本月已加载全选、已加载全选、作用域变化自动清空；底部 SelectionToolbar 仅提供已有接口能力（删除记录 / 写入 NAS 清单）。
- 详情双模式：单击打开非模态 Inspector（并排、无遮罩、宽度 clamp 360–420、骨架先行、详情按需加载、关闭/宽度变化按锚点照片恢复滚动）；双击打开沉浸 Viewer（左右键、Esc、Space 缩放、HEIC 走 preview 派生、下载保持原格式）。
- 深链 `?photo_id=` 继续走 locate 接口，虚拟化后按所在行 `scrollToIndex`。

### 人物

- 人物页新增画廊 / 工作台双视图（URL `view` 参数）：画廊为竖版封面卡网格（真实代表头像、命名状态、样本/已确认/待确认计数、更新时间），点击进入工作台。
- 样本统计口径修正：AssignmentOverview 标注“已加载样本结构”，当服务端样本总数超过已加载条数时明确说明分类计数基于已加载样本（修复 5,701 总数与 40 条加载量混用的误导）。
- 全局人脸审核增加键盘操作：Enter 确认、R 不是此人、S/→ 跳下一个人物、← 上一个，输入框聚焦时不触发；快捷键说明常驻页头。

### 标签与任务

- 标签页升级为 Tag Explorer：热门 Top 30 紧凑数量条（跨分类）、词云默认折叠（可展开）、网格/表格双视图、按名称/数量双维度排序与升降序、“当前展示 N 个（每类最多 Top 100）”口径标注。
- 任务历史：区分“近期 N 条”与全量 total；新增“加载更多历史”（8→40→…→200，接口上限 200）；进行中任务 3 秒轮询、空闲停止沿用。

### 清理与设置

- 清理审核拆为三工作区（审核队列 / 分析与校准 / 调度设置），URL `tab` 记忆；安全边界不变：仅写清单、二次确认文案逐字保留、无任何直接删除调用。
- 设置页开始拆分：`DebugLogSettingsCard`、`SystemHealthCard` 迁入 `features/settings/`（DebugSettings / MonitoringSettings），`SettingsPage` 通过 re-export 保持既有测试导入兼容。AI 模型页维持只读（D-03 默认结论）。

### Legacy 清理

- 删除无引用旧组件：`PhotoBrowseLayout`、旧 `PhotoGrid`、`PhotoCard` 及其测试（共 6 个文件）。

### 搜索结果收敛（SE-02，验收后追加完成）

- `SearchResultGrid` 重写为共享 `PhotoGrid` 渲染：完整匹配/可能相关/候选分组标题、计数说明与提示随分组标题渲染（候选分组标题升级为 h2 并带 testid），结果区按视口虚拟化（页面滚动容器传入）。
- 详情改用非模态 `SearchResultInspector`：按 photo_id 取详情，概览顶部展示匹配依据（`SearchMatchEvidence`），支持上一张/下一张与删除后移除结果；`PhotoInspector` 增加 `extraSection` / `onDeleted` 能力。
- 删除 `SearchResultMasonry`、`SearchPhotoLightbox`、`MasonryGrid`（含测试）与 `PhotoDetailModal`；灯箱/瀑布流路径不再存在。

### 迭代二：设置页拆分收尾 + Design System 基础组件（2026-12-11）

- ST-03 完成：`SettingsPage.tsx` 从 1616 行降到约 200 行，仅保留路由、布局与 section 渲染；General（路径助手、运行概览、图片库管理）、Users（用户与项目成员）、Monitoring（系统健康、项目就绪）全部迁入 `features/settings/`，`SettingsPage` 通过 re-export 保持既有测试导入。
- Design System 基础件落地 `src/design-system/components/`（含 `index.ts` barrel）：Button、IconButton、SegmentedControl、StatusBadge、EmptyState、Skeleton、StatStrip、PageHeader、Drawer，共 14 个组件单测；PeopleGallery 已切换到共享 StatusBadge / EmptyState，其余页面按触点渐进替换。
- 验证：typecheck / 297 个测试 / build 全部通过。

## 3. 未完成 / 待批准

1. ST-02 表单原语（SaveBar/FormField/ConnectionTest）与 DataTable/Dialog 组件：按已验证的抽取模式推进。
2. 真实库性能基准（QA-01）与三主题截图（QA-02）：需要运行中的服务与浏览器环境。
3. axe 的 color-contrast 规则与三主题下的对比度复核（本轮已禁用该规则跑通 serious/critical 扫描）。
4. G-01 标签分页、G-02 的质量/相似度筛选、G-06 缩略图尺寸档位：需后端进一步改动，暂维持前端标注/降级。
5. D-01 字体：PRD 要求系统字体，本轮保留了你未提交的本地 IBM Plex 方案；如需切回系统字体栈请告知。

## 迭代三：API Gap 最小补齐 + E2E/可访问性（2026-12-11）

- 后端（无迁移、只读新增）：
  - G-03：新增 `GET /projects/{id}/people/{person_id}/photos`（按 photo_id 去重、updated_at 倒序、limit/offset），人物照片不再受“已加载样本”分页限制。
  - G-02：`PersonFaceAssignmentResponse` 内嵌 `person` 候选人物摘要，审核列表无需前端二次查询。
  - 测试：`tests/test_project_people_endpoints.py` 新增去重/分页/项目隔离与内嵌摘要断言（24 passed）。
- 前端：
  - 人物详情“照片”标签改走新端点，计数口径变为“共 N 张照片（服务端去重）”，超出部分标注“已加载”。
  - 类型与 API client 增加 `person` 内嵌与 `PersonPhotosResponse`。
- E2E / 可访问性：
  - 新增 Playwright（系统 Chrome、API 全 mock、不下载浏览器）+ `@axe-core/playwright`；`npm run test:e2e` 共 9 个用例：照片浏览/Inspector、搜索分组+Query Plan+共享详情、人物画廊→工作台→照片标签、审核键盘（←/→/Enter）、清理三工作区与安全文案、三页 axe 扫描。
  - 依扫描结果修复真实问题：瓦片嵌套交互、网格 role=list 的 aria-required-children、Inspector Esc 关闭、画廊工作台 view/person_id 参数互踩。

## 4. 变更范围

- 新增：`apps/web/src/app/PageShell.tsx`、`apps/web/src/features/{photos,people,search,settings}/`（布局、虚拟化、网格、Inspector、Viewer、选择、偏好、画廊、审核快捷键、最近搜索、设置卡）。
- 追加：`features/search/SearchResultInspector.tsx`；`PhotoTileData` 数据模型让搜索结果与图库照片共用瓦片。
- 重写：`AppShell`、`ThemeContext`、`TimelineGrid`、`PhotosPage`、`PeoplePage`（视图层）、`TagsPage`、`PhotoQuarantinePage`（标签层）、`TimelineRail`（宽度）。
- 修改：`tailwind.config.js`、`index.css`、`index.html`（主题脚本，保留你的本地字体改动）、`ProjectContext`、`PersonDetailPanel`、`PeopleReviewPage`、`ProjectTaskHistorySection`、`SettingsPage`、相关测试。
- 删除：上节列出的 6 个 Legacy 文件，以及 `SearchResultMasonry`、`SearchPhotoLightbox`、`MasonryGrid`（含测试）、`PhotoDetailModal`。

未提交改动一律保留；未执行任何 git commit / push / 服务操作 / 存储改动。
