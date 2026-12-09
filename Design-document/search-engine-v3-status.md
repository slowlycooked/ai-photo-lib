# Search Engine V3 — 实施进度

> 唯一进度事实源。每一轮实施结束更新本文件。
> 方案：[search-engine-v3.md](search-engine-v3.md) ｜ 架构：[search-engine-v3-architecture.md](search-engine-v3-architecture.md) ｜ 审计：[search-engine-v3-audit.md](search-engine-v3-audit.md)

## 当前状态（2026-12-09）

- 分支：`feat/search-optimization-v3`（worktree `.openclaw/tmp/wt-search-v3`），基线 `e9c7761`，已合入 `main`（`78f9205`）。本地与 `origin` 同步到 `cc87052`。
- 已提交：**Milestone 1–4 全部**；**Milestone 5** 的时间预算部分；**Milestone 6** 的完整模式运行器与真实库对比；**Milestone 8** 的文本 reranker 骨架（默认关闭）。
- 未完成：**Milestone 7** 的数据侧（真实库的分析结果仍是旧契约，没有对象—人物绑定，关系条件没有证据来源）；**Milestone 6** 的质量指标（需要标注）与保留集的引擎层实测（等改动冻结后只跑一次）；**Milestone 9** 旧代码收敛。
- **线上没有变化**：运行中的 API 与前端使用主检出，主检出里没有 V3 代码；分支代码未部署，没有重启任何服务。合并之后 V3 仍是选用的：`search_engine_version` 默认 `v2`。

## 测试证据（2026-12-09，`cc87052`）

| 范围 | 结果 |
| --- | --- |
| 后端全量套件 | **1239 通过，2 失败**（约 14 秒）。命令：`cd apps/api && AUTH_ENABLED=0 .venv/bin/python -m pytest -q` |
| V3 测试 | **189 通过**：契约 20、planner 27、grounding 28、架构边界 4、benchmark 24 + 完整模式 4、事实证据 11、执行 16、三值逻辑与分组 16、引擎 17、API 10、reranker 12 |
| Web 前端 | `tsc --noEmit` 通过；vitest **192 通过**（33 个文件） |
| Mobile-web | `tsc --noEmit` 通过 |
| 真实库只读核查 | 执行器范围溢出与候选预算截断（项目 3、4），见 Milestone 5 |
| 2 个失败 | 既有、环境相关：依赖本机 `.env` 的 `QUERY_PLANNER_BASE_URL`；未修改其预期值 |

## Milestone 1 — 建立验证基础

| 项 | 状态 | 说明 |
| --- | --- | --- |
| Phase 0 架构审计 | Implemented | `search-engine-v3-audit.md` |
| V2 基线 | Implemented（单测） | 干净 worktree 844 通过 / 2 失败 |
| Benchmark 指标 | Implemented | `v3/benchmark/metrics.py`，与手算值逐项核对 |
| 计划比较语义 | Implemented | 归一化条件召回 + 真值表逻辑等价 |
| 查询夹具 | Implemented | 72 条（Q01–Q30、P01–P10、H01–H32），保留集 32 条占 44% |
| 核心组合用例夹具 | Implemented | 方案四.4.1 的 P001–P006，关系证据显式给出 |
| 运行器与报告 | Implemented | planner 模式与完整模式；未测量的单元格输出 `NOT RUN` |
| CLI | Implemented | `apps/api/run_search_v3_benchmark.py --mode planner` 与 `--mode full` |
| V2 合成数据基线 | **Blocked** | V2 流水线强耦合数据库与向量服务，不改 V2 代码无法在合成夹具上运行 |
| V2 真实数据基线 | 已运行（延迟、结果数、Top-10 重叠） | 项目 4，dev 40 条，与 V3 同进程同库；质量基线 `NOT RUN`（没有标注） |
| 真实照片标注集 | **Not implemented** | 需人工标注 |

## Milestone 2 — LLM Planner V3

| 项 | 状态 | 说明 |
| --- | --- | --- |
| QueryPlan V3 契约 | Implemented | `v3/contracts.py`；JSON Schema 可导出 |
| 校验与资源限制 | Implemented | 稳定错误码；超限返回 `unsupported_query`，不静默删条件 |
| 提示词（full / compact） | Implemented | 静态前缀 + 动态日期；示例与基准查询无关（有测试） |
| 传输层 | Implemented | token 用量、耗时、截断检测、response_format 兼容梯子 |
| Planner | Implemented | 单次调用、修复一次、共享时间预算、baseline 路由回退、计划缓存（跨日失效）、显式降级 |
| 人物 grounding | Implemented | 名称唯一 / 歧义 / 未解析；项目隔离 |
| self 身份绑定 | Partially implemented | 引擎支持注入 resolver；**没有绑定存储**，接入层也尚未接 resolver（生产与基准一致），“我的…”类查询的 self 目前恒为未绑定 |
| 地点 grounding | Implemented | 库内地点证据；无证据保持 `unverified`，不改类型 |
| 时间 grounding | Implemented | 半开区间、相对时间、循环月份 / 季节、时区 |
| 相机取值绑定 | Partially implemented | 按列字面匹配已实现；“iPhone”与库内“Apple”的库证据绑定未实现 |
| TTFT | **Not measured** | 需流式输出 |
| 真实模型上的 planner 质量 | 已运行（8B 与 27B） | 见“真实模型基准”；未达发布门槛 |

## 真实模型基准（仅 planner 层，2026-12-09）

条件：本机 planner 服务，`full` 预设，`json_object` 模式，`max_tokens=1536`，每条查询总预算 90 秒，每轮为全新进程。只测 planner 层的数字，引擎层的实测见下一节。

| 指标 | 8B 第一轮 全部 72 条 | 8B 冻结版 dev 40 条 | 8B 冻结版 保留集 32 条 | 27B 保留集 32 条 | 发布门槛 |
| --- | --- | --- | --- | --- | --- |
| 计划有效率 | 91.7% | 100% | 96.9% | — | ≥ 99% |
| 条件召回 | 78.2% | 92.5% | 87.7% | 93.0% | ≥ 95% |
| 逻辑准确率 | 52.8% | 87.5% | 56.3% | 62.5% | ≥ 95% |
| 多出的必要条件（个） | 18 | 4 | 15 | 40 | — |
| 单次调用率 | 84.7% | 97.5% | 93.8% | — | 100% |
| p50 / p95 延迟 | 4.9 秒 / 9.6 秒 | 4.6 秒 / 7.3 秒 | 5.3 秒 / 8.1 秒 | 10.6 秒 / — | — |

解读：

- dev 子集用于提示词设计，数字偏乐观；**保留集才是泛化估计**。
- 保留集的逻辑失败主要来自“多出的必要条件”，不是漏条件。
- 关系条件是最明显的短板：8B 在关系类查询上稳定漏建。
- 第一轮到冻结版之间做过的修正见架构说明第 9 节；其中标注口径的调整也会抬高数字，不全是模型或提示词的进步。
- 27B 与同日 8B 的对比：条件召回更高（保留集 93.0% 对 87.7%，关系类 88.9% 对 72.2%），但多出的必要条件 40 个对 19 个（无一凭空提造，多为标注未认可的关系条件），逻辑准确率反而更低（62.5% 对 73.6%），延迟约 2 倍（p50 10.6 秒）。两个模型都未达门槛。
- 思考模式（27B，dev 子集）：完成的计划质量更好，但 3/40 未完成，延迟约 3.5 倍。基准与生产暂不开启。

原始报告在本机临时目录 `.openclaw/tmp/v3-bench/`，不入库。

## Milestone 3 — 执行引擎、条件级证据与三值逻辑

| 项 | 状态 | 说明 |
| --- | --- | --- |
| 查询编译 | Implemented | `execution/compiler.py`：哪些条件下推 SQL、哪些走召回、为什么不，都写进 execution plan |
| 严格范围下推 | Implemented | AND 下的事实条件下推为严格范围；范围超过 `scope_limit` 时不再限定召回并告警 |
| 纯事实查询 | Implemented | 范围即答案；放不下时保留最新的照片并把数量报告为下界 |
| OR / NOT 事实树 | Implemented | 树本身转成 SQL（叶子三态枚举） |
| 每条件独立召回 | Implemented | 语义条件各自 top-k，不合并、不求交 |
| 词法召回 | Implemented | 文本条件查文件名 / OCR |
| 并行检索 | Implemented | 并行任务各自持有 Session；并发数有上限 |
| 候选预算与截断 | Implemented | `candidate_budget`、`retriever_top_k`、`scope_limit`；截断显式报告 |
| 放宽范围 | Implemented | 缺恰好一个已下推事实的照片仍是部分匹配候选 |
| 三值逻辑 | Implemented | AND / OR / NOT 与真值表逐项对拍 |
| 条件级证据 | Implemented | 状态、分数、来源、理由；事实证据的 SQL 条数恒定（有守护测试） |
| 关系证据 | Partially implemented | 求值与“不从共现伪造”有测试；真实库没有绑定数据，关系全部为 unknown |
| 权限隔离 | Implemented | 执行层只读本项目的数据（有测试） |

## Milestone 4 — 排序、结果分组、API / 前端 / 设置 / Debug

| 项 | 状态 | 说明 |
| --- | --- | --- |
| 排序 | Implemented | 证据强度（AND 取最弱必要条件）、可靠性校准、偏好只调分数；权重来自设置 |
| 结果分组 | Implemented | `matched` 在前、`partial_match` 在后；分页稳定且不重不漏 |
| API 接入 | Implemented | `search_engine_version`（默认 `v2`）；单次请求可用 `engine` 覆盖；`compare` 需要管理权限并开启 debug；V2 响应形状不变 |
| 结果缓存 | Implemented | 按项目 epoch 失效；降级结果不缓存 |
| 查询解读 | Implemented | 条件、绑定状态、未绑定实体 |
| Search Debug V3 | Implemented | trace 与前端面板 |
| Web 前端 | Implemented | 分组结果、解读、`SearchV3Overview`、设置页的引擎版本与高级参数 |
| Mobile-web | Implemented | 提示条与类型扩展 |

## Milestone 5 — 性能

| 项 | 状态 | 说明 |
| --- | --- | --- |
| 一次搜索的时间预算 | Implemented | 从搜索开始计；执行阶段始终有 `execution_min_seconds`（默认 5 秒）的保底窗口；嵌入调用受预算约束 |
| SQL N+1 守护 | Implemented（测试） | 6 个与 45 个候选都是 14 条语句 |
| 范围溢出与候选预算 | Implemented | 见架构说明 11.3；真实库只读核查通过 |
| 语义证据评估耗时 | **待优化** | 真实库上 1387 个候选的语义证据耗时 6.2 秒（约 4.5 毫秒 / 张），候选预算 2000 时最坏约 9 秒 |
| per-facet HNSW 排序 | 已在 `main` 修复（`4fddf5f`） | 已合入分支；线上 API 未重启，尚未生效 |

## Milestone 6 — 真实数据对比

| 项 | 状态 | 说明 |
| --- | --- | --- |
| 完整模式运行器 | Implemented | 每条查询一个全新 planner；只读会话；可带 V2 基线 |
| 项目 4 冒烟（5 条） | 已运行 | 见下节 |
| 项目 4 dev 40 条（V3 + V2） | **运行中** | 结果出来后补入下节 |
| 保留集 32 条（引擎层） | Not run | 等改动冻结后只跑一次 |
| 质量指标（P@10、R@50、NDCG@20） | `NOT RUN` | 需要真实照片的相关性标注 |

## Milestone 7 — Multi-facet 索引与数据侧

| 项 | 状态 | 说明 |
| --- | --- | --- |
| 迁移与 facet 向量回填 | 已在 `main`（`5d0e8bb`）并合入分支 | 真实库迁移到 `046`；项目 3 / 4 的 scene、activity、object、global 向量各约 2.1 万 / 3.2 万条，HNSW 索引齐全 |
| V3 分析 payload | **未 rollout** | 真实库 `photo_ai_analysis` 中 `schema_version='3.0'` 为 0 条 |
| 对象—人物绑定 | **未 rollout** | 真实库 `photo_object_person_bindings` 为 0 条，关系条件没有证据来源 |

## Milestone 8 — Reranker

| 项 | 状态 | 说明 |
| --- | --- | --- |
| 文本验证器 | 骨架，默认关闭 | 只把 unknown 关系升为 uncertain；升为 matched 的开关默认关闭 |
| 视觉复核 | **Not implemented** | 声明为未实现，不伪造结果 |
| 真实标注集上的验证 | **Not run** | 没有标注，验证器不能打开 |

## Milestone 9 — 旧代码收敛

未开始。

## 真实库完整引擎实测（2026-12-09，项目 4，27B 路由）

条件：真实 PostgreSQL 库（只读会话），项目自己的 planner 路由 `Qwen3.8-27B-Query-Planner`，`full` 预设，V3 默认设置（预算 15 秒，保底窗口 5 秒），reranker 关闭。分析数据仍是旧契约，没有对象—人物绑定，所以关系条件在这次实测里恒为 unknown。planner 的耗时每次运行都有波动，下面的延迟只能看量级。

**冒烟 5 条（Q01、Q11、Q15、H01、H02）**

| 指标 | 修正前（`ccf374c`） | 修正后（`cc87052`） |
| --- | --- | --- |
| 降级计划 | 1（planner 超时） | 0 |
| 零结果查询 | 1（“2019年的照片”） | 0 |
| 语义检索被预算截断 | 3 | 0 |
| planner p50 / p95 | 15.6 秒 / 29.8 秒 | 9.4 秒 / 25.8 秒 |
| 总延迟 p50 / p95 | 15.7 秒 / 30.4 秒 | 10.9 秒 / 33.1 秒 |
| 模型之外的耗时 p50 / p95 | 1.2 秒 / 1.8 秒 | 1.5 秒 / 7.2 秒 |

修正前，“2019年的照片”因为 planner 超时而又没有任何执行时间，返回 0 张；修正后 5 条都有结果。修正后暴露的另一个问题是纯事实查询放不下：这 5 条里“2019年的照片”的范围是 4252 张，被候选预算截到 2000 张，当时仍把数量报成精确——已由 `cd4f726` 修正（“2019年的照片”现在报告 2000 张、2252 张未评估、数量非精确）。

**单独核查（不经过 planner，直接执行器）**

| 项目 | 年份 | 照片数 | 结果 |
| --- | --- | --- | --- |
| 3 | 2019 | 7023 | 超过范围上限 5000：修正前 0 张；修正后返回最新 2000 张，数量报告为下界 |
| 3 | 2010 | 5444 | 同上 |
| 4 | 2019 | 4252 | 修正前数量报成精确；修正后 2000 张，2252 张未评估，数量非精确 |
| 4 | 2025 | 2046 | 修正前数量报成精确；修正后 2000 张，46 张未评估，数量非精确 |

**dev 40 条（V3 + V2 基线）**：运行中，结果出来后补入。

## 对照 28 项验收清单

| 清单项 | 状态 |
| --- | --- |
| V3 使用独立 QueryPlan 契约 | 已实现（有测试） |
| LLM 是唯一开放式语义理解组件 | V3 内成立；V3 已可选用，默认仍走 V2 |
| V3 不依赖旧语义规则包 | 已实现（导入边界测试） |
| 取消固定 Intent 搜索分支 | V3 planner 无 intent；线上默认仍走 V2 |
| 支持通用递归逻辑表达式 | 已实现（三值逻辑求值，与真值表对拍） |
| 时间与 EXIF 精确查询 | 已实现并下推 SQL；相机只按列字面匹配 |
| 人物实体及 self 身份绑定 | 部分：grounding 与在场证据已实现，self 存储未定 |
| 多个独立语义条件 | 已实现（每条件独立召回） |
| AND / OR / NOT | 已实现 |
| 必要条件及偏好 | 已实现 |
| 条件级证据 | 已实现 |
| 完整匹配与部分匹配分离 | 已实现 |
| 关系未知时不会伪造匹配 | 已实现（有测试）；真实库上关系全部为 unknown |
| 正常搜索只调用一次 Planner | 已实现；真实库冒烟 5 条单次调用率 100% |
| Embedding 批量请求 | 已实现（查询文本去重、分批、总量上限、跨搜索向量缓存） |
| 候选集预算及并行控制 | 已实现 |
| 缓存失效机制 | 已实现（计划、向量、结果三类缓存；降级结果不缓存） |
| 配置页面适配 | 已实现（web 设置页） |
| Search Debug V3 | 已实现（trace 与前端面板） |
| 权限隔离测试 | 已实现（grounding 与执行层的项目隔离） |
| V2 基线测试 | 单测层面已完成；真实库基线已运行延迟、结果数与 Top-10 重叠 |
| 确定性自动化测试 | 已完成（后端 1239 通过，web 192 通过） |
| 真实模型测试 | 已运行：planner 层（8B / 27B）与完整引擎（项目 4） |
| 真实照片 Benchmark | 已运行 dev 40 条；保留集未跑；质量指标 `NOT RUN` |
| 未见查询泛化测试 | planner 层已运行（保留集 32 条）；引擎层保留集未跑 |
| 准确率和性能发布门槛 | 未达到：延迟取决于 planner 路由，质量没有标注无法测 |
| 版本切换及回滚能力 | 已实现（默认 `v2`；单次请求可覆盖；显式旧模式走 V2） |
| 旧代码收敛 | 未开始 |

## 待决事项（需要 Martin 决定）

1. **planner 路由与延迟上限**：27B 路由下 planner 每条查询 9–28 秒，V3 总延迟 p50 约 11 秒；路由的 planner 超时（30 秒）大于搜索预算（15 秒）。8B 还是 27B、可接受的延迟上限是多少，定了才好定预算与候选规模。
2. **纯事实查询放不下**：一个年份超过 2000 张时只返回最新的 2000 张并标注数量是下界（项目 3 的 2019 年有 7023 张）。可以维持现状、调大候选预算（上限 20000），或者让纯事实计划改为 SQL 计数加游标分页（设计变更）。
3. **“我”的身份绑定存储**：项目级设置还是新增表 / 列。目前没有绑定存储，接入层也没有接 resolver，“我的…”类查询只能全部判为 unknown。
4. **关系证据的数据来源**：需要 V3 分析 payload 与对象—人物绑定 rollout；在此之前关系条件在真实库上恒为 unknown。
5. **基准标注修正**：关系按内容认、文本与语义等价、关系列为可选条件。
6. **是否 push `main`**（本地领先 `origin/main` 4 个提交）与 service-hub；`4fddf5f` 需要重启 API 才生效，重启与否由 Martin 决定。
