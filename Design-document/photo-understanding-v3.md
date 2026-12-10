# Photo Understanding Engine V3 与多维语义索引

日期：2026-12-09（状态更新 2026-12-10）· 状态：**已合入本地 `main`（`5d0e8bb`），未 push；真实库已迁到 `046` 并完成 Stage A facet 回填；V3 Vision 分析与对象—人物绑定尚未 rollout**（Alembic 链 `044 → 045 → 046`）· 需求：《图片标签与语义索引的优化》（Photo Understanding Engine V3 + Semantic Index V3）· 运维：[semantic-index-runbook.md](../Runbook/semantic-index-runbook.md) · 配套：Search Engine V3 在分支 `feat/search-optimization-v3`（未合入 `main`）· 差距与后续需求：[understanding-search-v3-gap-requirements.md](understanding-search-v3-gap-requirements.md)

> 本文描述的是**已经写进代码并有用例覆盖的设计**。凡是只有设计、没有实测的部分（真实模型识别质量、真实库上的索引体积、HNSW 计划），均在第 13 节标为 `NOT RUN`，没有任何估算值冒充结果。

## 1. 定位

把「AI 打标签」升级为「为开放式组合语义搜索提取视觉证据」。一句话概括分工：

| 侧 | 负责 | 本仓库落点 |
|----|------|-----------|
| 图片入库侧（本文） | 理解照片 → 结构化证据 → 语义文档 → 多维向量；对候选照片给出**逐条件证据** | `apps/api/app/photo_understanding/`、`services/semantic_index_service.py` |
| 查询侧（Search Engine V3） | 理解查询 → 拆解条件 → 调用本文的召回与证据接口 → **布尔求值与排序** | `feat/search-optimization-v3` |

两侧只共享「证据类型 + 基础协议」（条件结构、facet、证据状态），**不共享人工维护的语义词典**：本模块里没有任何场景 / 活动 / 对象词表，`constants.py` 只有 facet 与状态这类结构词汇。

## 2. 三层数据模型

| 层 | 表 | 性质 | 可否重建 |
|----|----|------|---------|
| L1 原始事实与证据 | `photos`、`photo_ai_analysis`、`face_detections`、`person_face_assignments`、`photo_object_person_bindings` | 事实来源，含版本与人工修正 | 否 |
| L2 可检索语义文档 | `photo_semantic_documents` | 由 L1 **确定性**生成 | 是 |
| L3 派生索引 | `photo_semantic_embeddings` | 由 L2 文本向量化，带模型版本 | 是 |

L2 / L3 的每一行都能回指到 L1（`evidence_refs`、`source_revision`、`content_hash`），因此可以随时整体重建；旧的 `photo_embeddings` 四向量索引保持原样，用于回滚与 Stage A 兜底。

## 3. 数据契约 PhotoUnderstanding V3（Phase 1）

`app/photo_understanding/contract.py`：独立、版本化的 Pydantic 契约（`schema_version = "3.0"`，JSON Schema 版本 `3.0.0`，由程序注入 Prompt）。

- 维度：`caption`、`scenes`、`objects`、`activities`、`relations`、`visual_attributes`、`atmosphere`、`composition`、`people`、`ocr`、`location_clues`、`quality`。概念全部开放表达。
- 对象有局部唯一 `id`；活动的 `participants` / `objects`、关系的 `subject` / `object`、属性都**引用对象 id**，所有引用在解析时校验，悬空引用直接拒绝整份输出。
- 证据状态：`observed` / `inferred` / `uncertain` / `not_detected` / `not_analyzed`；只有 `observed` / `inferred` 会进入向量。
- 人数：无法判断时必须是 `null`；`0` 只在 `count_status = observed` 时接受；负数拒绝。
- 禁止项（命中即 `ContractViolation`，任务失败）：身份类键（`name`、`person_name`、`identity`…）与非视觉事实键（`taken_at`、`gps_latitude`、`file_path`…）。
- `analysis_completeness` 由程序根据各维度计算，不接受模型自报。
- 资源上限：caption 2000 字符、概念 64、场景 12、对象 24（每个对象 12 条属性）、活动 16、关系 32、OCR 64 条等。

## 4. Vision Prompt 与严格解析（Phase 2）

`prompts.py` / `parsing.py` / `pipeline.py`：

- 两个变体 `standard`（完整维度说明）与 `compact`（本地小模型用），**同一数据契约**；Prompt 版本 `pu_v3.0.0`，实际版本字符串随「变体 + 契约 + 项目模板」生成并写入 `photo_ai_analysis.prompt_version`。
- 输出预算下限：standard 2048 tokens、compact 1024 tokens；项目的 `max_tokens` 低于下限时自动抬到下限，避免静默截断。
- 项目可在 Prompt 模板（任务类型 `photo_understanding_v3`）里追加指令，但 JSON Schema 始终由程序注入，模板拿不到文件名 / 路径 / 时间 / GPS 占位符。
- 解析只接受**一个完整合法的 JSON 对象**：截断 JSON、纯文本、多个对象、空输出一律 `UnderstandingParseError`，重试一次（重试 Prompt 说明失败原因）后仍失败则任务失败。没有任何「关键词补全 / 默认值 / 文本兜底」路径把残缺输出伪装成成功分析。

## 5. 存储（Phase 3）

模型：`models/ai.py`、`models/semantic_index.py`；迁移：`alembic/versions/046_photo_understanding_v3.py`（纯字面量，不 import 应用代码；全部为增量变更，不重写既有行）。

| 对象 | 变更 |
|------|------|
| `photo_ai_analysis` | 新增 `schema_version`（默认 `legacy`）、`analysis_revision`（默认 0）、`semantic_payload JSONB`、`prompt_version`、`input_image_hash`、`source_file_hash`、`analysis_status`（默认 `ready`）、`analysis_completeness JSONB` |
| `project_ai_settings` | 新增 `understanding_schema_version`（默认 `legacy`）、`understanding_prompt_variant`（默认 `standard`）——迁移后行为不变 |
| `photos` | 新增 `UNIQUE (project_id, id)`，作为子表复合外键的目标 |
| `photo_semantic_documents` | L2；`UNIQUE (project_id, photo_id, facet, document_key)`；`FK (project_id, photo_id) → photos` 级联删除 |
| `photo_semantic_embeddings` | L3；`embedding vector(1024)`；`UNIQUE (document_id, embedding_model, embedding_version)`；每个嵌入 facet 一个 `status = 'ready'` 的部分 HNSW 索引 |
| `photo_object_person_bindings` | 视觉对象 ↔ 人脸检测的绑定；`UNIQUE (project_id, photo_id, object_id, face_detection_id, created_by)` |

原有 `caption` / `scene_tags` / `object_tags` / `activity_tags` 等列保留，V3 下由 `derive_legacy_fields()` 从 `semantic_payload` **派生**，前端标签浏览不受影响；原始模型输出继续由 `ai_jobs.raw_model_output` 保存。`downgrade()` 逐项回滚（移除三张表、八个分析列、两个设置列与唯一约束）。

启动自检（`startup_schema_service.py`、`db_schema_check.py`）已把上述表 / 列 / 索引 / 向量维度纳入必需项：数据库未升级时 API 拒绝启动并报出缺失对象，而不是运行到一半才 503。

## 6. 语义文档（Phase 4）

`photo_understanding/documents.py`，纯函数、确定性（同样输入必然同样输出）：

| facet | V3 证据来源 | Stage A（旧数据）投影 |
|-------|------------|----------------------|
| `global` | caption | caption |
| `scene` | scenes | scene_tags |
| `activity` | activities（写明谁对什么做什么） | activity_tags |
| `object` | objects | object_tags |
| `attribute` | 对象属性，绑定到具体对象（「人物 o1 穿红色衣服」） | 不生成（旧数据没有，视为未知） |
| `relation` | relations（主语 / 谓语 / 宾语） | 不生成 |
| `ocr` | 实际观察到的文字 | ocr_text |

- 每个文档带 `evidence_refs`（指向 payload 位置）、`source_revision`（分析版本）、`content_hash`、`document_version`（`semantic_doc_v1`）、`source_kind`（`photo_understanding_v3` / `legacy_analysis`）。
- 视觉文档**不含**文件路径、相机、GPS、拍摄时间；Stage A 也不投影 `search_keywords` / `location_clues`（这两列在旧链路里被混入过 GPS 文本）。
- 生成阶段不查任何领域词典，不重新解释图片。关系证据缺失时不生成关系文档，也不为它建空向量。

## 7. 多维向量索引（Phase 5）

`services/semantic_index_service.py`（`SemanticIndexService`，调用方持有事务）：

- 嵌入 facet：`global` / `scene` / `activity` / `object` / `attribute` / `relation`；`ocr` 只存文本，检索继续复用现有 `photo_embeddings.ocr_embedding`。
- 向量身份 = `embedding_model + embedding_version + embedding_dimension + 输入前缀`。换模型 / 换输入版本是**新行**，不覆盖旧行，向量空间不混用；回滚时旧行仍在。
- 内容哈希去重：同项目内相同文本直接复用已有 `ready` 向量（`embeddings_reused`），不重复调用嵌入服务，也不跨项目复用。
- 增量：只有内容变化的文档重新嵌入；文档文本变化会让该文档所有版本的向量失效；证据消失则删除文档及其向量。
- 失败处理：嵌入失败只把该行置为 `failed`，**永远不会变成 `ready`**，可重试；分析本身已落库，不受影响。
- 只有 `ready` 且带向量、且对应分析非 `stale`、且属于项目当前向量身份的向量才会被检索读取。
- 事务内批量写入，PostgreSQL 上按 facet 的部分 HNSW 索引做余弦 ANN，其他方言退化为精确余弦（测试用）。

## 8. 人物与关系落地（Phase 6，实验性）

`photo_understanding/grounding.py`。视觉对象只有通过「已归属到某个人的人脸检测」才成为具体的人：

- 自动规则只有两条，都不依赖顺序、姓名或同框：① 人物对象带区域且**恰好一个**人脸中心落在区域内；② 整张照片只有一个人脸且只有一个人物对象。自动绑定最高为 `probable`。
- `verified` 只有一条路：人工在 `PUT /projects/{id}/photos/{photo_id}/object-bindings` 确认。
- 其余情形（多个人脸且无区域、未做人脸扫描…）不产生绑定，下游关系证据为 `unknown`。
- 重新分析不会删除人工绑定，只把 `created_by = user` 的行标为 `stale`；同一分析版本上再次确认才恢复 `verified`。分析退回 legacy 时清掉自动绑定、保留人工行。
- 人脸扫描任务完成后、以及每次 V3 分析落库后都会重算自动绑定。

关系证据因此是分级的：仅同框不构成任何关系；`probable` 绑定最多得到 `uncertain`；`verified` 绑定 + 结构化参与者 / 属性才可能 `matched`。UI 文案对应常量 `RELATION_GROUNDING_MATURITY = "实验"`。

## 9. 与 Search Engine V3 的接口（Phase 7）

`photo_understanding/evidence.py`（条件与证据）+ `retrieval.py`（`SemanticEvidenceService`）。这是查询侧唯一需要对接的入口。

1. **条件对齐**：`clauses_from_plan(plan)` 把 QueryPlan V3 的条件原样分成 `semantic`（facet + concept + retrieval_queries）、`text`、`relation`、`entity`；不认识的类型进 `unsupported` 原样上报，不映射回 V2 intent，也没有 case 硬编码。
2. **facet 路由**：每个查询 facet 对应「最具体文档优先 + 通用文档兜底」，例如 `activity → (activity, global)`、`scene → (scene, global)`、未知 facet → `(global, object, scene, activity, attribute)`，任何概念都不会因为分类不同而完全无法召回。
3. **召回 `recall()`**：每个语义条件用自己的查询向量、对自己的 facet 文档独立检索；条件之间**不合并成一个向量、不做 top-k 交集**，返回候选并集 + 每条件命中列表（`source = semantic_index:<facet>`，兜底 facet 与 legacy 兜底都会标注）。相似度低于不确定下限的命中视为噪声丢弃。
4. **逐条件证据 `evaluate()`**：对候选集里每张照片 × 每个条件产出一条记录 `{photo_id, condition_id, status, score, sources, reason}`，`status ∈ matched / contradicted / uncertain / unknown`。结构化证据（标签、payload 维度）与向量证据分别记录来源；向量相似度**永远只是证据**，低相似度不构成 `contradicted`。
5. **边界**：整条查询的布尔求值（必要条件、NOT、排序）留在 Search Engine V3。`/projects/{id}/search` 现有链路未被改动。

只读联调入口：`POST /projects/{id}/semantic-index/evidence-preview`（项目管理员），传入原始条件即可看到召回与逐条件证据；另有 `GET /projects/{id}/semantic-index/status`（覆盖率）与 `GET/PUT /projects/{id}/semantic-index/understanding-settings`（项目级 V3 开关）。

## 10. 任务生命周期与一致性（Phase 8）

复用现有 `AIJob` / Project Task 调度，不新增任务系统（`services/aijob_app_service.py`）：

- 项目开关为 `legacy` 时走原 Prompt 链路，行为不变（仅多一层版本保护）；为 `3.0` 时走 V3 链路。
- **版本保护**：任务开始时记录 `analysis_revision`，落库时若版本已被更新的结果推进，本任务结果丢弃，任务标记 `last_error_code = superseded_stale_analysis`，较新的分析保留。
- **失败保留上一版**：解析 / 契约失败发生在落库之前，最后一次有效分析与其索引原样保留。
- **索引失败不影响分析**：语义文档 / 向量 / 绑定刷新都在分析落库之后单独兜错；向量失败留待 `--scope failed` 重试。
- **过期**：源文件哈希变化 → 分析标 `stale`、其向量退役，而不是把旧证据重新索引。
- **清理**：删除 / 清空分析时同步删除其语义文档（外键级联兜底）。
- **缓存**：沿用现有的项目搜索缓存失效调用。
- **取消 / 续跑**：沿用现有任务级取消；回填工具按 photo id 游标续跑、逐批提交。VLM 请求级取消钩子 `should_cancel` 已预留，任务处理器未接入（与现有 legacy 分析一致）。

增量更新范围（设计 8.1）：人物改名、人脸重新归类、改绑定、改时间 / GPS 都**不触发**重新识别或重新嵌入；识别结果变化只重建内容变化的文档；换嵌入模型或升级 Prompt 只处理变化的文档；原图变化才需要重新识别；删除照片清理索引。

## 11. 迁移策略（Phase 9）

| 阶段 | 做法 | 是否重新识别 | 入口 |
|------|------|-------------|------|
| A | 用现有 caption / 标签 / OCR 生成多维文档与向量 | 否 | `backfill_semantic_index.py backfill` |
| B | 新照片按项目开关使用 V3 Prompt | 仅新照片 | `PUT …/semantic-index/understanding-settings` |
| C | 对**明确列出**的旧照片排队重新识别 | 是 | `backfill_semantic_index.py upgrade --project-id N --photo-ids … --yes` |

Stage C 在项目仍是 `legacy` 时直接拒绝；不带 `--yes` 只是 dry-run；没有任何命令会排队全库。详细步骤见运维手册。

## 12. Benchmark 与验收指标（Phase 10）

`photo_understanding/benchmark.py` + `run_understanding_benchmark.py`。原则：**输入缺失就报 `NOT RUN`，不估算**。

- `predict`：用项目当前配置的 Vision 模型跑标注集，结果只写入报告文件，**不改** `photo_ai_analysis`。
- `evaluate`：识别指标（Schema 有效率、场景准确 / 召回、对象召回、活动召回、属性归属准确率、关系证据准确率、虚构身份次数、未知人数写成 0 的次数、耗时 / 输出长度 / 解析尝试）+ 索引消融 C（Stage A 文档）/ D（V3 文档）/ E（D + 关系复核）的 P@k / R@k / NDCG 与必要条件冲突率。
- `consistency`：必须为 0 的索引不变量（重复文档 / 向量、无向量的 ready、过期分析的 ready 向量、维度不符、自动绑定被标 verified、未知人数写成 0、payload 含身份键），任一非 0 退出码 2。
- `index-cost`：按实际行数统计索引体积（原始向量字节，不含 HNSW / WAL 开销）；增量更新成本由每次 `backfill` 报告里的文档 / 向量新增、复用计数与 `elapsed_seconds` 给出。
- A / B 两组（V2 搜索 vs V3 搜索）由 Search V3 的 benchmark 负责，这里不代测。

验收对照（需求第十一节）：

| 指标 | 由什么保证 / 测量 |
|------|------------------|
| Schema 有效率、识别准确率、关系准确率 | `evaluate`（需真实模型与标注集） |
| 虚构人物身份 = 0 | 契约硬拒绝 + `consistency` 检查已存 payload |
| 未知人数写成 0 = 0 | 契约 + `consistency` |
| 无效 / 过期向量进入搜索 = 0 | 检索只读 `ready` + 当前向量身份 + 非 stale 分析 |
| 重复任务产生重复索引 = 0 | 唯一约束 + 幂等重建 + `consistency` |
| 人工修正被自动扫描覆盖 = 0 | 人工绑定只标 stale 不删除 + 用例覆盖 |

## 13. 实施状态与证据

全量后端测试（`apps/api`，SQLite + 注入的假嵌入器，不触网）：

| 运行 | 结果 |
|------|------|
| 基线 main `e9c7761`（独立 worktree） | 844 passed / 2 failed |
| 本分支 | 1049 passed / 2 failed（新增 205 个用例） |

两处失败在基线上同样存在（`test_resolve_query_planner_settings_defaults_from_env`、`test_failing_baseline_after_route_fallback_reports_the_rule_fallback`，全量运行时的顺序 / 环境依赖），与本分支无关。

| Phase | 状态 | 证据 |
|-------|------|------|
| 0 Audit | 完成 | 基线测试；主库工作树未提交改动未触碰 |
| 1 契约 | 完成 | `test_photo_understanding_contract.py`（26） |
| 2 Prompt | 代码完成；**真实模型输出长度 / JSON 有效率 / 耗时 NOT RUN** | `test_photo_understanding_prompts.py`（20） |
| 3 存储 | 代码完成；**迁移未在任何数据库上执行** | `test_photo_understanding_schema.py`（12） |
| 4 文档 | 完成 | `test_semantic_documents.py`（15） |
| 5 向量 | 完成；**HNSW 执行计划 NOT RUN** | `test_semantic_index_service.py`（20） |
| 6 落地 | 完成（实验性） | `test_understanding_grounding.py`（17） |
| 7 搜索集成 | 图片侧接口完成；**Search V3 调用方在其分支，未联调** | `test_semantic_evidence.py`（29）、`test_semantic_retrieval.py`（14）、`test_semantic_index_endpoints.py`（10） |
| 8 生命周期 | 完成 | `test_aijob_understanding_v3.py`（12） |
| 9 迁移工具 | 完成；**未对真实库回填** | `test_semantic_index_tools.py`（15） |
| 10 Benchmark | 工具完成；**真实标注集结果 NOT RUN** | `test_understanding_benchmark.py`（15） |

## 14. 已知限制与待办

1. **部署状态**：代码在本地 `main`（`5d0e8bb`），未 push。真实库已执行到 `046`，项目 3 / 4 已做 Stage A 回填（scene / activity / object / global 向量）；`schema_version='3.0'` 的分析为 0 条、`photo_object_person_bindings` 为 0 条，即 Stage B / C 尚未开始。线上 API 是否加载了 `4fddf5f` 以后的代码取决于重启，见 Search V3 status。
2. **迁移链**：已收口（`51cdc2b`）：`044 → 045_add_project_tag_counts → 046_photo_understanding_v3`，单头；真实库 `alembic_version` 为 `046`，`045` 的两张表已存在（2026-12-10 只读核对）。
3. **基线依赖**：已解决。`tag_localization.expand_place_aliases` 已随 `247a5d2` 进入 `main`。
4. **Search V3 接线**：在分支 `feat/search-optimization-v3` 上已接入（`search_engine_version`，默认 `v2`），通过 `SemanticEvidenceService` 调用本模块；该分支未合入 `main`，所以 `main` 上 `/projects/{id}/search` 仍只走旧链路。
5. **PostgreSQL 专有路径未实测**：`vector(1024)` 列、部分 HNSW 索引与 `<=>` 距离查询只有 SQL 生成层面的用例，真实库上的执行计划、建索引耗时与存储占用需要在部署时按运维手册验证。
6. **关系能力为实验性**：在真实标注集证明达标之前，关系证据只应作为排序信号，不应作为硬过滤条件。
7. `taken_at_source` / `taken_at_timezone`（设计 5.1 的建议项）不在本次范围，未实现。

## 15. 模块索引

| 路径 | 内容 |
|------|------|
| `app/photo_understanding/contract.py` | 契约、校验、存储 payload、JSON Schema |
| `app/photo_understanding/prompts.py`、`parsing.py`、`pipeline.py` | Prompt、严格解析、调用与落库、项目开关 |
| `app/photo_understanding/documents.py` | 语义文档构建（V3 与 Stage A） |
| `app/photo_understanding/grounding.py` | 对象 ↔ 人物绑定 |
| `app/photo_understanding/evidence.py`、`retrieval.py` | 条件解析、逐条件证据、召回与评估服务 |
| `app/photo_understanding/benchmark.py`、`apps/api/run_understanding_benchmark.py` | 识别指标、消融、一致性、体积 |
| `app/models/semantic_index.py`、`alembic/versions/046_photo_understanding_v3.py` | 模型与迁移 |
| `app/services/semantic_index_service.py` | 文档 / 向量 / 失效 / 幂等重建 |
| `app/services/semantic_index_tools.py`、`apps/api/backfill_semantic_index.py` | Stage A / C 工具、一致性报告 |
| `app/services/semantic_index_app_service.py`、`app/routers/project_semantic_index.py`、`app/schemas/semantic_index.py` | 设置、状态、证据预览、绑定确认接口 |
