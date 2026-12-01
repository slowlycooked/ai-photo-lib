# 照片库增量扫描（目录指纹裁剪）设计

日期：2026-11-30 · 状态：已实施（分支 `feat/scan-dir-fingerprints`，Alembic 044，待部署）· 关联：`apps/api/app/services/scanner.py`、`library_walker.py`、`scan_state_service.py`、`library_scan_scheduler.py`、`routers/project_scan.py`、[scan-pipeline.md](scan-pipeline.md)（现状链路）、[multi-library-paths-design.md](multi-library-paths-design.md)（多库路径）、[architect-design.md](architect-design.md) 第 10 节（目标态 `PhotoLibraryReader` / `scan_runs`）

## 1. 目标与现状

目标：日常 `library_scan` 只做**增量扫描**——只遍历上次扫描后有变化的目录；**全量扫描**只在明确条件（手动指定 / 周期到期 / 指纹失效 / 完整性存疑）下发生。

### 1.1 现状：已有文件级增量，但遍历与清理仍是全量

`scan_project()`（commit `c47aa3c` 起）已经实现了 rsync 式的**文件级**快速跳过：`photos.file_size + file_mtime_ns` 与磁盘 `stat` 一致且已有哈希 → 跳过哈希 / 缩略图 / DB 写入。但每次扫描仍然：

| 阶段 | 现状 | 每次扫描的 NAS 元数据开销 |
|------|------|---------------------------|
| 发现 | `root.rglob("*")` 枚举全部目录与文件 | 全部目录 readdir |
| 过滤 | 每个支持后缀文件 `entry.resolve()` ×2（排除缩略图根 / 隔离根）+ `entry.stat()` ×1 | 每文件 3+ 次往返 |
| 清理 | `cleanup_missing_project_photos` 对项目**全部** `Photo` 行做 `Path(file_path).exists()` | 每行 1 次往返 |

项目 4 约 3.27 万文件（`worker.log` 2026-11-23：`scanned=32722 inserted=51 updated=0`）。即使没有任何变化，每次扫描也要对 NAS 发出十几万次元数据请求。

### 1.2 实测依据（2026-11-30，Mac mini → NAS smbfs，只读探针）

在 `ai-photo-data`（生成物共享，非原片）上做的探针结果：

- **目录 mtime 语义**（smbfs，同客户端变更）：新建 / 重命名 / 删除文件、新建 / 重命名 / 删除子目录 → **父目录 mtime 都会变化**；**原地改写文件内容 → 父目录 mtime 不变**（POSIX 语义，已知盲区，见第 3 节）。
- **时间戳精度**：`st_mtime_ns` 为 100 ns 的整数倍（SMB FILETIME 粒度），不存在 FAT/旧 SMB 的 1–2 s 粒度问题。
- **冷 `stat` 单文件**：≈ 0.82 ms / 次。
- **`scandir` 一个约 330 项的目录**：≈ 180 ms，几乎全部耗在 open + 首个 entry（推测服务端一次性构建整页目录），折算 ≈ 0.55 ms / 目录项。
- 原片共享 `/Users/martinclaw/nas/photo` 为 **smbfs 只读挂载**：本机从不写入原片，所有变更来自 NAS 侧或其他客户端（手机备份、Synology 等）。

### 1.3 预期收益（项目 4 规模，无变化时的纯元数据开销）

| 场景 | 现状 | 本设计 |
|------|------|------|
| 目录枚举 | ≈ 3.3 万目录项 × 0.55 ms ≈ 18 s | 仅变化目录 |
| 文件 stat / resolve | ≈ 3.3 万 × 0.8 ms stat ≈ 26 s，另加每文件 2 次 resolve（冷开销未单独测量） | 仅变化目录内文件 |
| 清理 exists() | ≈ 3.3 万 × 0.8 ms ≈ 26 s | 仅变化 / 消失目录内的行 |
| 目录 stat | — | ≈ N_dirs × 0.8 ms（N_dirs ≈ 300 → < 0.3 s） |
| **合计** | **分钟级** | **秒级** |

## 2. 核心思路：两层增量

```
目录指纹（新增，Layer 1）           文件指纹（已有，Layer 2）
┌──────────────────────────────┐    ┌──────────────────────────────────┐
│ 对每个目录 stat(st_mtime_ns)  │    │ 对变化目录内的每个支持后缀文件：     │
│ 与上次成功扫描记录一致 → 剪枝：  │ →  │ size + mtime_ns 与 DB 行一致且     │
│ 不 readdir、不 stat 文件、     │    │ 已有哈希 → 跳过哈希/缩略图/写入     │
│ 其下 DB 行视为"仍在"不查 exists │    │ 否则 → 哈希 → refresh / upsert     │
└──────────────────────────────┘    └──────────────────────────────────┘
```

- 目录指纹只用 `st_mtime_ns`（SMB 上 `st_nlink` / 目录 size 不可靠，取目录项数又需要 readdir，违背剪枝目的）。
- 文件级逻辑（`_is_unchanged_file` / `_prepare_scan_file` / `_persist_prepared_file`）**不改**。
- 全量扫描 = 完整遍历所有目录，但**仍然**走 Layer 2 文件级跳过；只有 `rebuild=true` 才清空索引全量重处理。即三种模式：`incremental` < `full` < `rebuild`。

## 3. 可信前提、盲区与验证

**前提**：目录内新增 / 删除 / 重命名条目时，该目录 mtime 必须变化。这在探针中成立，但探针只能验证同客户端变更；其他客户端（NAS App、SMB 另一端）的写入依赖服务端文件系统语义（ext4/btrfs 均满足）。因此设计内置两道保护：

1. **验证模式（verify）**：首次启用后的前 N 次增量运行，实际执行**全量遍历**（处理结果与现状完全一致），同时**模拟**目录剪枝并对比：若全量遍历发现"某文件需要处理（新增 / 变化 / 缺失）但它所在目录本会被剪枝"，即为差异。差异 → 根状态置为 `suspect`。
2. **周期全量（仅计划扫描）**：计划触发（`trigger=schedule`）的扫描距上次全量遍历超过 `full_scan_interval_days`（默认 7）→ 自动全量，兜底所有 mtime 盲区；手动扫描不因间隔到期自动升级为全量（见 5.2「计划才全量」）。

**盲区（明确接受，由周期全量兜底）**：

| 变更 | 目录 mtime | 增量扫描 | 全量扫描 |
|------|-----------|---------|---------|
| 新增 / 删除 / 重命名文件或子目录 | 变化 | ✅ 发现 | ✅ |
| 原地改写文件内容（ExifTool、Lightroom 写回） | **不变** | ❌ 最迟下次全量发现 | ✅（size/mtime → 哈希 → upsert） |
| 整个目录被移动到库内其他位置 | 源父目录与目标父目录变化 | ✅（按新路径插入、旧路径清理；见第 12 节"移动识别"后续） | ✅ |
| NAS 时钟回拨导致 mtime 倒退 | mtime ≠ 指纹 | ✅ 重新遍历 | ✅ |

**`suspect` 是粘滞状态**：一旦置位，该根后续一律全量（原因码 `integrity_suspect`），在 UI / 日志中显式告警，直到 manager 调用 `POST /scan/state/reset` 或 `fingerprint_version` 变化。理由：差异意味着该存储上的目录 mtime 不可信，自动"再试一次"没有意义。

## 4. 数据模型（Alembic 044，expand 阶段）

### 4.1 `project_scan_root_state` —— 每项目每库根一条

```sql
CREATE TABLE project_scan_root_state (
  id                      BIGINT PRIMARY KEY AUTOINCREMENT,
  project_id              BIGINT NOT NULL REFERENCES projects(id) ON DELETE CASCADE,
  root_path               TEXT NOT NULL,          -- 配置写法，= project_library_paths.path
  fingerprint_version     TEXT NOT NULL,          -- 见 4.3
  status                  TEXT NOT NULL,          -- 'ok' | 'suspect'
  suspect_reason          TEXT,
  last_scan_mode          TEXT,                   -- 'incremental' | 'full' | 'rebuild' | 'incremental_verify'
  last_scan_reason        TEXT,                   -- 5.2 的原因码
  last_scan_task_ref      TEXT,                   -- 'task:845'，对齐 ProjectTask
  last_successful_scan_at TIMESTAMP,              -- 该根最近一次完整走完
  last_full_walk_at       TIMESTAMP,              -- 最近一次全量遍历（full/rebuild 均算）
  last_dir_count          INTEGER NOT NULL DEFAULT 0,
  last_dirs_pruned        INTEGER NOT NULL DEFAULT 0,
  verify_runs_remaining   INTEGER NOT NULL DEFAULT 0,
  created_at              TIMESTAMP NOT NULL DEFAULT now(),
  updated_at              TIMESTAMP NOT NULL DEFAULT now(),
  CONSTRAINT uq_project_scan_root_state UNIQUE (project_id, root_path)
);
```

### 4.2 `project_scan_dir_fingerprints` —— 每目录一行（派生缓存，可随时重建）

```sql
CREATE TABLE project_scan_dir_fingerprints (
  id                 BIGINT PRIMARY KEY AUTOINCREMENT,
  project_id         BIGINT NOT NULL REFERENCES projects(id) ON DELETE CASCADE,
  root_path          TEXT NOT NULL,
  dir_path           TEXT NOT NULL,               -- 配置写法的绝对路径，与 rglob 产出的 file_path 拼写一致
  mtime_ns           BIGINT NOT NULL,
  last_scan_task_ref TEXT,
  updated_at         TIMESTAMP NOT NULL DEFAULT now(),
  CONSTRAINT uq_project_scan_dir_fp UNIQUE (project_id, dir_path)
);
CREATE INDEX ix_project_scan_dir_fp_root ON project_scan_dir_fingerprints (project_id, root_path);
```

行数 = 目录数（项目 4 按 `YYYY/MM` 估计数百行），忽略不计。不采用"每根一个 JSON blob"：无法按根部分提交、无法 GC 消失目录、不便排查。

### 4.3 `fingerprint_version` 的组成（自动失效）

```
f"{SCANNER_FINGERPRINT_VERSION}:{sha1('|'.join(sorted(SUPPORTED_SUFFIXES)) + '|' + ','.join(sorted(EXCLUDED_DIR_NAMES)))[:8]}"
```

- 支持后缀集合或排除目录名一旦变化（例如新增视频格式），版本自动变化 → 全部指纹失效 → 自动全量，不需要人工记得去清表。
- 语义性变更（遍历规则、过滤规则）由开发者在 `SCANNER_FINGERPRINT_VERSION` 手动 +1。

### 4.4 `project_scan_schedule_settings` 新增列

- `incremental_enabled BOOLEAN NOT NULL DEFAULT true` —— 项目级开关 / 回退开关。
- `full_scan_interval_days INTEGER NOT NULL DEFAULT 7` —— 周期全量间隔；`0` 表示关闭周期全量（仅规则 4–6 / 8 仍可触发全量；UI 二次确认）。

模型 / `startup_schema_service.REQUIRED_TABLES` / `REQUIRED_COLUMNS` 同步登记（项目惯例：启动时校验 schema）。

## 5. 扫描模式与决策

### 5.1 三种模式

| 模式 | 遍历 | 文件处理 | 索引 | 指纹 |
|------|------|---------|------|------|
| `incremental` | 目录剪枝 | Layer 2 跳过未变文件 | 保留 | 读取 + 刷新 |
| `full` | 全部目录 | Layer 2 跳过未变文件 | 保留 | 不读取，整体重写 |
| `rebuild` | 全部目录 | 全部重新处理 | 先清空 | 整体重写 |

`incremental_verify` 是 `full` 的子模式：按 `full` 处理，附带模拟剪枝对比，用于验证前提。

### 5.2 决策规则（对每个库根独立判定；按优先级）

| # | 条件 | 模式 | 原因码 |
|---|------|------|--------|
| 1 | `rebuild=true` | `rebuild` | `rebuild` |
| 2 | 请求 `mode=full` | `full` | `requested_full` |
| 3 | 全局 `SCAN_INCREMENTAL_ENABLED=false` 或项目 `incremental_enabled=false` | `full` | `incremental_disabled` |
| 4 | 该根无 `root_state`（首次 / 新挂载的根 / 已重置） | `full` | `no_fingerprint_state` |
| 5 | `root_state.fingerprint_version != 当前版本` | `full` | `fingerprint_version_mismatch` |
| 6 | `root_state.status == 'suspect'` | `full` | `integrity_suspect` |
| 7 | `trigger == "schedule"` 且 `last_full_walk_at` 为空或早于 `full_scan_interval_days` | `full` | `full_walk_interval_elapsed` |
| 8 | `verify_runs_remaining > 0` | `full` + 模拟剪枝 | `incremental_verify` |
| 9 | 其余 | `incremental` | `incremental` |

说明：

- 请求 `mode=incremental` 只是"允许增量"，不越过 4–8 的安全规则；实际模式与原因码写回任务进度，UI 如实展示。
- **计划才全量**（Martin，2026-11-30）：周期全量（规则 7）只对计划触发的扫描生效；手动「重新扫描」（`mode=auto`）永不因间隔到期升级为全量，需要全量时明确选「全量扫描」。规则 4–6 / 8 是正确性保护（无基线 / 版本失效 / 存疑 / 验证期），对任何触发都生效。
- 模式 4/5 成功后 `verify_runs_remaining` 重置为 `SCAN_INCREMENTAL_VERIFY_RUNS`（默认 2），随后进入第 8 条验证；验证无差异则递减，归零后进入正常增量。
- 任何全量遍历成功后（规则 4–8 或手动 `mode=full`）都刷新 `last_full_walk_at`，周期间隔从最近一次全量起算；手动增量扫描不刷新该字段。
- 库根缺失（NAS 未挂载）→ 该根跳过，**不读不写**其 `root_state` 与指纹，整体 `done_with_errors`（沿用现状）；mtime 是持久属性而非事件，根恢复后无需强制全量。
- 库根被移除 → 由 `project_library_paths` 变更钩子删除对应 `root_state` / 指纹行（`ON DELETE CASCADE` 不覆盖路径维度，需显式清理）。

### 5.3 入口签名

```python
scan_project(
    db, project_id, *,
    rebuild: bool = False,
    mode: str = "auto",            # auto | incremental | full
    trigger: str = "manual",       # manual | schedule，决定规则 7（周期全量）是否生效
    scan_task_ref: str | None = None,   # "task:<id>"，写入 root_state / 指纹
    progress_callback=None,
)
```

`LibraryScanTaskHandler.run` 从 `request_params` 读取 `mode`（默认 `auto`）与 `trigger`（默认 `manual`）并传 `scan_task_ref=f"task:{task.id}"`。调度器无需改动（它已传 `trigger=schedule`，走 `auto`）。

## 6. 遍历算法

### 6.1 目录级遍历（替代 `_iter_library_root_files` 的 `rglob`；`services/library_walker.py`）

关键点：**父目录被剪枝不能连带剪掉子树**。目录 mtime 只反映直接条目的增删，深层变化不会冒泡到祖先；因此增量模式不是从根向下发现目录，而是把**指纹表里已知的目录**逐个 `stat` 一遍（每个 1 次往返），只对变化 / 新发现的目录 `readdir`。

```
walk_root(root, mode, fingerprints):        # fingerprints: dir_path -> mtime_ns（上一轮记录）
  visited = set()
  stack = [root] + 指纹表中的全部目录（已排序）   # 已知目录显式入栈
  while stack:
    d = stack.pop(); if d in visited: continue; visited.add(d)
    if d.name in EXCLUDED_DIR_NAMES or d.resolve() 在 thumb_root / quarantine_root 之下: continue  # 按目录排除

    pre = d.stat()                                    # 1 次往返；FileNotFoundError → removed_dirs++，continue
    fp = fingerprints.get(str(d))
    unchanged = fp is not None and fp == pre.st_mtime_ns and not in_grace_window(pre)
    if mode == incremental and unchanged:
      pruned_dirs.add(str(d)); dirs_pruned += 1; continue  # 不 readdir、不 stat 文件
    if mode == incremental_verify and unchanged: simulated_pruned_dirs.add(str(d))

    entries = list(os.scandir(d))                    # 先读完整个目录
    post = d.stat()                                   # readdir 后立即再 stat
    for e in entries:
      if e.is_dir(follow_symlinks=False): stack.append(e.path)   # d_type，零 syscall；不进入符号链接目录
      elif Path(e.name).suffix.lower() in SUPPORTED_SUFFIXES and e.is_file():
        yield d, e                                    # 进入现有文件管线（stat + 快速跳过 / prepare）
    stack.sort(子目录名倒序)                          # 遍历顺序确定

    if pre.st_mtime_ns == post.st_mtime_ns and not in_grace_window(post):
      new_fingerprints[str(d)] = post.st_mtime_ns   # 枚举期间目录稳定才记录
    else: unstable_dirs += 1                         # 本次不记录，下次必然重走
```

要点：

- 没有指纹的新目录（新增子树）由 `readdir` 发现并整棵走完，所以「已知目录入栈」+「readdir 发现」两者合起来覆盖整棵树；`visited` 去重。
- `is_dir()` / `is_file()` 在 macOS smbfs 上走 `d_type`（实测 ≈ 0.001 ms，无 syscall）；后缀过滤纯字符串比较。只有**支持后缀的文件**才 `stat`（Layer 2 需要 size/mtime）。
- 缩略图根 / 隔离根排除改为**按目录**判断，去掉现状每文件 2 次 `resolve()`。
- `EXCLUDED_DIR_NAMES` 初始集合 `{"@eaDir", "#recycle", "#snapshot"}`（Synology 缩略图 / 回收站 / 快照目录；当前原片共享根下均不存在，纯防御）。
- 计数语义：`dirs_total` = 本轮访问过的目录数（已知 + 新发现），`dirs_walked` / `dirs_pruned` 为其拆分；剪枝父目录时子目录仍各算一次（只 `stat`，不 `readdir`）。
- 已知目录已不存在 → 计入 `removed_dirs`，不报错：其父目录 mtime 必然变化而被重走，旧指纹在提交时因未被访问而删除。

### 6.2 宽限窗口

`in_grace_window(st) := st.st_mtime_ns >= (scan_started_at_ns - grace_seconds * 1e9)`，`grace_seconds = SCAN_DIR_MTIME_GRACE_SECONDS`（默认 2）。

命中宽限的目录即使指纹一致也**重新遍历**，且本次**不记录**新指纹。目的：覆盖服务端时间戳粒度（当前 NAS 为 100 ns，但换存储可能为 1–2 s）与扫描启动瞬间的竞态。代价仅是启动前 2 s 内改动过的目录下次再走一遍。

### 6.3 缺失照片清理增量化

现状对项目全部行做 `exists()`。改为：

```
rows_by_parent = group existing_index by str(Path(file_path).parent)
for parent, rows in rows_by_parent:
    if parent in pruned_dirs:      skip            # 目录指纹未变 → 条目集合未变 → 行仍在
    elif parent in walked_dirs:    candidates = rows 中路径 ∉ seen_paths 的行
    else:                          candidates = rows   # 目录消失 / 不在当前根下 / 被排除 → 回退现状逻辑
cleanup_missing_project_photos(db, project_id, batch_size, candidate_file_paths=candidates)
```

`candidate_file_paths=None` 时保持现状全量行为（兼容现有调用与测试）。候选行仍逐个 `exists()` 再删，保留"文件存在但已不在支持后缀内则不删行"的现状语义。

### 6.4 指纹提交协议（按根、根完成后一次事务）

- 指纹先全部驻留内存；某根的遍历 + `drain_completed(wait_for_all=True)` + 最后一次照片 commit 之后，在**同一事务**内：upsert 该根全部 `new_fingerprints`、删除该根**本轮未访问**的旧行（目录已消失）、写 `root_state`（模式、原因、计数、时间、`verify_runs_remaining`、`status`）。本轮访问但未重记录的目录（宽限窗口内 / 枚举期间不稳定）**保留旧指纹**——旧值与新值在 mtime 未变时相等，变了则下次必然不匹配而重走，两个方向都安全。
- 取消 / 崩溃 / 异常 → 该根指纹与状态**不落盘**。已写入的 `Photo` 行保持（文件级幂等，现状不变）。下次扫描：目录 mtime 与旧指纹不等 → 重走 → 未变文件被 Layer 2 秒跳。无需"上次失败则强制全量"。
- 为什么不在目录级逐个提前提交：文件在 `ThreadPoolExecutor` 中异步持久化，目录 D 的指纹若先于 D 的文件落盘，崩溃后 D 被剪枝 → 新文件永远丢失。多根项目按根分别提交，已是足够的断点粒度。

### 6.5 验证模式的差异判定

按 `full` 遍历处理；同时维护"模拟剪枝集合"（指纹一致且不在宽限期的目录）。对每个被处理（insert / update / refresh-dirty）或缺失清理的文件，若其父目录 ∈ 模拟剪枝集合 → 记一条差异（路径 + 原因，最多保留 20 条进 `recent_errors`）。有差异 → `root_state.status='suspect'`，`suspect_reason` 记第一条差异；无差异 → `verify_runs_remaining -= 1`。

## 7. API 契约（向后兼容）

### 7.1 启动扫描

`POST /projects/{id}/scan/start?rebuild=false&mode=auto`

- `mode`：`auto`（默认，由 5.2 规则决定）/ `incremental` / `full`；其他值 422。
- `rebuild=true` 隐含 `mode` 忽略。
- `request_params` 记录 `{"mode": "...", "rebuild": bool, "trigger": "manual"}`（调度器仍记 `trigger: "schedule"`）；`trigger` 参与模式决策——仅计划扫描应用周期全量规则。
- 手动 `mode=auto` = 增量优先：只在安全规则（无基线 / 版本失效 / 存疑 / 验证期）触发时才全量，原因码如实回写。Web 勾选「全量扫描」开关时发 `mode=full`（见 7.5）。
- 响应与现状相同（`message` + `ScanStatus`），实际模式在 Worker 开始执行后通过进度回写。

### 7.2 `ScanStatus` 新增字段（均有默认值，旧客户端不受影响）

| 字段 | 类型 | 说明 |
|------|------|------|
| `scan_mode` | `str?` | `incremental` / `full` / `rebuild` / `incremental_verify`；多根时取"最重"的模式 |
| `scan_mode_reason` | `str?` | 5.2 的原因码 |
| `dirs_total` / `dirs_walked` / `dirs_pruned` | `int` | 目录计数 |
| `verify_result` | `str?` | `ok` / `discrepancy` / `not_run` |
| `scan_roots` | `list[dict]` | 每根 `{root, mode, reason, dirs_total, dirs_pruned}`（写入 `result_payload`，供 UI 与排障） |

`empty_scan_state()` 同步补默认值。

### 7.3 新增端点（manager 权限）

- `GET  /projects/{id}/scan/state` → 每根 `root_state` 摘要 + 项目策略（`incremental_enabled`、`full_scan_interval_days`）+ 当前 `fingerprint_version`。UI 用来展示"上次全量：x 天前 / 状态：存疑"。
- `POST /projects/{id}/scan/state/reset` → 删除该项目的 `root_state` 与指纹行（下一次扫描即全量，原因 `no_fingerprint_state`）。用于解除 `suspect` 或人工排障后重建基线；写应用日志。

### 7.4 调度设置

`ProjectScanScheduleUpdate/Response` 增加 `incremental_enabled`（默认 `true`）与 `full_scan_interval_days`（`0–365`，默认 `7`）。

### 7.5 Web UI（`ScanPanel.tsx`）

- **「全量扫描」是独立开关**（Martin，2026-11-30）：与现有「重建照片库索引」同样式的 checkbox 卡片，仅本次扫描生效，**不是**「重新扫描」的下拉选项；放在重建开关上方。
  - 标题「全量扫描」；说明「遍历所有目录；未变化的文件仍跳过处理，不清除索引。手动扫描不会自动全量，需要时勾选此项。」
  - 勾选后主按钮文案由「重新扫描」变为「全量扫描」；无确认弹窗（非破坏性）。重建开关保留现有确认弹窗。
  - 勾选「重建」时自动勾选并禁用「全量扫描」（rebuild 隐含全量），避免两个开关组合的歧义。
- 主按钮 → `onStart({ rebuild, full })` → `useScan` → `api.projectScans.start(projectId, { rebuild, mode: full ? "full" : "auto" })`，`trigger=manual`。两个开关都不勾时为 `mode=auto`：手动扫描不因间隔到期自动全量。
- 状态行显示实际模式与原因：`增量扫描 · 跳过 1,842/1,900 个目录`；若因安全规则升级则显示 `全量扫描（首次建立基线 / 指纹版本更新 / 验证中 / 完整性存疑）`。
- 调度面板（现标题「定时增量扫描」）增加「每 N 天自动全量」与「启用增量扫描」；`suspect` 状态用警示色展示，并提供「重置扫描基线」入口（`scan/state/reset`，需二次确认）。

## 8. 配置项

| 键 | 默认 | 作用 |
|----|------|------|
| `SCAN_INCREMENTAL_ENABLED` | `true` | 全局总开关 / 回退开关；`false` 时行为与现状完全一致且不读写指纹表 |
| `SCAN_INCREMENTAL_VERIFY_RUNS` | `2` | 每次重建基线后执行验证模式的次数 |
| `SCAN_DIR_MTIME_GRACE_SECONDS` | `2` | 6.2 宽限窗口 |
| 项目级 `incremental_enabled` | `true` | 见 4.4 |
| 项目级 `full_scan_interval_days` | `7` | 见 4.4 |

现有 `scan_*` 配置不变。新键需进入受管键检查（项目惯例）。

## 9. 可观测性

日志（`app.services.scanner` / `app.services.library_walker`）：

- `scan_mode_decided project_id=4 trigger=schedule root=/… mode=full reason=full_walk_interval_elapsed`
- `scan_root_complete project_id=4 root=/… mode=incremental dirs_total=1900 dirs_walked=58 dirs_pruned=1842 files_seen=1240 skipped_unchanged=1180 latency_ms=4210`
- `scan_verify project_id=4 root=/… result=ok remaining=1` / `result=discrepancy count=3 first=…`（warning）
- `scan_state_reset project_id=4 by_user_id=…`（应用审计）

进度：`current_stage` 新增取值 `verify`（仅验证模式）；`message` 维持现有集合。`result_payload` 含 `scan_roots`，`/scan/status` 可直接读取。

排障入口：`GET /scan/state` 一眼看出每根的模式、上次全量时间、是否 `suspect`。

## 10. 测试计划

单元测试（本地临时目录 + SQLite，沿用 `test_scanner_incremental.py` 风格，不依赖 NAS）：

**遍历 / 指纹**
1. 无变化的树 → 全部目录剪枝；`_prepare_scan_file_with_retries` / `_persist_prepared_file` 未被调用；剪枝目录下的行不触发 `exists()`。
2. 已有目录新增文件 → 该目录重走、文件插入、目录指纹更新；其他目录仍剪枝。
3. 删除文件 → 该目录重走，行进入清理候选并被删除。
4. 新增多级子目录 → 全部遍历并记录指纹。
5. 整个目录被删除 → 其下行走 `exists()` 回退路径被清理。
6. 枚举期间目录 mtime 变化（mock `stat` 前后不同）→ 该目录不记录指纹。
7. 宽限窗口：目录 mtime 在扫描开始前 2 s 内 → 即使指纹一致也重走。
8. 排除目录名 / 缩略图根 / 隔离子树 → 不遍历、不记录指纹。
9. 原地改写内容（目录 mtime 不变）→ 增量**不**发现（断言已知盲区）；`mode=full` 发现并 upsert。

**模式决策**（`decide_scan_mode` 纯函数，表驱动覆盖 5.2 全部 9 行）
10. 首次运行 / 新根 → `full` + `no_fingerprint_state`；成功后 `verify_runs_remaining=2`。
11. `SUPPORTED_SUFFIXES` 变化 → `fingerprint_version` 变化 → `full` + `fingerprint_version_mismatch`。
12. `suspect` → 永远 `full`；`reset` 后恢复 `no_fingerprint_state`。
13. 间隔到期 + `trigger=schedule` → `full` + `full_walk_interval_elapsed`；间隔到期 + `trigger=manual` → `incremental`（计划才全量）；`0` 表示关闭周期全量（规则 7 不触发）。
14. `mode=full` 请求 → `requested_full`；`rebuild=true` → `rebuild` 且索引清空。

**提交协议 / 失败**
15. 取消或异常中断 → 该根指纹与状态不变；已写入的 `Photo` 行保留；下一次增量正确重走变化目录。
16. 多根：一根缺失 → 不读写其状态；其余根正常提交。
17. 根被移除 → 对应状态 / 指纹行删除。

**验证模式**
18. 模拟剪枝集合内出现需处理文件 → `discrepancy`、`suspect` 置位、`recent_errors` 含差异；无差异 → 递减。

**API / 契约**
19. `mode` 非法值 422；`ScanStatus` 新字段默认值；`result_payload.scan_roots`；`scan/state` 与 `reset` 权限（manager）与 404 语义；调度字段校验。
20. 现有 `test_scanner_incremental.py` / `test_scanner_pipeline.py` 全部保持通过（无指纹行时行为等于现状）。
21. Web（Vitest，`ScanPanel`）：渲染独立「全量扫描」开关；主按钮文案随开关变化；勾选时 `projectScans.start` 收到 `mode: "full"`；勾选重建时全量开关自动勾选并禁用；`npm run typecheck`。

## 11. 迁移、回滚与上线步骤

1. Alembic `044_add_scan_fingerprints`：两张新表 + 调度表两列；模型、`startup_schema_service`、测试同步。
2. 代码：新增 `services/library_walker.py`（纯遍历，可单测）、`services/scan_state_service.py`（指纹 / 根状态读写、`decide_scan_mode`、`fingerprint_version`）；`scan_project` 改为编排；`cleanup_missing_project_photos` 增加 `candidate_file_paths`。
3. 上线顺序：先合并后端（UI 可后到）→ 第一次计划扫描自动为全量（`no_fingerprint_state`）并建立基线 → 之后 2 次验证模式 → 进入增量。观察 `scan_root_complete` 的 `latency_ms` 与 `scan_verify`。
4. 回滚：`alembic downgrade 043_add_project_scan_schedule`（新表仅派生缓存，无业务数据损失）+ `git revert`；或仅设 `SCAN_INCREMENTAL_ENABLED=false` 热回退到现状行为，不必回滚 schema。
5. 风险边界：不改变存储布局（缩略图仍在 NAS `ai-photo-data/thumbs`）、不改变运行时服务、不触碰原片（只读挂载），无 ServiceHub 登记变化（无新常驻进程）。

## 12. 非目标与后续

- **移动识别**（后续，独立设计）：目录移动目前是"新路径插入 + 旧路径清理"，会丢失 AI 分析 / 人脸关联。可在清理候选与新增文件之间按 `file_hash + file_size` 匹配并改写 `file_path`（含 `uq_photos_project_file_path` 与缩略图复用处理）。增量扫描让这一优化更有价值，但不属于本设计范围。
- **`scan_runs` 表**（architect-design 第 10 节）：本设计用 `root_state.last_scan_task_ref` 过渡；迁移到 `scan_runs` 时把指纹的 `last_scan_task_ref` 改为外键即可。
- **目录项列表缓存**：不在指纹中保存文件清单（体积与一致性都不划算）；大目录（数千文件）的单次 readdir ≈ 数秒，可接受。
- **调度器每分钟 INFO 日志**（`library_scan_schedule_checked`）：与本设计无关，建议另案降噪。

## 13. 决策记录与待确认

**已决策**

- 2026-11-30 Martin：**计划才全量**——周期全量仅在计划扫描（`trigger=schedule`）时触发，手动扫描不自动升级为全量（已落入 3、5.2 规则 7、5.3、7.1、7.5、9、10）。
- 2026-11-30 Martin：**UI 独立开关**——「全量扫描」为与「重建照片库索引」同样式的独立 checkbox 卡片，非下拉选项、非次级按钮（已落入 7.5、10-21）。
- 2026-11-30 Martin：**`suspect` 粘滞 + 人工重置**——验证模式发现差异后该根一律全量，不自动重试；只由 manager 调用 `scan/state/reset` 或 `fingerprint_version` 变化解除（已落入 3、5.2 规则 6、7.3）。
- 2026-11-30 Martin：**周期全量默认 7 天、验证模式默认 2 次**（已落入 4.4、5.2 规则 7/8、8）。

**待确认**

1. 是否要在上线前由 Martin（或授权运行）执行一次只读 dry-run 对比脚本（遍历原片目录名与 mtime，不读内容），预先确认远程写入场景下的目录 mtime 语义；dev 不在未授权情况下访问原片目录。

## 14. 实施记录（分支 `feat/scan-dir-fingerprints`）
| 层 | 文件 | 变更 |
|----|------|------|
| schema | `alembic/versions/044_add_scan_fingerprints.py`、`models/scan_state.py`、`models/scan_schedule.py` | 两张新表 + 调度表两列；`startup_schema_service` 登记必需表 / 列 |
| 配置 | `config.py` | `scan_incremental_enabled` / `scan_incremental_verify_runs` / `scan_dir_mtime_grace_seconds` |
| 决策 / 持久化 | `services/scan_state_service.py` | `fingerprint_version`、`decide_scan_mode`、按根提交 / 重置 / 清理陈旧根、`describe_project_scan_state` |
| 遍历 | `services/library_walker.py` | 已知目录显式访问 + mtime 剪枝 + pre/post 稳定性指纹 |
| 编排 | `services/scanner.py` | `scan_project(..., mode, trigger, scan_task_ref)`：逐根决策 / 遍历 / 提交，验证模式差异判定，清理候选集 |
| 清理 | `services/photo_cleanup.py` | `cleanup_missing_project_photos(candidate_file_paths=)` |
| 任务 | `services/project_task_handlers.py`、`project_task_service.empty_scan_state`、`schemas/scan.ScanStatus` | 透传 `mode` / `trigger` / `task:<id>`；状态新字段 |
| API | `routers/project_scan.py`、`schemas/scan.py`、`scan_schedule_service.py` | `scan/start?mode=`、`GET scan/state`、`POST scan/state/reset`（活动任务时 409）、调度策略字段 |
| Web | `api/types.ts`、`api/projectScans.ts`、`hooks/useScan.ts`、`components/ScanPanel.tsx`、`pages/TasksPage.tsx` | 独立「全量扫描」开关、模式 / 剪枝目录展示、`suspect` 告警 + 重置、调度策略字段 |
| 测试 | `tests/test_scan_state_service.py`、`tests/test_scanner_incremental.py`（新增 17 个剪枝 / 验证 / 中断用例）、`tests/test_scan_schedule_service.py`、`tests/test_photo_cleanup_endpoints.py`；`ScanPanel.test.tsx` | 见第 10 节 |

实施与设计稿的两处细化：① 6.1 改为「已知目录显式访问」（设计初稿的纯 `readdir` 发现会让父目录剪枝连带剪掉子树，深层变化被漏掉）；② 6.4 增加「访问但未重记录保留旧指纹」规则（否则宽限窗口内的目录会把基线越扫越少）。
