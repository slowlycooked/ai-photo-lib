# Search Engine V3 — 架构说明（Milestone 1–2）

> 范围：已实现的部分——QueryPlan V3 契约、校验、LLM planner、Grounding、Benchmark 基础。
> 未实现：执行引擎、检索器、证据求值、排序、API / 前端 / 设置 / Debug 集成、迁移、旧代码收敛。
> 方案原文见 [search-engine-v3.md](search-engine-v3.md)；现状审计见 [search-engine-v3-audit.md](search-engine-v3-audit.md)；进度见 [search-engine-v3-status.md](search-engine-v3-status.md)。

## 1. 架构约束

```
LLM 负责理解  →  Grounder 负责绑定  →  Executor 负责执行  →  Evidence Engine 负责验证
```

- 代码位置：`apps/api/app/services/search/v3/`。该包**不 import** V2 的规则引擎、规则包、V2 planner 与 V2 流水线（由 `tests/test_search_v3_boundaries.py` 强制）。
- 允许复用的只有真实数据层：ORM 模型、地点别名数据（`tag_localization.expand_place_aliases`）、现有的 planner 路由解析。
- V2 代码零修改；V3 目前不接入生产搜索路径。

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
| `benchmark/` | `metrics`（指标）、`compare`（条件召回与真值表逻辑等价）、`dataset`（夹具模型）、`runner`（运行与报告） |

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

多个必要人物是否出现在同一张照片，属于 Milestone 3 的执行与证据判断。

## 6. Benchmark

- 夹具：`apps/api/tests/fixtures/search_benchmark/queries.json`（72 条：Q01–Q30、P01–P10 改述 / 口语 / 中英混排、H01–H32 保留集；保留集占 44%）与 `core_composite_case.json`（方案四.4.1 的 P001–P006，含逐条件的显式关系证据）。
- 指标：schema 有效率、条件召回、逻辑准确率、Precision@k、Recall@k、NDCG@k、MRR、候选召回、必要条件冲突率、零结果率、p50 / p95。
- 计划比较基于归一化条件与**真值表逻辑等价**，不比较 JSON 文本。facet 写错不算漏条件；条件种类写错（人物变视觉词、场景变地点实体）算漏条件。多出的必要条件会破坏逻辑等价并被单独报告。
- 报告中未测量的单元格输出 `NOT RUN`，不会填 0。
- CLI：`apps/api/run_search_v3_benchmark.py --mode planner --endpoint-url … --model …`。端点不写死，可由参数或环境变量提供。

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
