# Search V3 Planner 泛化基准（2026-12-10）

## 设置

- 数据集：自带 72 条查询矩阵 `tests/fixtures/search_benchmark/queries.json`
  （Q01–Q30 泛化矩阵 + H 系列扩展/保留集），其中 24 条 holdout。
- 真实 planner：本地 8B（`127.0.0.1:18084`，`Qwen3-8B-Query-Planner`），
  项目 #4 Martin（33,206 张）的绑定与 self-person 解析。
- 模式：planner（对期望条件集与逻辑树评分，不做照片级召回标注）。
- 原始报告：`/tmp/qmatrix_report.json`（已另存至 `logs/search-v3-planner-benchmark-2026-12-10.json`）。

## 总体（72 条）

| 指标 | 值 |
| --- | --- |
| schema 有效率 | 98.6%（71/72，1 条降级） |
| 条件召回 | 0.919 |
| 逻辑树准确率 | 0.75 |
| 偏好准确率 | 0.5 |
| 发明的必要条件 | 15 |
| 单次调用率 | 95.8%（75 次调用 / 72 查询，3 次修复重试） |
| 延迟 p50 | 5.2s |

分能力：time 0.909 / scene 0.875 / person 0.80 / place 1.0 / exif 1.0 / ocr 1.0 /
object 0.714 / logic 0.889 / relation **0.4** / preference **0.5** / media **0.0**。

## 未达标用例（10 条）

| ID | 查询 | 问题 |
| --- | --- | --- |
| Q15 | 2019年我和苗苗在海边放风筝 | 缺共同参与 `relation`（预期内难点） |
| Q16 | 苗苗穿红色衣服 | 缺属性归属 `relation`（预期内难点） |
| Q29 | 户外吃饭，最好是晚上 | 漏“吃饭”条件；偏好“晚上”未匹配；多出 1 个必要条件 |
| H02 | 我的自拍 | 只识别 `person:self`，漏“自拍”语义概念 |
| H03 | 姥姥在包饺子 | 缺动作 relation |
| H10 | 结婚典礼的视频 | 漏 `media_type`（视频）——planner prompt 未输出媒体类型 |
| H11 | 没有GPS的照片 | **schema_validation_failed 降级**（NOT + has_gps=false 未过校验） |
| H13 | 从楼顶俯瞰城市 | 漏构图概念 |
| H14 | 河边钓鱼的老人 | 漏活动/主体概念 |
| H31 | 河边长椅上坐着一位老人 | 漏场景概念 |

## 与发布门槛的关系

- §8.4 要求的“正常搜索只调用一次 Planner”：95.8%，3 次修复重试属于预算内行为，达标。
- “开放式查询语义由 LLM Planner 统一解释”：条件召回 0.919、schema 98.6%，方向正确但未到验收线；
  失败集中在三类可修问题（见下）。
- 照片级 Benchmark（§8.2 P001–P006）仍需六张测试照片入库标注后才能跑。

## 下一步（按收益排序）

1. ~~修复 H11 的 schema 校验~~ **已修复（同日）**：根因是模型对 `has_gps` 输出 `not_exists`
   而 validator 只认 `eq`。现在 prompt 明确 `has_gps` 用 `eq` + 布尔值，validator 同时把
   `not_exists/ne/exists` 等变体归一化（负向操作符翻转 value），实测查询已从降级变为 complete。
2. **media_type 进 planner prompt 合约**：“视频/照片”类词应产出 `media_type` 条件（H10，0/1 → 1/1）。
3. **偏好条件评分修复**：Q29 的“最好是晚上”应进 `preferences` 而非必要条件。
4. **关系条件**：relation 0.4 是文档预期难点，归属关系依赖证据引擎而非纯 prompt，
   放到阶段 5 验证，不在 prompt 层过拟合。
