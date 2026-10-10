# AVRadar 项目结构重构设计

- 日期：2026-10-11
- 状态：已获用户批准（方案 B：域分组包结构）
- 前置审查：见本文「架构审查结论」节

## 1. 目标与约束

**目标**：以标准程序设计原则（SRP、依赖方向、DRY、清晰模块边界）重组项目结构与组件划分，不损伤已有功能。

**外部契约（不可破坏）**：
- `pyproject.toml` 入口点：`avradar = "avradar.__main__:entry"`、`server = "avradar.server:entry"`
- Docker：`CMD ["python", "-m", "avradar.server"]`；`data/`、`image/` 保持在与 `avradar/` 包同级（`resource_path` 相对定位依赖包目录的父级）
- `avradar/` 仍为唯一被打包的顶层包（wheel 配置不变）

**用户决策**：
- 不留兼容垫片：旧内部导入路径全部同步更新，仅保住上述外部契约
- 范围：Python 包结构重组 + 仓库根目录清理 + CLAUDE.md 文档同步

**不动的部分**（审查确认结构良好）：`web/` 爬虫插件体系、`cropper/`、`config.py`、`webui/` 前端、`api/` 路由划分、`avid.py`、`datatype.py`、`nfo.py`、`chromium.py`、`task_manager.py`、`progress_tracker.py` 的模块归属。

## 2. 架构审查结论（重构依据）

1. **SRP 违例**：`__main__.py`（927 行）十种职责一个文件；`scheduler.py`（494 行）三职责（线程调度/历史持久化/日志持久化）；`server.py` 藏 ~130 行定时扫描业务逻辑（`scheduled_scan_callback`）。
2. **分层违例**：Web 服务层（server.py、task_manager.py）只能函数内延迟 import CLI 入口模块 `avradar.__main__`；`import avradar.__main__` 产生导入副作用（stdout 重编码、root logger 改写、`print.py` 模块级劫持 builtins.print、pretty_errors 全局配置），WebUI 进程被强加 CLI 终端效果；`func.py`（"通用函数"）依赖 `avradar.web.base` 网络层。
3. **DRY 违例**：`task_manager.py` 与 `server.scheduled_scan_callback` 两份几乎相同的进度事件→历史记录更新逻辑；`server.create_default_config` 内嵌 115 行 YAML 与 `data/config.yml` 双源维护。
4. **模块边界模糊**：`func.py`/`lib.py`/`file.py`/`image.py`/`print.py` 为杂物抽屉命名；星号导入普遍（`__main__.py`、`func.py`）。
5. **仓库根目录混乱**：257MB `avradar-webui.tar` 躺在根目录；`diagnose_*.py` × 2 + `diagnose_config.yml` 调试脚本与正式代码混放。

## 3. 目标结构

```
avradar/
├── __init__.py        # 不变
├── __main__.py        # 薄入口：from avradar.cli import entry（~15 行，保住入口契约）
├── cli.py             # ★ 全部 CLI 交互与导入副作用收容于此
├── scanner.py         # ← file.py 的 scan_movies（扫描编排）
├── config.py          # 不变（import 改指 utils.misc.resource_path）
├── datatype.py        # 不变（import 改指 utils.misc）
├── avid.py            # 不变
├── nfo.py             # 不变
├── chromium.py        # 不变
├── core/              # ★ 刮削域核心：CLI/WebUI/定时三方共用，零展示层依赖，零导入副作用
│   ├── __init__.py    # 包级 API：run_normal_mode(_with_callback)、import_crawlers、ensure_alias_map_loaded
│   ├── registry.py    # ← import_crawlers
│   ├── crawler.py     # ← parallel_crawler
│   ├── summarizer.py  # ← info_summary
│   ├── naming.py      # ← generate_names + file.py 的 replace_illegal_chars/truncate_name/get_remaining_path_len
│   ├── pipeline.py    # ← _scrape_movies 七步管线 + run_normal_mode(_with_callback)
│   ├── progress.py    # ← TqdmProgress + CallbackProgress + 钩子协议文档
│   ├── alias.py       # ← 女优别名表（actressAliasMap/ensure_alias_map_loaded/resolve_alias）
│   ├── artwork.py     # ← download_cover/get_pic_path/process_poster；角标图改惰性加载
│   └── translate.py   # ← web/translate.py（管线步骤，非站点爬虫）
├── utils/
│   ├── __init__.py
│   ├── strings.py     # ← func.py 的 remove_trail_actor_in_title/split_by_punc + lib.py 的 re_escape
│   ├── fs.py          # ← file.py 的 get_fmt_size
│   ├── images.py      # ← image.py 全部（valid_pic/get_pic_size/add_label_to_poster/LabelPostion）
│   └── misc.py        # ← lib.py 其余（resource_path/strftime_to_minutes/detect_special_attr）
├── scheduler/         # ★ 三职责拆包
│   ├── __init__.py    # re-export get_scheduler/ScanHistory/ExecutionLogManager/run_scheduled_scan
│   ├── scheduler.py   # ScanScheduler 线程调度（原样）
│   ├── history.py     # ScanHistory/ScanResult + ★新增 classify_progress_event/record_outcome
│   ├── logs.py        # ExecutionLogManager/TaskExecutionLog
│   └── flow.py        # ← server.py 的 scheduled_scan_callback（业务逻辑归位）
├── task_manager.py    # 原位，改用共享记录器
├── progress_tracker.py# 不变
├── server.py          # 瘦身：app 装配/lifespan/WS/静态服务/entry
├── api/
│   ├── fsops.py       # ★新：从 api/scheduler.py 抽出 6 个文件系统安全助手
│   └── (config/crawlers/tasks/files/scheduler/auth 原位)
├── web/               # 不动（爬虫 + base + exceptions + proxyfree）
├── cropper/           # 不变
└── webui/             # 不变
```

**消亡模块**：`file.py`（职责三分：scanner/core.naming/utils.fs）、`func.py`（二分：cli/utils.strings）、`lib.py`、`image.py`、`print.py`、`prompt.py`（并入 cli.py）。

### 3.1 cli.py 内容清单

从 `__main__.py` 迁入：`entry()`、`review_movie_id`（原 reviewMovieID）、`error_exit`、print 劫持（flex_print/TqdmOut）、stdout 重编码、root logger handler 改写、pretty_errors 配置——后五项从模块级副作用改为 `entry()` 首行调用的 `setup_cli_output()`。

从 `func.py` 迁入：`select_folder`/`get_scan_dir`/`USE_GUI`、`shutdown`、`check_update`/`print_header`/`align_center`/`get_actual_width`/`utc2local`/`CLEAR_LINE`。

从 `prompt.py` 迁入：`prompt()`。

依赖方向：cli → core、scanner、config、web.base（版本检查的网络请求）。

### 3.2 函数改名（PEP 8，同步更新全部引用）

| 旧名 | 新名 |
|---|---|
| `RunNormalMode` | `run_normal_mode` |
| `RunNormalModeWithCallback` | `run_normal_mode_with_callback` |
| `reviewMovieID` | `review_movie_id` |

下游（server/task_manager/测试）统一从 `avradar.core` 包级 API 导入。

### 3.3 星号导入清除

`from avradar.file import *`、`from avradar.func import *`、`from avradar.image import *`、`from avradar.web.base import *`（func.py 内）全部改为显式导入，以 flake8 F 码检查兜底。范围限定为消亡模块相关的星号导入；`web/` 内部爬虫对 base 的星号导入保持不动（遵循「web/ 不动」原则，其导出面小且稳定）。

## 4. 依赖规则（重构后的可执行约束）

```
utils    → （无内部依赖）
config   → utils
datatype → config, utils
avid     → config
web      → config, datatype            # 爬虫插件
core     → config, datatype, utils, web.base/exceptions, nfo, cropper
scanner  → config, datatype, avid, utils
scheduler→ core, scanner, config
task_manager → core, scanner, scheduler, progress_tracker
api      → scheduler, task_manager, web.base, config, utils
server   → api, scheduler, progress_tracker, config, utils   # 禁止 import cli 与 __main__
cli      → core, scanner, config, web.base
__main__ → 仅 cli
```

DAG 已验证无环。核心不变量：**`import avradar.core` 零副作用**——print 劫持等终端效果只在 `cli.entry()` 启动时发生；WebUI 进程不再引入 CLI 副作用（顺带修掉现存缺陷）。

## 5. 关键设计决策

### 5.1 DRY 合并：进度事件 → 历史记录

`scheduler/history.py` 新增两个纯函数，`task_manager` 异步回调与 `scheduler/flow.py` 共同调用：

```python
def classify_progress_event(event: dict) -> ScanOutcome | None
    # 从进度事件提取结果；非 movie_complete 事件返回 None
def record_outcome(history: ScanHistory, outcome: ScanOutcome) -> 'success' | 'failed' | 'exists'
    # 写入历史（含 already_exists 语义、update_output_dir）
```

`already_exists` 视为成功的语义从此单点维护。

### 5.2 server 瘦身

- `scheduled_scan_callback` 整体移至 `scheduler/flow.py`（命名 `run_scheduled_scan`，签名不变）；server 的 lifespan 改为 `scheduler.set_scan_callback(run_scheduled_scan)`
- `create_default_config` 改为模板文件单源：新增 `data/config.default.yml`（内容 = 原内嵌 YAML 的求值结果，`{media_dir}` 为字面占位符），server 读取模板并 `replace('{media_dir}', media_dir)`（`AVRADAR_MEDIA_DIR`/`JAVSP_MEDIA_DIR` env，默认 `/app/media`）。【计划期修正：直接复用 `data/config.yml` 会改变生成默认值——两者在 scheduler 开关/hard_link/webui.host 三处不同，违反零行为变化；以 golden-diff 保证新旧输出逐字节一致】

### 5.3 api/fsops.py

从 `api/scheduler.py` 迁出：`_output_root`、`_delete_allowed_roots`、`_within_any_root`、`_is_safe_to_delete_dir`、`_cleanup_empty_parents`、`_find_output_dir_by_hardlink`、`_find_output_dir_by_template`。【计划期修正：`_output_root` 一并迁入 fsops——它是其余助手的公共依赖，留在 scheduler 路由会造成 fsops↔scheduler 循环导入】路由与测试 import 同步更新。

### 5.4 角标图惰性加载

`SUBTITLE_MARK_FILE`/`UNCENSORED_MARK_FILE` 从模块级 `Image.open` 改为 `process_poster` 内按需加载（`functools.cache`），消除导入时资源占用。

### 5.6 顺手修复的现存缺陷（计划期实证）

- `UseJavDBCover` 从未被导入进 `__main__` 命名空间（已验证 `hasattr=False`），`info_summary` 的 javdb 封面分支一旦触发即 NameError；`core/summarizer.py` 显式导入该枚举即修复。

### 5.5 仓库根目录清理

- `git mv diagnose_all_sites.py diagnose_live_scraping.py diagnose_config.yml tools/`；迁移前核实脚本内无 cwd 相对路径假设
- 根目录 `avradar-webui.tar`（257MB，未跟踪）：与 `dist/` 现有产物比对——同版本即删、异版本移入 `dist/` 加版本后缀；**删除前单独向用户确认**
- 核查并补全 `.gitignore`（media/、skeleton/、dist/、*.tar 等）

## 6. 测试与文档同步

| 测试文件 | 变更 |
|---|---|
| test_progress_events.py | `from avradar.__main__ import CallbackProgress` → `from avradar.core.progress import ...`；patch 目标同步 |
| test_jav321_offline.py | `import avradar.__main__ as main_mod` 相关 patch → core 模块 |
| test_file.py | `from avradar.file import scan_movies` → `from avradar.scanner import scan_movies` |
| test_func.py / test_lib.py | → `utils.strings` / `utils.misc` |
| test_webui_auth.py | `_within_any_root` → `from avradar.api.fsops import` |
| test_scheduler_logs.py | 不改（经 scheduler 包 `__init__` re-export 继续成立，兼作 re-export 验证） |
| 其余（avid/crawler_*/files_image/proxyfree/sanitize_page/js） | 不变 |

CLAUDE.md：架构节重写（新目录树、依赖规则、`avradar.core` 入口说明），命令节不变。

## 7. 验证闸门

每个提交点跑 1-2，最终全量跑 1-4：

1. `uv run flake8 avradar/ --select=F`（星号导入清除后的未定义名兜底）
2. `uv run pytest unittest/ -m "not online and not exe"`（CI 同口径）
3. `node --test unittest/js/`
4. Docker 全链路：`bash tools/release_image.sh`（构建 + 冒烟 + tar 产出）

CLI 不做真实刮削冒烟（避免触碰用户真实媒体库）；管线行为由 test_progress_events 的桩爬虫覆盖。另在闸门 1 附加检查：`python -c "import avradar.core"` 不产生任何终端副作用。

## 8. 风险与缓解

| 风险 | 缓解 |
|---|---|
| 星号导入清除漏名 → 运行时 NameError | flake8 F 码 + 离线测试（test_progress_events 以桩爬虫跑通全管线） |
| 循环导入 | 依赖 DAG 无环；提交按 utils → core → scheduler → server/api → cli 顺序分步 |
| cx_freeze 工作流引用内部模块 | 实现时核查 `.github/workflows/cx_freeze.yml` 与 `setup.py`，仅入口点引用则零影响 |
| resource_path 定位漂移 | avradar/ 仍为顶层包，data/、image/ 位置不动；Docker 构建即验证 |
| confz Cfg 类级 CONFIG_SOURCES 行为 | config.py 不动，无影响 |

## 9. 提交切分（实施计划的骨架）

1. `utils/` 建立 + func/lib/file/image/print 消亡（纯移动 + import 更新）
2. `scanner.py` + `core/` 包（__main__.py 主体迁出）
3. `scheduler/` 拆包 + DRY 记录器 + server/flow 归位
4. `api/fsops.py` + server 瘦身 + create_default_config 单源化
5. `cli.py` + 薄 `__main__.py`（副作用隔离）
6. 测试同步 + flake8 清零
7. 根目录清理 + CLAUDE.md 同步
8. 全量闸门验证
