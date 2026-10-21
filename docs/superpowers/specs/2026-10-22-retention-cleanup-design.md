# 定期清理（反向保留）设计

- 日期：2026-10-22
- 状态：已获用户批准（含删除台账与媒体大小两项增量需求）
- 关联：`docs/superpowers/specs/2026-10-11-project-restructure-design.md`（scheduler 包结构与 api/fsops 由来）

## 1. 目标与约束

**目标**：已刮削内容默认在 N 日后自动删除（源文件 + 整理后数据），用户收藏的内容永久豁免；全程留有可查询的删除台账；影片库可见每条记录与全库的磁盘占用。

**用户决策记录**：
- 执行载体：**独立清理线程**（约 30 分钟一检查），与定时扫描互不依赖——定时扫描关闭时清理照常运行
- 取消收藏一条已过期的记录 → 下个清理周期即删除（"只有收藏的才留"的自然推论）
- 配置放**顶层 `retention:` 段**（独立开关、独立线程，与扫描节奏无关）
- 删除台账覆盖**所有删除动作**（自动清理 + 手动批量删除），修复手动删除"删完即无痕"的缺陷
- 功能默认关闭；`retain_days` 默认 7

**外部契约（不可破坏）**：
- `ScanHistory` 持久化文件 `scan_history.json` 旧格式必须可加载（新字段全部带默认值）
- `data/config.default.yml` 的 `{media_dir}` 令牌恰好出现一次、无注释、输出字节级约束不变
- 依赖方向规则不变：`scheduler → config/core/scanner`；`api → scheduler`；不得出现 `scheduler → api`

## 2. 语义规则

| 规则 | 内容 |
|---|---|
| 计时起点 | 刮削成功那一刻（`ScanResult.success_at`；`mark_success()` 每次成功都刷新——`already_exists` 重新成功即重置计时）。旧记录无此字段时回退用 `last_attempt` |
| 到期判定 | `status == 'success'` 且 `favorite == False` 且 `now − success_at > retain_days` 天 |
| 删除范围 | 源文件（`record.files`）+ 输出目录（视频/NFO/封面，rmtree + 空父目录回收）+ 移除历史记录——与现有手动"删除文件"完全同义（共用同一删除核心） |
| 收藏 | 任何状态都可收藏（failed 记录收藏后，将来重试成功即受保护）；收藏 = 永久豁免，直至取消收藏 |
| 不清理 | failed / pending 记录（文件尚未转移，归重试机制管）；无记录的孤儿文件（与手动删除语义一致） |
| 大小口径 | 每部影片占用 = 其输出目录树 `st_size` 之和（hard-link 模式下源与输出视频同 inode，只计一次 = 真实物理足迹）；全库占用 = Σ 成功记录 `size_bytes`（未知 0 不计入） |

## 3. 架构与组件

```
avradar/scheduler/
├── retention.py        # ★新：RetentionCleaner 线程 + run_cleanup_once() 用例 + 到期选择逻辑
├── deletion_log.py     # ★新：DeletionLogManager 删除台账（append-only JSON）
├── fsops.py            # ← 自 api/fsops.py 下沉（消除 scheduler→api 反向依赖）+ ★新 delete_record_files()
├── history.py          # ScanResult +3 字段；set_favorite()；mark_success() 写 success_at；update_output_dir() 统计大小
└── logs.py             # trigger_type 注释扩为 scheduled, manual, cleanup（无代码变更）
```

### 3.1 RetentionCleaner（线程）

- 单例（同 `get_scheduler()` 模式），守护线程，`_stop_event.wait(1800)` 每 30 分钟醒一次：日级清理粒度下 30 分钟让"改配置/取消收藏"的反馈足够快
- `configure(enabled, retain_days)` 由 lifespan（读 config）与 configure API 调用；线程每轮检查 `self.enabled`，关闭即空转等待
- `get_status()` → `{enabled, retain_days, last_cleanup_time, cleanup_count}`；`start()/stop()` 同 ScanScheduler 模式
- 生命周期挂 server `lifespan`：启动时读 `cfg.retention` 配置并按需 start，关闭时 stop

### 3.2 run_cleanup_once()（用例，纯函数式）

签名：`run_cleanup_once(history, execution_logs, deletion_log, retain_days, now=None) -> report`

1. 遍历 `history.get_all('success')`，筛出到期记录（复用与线程同一到期判定函数）
2. 逐条调 `fsops.delete_record_files()`（自动清理 trigger='cleanup'）
3. 每条结果写删除台账；全部完成后 `history.batch_remove_records(keys)` 一次落盘
4. 写一条执行日志：`trigger_type='cleanup'`，`details` 逐条 `{dvdid, freed_bytes, warnings}`，全部成功 `status='success'`、含警告 `'partial'`
5. 返回 `report = {expired, deleted, freed_bytes, warnings}`（供手动触发 API 直出）

`now` 参数可注入以便测试。线程循环体 = 异常包裹的 `run_cleanup_once`。

### 3.3 delete_record_files()（共享删除核心，fsops）

从 `api/scheduler.py` 的 `batch_delete_files` 内联逻辑抽出，签名：

`delete_record_files(record) -> {deleted_files: List[str], deleted_dir: str, freed_bytes: int, warnings: List[str]}`

- **freed_bytes 删除前统计**：源文件 + 输出目录树全部候选文件按 `(st_dev, st_ino)` 去重后求和（hard-link 源与输出同 inode 不双算）
- 安全边界不变：输出目录需 `_is_safe_to_delete_dir()` 通过；源文件需 `_within_any_root()`；越界跳过并记警告
- rmtree 后 `_cleanup_empty_parents()`；单条失败记警告不中断整批
- 语义与现手动删除一致：**尝试删除后无论是否有警告都移除记录**（警告留在台账里可追溯）
- 调用方：`api/scheduler.py` 的 batch-delete-files（trigger='manual'）与 `run_cleanup_once`（trigger='cleanup'）

### 3.4 DeletionLogManager（删除台账）

- 持久化 `deletion_log.json`（data dir，`AVRADAR_DATA_DIR` 环境变量 → 默认 `/app/config`，同 scan_history 约定）；锁 + 读改写全量落盘，同 ScanHistory 模式
- 条目 `DeletionEntry`：`{id, dvdid, cid, deleted_at, trigger, files, output_dir, freed_bytes, warnings}`；`id` = `时间戳_序号`（同秒内递增，避免手动批量删除同秒多条例目撞号）；新条目插队头；**上限 2000 条滚动淘汰**（审计用，比执行日志的 100 条宽裕）
- 方法：`add_entry()`、`get_logs(page, page_size, search=None)`（search 匹配 dvdid/cid）、`clear_logs()`、`get_statistics()` → `{total_entries, total_freed_bytes}`
- 实例挂在 `ScanScheduler` 单例上（`scheduler.deletion_log`，与 history/execution_logs 并列）

### 3.5 fsops 下沉

`avradar/api/fsops.py` → `avradar/scheduler/fsops.py`（文件级移动 + 新增 delete_record_files）。理由：retention（scheduler 包）需要删除助手，而 `scheduler → api` 违反分层；`scheduler → config` 合法（flow.py 已依赖 Cfg）。全仓引用点仅两处同步更新：`api/scheduler.py`、`unittest/test_webui_auth.py`。不留兼容垫片（沿用重构既定决策）。

## 4. 数据模型变更

`ScanResult` 新增字段（全部带默认值，旧 JSON 兼容）：

| 字段 | 类型 | 写入时机 |
|---|---|---|
| `favorite: bool = False` | 收藏标记 | `set_favorite(key, favorite)`（任意状态可切） |
| `success_at: str = ''` | 成功时刻 ISO 串 | `mark_success()`（每次成功刷新） |
| `size_bytes: int = 0` | 输出目录树大小 | `update_output_dir()` 遍历 `save_dir` 统计；backfill 接口补全存量 |

`ScanHistory` 新增/调整：
- `set_favorite(key, favorite) -> bool`（锁内改字段 + 落盘）
- `get_all(status, favorite: bool = None)` 扩展收藏过滤（`/records` 的 `favorite=true` 参数）
- `get_statistics()` 扩展返回 `{..., favorite, total_size}`
- 到期判定辅助：模块级 `is_expired(record, retain_days, now) -> bool`（含 `success_at` 空时回退 `last_attempt`），线程与 preview 共用

`task_manager.py`（WebUI 手动任务）无需改动：它经 `record_outcome → update_output_dir` 走到大小统计，与定时扫描同路径。

## 5. 配置

```yaml
retention:
  enabled: false
  retain_days: 7
```

- `config.py`：`class RetentionConfig(BaseConfig)` + `Cfg.retention: RetentionConfig = RetentionConfig()`（默认值 = 段可缺省，旧配置直接兼容）
- `data/config.yml` 与 `data/config.default.yml` 补该段（default 模板遵守无注释、`{media_dir}` 恰好一次的字节级约束）
- 持久化：`save_retention_config_to_file(enabled, retain_days)`——镜像 `save_scheduler_config_to_file` 的"读旧 YAML → 只改 retention 键 → 写回 → `Cfg.confz_instance = None`"，保留用户其余配置
- 用户直接编辑 config.yml 需重启进程生效（与 scheduler 现状一致）

## 6. API 契约（挂 `/api/scheduler` 下）

| 路由 | 说明 |
|---|---|
| `POST /record/favorite` `{key, favorite}` | 切换收藏；记录不存在返回 404 |
| `GET /records` + `favorite: bool` 查询参数 | 收藏筛选（任意状态）；响应记录自动含新字段 |
| `GET /retention` | `{config: {enabled, retain_days}, last_cleanup_time, expired_count}`——设置页与卡片"N 天后清理"提示共用 |
| `GET /retention/preview` | `{items: [{key, dvdid, success_at, age_days, remaining_days, size_bytes}]}`——未收藏成功记录的到期预览；到期即 `age_days > retain_days`（严格大于，与清理判定同源），`remaining_days = retain_days − age_days < 0` 为已到期 |
| `POST /retention/configure` `{enabled, retain_days}` | 持久化 + `RetentionCleaner` 即时起停 |
| `POST /retention/run` | 手动立即清理一次，直出 report |
| `GET /deletions` `?page=&page_size=&search=` | 台账分页 + `{statistics: {total_entries, total_freed_bytes}}` |
| `POST /deletions/clear` | 清空台账（确认模态在前端） |

`batch-delete-files` 行为不变，内部改调 `delete_record_files()` 并写台账（trigger='manual'）。

## 7. 前端（WebUI）

**api.js**：scheduler 组补 `favorite(key, fav)`、`retentionStatus()`、`retentionPreview()`、`retentionConfigure(cfg)`、`retentionRun()`、`deletions(page, size, search)`、`deletionsClear()`。

**library.js（影片库页）**：
- 页内 tab 由两个扩为三个：`影片记录` / `任务历史` / `删除日志`（新 tab 照任务历史模式：懒加载 + 脏标记 + 独立分页）
- **删除日志 tab**：搜索框（番号，300ms 防抖）+ 行列表（番号 + 删除时间 + 触发徽章"自动清理/手动" + 释放大小）+ 行展开（路径明细与警告）+ 清空按钮（确认模态）+ 顶部累计释放
- **星标**：卡片头部星标按钮（任意状态显示，收藏态实心）；点击局部更新，免整页重渲
- **状态筛选**：加"已收藏"tab（`favorite=true` 参数，计数取 statistics.favorite）
- **大小显示**：成功卡 meta 行显示占用（如"4.2 GB"）；工具条显示"视频库共 N 部 · 总占用 X GB"（statistics 已随 records 响应带回，零额外请求）
- **到期提示**：功能开启时，未收藏成功卡显示弱化标注"7 天后清理"（`retentionStatus()` 进程内缓存一次，剩余天数前端由 `success_at` 算；≤0 显示"已到期"）
- **批量操作条**：加"收藏 / 取消收藏"（按当前选择构成取动作标签，任意状态可批量收藏）
- **任务历史 tab**：触发徽章加第三态 `cleanup` → "清理"

**settings.js（设置页）**：定时扫描区块下方新增"定期清理"区块——开关 + 保留天数输入 + 保存（`retentionConfigure`）；附预览提示行（调 `retentionPreview` 汇总："已到期 N 条 · 将释放 X GB"）。

**css**：星标、大小/到期标注、删除日志 tab 样式（tokens.css 变量体系内）。

渲染纪律不变：动态内容一律经 `el()` 文本子节点写入；unmount 清订阅/定时器/blob/modal/在途请求。

## 8. 安全与并发分析

- **删除边界**：只允许发生在输入目录/媒体目录/输出根内（`_delete_allowed_roots`），越界跳过记警告——自动清理与手动删除同一套边界
- **三层缓冲**：默认关闭 + preview 先看后删 + 手动触发入口；另有执行日志（每轮清理逐条 detail）与删除台账（持久审计）双层记录
- **与刮削任务并发**：不检查 `is_running`。分析：到期记录 ≥ retain_days 前已成功，定时/手动扫描都跳过 `success` 记录不会重写其文件；`already_exists` 路径会刷新 `success_at`（计时重置、退出到期集），无真实竞争
- **时钟**：全部用 `datetime.now()` 本地时间比较，同现有 `last_attempt` 口径

## 9. 测试策略

`unittest/test_retention.py`（新增，全部离线）：
- 到期判定：6.9/7.1 天边界、收藏豁免、failed/pending 排除、`success_at` 空回退 `last_attempt`
- `delete_record_files()`：tmp_path 真文件——边界内删除成功、边界外跳过+警告、freed_bytes 按 inode 去重（`os.link` 造硬链）
- `run_cleanup_once()`：端到端（临时 history/台账/日志文件）——文件真删、记录真除、台账/执行日志/报告三者内容一致；注入 `now` 控时间
- `DeletionLogManager`：roundtrip、2000 条滚动淘汰、search 过滤
- `ScanHistory`：新字段 roundtrip、旧格式（无新字段）加载、`set_favorite` 持久化、statistics 扩展项

既有测试更新：`test_webui_auth.py`（fsops 导入路径）、`test_history_recorder.py`（update_output_dir 大小统计断言）。

API 层（照 `test_webui_auth.py` 的 TestClient 模式）：favorite 切换（含 404）、preview、configure 持久化到临时配置文件、deletions 分页/清空。

静态检查：`uv run flake8 avradar/scheduler avradar/api --select=F` 零告警。

## 10. 边界情况

| 情况 | 行为 |
|---|---|
| 取消收藏已过期记录 | 下个清理周期删除（用户已确认） |
| 用户"清除成功记录" | 收藏随记录一同消失（收藏态寄生在记录上，文档注明） |
| 旧记录无 `output_dir` / 文件已被手动删 | 删能删的，其余记警告；记录照常移除 |
| 单文件删除失败（占用/权限） | 记警告继续，台账可追溯 |
| hard-link 模式 | 大小与 freed_bytes 均按 inode 去重，不双算 |
| 旧记录 `size_bytes=0` | 不计入全库总量；backfill 一键补全 |
| 功能关闭时 | 线程空转等待，preview/手动清理 API 仍可用 |

## 11. 明确不做（YAGNI）

- CLI 侧收藏/清理入口（收藏是 WebUI 交互；不启用该功能即无影响）
- 回收站/软删除两段式确认（已有默认关 + preview + 台账兜底）
- failed 记录的清理（归重试机制管）
- size_bytes 的自动重算（用户手动增删媒体文件后需 backfill 刷新；组织时统计一次的口径足够）

## 12. 文档同步

- CLAUDE.md：scheduler 包布局（+retention.py/deletion_log.py/fsops.py，api/fsops 移除）、配置节（retention 段）、常见陷阱若涉及
- 本 spec 提交后由实现计划细化到任务级
