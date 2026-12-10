# Search V3 旧路径收敛报告（2026-12-10）

对应实施阶段 6「旧路径收敛」。方法：以 `app/routers/project_search.py` 的唯一入口
`search_with_engine` 为起点，`rg` 追踪旧模块的实际调用方，按设计文档 §7.1 的四类处置
（复用 / 重构 / V3 替换 / 验证后清理）登记现状与风险。清理动作本身未执行——按阶段表，
清理在迁移、兼容调用方和回滚策略均验证之后。

## 入口现状

- 搜索唯一入口：`routers/project_search.py → v3_integration.search_with_engine`；
  `filter=tag` 走独立的 `tag_filter`。
- V2 仅在三种情况下运行：项目设置 `search_engine_version=v2`（当前无项目）、
  请求显式 `mode=keyword|vector`、或单次 `engine=v2` 覆盖。
- V3 对旧路径仍有两个合法依赖：`legacy_fallback`（尚未建立 facet 语义索引的条件读旧合成向量）
  与 `settings_resolver`（同一份设置解析）。

## 处置登记

| 组件 | 当前调用方 | 处置 | 风险与备注 |
| --- | --- | --- | --- |
| `settings_resolver.py` | V2、V3 engine | 复用 | 单一设置入口，两引擎共用 |
| `result_cache.py` / `result_hydrator.py` / `trace_writer.py` / `debug.py` | V2、V3 | 复用 | V3 写入自己的 trace 字段 |
| `pipeline_runner.py` + 各 stage（build_plan / metadata / people / keyword / vector / fusion / evidence / hydration） | `app_service`（V2 路径） | 保留（回滚需要） | V2 基线，回滚演练依赖其行为不变 |
| `search_plan_builder.py` | `app_service`、`execution_context` | 保留（V2 路径） | V3 有自己的 planner；V2 residual/二次 planner 调用只服务 V2 |
| `post_fusion_pipeline.py` / `recall.py` / `recall_pipeline.py` | `app_service`、`recall_pipeline` | 保留（V2 路径） | 同上 |
| `people_query_resolver.py` / `people_recall.py` / `people_visual_recall.py` | V2 pipeline | 保留（V2 路径） | V3 人物检索走自己的 grounding+semantic index |
| `query_planner/llm_query_planner.py` / `mapper.py` / `fallback.py` | `search_plan_builder`（V2） | 保留（V2 路径） | 合并时已移除重复的 V3 contract 分支；contract 1/2 只服务 V2 |
| `query_understanding_service.py`（规则引擎 + intents + rule_base + concept_taxonomy） | V2 planner/fallback、`people_query_resolver`、`settings_resolver` | 保留（V2 + V3 兜底） | V3 planner 不可用时的降级仍读规则引擎产物 |
| `orchestrator.py` | `app_service`、`facet_evidence_policy`、`query_planner_routes_service` | 保留（V2 路径） | 候选清理：待 evaluation/routes 不再走它 |
| `concept_recall.py` | `settings_resolver`、`recall`、`recall_pipeline`、`app_service`、`types`、`debug` | V2 专用，验证后清理 | V3 不引用；清理前需确认 V2 基线测试覆盖 |
| `facet_evidence_policy.py`（A–F 证据资格） | `app_service`、`search/__init__` | V3 已替换，待清理 | 文档明示替换项；清理 = 删除 A–F 资格在 V2 的特殊权重，会改变 V2 基线，须与回滚验证同步做 |
| `filename_exact_recall.py` | `pipeline_runner`、`orchestrator` | V2 专用，验证后清理 | 行为独立、无 V3 等价；清理会移除文件名精确召回能力 |
| `search_evaluation_catalog.py` / `search_evaluation_service.py` | `search/__init__`、`search_app_service` | 待确认调用方 | 供评测 API 使用；若评测改用 V3 benchmark runner，可一并清理 |
| `tag_filter.py` | router（filter=tag） | 复用 | 与引擎无关的精确过滤 |
| `semantic_index_service.py`（facet 语义索引） | V3 executor / evidence | 复用（V3 核心） | 索引未覆盖的条件依赖 legacy_fallback 读旧向量 |

## 建议清理批次

1. **先建标注基线**：把 V2 基线查询冻结为回归集（A/B 报告中的 16 组可作种子），
   之后每个清理批次跑一次 V2 引擎对照，行为漂移可发现。
2. **批次 A（低风险）**：`search_evaluation_catalog` 确认调用方后清理；`search/__init__` 导出裁剪。
3. **批次 B（中风险）**：`facet_evidence_policy` A–F 资格移除（改变 V2 排名，须对照回归集）；
   `concept_recall` 若确认无 V3 等价需求后移除。
4. **批次 C（最后）**：`orchestrator`/`app_service` 合并进 `v3_integration`，`filename_exact_recall`
   做去留决策（产品能力，不是纯技术债）。

## 结论

旧路径没有死代码可以立即删除：每个遗留组件都有存活调用方，且 V2 是当前唯一回滚路径。
收敛的正确顺序是「冻结 V2 基线 → 清理无行为影响的导出 → 逐批删除并对照回归集」，
与 §7 阶段 6 的退出条件一致。
