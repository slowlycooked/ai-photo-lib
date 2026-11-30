# 照片库扫描链路（当前实现）

> 定位：本文描述**当前代码已落地**的照片库扫描 / reindex 链路，供排查与迭代参考。
> 目标态设计（`scan_runs` 表、`ScanAppService` 等）见 [architect-design.md](architect-design.md) 第 10 节，两者差异见本文第十三节。
> 代码基线：`apps/api/app/services/scanner.py`（`scan_project` / `reindex_project`），触发与任务链路见下文。

## 一、总览

一次 `library_scan` 任务的处理流程：

```
POST /projects/{id}/scan/start
        │  (入队前 fail-fast 校验库路径)
        ▼
ProjectTask(task_type=library_scan) 入队
        │  Worker TaskClaimService.claim_next() 领取
        ▼
scan_project()
  1. 扫描根解析（多库路径，去重/嵌套折叠/缺失标记）
  2. 前置校验（thumbnail_path 必填且可写，fail-fast）
  3. [rebuild=true] 先清空项目照片索引
  4. 加载 existing 索引（file_path → hash/thumbnail/folder/tombstone）
  5. 发现阶段：遍历根 → 过滤后缀/生成物目录/tombstone
  6. 并发准备：sha256 + EXIF/尺寸 + 缩略图（refresh 快路径 / upsert 慢路径）
  7. 持久化：单文件 SAVEPOINT 隔离，按批 commit
  8. 收尾：缺失照片清理（可选）→ 文件夹计数重算 → 状态收尾
```

`library_reindex` 不遍历文件系统，直接遍历 DB 记录重抽元数据（见第十节）。

## 二、触发与任务模型

入口：`apps/api/app/routers/project_scan.py`

| 端点 | 作用 |
|------|------|
| `POST /projects/{id}/scan/start?rebuild=` | 入队 `library_scan`（需 project manager 权限） |
| `GET /projects/{id}/scan/status` | 返回活动任务（否则最近一次）scan/reindex 状态 |
| `POST /projects/{id}/scan/cancel` | 请求取消当前活动 scan/reindex 任务 |
| `POST /projects/{id}/scan/reindex?scope=` | 入队 `library_reindex` |

关键规则：

- 入队前调用 `validate_project_library_paths()` 校验**每一个**配置的库根：必须存在且是目录，否则返回 422 并给出可操作错误信息（`project_scan_runtime_service.py`）。
- 同一项目同时只允许一个活动 scan/reindex 任务：重复 `scan/start` 返回 `Scan already in progress`，不重复入队。
- API 只入队不执行。Worker 通过 `TaskClaimService.claim_next()` 在 `ProjectTask` / `AIJob` 双队列按创建时间领取（`FOR UPDATE SKIP LOCKED` + lease/heartbeat）。
- 任务分发在 `project_task_handlers.py`：`LibraryScanTaskHandler` → `scan_project(rebuild=request_params.rebuild)`；`LibraryReindexTaskHandler` → `reindex_project(scope)`。
- 进度通过 `progress_callback` → `persist_progress` 写回任务记录，`/scan/status` 读的是持久化状态，不是进程内存。
- 取消：`cancel_requested` 命中后扫描抛出异常终止，`executor.shutdown(cancel_futures=True)` 停止派发新任务。
- Stuck 恢复：scan/reindex 任务 lease 过期后策略为 `resume_from_checkpoint`（重新领取；扫描以文件为幂等单元，重扫安全）。

## 三、扫描根解析（多库路径）

`project_library_service.get_project_library_paths()`：

- 库根来自 `project_library_paths` 子表，按 `position` 排序；子表为空时回退 legacy `projects.photo_library_path` 单值（1:N 迁移兼容，设计见 [multi-library-paths-design.md](multi-library-paths-design.md)）。

`scanner._resolve_scan_roots()`：

- 枚举时保留**配置写法**（不 resolve），保证生成/匹配的 `file_path` 与已持久化拼写一致。
- `resolve()` 仅用于判断重复与嵌套：同一根（resolve 后相同）只扫一次；嵌套在其他配置根内的根被丢弃（外层根胜出）。
- 不存在的根进入 `missing` 列表：
  - **全部根缺失** → 扫描直接失败，message 为 `Directory not found: ...`，不回退任何全局路径。
  - **部分根缺失** → 记 warning 与 error 后继续扫可用根；收尾时**跳过缺失照片清理**（防止把不可用根上的照片误判为已删除并清掉记录），最终 message 为 `done_with_errors`。

## 四、前置校验（fail-fast）

满足以下任一条件时扫描立即失败，不回退全局配置、不运行时改写项目配置（排障见 [../Runbook/scanner-failfast-runbook.md](../Runbook/scanner-failfast-runbook.md)）：

- 项目 `thumbnail_path` 为空。
- `thumbnail_path` 不可写（`mkdir -p` + 临时文件探测，`_is_writable_directory`）。
- 全部库根不存在（见第三节）。

## 五、发现与过滤

对每个扫描根 `rglob("*")` 逐项过滤：

1. 只处理普通文件。
2. 后缀必须在 `SUPPORTED_SUFFIXES`（`thumbnail.py`）：
   - 图片：`.jpg .jpeg .png .webp .heic .heif`
   - 视频：`.mp4 .mov .m4v .avi .mkv .webm`
3. 排除缩略图根与隔离根（`PHOTO_QUARANTINE_ROOT`）下的文件，避免生成物/待删件被再次当作原片。
4. tombstone 跳过：existing 索引中 `deleted_at IS NOT NULL` 或 `status = quarantined` 的文件不再入队。

计数字段：`scanned` / `discovered_count` 由此阶段累加。

## 六、并发准备（prepare）

`ThreadPoolExecutor` 生产者-消费者模型（`scan_project` 内 `drain_completed`）：

- 线程数 = `scan_thumbnail_concurrency`（默认 4）。
- 内存队列上限 = `max(scan_queue_max_size, 线程数)`（默认 200）；达到上限后按 `FIRST_COMPLETED` 回收结果形成背压。
- 每个文件在 `_prepare_scan_file_with_retries` 中执行，非永久错误最多重试 `scan_task_retry_limit`（默认 3）次；永久错误（`FileNotFoundError` / `IsADirectoryError` / `UnidentifiedImageError` / `ValueError`）立即失败。

单文件准备内容（`_prepare_scan_file`）：

- `relative_path` / `folder_path` 相对**各自扫描根**计算（多根分别计算，`path_utils.build_relative_paths`）。
- 全文件 sha256 哈希（`_compute_hash`，64KB 分块）。
- **refresh 快路径**：existing 记录哈希相同 → 复用已有缩略图（仅当缩略图文件丢失时重生成），不再重抽 EXIF / 尺寸，`action=refresh`。
- **upsert 慢路径**：MIME 推断（`.heic/.heif` 特判 `image/heic`）→ 尺寸（图片 Pillow、视频 `cv2.VideoCapture`）→ EXIF（exifread；HEIC/HEIF 经 Pillow 抽出 APP1 段再喂给 exifread）→ 强制重生成缩略图，`action=upsert`。

## 七、数据库持久化（persist）

`_persist_prepared_file`，全部读写严格限定 `project_id`：

- 查找键为 `(project_id, file_path)`：同一物理文件可在不同项目各自成行，互不迁移所有权。
- persist 阶段再次检查 tombstone，命中则跳过（`Skipped quarantined photo`）。
- `action=refresh`：仅补差异 —— 缩略图路径变化、文件夹字段陈旧（文件在库内被移动过）、地点可补时更新，`updated++`。
- `action=upsert`：新插入 `Photo(status=pending)` 或全量覆盖哈希/尺寸/EXIF/GPS/相机等元数据，并 `resolve_photo_location(force=True)`。
- 文件夹层级经 `ensure_folder_path` 建立并缓存（`_folder_cache`，出错时失效重建）。
- 事务策略：**单文件 `begin_nested()`（SAVEPOINT）隔离失败**，一个坏文件不会回滚同批其他已写文件；每 `scan_db_write_batch_size`（默认 20）个文件 commit 一次，结束时 flush 剩余。
- 失败文件记入 `recent_errors`（保留 20 条）与 `recent_files`（保留 100 条，含 status/message）。

## 八、扫描收尾

- `cleanup_missing_project_photos`：删除文件已不存在的照片记录及其缩略图，批量提交。**任一库根缺失时跳过**（见第三节）。
- `recompute_project_folder_counts`：重算文件夹计数；失败只记 error 并把最终 message 置为 `done_with_errors`，不阻塞状态收尾。
- 最终 message：`done` 或 `done_with_errors`。

## 九、rebuild 全量重建

`scan/start?rebuild=true`：

- 先执行 `rebuild_project_photo_index`：删除该项目全部 `Photo` 行（衍生记录随外键级联）、显式删除缩略图与 derivative 文件；**不触碰任何原片**。
- 旧照片 ID 作废，新扫描生成新 ID 与新缩略图。
- rebuild 在加载 existing 索引**之前**执行，随后走全量 upsert 流程。

## 十、reindex 元数据重建（不遍历文件系统）

`reindex_project(scope)`，直接遍历 DB 记录：

| scope | 范围 |
|-------|------|
| `missing_metadata`（默认） | `taken_at IS NULL` |
| `missing_location` | 有 GPS 且 `location_resolved_at IS NULL` |
| `all` | 项目内全部未删除照片 |

- 对每条记录重抽 EXIF，仅覆盖非 None 字段；文件不存在记 warning 跳过。
- 每照片单独 commit，失败回滚单条并继续。
- 主要用途：开启 reverse geocode 后的地点回填（操作顺序见根 README 第 8 节与 [../Runbook/location-backfill-runbook.md](../Runbook/location-backfill-runbook.md)）。

## 十一、进度、状态与日志

`/scan/status` 返回 `ScanStatus` 快照，主要字段：`running`、`scanned`、`discovered/prepared/persisted_count`、`inserted`、`updated`、`errors`、`current_stage`（`discovery` / `prepare` / `persist` / `rebuild` / `cleanup` / `done`）、`current_path`、`queue_depth`、`last_stage_latency_ms`、`message`、`recent_errors`、`recent_files`。

日志关键字（`app.services.scanner`）：

- `scan_file_skipped` / `scan_file_persisted`（debug，单文件）
- `scan_prepare_retry`（warning，重试）
- `Project %d scan complete — scanned=… inserted=… updated=… errors=… commits=…`（info，收尾汇总）

## 十二、配置项

| 键 | 默认 | 作用 |
|----|------|------|
| `scan_thumbnail_concurrency` | 4 | prepare 线程数 |
| `scan_queue_max_size` | 200 | 内存队列上限（实际取 max(该值, 线程数)） |
| `scan_db_write_batch_size` | 20 | 持久化批量提交大小（rebuild/cleanup 复用） |
| `scan_task_retry_limit` | 3 | 单文件准备重试上限 |
| `PHOTO_QUARANTINE_ROOT` | `/Users/martinclaw/nas/ai-photo-data/tobetrash` | 扫描排除的隔离根 |

## 十三、与目标态设计的差异

[architect-design.md](architect-design.md) 第 10 节的 `scan_runs` 表 / `ScanAppService` / `ScanRunRepository` 尚未落地。当前实现：

- 扫描状态持久化在 `ProjectTask`（进度 + result payload），没有独立 `scan_runs` 表；
- 入口仍是 `routers/project_scan.py` + `project_task_handlers.py`，未拆出独立 AppService；
- 本文档描述的是现状，目标态迁移时以 architect-design 为准并同步更新本文。

## 十四、相关文档

- [../Runbook/scanner-failfast-runbook.md](../Runbook/scanner-failfast-runbook.md) — fail-fast 排障步骤
- [multi-library-paths-design.md](multi-library-paths-design.md) — 一个项目挂多个库路径（1:N）的设计
- [agent-handoff.md](agent-handoff.md) 第 4.4 节 — 扫描规则要点（本文为其展开）
- 根 `README.md` 第 7/8 节 — 地点反查与 reindex 运维
