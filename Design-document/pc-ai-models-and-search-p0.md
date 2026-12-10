# PC 端 AI 模型页与搜索页（2026-12-10 首批）

状态：已合并到 `main`（2026-12-10，提交 `33c4634` 和 `779a066`），尚未部署：运行中的服务要重启后才会使用这批代码。
依据：Martin 的《2026-12-10 AI Photo Lib PC 端优化需求》。范围是现有 `apps/web`。

## 1. 首批交付了什么

| 需求 | 状态 |
| --- | --- |
| 设置 → AI 模型（只读概览、刷新、脱敏复制） | 已完成，基于现有读取接口 |
| 桌面搜索入口、布局、反馈 | 已完成，基于现有 V2 搜索路径 |
| 结果分组、条件解释 | 前端已按 Search V3 契约实现；接口上线后自动出现，V2 响应保持单组 |
| 搜索照片预览的「匹配依据」 | 前端已完成；只展示服务端返回的条件判定与来源 |
| 放宽条件后重新提交、系统默认侧栏布局 | 未做，见第 5 节 |

## 2. AI 模型页

### 入口与旧链接

| 路径 | 现在 |
| --- | --- |
| `/projects/{id}/settings/ai-models` | 项目生效配置（项目管理员、管理员） |
| `/settings/ai-models` | 已选项目时跳到上面的页面；未选项目时直接显示系统默认（管理员） |
| `/projects/{id}/settings/vision-ai`、`embedding-ai`、`planner-ai`、`advanced`、`ai` | 跳到同一项目的 `ai-models?capability=…` 并展开对应能力 |
| `/settings/ai`、`/settings/vision-ai` 等旧系统链接 | 跳到当前项目的 `ai-models` |
| `/settings/ai-services` | 跳到 `ai-models?section=system`（系统默认区） |

设置侧栏只有一个「AI 模型」入口。项目管理员看不到系统页（常规配置、用户、监控、Debug）。
旧的编辑面板（Vision / Embedding / Planner / 搜索调参 / 人脸参数 / Prompt / Planner 路由切换）已从 PC 端删除；对应的写接口没有变，由开发 Agent 在授权的配置入口调用。

### 数据来源

- `GET /projects/{project_id}/settings/effective`：在原有 `search`、`ai` 之外增加 `capabilities`（模型快照）、`project`、`generated_at`、`snapshot_version`。权限从「项目成员」收紧为「项目管理员」，因为它会列出模型服务的地址和参数。
- `GET /settings/ai-model-defaults`（管理员）：全局默认模型、系统 Planner 路由、系统 AI 服务列表。

两个接口都只读：不调用任何 create-on-read 辅助函数，不探测服务在线状态。

前端兼容旧版 API：响应里没有 `capabilities` 时页面提示「当前 API 版本不返回模型快照」，不会显示空白页，因此前端可以先于 API 部署。

### 来源判定

服务端对每个值给出 `project_override`（项目覆盖）、`system_default`（系统默认）或 `fallback`（回退配置）：

- 项目保存的值等于全局默认值 → 系统默认；不同 → 项目覆盖。
- 项目未填写、运行时回退到默认值 → 回退配置。
- Planner：项目绑定的 AI 服务提供连接字段 → 项目覆盖；跟随系统默认路由 → 系统默认；项目绑定不可用而改用项目自己保存的连接 → 回退配置。
- 取值与运行时一致：Planner 走 `SearchSettingsResolver.resolve`（搜索实际使用的对象），Embedding 批大小走 `resolve_semantic_embedding_batch_size`，Vision 请求超时是 `vlm_client.VLM_REQUEST_TIMEOUT_SECONDS`。

### 凭证

页面和剪贴板都走字段白名单。服务端只返回白名单字段，地址去掉 user-info、查询串和片段；`search` 里的 `query_planner_api_key` 等凭证字段不再返回（此前该项目成员可读到 Planner API Key）。前端再按参数名和值过滤一次（`lib/aiModelCopy.ts` 的 `isSafeParameter`）。

## 3. 搜索页

- URL 是唯一状态：`/search?q=…` 加筛选参数（`filter=tag`、`folder_id`、`folder_scope`、`face_count_min/max`、`has_review_pending`、`has_unnamed_people`、`mode`）。刷新、前进后退都能恢复。
- 搜索框是多行输入：Enter 提交一次，Shift+Enter 换行，输入法确认候选词的 Enter（`isComposing` 或 keyCode 229）不提交。
- 结果区上方依次是：作用范围（项目和已应用的筛选，可逐个移除）、状态与数量、条件解释开关。
- V3 响应（`search_version === "v3"`）按 `match_group` 分「完整匹配」「可能相关」；`search_status === "degraded"` 时只列候选及其状态，不给出完整匹配结论；V2 响应和标签筛选保持单组。
- 状态文案：

| 服务端返回 | 页面 |
| --- | --- |
| 有完整匹配 | 完整匹配 N 张，可能相关 M 张 |
| 无完整匹配、有部分匹配 | 本次搜索未找到满足全部条件的照片，可能相关 M 张 |
| 两组都空、`counts_exact !== false` | 本次搜索没有找到匹配的照片 |
| 两组都空、`counts_exact === false` | 已检索范围内暂无结果 + 修改查询 |
| `search_status === "degraded"` | 当前为简化搜索，部分条件无法验证 |
| 请求失败 | 保留查询与筛选，给出重试 |
| 追加页失败 | 保留已加载内容，给出重试 |

- 条件解释：优先读 `interpretation.expression`（结构化条件树），其次解析 `interpretation.logic`（引擎的表达式文本），都不可用时退回「必需条件 AND + 排除」的扁平形式。偏好（`requirement === "preference"`）单独显示。状态按 `grounding_status` 映射：已确认 / 待确认 / 无法确认。身份未绑定时先说明问题，再给「去人物页绑定身份」和「修改查询」。
- 检索模式和技术调试在「调试」次级入口里（界面上只对项目管理员开放）；导出 JSON 仍在调试入口。
- 预览灯箱在文件名下方增加可展开的「匹配依据」：条件、判定（已确认 / 待确认 / 不满足）和来源；没有条件级数据时显示「暂无匹配依据」。

纯逻辑在 `apps/web/src/lib/searchViewModel.ts`，不依赖 React。

## 4. 与 Search V3 分支的衔接

- `apps/web/src/api/types.ts` 与 `feat/search-optimization-v3@bd3e3cb` 逐字节一致，合并时不会冲突。
- `SearchResultGrid.tsx` 已按本页重写。合并 V3 时以 `main` 为准：V3 分支的 `SearchV3Overview` 和它对 `SearchResultGrid` 的改动不再需要，`SearchResultGrid.test.tsx` 取 `main` 版本。`useSearch`、`projectSearch.ts` 本次没有改动，V3 的 `engine` 参数可以直接合入。
- V3 接口还需要补两点，前端已经支持：
  1. `interpretation.expression`：结构化条件树，节点形状与引擎一致（`{op: "and"|"or", children}`、`{op: "not", child}`、`{ref}`）。现在靠解析 `logic` 文本，格式一变就退回扁平显示。
  2. 非 `debug` 请求也带每张照片的 `evidence`。V3 分支现在只在 `debug=true` 时返回，所以正常使用时灯箱只有条件判定，没有来源。

## 5. 未做与已知限制

- 「用户主动放宽条件时先展示将改动的条件」：需要服务端给出可安全改写的条件，本批没有做；条件无法对应到图库时提供的是「修改查询」。
- 目录范围只认 URL 参数 `folder_id` / `folder_scope`，页面上没有目录选择器。
- 目录芯片显示的是目录编号，没有取目录名称。
- V2 响应没有条件解释、分组和逐张证据，这些只显示接口返回的内容，前端不推断。
- 「调试」入口只在界面上限制为项目管理员；搜索接口的 `debug` 参数本身没有收紧。
- 宽屏侧栏形式的匹配依据没有做，统一用折叠区。

## 6. 验证

- API：`apps/api` 全量 pytest 通过（含新增的快照、权限、凭证用例）。
- Web：`npm test`、`npm run typecheck`、`npm run build` 通过；`scripts/release-preflight.sh` 第 2 步的前端用例列表已换成新页面的测试。
- 浏览器：用 worktree 的构建产物加本地假数据，在无头 Chrome 里按 1280 / 1440 / 1920 宽度截图，页面无横向溢出、无运行时错误。假数据只用于布局检查，不代表真实项目。
- 合并后在 `main` 工作区（含未提交的本地前端改动）复验：`npm run typecheck` 通过，vitest 247 通过，构建成功。这次构建输出到临时目录，没有改线上正在使用的 `dist`。
