# Understanding V3 × Search V3：差距分析与改进需求稿（草案）

日期：2026-12-09 · 状态：**草案，待 Martin 评审** · 依据：
- 设计：`Design-document/photo-understanding-v3.md`；`search-engine-v3.md` / `-architecture.md` / `-audit.md` / `-status.md`（在 `feat/search-optimization-v3` worktree `.openclaw/tmp/wt-search-v3`）
- 代码：`main@4fddf5f`（含 `5d0e8bb` Understanding V3）、`feat/search-optimization-v3@da6fafa`（领先 main 17 个提交）、主工作树未提交改动（045 迁移、标签、Auth）

本稿只列**代码与设计对不上、或设计里已知但没有落地计划**的地方。每条带证据位置、需求、验收标准。优先级：P0 = 阻塞 V3 在真实库上给出可信结果；P1 = 质量 / 性能；P2 = 收敛与文档。

---

## 0. 现状一句话

图片侧接口齐全，但真实库里**没有一条 V3 分析**（`schema_version='3.0'` = 0）、**没有一条对象—人物绑定**；查询侧因此只能吃 Stage A（旧标签投影）的向量，关系条件恒为 `unknown`。V3 搜索仍是选用项（默认 `v2`），尚未合入 `main`。

---

## P0 — 数据与契约

### R1 V3 分析在真实库 rollout（Stage B / C）
- **差距**：understanding 文档第 11 节有工具，status Milestone 7 写明 payload 与绑定均未 rollout。关系、属性、`people_count`（observed）、否定类查询全部依赖它。
- **需求**：
  1. 选一个项目开 `understanding_schema_version=3.0`（Stage B，只影响新照片）。
  2. 先跑 `run_understanding_benchmark.py predict/evaluate`，在小标注集（建议 50–100 张）上拿到 Schema 有效率、单张耗时、输出 token 长度；用这些数字决定 `standard` 还是 `compact`、8B 还是更大的 Vision 模型。
  3. Stage C 分批重识别：给出全库耗时与 GPU 占用估算，按批次（photo id 游标）排队，可暂停。
- **验收**：试点项目 V3 payload 覆盖率、Schema 有效率、虚构身份 = 0、未知人数写成 0 = 0 均有实测数字；`consistency` 退出码 0。
- **需要决定**：试点项目、Vision 模型、可接受的全库重识别时长。

### R2 人脸扫描与对象绑定在真实库落地
- **差距**：`photo_object_person_bindings` = 0。自动绑定依赖 V3 对象区域 + 已归属人脸，R1 之前不可能产生。
- **需求**：R1 完成后对试点项目重算自动绑定；在照片详情页提供 `PUT …/object-bindings` 的确认入口（目前只有 API，前端未接）。
- **验收**：试点项目中“有已命名人脸且有人物对象”的照片，`probable` 绑定覆盖率有统计；人工确认后为 `verified`；重新分析后人工行变 `stale` 不被删除（已有用例，需在真实库复核）。

### R3 facet 词表两侧对齐
- **差距**：
  - 查询侧 `SEMANTIC_FACETS` = scene / activity / object / attribute / appearance / composition / style / emotion / general。
  - 图片侧嵌入 facet = global / scene / activity / object / attribute / relation；V3 契约里有 `atmosphere`、`composition` 维度，**但不生成独立文档**。
  - `FACET_ROUTES`：`composition`、`style` → `global, attribute`；`emotion` → 只有 `global`。“氛围温馨”“俯拍”“极简风格”只能靠 caption 向量。
  - 查询侧没有 `relation` facet（关系走独立 relation 条件），图片侧 `relation` 文档向量目前没有任何检索方。
- **需求**：
  1. 图片侧把 `atmosphere` → `emotion` 文档、`composition` → `composition` 文档（新 facet，`semantic_doc_v2`），Stage A 不生成（旧数据未知）。
  2. 两侧 facet 常量改为同一个来源（`photo_understanding/constants.py` 导出，search v3 `limits.py` 引用），加一个边界测试：每个查询 facet 的路由首选文档 facet 必须是图片侧实际生成的 facet。
  3. `relation` 文档向量：要么作为 relation 条件的召回源接上（只作排序信号，不作 matched 依据），要么不再嵌入以省存储。二选一写进设计。
- **验收**：边界测试通过；`evidence-preview` 对 emotion / composition 条件返回 `semantic_index:emotion|composition` 来源。

### R4 “人数”与“缺席”证据口径
- **差距**：
  - `limits.py` 中 `people_count` 的执行列是 `face_detections`（人脸数），而 `facts.observed_people_count` 只认 V3 `count_status=observed`。背影 / 侧脸 / 远景人物会让“人脸数 0”被误当成“没有人”。
  - status 待决事项 6：“没有人的雪山”“有狗没有猫”只能给部分匹配。
- **需求**（需要 Martin 确定口径后实现）：
  1. `people_count` 拆成两个事实：`face_count`（检测事实，可下推 SQL）与 `people_count`（仅 V3 observed，判不了即 unknown）。planner 提示词只暴露 `people_count`。
  2. 缺席证据：仅当 V3 payload 对相应维度 `status = not_detected` **且** `analysis_completeness` 标明该维度已分析时，NOT 条件可判 `matched`；向量低相似度永远不构成缺席。
- **验收**：真值表测试新增“not_detected 已分析 / 未分析 / legacy”三种；旧数据上的否定查询结果不变（仍是部分匹配）。

### R5 迁移链与提交状态收口
- **差距**：主工作树已把 `046.down_revision` 改为 `045_add_project_tag_counts`、改了 `alembic/env.py` 与 schema 测试，但**未提交**；understanding 文档第 14.2 条仍写“接在 044 之后”。真实库已在 `046`（status Milestone 7）——需确认真实库 `alembic_version` 与 045 是否已执行，避免链断。
- **需求**：只读核对真实库 `alembic_version` 与 `project_tag_counts` 表是否存在；把 045 + 046 链改动作为一个提交；测试名去掉 `after_044`。
- **验收**：`alembic heads` 单头；真实库 `alembic current` 与代码一致；不需要对真实库执行任何迁移（若需要，单独申请批准）。

---

## P0 — 查询侧缺口

### R6 “我”的身份绑定存储
- **差距**：`grounding/person.py` 支持注入 `SelfPersonResolver`，`v3_integration` 未接；无存储。“我和苗苗的合照”恒为部分匹配。
- **需求**：按**用户 × 项目**存一个 `person_id`（`users` 与 `persons` 都按项目隔离，推荐新表 `project_user_self_person(project_id, user_id, person_id)`，而不是项目级设置——多用户共享项目时“我”不同）。设置入口放在人物详情页“这是我”。
- **验收**：绑定后“我的照片”走人物事实证据；未绑定时 interpretation 明确提示去设置，而不是静默 unknown。

### R7 相机取值的库内绑定
- **差距**：status 标“相机只按列字面匹配”；“iPhone 拍的”在库里是 `camera_make='Apple'`、`camera_model='iPhone 13 Pro'`。
- **需求**：grounding 阶段对 camera 条件做库内取值查找（`DISTINCT camera_make, camera_model` 做 NFKC + 不区分大小写的包含匹配），绑定成值集合；无命中保持 `unverified`。**不加品牌词典**（符合“无领域字典”约束）。
- **验收**：“iPhone 拍的”在项目 4 的结果数与 `camera_model ILIKE '%iphone%'` 一致。

---

## P1 — 性能

### R8 候选集语义证据改为库内计算
- **差距**：`SemanticEvidenceService.evaluate()` 把候选照片的全部 facet 向量拉回 Python 逐个算 cosine（`_load_embeddings_by_photo` + `cosine_similarity`）。实测 1387 候选 6.2 秒，预算 2000 时约 9 秒，超过搜索预算 15 秒的大半。
- **需求**：PostgreSQL 上改为一条 SQL：`photo_id IN (:candidates) AND facet IN (:route)`，`max(1 - (embedding <=> :q))` 按 `photo_id, facet` 聚合，每个查询向量一次；召回阶段已算出的相似度直接复用，不重复计算。SQLite 保留现有 Python 路径供测试。
- **验收**：项目 4 上 2000 候选、3 个语义条件的证据阶段 p50 < 1 秒（实测数字写进 status）；结果与 Python 路径逐条一致（对拍测试）。

### R9 legacy 兜底不得扫全项目
- **差距**：`evaluate()` 里 `_legacy_similarity_map(field, vector)` 以 `limit=10**6` 调用 `legacy_composite_scores`，且**没有传候选 id**——在 PostgreSQL 上等于对全项目 `photo_embeddings` 做一次排序返回所有行，只为取候选的分数。
- **需求**：兜底只对当前候选集计算（传 `allowed_photo_ids=ids`），并与 R8 同样走一条 SQL。
- **验收**：守护测试断言兜底查询带候选过滤；EXPLAIN 中无全表扫描（只读执行计划，NOT RUN 前不得写成已验证）。

### R10 召回查询合并
- **差距**：`recall()` 对“每个 facet × 每个查询文本”各发一条 ANN SQL；`general` 路由 5 个 facet × 3 条查询文本 = 15 条 SQL / 条件。
- **需求**：同一条件的多个查询文本在同一 facet 上合并（`LEAST(<=>…)` 或 `UNION ALL` 后按 photo 取最大）；保持 per-facet HNSW 可用（4fddf5f 的修复不能回退）。
- **验收**：SQL 条数守护测试；HNSW 计划在真实库只读验证。

### R11 纯事实查询不受 2000 候选上限截断
- **差距**：status 待决事项 2；“2019 年的照片”在项目 3 有 7023 张，只返回最新 2000 张并标“下界”。
- **需求**：只含事实条件（无语义 / 文本 / 关系）的计划直接走 SQL 计数 + `taken_at, id` 游标分页，不经过候选集。含语义条件的查询仍受预算约束。
- **验收**：纯事实查询返回精确总数、可翻到最后一页；其他查询行为不变。

### R12 planner 路由与时间预算一致
- **差距**：planner 超时 30 秒 > 搜索预算 15 秒；27B 每查询 9–28 秒。
- **需求**：planner 实际超时取 `min(路由超时, 搜索预算 - execution_min_seconds)`；超时走已实现的 baseline 路由回退。默认路由由 Martin 定（8B / 27B）。
- **验收**：任何查询总耗时 ≤ 预算 + 1 秒（含回退）。

---

## P1 — 质量

### R13 真实照片标注集与阈值校准
- **差距**：两份文档的质量指标全部 `NOT RUN`；`DEFAULT_UNCERTAIN_SIMILARITY` 等阈值对所有 facet 共用一个值，未在真实分布上校准；status 待决 7：V3 与 V2 语义查询 Top-10 几乎不重叠。
- **需求**：
  1. 建一份 ≥ 40 条查询 × 每条约 50 张候选的相关性标注（可由 Martin 在搜索页对 V2 / V3 并排结果点“相关 / 不相关”，前端已有 compare 模式，需加标注按钮并落成 JSON 夹具，不入库）。
  2. 按 facet 分别统计相似度分布，阈值改为 per-facet 设置（仍在 `settings.py` 有范围钳制）。
  3. 同一标注集同时供 understanding benchmark 的消融 C / D / E 使用。
- **验收**：P@10、R@50、NDCG@20 有数字；V2 vs V3 结论写进 status。

### R14 V3 分析质量的真实模型测量
- **差距**：understanding Phase 2 “真实模型输出长度 / JSON 有效率 / 耗时 NOT RUN”。
- **需求**：随 R1 的试点完成；额外记录截断率（输出预算下限 2048 / 1024 是否够）与重试率。
- **验收**：数字写入 `photo-understanding-v3.md` 第 13 节。

---

## P2 — 生命周期与收敛

### R15 VLM 请求级取消
- **差距**：`should_cancel` 钩子已预留，任务处理器未接；Stage C 批量重识别时取消要等当前请求结束。
- **需求**：处理器把任务取消状态传给钩子；取消后不落库、不改上一版分析。

### R16 旧代码收敛计划
- **差距**：Search Milestone 9 未开始；`query_understanding_service`、规则包、V2 planner 仍在。
- **需求**：只写计划不动代码：V3 成为默认的前置条件（R13 指标达标 + 一个月双跑），以及删除顺序与回滚保留期。

### R17 文档与事实源对齐
- **差距**：
  - `photo-understanding-v3.md` 头部仍写“未提交 / 未合并 / 未部署”，实际已在 `main@5d0e8bb`，真实库已迁到 046 并完成 facet 回填。
  - search 设计文档只在 worktree 里（`.openclaw/tmp/…`），`main` 的 `Design-document/` 没有。
  - status 写“已合入 main (78f9205)”，实为 main 合入分支。
- **需求**：更新 understanding 文档状态与 14.2 / 14.3；分支合并时把 search 四份文档放进 `Design-document/`；status 改正合并方向。

---

## 需要 Martin 决定的事项

| # | 事项 | 关联 |
|---|------|------|
| D1 | V3 Vision 试点项目、模型、全库重识别可接受时长 | R1、R14 |
| D2 | 否定 / 缺席证据口径（是否采用 R4 的 not_detected 规则） | R4 |
| D3 | “我”绑定按用户 × 项目存（推荐）还是项目级 | R6 |
| D4 | 默认 planner 路由 8B / 27B 与搜索预算上限 | R12 |
| D5 | relation 文档向量：接为排序信号还是停止嵌入 | R3 |
| D6 | 本需求稿放在 `Design-document/`（现有惯例）还是按目录规范新建 `requirements/specs/` | — |

## 建议顺序

R5 → R17（收口，无风险）→ R8 / R9 / R10（纯代码性能）→ R3 / R6 / R7 / R11 / R12 → R1 / R2（需要运行时与批准）→ R13 / R14 → R4 → R15 / R16。

## 不在本稿范围
`taken_at_source` / 时区字段；视觉复核 reranker；移动端搜索 UI 改版。
