# Search Engine V3 — 架构说明（Milestone 1–4，及 5 / 6 / 8 的部分实现）

> 范围：已实现的部分——QueryPlan V3 契约、校验、LLM planner、Grounding（第 3–5 节）；执行引擎、证据求值、排序、API / 前端 / 设置 / Debug 接入（第 10 节）；时间预算、Reranker 骨架、完整模式基准，以及真实库实测后的修正（第 11 节）。
> 未实现：关系证据的真实数据来源（V3 分析 payload 与对象—人物绑定尚未 rollout）、视觉复核、真实照片质量指标（需要标注）、旧代码收敛。
> 方案原文见 [search-engine-v3.md](search-engine-v3.md)；现状审计见 [search-engine-v3-audit.md](search-engine-v3-audit.md)；进度见 [search-engine-v3-status.md](search-engine-v3-status.md)。

## 1. 架构约束

```
LLM 负责理解  →  Grounder 负责绑定  →  Executor 负责执行  →  Evidence Engine 负责验证
```

- 代码位置：`apps/api/app/services/search/v3/`。该包**不 import** V2 的规则引擎、规则包、V2 planner 与 V2 流水线（由 `tests/test_search_v3_boundaries.py` 强制）。
- 允许复用的只有真实数据层：ORM 模型、地点别名数据（`tag_localization.expand_place_aliases`）、现有的 planner 路由解析。
- V2 流水线代码未修改。V3 通过项目设置 `search_engine_version`（默认 `v2`）接入同一个搜索路由，也可按请求覆盖；接入改动限于路由、响应 schema 与设置解析（`routers/project_search.py`、`schemas/search.py`、`search/types.py`），V3 自身的接入逻辑在 `services/search/v3_integration.py`。

## 2. 包结构

| 模块 | 职责 |
| --- | --- |
| `limits.py` | 资源限制与 schema 白名单的唯一来源（metadata 字段、facet、排序字段、时间种类）。只有结构，没有词汇 |
| `contracts.py` | QueryPlan V3 数据契约：五类条件、递归布尔表达式树、偏好、排序；JSON Schema 导出 |
| `plan_validator.py` | 结构与限制校验，稳定错误码；超限标记为 `over_limit`；显式记录归一化 |
| `planner_prompt.py` | 提示词模板（`full` / `compact`），静态前缀在前、查询在最后；`PROMPT_VERSION` |
| `planner_transport.py` | OpenAI 兼容调用：返回 token 用量与耗时；`json_schema → json_object → 无 response_format` 兼容梯子；截断检测 |
| `planner.py` | `V3QueryPlanner`：路由、计划缓存、一次修复、共享时间预算、显式降级计划、诊断信息 |
| `grounding/` | `temporal`（日历计算）、`person`（人名 / self 绑定）、`geographic`（库内地点证据）、`service`（逐条件绑定） |
| `benchmark/` | `metrics`（指标）、`compare`（条件召回与真值表逻辑等价）、`dataset`（夹具模型）、`runner`（planner 模式的运行与报告）、`engine_runner` / `full_run`（完整模式：每条查询跑整个引擎，可带 V2 基线） |
| `execution/` | `compiler`（计划 → 哪些条件下推 SQL、哪些走召回，以及原因）、`executor`（范围、候选、证据收集） |
| `retrievers/` | 每条件独立召回的接口与统计（`base`）、文件名 / OCR 文本的词法召回（`lexical`）；向量召回复用 `photo_understanding.retrieval` |
| `evidence/` | `facts`（时间、人物、地点、相机等事实证据，SQL 条数恒定）、`boolean_logic`（三值逻辑）、`evaluator`（逐张求值与完整 / 部分匹配分组） |
| `ranking/` | `calibration`（相似度 → 证据强度，按可靠性校准）、`ranker`（AND / OR / NOT 的强度合成、偏好、排序键） |
| `reranking/` | 可选的第二遍复核：`base`（默认 `none`）、`text_verifier`（LLM 文本验证器，只能把 unknown 关系升为 uncertain） |
| `cache.py` | 查询向量缓存 |
| `engine.py` | `V3SearchEngine`：plan → ground → execute → evaluate →（可选 rerank）→ rank，统一时间预算 |
| `result_builder.py` | V2 兼容的结果形状 + `match_group`，`matched` 在前的稳定分页 |
| `interpretation.py` | 查询解读：条件、绑定状态、未绑定实体 |
| `debug.py` | Search Debug trace |
| `settings.py` | 预算、阈值、权重、reranker 设置：默认值、合法范围、钳制与说明；结果指纹 |

包外：`services/search/v3_integration.py` 负责进程级运行时（planner 与各类缓存）、引擎选择、请求覆盖、compare 模式与结果缓存。

## 3. QueryPlan V3 契约

### 3.1 结构

```json
{
  "version": "3.0",
  "original_query": "…",
  "conditions": [
    {"id": "c1", "kind": "metadata", "field": "capture_time", "operator": "in", "value": {…}, "source_text": "…"},
    {"id": "c2", "kind": "entity", "entity_type": "person", "reference": "self", "source_text": "…"},
    {"id": "c3", "kind": "semantic", "facet": "scene", "concept": "…", "retrieval_queries": ["…"], "source_text": "…"},
    {"id": "c4", "kind": "text", "target": "any", "text": "…", "source_text": "…"},
    {"id": "c5", "kind": "relation", "predicate": "…", "description": "…", "arguments": {"role": "c2", "roles": ["c2", "c3"]}, "source_text": "…"}
  ],
  "expression": {"op": "AND", "children": [{"ref": "c1"}, {"op": "NOT", "child": {"ref": "c4"}}]},
  "preferences": [{"ref": "…"}],
  "scope": "photo",
  "sort": {"field": "relevance", "direction": "desc"}
}
```

- **必要条件只有一个定义**：被 `expression` 引用的条件是必要条件；只被 `preferences` 引用的是可选条件。没有 `condition.required`。
- 表达式树节点：`{"ref": id}`、`{"op":"AND"|"OR","children":[…]}`、`{"op":"NOT","child":…}`。解析时容忍大写 op、裸 id、id 列表（读作 AND）；内部规范为小写 op。
- facet 只选择证据来源：`scene / activity / object / attribute / appearance / composition / style / emotion / general`。未知 facet 归入 `general`，不拒绝查询。

### 3.2 时间描述符

planner 只说明“时间是什么意思”，`grounding/temporal.py` 负责日历计算，得到配置时区下的半开区间 `[start, end_exclusive)`。

| kind | 字段 | 说明 |
| --- | --- | --- |
| `absolute` | `start` / `end_exclusive` | 用户给出明确日期或区间；任一可缺省表示开区间 |
| `year` | `year` 或 `years_back` | `years_back`：0 = 今年，1 = 去年 |
| `month` | `month` + 可选 `year` / `years_back`；或 `months_back` | 两者都缺省时表示“任意年份的某月”（循环）；`months_back` 表示往前第 N 个自然月 |
| `day` | `year` + `month` + `day` | 精确日期 |
| `season` | `season` + 可选 `year` / `years_back` | 缺省年份时循环；冬季跨年（12 月 → 次年 3 月） |
| `recent` | `days` 或 `months` | 截止到当前时间的窗口 |

- `capture_time` 的 operator：`in`、`before`、`after`；`before` / `after` 需要有确定边界的时间描述。
- 没有拍摄时间的照片既不算在区间内，也不算与区间冲突（证据层应判为 unknown）。

### 3.3 限制（`limits.py`）

`max_conditions = 16`、`max_expression_depth = 5`、`max_queries_per_condition = 3`、`max_total_embedding_queries = 24`、`max_preferences = 8`、`max_relation_arguments = 6`，以及文本长度上限。

超限不会静默删除必要条件：返回 `unsupported_query`（降级）。唯一自动发生的改写是“检索提示超过 3 条时截断”和“未知 facet 归入 general”，两者都写入 `normalizations`。

## 4. LLM Planner

### 4.1 一次规划的过程

1. 由 `resolve_query_planner_settings` 的输出构造主路由；可附加一个 baseline 路由（与主路由端点不同才启用）。
2. 查计划缓存。键包含：schema 版本、prompt 版本、项目、查询、模型、端点、路由身份、预设、是否发送 schema、**当地日期**、时区。相对时间不会跨日复用。
3. 依次尝试路由，所有尝试与修复**共享一个总时间预算**（`timeout_seconds`），每次尝试只拿剩余预算。默认使用 `json_object` 模式，严格 JSON Schema 为可选项（原因见第 9 节）。
4. 抽取 JSON → 归一化 → 校验。失败则最多修复一次（把问题列表发回模型）。
5. 成功写入缓存；失败返回**降级计划**。

### 4.2 失败处理

| 原因 | 触发 | 后续 |
| --- | --- | --- |
| `planner_timeout` | 超时或预算耗尽 | 停止，不再尝试其他路由 |
| `planner_unavailable` | 连接失败 / HTTP 错误 | 尝试下一个路由 |
| `output_truncated` | 输出在 `max_tokens` 处被截断 | 停止，**不修复**（截断的 JSON 无法可靠修复） |
| `schema_validation_failed` | JSON 无效或校验失败，且修复后仍失败 | 尝试下一个路由（修复全局最多一次） |
| `unsupported_query` | 计划超出资源限制 | 停止，不修复 |
| `planner_disabled` | 路由未启用或未配置 | 立即降级 |

降级计划只含一个 semantic 条件（概念为原始查询），标记 `degraded=true`，不声称任何条件已验证，**不调用 V2 规则引擎**。

### 4.3 提示词

- 系统提示词为静态前缀（利于 prompt cache），当前日期、时区和用户请求放在用户消息末尾。
- 两个预设：`full`（默认）与 `compact`（为本地小模型缩短）。示例只演示结构，实体、活动、地点与基准查询集无关。
- 基准查询集的全部 72 条查询不得出现在提示词中（有测试守护）。
- 当前版本 `3.0.2`，四个结构示例（基本 + 偏好、OR / NOT、否定、关系）。规则覆盖：按命名对象拆分、否定用 NOT、关系建条件、地点是实体、不得凭空加时间、时段与季节的归类。

### 4.4 诊断信息

`status`、`reason`、`route_used`、`model`、`prompt_version`、`preset`、`invocation_count`、`repair_count`、`cache_hit`、`latency_ms`、`truncated`、`prompt_tokens`、`completion_tokens`、`finish_reason`、`issues`、`normalizations`。不含 API key。TTFT 需要流式输出才能测量，目前**未测量**。

## 5. Grounding

`GroundedQueryPlan` = 原计划（不修改）+ 每个条件一条绑定结果：`condition_id`、`grounding_status`、`resolved_value`、`evidence_source`、`confidence`、`reason`、`diagnostics`。

| 条件 | 状态 | 说明 |
| --- | --- | --- |
| person（名称） | `resolved` / `ambiguous` / `unresolved` | 只匹配本项目**已命名**人物的 `display_name` / `normalized_name`（大小写不敏感）；多个候选时报歧义；绝不猜测 |
| person（`self` / `我`） | `resolved` / `unresolved` | 通过注入的 `SelfPersonResolver` 绑定；未配置时 `unresolved`，原因 `self_person_not_configured` |
| place | `resolved` / `unverified` / `unknown` | 查本项目照片的地点列是否有该地名的证据。无证据只表示未验证，不改条件类型、不移出计划、不降为视觉场景 |
| capture_time | `resolved` / `unresolved` | 日历计算；非法日期（如 2 月 30 日）返回原因 |
| 其他 metadata | `not_applicable` | 确定性事实，由执行器处理 |
| semantic / text / relation | `not_applicable` | 由证据引擎求值 |

多个必要人物是否出现在同一张照片，由执行与证据判断（第 10 节）：人物在场是事实证据，人物之间的关系需要关系证据；没有关系证据来源时判为 unknown，绝不从共现推断。

## 6. Benchmark

- 夹具：`apps/api/tests/fixtures/search_benchmark/queries.json`（72 条：Q01–Q30、P01–P10 改述 / 口语 / 中英混排、H01–H32 保留集；保留集占 44%）与 `core_composite_case.json`（方案四.4.1 的 P001–P006，含逐条件的显式关系证据）。
- 指标：schema 有效率、条件召回、逻辑准确率、Precision@k、Recall@k、NDCG@k、MRR、候选召回、必要条件冲突率、零结果率、p50 / p95。
- 计划比较基于归一化条件与**真值表逻辑等价**，不比较 JSON 文本。facet 写错不算漏条件；条件种类写错（人物变视觉词、场景变地点实体）算漏条件。多出的必要条件会破坏逻辑等价并被单独报告。
- 报告中未测量的单元格输出 `NOT RUN`，不会填 0。
- CLI：`apps/api/run_search_v3_benchmark.py --mode planner --endpoint-url … --model …`。端点不写死，可由参数或环境变量提供。`--mode full` 对真实项目运行整个引擎（只读会话），可同时测量 V2 作为基线，见第 11.4 节。

## 7. 与方案示例契约的差异

1. 条件 `id` 是任意短标签，不强制 `cN`。
2. `capture_time` 的值是时间描述符而非模型自己算出的绝对区间（方案要求日历计算由确定性组件完成）；绝对区间以 `kind=absolute` 保留。
3. `relation.predicate` 为开放式短标签，不设谓词白名单；新增 `description` 用于后续关系复核。
4. `entity` 当前只有 `person` 与 `place`；相册等实体待有真实绑定来源后再加。
5. metadata 字段白名单为 9 个真实存在的列：`capture_time`、`camera_make`、`camera_model`、`media_type`、`has_gps`、`iso`、`width`、`height`、`people_count`。
6. 偏好用 `preferences: [{"ref": id}]` 表示，条件本身仍定义在 `conditions` 中。

## 8. 待决事项与风险

**待决（需要 Martin 或后续里程碑确认）**

1. “我”的身份绑定存在哪里：项目级设置还是新增表 / 列（涉及迁移）。当前默认未配置 → `unresolved`。
2. 季节口径：当前采用北半球气象季（春 3–5、夏 6–8、秋 9–11、冬 12–2）。
3. 时区来源：当前默认 `Asia/Shanghai`，项目没有时区配置项。
4. 相机取值（如 “iPhone” 与库内 “Apple”）需要库证据绑定，尚未实现。
5. `origin/main` 的 `e9c7761` 干净检出不可导入（见审计记录），需要单独提交修复。

**风险**

- **真实模型未验证**：所有 planner 测试使用假传输层，证明的是管线而不是模型质量。小模型对递归表达式与时间描述符的遵循度未知。
- **递归 JSON Schema → llama.cpp grammar 的兼容性未验证**。已做缓解：strict schema 可开关，传输层有 `json_object` 与无 `response_format` 的降级梯子，校验不依赖 grammar。
- **保留集标注由 dev 编写**，需人工复核；关系方向（Q17 / Q18）要到 Milestone 3 之后才能断言。
- **关系条件目前只有契约**：没有任何关系验证能力，求值时必须判为 unknown。
- **V2 在合成数据上的基线为 BLOCKED**：V2 流水线强耦合数据库与向量服务，无法在不改 V2 代码的前提下在合成夹具上运行。

## 9. 真实模型实测与据此做的修正（2026-12-09）

实测数字见 [search-engine-v3-status.md](search-engine-v3-status.md) 的“真实模型基准”。本节只记录测到了什么、因此改了什么。

### 9.1 严格 JSON Schema 在本机 llama.cpp 上不可用

把 QueryPlan 的 JSON Schema 作为 `response_format` 发给本地服务器时（`Qwen3-8B-Query-Planner`）：

- 输出里每个条件都丢掉了 `kind` 判别字段，即使没截断也无法通过校验；
- `retrieval_queries` 没有上限，模型无限重复列表项直到 `max_tokens`（1536 token，约 40 秒）。

同样的提示词改用 `json_object` 模式后约 10 秒正常收尾。因此**默认不发送 schema**，保留为可选项；输出的结构由校验与一次修复兜底。

### 9.2 契约的形状容错（只做类型归一化，不改语义）

- 接受把 `field / operator / value` 嵌在 `metadata` 子对象里的写法。
- `entity_type` 恰好是 metadata 字段名（如 `camera_model`）时，归一化为对应的 metadata 条件。
- 新增 `months_back`（往前第 N 个自然月）。
- 时段类描述（如 `time_of_day`）的错误信息明确指向“用 semantic 条件（facet attribute）表达”。

### 9.3 标注口径的修正

- 新增 `optional_conditions`：出现或不出现都合理的条件（如“一起”的关系条件、把“某年夏天”拆成的两个时间条件），不计入召回分母，也不算多出的条件；但若出现在 NOT 之下仍会改变逻辑。
- 期望键 `camera` 同时接受 `camera_make` 与 `camera_model`。

### 9.4 提示词（仅依据 dev 子集的失败）

第一版暴露的问题：合并命名对象（“上海的夜景”）、把否定写成肯定概念、不建关系条件、地点与场景混淆、凭空加时间范围、时段当日期。提示词逐条加了通用规则和两个结构示例，示例用词与基准查询无关。

### 9.5 仍未解决

- 8B 模型稳定漏建关系条件；
- 保留集上“多出的必要条件”偏多（15 个 / 32 条）；
- 偏好被当成必要条件、“很多”这类虚词被当成条件，提示词已写明但模型仍会犯。

## 10. 执行、证据、排序与接入（Milestone 3–4）

一次搜索：`V3SearchEngine.search()` 依次执行 plan → ground → execute → evaluate →（可选 rerank）→ rank。引擎不查设置、不持有缓存：planner（含计划缓存）、嵌入函数（含向量缓存）、并行检索用的 Session 工厂和 reranker 都由调用方注入。

### 10.1 编译：哪些条件下推，哪些走召回

`compile_plan` 把接地后的计划分类，并把每个条件**为什么**归入某一类写进 execution plan：

- **下推为严格范围**：AND 之下、SQL 可判定的事实（时间、人物在场、地点、相机等）。范围直接查出照片 id，范围里的每张照片对这些事实都是完整匹配。
- **召回**：语义条件（每个条件独立 top-k，不合并、不求交）与文本条件（文件名 / OCR 的词法召回）。未召回 ≠ 不匹配。
- **不执行**：未绑定的实体。它保持 unknown，并出现在查询解读里。

OR / NOT 之下的事实不会被当成全局过滤：一棵只含事实的树直接转成 SQL（对每个叶子的满足 / 反驳 / 未知三态枚举，使树为真的组合各成一个 AND 项）。树里某个事实 SQL 判不了（未绑定的人物、人数下限……）时，它在这组枚举里只取 unknown：树的值不依赖它时照样选出完整匹配——“A 或者 B”里 B 未绑定，A 在场的照片仍是完整匹配，其他照片不会因此成为候选。

### 10.2 候选

完整匹配候选 = 严格范围；部分匹配候选 = 各路召回里范围之外的，以及放宽范围里的照片（缺恰好一个已下推的事实，例如没有拍摄时间）。合并后按 `candidate_budget` 截断并明确报告。

一个计划没有任何东西可召回时（纯事实计划，或只剩未绑定的人物、关系这类逐张判定的条件），严格范围就是全部候选，每张属于哪一组由证据决定：范围按最新优先读取，放不下时截断而不是丢弃，数量报告为下界（第 11.3 节）。其他计划在范围超过 `scope_limit` 时不再用范围限定召回，而不是把召回窄化到一组被截断的照片。

### 10.3 证据与求值

- 每个候选的每个条件有一条证据：状态（matched / uncertain / contradicted / unknown）、分数、来源、理由。
- 事实证据用固定的几条 SQL 取回，条数不随候选数增长（有守护测试）。人物缺席不能由“没有人脸分配”证明；没有拍摄时间不反驳时间条件。
- 语义证据按 facet 向量与校准阈值判定；嵌入服务不可用时显式降级为 unknown 并告警，事实证据保留。
- 关系条件只有真实的关系证据才算数；没有来源时判为 unknown（有测试保证不从共现伪造）。
- 三值逻辑对整棵树求值，与文档真值表逐项对拍。只有 unknown 的照片不会进入部分匹配；部分匹配需要正向证据。
- NOT 翻转叶子，但不会把“缺少证据”变成匹配。

### 10.4 排序与结果

- 分组先于排序：`matched`（全部必要条件成立）在前，`partial_match` 在后；排序只决定组内顺序。
- 强度合成：AND 取必要条件里最弱的，OR 取成立的分支，NOT 按被排除条件自身的证据，unknown 用一个小的先验。相似度经可靠性校准后进入强度，权重来自设置。
- 偏好只调高分数，不决定是否入选。
- 结果保持 V2 的条目形状，增加 `match_group`、逐条件状态与证据级别；`matched` 在前，分页稳定且不重不漏。
- `counts_exact` / `partial_count_exact` 如实报告数量是否是全库精确值；部分匹配的数量永远是抽样。

### 10.5 接入

- `search_engine_version`（`v2` 默认 / `v3`）保存在项目的 `search_quality_settings`，可按请求覆盖（不写回设置）。显式的旧模式（如关键词）仍走 V2。
- `compare` 模式同时给出另一个引擎的摘要，需要管理权限并开启 debug。
- 缓存：计划缓存（跨日失效）、查询向量缓存、结果缓存（按项目 epoch 失效；降级结果不缓存）。
- 设置：`search_v3` 下的数值设置都有默认值与合法范围，越界钳制并给出说明；未知键忽略并报告。

## 11. 时间预算、Reranker 与真实库实测后的修正（2026-12-09）

实测数字见状态文档的“真实库完整引擎实测”。本节记录规则，以及实测后做了哪些修正。

### 11.1 一次搜索的时间预算

- 预算 `execution_timeout_seconds`（默认 15 秒）从搜索开始算，planner 也在其中；planner 另有自己的超时（路由设置）。
- 执行阶段始终至少有 `execution_min_seconds`（默认 5 秒，范围 1–30 秒，必须小于预算）。没有这个保底时，planner 一旦用完预算或超时，降级检索就没有任何时间，搜索返回空——设计 5.4 要求的降级检索形同虚设。
- 预算约束的是嵌入调用：时间不够就不发起，发起时把超时压到剩余时间。SQL 与证据收集由范围上限和候选预算约束，不会被中途打断。单次搜索的最坏情况是 planner 超时加保底窗口。
- 可选的 reranker 只用预算内的剩余时间：截止后不再发起模型调用，每次调用的超时不超过剩余时间。

### 11.2 Reranker（骨架，默认关闭）

- 文本验证器只看照片已存储的文本（描述、标签、OCR）与查询要求的关系，只处理证据仍为 unknown 的关系，只发给排名最前的若干候选。
- 它只能把 unknown 关系升为 uncertain。升为 matched 的开关 `reranker_allow_relation_match` 默认关闭，需要在真实标注集上验证后才能打开。
- 调用失败时关系保持 unknown；提示词不猜测人物身份；没有存储文本的照片不发送。视觉复核声明为未实现，不伪造结果。

### 11.3 纯事实查询放不下时

真实库里一个年份的照片常常超过候选预算（项目 4：2019 年 4252 张），有时超过范围上限（项目 3：2019 年 7023 张）。修正前：超过候选预算时结果只保留 2000 张，却把数量报成精确；超过范围上限时范围被整个丢弃，查询一张都返回不了。修正后：纯事实范围按最新优先读取，溢出时不丢弃，按候选预算截断，数量报告为非精确（下界），并说明有多少张未被评估。

### 11.4 完整模式基准

`run_search_v3_benchmark.py --mode full` 对一个真实项目运行整个引擎：每条查询一个全新的 planner（不复用计划）、只读数据库会话、取项目自己的 planner 路由与嵌入配置；可以在同一进程、同一数据库上测量 V2 作为基线（结果数、延迟、Top-10 重叠）。需要相关性标注的质量指标报告为 `NOT RUN`。保留集只在改动冻结后运行一次。

### 11.5 未绑定的人物不应让整个查询落空

第一次在真实库上跑完整基准时，40 条 dev 查询里有 3 条提到了未绑定的人物（没有绑定存储的“我”，或库里没有的名字），V3 一张都没返回，V2 对其中两条有结果。原因有两处：已绑定的事实本来圈得出候选，但计划里没有可召回的条件时被判成“没有可执行的条件”；OR 树里只要有一个叶子 SQL 判不了，整棵树就放弃。

修正后：候选只可能来自范围的计划保留范围（第 10.2 节）；布尔范围里 SQL 判不了的事实只取 unknown，树的值不依赖它时照样给出完整匹配（第 10.1 节）。没有绑定存储时，这样的查询给出的是已绑定人物的照片，其余条件逐张判为 unknown，因此是部分匹配；它不会声称完整匹配。
