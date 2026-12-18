# 外挂字幕随影片一并转移 Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** 影片文件转移时把配套的外挂字幕一并带到输出目录并改成新文件名（默认开启）；硬链接模式下留在输入目录的源字幕随记录删除而清除。

**Architecture:** 字幕在 `Movie.rename_files` 转移每个视频之后即时发现并转移（识别规则是 `utils/fs.py` 里的纯函数）；转移成功的源字幕路径经 `movie_complete` 事件落到 `ScanHistory` 记录的新字段 `subtitle_files`，由共享删除核心 `fsops.delete_record_files` 与 `record.files` 同等处理；设置页加一个复选框。

**Tech Stack:** Python（pytest `tmp_path` 真文件 + `TestClient`）、confz/pydantic 配置、dataclass 持久化 JSON、零构建 ES modules 前端。

**Spec:** `docs/superpowers/specs/2026-12-18-subtitle-transfer-design.md`（语义与决策以 spec 为准，本计划只管怎么落地）

## Global Constraints

- pytest 一律前缀 `AVRADAR_CONFIG=config.yml`（本机 `/app/config` 解析为 `D:\app\config` 会加载用户真实配置）；离线全量为 `AVRADAR_CONFIG=config.yml uv run pytest unittest/ -m "not online and not exe"`，动手前基线 155 passed / 13 deselected
- 新测试不依赖真实配置文件：被测模块里的 `Cfg` 用 `monkeypatch.setattr(<module>, 'Cfg', lambda: cfg)` 替换
- 代码兼容 Python 3.10（CI 版本）
- `uv run flake8 avradar/core avradar/utils avradar/scheduler avradar/cli.py --select=F` 零告警；`uv run flake8 avradar/ --select=F821` 全仓零
- `avradar/utils` 不得 import `avradar.config`；`avradar/scheduler` 不得 import `avradar.api`
- `data/config.default.yml`：**不加任何注释**，`{media_dir}` 令牌保持恰好出现一次
- `movie.files` / `record.files` 始终只是影片文件列表，字幕路径只进 `subtitle_files`
- git add 只加任务清单里点名的文件，**绝不 `git add -A`**：工作区有用户未提交的在研文件（`tools/relink_hardlinks.py`、`tools/reset_history_for_rescrape.py`、`tools/restore_ingest_dates.py`、对应的 `unittest/test_*.py`、`.codegraph/`），不得暂存、修改或删除
- 只做本地提交，不 push；commit message 用 `type(scope): 英文摘要`，尾部加：`Co-Authored-By: Claude Code <noreply@anthropic.com>`
- 敏感内容纪律（对每个子代理同样适用，派发时原样抄进提示）：Never quote real site domains/URLs in conversation, review reports, or subagent prompts. Use module names (`avradar/web/jav321.py`, "jav321") instead of URLs. Never paste raw content from `data/genre_*.csv`, scraped pages, NFO samples, or fixture-like JSON (Japanese titles, actress names, genre tags). Cite file paths and field names only. Review code with `git diff -- avradar/` (plus `unittest/` if needed), never a bare repo-root `git diff`.
- 测试与日志里的文件名一律用 `ABC-123` 这类中性示例

## Review Focus

1. **混合大小写的扩展名与标记（`ABC-123.CHS.SRT`）**：要能匹配，标记原样保留 → `test_find_is_case_insensitive_and_keeps_tag_case`（Task 1）
2. **只是前缀相近、没有点边界的邻居文件（`ABC-1234.srt`、`ABC-123-extra.srt`）**：绝不能被带走 → `test_find_ignores_unrelated_files`（Task 1）
3. **移动模式下查找字幕时视频已不在原目录**：仍按原文件名在原目录里找 → `test_find_works_after_video_is_gone`（Task 1）
4. **用点分隔的分片（`ABC-123.1.mp4`）**：分片字符紧挨着点，各分片只认自己的字幕 → `test_multipart_parts_match_their_own_subtitles`（Task 2）
5. **删除时源字幕已不存在或不在允许目录内**：不能抛异常，也不能越界删除 → `test_missing_or_foreign_subtitle_sources_are_tolerated`（Task 4）

---

### Task 0: 提交设计与计划文档

**Files:**
- Create: `docs/superpowers/specs/2026-12-18-subtitle-transfer-design.md`（已写好）
- Create: `docs/superpowers/plans/2026-12-18-subtitle-transfer.md`（本文件）

- [ ] **Step 1: 提交两份文档**

```bash
git add docs/superpowers/specs/2026-12-18-subtitle-transfer-design.md docs/superpowers/plans/2026-12-18-subtitle-transfer.md
git commit -m "docs: subtitle transfer design spec and implementation plan"
```

---

### Task 1: 字幕识别 `find_subtitle_files()`

**Files:**
- Modify: `avradar/utils/fs.py`（文件末尾追加）
- Test: `unittest/test_subtitle_transfer.py`（新建）

**Interfaces:**
- Produces: `avradar.utils.fs.SUBTITLE_EXTENSIONS: frozenset[str]` = `{'.srt', '.ass', '.ssa', '.sub', '.idx', '.vtt', '.smi'}`；`find_subtitle_files(video_path: str) -> List[Tuple[str, str]]`

- [ ] **Step 1: 写失败测试**

新建 `unittest/test_subtitle_transfer.py`：

```python
"""外挂字幕随影片转移的离线测试（find_subtitle_files / Movie.rename_files / 配置模板）"""
import os
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from avradar.utils.fs import SUBTITLE_EXTENSIONS, find_subtitle_files


def _touch(path, data=b'x'):
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_bytes(data)
    return str(path)


def test_find_matches_same_name_and_tagged(tmp_path):
    _touch(tmp_path / 'ABC-123.mp4')
    _touch(tmp_path / 'ABC-123.srt')
    _touch(tmp_path / 'ABC-123.chs.srt')
    _touch(tmp_path / 'ABC-123.eng.forced.ass')
    assert find_subtitle_files(str(tmp_path / 'ABC-123.mp4')) == [
        (str(tmp_path / 'ABC-123.chs.srt'), '.chs'),
        (str(tmp_path / 'ABC-123.eng.forced.ass'), '.eng.forced'),
        (str(tmp_path / 'ABC-123.srt'), ''),
    ]


def test_find_is_case_insensitive_and_keeps_tag_case(tmp_path):
    _touch(tmp_path / 'abc-123.mp4')
    _touch(tmp_path / 'ABC-123.CHS.SRT')
    _touch(tmp_path / 'Abc-123.Vtt')
    assert find_subtitle_files(str(tmp_path / 'abc-123.mp4')) == [
        (str(tmp_path / 'ABC-123.CHS.SRT'), '.CHS'),
        (str(tmp_path / 'Abc-123.Vtt'), ''),
    ]


def test_find_ignores_unrelated_files(tmp_path):
    _touch(tmp_path / 'ABC-123.mp4')
    _touch(tmp_path / 'ABC-123.txt')          # 非字幕格式
    _touch(tmp_path / 'ABC-1234.srt')         # 前缀相近的另一个文件名
    _touch(tmp_path / 'ABC-123-extra.srt')    # 连字符接续，不是 "视频名." 开头
    assert find_subtitle_files(str(tmp_path / 'ABC-123.mp4')) == []


def test_find_only_looks_in_video_folder(tmp_path):
    _touch(tmp_path / 'Subs' / 'ABC-123.chs.srt')
    _touch(tmp_path / 'ABC-123.mp4')
    assert find_subtitle_files(str(tmp_path / 'ABC-123.mp4')) == []


def test_find_recognizes_all_listed_extensions(tmp_path):
    video = _touch(tmp_path / 'ABC-123.mp4')
    for ext in sorted(SUBTITLE_EXTENSIONS):
        _touch(tmp_path / f'ABC-123{ext}')
    assert {os.path.splitext(p)[1] for p, _ in find_subtitle_files(video)} == set(SUBTITLE_EXTENSIONS)


def test_find_works_after_video_is_gone(tmp_path):
    """移动模式下视频已不在原目录：仍按原文件名在原目录里找"""
    sub = _touch(tmp_path / 'ABC-123.chs.srt')
    assert find_subtitle_files(str(tmp_path / 'ABC-123.mp4')) == [(sub, '.chs')]
```

- [ ] **Step 2: 跑测试确认失败**

Run: `AVRADAR_CONFIG=config.yml uv run pytest unittest/test_subtitle_transfer.py -v`
Expected: 收集阶段即报 `ImportError: cannot import name 'find_subtitle_files'`

- [ ] **Step 3: 在 `avradar/utils/fs.py` 实现**

签名：`SUBTITLE_EXTENSIONS = frozenset({'.srt', '.ass', '.ssa', '.sub', '.idx', '.vtt', '.smi'})`、`def find_subtitle_files(video_path: str) -> List[Tuple[str, str]]`（`from typing import List, Tuple`）。

规则取自 spec 第 2 节"识别"：对 `video_path` 所在目录逐项取 `os.path.splitext`；扩展名小写后不在集合内的跳过；去扩展名的小写形式等于视频主干小写 → 标记 `''`；以"视频主干小写 + `.`"开头 → 标记为原名在视频主干长度之后的部分；返回按文件名排序的 `(路径, 标记)` 列表。

- [ ] **Step 4: 跑测试确认通过**

Run: `AVRADAR_CONFIG=config.yml uv run pytest unittest/test_subtitle_transfer.py -v`
Expected: 6 passed

- [ ] **Step 5: 提交**

```bash
git add avradar/utils/fs.py unittest/test_subtitle_transfer.py
git commit -m "feat(utils): find_subtitle_files to match sidecar subtitles"
```

---

### Task 2: 开关 + `rename_files` 转移字幕

**Files:**
- Modify: `avradar/config.py:144-151`（`PathSummarize`）
- Modify: `avradar/datatype.py:103-186`（`Movie`）
- Test: `unittest/test_subtitle_transfer.py`（追加）

**Interfaces:**
- Consumes: Task 1 的 `find_subtitle_files(video_path: str) -> List[Tuple[str, str]]`
- Produces: `avradar.config.PathSummarize.transfer_subtitles: bool = True`；`Movie.subtitle_files: list[str]`（构造时 `[]`，`rename_files` 逐个追加已转移的源字幕路径；开关关闭、目标已存在、转移失败时不追加）。`rename_files(use_hardlink: bool = False) -> None` 签名与 `FileExistsError` 语义不变

- [ ] **Step 1: 写失败测试**

`unittest/test_subtitle_transfer.py` 顶部补导入（放在 `from pathlib import Path` 之后、`avradar` 导入之前）：

```python
import logging
from types import SimpleNamespace

import pytest
from avradar import datatype
from avradar.datatype import Movie
```

文件末尾追加：

```python
def _cfg(monkeypatch, transfer=True):
    """替换 datatype 命名空间里的 Cfg：只提供 rename_files 用到的 path 配置"""
    cfg = SimpleNamespace(summarizer=SimpleNamespace(
        path=SimpleNamespace(transfer_subtitles=transfer)))
    monkeypatch.setattr(datatype, 'Cfg', lambda: cfg)


def _movie(tmp_path, videos):
    """videos: [(源文件名, 内容)]；返回 (movie, 源目录 Path, 输出目录 Path)"""
    src = tmp_path / 'in'
    for name, data in videos:
        _touch(src / name, data)
    out = tmp_path / 'out' / 'X'
    out.mkdir(parents=True)
    movie = Movie('ABC-123')
    movie.files = [str(src / name) for name, _ in videos]
    movie.save_dir = str(out)
    movie.basename = 'ABC-123'
    return movie, src, out


def test_transfer_subtitles_defaults_to_true():
    """配置文件缺这一项时视为开启"""
    from avradar.config import PathSummarize
    path = PathSummarize(output_folder_pattern='output/{num}', basename_pattern='{num}',
                         length_maximum=200, length_by_byte=False, hard_link=False)
    assert path.transfer_subtitles is True


def test_hardlink_mode_links_subtitles_under_new_names(tmp_path, monkeypatch):
    _cfg(monkeypatch)
    movie, src, out = _movie(tmp_path, [
        ('ABC-123.mp4', b'v'), ('ABC-123.chs.srt', b's'), ('ABC-123.ass', b'a')])
    movie.rename_files(use_hardlink=True)
    assert sorted(os.listdir(out)) == ['ABC-123.ass', 'ABC-123.chs.srt', 'ABC-123.mp4']
    assert os.path.samefile(src / 'ABC-123.chs.srt', out / 'ABC-123.chs.srt')
    assert os.path.samefile(src / 'ABC-123.ass', out / 'ABC-123.ass')
    assert movie.subtitle_files == [str(src / 'ABC-123.ass'), str(src / 'ABC-123.chs.srt')]
    assert movie.new_paths == [str(out / 'ABC-123.mp4')]


def test_move_mode_moves_subtitles_and_removes_empty_source_dir(tmp_path, monkeypatch):
    _cfg(monkeypatch)
    movie, src, out = _movie(tmp_path, [('ABC-123.mp4', b'v'), ('ABC-123.chs.srt', b's')])
    movie.rename_files()
    assert (out / 'ABC-123.chs.srt').read_bytes() == b's'
    assert not src.exists()
    assert movie.subtitle_files == [str(src / 'ABC-123.chs.srt')]


@pytest.mark.parametrize('slices', [('CD1', 'CD2'), ('1', '2')])
def test_multipart_parts_match_their_own_subtitles(tmp_path, monkeypatch, slices):
    _cfg(monkeypatch)
    a, b = slices
    sep = '-' if a.startswith('CD') else '.'
    movie, src, out = _movie(tmp_path, [
        (f'ABC-123{sep}{a}.mp4', b'1'), (f'ABC-123{sep}{b}.mp4', b'2'),
        (f'ABC-123{sep}{a}.chs.srt', b's1'), (f'ABC-123{sep}{b}.srt', b's2')])
    movie.rename_files(use_hardlink=True)
    assert sorted(os.listdir(out)) == [
        'ABC-123-CD1.chs.srt', 'ABC-123-CD1.mp4', 'ABC-123-CD2.mp4', 'ABC-123-CD2.srt']
    assert (out / 'ABC-123-CD1.chs.srt').read_bytes() == b's1'
    assert (out / 'ABC-123-CD2.srt').read_bytes() == b's2'


def test_existing_subtitle_target_is_kept(tmp_path, monkeypatch):
    _cfg(monkeypatch)
    movie, src, out = _movie(tmp_path, [('ABC-123.mp4', b'v'), ('ABC-123.chs.srt', b'new')])
    _touch(out / 'ABC-123.chs.srt', b'old')
    movie.rename_files(use_hardlink=True)
    assert (out / 'ABC-123.chs.srt').read_bytes() == b'old'
    assert (src / 'ABC-123.chs.srt').read_bytes() == b'new'      # 源字幕留在原位
    assert movie.subtitle_files == []


def test_subtitle_failure_is_only_a_warning(tmp_path, monkeypatch, caplog):
    _cfg(monkeypatch)
    movie, src, out = _movie(tmp_path, [
        ('ABC-123.mp4', b'v'), ('ABC-123.ass', b'a'), ('ABC-123.chs.srt', b's')])
    real_link = os.link

    def flaky_link(src_path, dst_path):
        if src_path.endswith('.srt'):
            raise OSError(18, 'Invalid cross-device link')
        real_link(src_path, dst_path)

    monkeypatch.setattr(os, 'link', flaky_link)
    with caplog.at_level(logging.WARNING, logger='avradar.datatype'):
        movie.rename_files(use_hardlink=True)
    assert (out / 'ABC-123.mp4').exists()                         # 影片照常成功
    assert (src / 'ABC-123.chs.srt').read_bytes() == b's'        # 失败的字幕留在原位
    assert (out / 'ABC-123.ass').exists()                         # 其余字幕照常转移
    assert movie.subtitle_files == [str(src / 'ABC-123.ass')]
    assert any(r.levelno == logging.WARNING and 'ABC-123.chs.srt' in r.getMessage()
               for r in caplog.records)


def test_existing_video_target_leaves_subtitles_untouched(tmp_path, monkeypatch):
    _cfg(monkeypatch)
    movie, src, out = _movie(tmp_path, [('ABC-123.mp4', b'v'), ('ABC-123.chs.srt', b's')])
    _touch(out / 'ABC-123.mp4', b'old')
    with pytest.raises(FileExistsError):
        movie.rename_files(use_hardlink=True)
    assert (src / 'ABC-123.chs.srt').exists()
    assert not (out / 'ABC-123.chs.srt').exists()
    assert movie.subtitle_files == []


def test_switch_off_leaves_subtitles_alone(tmp_path, monkeypatch):
    _cfg(monkeypatch, transfer=False)
    movie, src, out = _movie(tmp_path, [('ABC-123.mp4', b'v'), ('ABC-123.chs.srt', b's')])
    movie.rename_files()
    assert (src / 'ABC-123.chs.srt').exists() and src.is_dir()
    assert os.listdir(out) == ['ABC-123.mp4']
    assert movie.subtitle_files == []
```

- [ ] **Step 2: 跑测试确认失败**

Run: `AVRADAR_CONFIG=config.yml uv run pytest unittest/test_subtitle_transfer.py -v`
Expected: 8 failed / 7 passed（`test_switch_off_leaves_subtitles_alone` 在实现前即通过，它是回归守卫；Task 1 的 6 个继续通过）

- [ ] **Step 3: 加配置项**

`avradar/config.py` 的 `PathSummarize`，在 `name_max_length` 之后加：

```python
    transfer_subtitles: bool = True  # 整理影片时一并转移配套的外挂字幕
```

- [ ] **Step 4: 在 `avradar/datatype.py` 实现转移**

- `from avradar.utils.fs import find_subtitle_files`
- `Movie.__init__`：在 `new_paths` 之后加 `self.subtitle_files = []`（注释：随影片转移的外挂字幕源路径）
- `rename_files` 的视频移动部分改成下面的循环（`move_file` 内部函数、`self.new_paths` 赋值、末尾"源目录为空则删除"都保持原样）：

```python
        transfer_subtitles = Cfg().summarizer.path.transfer_subtitles
        if len(self.files) == 1:
            parts = [(self.files[0], '')]
        else:
            parts = [(fullpath, f'-CD{i}') for i, fullpath in enumerate(self.files, start=1)]
        new_paths = []
        dir = os.path.dirname(self.files[0])
        for fullpath, part_suffix in parts:
            ext = os.path.splitext(fullpath)[1]
            newpath = os.path.join(self.save_dir, self.basename + part_suffix + ext)
            move_file(fullpath, newpath)
            new_paths.append(newpath)
            if transfer_subtitles:
                self._transfer_subtitles(fullpath, part_suffix, move_file)
```

- 新增 `def _transfer_subtitles(self, video_path: str, part_suffix: str, move_file) -> None`：对 `find_subtitle_files(video_path)` 的每一项，目标为 `os.path.join(self.save_dir, self.basename + part_suffix + tag + 原扩展名)`；调用 `move_file(src, dst)`，`FileExistsError` 记 info 日志后跳过，其余 `OSError` 记 warning 日志（文案含源路径）后跳过，成功则 `self.subtitle_files.append(src)`

- [ ] **Step 5: 跑测试确认通过**

Run: `AVRADAR_CONFIG=config.yml uv run pytest unittest/test_subtitle_transfer.py -v`
Expected: 15 passed

- [ ] **Step 6: 提交**

```bash
git add avradar/config.py avradar/datatype.py unittest/test_subtitle_transfer.py
git commit -m "feat(datatype,config): transfer sidecar subtitles with the movie file"
```

---

### Task 3: 事件与历史记录

**Files:**
- Modify: `avradar/core/progress.py:122-134`（`CallbackProgress.movie_complete`）
- Modify: `avradar/scheduler/history.py`（第 8 行导入、`ScanResult`、`update_output_dir`、`ScanOutcome`、`classify_progress_event`、`record_outcome`）
- Test: `unittest/test_progress_events.py`、`unittest/test_history_recorder.py`（各追加）

**Interfaces:**
- Consumes: Task 2 的 `Movie.subtitle_files: list[str]`
- Produces: `movie_complete` 事件可选字段 `subtitle_files: list[str]`；`ScanOutcome.subtitle_files: List[str]`；`ScanResult.subtitle_files: List[str]`（默认 `[]`）；`ScanHistory.update_output_dir(key: str, output_dir: str, basename: str = None, subtitle_files: List[str] = None)`

- [ ] **Step 1: 写失败测试**

`unittest/test_progress_events.py` 末尾追加：

```python
def test_callback_progress_complete_carries_subtitle_files():
    """随影片转移的外挂字幕源路径进入 movie_complete 事件；没有字幕时不带该字段"""
    from avradar.core.progress import CallbackProgress
    from avradar.datatype import Movie
    got = []
    cp = CallbackProgress(lambda data: got.append(data))
    with_subs = Movie('X-1')
    with_subs.subtitle_files = ['/in/X-1.chs.srt']
    cp.movie_complete(with_subs, 'X-1', success=True, save_dir='/o/X-1')
    cp.movie_complete(Movie('X-2'), 'X-2', success=True, save_dir='/o/X-2')
    cp.close()
    assert got[0]['subtitle_files'] == ['/in/X-1.chs.srt']
    assert 'subtitle_files' not in got[1]
```

`unittest/test_history_recorder.py` 末尾追加：

```python
def test_classify_reads_subtitle_files():
    out = classify_progress_event({'type': 'movie_complete', 'dvdid': 'X-1', 'success': True,
                                   'save_dir': '/o/X-1', 'subtitle_files': ['/in/X-1.chs.srt']})
    assert out.subtitle_files == ['/in/X-1.chs.srt']


def test_record_outcome_persists_subtitle_files(tmp_path):
    """字幕源路径随成功结果落库；之后收到不带该字段的事件（目标已存在/失败）时已存值不变"""
    import json
    h = _history(tmp_path)
    h.add_pending('X-1', None, ['/in/X-1.mp4'])
    record_outcome(h, ScanOutcome(dvdid='X-1', success=True, save_dir='/o/X-1',
                                  subtitle_files=['/in/X-1.chs.srt']))
    assert h.records['X-1'].subtitle_files == ['/in/X-1.chs.srt']
    saved = json.loads((tmp_path / 'history.json').read_text(encoding='utf-8'))
    assert saved['X-1']['subtitle_files'] == ['/in/X-1.chs.srt']
    record_outcome(h, ScanOutcome(dvdid='X-1', success=True, save_dir='/o/X-1', already_exists=True))
    assert h.records['X-1'].subtitle_files == ['/in/X-1.chs.srt']


def test_history_without_subtitle_field_still_loads(tmp_path):
    """旧格式历史（无 subtitle_files 键）可加载，值为空列表"""
    import json
    f = tmp_path / 'legacy.json'
    f.write_text(json.dumps({'X-1': {'dvdid': 'X-1', 'cid': None, 'files': ['/a.mp4'],
                                     'status': 'success', 'last_attempt': '2026-01-01T00:00:00'}}),
                 encoding='utf-8')
    assert ScanHistory(history_file=str(f)).records['X-1'].subtitle_files == []
```

- [ ] **Step 2: 跑测试确认失败**

Run: `AVRADAR_CONFIG=config.yml uv run pytest unittest/test_progress_events.py unittest/test_history_recorder.py -v`
Expected: 新增 4 个全部失败（`KeyError: 'subtitle_files'` / `TypeError: unexpected keyword argument 'subtitle_files'` / `AttributeError`）

- [ ] **Step 3: 实现**

- `avradar/core/progress.py` `CallbackProgress.movie_complete`：在 `basename` 之后，`getattr(movie, 'subtitle_files', None)` 非空时 `data["subtitle_files"] = list(movie.subtitle_files)`
- `avradar/scheduler/history.py`：
  - `from dataclasses import dataclass, asdict, field`
  - `ScanResult` 末尾加 `subtitle_files: List[str] = field(default_factory=list)`（注释：随影片转移的外挂字幕源路径，硬链接模式下仍在原位）
  - `update_output_dir(self, key: str, output_dir: str, basename: str = None, subtitle_files: List[str] = None)`：`subtitle_files` 非空时覆盖记录的值，其余逻辑不变，不额外落盘
  - `ScanOutcome` 末尾加 `subtitle_files: List[str] = field(default_factory=list)`
  - `classify_progress_event`：`subtitle_files=list(event.get('subtitle_files') or [])`
  - `record_outcome`：成功分支调用改为 `history.update_output_dir(outcome.dvdid, outcome.save_dir, outcome.basename or None, outcome.subtitle_files or None)`

- [ ] **Step 4: 跑测试确认通过**

Run: `AVRADAR_CONFIG=config.yml uv run pytest unittest/test_progress_events.py unittest/test_history_recorder.py -v`
Expected: 全部通过（原 12 + 新 4 = 16 passed）

- [ ] **Step 5: 提交**

```bash
git add avradar/core/progress.py avradar/scheduler/history.py unittest/test_progress_events.py unittest/test_history_recorder.py
git commit -m "feat(history,progress): record transferred subtitle sources on success"
```

---

### Task 4: 删除记录时清除源字幕

**Files:**
- Modify: `avradar/scheduler/fsops.py:192-243`（`delete_record_files`）
- Modify: `avradar/api/scheduler.py:117-124`（`ScanResultSnapshot`）、`avradar/api/scheduler.py:331-337`（构造快照处）
- Test: `unittest/test_fsops_delete.py`、`unittest/test_retention_api.py`、`unittest/test_subtitle_transfer.py`（各追加）

**Interfaces:**
- Consumes: Task 3 的 `ScanResult.subtitle_files: List[str]`
- Produces: `delete_record_files(record, ...)` 对带 `subtitle_files` 属性的 record 生效（属性可缺省）；`ScanResultSnapshot(status, output_dir, files, dvdid='', cid=None, subtitle_files=None)`

- [ ] **Step 1: 写失败测试**

`unittest/test_fsops_delete.py` 末尾追加：

```python
def test_source_subtitles_deleted_with_record(tmp_path):
    """硬链接模式下留在输入目录的源字幕随记录一并删除；同 inode 只计一次；空目录照常回收"""
    from avradar.scheduler import fsops
    inp = tmp_path / 'inbox'
    src = _touch(inp / 'ABC-123' / 'ABC-123.mp4', 500)
    srt = _touch(inp / 'ABC-123' / 'ABC-123.chs.srt', 30)
    out_dir = tmp_path / 'output' / 'ABC-123'
    out_dir.mkdir(parents=True)
    os.link(src, out_dir / 'ABC-123.mp4')
    os.link(srt, out_dir / 'ABC-123.chs.srt')
    record = SimpleNamespace(files=[src], output_dir=str(out_dir), subtitle_files=[srt])
    result = fsops.delete_record_files(record, allowed_roots=[str(tmp_path)], input_dir=str(inp))
    assert result['deleted_files'] == [src, srt]
    assert result['freed_bytes'] == 530
    assert not os.path.exists(srt) and not inp.joinpath('ABC-123').exists()


def test_missing_or_foreign_subtitle_sources_are_tolerated(tmp_path, tmp_path_factory):
    """源字幕已不存在 → 静默忽略；不在允许目录内 → 记警告且不删除"""
    outside = tmp_path_factory.mktemp('outside3')
    foreign = _touch(outside / 'ABC-123.chs.srt')
    src = _touch(tmp_path / 'input' / 'ABC-123.mp4')
    record = SimpleNamespace(files=[src], output_dir='',
                             subtitle_files=[str(tmp_path / 'gone.srt'), foreign])
    result = delete_record_files(record, allowed_roots=[str(tmp_path)])
    assert result['deleted_files'] == [src]
    assert os.path.isfile(foreign)
    assert any(foreign in w for w in result['warnings'])
```

`unittest/test_retention_api.py` 末尾追加：

```python
def test_batch_delete_files_removes_subtitle_sources(client, isolated_scheduler, tmp_path, monkeypatch):
    """手动批量删除：快照透传 subtitle_files，留在输入目录的源字幕一并删除并入台账"""
    from avradar.api import scheduler as api_scheduler
    from avradar.scheduler.history import ScanResult
    real_delete = api_scheduler.delete_record_files
    monkeypatch.setattr(api_scheduler, 'delete_record_files',
                        lambda record: real_delete(record, allowed_roots=[str(tmp_path)]))
    (tmp_path / 'inbox').mkdir()
    src = tmp_path / 'inbox' / 'X-3.mp4'
    srt = tmp_path / 'inbox' / 'X-3.chs.srt'
    src.write_bytes(b'v')
    srt.write_bytes(b's')
    out_dir = tmp_path / 'output' / 'X-3'
    out_dir.mkdir(parents=True)
    now = datetime.now().isoformat()
    isolated_scheduler.history.records['X-3'] = ScanResult(
        dvdid='X-3', cid=None, files=[str(src)], status='success',
        last_attempt=now, success_at=now,
        output_dir=str(out_dir), subtitle_files=[str(srt)])
    r = client.post('/api/scheduler/batch-delete-files', json={'keys': ['X-3']})
    assert r.status_code == 200
    result = r.json()['results'][0]
    assert result['success']
    assert sorted(result['deleted_source_files']) == sorted([str(src), str(srt)])
    assert not srt.exists()
    entry = client.get('/api/scheduler/deletions').json()['logs'][0]
    assert sorted(entry['files']) == sorted([str(src), str(srt)])
```

`unittest/test_subtitle_transfer.py` 末尾追加：

```python
def test_transferred_subtitle_sources_flow_to_history_and_deletion(tmp_path, monkeypatch):
    """链路：rename_files → movie_complete 事件 → 历史记录 → 删除记录时源字幕一并清除"""
    from avradar.core.progress import CallbackProgress
    from avradar.scheduler import fsops
    from avradar.scheduler.history import ScanHistory, classify_progress_event, record_outcome

    _cfg(monkeypatch)
    monkeypatch.setattr(fsops, 'Cfg',
                        lambda: SimpleNamespace(scanner=SimpleNamespace(input_directory=None)))
    movie, src, out = _movie(tmp_path, [('ABC-123.mp4', b'v'), ('ABC-123.chs.srt', b's')])
    history = ScanHistory(history_file=str(tmp_path / 'history.json'))
    history.add_pending('ABC-123', None, movie.files)

    events = []
    hook = CallbackProgress(lambda data: events.append(data))
    movie.rename_files(use_hardlink=True)
    hook.movie_complete(movie, 'ABC-123', success=True, save_dir=movie.save_dir)
    hook.close()
    record_outcome(history, classify_progress_event(events[0]))
    assert history.records['ABC-123'].subtitle_files == [str(src / 'ABC-123.chs.srt')]

    result = fsops.delete_record_files(history.records['ABC-123'], allowed_roots=[str(tmp_path)])
    assert result['deleted_files'] == [str(src / 'ABC-123.mp4'), str(src / 'ABC-123.chs.srt')]
    assert not (src / 'ABC-123.chs.srt').exists() and not out.exists()
```

- [ ] **Step 2: 跑测试确认失败**

Run: `AVRADAR_CONFIG=config.yml uv run pytest unittest/test_fsops_delete.py unittest/test_retention_api.py unittest/test_subtitle_transfer.py -v`
Expected: 新增 4 个失败（源字幕未被删 / 快照未透传 / 链路断在删除一步），其余照常通过

- [ ] **Step 3: 实现**

- `avradar/scheduler/fsops.py` `delete_record_files`：函数开头取 `source_files = list(record.files) + list(getattr(record, 'subtitle_files', None) or [])`，统计释放字节的 `candidates.extend(...)` 与删除源文件的循环都改用 `source_files`（校验、警告、`deleted_files`、空父目录回收逻辑不变）
- `avradar/api/scheduler.py`：`ScanResultSnapshot.__init__` 增加参数 `subtitle_files=None`，保存为 `self.subtitle_files = list(subtitle_files or [])`；`batch_delete_files` 构造快照时传 `subtitle_files=getattr(record, 'subtitle_files', None)`

- [ ] **Step 4: 跑测试确认通过**

Run: `AVRADAR_CONFIG=config.yml uv run pytest unittest/test_fsops_delete.py unittest/test_retention_api.py unittest/test_subtitle_transfer.py -v`
Expected: 全部通过

- [ ] **Step 5: 提交**

```bash
git add avradar/scheduler/fsops.py avradar/api/scheduler.py unittest/test_fsops_delete.py unittest/test_retention_api.py unittest/test_subtitle_transfer.py
git commit -m "feat(fsops,api): delete transferred subtitle sources with the record"
```

---

### Task 5: 设置页复选框、配置模板、文档与总回归

**Files:**
- Modify: `avradar/webui/js/pages/settings.js:174-176`、`363-382`、`407-425`、`547-568`、`691-697`
- Modify: `avradar/api/config.py:291`（注释模板）
- Modify: `data/config.yml:98`、`data/config.default.yml:73`
- Modify: `CLAUDE.md`（Configuration 列表、Key Processing Flow）
- Test: `unittest/test_subtitle_transfer.py`、`unittest/test_webui_auth.py`（各追加）

**Interfaces:**
- Consumes: Task 2 的 `PathSummarize.transfer_subtitles: bool = True`

- [ ] **Step 1: 写失败测试**

`unittest/test_subtitle_transfer.py` 末尾追加：

```python
def test_config_templates_list_the_switch():
    """两份 YAML 模板都列出开关；默认配置模板的 {media_dir} 令牌仍恰好出现一次"""
    import yaml
    root = Path(__file__).resolve().parents[1]
    for name in ('data/config.yml', 'data/config.default.yml'):
        text = (root / name).read_text(encoding='utf-8')
        assert yaml.safe_load(text)['summarizer']['path']['transfer_subtitles'] is True
    assert (root / 'data' / 'config.default.yml').read_text(encoding='utf-8').count('{media_dir}') == 1
```

`unittest/test_webui_auth.py` 的 `test_config_template_is_schema_valid` 之后追加：

```python
def test_config_template_lists_subtitle_switch(client, no_token):
    import yaml
    template = yaml.safe_load(client.get('/api/config/template').json()['template'])
    assert template['summarizer']['path']['transfer_subtitles'] is True
```

- [ ] **Step 2: 跑测试确认失败**

Run: `AVRADAR_CONFIG=config.yml uv run pytest unittest/test_subtitle_transfer.py unittest/test_webui_auth.py -k "templates or template" -v`
Expected: 新增 2 个失败（`KeyError: 'transfer_subtitles'`）

- [ ] **Step 3: 改配置模板**

- `data/config.yml`：`path` 段 `output_folder_pattern` 之后加 `    transfer_subtitles: true`
- `data/config.default.yml`：`path` 段 `hard_link: false` 之后加 `    transfer_subtitles: true`（不带注释）
- `avradar/api/config.py` 注释模板：`hard_link: false` 之后加 `    transfer_subtitles: true  # 整理影片时一并转移配套的外挂字幕`

- [ ] **Step 4: 设置页加复选框（改 JS 前先调用 `modern-web-guidance` 技能）**

`avradar/webui/js/pages/settings.js` 五处，全部照"使用硬链接"的现有写法：

1. `buildGroupDirectory()`：`hard_link` 那个 `fieldRow` 之后追加

```js
        fieldRow('summarizer.path.transfer_subtitles', '一并转移外挂字幕',
            checkRow('summarizer.path.transfer_subtitles'),
            '整理影片时，把与视频同名的字幕文件（.srt / .ass 等）一并带到输出目录并改成新文件名'));
```

2. `applyConfig` 的 `baseline`：`hard_link` 之后加 `transfer_subtitles: cfg.summarizer?.path?.transfer_subtitles !== false,`
3. `fillForm`：`hard_link` 之后加 `ui.f['summarizer.path.transfer_subtitles'].ctrl.checked = baseline.transfer_subtitles;`
4. `collect()`：`hard_link` 之后加 `transfer_subtitles: ui.f['summarizer.path.transfer_subtitles'].ctrl.checked,`
5. `saveForm` 的 payload：`summarizer.path` 里 `hard_link` 之后加 `transfer_subtitles: cur.transfer_subtitles,`

- [ ] **Step 5: 跑测试确认通过**

Run: `AVRADAR_CONFIG=config.yml uv run pytest unittest/test_subtitle_transfer.py unittest/test_webui_auth.py -k "templates or template" -v`
Expected: 全部通过

- [ ] **Step 6: 更新 `CLAUDE.md`**

- Configuration 列表 `summarizer.path.hard_link` 一行之后加：

```markdown
- `summarizer.path.transfer_subtitles` (default true): sidecar subtitles travel with the video — files in the video's folder named `<video-stem>` or `<video-stem>.<tag>` with a subtitle extension (`.srt .ass .ssa .sub .idx .vtt .smi`) are moved/hard-linked like the video and renamed to `<basename>[-CDi][.<tag>]<ext>`; transferred source paths are stored on the history record (`subtitle_files`) so manual/retention deletion removes them too
```

- Key Processing Flow 末尾加：

```markdown
7. `Movie.rename_files()`: moves or hard-links the video and, when `transfer_subtitles` is on, its sidecar subtitles
```

- [ ] **Step 7: 总回归**

Run: `AVRADAR_CONFIG=config.yml uv run pytest unittest/ -m "not online and not exe" -q`
Expected: 180 passed, 13 deselected

Run: `node unittest/js/yaml.test.mjs`
Expected: 全部通过

Run: `uv run flake8 avradar/core avradar/utils avradar/scheduler avradar/cli.py --select=F && uv run flake8 avradar/ --select=F821`
Expected: 无输出

- [ ] **Step 8: 浏览器实测设置页（由主会话执行，不交给子代理）**

用隔离配置起本地服务（临时配置副本 + 临时数据目录，不碰真实配置与历史；仓库根执行）：

```bash
SCRATCH=$(mktemp -d) && mkdir -p "$SCRATCH/data" "$SCRATCH/media" && \
uv run python - "$SCRATCH" <<'EOF'
import sys, yaml
from pathlib import Path
scratch = Path(sys.argv[1])
cfg = yaml.safe_load(Path('data/config.yml').read_text(encoding='utf-8'))
cfg['scanner']['input_directory'] = None
cfg['scheduler']['enabled'] = False
cfg['retention']['enabled'] = False
cfg['webui'].update(host='127.0.0.1', port=18090)
(scratch / 'config.yml').write_text(yaml.safe_dump(cfg, allow_unicode=True), encoding='utf-8')
EOF
echo "$SCRATCH"
```

后台启动（`run_in_background`）：`AVRADAR_CONFIG="$SCRATCH/config.yml" AVRADAR_DATA_DIR="$SCRATCH/data" AVRADAR_MEDIA_DIR="$SCRATCH/media" uv run server`，等 `/health` 返回 healthy。

浏览器打开 `http://127.0.0.1:18090/#/settings`，逐项确认：

1. 「目录与命名」组"使用硬链接"下方有"一并转移外挂字幕"，默认勾选；"有未保存更改"徽章隐藏
2. 取消勾选 → 徽章出现、「保存设置」可点 → 点保存 → toast「设置已保存并生效」
3. `curl -s http://127.0.0.1:18090/api/config | grep -o '"transfer_subtitles": *[a-z]*'` 输出 `false`
4. 刷新页面 → 复选框仍未勾选（回填自服务端）
5. 重新勾选并保存 → 同一命令输出 `true`
6. 切到影片库页再回设置页 → 无脏状态残留；YAML 高级编辑区能看到 `transfer_subtitles: true`

收尾：停掉服务进程，`rm -rf "$SCRATCH"`；`git status` 确认只有本任务点名的文件被改动。

- [ ] **Step 9: 提交**

```bash
git add avradar/webui/js/pages/settings.js avradar/api/config.py data/config.yml data/config.default.yml CLAUDE.md unittest/test_subtitle_transfer.py unittest/test_webui_auth.py
git commit -m "feat(webui,config): subtitle transfer switch in settings and templates"
```

---

## 收尾

- [ ] 全分支评审：新开评审子代理检查 `git diff fe08566..HEAD -- avradar/ unittest/ data/ CLAUDE.md`（提示里原样带上 Global Constraints 的敏感内容纪律两条），确认后处理发现
- [ ] 向用户报告：改了什么、测试结果、未在浏览器里跑过的部分如实说明；真实刮削下字幕是否随影片转移需要用户自己放一部带 `.srt` 的影片做人工验证（刮削输出不得进入对话）
