# AI Photo Lib Search Engine V3：Codex 完整落地实施方案

> 文档状态：Martin 于 2026-12-09 批准的落地方案，原文录入。仅做排版修复（还原被折叠的代码换行、移除网页交互组件残留），未改动内容。
> 落地分支：`feat/search-optimization-v3`（基线 `e9c7761`）。
> 文中 “HEAD `2690ca6` 及当前工作树” 是方案撰写时的参考分析；实际实施以落地分支工作树为准。

这次改造不应该继续在现有 V2 搜索引擎上增加规则、调整 RRF 权重、补充语义字典或者针对某些搜索案例增加特殊判断。

我建议将其定义为一次**搜索核心架构重构（Search Engine Architecture Refactoring）**，目标是从传统的规则增强型混合搜索，演进为真正的 LLM 驱动的组合式语义搜索。

同时，需要建立一套完整的搜索评估体系，否则即使代码全部重构，也无法证明新架构比旧架构更好。

## 一、本次重构的核心目标

| 维度   | 当前 V2                | 目标 V3           |
| ---- | -------------------- | --------------- |
| 查询理解 | LLM + 规则引擎           | LLM 统一语义决策      |
| 查询表达 | 固定 Intent、四层语义结构     | 通用条件树 DSL       |
| 语义知识 | 字典、规则包、Taxonomy      | LLM 动态理解        |
| 人物搜索 | 独立召回、权重增强            | 人物实体绑定与条件求值     |
| 地点搜索 | 多层规则判断               | 地理实体与视觉场景分离     |
| 向量搜索 | 多个查询拼接               | 多条件独立向量检索       |
| 组合查询 | 权重与后置规则              | AND / OR / NOT  |
| 搜索评分 | RRF + Evidence Level | 条件级证据矩阵         |
| 模糊匹配 | 隐式降权                 | 完整匹配与部分匹配分离     |
| 复杂关系 | 特殊规则及固定权重            | 关系证据与模型复核       |
| 泛化能力 | 受预定义类别限制             | 开放式自然语言         |
| 性能优化 | 多阶段串行调用              | 批量推理、并行检索、候选集收敛 |
| 质量验证 | 人工观察搜索结果             | 自动化 Benchmark   |

## 二、目标架构及模块职责

本次实施最重要的架构约束是：

**LLM 负责理解，Grounder 负责绑定，Executor 负责执行，Evidence Engine 负责验证。任何下游模块都不得使用自己的语义字典重新解释用户查询。**

但 LLM 不是照片事实的权威来源。时间、人物身份、GPS、图像内容等仍然需要通过数据库和模型证据进行确认。

## 三、完整 Codex 执行指令

下面的内容可以直接复制给 Codex，在 AI Photo Lib 当前本地工作树中执行。指令包含架构审计、代码重构、数据迁移、前端适配、性能优化、自动化测试和最终验收。

# AI Photo Lib — Search Engine V3 Architecture Refactoring

### 0. 任务定义

你是一名资深 AI 搜索引擎架构师、Python 后端工程师及搜索质量评估工程师。

在 AI Photo Lib 当前代码库的基础上，完成搜索引擎 V3 的设计、实现、测试、性能验证以及旧架构收敛。

本任务不是局部 Bug Fix，也不是继续增强现有规则搜索引擎，而是将现有搜索架构升级为：

**LLM-driven Compositional Semantic Search Engine**

即 LLM 驱动的开放式组合语义搜索引擎。

用户应当能够通过任意自然语言描述照片内容，包括时间、地点、人物、事件、活动、物体、场景、属性、关系及复杂逻辑组合。

典型查询：

- 2019年我和苗苗在海边放风筝。
- 去年张家口的滑雪照片。
- 苗苗穿红色衣服的照片。
- 上海或者杭州拍摄的夜景。
- 没有人的雪山照片。
- 小朋友在草地上追狗。
- 有动物的照片。
- 看起来很孤独的照片。
- 我们在户外吃饭，最好是晚上。
- 2018年夏天用iPhone拍摄的照片。

以上查询只是用于验证泛化能力的案例，不允许针对这些案例建立专用搜索规则、关键词字典、Intent Handler 或硬编码语义策略。

必须实际完成代码实现与测试，不允许只输出架构分析、实施计划或伪代码后结束任务。

### 1. 总体架构原则

#### 1.1 Single Semantic Decision Center

LLM Query Planner 是唯一负责开放式自然语言语义理解的组件。

LLM 负责：

- 理解用户查询。
- 识别独立搜索条件。
- 理解抽象概念。
- 识别实体引用。
- 理解必要条件与偏好条件。
- 理解 AND、OR、NOT 等逻辑关系。
- 理解人物、对象、场景和活动之间的关系。
- 动态生成检索文本。
- 生成结构化 QueryPlan。

禁止在 Planner 下游继续通过静态语义知识库重新解释用户意图。

#### 1.2 Deterministic Execution

执行引擎必须是确定性的。

允许使用规则处理：

- JSON Schema 校验。
- 数据类型校验。
- 时间区间计算。
- 实体绑定。
- 数据库字段映射。
- 操作符白名单。
- SQL 参数安全。
- 项目权限隔离。
- 资源限制。
- 查询逻辑求值。
- 证据状态判断。
- 错误处理。

禁止通过规则维护：

- 动物语义分类。
- 活动类别。
- 天气语义分类。
- 场景关键词映射。
- 针对具体自然语言词汇的搜索策略。
- 特定 Intent 的特殊加权和过滤规则。

数据库中的真实实体名称、人物别名、地点别名不属于需要删除的语义字典。

#### 1.3 Evidence-driven Search

搜索结果必须来源于可解释的证据，而不是单一向量相似度或最终融合分数。

每张候选照片应当能够回答：

- 满足了哪些查询条件？
- 哪些条件不满足？
- 哪些条件无法确认？
- 证据来自哪里？
- 为什么被返回？
- 为什么被排除？

#### 1.4 Local-first Performance

保留项目现有本地化部署方式。

优先复用现有：

- LLM 服务及 AI Service Profile。
- Embedding 服务。
- Vision AI 服务。
- 人脸识别模块。
- PostgreSQL 及现有向量存储。
- 照片元数据。
- 搜索设置管理。
- Search Debug 功能。
- 搜索 API 及前端。

禁止为了本次重构无必要地引入 Elasticsearch、Redis、独立向量数据库、新的容器服务或额外中间件。

### 2. Phase 0 — Current Architecture Audit

在修改代码之前，先读取当前工作树。

不要假设 HEAD 对应的代码就是用户正在运行的代码。

执行：

```
git status --short
git rev-parse HEAD
git diff --stat
git diff --cached --stat
```

当前参考分析对应 HEAD `2690ca6` 及其未提交修改，但必须以实际工作树为准。

禁止执行：

- git reset --hard
- git clean -fd
- git checkout -- 恢复用户修改
- 强制覆盖现有未提交代码
- 自动提交或推送远程仓库

重点审计以下模块，实际路径以当前仓库为准：

```
apps/api/app/services/search/
apps/api/app/services/query_planner/
```

检查以下组件及其调用关系：

```
orchestrator.py
pipeline_runner.py
search_plan_builder.py
settings_resolver.py
metadata_recall.py
people_recall.py
keyword_recall.py
vector_recall.py
fusion.py
filter_policy.py
post_fusion_pipeline.py

query_understanding_service.py
query_understanding_rule_packs.py
query_understanding_packs/
query_understanding_dictionaries/

llm_query_planner.py
schema.py
mapper.py
presets.py
query_planner_routes_service.py
```

同时审计：

- Photo、Person、Face、Embedding 等数据模型。
- 数据库索引及 migration。
- AI 打标输出结构。
- Embedding 文本构建方式。
- 当前模型路由。
- 搜索结果缓存及失效机制。
- 搜索配置 API。
- SearchDebugPanel。
- 前端搜索结果接口。
- 已有搜索相关测试。
- 服务启动及项目开发规范。

输出实际架构清单：

```
模块名称
当前职责
依赖关系
是否保留
是否改造
是否替换
是否待删除
迁移风险
```

在继续改造前，运行现有搜索测试并记录 V2 基线。

如果已有测试失败，记录失败原因，不得通过删除测试或修改预期值来制造通过结果。

### 3. Phase 1 — Search Benchmark Framework

在重构搜索算法之前建立可重复运行的评估体系。

#### 3.1 建立 Benchmark Dataset

建议目录：

```
tests/search_benchmark/
    fixtures/
        photos.json
        people.json
        queries.json
        embeddings.json
    test_planner_contract.py
    test_grounding.py
    test_boolean_expression.py
    test_retrieval.py
    test_evidence.py
    test_ranking.py
    test_search_integration.py
    test_search_regression.py
```

实际目录遵循项目已有规范。

测试数据至少分为三类：

1. Synthetic Dataset：确定性的人工构造照片元数据与证据。
2. Real Photo Dataset：经过人工标注的真实照片评估集。
3. Unseen Query Dataset：未用于 Prompt 示例或阈值调优的保留测试集。

真实照片测试必须使用授权的本地照片数据，不得向外部服务上传照片或人脸数据。

如果真实数据或模型不可访问，必须明确标记为 BLOCKED 或 NOT RUN，不得使用 mock 测试结果替代真实搜索质量验证。

#### 3.2 Query Benchmark Schema

每条测试查询至少包含：

```
{
  "query_id": "Q001",
  "query": "2019年我和苗苗在海边放风筝",
  "expected_conditions": [
    "capture_time",
    "person:self",
    "person:苗苗",
    "scene:海边",
    "activity:放风筝",
    "relation:共同参与"
  ],
  "expected_logic": "AND",
  "relevant_photo_ids": ["P001"],
  "partial_match_photo_ids": ["P002", "P004"],
  "excluded_photo_ids": ["P003", "P005"],
  "relevance_labels": {
    "P001": 3,
    "P002": 1,
    "P003": 0,
    "P004": 1,
    "P005": 0
  }
}
```

测试标注：

- 3：完整且高度相关。
- 2：完整但相关性较低。
- 1：部分相关。
- 0：不相关或存在必要条件冲突。

#### 3.3 Benchmark Metrics

实现以下指标：

```
Planner Schema Valid Rate
Planner Condition Recall
Planner Logic Accuracy

Grounding Accuracy
Entity Resolution Accuracy

Candidate Recall@50
Candidate Recall@100
Precision@10
Recall@50
NDCG@20
MRR

Required Condition Violation Rate
False Positive Rate
Zero Result Rate

Planner Latency
Embedding Latency
Database Latency
Retrieval Latency
Evidence Evaluation Latency
Reranker Latency
End-to-End Latency
```

对 V2 和 V3 使用相同的：

- 数据快照。
- 查询集合。
- 相关性标注。
- 模型版本。
- 测试机器。
- 缓存测试条件。
- Top K 定义。

输出分组及整体对比结果。

对 Planner 的测试不能仅比较 JSON 字符串或字段顺序，应当比较归一化后的查询条件和逻辑语义。

### 4. Phase 2 — QueryPlan V3 Contract

建立独立的 QueryPlan V3 数据契约。

禁止将 V3 重新映射到旧 SearchQueryPlan、五层词模型或固定 Intent 搜索路径。

#### 4.1 QueryPlan Structure

示例：

```
{
  "version": "3.0",
  "original_query": "2019年我和苗苗在海边放风筝",
  "conditions": [
    {
      "id": "c1",
      "kind": "metadata",
      "field": "capture_time",
      "operator": "range",
      "value": {
        "start": "2019-01-01",
        "end_exclusive": "2020-01-01"
      },
      "source_text": "2019年"
    },
    {
      "id": "c2",
      "kind": "entity",
      "entity_type": "person",
      "reference": "self",
      "source_text": "我"
    },
    {
      "id": "c3",
      "kind": "entity",
      "entity_type": "person",
      "reference": "苗苗",
      "source_text": "苗苗"
    },
    {
      "id": "c4",
      "kind": "semantic",
      "facet": "scene",
      "concept": "海边",
      "retrieval_queries": [
        "海滩与海岸线",
        "海边户外场景"
      ],
      "source_text": "在海边"
    },
    {
      "id": "c5",
      "kind": "semantic",
      "facet": "activity",
      "concept": "放风筝",
      "retrieval_queries": [
        "人物正在放飞风筝",
        "人物手持风筝线操控风筝"
      ],
      "source_text": "放风筝"
    },
    {
      "id": "c6",
      "kind": "relation",
      "predicate": "participates_together",
      "arguments": {
        "participants": ["c2", "c3"],
        "activity": "c5",
        "context": "c4"
      },
      "source_text": "我和苗苗在海边放风筝"
    }
  ],
  "expression": {
    "op": "AND",
    "children": [
      {"ref": "c1"},
      {"ref": "c2"},
      {"ref": "c3"},
      {"ref": "c4"},
      {"ref": "c5"},
      {"ref": "c6"}
    ]
  },
  "preferences": [],
  "scope": "photo",
  "sort": {
    "field": "relevance",
    "direction": "desc"
  }
}
```

以上结构是目标契约示例，可以根据现有 Pydantic 和 JSON Schema 支持进行合理优化，但必须保留组合语义和逻辑树能力。

#### 4.2 Condition Types

初始支持：

```
metadata
entity
semantic
text
relation
```

其中：

- metadata：时间、相机、GPS、媒体类型、EXIF、人数等结构化事实。
- entity：人物、地点、相册等可绑定实体。
- semantic：开放式自然语言概念。
- text：OCR、文字内容、文件名等文本匹配。
- relation：对象之间的语义关系。

Semantic facet 可以包含：

```
scene
activity
object
attribute
appearance
composition
style
emotion
general
```

Facet 仅用于选择适合的检索字段及证据来源。

必须提供通用 facet，不允许因为遇到未知概念而拒绝查询。

#### 4.3 Boolean Expression

实现递归逻辑树：

```
AND
OR
NOT
condition reference
```

支持：

```
AND(
    OR(上海, 杭州),
    夜景
)
```

以及：

```
AND(
    雪山,
    NOT(人物存在)
)
```

必要条件由 expression 定义。

偏好条件由 preferences 单独定义。

禁止在 expression 和 condition.required 之间维护两套可能冲突的必要性定义。

#### 4.4 Schema Validation

使用 Pydantic 或项目现有结构校验方式。

校验内容：

- QueryPlan version。
- Condition ID 唯一性。
- Condition reference 有效性。
- AST 最大深度。
- Condition 最大数量。
- NOT 操作数数量。
- Metadata field 白名单。
- Operator 白名单。
- Range 合法性。
- Relation 参数引用合法性。
- Sort 字段安全性。
- 查询文本长度。
- 模型生成内容资源上限。

初始资源限制建议：

```
max_conditions = 16
max_expression_depth = 5
max_queries_per_condition = 3
max_total_embedding_queries = 24
```

以上参数应集中管理。

超过限制时不得静默删除必要条件，应明确返回查询复杂度限制或采用经过验证的安全降级路径。

### 5. Phase 3 — LLM Query Planner V3

#### 5.1 Planner Responsibility

Planner 只负责生成 QueryPlan V3。

输入包括：

```
original query
current date and timezone
supported search capabilities
available metadata fields
entity reference conventions
QueryPlan JSON Schema
```

不要将完整照片数据库、人物库或大量语义字典注入 Planner Prompt。

#### 5.2 Planner Prompt

构建新的通用 System Prompt。

核心要求：

```
You are the query planner of a photo search engine.

Translate the user's natural-language photo search request
into a structured compositional query plan.

Identify independent factual, semantic, textual, entity
and relational conditions.

Preserve the logical meaning of the original query.

Use AND, OR and NOT to represent necessary conditions.

Represent preferences separately.

Distinguish geographic entities from visual scenes.

Generate concise retrieval queries for each independent
semantic condition.

Do not combine independent semantic conditions into a
single retrieval query.

Do not invent dates, people, locations, entity IDs or
constraints that are not supported by the user's request.

Do not introduce unnecessary mandatory conditions.

Do not generate SQL or executable code.

Do not classify the query into predefined domain intents.

Use open-ended concepts instead of predefined knowledge
dictionaries.

Preserve evidence-relevant source text.

Return exactly one valid JSON object conforming to the
provided schema.
```

根据本地模型能力提供 compact 版本。

不要在 Prompt 中堆积大量针对特定搜索词的 few-shot 示例。

示例应覆盖通用语法结构，而不是具体领域词汇。

#### 5.3 LLM Invocation

保留现有 AI Service Profile 和 query_planner 路由体系。

要求：

- 正常搜索只执行一次 Planner 逻辑调用。
- 支持 Structured Output / JSON Schema。
- 支持本地 OpenAI-compatible API。
- 动态控制 max_tokens，避免复杂计划被固定 512 tokens 截断。
- 保留模型路由探测能力。
- 记录模型、路由、Prompt Version。
- 记录 token、TTFT、总耗时及输出截断情况。

JSON repair 最多进行一次。

超时、重试及备用路由必须共享总 Planner 时间预算，避免串联多个 20 秒超时。

#### 5.4 Planner Failure Handling

处理：

```
planner_timeout
planner_unavailable
schema_validation_failed
output_truncated
unsupported_query
```

允许：

- 使用有效缓存。
- 使用配置的备用 Planner 路由。
- 执行一次受预算限制的 JSON repair。
- 对原始查询执行明确标记的 degraded lexical/semantic retrieval。

禁止在 V3 fallback 中重新调用旧的语义规则引擎，并将结果伪装成正常组合语义搜索。

Degraded search 不得宣称所有必要条件已经验证。

### 6. Phase 4 — Entity & Fact Grounding

建立独立 Grounding 层。

QueryPlan 表示用户希望搜索什么，GroundedQueryPlan 表示这些条件可以绑定到哪些真实数据。

不要修改原始 QueryPlan。

#### 6.1 Person Grounding

支持：

```
exact_name
registered_alias
self_reference
ambiguous_entity
unresolved_entity
```

将人物名称绑定至真实 person_id。

禁止：

- LLM 直接生成 person_id。
- 根据自然语言猜测数据库实体。
- 无提示忽略无法绑定的人物。
- 因识别人名而重新调用 Planner。
- 将人物名简单替换为视觉搜索词。

如果项目尚未实现 self_person_id，则增加与当前用户及项目权限匹配的身份关联机制。

用户可以在设置中选择代表自己的人脸人物。

如果没有完成绑定：

```
{
  "condition_id": "c2",
  "status": "unresolved",
  "reason": "self_person_not_configured"
}
```

如果多人同名，返回候选实体及歧义状态。

对于多个必要人物，应能够验证同一张照片是否包含全部人物，而不是只包含其中一人。

#### 6.2 Temporal Grounding

统一处理：

- 年、月、日。
- 精确日期。
- 相对时间。
- 时间范围。
- 季节。
- 比较条件。

LLM 负责识别时间语义。

确定性组件负责日历计算、边界校验及时区转换。

时间范围采用半开区间：

```
start <= capture_time < end_exclusive
```

使用实际项目或用户配置的时区。

不得将所有没有拍摄时间的照片自动使用文件修改时间作为可靠拍摄时间。

必须保留时间字段来源及可靠性。

#### 6.3 Geographic Grounding

区分：

```
geographic_entity
visual_scene
location_clue
```

例如：

```
上海 → geographic_entity
海边 → visual_scene
外滩 → geographic_entity 或特定视觉地点
```

地理实体通过现有 GPS、地点名称、行政区、数据库已有地理数据进行绑定。

视觉场景由语义检索处理。

真实地点别名和行政区数据可以保留，不属于开放式语义字典。

禁止：

- 因某个词出现在 location 字段中，就自动改变 Planner 的语义类型。
- 将所有无法绑定的地点直接转为普通视觉场景。
- 因无法验证 GPS 而声称照片一定不在该地点。
- 无条件从所有语义层剥离地名。

地点证据不足时，标记为 unknown 或 uncertain。

#### 6.4 Grounding Output

每个条件绑定后至少包含：

```
condition_id
grounding_status
resolved_value
evidence_source
confidence
diagnostics
```

Grounding 层不得修改原始布尔表达式。

### 7. Phase 5 — Search Execution Engine

实现独立的通用查询执行器。

建议逻辑模块：

```
execution_planner
candidate_retrieval
metadata_retriever
people_retriever
lexical_retriever
vector_retriever
evidence_collector
```

根据条件类型选择执行能力，而不是根据用户 Intent 选择固定 pipeline。

#### 7.1 Hard Constraints

仅当条件的逻辑位置允许，并且证据可靠时，执行 SQL 硬约束下推。

例如：

```
AND(
    2019年,
    苗苗,
    海边,
    放风筝
)
```

可以优先约束时间及已确认人物候选集。

但是：

```
OR(
    AND(2019年, 苗苗),
    2020年
)
```

不能将 2019 年或苗苗错误地下推为全局过滤条件。

必须实现逻辑安全的 Predicate Pushdown。

存在 OR、NOT、未知证据时，必须保证优化不会改变查询语义。

完整匹配和部分匹配应使用可区分的候选集策略。

不能因为某个字段未知而永久丢失可能相关的照片。

所有 SQL 查询必须使用参数绑定或 ORM 安全表达式。

任何检索路径均必须执行项目权限范围限制。

#### 7.2 Retriever Interface

统一 Retriever 返回契约：

```
class RetrievalHit:
    photo_id: str
    condition_id: str
    source: str
    raw_score: float | None
    rank: int | None
    evidence: dict
```

支持：

```
metadata
face_index
lexical_index
text_embedding
visual_embedding
ocr
vision_verification
```

Retriever 只能提供证据，不得独立决定整张照片是否满足完整查询。

#### 7.3 Multi-Condition Retrieval

假设查询包含：

```
c4 = 海边
c5 = 放风筝
```

必须分别执行：

```
retrieve(c4)
retrieve(c5)
```

不得将 c4 和 c5 的 retrieval_queries 拼接成唯一向量查询。

允许额外生成一个完整语义描述的全局向量，用于补充候选召回或排序。

独立条件之间不能共享同一个最终匹配分数。

#### 7.4 Candidate Union and Rescoring

大候选集：

```
candidate_ids =
    UNION(
        semantic_condition_1_top_k,
        semantic_condition_2_top_k,
        lexical_top_k,
        optional_global_top_k
    )
```

之后对所有候选补算必要条件的证据及向量分数。

禁止直接对多个 ANN Top K 结果求交集并作为最终 AND 匹配。

某张照片未进入某一路 Top K，不代表该照片不满足该条件。

未召回和不匹配是两个不同概念。

必须记录：

```
candidate_budget
retriever_top_k
retrieved_count
deduplicated_count
rescored_count
budget_exhausted
retrieval_truncated
```

#### 7.5 Adaptive Retrieval

根据候选集大小决定：

- 小候选集：优先执行候选集内精确向量距离计算。
- 大候选集：使用现有 ANN 或其他向量索引。
- 过滤条件选择性较高：验证数据库执行计划，避免 ANN 过滤后召回不足。
- 候选不足：在预算范围内增加召回深度。
- 达到预算上限：返回明确的截断状态。

使用实际 PostgreSQL / 向量扩展版本支持的能力。

禁止在没有测试执行计划之前假设索引一定有效。

#### 7.6 Parallel Execution

并行执行独立检索任务。

要求：

- Embedding 请求尽可能 batch。
- 相同检索文本去重。
- 支持有限并发。
- 设置总查询 deadline。
- 支持取消超时任务。
- 避免多个协程共享非线程安全的数据库 Session。
- 避免 N+1 SQL 查询。
- 避免 LLM、Embedding、Vision 同时无上限占用本地推理资源。

### 8. Phase 6 — Evidence Evaluation Engine

替换以 RRF、固定 Intent 和 A-F Evidence Level 为主的最终结果决策机制。

#### 8.1 Evidence Contract

每个照片、每个条件分别生成证据：

```
{
  "photo_id": "P001",
  "condition_id": "c5",
  "status": "matched",
  "score": 0.88,
  "sources": [
    {
      "type": "activity_tags",
      "value": "放风筝"
    },
    {
      "type": "text_embedding",
      "raw_score": 0.79,
      "model_version": "configured-model"
    }
  ],
  "reason": "activity evidence supports the condition"
}
```

Evidence 状态：

```
matched
contradicted
uncertain
unknown
```

定义：

- matched：证据达到该证据类型的有效判定要求。
- contradicted：存在可靠的相反证据。
- uncertain：有证据但不足以确认。
- unknown：缺乏有效证据。

必须区分：

```
没有召回
没有数据
相似度较低
有明确反证
```

低向量相似度不能直接作为可靠反证。

#### 8.2 Boolean Evaluation

实现统一逻辑求值器。

将 uncertain 和 unknown 在布尔求值时映射为 UNKNOWN，同时保留原始证据状态。

使用三值逻辑：

```
TRUE
FALSE
UNKNOWN
```

AND：

```
TRUE AND TRUE = TRUE
TRUE AND UNKNOWN = UNKNOWN
FALSE AND UNKNOWN = FALSE
```

OR：

```
TRUE OR UNKNOWN = TRUE
FALSE OR UNKNOWN = UNKNOWN
FALSE OR FALSE = FALSE
```

NOT：

```
NOT TRUE = FALSE
NOT FALSE = TRUE
NOT UNKNOWN = UNKNOWN
```

必须覆盖递归嵌套表达式。

不得把没有识别人脸解释为照片中没有人。

不得把没有检测到物体解释为该物体一定不存在。

#### 8.3 Relation Evaluation

关系条件必须独立验证。

例如：

```
苗苗穿红色衣服
```

以下三项同时出现，并不能证明关系成立：

```
苗苗存在
红色衣服存在
人物存在
```

需要结合人物区域、属性归属、文字描述或视觉证据判断红色衣服是否属于苗苗。

同理：

```
我和苗苗一起放风筝
```

不能仅根据两个人物、风筝和海边同时存在，判定两人共同参与活动。

如果当前模型或数据无法验证关系，必须标记为 unknown 或 uncertain。

不得伪造关系验证能力。

默认查询 scope 为 photo，即同一照片。

跨多张照片的事件级关系检索必须在存在真实事件索引及证据模型后单独启用。

#### 8.4 Result Groups

返回：

```
matched
partial_match
excluded
```

规则：

```
expression = TRUE
    → matched

expression = UNKNOWN
    → partial_match candidate

expression = FALSE
    → excluded
```

部分匹配不能仅因为所有条件均未知就被返回。

必须满足最低正向证据要求，并结合查询条件覆盖度判断相关性。

完整匹配与部分匹配分组展示。

默认不将存在可靠必要条件冲突的照片混入普通结果。

如果用户希望主动放宽条件，必须明确表示哪些条件被放宽，不能静默改变查询含义。

### 9. Phase 7 — Ranking Engine

#### 9.1 Two-stage Ranking

第一阶段：

```
evaluate_expression()
classify_result_group()
```

第二阶段：

```
rank_within_group()
```

禁止通过加权总分弥补必要条件冲突。

#### 9.2 Ranking Features

采用通用排序因子：

```
semantic_coverage
semantic_strength
weakest_required_semantic_score
global_semantic_similarity
evidence_reliability
preference_score
```

必要事实条件主要负责资格判断，不应该由于时间和人物完全匹配而掩盖视觉语义不匹配。

对于 AND 语义条件，可以采用经校准分数的加权几何平均。

对于 OR，按成立分支计算相关性，不惩罚未被选择的其他分支。

对于 NOT，单独根据排除条件的证据结果处理。

未知分数不能在所有情况下直接赋值为 0 或 1。

不同 Embedding 模型的原始相似度不得直接进行横向比较。

#### 9.3 RRF Scope

允许保留 RRF 作为多路候选召回的辅助融合手段。

但不得继续使用 RRF 作为最终完整匹配资格判定机制。

移除 V3 路径中的：

- person × scene 固定 20.0 加权。
- 针对 animal、weather、activity 的专用门槛。
- 特定语义词的惩罚规则。
- 旧 Evidence Level A-F 的最终判定依赖。
- 针对特定搜索案例的固定 Boost。

#### 9.4 Configuration

排序权重、召回预算、并发数、相似度校准参数统一由配置体系管理。

禁止分散硬编码在多个模块。

能够复用现有 search settings 时优先复用。

新旧配置需要版本区分、合法范围和安全默认值。

任何调优必须基于 Benchmark，不得为让某个测试案例通过而单独调整领域参数。

### 10. Phase 8 — Photo Semantic Index

先审计现有照片 Embedding 的实际输入内容。

#### 10.1 Stage A: Reuse Existing Embeddings

第一阶段优先复用：

```
caption
scene_tags
object_tags
activity_tags
search_keywords
OCR
existing embeddings
```

先完成查询侧多条件独立检索。

测量当前综合 Embedding 是否足以支持开放式语义召回。

不得假设当前 Embedding 可以准确表示所有视觉关系。

#### 10.2 Stage B: Multi-facet Index

根据 Benchmark 和实际索引效果决定是否增加照片侧多维度索引。

建议支持：

```
global
scene
activity
object
attribute
```

逻辑数据结构：

```
photo_id
project_id
embedding_type
model_identifier
model_version
source_hash
embedding
updated_at
```

允许未来增加其他类型。

不要为每个自然语言概念创建数据库字段或索引。

#### 10.3 Index Compatibility

确保：

- Query Embedding 与 Photo Embedding 使用兼容向量空间。
- 维度一致。
- 距离度量一致。
- 模型版本一致。
- 文本构建版本可追踪。
- Stale embedding 可检测。

不允许直接比较不兼容的文本向量与图像向量。

缺少某个 facet 索引时，允许使用综合向量作为回退证据，但必须记录证据来源及局限性。

#### 10.4 Migration

如需数据库迁移：

- 使用现有 migration 框架。
- 不破坏现有照片数据。
- 不删除原始照片。
- 不要求一次性重新扫描完整照片库。
- 支持增量索引及后台 backfill。
- 支持失败重试。
- 支持暂停和恢复。
- 支持进度统计。
- 支持迁移期间双版本读取或兼容读取。
- 记录索引版本。

仅在验证迁移完成并具备回滚方案后，才考虑删除旧索引。

### 11. Phase 9 — Optional Semantic Reranker

设计独立的 reranking capability。

初期允许：

```
none
text_reranker
llm_text_verifier
vision_verifier
```

必须能够在不配置 Reranker 的情况下运行 V3。

#### 11.1 Text Reranking

使用已有 caption、tags、OCR、结构化证据，重新判断复杂语义条件。

#### 11.2 Vision Verification

当查询包含复杂关系、动作、属性归属，且现有证据不足时：

仅对有限候选缩略图调用 Vision AI。

初始建议：

```
reranker_enabled = false
reranker_top_k = 10
max_vision_concurrency = 1
```

以上参数可配置。

默认关闭额外视觉复核路径，防止本地搜索延迟大幅增加。

如启用严格关系匹配，需要先完成 Reranker 及相应证据能力的真实模型验证。

如果 Reranker 不可用，相关关系条件继续保持未知状态。

Vision 模型不能自行猜测未绑定人物的真实身份。

#### 11.3 Verification Output

必须输出条件级验证结果，而不是只输出整张图片相关性分数。

包括：

```
condition_id
status
confidence
evidence_description
model_identifier
```

Reranker 不得覆盖可靠的结构化事实冲突。

### 12. Phase 10 — API & Frontend Integration

保持现有 API 尽可能向后兼容。

增加可选搜索结果字段：

```
{
  "search_version": "v3",
  "search_status": "complete",
  "matched_count": 12,
  "partial_match_count": 8,
  "counts_exact": false,
  "results": [],
  "partial_results": [],
  "warnings": [],
  "debug": {}
}
```

实际字段适配现有接口。

注意 ANN 候选集受到召回预算限制时，不能将候选数量伪装为全库精确匹配总数。

必须实现稳定排序及分页。

同一搜索会话内：

- 结果分组一致。
- 分页不重复、不遗漏已生成候选。
- 排序分数相同时使用稳定 photo_id 等字段进行 tie-break。

#### 12.1 Search Result UI

支持展示：

```
最佳匹配
其他可能相关的照片
```

用户默认优先看到完整匹配。

如果没有完整匹配，应提示：

“未找到满足全部条件的照片，以下照片可能相关。”

不得静默忽略必要条件。

#### 12.2 Query Interpretation UI

在搜索调试或可展开区域展示：

```
时间：2019年
人物：我、苗苗
场景：海边
活动：放风筝
关系：共同参与
```

对无法绑定的实体显示明确提示。

例如：

```
尚未配置“我”对应的人物身份。
```

普通用户不需要理解内部 DSL。

#### 12.3 Settings

在现有系统设置体系中集中管理 V3 搜索配置。

建议：

```
Search Engine Version
Planner Profile
Planner Timeout
Candidate Budget
Semantic Top K
Embedding Batch Size
Retrieval Concurrency
Evidence Threshold Profile
Ranking Weights
Partial Match Policy
Reranker Enabled
Reranker Top K
```

配置分为基础设置和高级设置。

不要在正常用户页面暴露大量内部算法参数。

### 13. Phase 11 — Search Debug & Observability

升级 SearchDebugPanel，使其能够解释完整 V3 搜索过程。

每次查询至少记录：

```
{
  "search_version": "v3",
  "trace_id": "unique-trace-id",
  "planner": {
    "model": "",
    "route": "",
    "prompt_version": "",
    "latency_ms": 0,
    "invocation_count": 1,
    "repair_count": 0,
    "cache_hit": false,
    "status": "success"
  },
  "query_plan": {},
  "grounding": [],
  "execution_plan": {},
  "retrieval": {
    "metadata_candidates": 0,
    "people_candidates": 0,
    "lexical_candidates": 0,
    "semantic_candidates_by_condition": {},
    "merged_candidates": 0,
    "rescored_candidates": 0,
    "truncated": false
  },
  "evaluation": {
    "matched": 0,
    "partial_match": 0,
    "excluded": 0,
    "unknown_conditions": {},
    "excluded_reasons": {}
  },
  "latency_ms": {
    "planner": 0,
    "grounding": 0,
    "embedding": 0,
    "database": 0,
    "retrieval": 0,
    "evaluation": 0,
    "reranking": 0,
    "total": 0
  }
}
```

支持抽样展示单张照片的条件级 Evidence Matrix。

至少可以诊断：

- Planner 是否遗漏查询条件。
- Planner 是否错误生成硬约束。
- 人物实体是否绑定失败。
- 地点是否被错误识别。
- 时间过滤是否准确。
- 某个条件是否未执行检索。
- 候选集在哪一步减少。
- 某张照片为什么被排除。
- 搜索是否受到候选预算限制。
- 查询是否发生降级。
- 耗时来自哪个服务。

禁止无控制地输出全部照片证据、人脸向量或敏感数据到生产日志。

调试信息必须遵循项目权限隔离，并限制样本数量。

### 14. Phase 12 — Performance Optimization

#### 14.1 Planner Cache

缓存键至少考虑：

```
project_id
query
planner_model
planner_endpoint/profile
prompt_version
schema_version
current_date/time_context
timezone
```

如果模型需要使用用户身份上下文，还必须考虑相关用户范围。

相对时间查询跨日期边界必须失效。

QueryPlan Cache 和 Grounding Cache 分离。

人物改名、别名变更、self_person_id 变更，不应错误复用旧 Grounding 结果。

#### 14.2 Embedding Cache

缓存：

```
model_version + normalized_retrieval_text
```

支持批量 Embedding 和重复文本去重。

#### 14.3 Result Cache

缓存键及失效机制至少覆盖：

```
project/user authorization scope
search version
query plan
search settings revision
photo metadata revision
face/person revision
embedding revision
model configuration revision
```

不得跨项目复用不属于当前项目的搜索结果。

不得缓存并永久复用已降级或未完成的结果。

#### 14.4 Latency Budget

将 Planner、Embedding、Retrieval、Reranker 分别计时。

避免：

- 人物残余查询触发第二次 Planner。
- 多个语义条件串行调用 Embedding API。
- 每张候选照片执行独立 SQL 查询。
- 重复加载完整照片元数据。
- 每次查询重新扫描全库。
- 对大量候选逐一执行 LLM 或 Vision 推理。

冷缓存、热缓存及模型已加载和未加载场景必须分别统计。

不能使用缓存命中数据证明冷查询性能已经改善。

### 15. Phase 13 — Legacy Cleanup

建立明确的 V2 到 V3 迁移清单。

#### 15.1 Keep

原则上保留：

```
AI Service Profile
Model Routing
Photo Metadata
EXIF Extraction
Face Recognition
Person Management
Embedding Service
Vision AI
Database Access Layer
Search API
Settings Framework
Cache Infrastructure
```

#### 15.2 Refactor

重点改造：

```
SearchOrchestrator
SearchPipelineRunner
SearchPlanBuilder
MetadataRecall
PeopleRecall
KeywordRecall
VectorRecall
SearchDebug
SearchSettings
```

#### 15.3 Replace

通过 V3 原生实现逐步替换：

```
Old QueryPlan Mapping
Fixed Intent Routing
Semantic Rule Packs
Domain-specific Semantic Expansion
Final RRF-based Ranking
A-F Evidence Filtering
Hardcoded Semantic Boosts
```

#### 15.4 Remove After Validation

审计并在满足迁移条件后删除：

```
query_understanding_packs/
query_understanding_dictionaries/
legacy semantic profiles
unused intent handlers
unused semantic taxonomy expansion
obsolete mapper branches
obsolete settings
dead imports
dead tests
```

如果这些模块仍被 V2、其他 API 或非搜索功能引用，不得直接删除。

先完成调用方迁移。

禁止为了删除旧规则而在新模块重新创建相同规则。

禁止将旧语义字典换个名称继续保留。

### 16. Implementation Structure

推荐目标目录结构：

```
apps/api/app/services/search/
    orchestrator.py
    settings_resolver.py

    v3/
        __init__.py
        contracts.py
        planner.py
        planner_prompt.py
        plan_validator.py

        grounding/
            person.py
            temporal.py
            geographic.py
            service.py

        execution/
            compiler.py
            executor.py
            candidates.py

        retrievers/
            base.py
            metadata.py
            people.py
            lexical.py
            vector.py

        evidence/
            contracts.py
            collector.py
            evaluator.py
            boolean_logic.py
            relation.py

        ranking/
            ranker.py
            calibration.py

        reranking/
            base.py
            text.py
            vision.py

        result_builder.py
        debug.py
        cache.py
```

目录结构仅为建议。

应根据实际代码组织复用现有组件，避免无意义地拆分大量仅包含一个小函数的文件。

核心要求是职责分离，而不是必须创建上述所有文件。

### 17. Rollout and Compatibility

实现可配置版本切换：

```
search_engine_version = v2 | v3
```

实施顺序：

1. 冻结 V2 Benchmark 基线。
2. 实现 V3 QueryPlan。
3. 实现 Grounding。
4. 实现通用执行器。
5. 实现条件级 Evidence。
6. 接入排序和结果分组。
7. 完成 API、设置和 Debug。
8. 执行 V2/V3 对比测试。
9. 完成真实模型及真实照片测试。
10. 满足验收门槛后切换默认版本。
11. 最终清理 V2 Legacy 代码。

允许通过测试模式使用相同查询同时执行 V2 和 V3，以便比较。

不要默认让生产搜索同时执行两个引擎，避免额外计算成本。

不得在尚未验证 V3 时删除 V2 回滚能力。

### 18. Required Deliverables

必须交付：

```
1. V3 Architecture Document
2. QueryPlan V3 JSON Schema
3. Search Engine V3 Implementation
4. Entity Grounding Implementation
5. Multi-condition Retrieval
6. Evidence Evaluation Engine
7. Boolean Expression Evaluator
8. Ranking Engine
9. API Compatibility Changes
10. Search Settings Integration
11. Search Debug Integration
12. Database Migration（如需要）
13. Automated Test Suite
14. V2/V3 Benchmark Comparison
15. Legacy Cleanup Report
16. Migration and Rollback Guide
```

最终报告必须包含：

```
Implemented
Partially Implemented
Not Implemented
Blocked
Tested
Not Tested
Known Limitations
Remaining Risks
Changed Files
Migration Requirements
Performance Comparison
```

不得将未实现的模型能力标记为已实现。

不得将 mock 数据的通过结果描述为真实照片搜索质量已经通过验证。

不得虚构测试结果、性能数据、命令输出或 Benchmark 指标。

### 19. Final Instruction

以当前工作树为基础执行本任务。

不要停留在方案设计阶段。

按 Phase 逐步完成实际代码修改及测试，每完成一个阶段运行相应测试并记录结果。

优先保证：

```
Architecture Correctness
Semantic Generalization
Search Accuracy
Evidence Explainability
Local Performance
Maintainability
```

当功能完整性、性能和复杂度发生冲突时，优先采用可以通过 Benchmark 验证的最小合理实现。

不要为了追求架构形式而引入不必要的服务和复杂抽象。

不要针对任何示例查询写专门的生产代码。

最终目标：

LLM 负责理解世界和用户语义。

数据库提供真实照片数据。

检索器提供候选及证据。

通用执行器完成逻辑计算。

搜索结果反映用户真实查询意图，而不是预先定义的语义规则。

保留用户现有代码修改，仅在本地工作树完成实施，不自动 commit 或 push。

## 四、必须通过的验收测试

上面的实施指令解决的是怎么建设 V3。下面的验收标准解决的是**怎么证明 V3 真正有效，而不是仅仅换了一套代码架构。**

建议将本节一并提交给 Codex，作为 Definition of Done。

### 4.1 核心组合查询测试

测试查询：

**2019年我和苗苗在海边放风筝。**

构建以下人工标注的测试照片集。

**P001 · 两人在海边放风筝**

完整匹配

2019年 · 我、苗苗

所有条件及共同参与关系均有证据

**P002 · 两人在海边合影**

部分匹配

2019年 · 我、苗苗

缺少放风筝的活动证据

**P003 · 两人在海边放风筝**

排除

2023年 · 我、苗苗

拍摄时间存在明确冲突

**P004 · 两人在海边，附近有人放风筝**

部分匹配

2019年 · 我、苗苗

无法确认两人参与放风筝

**P005 · 两人在公园放风筝**

排除

2019年 · 我、苗苗

经人工确认场景不符合

**P006 · 人物在海边放风筝**

部分匹配

未知年 · 部分人脸未识别

视觉相关，但时间和人物证据缺失

上述是人工构造的测试场景，不是实际照片库中的测试结果。

必须满足以下断言：

```
assert "P001" in result.matched
assert "P002" in result.partial_matches
assert "P004" in result.partial_matches
assert "P006" in result.partial_matches
assert "P003" not in result.matched
assert "P005" not in result.matched
assert result.planner_invocation_count == 1
```

其中关系证据需要通过测试 Fixture 显式提供；真实模型无法验证共同参与时，不能将 P001 自动判定为完整匹配。

### 4.2 搜索泛化测试矩阵

至少覆盖以下 30 类查询。

| ID  | 测试查询            | 主要验证能力       |
| --- | --------------- | ------------ |
| Q01 | 2019年的照片        | 时间过滤         |
| Q02 | 去年1月份的照片        | 相对时间         |
| Q03 | 2018年到2020年的照片  | 时间范围         |
| Q04 | 夏天拍的照片          | 跨年季节条件       |
| Q05 | 苗苗的照片           | 人物绑定         |
| Q06 | 我和苗苗的合照         | 多人物 AND      |
| Q07 | 苗苗或者小明的照片       | 多人物 OR       |
| Q08 | 有动物的照片          | 上位概念泛化       |
| Q09 | 哺乳动物的照片         | 抽象分类理解       |
| Q10 | 有水上运动的照片        | 活动泛化         |
| Q11 | 在海边拍的照片         | 视觉场景         |
| Q12 | 在上海拍的照片         | 地理实体         |
| Q13 | 上海的夜景           | 地点 + 场景      |
| Q14 | 去年张家口的滑雪照片      | 时间 + 地点 + 活动 |
| Q15 | 2019年我和苗苗在海边放风筝 | 多条件及关系       |
| Q16 | 苗苗穿红色衣服         | 属性归属关系       |
| Q17 | 一只狗在追小朋友        | 主客体关系        |
| Q18 | 小朋友在追一只狗        | 反向关系区分       |
| Q19 | 没有人的雪山          | NOT 及缺失证据    |
| Q20 | 上海或者杭州的夜景       | 嵌套逻辑         |
| Q21 | 有狗但没有猫的照片       | AND + NOT    |
| Q22 | iPhone拍的照片      | EXIF         |
| Q23 | 去年用iPhone拍的照片   | EXIF + 时间    |
| Q24 | 人数超过5人的照片       | 数值条件         |
| Q25 | 有星巴克招牌的照片       | OCR + 语义     |
| Q26 | 看起来很孤独的照片       | 抽象情绪         |
| Q27 | 像电影海报一样的照片      | 视觉风格         |
| Q28 | 具有对称构图的照片       | 构图语义         |
| Q29 | 户外吃饭，最好是晚上      | 必要条件 + 偏好    |
| Q30 | 冰箱上贴着很多旅行纪念品    | 未预定义的复杂场景    |

Codex 还应额外生成同义表达、语序变化、口语化表达、中英文混合表达及未见过的查询测试集。

不允许把以上 30 个案例全部写入 Planner Prompt，再使用相同案例证明泛化能力。

### 4.3 逻辑引擎自动化测试

要求覆盖全部 AND、OR、NOT 真值组合，并测试递归表达式和 SQL 过滤下推是否保持相同逻辑语义。

三值逻辑参考（条件 A / 条件 B / 操作 → 结果）：

- AND：TRUE AND TRUE = TRUE；TRUE AND UNKNOWN = UNKNOWN；FALSE AND UNKNOWN = FALSE。
- OR：TRUE OR UNKNOWN = TRUE；FALSE OR UNKNOWN = UNKNOWN；FALSE OR FALSE = FALSE。
- NOT：NOT TRUE = FALSE；NOT FALSE = TRUE；NOT UNKNOWN = UNKNOWN。

UNKNOWN 的结果分组资格为“可能部分匹配”，且 UNKNOWN 还需要满足最低正向证据要求，才能作为部分匹配展示。

这部分应做到 100% 确定性测试通过。

## 五、量化验收指标

以下数值是建议的 V3 发布门槛，并非当前系统的实测数据。

### 5.1 搜索质量验收

| 验收指标                  | 建议目标   |
| --------------------- | ------ |
| Planner Schema 有效率    | ≥ 99%  |
| Planner 条件识别召回率       | ≥ 95%  |
| Planner 逻辑表达准确率       | ≥ 95%  |
| 已知唯一人物实体绑定准确率         | 100%   |
| 确定性时间范围测试通过率          | 100%   |
| Boolean Logic 测试通过率   | 100%   |
| 明确必要条件冲突率（完整匹配组）      | 0%     |
| 项目间数据泄漏               | 0      |
| Candidate Recall@100 | ≥ 95%  |
| Precision@10         | ≥ 85%  |
| NDCG@20              | ≥ 0.85 |
| Recall@50            | ≥ 90%  |
| 未知证据错误标记为已验证          | 0      |
| 新增生产语义规则字典            | 0      |

Precision、Recall、NDCG 等指标应在明确的相关性标注、检索预算和结果分组口径下计算，同时报告 V2 与 V3 的结果。

对于关系验证、抽象语义等难度较高的查询，需要单独报告指标，不能让简单日期查询的高准确率掩盖复杂语义查询的失败。

### 5.2 性能验收

考虑到 AI Photo Lib 使用本地模型和本地数据库，我建议将系统执行开销和模型推理开销分开验收。

| 性能指标                  | 建议目标          |
| --------------------- | ------------- |
| 正常查询 Planner 调用次数     | 1 次           |
| 语义向量 Batch API 调用次数   | 支持批处理时原则上 1 次 |
| 热缓存完整查询 P95           | ≤ 300 ms      |
| 非模型执行开销 P95，1 万照片     | ≤ 300 ms      |
| 非模型执行开销 P95，10 万照片    | ≤ 1,000 ms    |
| 未开启 Reranker 的冷查询 P95 | 不高于 V2 基线 10% |
| N+1 查询                | 0             |
| 无预算限制的全库扫描            | 0             |
| 无预算限制的视觉复核            | 0             |

性能测试必须注明硬件、模型、照片数量、向量维度、索引状态和缓存状态。

不能因为更换了更快的模型，就认为搜索引擎代码优化已经成功；也不能因为增加了大量模型调用提高准确率，就忽略用户实际搜索体验。

### 5.3 Benchmark 最终报告格式

要求 Codex 输出类似以下内容，使用真实实测数据填充：

| Metric                       | V2 Baseline | V3 Actual | Delta | Status  |
| ---------------------------- | ----------- | --------- | ----- | ------- |
| Planner Condition Recall     | 待测          | 待测        | —     | Pending |
| Precision@10                | 待测          | 待测        | —     | Pending |
| Recall@50                   | 待测          | 待测        | —     | Pending |
| NDCG@20                     | 待测          | 待测        | —     | Pending |
| Required Condition Violation | 待测          | 待测        | —     | Pending |
| Cold Search P95              | 待测          | 待测        | —     | Pending |
| Warm Search P95              | 待测          | 待测        | —     | Pending |
| Planner Calls                | 待测          | 待测        | —     | Pending |

建议至少使用 100 条人工标注查询，其中至少 30 条是没有参与 Prompt 设计和参数调优的保留查询。

在相同硬件和数据快照下，进行多次重复测试并报告 P50、P95。没有执行的测试必须标记为 NOT RUN。

## 六、建议的开发优先级

虽然上面的 Codex 指令覆盖了完整目标架构，但我不建议一次性重构所有组件，尤其不建议一开始就重新生成全部照片的 Embedding。

### P0 — 核心搜索架构

最高优先级

**Milestone 1：建立验证基础**

代码审计、V2 基线、Benchmark、测试 Fixture。

**Milestone 2：LLM Planner V3**

新 DSL、Prompt、结构化输出、实体 Grounding，解除对语义规则引擎的依赖。

**Milestone 3：组合式检索**

独立向量检索、候选集收敛、AND / OR / NOT、条件级 Evidence。

交付门槛：能够执行开放式组合查询，并通过核心正确性测试。

### P1 — 搜索质量与性能

**Milestone 4：Ranking 与 Debug**

结果分组、证据解释、设置页面、SearchDebugPanel。

**Milestone 5：性能优化**

Batch Embedding、并行召回、缓存、数据库索引及执行计划。

**Milestone 6：真实数据 Benchmark**

V2/V3 对比、未见查询验证、真实照片搜索质量验收。

交付门槛：V3 达到发布指标，可以切换为默认引擎。

### P2 — 高级能力与代码收敛

**Milestone 7：Multi-facet Photo Index**

按实际质量瓶颈决定是否增加多维照片向量。

**Milestone 8：Semantic Reranker**

复杂视觉关系、属性归属、有限候选复核。

**Milestone 9：Legacy Cleanup**

完成迁移验证后删除 V2、规则包和无效配置。

交付门槛：系统架构收敛，不再长期维护两套语义决策系统。

## 七、项目实施验收清单

共 28 项。

### 架构验收（5）

- [ ] V3 使用独立 QueryPlan 契约
- [ ] LLM 是唯一开放式语义理解组件
- [ ] V3 不依赖旧语义规则包
- [ ] 取消固定 Intent 搜索分支
- [ ] 支持通用递归逻辑表达式

### 功能验收（8）

- [ ] 支持时间与 EXIF 精确查询
- [ ] 支持人物实体及 self 身份绑定
- [ ] 支持多个独立语义条件
- [ ] 支持 AND / OR / NOT
- [ ] 支持必要条件及偏好
- [ ] 支持条件级证据
- [ ] 支持完整匹配与部分匹配分离
- [ ] 关系未知时不会伪造匹配

### 工程验收（7）

- [ ] 正常搜索只调用一次 Planner
- [ ] 支持 Embedding 批量请求
- [ ] 具备候选集预算及并行控制
- [ ] 完成缓存失效机制
- [ ] 完成配置页面适配
- [ ] 完成 Search Debug V3
- [ ] 完成权限隔离测试

### 质量与发布验收（8）

- [ ] 完成 V2 基线测试
- [ ] 完成确定性自动化测试
- [ ] 完成真实模型测试
- [ ] 完成真实照片 Benchmark
- [ ] 完成未见查询泛化测试
- [ ] 达到准确率和性能发布门槛
- [ ] 具备版本切换及回滚能力
- [ ] 完成旧代码收敛

## 八、需要特别防止的架构退化

在 Codex 完成代码后，建议重点 Review 以下问题：

| 不应该出现的实现                 | 正确实现                      |
| ------------------------ | ------------------------- |
| 新建 V3 Mapper 映射回 V2      | V3 原生执行契约                 |
| 新建一套 Semantic Dictionary | LLM 动态语义理解                |
| 根据 facet 设置特殊搜索逻辑        | facet 仅选择证据来源             |
| 拼接全部条件生成一个向量             | 条件独立向量化                   |
| 高分覆盖必要条件不匹配              | 逻辑资格判定优先                  |
| 没找到证据就认为条件不成立            | 区分 unknown 和 contradicted |
| Planner 无法理解就静默删除条件      | 明确降级和诊断                   |
| 为测试案例添加生产特殊规则            | 通用能力和保留测试集                |
| 长期保留 V2/V3 双引擎           | 验证完成后收敛                   |
| 仅通过 Mock 就宣布完成           | 真实模型与真实照片验证               |

**本方案的边界说明：**本次设计基于你提供的 HEAD `2690ca6` 及当前工作树搜索栈分析，没有重新访问 GitHub 或实际运行代码。建议的模块目录、性能门槛、召回预算和迁移顺序属于实施设计，需要 Codex 根据实际仓库及 Benchmark 结果进一步确认。

## 九、最终建议

对于 AI Photo Lib，我认为最值得投入的五个核心模块是：

**LLM Query Planner**

30%

理解用户到底想找什么

**Multi-condition Retrieval**

25%

快速找到满足各项条件的候选照片

**Evidence Evaluation Engine**

25%

判断候选照片是否真的满足查询

**Entity Grounding**

10%

准确绑定人物、时间和地点

**Benchmark & Observability**

10%

持续验证搜索能力与回归问题

建议研发投入比例，非运行时搜索评分权重。

不需要一开始就引入更大的模型、更复杂的 Agent 架构或者新的向量数据库。

当前最大的架构瓶颈，是 **LLM 理解出来的语义，没有被下游检索和执行引擎完整、忠实地执行。**

V3 真正需要做到的是让搜索引擎从：

```
Query → Intent → Rules → Recall → Ranking
```

进化为：

```
Query
  → LLM Understanding
  → Compositional QueryPlan
  → Entity Grounding
  → Multi-condition Retrieval
  → Evidence Evaluation
  → Boolean Logic
  → Semantic Ranking
  → Results
```

最终检验架构是否成功的标准，不是“2019年我和苗苗在海边放风筝”这一条查询能否搜到，而是当用户输入一个系统开发者从来没有考虑过的复杂自然语言查询时，系统仍然能够理解、拆解、执行并返回合理的照片结果，**而不需要开发者再修改任何语义规则代码。**
