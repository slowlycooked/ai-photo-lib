# Search Engine V3 — Phase 0 现状审计记录

> 审计对象：分支 `feat/search-optimization-v3` 工作树（基线 `e9c7761`）。
> 审计日期：2026-12-09。方法：阅读工作树源码 + 运行现有测试；未连接数据库、未调用模型。
> 标记为 **NOT VERIFIED** 的条目是本次没有读到或没有验证的事实，实施到对应阶段前必须补审计，不得当作已知。

## 1. 测试基线

| 项目 | 结果 |
| --- | --- |
| 干净检出 `e9c7761`（未做任何修补） | **无法导入 `app.main`**：`search/metadata_recall.py` 引用了 `tag_localization.expand_place_aliases`，而该函数的改动未进入提交 |
| 把主工作树中未提交的 `tag_localization.py` 改动原样应用到本 worktree 后 | 844 通过，2 失败 |
| 2 个失败的归因 | 环境相关：测试期望本机 `.env` 提供 `QUERY_PLANNER_BASE_URL`；在带 `.env` 的主检出中 20/20 通过 |
| 失败用例（未修改预期值） | `tests/test_project_query_planner_settings_service.py::test_resolve_query_planner_settings_defaults_from_env`、`tests/test_query_planner_routes_llm.py::test_failing_baseline_after_route_fallback_reports_the_rule_fallback` |
| 测试运行方式 | `cd apps/api && AUTH_ENABLED=0 .venv/bin/python -m pytest -q`（Python 3.9.6 / pydantic 2.13.4 / SQLAlchemy 2.0.30；测试使用内存 SQLite） |

**需要处理的问题**：`origin/main` 的 `e894131` 提交依赖一个未提交的文件改动，任何新 clone 或 worktree 都无法启动 API。该改动需要单独提交到 `main`（由 Martin 决定）。

## 2. V2 搜索栈模块清单

路径相对 `apps/api/app/services/`。“处置”是目标方向，不是本次已执行的操作；V2 在 V3 通过验收前保持可回滚。

| 模块 | 当前职责 | 主要依赖 | 处置 | 迁移风险 |
| --- | --- | --- | --- | --- |
| `search/app_service.py` | `search_photos()` 入口，组装 orchestrator 依赖 | orchestrator、settings、各 recall 服务 | 改造：作为 `v2 \| v3` 版本分发入口 | 中：被 `query_planner_routes_service` 等引用 |
| `search/orchestrator.py` | `SearchOrchestrator` 兼容门面；结果缓存（epoch + TTL） | pipeline_runner、result_cache | 改造 | 低 |
| `search/pipeline_runner.py` | V2 流水线编排：BuildPlan → Metadata → People → Keyword → Vector → Fusion → Evidence → Hydration → Fallback | 各 stage | 替换（V3 原生执行器），验证后收敛 | 高 |
| `search/build_plan_stage.py` | 构建 `SearchPlan` 与执行上下文；folder / 人脸 / 结构化过滤约束池；trace 起点 | search_plan_builder | 保留（V2 专用） | 中 |
| `search/search_plan_builder.py` | 规则理解 + 运行时输入 → SearchPlan（人名解析、动态地点 grounding、metadata 决策、metadata_only 判定） | query_understanding、metadata_recall、people_query_resolver | 替换：V3 planner + grounding | 高 |
| `search/settings_resolver.py` | 合并项目设置 / planner 路由 / embedding 配置为 `EffectiveSearchSettings` | ai service profile、项目设置 | 改造：增加带版本区分的 V3 配置 | 中 |
| `search/metadata_recall.py` | `Photo` 元数据 SQL 过滤；`location_fields_contain`；依赖 `expand_place_aliases` | tag_localization | 改造：V3 metadata retriever 的底层候选 | 中 |
| `search/people_recall.py`、`people_query_resolver.py`、`people_visual_recall.py` | 人名识别、人脸召回、人物视觉召回 | Person / Face 模型 | 改造：V3 people retriever；人名识别由 grounding 取代 | 中 |
| `search/keyword_recall.py` | ILIKE 关键词召回；五层词模型 × 字段权重计分；动物分数兜底 | query_understanding 的词层 | 替换：V3 lexical retriever 只提供文本证据 | 中 |
| `search/vector_recall.py` | 多字段向量召回（V2 使用拼接后的查询文本） | embedding 服务、向量列 | 替换：按条件独立检索 | 高 |
| `search/concept_recall.py` | 概念分类（taxonomy）召回 | concept normalizer / taxonomy | 待删除（V3 不使用 taxonomy） | 需先确认其他调用方 |
| `search/fusion.py` | RRF 融合；person × scene 固定 20.0 合取加权 | 各路召回 | 替换：RRF 仅保留为候选召回辅助 | 高 |
| `search/filter_policy.py` | core facet 过滤（夜 / 室内 / 动物域证据词）；evidence level A–F | 规则包中的领域词表 | 替换：条件级证据矩阵 | 高：含领域语义词表 |
| `search/post_fusion_pipeline.py`、`facet_evidence_policy.py` | 证据分级、min level 门槛、vector-only 拒绝、semantic tag boost | settings、规则词表 | 替换 | 高 |
| `search/fallback_policy.py`、`fallback_stage.py` | SQL / 向量出错时的降级结果 | 各 recall | 改造：降级必须显式标注 | 中 |
| `search/hydration_stage.py`、`result_hydrator.py` | 分页、返回结构装配、debug payload | 缩略图路径等 | 改造：新增 `search_version`、分组结果字段 | 中 |
| `search/debug.py`、`debug_builder.py`、`trace_writer.py` | 调试追踪与 debug payload | — | 改造：V3 trace 结构 | 低 |
| `search/execution_context.py`、`pipeline_types.py`、`types.py`、`recall_pipeline.py`、`recall.py`、`pipeline_stages.py` | 类型、上下文与阶段适配 | — | 部分保留（`EffectiveSearchSettings` 等），其余随 V2 收敛 | 中 |
| `search/result_cache.py` | 结果缓存与失效 | 项目 epoch | 改造：键需覆盖 search version 与各 revision | 中 |
| `search/filename_exact_recall.py`、`tag_filter.py` | 文件名精确匹配捷径、标签过滤 | Photo | 保留 | 低 |
| `search/search_evaluation_service.py`、`search_evaluation_catalog.py`、`apps/api/run_search_evaluation.py` | 固定查询回归目录（期望 photo id / 期望 debug 字段），依赖真实库 | `search_photos` 注入 | 保留作 V2 回归；V3 指标由 `search/v3/benchmark` 承担 | 低 |
| `search/query_planner/llm_query_planner.py` | V2 LLM-first planner：V1 / V2 契约、规则 fast path、计划缓存、baseline 路由回退 | query_understanding、mapper、schema、fallback | 替换 | 高 |
| `search/query_planner/schema.py`、`mapper.py` | V2 契约校验、映射回 `SearchQueryPlan` | query_understanding | 待删除（V3 验证后） | 高 |
| `search/query_planner/fallback.py`、`presets.py` | 规则回退、V2 提示词预设 | query_understanding | 待删除 | 中 |
| `search/query_planner/llm_client.py` | OpenAI 兼容调用：json_schema 兼容梯子、截断检测 | httpx | 保留至 V2 收敛；V3 使用自包含 transport | 低 |
| `query_understanding_service.py` | 规则引擎：噪声清洗、动态控制、metadata 解析、intent 分类、五层词模型、light 模式 | 规则包、字典 | 待删除（回滚能力保留期间不删） | 高 |
| `query_understanding_rule_packs.py`、`query_understanding_packs/*.json`、`query_understanding_dictionaries/` | 规则包与领域字典 | — | 待删除 | 高 |
| `project_query_planner_settings_service.py`、`query_planner_routes_service.py`、`routers/query_planner_routes.py` | planner 路由解析（项目 / system route / env）、探测、切换、对比 | AIServiceProfile | 保留复用（V3 复用同一路由） | 低 |

## 3. V3 会用到的数据事实

已核验（读取模型源码）：

- `Photo`（`app/models/photo.py`）：`id`、`project_id`、`file_path`、`file_name`、`file_hash`、`file_size`、`file_mtime_ns`、`mime_type`、`width`、`height`、`taken_at`、`exif`、`thumbnail_path`、`status`、`gps_latitude`、`gps_longitude`、`gps_altitude`、`country_code`、`country_name`、`admin1`、`admin2`、`city`、`district`、`formatted_address`、`location_source`、`location_resolved_at`、`camera_make`、`camera_model`、`lens_model`、`focal_length`、`aperture`、`exposure_time`、`iso`、`orientation`、`folder_id`、`relative_path`、`folder_path`、`created_at`、`updated_at`、`deleted_at`。
- `PhotoAIAnalysis`（`app/models/ai.py`）被关键词召回读取的字段：`caption`、`ocr_text`、`scene_tags`、`object_tags`、`activity_tags`、`search_keywords`、`quality_tags`、`location_clues`。
- `Person`（`app/models/face.py`，表 `persons`）：`id`、`project_id`、`display_name`、`normalized_name`（写入时为 `display_name.lower()`）、`is_named`、人脸代表、样本计数、时间戳。**没有人物别名表，也没有“代表我自己”的身份标记。**
- 同文件还有 `FaceDetection`、`FaceEmbedding`、`PersonFaceAssignment`、`PersonPrototype`、`ProjectFaceSettings`、`FaceNegativeConstraint`、`PersonCannotLink`。
- 现有 planner 调用：`query_planner/llm_client.call_chat_completion(..., json_schema=None) -> str`，只返回文本，拿不到 token 用量；schema 名称写死为 `query_plan_v2`。
- 路由解析输出（`resolve_query_planner_settings`）：`enabled`、`endpoint_url`、`api_key`、`model_name`、`temperature`、`top_p`、`max_tokens`、`timeout_seconds`、`route_profile_id`、`route_profile_name`、`route_source` 等。
- `app/config.py` 中没有时区配置项。

NOT VERIFIED（对应里程碑前必须补）：

- 照片 embedding 的表结构、维度、模型版本标记与文本构建方式（Milestone 3 / Phase 8 前补审计）。
- 数据库索引与实际执行计划（Milestone 3 / 5 前用只读事务补审计）。
- 前端搜索页与 SearchDebugPanel 的具体文件路径（Milestone 4 前补；已知入口为 `apps/web/src/App.tsx` 与 `apps/web/src/api`）。
- 搜索结果缓存的完整键与失效触发点清单（Milestone 4 / 5 前补）。

## 4. 架构观察（供 Milestone 2+ 参考）

- V2 的语义决策分散在两处：LLM planner 产出 V2 契约后，仍由确定性解析器否决事实、由规则包提供词层与领域门槛。V3 把语义决策收敛到 planner，下游只做校验、绑定、执行与证据判断。
- V2 中与“无领域字典”目标直接冲突的位置：`filter_policy.py`（夜 / 室内 / 动物证据词）、`fusion.py`（person × scene 固定权重）、规则包中的 weather / animal 词表。
- 现有评测是回归目录而非指标型 benchmark；V3 的 `search/v3/benchmark` 新增条件召回、逻辑准确率与排序指标，两者并存。
