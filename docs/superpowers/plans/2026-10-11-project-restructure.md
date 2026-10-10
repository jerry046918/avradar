# AVRadar 项目结构重构实施计划

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** 按 spec 将 AVRadar 重组为域分组包结构（core/utils/scheduler/cli），消除巨石模块、分层违例与 DRY 重复，外部契约（入口点、Docker、webui）零变化。

**Architecture:** 纯结构重构 + 三处行为保持不变的小改（DRY 记录器、config 模板文件化、CLI 副作用隔离）。8 个任务按依赖顺序提交，每任务过 flake8-F + 离线 pytest 闸门，最后跑 Docker 全链路。

**Tech Stack:** Python 3.10+ / pydantic+confz / FastAPI / pytest / flake8 / uv / Docker

**Spec:** `docs/superpowers/specs/2026-10-11-project-restructure-design.md`（含两处计划期修正，见 Global Constraints 末尾，需同步回 spec）

## Global Constraints

- 外部契约不可破坏：`pyproject.toml` 的 `avradar = "avradar.__main__:entry"`、`server = "avradar.server:entry"`；Docker `CMD ["python", "-m", "avradar.server"]`；`data/`、`image/` 保持在 `avradar/` 包同级
- 不留兼容垫片：旧路径（`avradar.file`、`avradar.func`、`avradar.lib`、`avradar.image`、`avradar.print`、`avradar.prompt`、`avradar.__main__` 内部函数）全部消亡，库内引用同步更新
- 函数改名：`RunNormalMode→run_normal_mode`、`RunNormalModeWithCallback→run_normal_mode_with_callback`、`reviewMovieID→review_movie_id`
- `web/` 内部（含爬虫对 base 的星号导入）不动；`web/translate.py` 除外（移至 `core/translate.py`）
- 每任务提交前必须过：`uv run flake8 avradar/ --select=F`（零输出）+ `uv run pytest unittest/ -m "not online and not exe"`（全绿）
- CLI 禁止真实刮削冒烟（用户真实媒体库在 `D:\app\config\config.yml` 指向的路径，不可触碰）
- **敏感内容纪律（每个任务、每个 subagent 都适用）**：不得在对话/报告/commit 信息里引用真实站点域名或 URL（用模块名如 `jav321` 代替）；不得粘贴 `data/genre_*.csv`、刮取页面、NFO 样例或日文标题原文；只引用文件路径与字段名
- 绝不 `git add -A`（用户可能有未提交改动）；每任务只 add 明确列出的文件
- **计划期发现的 spec 修正**（需回写 spec 后开工）：
  1. `_output_root` 改为随其余 5 个助手一起迁入 `api/fsops.py`（否则 fsops→scheduler→fsops 循环依赖）
  2. `create_default_config` 单源化机制改为：新增 `data/config.default.yml`（内容 = 今日生成物原样 + `{media_dir}` 占位符），server 读文件并 `replace('{media_dir}', media_dir)`——直接用 `data/config.yml` 会改变生成默认值（scheduler 开关/hard_link/host 三处不同），违反零行为变化
  3. 顺手修复现存潜伏 bug：`UseJavDBCover` 从未导入进 `__main__`（已实证 `hasattr=False`），javdb 封面分支触发即 NameError；`core/summarizer.py` 显式导入即修复

## Review Focus

1. **javdb 封面分支 NameError**（spec 隐含但无测试）：`info_summary` 的 `UseJavDBCover` 分支此前必崩。钉子：Task 3 后 flake8 F821 对 `core/summarizer.py` 零告警 + 显式 import 存在。
2. **cid+dvdid 双通道自动纠正**（`parallel_crawler` 尾部 data_src 改写）：离线无测试，搬运时最易失手。钉子：Task 3 Step 2 逐行 diff 审查该函数与原版；既有桩爬虫测试保持全绿。
3. **create_default_config 输出漂移**：钉子：Task 5 golden-diff（重构前后生成物逐字节一致，仅允许 media_dir 前缀不同）。
4. **WebUI 进程被强加 CLI 副作用**（print 劫持）：钉子：Task 8 断言 `import avradar.core, avradar.server` 后 `builtins.print is print`。
5. **already_exists 视为成功**的语义在 DRY 合并中漂移：钉子：Task 4 TDD 三例（success / already_exists / failed）先红后绿。

---

### Task 1: utils/ 包（lib.py、image.py 消亡）

**Files:**
- Create: `avradar/utils/__init__.py`、`avradar/utils/misc.py`、`avradar/utils/strings.py`、`avradar/utils/images.py`、`avradar/utils/fs.py`
- Delete: `avradar/lib.py`、`avradar/image.py`
- Modify: `avradar/config.py:10`、`avradar/datatype.py:10`、`avradar/file.py:14`、`avradar/func.py`、`avradar/api/config.py:11`、`avradar/api/scheduler.py:14`、`avradar/server.py:20`、`avradar/web/fc2.py:8`
- Test: `unittest/test_lib.py:5`、`unittest/test_func.py:6`

**Interfaces:**
- Consumes: 现有 `lib.py`/`image.py`/`func.py`/`file.py` 中的函数体（原样搬运）
- Produces:
  - `avradar.utils.misc`: `re_escape(s: str) -> str`、`resource_path(path: str) -> str`、`strftime_to_minutes(s: str) -> int`、`detect_special_attr(filepath: str, avid: str = None) -> str`
  - `avradar.utils.strings`: `re_escape`、`remove_trail_actor_in_title(title: str, actors: list) -> str`、`split_by_punc(s: str) -> list`（含模块级 `_punc`/`_punc_pattern`）
  - `avradar.utils.images`: `valid_pic(pic_path)`、`get_pic_size(pic_path)`、`add_label_to_poster(poster, mark_pic_file, pos)`、`LabelPostion`
  - `avradar.utils.fs`: `get_fmt_size(file_or_size) -> str`

- [ ] **Step 1: 创建 utils 包**

`avradar/utils/__init__.py`：
```python
"""通用工具函数包：strings（字符串处理）/ fs（文件系统格式化）/ images（图片）/ misc（杂项纯函数）"""
```

`avradar/utils/misc.py` —— `avradar/lib.py` 全文搬运（4 个函数 + 模块 docstring），仅改文件头 docstring 为 `"""不依赖任何自定义类型的杂项纯函数"""`，删除文件尾 `if __name__ == "__main__"` 块。

`avradar/utils/strings.py` 头部：
```python
"""字符串处理工具"""
import re
import logging

logger = logging.getLogger(__name__)
```
迁入：`lib.py` 的 `re_escape`（含 `_special_chars_map`）、`func.py` 的 `remove_trail_actor_in_title`（原样，内部改用本模块 `re_escape`）、`func.py` 的 `split_by_punc`（含 `_punc` 元组与 `_punc_pattern`）。

`avradar/utils/images.py` = `avradar/image.py` 全文原样（含 `__all__`）。

`avradar/utils/fs.py`：
```python
"""文件系统相关的格式化工具"""
import os


def get_fmt_size(file_or_size) -> str:
    # 函数体从 avradar/file.py 原样搬运（含 1023.995 注释）
```

- [ ] **Step 2: 更新全部引用点并删除旧模块**

逐文件替换 import：
- `avradar/config.py:10`: `from avradar.lib import resource_path` → `from avradar.utils.misc import resource_path`
- `avradar/datatype.py:10`: `from avradar.lib import resource_path, detect_special_attr` → `from avradar.utils.misc import resource_path, detect_special_attr`
- `avradar/file.py:14`: `from avradar.lib import re_escape` → `from avradar.utils.strings import re_escape`
- `avradar/func.py`: 删除 `remove_trail_actor_in_title`、`split_by_punc` 及 `_punc`/`_punc_pattern`；删除 `from avradar.lib import re_escape, resource_path`，改为 `from avradar.utils.misc import resource_path`；把 `from avradar.web.base import *` 改为 `from avradar.web.base import request_get`；`__all__` 缩为 `['select_folder', 'get_scan_dir', 'shutdown', 'CLEAR_LINE', 'check_update']`；删除不再使用的 `import re`（若 flake8 报 F401 则按报逐个清）
- `avradar/__main__.py`: 因 func 的 `__all__` 缩了两个名字，补 `from avradar.utils.strings import remove_trail_actor_in_title, split_by_punc`；`from avradar.image import *` → `from avradar.utils.images import valid_pic, get_pic_size, add_label_to_poster, LabelPostion`
- `avradar/api/config.py:11`、`avradar/api/scheduler.py:14`、`avradar/server.py:20`: `from avradar.lib import resource_path` → `from avradar.utils.misc import resource_path`
- `avradar/web/fc2.py:8`: `from avradar.lib import strftime_to_minutes` → `from avradar.utils.misc import strftime_to_minutes`
- `unittest/test_lib.py:5`: `from avradar.lib import *` → `from avradar.utils.misc import *`（断言不动）
- `unittest/test_func.py:6`: `from avradar.func import *` → `from avradar.utils.strings import remove_trail_actor_in_title`（仅此函数被测；断言不动）

然后 `git rm avradar/lib.py avradar/image.py`。

- [ ] **Step 3: 验证无残留引用**

Run: `grep -rn "avradar\.lib\|avradar\.image\|from avradar import lib" avradar/ unittest/ tools/ diagnose_*.py`
Expected: 零输出

- [ ] **Step 4: 闸门**

Run: `uv run flake8 avradar/ --select=F && uv run pytest unittest/ -m "not online and not exe"`
Expected: flake8 零输出；pytest 全绿

- [ ] **Step 5: Commit**

```bash
git add avradar/utils/ avradar/config.py avradar/datatype.py avradar/file.py avradar/func.py avradar/__main__.py avradar/api/config.py avradar/api/scheduler.py avradar/server.py avradar/web/fc2.py unittest/test_lib.py unittest/test_func.py
git rm avradar/lib.py avradar/image.py
git commit -m "refactor: introduce utils package, dissolve lib/image modules"
```

---

### Task 2: scanner.py + core/naming.py（file.py 消亡）

**Files:**
- Create: `avradar/scanner.py`、`avradar/core/__init__.py`、`avradar/core/naming.py`
- Delete: `avradar/file.py`
- Modify: `avradar/__main__.py`、`avradar/task_manager.py:9`、`avradar/server.py:31`
- Test: `unittest/test_file.py:10`

**Interfaces:**
- Consumes: `file.py` 的函数体；`utils.strings.re_escape`
- Produces:
  - `avradar.scanner.scan_movies(root: str) -> List[Movie]`（含模块级 `failed_items`）
  - `avradar.core.naming`: `replace_illegal_chars(name)`、`get_remaining_path_len(path)`、`truncate_name(name: str) -> str`（三者签名与行为不变，均读 `Cfg`）

- [ ] **Step 1: 创建 scanner.py 与 core.naming**

`avradar/scanner.py`：`file.py` 中 `scan_movies` + 模块级 `failed_items` 原样迁入。头部：
```python
"""扫描文件夹，识别影片番号并组织为 Movie 列表"""
import os
import re
import itertools
import logging
from typing import List

from avradar.avid import get_id, get_cid, guess_av_type
from avradar.utils.strings import re_escape
from avradar.config import Cfg
from avradar.datatype import Movie

logger = logging.getLogger(__name__)
failed_items = []
```
（原 `from avradar.avid import *` 星号导入改显式——`avid.py` 实际被用到的名字就这三个，以 flake8 F821 为准补漏）

`avradar/core/__init__.py`（本任务暂为占位，Task 3 充实）：
```python
"""刮削域核心：CLI 与 WebUI 共用的管线，零展示层依赖、零导入副作用"""
```

`avradar/core/naming.py`：`file.py` 中 `replace_illegal_chars`（含 `_PARDIR_REPLACE`）、`get_remaining_path_len`、`truncate_name` 原样迁入。头部：
```python
"""按命名模板生成合法且不过长的文件名/路径"""
import os
import re
import logging
from sys import platform

from avradar.config import Cfg

logger = logging.getLogger(__name__)
```

- [ ] **Step 2: 更新引用点，删除 file.py**

- `avradar/__main__.py`: 删除 `from avradar.file import *`，改 `from avradar.scanner import scan_movies`、`from avradar.core.naming import replace_illegal_chars, truncate_name, get_remaining_path_len`；`failed_items` 若被引用则同步（检查：`entry()` 里 `recognized + recognize_fail`，`recognize_fail=[]` 为局部变量，不涉及）
- `avradar/task_manager.py:9`: `from avradar.file import scan_movies` → `from avradar.scanner import scan_movies`
- `avradar/server.py:31`（函数内）: `from avradar.file import scan_movies` → `from avradar.scanner import scan_movies`
- `unittest/test_file.py:10`: → `from avradar.scanner import scan_movies`（断言不动）
- `git rm avradar/file.py`
- Run: `grep -rn "avradar\.file\|from avradar import file" avradar/ unittest/ tools/ diagnose_*.py` → 零输出

- [ ] **Step 3: 闸门**

Run: `uv run flake8 avradar/ --select=F && uv run pytest unittest/ -m "not online and not exe"`
Expected: 全绿

- [ ] **Step 4: Commit**

```bash
git add avradar/scanner.py avradar/core/ avradar/__main__.py avradar/task_manager.py avradar/server.py unittest/test_file.py
git rm avradar/file.py
git commit -m "refactor: split file.py into scanner + core.naming"
```

---

### Task 3: core/ 主体（__main__.py 域逻辑全部迁出 + 改名）

**Files:**
- Create: `avradar/core/registry.py`、`crawler.py`、`summarizer.py`、`pipeline.py`、`progress.py`、`alias.py`、`artwork.py`、`translate.py`
- Modify: `avradar/__main__.py`（瘦身为 CLI 壳 + entry）、`avradar/server.py:110,170`、`avradar/task_manager.py:101`
- Test: `unittest/test_progress_events.py`、`unittest/test_jav321_offline.py:82-92`

**Interfaces:**
- Consumes: `__main__.py` 现有函数体（原样）；`utils.strings`、`core.naming`、`scanner`
- Produces（`avradar/core/__init__.py` 统一 re-export）:
  - `run_normal_mode(all_movies) -> list`、`run_normal_mode_with_callback(all_movies, progress_callback=None, stop_flag=None) -> list`
  - `import_crawlers()`、`ensure_alias_map_loaded()`、`parallel_crawler(movie, tqdm_bar=None, crawler_hook=None)`
  - 模块内部：`info_summary(movie, all_info) -> bool`、`generate_names(movie)`、`_scrape_movies(all_movies, hook, stop_flag=None)`、`TqdmProgress`、`CallbackProgress`、`resolve_alias(name)`、`download_cover(covers, fanart_path, big_covers=[])`、`process_poster(movie)`、`translate_movie_info(info)`

- [ ] **Step 1: 迁移 translate（git mv 保留历史）**

```bash
git mv avradar/web/translate.py avradar/core/translate.py
```
文件内容零修改（其 `from avradar.web.base import read_proxy` 保留，core→web.base 属允许方向）。引用点：`avradar/__main__.py:48` `from avradar.web.translate import translate_movie_info` → `from avradar.core.translate import translate_movie_info`（Task 内 pipeline 将改从包内导入）。

- [ ] **Step 2: 创建 core 各模块（全部函数体从 __main__.py 原样搬运）**

`avradar/core/alias.py` ← `actressAliasMap`、`_alias_lock`、`_alias_map_loaded`、`ensure_alias_map_loaded`、`resolve_alias`。头部：`import json, threading, logging` + `from avradar.config import Cfg` + `from avradar.utils.misc import resource_path`。

`avradar/core/progress.py` ← `TqdmProgress`、`CallbackProgress`。头部：`import asyncio, queue, threading, logging` + `from tqdm import tqdm`。

`avradar/core/registry.py` ← `import_crawlers`。头部：`import logging` + `from avradar.config import Cfg`。

`avradar/core/crawler.py` ← `parallel_crawler`（**逐行对照原版搬运，重点自查 cid+dvdid 双通道纠正段——Review Focus #2**）。头部：
```python
"""多线程并发抓取各站点数据"""
import sys
import threading
import logging
from typing import List

import requests
from tqdm import tqdm

from avradar.config import Cfg
from avradar.datatype import Movie, MovieInfo
from avradar.web.exceptions import (MovieNotFoundError, MovieDuplicateError,
                                    SiteBlocked, SitePermissionError, CredentialError)
```

`avradar/core/summarizer.py` ← `info_summary`。头部在 crawler.py 基础上去掉 `sys/threading/requests/tqdm`，加：
```python
from avradar.config import Cfg, UseJavDBCover   # 修复潜伏 NameError（Review Focus #1）
from avradar.utils.strings import remove_trail_actor_in_title
from avradar.core.alias import resolve_alias
```

`avradar/core/artwork.py` ← `download_cover`、`get_pic_path`、`process_poster`（含内部函数 `should_use_ai_crop_match`）。角标图改惰性加载：
```python
from functools import cache

@cache
def _subtitle_mark():
    return Image.open(os.path.abspath(resource_path('image/sub_mark.png')))

@cache
def _uncensored_mark():
    return Image.open(os.path.abspath(resource_path('image/unc_mark.png')))
```
`process_poster` 内 `SUBTITLE_MARK_FILE`→`_subtitle_mark()`、`UNCENSORED_MARK_FILE`→`_uncensored_mark()`。头部：`import os, re, time, logging` + `from PIL import Image` + `from avradar.config import Cfg` + `from avradar.cropper import get_cropper` + `from avradar.utils.images import add_label_to_poster, LabelPostion, valid_pic, get_pic_size` + `from avradar.utils.fs import get_fmt_size` + `from avradar.web.base import download`。

`avradar/core/naming.py` += `generate_names`（从 `__main__.py:311-432` 原样迁入，含内部 `legalize_path`/`legalize_info`；导入 `from avradar.datatype import Movie` 供类型注解，`from avradar.utils.strings import split_by_punc`）。

`avradar/core/pipeline.py` ← `_scrape_movies` + 新写两个入口（改名生效处）：
```python
import os
import time
import logging

from pydantic_extra_types.pendulum_dt import Duration

from avradar.core.progress import TqdmProgress, CallbackProgress
from avradar.core.alias import ensure_alias_map_loaded
from avradar.core.crawler import parallel_crawler
from avradar.core.summarizer import info_summary
from avradar.core.naming import generate_names
from avradar.core.artwork import download_cover, process_poster
from avradar.core.translate import translate_movie_info
from avradar.nfo import write_nfo
from avradar.web.base import download
from avradar.config import Cfg
from avradar.utils.images import valid_pic, get_pic_size
from avradar.utils.fs import get_fmt_size


def run_normal_mode(all_movies):
    """普通整理模式(CLI)。单部影片失败会记录并继续处理下一部"""
    return _scrape_movies(all_movies, TqdmProgress())


def run_normal_mode_with_callback(all_movies, progress_callback=None, stop_flag=None):
    """支持进度回调的整理模式，用于WebUI与定时任务"""
    return _scrape_movies(all_movies, CallbackProgress(progress_callback), stop_flag=stop_flag)
```
`_scrape_movies` 体原样（步骤 1-8 与日志行为零变化）。

`avradar/core/__init__.py` 充实为：
```python
"""刮削域核心：CLI 与 WebUI 共用的管线，零展示层依赖、零导入副作用"""
from avradar.core.registry import import_crawlers
from avradar.core.alias import ensure_alias_map_loaded
from avradar.core.crawler import parallel_crawler
from avradar.core.pipeline import run_normal_mode, run_normal_mode_with_callback

__all__ = ['import_crawlers', 'ensure_alias_map_loaded', 'parallel_crawler',
           'run_normal_mode', 'run_normal_mode_with_callback']
```

- [ ] **Step 3: 瘦身 __main__.py 并更新消费方**

`__main__.py` 保留且仅保留：模块级副作用块（`sys.stdout.reconfigure`、`from avradar.print import TqdmOut` 及 logger 改写、`pretty_errors.configure`——Task 6 才移走）、`reviewMovieID`（暂留，签名不变）、`error_exit`、`entry()`。import 区改为：
```python
from avradar.print import TqdmOut
from avradar.config import Cfg
from avradar.core import run_normal_mode, import_crawlers, ensure_alias_map_loaded
from avradar.scanner import scan_movies
from avradar.func import get_scan_dir, check_update
from avradar.prompt import prompt
```
`entry()` 内 `RunNormalMode(...)` → `run_normal_mode(...)`；`reviewMovieID` 内 prompt 用法不变。

消费方：
- `avradar/server.py:110`: `from avradar.__main__ import RunNormalModeWithCallback` → `from avradar.core import run_normal_mode_with_callback`，调用处同步改名
- `avradar/server.py:170`: `from avradar.__main__ import import_crawlers, ensure_alias_map_loaded` → `from avradar.core import import_crawlers, ensure_alias_map_loaded`
- `avradar/task_manager.py:101`: 同 server.py:110

- [ ] **Step 4: 同步测试**

`unittest/test_progress_events.py`：
- 第 31/52/93 行: `from avradar.__main__ import CallbackProgress` → `from avradar.core.progress import CallbackProgress`
- `test_parallel_crawler_emits_per_crawler_events`（第 61-88 行）：`import avradar.__main__ as M` → `import avradar.core.crawler as C`；`M.SitePermissionError` → 顶部 `from avradar.web.exceptions import SitePermissionError`；`monkeypatch.setattr(M, 'Cfg', ...)` → `setattr(C, 'Cfg', ...)`；`M.parallel_crawler(...)` → `C.parallel_crawler(...)`
- `test_scrape_movies_end_batch_called_when_hook_raises`（第 103-134 行）：`import avradar.__main__ as M` → `import avradar.core.pipeline as P`；三处 `setattr(M, ...)` 改 `setattr(P, ...)`（patch 目标是 pipeline 模块命名空间内的绑定）；`M._scrape_movies(...)` → `P._scrape_movies(...)`

`unittest/test_jav321_offline.py:82-92`：`import avradar.__main__ as main_mod` → `import avradar.core.alias as alias_mod`；`main_mod.actressAliasMap` → `alias_mod.actressAliasMap`（两处）；`main_mod.resolve_alias` → `alias_mod.resolve_alias`（两处）；**断言字面量原样保留，不得改写**。

- [ ] **Step 5: 闸门 + 副作用断言**

Run: `uv run flake8 avradar/ --select=F && uv run pytest unittest/ -m "not online and not exe"`
Expected: 全绿
Run: `uv run python -c "import avradar.core, builtins; assert builtins.print is print; print('no side effects')"`
Expected: 输出 `no side effects`（此刻 core 已零副作用；server 尚未，Task 8 再验）

- [ ] **Step 6: Commit**

```bash
git add avradar/core/ avradar/__main__.py avradar/server.py avradar/task_manager.py unittest/test_progress_events.py unittest/test_jav321_offline.py
git commit -m "refactor: move scraping pipeline from __main__ into avradar.core"
```

---

### Task 4: scheduler/ 拆包 + DRY 记录器 + flow 归位

**Files:**
- Create: `avradar/scheduler/__init__.py`、`scheduler.py`、`history.py`、`logs.py`、`flow.py`
- Delete: `avradar/scheduler.py`（单文件变包）
- Modify: `avradar/server.py`（删 `scheduled_scan_callback`，lifespan 改挂 `run_scheduled_scan`）、`avradar/task_manager.py`（回调改用共享记录器）
- Test: `unittest/test_history_recorder.py`（新建）、`unittest/test_scheduler_logs.py`（不改，验证 re-export）

**Interfaces:**
- Consumes: `scheduler.py` 现有三类；`avradar.core.run_normal_mode_with_callback`；`avradar.scanner.scan_movies`
- Produces:
  - `avradar.scheduler.get_scheduler() -> ScanScheduler`（路径不变，经包 `__init__` re-export）
  - `avradar.scheduler.history`: `ScanHistory`、`ScanResult`、`classify_progress_event(event: dict) -> ScanOutcome | None`、`record_outcome(history: ScanHistory, outcome: ScanOutcome) -> str`（返回 `'success'|'failed'|'exists'`）、`@dataclass ScanOutcome(dvdid: str, success: bool, already_exists: bool = False, save_dir: str = '', error: str = '')`
  - `avradar.scheduler.logs`: `ExecutionLogManager`、`TaskExecutionLog`
  - `avradar.scheduler.flow.run_scheduled_scan(include_failed: bool = True, failed_records: list = None) -> dict`

- [ ] **Step 1: 写失败测试（TDD——这是本计划唯一的新逻辑）**

`unittest/test_history_recorder.py`：
```python
import sys
from pathlib import Path
sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from avradar.scheduler.history import ScanHistory, ScanOutcome, classify_progress_event, record_outcome


def _history(tmp_path):
    return ScanHistory(history_file=str(tmp_path / 'history.json'))


def test_classify_ignores_non_complete_events():
    assert classify_progress_event({'type': 'movie_start', 'dvdid': 'X-1'}) is None
    assert classify_progress_event({'type': 'step', 'step': '翻译影片信息'}) is None


def test_classify_success_and_exists_and_failed():
    ok = classify_progress_event({'type': 'movie_complete', 'dvdid': 'X-1', 'success': True, 'save_dir': '/o/X-1'})
    assert ok == ScanOutcome(dvdid='X-1', success=True, save_dir='/o/X-1')
    ex = classify_progress_event({'type': 'movie_complete', 'dvdid': 'X-2', 'success': True, 'already_exists': True})
    assert ex.already_exists is True
    bad = classify_progress_event({'type': 'movie_complete', 'dvdid': 'X-3', 'success': False, 'error': 'ValueError: x'})
    assert bad.success is False and bad.error == 'ValueError: x'


def test_record_outcome_semantics(tmp_path):
    h = _history(tmp_path)
    h.add_pending('X-1', None, ['/a.mp4']); h.add_pending('X-2', None, ['/b.mp4']); h.add_pending('X-3', None, ['/c.mp4'])
    assert record_outcome(h, ScanOutcome(dvdid='X-1', success=True, save_dir='/o/X-1')) == 'success'
    assert record_outcome(h, ScanOutcome(dvdid='X-2', success=True, already_exists=True, save_dir='/o/X-2')) == 'exists'
    assert record_outcome(h, ScanOutcome(dvdid='X-3', success=False, error='boom')) == 'failed'
    assert h.records['X-1'].status == 'success' and h.records['X-1'].output_dir == '/o/X-1'
    assert h.records['X-2'].status == 'success'
    assert h.records['X-3'].status == 'failed' and 'boom' in h.records['X-3'].error_message
```
Run: `uv run pytest unittest/test_history_recorder.py -v`
Expected: FAIL（ModuleNotFoundError: avradar.scheduler.history）

- [ ] **Step 2: 拆包**

`git mv avradar/scheduler.py avradar/scheduler/scheduler.py`（保留历史），然后：
- `scheduler/scheduler.py`：删除 `ScanResult`/`ScanHistory`/`TaskExecutionLog`/`ExecutionLogManager` 四个类定义（迁出），import 区去掉 csv/json 相关；保留 `ScanScheduler` + `get_scheduler`。其对 history/logs 的引用改 `from avradar.scheduler.history import ScanHistory`、`from avradar.scheduler.logs import ExecutionLogManager`
- `scheduler/history.py`：`ScanResult` + `ScanHistory` 原样迁入，追加新代码：
```python
@dataclass
class ScanOutcome:
    """从进度事件提取的单部影片整理结果"""
    dvdid: str
    success: bool
    already_exists: bool = False
    save_dir: str = ''
    error: str = ''


def classify_progress_event(event: dict) -> ScanOutcome | None:
    """非 movie_complete 事件返回 None；已存在视为 success+already_exists"""
    if event.get('type') != 'movie_complete':
        return None
    dvdid = event.get('dvdid')
    if not dvdid:
        return None
    return ScanOutcome(
        dvdid=dvdid,
        success=event.get('success', True),
        already_exists=bool(event.get('already_exists')),
        save_dir=event.get('save_dir', '') or '',
        error=event.get('error', '') or '',
    )


def record_outcome(history: ScanHistory, outcome: ScanOutcome) -> str:
    """写入历史记录；already_exists 视为成功。返回 'success'|'failed'|'exists'"""
    if not outcome.success:
        history.mark_failed(outcome.dvdid, outcome.error)
        return 'failed'
    history.mark_success(outcome.dvdid)
    if outcome.save_dir:
        history.update_output_dir(outcome.dvdid, outcome.save_dir)
    return 'exists' if outcome.already_exists else 'success'
```
（头部补 `from dataclasses import dataclass`；dataclass 需要 Python 3.10 兼容写法——`ScanOutcome | None` 返回注解在 3.10 下作为运行时注解可用）
- `scheduler/logs.py`：`TaskExecutionLog` + `ExecutionLogManager` 原样迁入（含各自 import）
- `scheduler/flow.py`：`server.py:28-159` 的 `scheduled_scan_callback` 整体迁入并更名 `run_scheduled_scan`（docstring 改为「定时/手动触发的扫描刮削用例」）；其内 `history_callback` 的三分支逻辑改用 `classify_progress_event` + `record_outcome`：
```python
from avradar.scheduler.history import classify_progress_event, record_outcome

def history_callback(data):
    nonlocal success_count, failed_count, file_exists_count
    outcome = classify_progress_event(data)
    if outcome is None:
        return
    result = record_outcome(scheduler.history, outcome)
    if result == 'failed':
        failed_count += 1
    elif result == 'exists':
        file_exists_count += 1
        logger.info(f"影片 {outcome.dvdid} 目标文件已存在，标记为成功")
    else:
        success_count += 1
```
其余（配置重载/扫描/过滤/add_pending/返回 dict 结构）逐行原样。头部：`import os, logging` + `from avradar.config import Cfg` + `from avradar.scanner import scan_movies` + `from avradar.scheduler.scheduler import get_scheduler` + `from avradar.core import run_normal_mode_with_callback, ensure_alias_map_loaded`。**注意**：原函数体内 `os.chdir(input_dir)` 与 `finally: os.chdir(original_dir)` 原样保留
- `scheduler/__init__.py`：
```python
"""定时扫描：线程调度 + 扫描历史 + 执行日志 + 扫描用例"""
from avradar.scheduler.scheduler import ScanScheduler, get_scheduler
from avradar.scheduler.history import ScanHistory, ScanResult
from avradar.scheduler.logs import ExecutionLogManager, TaskExecutionLog
from avradar.scheduler.flow import run_scheduled_scan
```

- [ ] **Step 3: 更新 server 与 task_manager**

`avradar/server.py`：
- 删除整个 `scheduled_scan_callback` 函数（28-159 行）
- lifespan 内 `scheduler.set_scan_callback(scheduled_scan_callback)` → 顶部 `from avradar.scheduler import get_scheduler, run_scheduled_scan`，调用处 `scheduler.set_scan_callback(run_scheduled_scan)`
- 删除 `from avradar.scheduler import get_scheduler`（若与上一行合并）与函数内重复的 `from avradar.file import scan_movies`（Task 2 已改为 scanner，此处随函数删除一并消失）

`avradar/task_manager.py` `progress_callback` 内 movie_complete 分支（148-164 行）改用共享记录器：
```python
from avradar.scheduler.history import classify_progress_event, record_outcome
# （放在文件顶部 import 区，替换原 get_scheduler 的此处用途——get_scheduler 仍被 add_pending 段使用，保留）

elif progress_data["type"] == "movie_complete":
    await self.tracker.broadcast_movie_complete(progress_data.get("success", True))
    outcome = classify_progress_event(progress_data)
    if outcome is None:
        return
    scheduler = get_scheduler()
    result = record_outcome(scheduler.history, outcome)
    if result == 'failed':
        logger.warning(f"影片 {outcome.dvdid} 刮削失败: {outcome.error}")
    else:
        logger.info(f"影片 {outcome.dvdid} 刮削成功，已记录")
```
（注意：广播先于记录，保持原代码「先 mark 后 broadcast」的可观察顺序差异不影响正确性——两者无共享状态；若求稳可保持原顺序：先记录后广播。**采用原顺序：先 record_outcome 再 broadcast**，与今日行为逐位一致）

- [ ] **Step 4: 闸门（含 re-export 验证）**

Run: `uv run flake8 avradar/ --select=F && uv run pytest unittest/ -m "not online and not exe"`
Expected: 全绿；`test_scheduler_logs.py` 未改动而通过 = 包 `__init__` re-export 生效

- [ ] **Step 5: Commit**

```bash
git add avradar/scheduler/ avradar/server.py avradar/task_manager.py unittest/test_history_recorder.py
git commit -m "refactor: split scheduler package, dedupe history recording"
```

---

### Task 5: api/fsops.py + server 模板单源化

**Files:**
- Create: `avradar/api/fsops.py`、`data/config.default.yml`
- Modify: `avradar/api/scheduler.py`、`avradar/server.py`（create_default_config 重写）
- Test: `unittest/test_webui_auth.py:126`

**Interfaces:**
- Consumes: `api/scheduler.py:91-173` 六个助手 + `_find_output_dir_by_hardlink/_by_template`（440-479 行）；`data/config.yml` 不动
- Produces: `avradar.api.fsops`: `_output_root`、`_delete_allowed_roots`、`_within_any_root(path: str, roots: list) -> bool`、`_is_safe_to_delete_dir(path: str) -> bool`、`_cleanup_empty_parents(deleted_path: str)`、`_find_output_dir_by_hardlink(source_files: List[str], output_root: str) -> str`、`_find_output_dir_by_template(num: str, pattern: str) -> str`

- [ ] **Step 1: 生成 golden 文件（重构前基准）**

```bash
mkdir -p /tmp/avradar-golden
AVRADAR_MEDIA_DIR=/tmp/golden-media uv run python -c "
from avradar.server import create_default_config
create_default_config('/tmp/avradar-golden/config-before.yml')
print('golden written')
"
```
Expected: `golden written`（此步在改动前执行）

- [ ] **Step 2: 抽出 fsops**

`avradar/api/fsops.py`：迁入上列 7 个函数（`_output_root` 一并迁入，消除循环依赖）。头部：
```python
"""文件删除与输出目录定位的安全助手（API 层共享）"""
import os
import re
import pathlib
from typing import List

from avradar.config import Cfg
```
`avradar/api/scheduler.py`：删除这些定义，顶部加 `from avradar.api.fsops import (_output_root, _delete_allowed_roots, _within_any_root, _is_safe_to_delete_dir, _cleanup_empty_parents, _find_output_dir_by_hardlink, _find_output_dir_by_template)`；路由体内引用名不变。
`unittest/test_webui_auth.py:126`: `from avradar.api.scheduler import _within_any_root` → `from avradar.api.fsops import _within_any_root`。

- [ ] **Step 3: config.default.yml + create_default_config 重写**

`data/config.default.yml`：内容 = `server.py:359-474` f-string 的求值结果（`{{`→`{`、`}}`→`}`），其中 `{media_dir}` 保持为字面占位符 token（f-string 插值处）。**不加任何新注释行**——golden-diff 要求与旧输出逐字节一致。

`avradar/server.py` 的 `create_default_config` 改为：
```python
def create_default_config(config_path: str):
    """创建默认配置文件（模板：data/config.default.yml，{media_dir} 占位符替换）"""
    media_dir = os.environ.get('AVRADAR_MEDIA_DIR') or os.environ.get('JAVSP_MEDIA_DIR', '/app/media')
    template_file = resource_path('data/config.default.yml')
    with open(template_file, 'r', encoding='utf-8') as f:
        template = f.read()
    config_dir = os.path.dirname(config_path)
    if config_dir:
        os.makedirs(config_dir, exist_ok=True)
    with open(config_path, 'w', encoding='utf-8') as f:
        f.write(template.replace('{media_dir}', media_dir))
    logger.info(f"已创建默认配置文件: {config_path}")
```
（保留原函数的 makedirs 异常日志行为可省——原实现里 makedirs 失败仅记录后 re-raise，新实现让异常自然传播，日志格式不变）

- [ ] **Step 4: golden-diff 验证（Review Focus #3）**

```bash
AVRADAR_MEDIA_DIR=/tmp/golden-media uv run python -c "
from avradar.server import create_default_config
create_default_config('/tmp/avradar-golden/config-after.yml')
" && diff /tmp/avradar-golden/config-before.yml /tmp/avradar-golden/config-after.yml && echo IDENTICAL
```
Expected: `IDENTICAL`（若 diff 显示差异，回退修正模板直至逐字节一致——零容忍）

- [ ] **Step 5: 闸门 + Commit**

Run: `uv run flake8 avradar/ --select=F && uv run pytest unittest/ -m "not online and not exe"`
Expected: 全绿
```bash
git add avradar/api/fsops.py avradar/api/scheduler.py avradar/server.py data/config.default.yml unittest/test_webui_auth.py
git commit -m "refactor: extract api.fsops, single-source default config template"
```

---

### Task 6: cli.py + 薄 __main__.py（func/print/prompt 消亡）

**Files:**
- Create: `avradar/cli.py`
- Delete: `avradar/func.py`、`avradar/print.py`、`avradar/prompt.py`
- Modify: `avradar/__main__.py`（~15 行薄壳）
- Test: 现有套件（无测试直接 import func/print/prompt——Task 1 已验证 func 引用仅剩 `__main__`）

**Interfaces:**
- Consumes: `__main__.py` 现存 entry/reviewMovieID/error_exit/副作用块；`func.py`/`print.py`/`prompt.py` 全部内容
- Produces: `avradar.cli.entry()`（`__main__.py` 与 pyproject 入口共用）；`review_movie_id(all_movies, root)`；模块内私有 `setup_cli_output()`

- [ ] **Step 1: 创建 cli.py**

```python
"""AVRadar CLI 交互层：终端副作用（print 劫持/tqdm/pretty_errors）、用户交互与程序入口"""
import inspect
import logging
import os
import platform
import shutil
import sys
import time
from datetime import datetime
from pathlib import Path

import colorama
import pretty_errors
from colorama import Fore, Style
from packaging import version

from avradar.config import Cfg
from avradar.core import run_normal_mode, import_crawlers, ensure_alias_map_loaded
from avradar.scanner import scan_movies
from avradar.web.base import request_get

logger = logging.getLogger('cli')
```
迁入内容（全部原样，仅列来源）：
- `print.py` 全文（`flex_print`、`TqdmOut`、内置 print 替换）
- `__main__.py`: `setup_cli_output()`（新函数，收容模块级副作用：`sys.stdout.reconfigure(encoding='utf-8')`、`pretty_errors.configure(display_link=True)`、root logger 的 StreamHandler.stream=TqdmOut 改写）、`reviewMovieID`→更名 `review_movie_id`、`error_exit`、`entry()`（内部首行调 `setup_cli_output()`；`RunNormalMode`→`run_normal_mode`）
- `func.py`: `USE_GUI`/`select_folder`/`get_scan_dir`/`CLEAR_LINE`/`shutdown`/`utc2local`/`get_actual_width`/`align_center`/`check_update`（含内部 `print_header`）
- `prompt.py`: `prompt`

- [ ] **Step 2: 薄壳 __main__.py**

```python
"""AVRadar CLI 入口（pyproject 契约：avradar.__main__:entry）"""
from avradar.cli import entry

if __name__ == "__main__":
    entry()
```
`git rm avradar/func.py avradar/print.py avradar/prompt.py`。
残留检查：`grep -rn "avradar\.func\|avradar\.print\|avradar\.prompt\|from avradar import func" avradar/ unittest/ tools/ diagnose_*.py` → 零输出（`tools/check_genre.py` 若引用需同步——预查：其 import 仅 `avradar.web.base`/`avradar.config`，无涉及）

- [ ] **Step 3: 闸门 + 副作用断言**

Run: `uv run flake8 avradar/ --select=F && uv run pytest unittest/ -m "not online and not exe"`
Expected: 全绿
Run: `uv run python -c "import avradar.core, avradar.server, builtins; assert builtins.print is print; print('clean')"`
Expected: `clean`

- [ ] **Step 4: Commit**

```bash
git add avradar/cli.py avradar/__main__.py
git rm avradar/func.py avradar/print.py avradar/prompt.py
git commit -m "refactor: confine CLI side effects to avradar.cli, thin __main__"
```

---

### Task 7: 根目录清理 + 文档同步

**Files:**
- Move: `diagnose_all_sites.py`、`diagnose_live_scraping.py`、`diagnose_config.yml` → `tools/`
- Modify: `CLAUDE.md`、`docs/superpowers/specs/2026-10-11-project-restructure-design.md`（回写三处计划期修正）
- Delete: 根目录 `avradar-webui.tar`（257MB，gitignored；**删除前须用户确认**——Step 2）

**Interfaces:**
- Consumes: 无代码接口；diagnose 脚本自身以 `__file__` 定位 config（三件套同移即安全）

- [ ] **Step 1: 迁移 diagnose 三件套**

```bash
git mv diagnose_all_sites.py diagnose_live_scraping.py diagnose_config.yml tools/
```
验证：`grep -n "diagnose_config" tools/diagnose_live_scraping.py` 确认 `AVRADAR_CONFIG` 仍以 `os.path.dirname(os.path.abspath(__file__))` 定位（脚本相对路径，随目录自洽）。`uv run python tools/diagnose_live_scraping.py --help 2>&1 | head -3` 不执行（会真实刮削）；仅静态核查。

- [ ] **Step 2: 根目录 tar 处置（需用户确认）**

事实：根目录 `avradar-webui.tar`（2026-04-21 产物）≠ `dist/avradar-webui-20261010-1740-3abd8f0-dirty.tar`（最新管线产物）。向用户确认后删除旧 tar；用户若要留档则移入 `dist/avradar-webui-20260421.tar`。
`.gitignore` 核查（预期零修改）：`*.tar`、`/dist/`、`media/`、`skeleton/`、`config.yml` 均已覆盖——在 commit message 里注明「verified, no changes needed」。

- [ ] **Step 3: 回写 spec 修正 + 重写 CLAUDE.md 架构节**

spec 的 5.2/5.3 节按 Global Constraints 里的三条计划期修正改写。
CLAUDE.md：`## Architecture` 节替换为新目录树与依赖规则（utils→config→datatype→web / core / scanner；scheduler→core；server→api/scheduler；cli→core；__main__→cli），「Entry Points」改为 `avradar/cli.py: entry()`（`__main__.py` 为薄壳）、「Core Processing Pipeline」指向 `avradar/core/pipeline.py`、「Key Processing Flow」不变、`Common Pitfalls` 不变、`Build & Test Commands` 不变。搜索 CLAUDE.md 中 `avradar/__main__.py`/`avradar/file.py`/`avradar/func.py` 旧路径全部更新。

- [ ] **Step 4: 闸门 + Commit**

Run: `uv run pytest unittest/ -m "not online and not exe"`
Expected: 全绿
```bash
git add tools/ CLAUDE.md docs/superpowers/specs/2026-10-11-project-restructure-design.md
git commit -m "chore: move diagnose tools, sync docs to new package layout"
```

---

### Task 8: 全量验证闸门

**Files:** 无代码改动（仅验证与可能的回修）

- [ ] **Step 1: 静态与单测全量**

```bash
uv run flake8 avradar/ --select=F
uv run pytest unittest/ -m "not online and not exe"
node unittest/js/yaml.test.mjs
```
Expected: 三项全绿（node 命令与 CI 完全一致——不是 `node --test`）

- [ ] **Step 1.5: cx_Freeze 打包面核查（spec §8 风险项）**

核查 `setup.py`：其 `includes` 仅动态扫描 `avradar/web/*.py`（运行时 `__import__` 的爬虫）；`web/translate.py` 移出后，`core/translate.py` 经 `__main__ → cli → core/__init__ → pipeline` 静态导入链被 cx_Freeze 自动收录，无需改 `setup.py`。验证方式：`grep -n "includes\|avradar" setup.py` 人工确认扫描范围仍只针对 `avradar/web`；不改代码，在最终 commit message 注明「setup.py verified, no change needed」。若发现其他动态 import（`grep -rn "__import__\|importlib" avradar/ | grep -v __pycache__`），逐个确认其目标模块在静态链上。

- [ ] **Step 2: 零副作用终验（Review Focus #4）**

```bash
uv run python - <<'EOF'
import builtins
import avradar.core, avradar.server, avradar.task_manager, avradar.scheduler
assert builtins.print is print, "print 被劫持"
import avradar.__main__
assert builtins.print is print, "import __main__ 也不得劫持（副作用在 entry() 内）"
print("all clean")
EOF
```
Expected: `all clean`

- [ ] **Step 3: Docker 全链路**

```bash
bash tools/release_image.sh
```
Expected: 构建 + 冒烟五连（health/HTML/token-auth/version）+ `dist/avradar-webui-<ver>.tar` + `.sha256` 产出。失败即回修（冒烟失败最可能是 import 断裂——`python -m avradar.server` 启动路径被 gate 1 覆盖，此处兜底资源定位）。

- [ ] **Step 4: 入口冒烟**

```bash
uv run avradar --help 2>&1 | head -2 || true   # entry 不解析 --help，预期打印配置错误或选目录提示——只要不是 ImportError/ModuleNotFoundError 即通过
uv run python -c "from avradar import __main__; print('entrypoint ok:', callable(__main__.entry))"
```
Expected: 第二条输出 `entrypoint ok: True`；第一条无 ModuleNotFoundError

- [ ] **Step 5: 收尾提交（如有回修）**

```bash
git status   # 确认工作区干净（dist/ 与 *.tar 已 gitignore）
```
Expected: clean（除 dist/ 新产物外）
