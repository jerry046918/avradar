# 外挂字幕随影片一并转移 设计

- 日期：2026-12-18
- 状态：已获用户批准
- 关联：`docs/superpowers/specs/2026-10-22-retention-cleanup-design.md`（删除核心 `fsops.delete_record_files` 的由来）

## 1. 目标与约束

**背景**：下载的资源有时带外挂字幕。整理时只转移影片文件，字幕留在原地；媒体中心（Emby / Jellyfin / Kodi）按"与视频同名"识别外挂字幕，于是加载不到。

**目标**：
- 影片文件转移时，与之配套的外挂字幕一并转移到输出目录，并改成与影片新文件名一致（保留语言标记），媒体中心可直接识别
- 默认开启，可关闭
- 硬链接模式下源字幕仍留在输入目录：删除记录（手动删除 / 定期清理）时一并清除，不留孤儿文件

**用户决策记录**：
- 已整理过的旧影片**不补**（三个选项中选了"只管以后新整理的"）：重刮命中"目标已存在"时不补字幕，也不做批量补字幕工具
- 匹配规则按首轮提案执行（用户未提出异议）：同目录、与视频同名或文件名以"视频名."开头、字幕格式

**非目标**：
- 子目录（如 `Subs/`）里的字幕、文件名与视频对不上的字幕
- `move_files: false`（原地刮削）时不做任何事：字幕本来就在视频旁
- 字幕格式转换、语言识别、向 NFO 写字幕流信息（`avradar/nfo.py` 里的 TODO 维持不动）
- 字幕扩展名清单不做配置项
- `/config/folders` 端点不扩展（前端没有调用方）

**反目标（做了即算失败）**：
- 字幕出问题导致影片整理被判失败：此时视频已经转移，标成失败会让记录状态与磁盘不一致
- 覆盖输出目录里已有的文件
- 改变 `movie.files` / `record.files` 的含义：它们必须始终只是影片文件列表

**外部契约（不可破坏）**：
- `scan_history.json` 旧格式必须可加载（新字段带默认值）
- `movie_complete` 进度事件只增字段，不改既有字段（前端 `avradar/webui/js/ws.js` 依赖）
- CLI、定时扫描、WebUI 手动扫描三条路径行为一致
- `data/config.default.yml` 的 `{media_dir}` 令牌恰好出现一次、不加注释
- 依赖方向不变：`utils` 无内部依赖；`datatype → utils/config`；`scheduler` 不依赖 `api`

## 2. 语义规则

| 规则 | 内容 |
|---|---|
| 开关 | `summarizer.path.transfer_subtitles`，默认 `true`；配置文件缺这一项视为开启（环境变量 `AVRADAR_SUMMARIZER__PATH__TRANSFER_SUBTITLES`） |
| 识别 | 对影片文件 V（目录 D、去扩展名的文件名 S）：D 下去扩展名后**不分大小写等于 S**、或**以 "S." 开头**的文件，且扩展名（不分大小写）属于 `.srt .ass .ssa .sub .idx .vtt .smi`。S 之后到扩展名之前的部分叫"标记"（如 `.chs`、`.eng.forced`），原样保留大小写。成对的 VobSub 字幕（`.idx` + `.sub`）靠同一条规则一起命中 |
| 时机 | `Movie.rename_files` 内，逐个影片文件处理：该视频转移成功后**立即**转移它对应的字幕。视频目标已存在（`FileExistsError`）时照旧立即抛出，不触碰任何字幕 |
| 方式 | 与影片相同：`hard_link=true` 用 `os.link`，否则 `shutil.move` |
| 命名 | `save_dir/basename + 分片后缀 + 标记 + 原扩展名`。分片后缀与视频同规则（单文件无，多分片 `-CD{i}`）；每个分片只认与**自己文件名**对应的字幕 |
| 冲突 | 目标已有同名文件：跳过、不覆盖，源字幕留在原位 |
| 失败 | 单个字幕转移出错（`OSError`）：记一条警告，源字幕留在原位，继续处理其余字幕；影片仍判成功 |
| 源目录 | 现有逻辑不变：转移后源目录为空则删除（移动模式下，字幕一并搬走后目录才可能清空） |
| 记录 | 实际转移成功的源字幕路径追加到 `Movie.subtitle_files`，经 `movie_complete` 事件的 `subtitle_files` 字段落到 `ScanResult.subtitle_files`。事件不带这个字段时（目标已存在、失败、没有字幕、开关关闭）不改动记录里已有的值 |
| 删除 | `fsops.delete_record_files` 把 `record.subtitle_files` 与 `record.files` 同等对待：同样的允许目录校验、计入释放字节、参与空父目录回收、实际删除的路径进入删除台账 |

示例：源 `ABC-123.mp4` / `ABC-123.chs.srt` / `ABC-123.eng.ass`，命名模板生成的 basename 为 `ABC-123`，输出目录得到 `ABC-123.mp4`、`ABC-123.chs.srt`、`ABC-123.eng.ass`。

## 3. 实现方式（Approaches）

字幕在哪里被发现，考虑过三种做法：

| 方式 | 做法 | 取舍 |
|---|---|---|
| **A. 转移时现找现搬（采用）** | `rename_files` 搬完一个视频后，列出视频所在目录按规则找字幕跟着搬 | CLI、定时、手动扫描三条路径天然一致；扫描接口和 `Movie` 的序列化都不用动；读的是转移那一刻的磁盘状态 |
| B. 扫描时关联 | `scan_movies` 给每个 `Movie` 挂字幕清单（仿 `movie.files`） | WebUI 手动扫描会把影片列表序列化给前端再提交回来（`avradar/api/tasks.py`），清单要跟着过一遍接口并在 `start_scraping` 里重建；扫描与整理之间字幕变化会失步。改动面大而无收益 |
| C. 整理后独立补扫 | 整批结束后按历史记录回查补字幕 | 需要状态化，且与"旧片不补"的决策相悖 |

转移方式只有一种合理选择（随影片的 `hard_link`），不另列方案。

源字幕如何进入删除流程，考虑过三种做法：
- **采用**：历史记录新增独立字段 `subtitle_files`（源字幕路径）。
- 弃用"塞进 `record.files`"：`files[0]` 被影片库卡片和失败重试当作输入视频路径；`tools/relink_hardlinks.py` 把 `files` 的每一项当视频分片（混入字幕会按 `-CD{i}` 规则链错文件）。
- 弃用"删除时从输出目录反推源字幕名"：输出目录已不存在时就推不出，且把命名规则隐式耦合进删除逻辑。

## 4. 组件改动

```
avradar/
├── config.py                  # PathSummarize.transfer_subtitles: bool = True
├── utils/fs.py                # ★ SUBTITLE_EXTENSIONS + find_subtitle_files()
├── datatype.py                # Movie.subtitle_files；rename_files 改为逐分片循环 + 字幕转移
├── core/progress.py           # CallbackProgress.movie_complete 事件带 subtitle_files
├── scheduler/history.py       # ScanResult / ScanOutcome 加 subtitle_files；classify / record_outcome / update_output_dir
├── scheduler/fsops.py         # delete_record_files 纳入 subtitle_files
├── api/scheduler.py           # ScanResultSnapshot 透传 subtitle_files
├── api/config.py              # 注释模板 path 段加一行
└── webui/js/pages/settings.js # 「目录与命名」组新增复选框
data/config.yml、data/config.default.yml   # path 段加 transfer_subtitles: true
CLAUDE.md                                  # 配置说明加一条
```

### 4.1 `utils/fs.py`

```python
SUBTITLE_EXTENSIONS = frozenset({'.srt', '.ass', '.ssa', '.sub', '.idx', '.vtt', '.smi'})

def find_subtitle_files(video_path: str) -> List[Tuple[str, str]]:
    """返回 [(字幕文件路径, 影片文件名之后的标记)]，标记如 '.chs'，无标记为 ''；按文件名排序"""
```

纯路径逻辑，不依赖配置，不抛自定义异常（目录不可读时 `os.listdir` 的 `OSError` 由调用方按"失败"规则处理）。

### 4.2 `datatype.py`

- `Movie.__init__`：`self.subtitle_files = []`
- `rename_files(use_hardlink)`：把单文件 / 多分片两个分支合并成一个"（影片文件, 分片后缀）"循环；每个视频 `move_file` 成功后，若开关开启则转移它的字幕。`new_paths` 赋值与"源目录为空则删除"的位置不变
- 字幕转移沿用现有的内部函数 `move_file`：它自带"目标存在则抛 `FileExistsError`"与两类日志
- 转移成功的源路径**逐个追加**到 `self.subtitle_files`（不在结束时一次性赋值：多分片中途抛异常时，已转移的部分也要留在记录里）

### 4.3 事件与历史

- `CallbackProgress.movie_complete`：`movie.subtitle_files` 非空时写入事件的 `subtitle_files`
- `ScanOutcome.subtitle_files`、`ScanResult.subtitle_files`：`List[str]`，默认空列表
- `classify_progress_event`：读取事件的 `subtitle_files`
- `record_outcome`：成功时把 `subtitle_files` 传给 `update_output_dir`；后者仅在该参数非空时覆盖记录的值（不额外落盘一次）
- `TqdmProgress`（CLI）不消费该字段，无变更

### 4.4 删除

- `delete_record_files`：源文件清单 = `record.files` + `getattr(record, 'subtitle_files', [])`，统计、删除、空父目录回收都用合并后的清单
- `ScanResultSnapshot.__init__` 增加 `subtitle_files` 参数，`batch_delete_files` 构造快照时透传
- 定期清理直接把 `ScanResult` 传给删除核心，自动生效，无代码变更

### 4.5 设置页

`settings.js` 的「目录与命名」组，在"使用硬链接"下方增加复选框"一并转移外挂字幕"（提示：整理影片时，把与视频同名的字幕文件一并带到输出目录并改成新文件名）。按页面现有模式接入：基线取值（缺键按 `true`）、表单回填、`collect()`、保存 payload 的 `summarizer.path`。YAML 高级编辑区由后端 `model_dump` 自动带出该键，无变更。

## 5. 已知限制

- **极长文件名**：影片 basename 已达 `name_max_length`（255 字节）上限时，加上标记的字幕文件名可能超出文件系统限制，此时按"失败"规则记警告、字幕留在原位。不为此截短：截短后前缀对不上，媒体中心反而认不出
- **后到的字幕**：整理完成后才放进输入目录的字幕不会被带走（记录已是成功，扫描会跳过）。属既有跳过语义
- **版本回退**：`subtitle_files` 写入 `scan_history.json` 后，回退到本版本之前的镜像时，旧版 `ScanHistory._load` 遇到未知字段会把全部记录置空，下次保存即覆盖文件。与以往追加字段（`favorite`、`size_bytes` 等）的风险相同；回退前先备份历史文件
- **`tools/relink_hardlinks.py`**（未提交的在研工具）只按 `files` 重建视频硬链，NAS 迁移场景下输出侧的字幕链接不会重建。本设计不改该工具

## 6. 验证

单元测试（离线，不依赖真实配置文件，`Cfg` 用 monkeypatch 替换）：
- `find_subtitle_files`：同名、带标记、大小写不敏感、忽略非字幕扩展名、忽略 `ABC-1234.srt` 与 `ABC-123-extra.srt` 这类前缀相近的文件
- `rename_files`：硬链接模式（目标名、同 inode、源保留、`subtitle_files`）；移动模式（源目录被清空删除）；多分片按各自文件名对应；目标已存在则跳过不覆盖；单个字幕链接失败只告警且不影响其余字幕；视频目标已存在时抛 `FileExistsError` 且字幕未动；开关关闭时字幕未动
- 事件与历史：`movie_complete` 事件携带 `subtitle_files`；`classify_progress_event` / `record_outcome` 落库；之后收到不带该字段的"目标已存在"事件时已存值不变；不含该字段的旧 JSON 可加载
- 删除：`delete_record_files` 删除源字幕、计入释放字节（同 inode 只计一次）、回收变空的源目录；不带该字段的记录行为不变（现有 `test_fsops_delete.py`）
- `ScanResultSnapshot` 透传 `subtitle_files`
- `PathSummarize` 缺键时默认 `True`

WebUI：本地起服务，在浏览器里验证设置页复选框的回填、保存、脏状态。

回归：`AVRADAR_CONFIG=config.yml uv run pytest unittest/ -m "not online and not exe"`、`node unittest/js/yaml.test.mjs`、CLAUDE.md 列出的两条 flake8 命令。

## 7. 留给实现者

- 测试文件的拆分方式与命名
- 日志文案
- 是否在影片库卡片上展示字幕数量：不在本次范围
