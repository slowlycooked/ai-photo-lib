# 语义索引（Photo Understanding V3）运维手册

适用场景：

- 部署包含 Alembic `046_photo_understanding_v3` 的版本
- 用现有识别结果建立多维语义索引（Stage A），不重新识别
- 让新照片使用 Photo Understanding V3 Prompt（Stage B）
- 对指定旧照片分批重新识别（Stage C）
- 检查索引一致性、回滚

设计与边界见 [photo-understanding-v3.md](../Design-document/photo-understanding-v3.md)。

> **审批**：以下所有会改动数据库或运行状态的步骤（迁移、回填、开关、重新识别）都属于需要 Martin 明确批准的操作。批准前只做只读检查（`status`、`check`、`--dry-run`、`consistency`、`index-cost`）。本手册编写时这些步骤**尚未在任何真实库上执行过**。

## 前置条件

1. 已按 [release-checklist.md](release-checklist.md) 备份数据库（`prechange` 备份）。
2. PostgreSQL 已启用 `pgvector`（迁移 011 起已有），`photo_embeddings` 的 1024 维向量正常工作。
3. 项目的 Embedding 设置可用（Provider、模型、维度与现有 `photo_embeddings` 一致）。
4. **存储布局不变**：缩略图仍在 NAS `/Users/martinclaw/nas/ai-photo-data/thumbs`，本功能不新增任何本地缓存路径，也不改变数据库 / 挂载点。
5. 命令在部署检出的 `apps/api` 目录、虚拟环境下执行，由 `app.config` 读取项目根目录的 `.env`。

## 发布步骤

### 1. 迁移前检查（只读）

```bash
./scripts/db-schema.sh check
./scripts/db-schema.sh verify
```

确认当前 head 是 `044_add_scan_fingerprints`，且 `alembic_version` 只有一行。若主工作树里的 `045_add_project_tag_counts` 已经提交，先把 `046` 的 `down_revision` 改为 `045` 再继续（否则会出现两个 head）。

### 2. 执行迁移

```bash
./scripts/db-schema.sh upgrade     # 等价于 alembic upgrade head
./scripts/db-schema.sh all         # check + verify
```

- 迁移是纯增量：不改写既有行，不调用任何模型，旧 `photo_embeddings` 索引保留。
- 项目的 `understanding_schema_version` 默认 `legacy`，**迁移后识别与搜索行为不变**。
- `photos` 上会新建唯一约束 `(project_id, id)`；大表上该步骤需要短暂排它锁，建议在低峰执行。

### 3. 启动并确认自检通过

API 启动时会校验三张新表、八个分析列与向量维度；未升级时直接报 schema self-check 错误。服务重启按项目运行规范走 service-hub，不要手工拉起临时进程。

### 4. Stage A：用现有识别结果建索引（不调用 Vision 模型）

```bash
python backfill_semantic_index.py status --project-id 1
python backfill_semantic_index.py backfill --project-id 1 --scope missing --dry-run
python backfill_semantic_index.py backfill --project-id 1 --scope missing --batch-size 50 --sleep-seconds 0.5
```

- 先 dry-run 看 `scanned` / `indexed`，再小批量（`--max-photos 200`）试跑，确认嵌入服务与数据库写入正常后才放开。
- 输出为每批一行 JSON；`complete: false` 时按提示的 `--after-photo-id` 续跑，已提交的批次不会重复处理。
- 嵌入服务不可用时立即停止，**没有任何向量被标记 ready**，退出码 2。恢复后：

```bash
python backfill_semantic_index.py backfill --project-id 1 --scope failed --after-photo-id <停止位置>
python backfill_semantic_index.py backfill --project-id 1 --scope missing --after-photo-id <停止位置>
```

`--scope` 含义：`missing`（尚未建索引）、`changed`（分析已变）、`failed`（上次失败）、`all`。

### 5. 一致性门禁（只读）

```bash
python run_understanding_benchmark.py consistency --project-id 1
python run_understanding_benchmark.py index-cost --project-id 1
```

`consistency` 的每一项都必须是 0（退出码 0），否则不要进入下一阶段：

| 项 | 含义 |
|----|------|
| `duplicate_documents` / `duplicate_embeddings` | 重复任务产生了重复索引 |
| `ready_embeddings_without_vector` | 无向量的行被标记 ready |
| `ready_embeddings_of_stale_analysis` | 过期分析的向量仍可被检索 |
| `ready_embeddings_wrong_dimension` | 维度不符的向量 |
| `auto_bindings_marked_verified` | 自动绑定被当成已验证 |
| `user_bindings_invalid_status` | 人工绑定状态异常 |
| `v3_unknown_count_written_as_zero` | 未知人数被写成 0 |
| `v3_payload_identity_keys` | payload 里出现身份字段 |

### 6. Stage B：新照片启用 V3（按项目，逐个开）

```bash
curl -X PUT http://127.0.0.1:8000/projects/1/semantic-index/understanding-settings \
  -H 'Content-Type: application/json' \
  -d '{"understanding_schema_version": "3.0", "understanding_prompt_variant": "standard"}'
```

- 需要项目管理员权限；只影响**之后**分析的图片，不会排队任何重新识别。
- 先在一个测试项目上开启，观察 `ai_jobs`：`model_params` 里会记录 `understanding_schema_version`、输出长度、耗时与解析尝试次数。
- 本地模型输出经常被截断时改用 `compact` 变体（同一契约、更短的 Prompt、输出下限 1024 tokens）。
- 关闭：把 `understanding_schema_version` 改回 `legacy`。已产生的 V3 分析与索引保留。

### 7. Stage C：对指定旧照片重新识别

```bash
python backfill_semantic_index.py upgrade --project-id 1 --photo-ids 12,13,14 --dry-run
python backfill_semantic_index.py upgrade --project-id 1 --photo-ids-file ids.txt --limit 100 --yes
```

- 必须显式 `--project-id`；不带 `--yes` 只是 dry-run。
- 项目仍是 `legacy` 时直接拒绝；已是 V3 的照片、未分析的照片、不属于该项目的照片会被列出并跳过。
- 每批最多 1000 张（超出部分计入 `deferred_over_limit`，下一批再排）；同一批照片已有排队 / 运行中的任务时不会重复创建。
- Vision 推理比文本嵌入昂贵得多，按需、分批进行，不要对全库执行。

### 8. 效果验证

```bash
python run_understanding_benchmark.py predict --dataset bench.json --project-id 1 --out predictions.json
python run_understanding_benchmark.py evaluate --dataset bench.json --predictions predictions.json --out report.json
```

- `predict` 使用项目当前配置的 Vision 模型，结果只写报告文件，不改数据库。
- `evaluate` 输出识别指标与 C / D / E 三组索引消融；缺少输入的指标标 `NOT RUN`。标注集格式见 `run_understanding_benchmark.py` 文件头。
- A / B 两组（V2 / V3 搜索引擎）由 Search V3 的 benchmark 负责。

## 辅助命令（只读或清理派生数据）

```bash
python backfill_semantic_index.py mark-stale --project-id 1   # 源文件变化的照片：分析标 stale、向量退役
python backfill_semantic_index.py prune --project-id 1        # 删除已没有分析来源的文档
python backfill_semantic_index.py status --all-projects       # 各项目索引覆盖率
```

## 回滚

1. **行为回滚**：把项目的 `understanding_schema_version` 改回 `legacy`。新分析立即恢复旧 Prompt；搜索仍走旧链路，不受影响。
2. **索引回滚**：`photo_semantic_documents` / `photo_semantic_embeddings` / `photo_object_person_bindings` 都是派生数据，可整体清空后重建。
3. **结构回滚**：`alembic downgrade 044_add_scan_fingerprints`（或 `046` 的上一个版本）。会删除三张新表与新增列，其中包含 `semantic_payload` 与人工确认的绑定，**执行前必须备份并再次获得批准**。

## 故障处理

| 现象 | 处理 |
|------|------|
| 回填退出码 2 | 嵌入服务不可用。按打印的游标先 `--scope failed` 再 `--scope missing` 续跑 |
| `status` 里 `embeddings_by_status.failed` 持续增长 | 检查嵌入服务；`backfill --scope failed` 重试 |
| V3 任务失败，`error_message` 含 `understanding_` | 模型输出不合约（截断 / 纯文本 / 身份猜测）。会按现有重试策略重试，耗尽后失败；上一次有效分析保留。改用 `compact` 或提高输出预算后对该批照片重新 `upgrade` |
| 任务失败码 `superseded_stale_analysis` | 正常现象：该任务的结果比库里已有的旧，已丢弃 |
| `consistency` 出现 `ready_embeddings_of_stale_analysis` | 运行 `mark-stale`，再检查源文件是否真的变化 |
| 搜索没有变化 | 预期行为：本功能只提供证据接口，`/search` 仍走旧链路，需 Search V3 接线后才生效 |

## 禁止事项

- 不要对全库执行 Vision 重新识别，也不要为此创建计划任务；Stage C 只针对明确列出的照片。
- 不要在未备份、未批准的情况下执行迁移、降级或清空索引表。
- 不要为了绕过权限或路径问题把缩略图 / 索引数据放到本地磁盘或改动存储布局。
- 不要降低一致性门禁来「通过」检查；不达标就停在当前阶段。
