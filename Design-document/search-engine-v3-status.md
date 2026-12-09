# Search Engine V3 — 实施进度

> 唯一进度事实源。每一轮实施结束更新本文件。
> 方案：[search-engine-v3.md](search-engine-v3.md) ｜ 架构：[search-engine-v3-architecture.md](search-engine-v3-architecture.md) ｜ 审计：[search-engine-v3-audit.md](search-engine-v3-audit.md)

## 当前状态

- 分支：`feat/search-optimization-v3`（worktree `.openclaw/tmp/wt-search-v3`），基线 `e9c7761`。
- 已完成：**Milestone 1**（验证基础）、**Milestone 2**（LLM Planner V3 + Grounding）。均为未提交的工作树改动。
- 未开始：Milestone 3–9。
- V3 **尚未接入生产搜索路径**，线上搜索仍走 V2；V2 代码零修改。

## 测试证据（2026-12-09）

命令：`cd apps/api && AUTH_ENABLED=0 .venv/bin/python -m pytest -q`

| 范围 | 结果 |
| --- | --- |
| 全量后端套件 | **945 通过，2 失败**（约 8 秒） |
| 新增 V3 测试 | **101 通过**：契约 20、planner 28、grounding 27、架构边界 4、benchmark 22 |
| 2 个失败 | 既有、环境相关：依赖本机 `.env` 的 `QUERY_PLANNER_BASE_URL`；未修改其预期值 |

## Milestone 1 — 建立验证基础

| 项 | 状态 | 说明 |
| --- | --- | --- |
| Phase 0 架构审计 | Implemented | `search-engine-v3-audit.md`；embedding 表结构、索引、前端路径标为 NOT VERIFIED |
| V2 基线 | Implemented（单测） | 干净 worktree 844 通过 / 2 失败 |
| Benchmark 指标 | Implemented | `v3/benchmark/metrics.py`，与手算值逐项核对 |
| 计划比较语义 | Implemented | 归一化条件召回 + 真值表逻辑等价 |
| 查询夹具 | Implemented | 72 条（Q01–Q30、P01–P10、H01–H32），保留集 32 条占 44% |
| 核心组合用例夹具 | Implemented | 方案四.4.1 的 P001–P006，关系证据显式给出 |
| 运行器与报告 | Implemented | 未测量的单元格输出 `NOT RUN` |
| CLI | Implemented（仅 planner 模式） | `apps/api/run_search_v3_benchmark.py` |
| V2 合成数据基线 | **Blocked** | V2 流水线强耦合数据库与向量服务，不改 V2 代码无法在合成夹具上运行 |
| V2 真实数据指标基线 | **Not run** | 需只读连接真实库，Milestone 6 执行 |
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
| self 身份绑定 | Partially implemented | 通过注入的 resolver；**没有绑定存储**，默认未配置 |
| 地点 grounding | Implemented | 库内地点证据；无证据保持 `unverified`，不改类型 |
| 时间 grounding | Implemented | 半开区间、相对时间、循环月份 / 季节、时区 |
| 相机取值绑定 | **Not implemented** | “iPhone” 与库内 “Apple” 需库证据绑定 |
| TTFT | **Not measured** | 需流式输出 |
| 真实模型上的 planner 质量 | **已运行（仅 planner 层）** | 见“真实模型基准”；未达发布门槛 |

## 真实模型基准（8B planner，2026-12-09）

条件：本机 `dev.ai-photo.planner`（`Qwen3-8B-Query-Planner`，上下文 4096），`full` 预设，`json_object` 模式，`max_tokens=1536`，每条查询总预算 90 秒，结果缓存关闭影响可忽略（每轮为全新进程）。只测 planner 层：执行、证据与排序尚未实现，因此没有搜索质量指标。

| 指标 | 第一轮 全部 72 条 | 冻结版 dev 40 条 | 冻结版 保留集 32 条 | 发布门槛 |
| --- | --- | --- | --- | --- |
| 计划有效率 | 91.7% | 100% | 96.9% | ≥ 99% |
| 条件召回 | 78.2% | 92.5% | 87.7% | ≥ 95% |
| 逻辑准确率 | 52.8% | 87.5% | 56.3% | ≥ 95% |
| 多出的必要条件（个） | 18 | 4 | 15 | — |
| 单次调用率 | 84.7% | 97.5% | 93.8% | 100% |
| p50 / p95 延迟 | 4.9 秒 / 9.6 秒 | 4.6 秒 / 7.3 秒 | 5.3 秒 / 8.1 秒 | — |

解读：

- dev 子集用于提示词设计，数字偏乐观；**保留集才是泛化估计**。
- 保留集的逻辑失败主要来自“多出的必要条件”（15 个），不是漏条件。
- 关系条件是最明显的短板：关系类查询的逻辑准确率 20%（dev 与保留集合计 5 条），核心用例“2019年我和苗苗在海边放风筝”稳定不建关系条件。
- 第一轮到冻结版之间做过的修正见架构说明第 9 节；其中标注口径的调整（可选期望条件、`camera` 同时接受 make / model）也会抬高数字，不全是模型或提示词的进步。
- 第一轮时保留集为 78.9% / 50%，与当时 dev 集相当，说明提示词没有过拟合 dev；冻结版 dev 与保留集的差距（87.5% 对 56.3%）说明后两轮修正对 dev 的收益大于对未见查询的收益。

### 同日追加：27B 对比与思考模式重测

- 上下文调整：两个 planner 服务的 llama-server 上下文已从 4096 提高（27B 16384、8B 8192，service-hub `deploy/ai-photo/launchd-run.sh`），KV 内存约 +3.0 / +0.56 GiB，实测分别能接受 10,037 / 6,037 token 的提示词。
- 27B 同基准对比：条件召回更高（保留集 93.0% 对 87.7%，关系类 88.9% 对 72.2%），但多出的必要条件 40 个对 19 个（无一凭空提造，多为标注未认可的关系条件），逻辑准确率反而更低（62.5% 对 73.6%），延迟约 2 倍（p50 10.6 秒）。两个模型都未达门槛。
- 思考模式（27B，dev 子集）：完成的计划质量更好（有效计划内只漏 1 个条件，Q18 实体错误修正），但 3/40 未完成（2 条连接被服务端断开、1 条思考内容撑满 1536 输出上限），延迟约 3.5 倍。结论：基准与生产暂不开启。
- 详见本机临时目录 `.openclaw/tmp/v3-bench/compare-8b-27b.md`（不入库）。

原始报告（本机临时目录，不入库）：`.openclaw/tmp/v3-bench/run1-full.json`、`run2-dev.json`、`run3-full.json`、`run4-27b-full.json`、`run5-27b-thinking-dev.json`。

## Milestone 3–9

均未开始：执行引擎与多条件检索、条件级证据与三值逻辑、排序与结果分组、API / 前端 / 设置 / Debug、性能优化、真实数据对比、Multi-facet 索引、Reranker、旧代码收敛。

## 对照 28 项验收清单

| 清单项 | 状态 |
| --- | --- |
| V3 使用独立 QueryPlan 契约 | 已实现（有测试） |
| LLM 是唯一开放式语义理解组件 | V3 planner 内成立；尚未接入搜索路径 |
| V3 不依赖旧语义规则包 | 已实现（导入边界测试） |
| 取消固定 Intent 搜索分支 | 部分：V3 planner 无 intent；线上仍走 V2 |
| 支持通用递归逻辑表达式 | 部分：契约与校验已实现，求值器未实现 |
| 时间与 EXIF 精确查询 | 部分：时间描述与 grounding 已实现，执行未实现 |
| 人物实体及 self 身份绑定 | 部分：grounding 已实现，self 存储未定 |
| 多个独立语义条件 | 部分：契约已实现，检索未实现 |
| AND / OR / NOT | 部分：契约与比较已实现，求值未实现 |
| 必要条件及偏好 | 部分：契约与比较已实现 |
| 条件级证据 | 未实现 |
| 完整匹配与部分匹配分离 | 未实现（仅夹具与指标口径） |
| 关系未知时不会伪造匹配 | 设计成立；关系求值未实现 |
| 正常搜索只调用一次 Planner | planner 层已实现（有测试）；实测单次调用率 95.8%；搜索路径未接入 |
| Embedding 批量请求 | 未实现 |
| 候选集预算及并行控制 | 未实现 |
| 缓存失效机制 | 部分：计划缓存已实现；结果缓存未改 |
| 配置页面适配 | 未实现 |
| Search Debug V3 | 部分：诊断字典已实现；面板未改 |
| 权限隔离测试 | 部分：grounding 的项目隔离有测试；检索层未实现 |
| V2 基线测试 | 已完成（单测层面） |
| 确定性自动化测试 | 已完成（本轮范围） |
| 真实模型测试 | 已运行（仅 planner 层，8B）；检索与证据层未实现，搜索质量无法测 |
| 真实照片 Benchmark | 未运行 |
| 未见查询泛化测试 | 已运行：保留集 32 条，条件召回 87.7%、逻辑准确率 56.3% |
| 准确率和性能发布门槛 | 未达到（无实测数据） |
| 版本切换及回滚能力 | 未实现（V2 未动，天然可回滚） |
| 旧代码收敛 | 未开始 |

## 待决事项

见 `search-engine-v3-architecture.md` 第 8 节。最紧迫的两项：

1. `origin/main` 的 `e9c7761` 干净检出不可导入，需把 `tag_localization.py` 的改动单独提交到 `main`。
2. “我”的身份绑定放在哪里（项目级设置或新增表 / 列）。
3. 系统默认 planner 用 8B 还是 27B：27B 同基准对比已跑（见“真实模型基准”的追加小节）。悬而未决：基准标注修正（关系按内容认、文本与语义等价、关系列为可选条件）与搜索延迟上限，两者定了再重跑两个模型做决定。
