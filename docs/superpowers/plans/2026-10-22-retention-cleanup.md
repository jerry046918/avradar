# 定期清理（反向保留）Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** 已刮削内容默认 N 日后自动删除（源文件+整理数据+记录），收藏豁免；全程留删除台账；影片库显示单条与全库磁盘占用。

**Architecture:** 独立 `RetentionCleaner` 守护线程（30 分钟一查）复用与手动删除相同的 `delete_record_files()` 安全删除核心；收藏/时间/大小状态寄生在 `ScanHistory` 记录上；`DeletionLogManager` 提供持久删除审计；WebUI 影片库页扩星标/删除日志 tab/大小展示，设置页加定期清理区块。

**Tech Stack:** Python 3.12 + confz/pydantic 配置、FastAPI 路由、dataclasses 持久化 JSON、pytest（tmp_path + TestClient）；前端零构建 ES modules。

**Spec:** `docs/superpowers/specs/2026-10-22-retention-cleanup-design.md`（语义与决策以 spec 为准，本计划只管怎么落地）

## Global Constraints

- pytest 一律前缀 `AVRADAR_CONFIG=config.yml`（本机 `/app/config` 解析为 `D:\app\config` 会加载用户真实配置导致环境性失败）；离线全量为 `AVRADAR_CONFIG=config.yml uv run pytest unittest/ -m "not online and not exe"`
- `uv run flake8 avradar/scheduler avradar/api --select=F` 零告警；`uv run flake8 avradar/ --select=F821` 全仓零
- `data/config.default.yml`：**不加任何注释**，`{media_dir}` 令牌保持恰好出现一次
- 依赖方向：`avradar/scheduler/` 不得 import `avradar.api`；`avradar/utils` 不得 import `avradar.config`（fsops 因此落在 scheduler 包而非 utils）
- 前端渲染纪律：动态内容一律经 `dom.js` 的 `el()` 以文本子节点写入，不拼 HTML 字符串；unmount 清订阅/定时器/blob/modal/在途请求
- 每个 commit message 尾部加：`Co-Authored-By: Claude Code <noreply@anthropic.com>`
- 敏感内容纪律（对评审子代理同样适用）：对话/报告/子代理提示中绝不引用真实站点域名或 URL、不粘贴刮削元数据/番号标题原文；评审用 `git diff -- avradar/`（必要时加 `unittest/`），不用裸仓库根 diff
- git add 只加任务清单里点名的文件，**绝不 `git add -A`**（用户可能有未提交改动）

## Review Focus

1. **旧 `scan_history.json`（无 `favorite`/`success_at`/`size_bytes` 字段）加载即崩** → dataclass 字段全带默认值即兼容；测试 `test_loads_legacy_json`（Task 2）
2. **`retain_days ≤ 0` 使全部记录立即到期** → `PositiveInt` schema 拦截 + API `ge=1` 校验返回 422；测试见 Task 5/Task 6
3. **hard-link 模式源与输出同 inode，`freed_bytes`/`size_bytes` 双算** → 按 `(st_dev, st_ino)` 去重；测试 `test_freed_bytes_dedupes_hardlink`（Task 1）
4. **`output_dir` 指向允许根之外（手改配置/迁移后）被 rmtree** → `_is_safe_to_delete_dir` 拒绝并记警告；测试 `test_unsafe_output_dir_skipped`（Task 1）
5. **清理线程取得到期快照后、删除执行前用户收藏了该记录 → 仍被删** → 逐条删除前锁内复查收藏；测试 `test_still_expired_respects_late_favorite`（Task 4）

---

### Task 1: fsops 下沉 + 共享删除核心 `delete_record_files()`

**Files:**
- Move: `avradar/api/fsops.py` → `avradar/scheduler/fsops.py`（`git mv`）
- Modify: `avradar/api/scheduler.py:11-13`（导入路径）
- Modify: `unittest/test_webui_auth.py:126`（导入路径）
- Test: `unittest/test_fsops_delete.py`（新建）

**Interfaces:**
- Consumes: 现有 `_delete_allowed_roots` / `_within_any_root` / `_is_safe_to_delete_dir` / `_cleanup_empty_parents`（随文件平移，签名向后兼容地加可选参）
- Produces: `delete_record_files(record, allowed_roots: list = None) -> dict`，键为 `deleted_files: List[str]`、`deleted_dir: str`、`freed_bytes: int`、`warnings: List[str]`；`_is_safe_to_delete_dir(path, roots=None)`、`_delete_allowed_roots()` 不变。record 只需有 `.output_dir`/`.files` 属性（`ScanResult` 与 API 层快照对象均满足）

- [ ] **Step 1: 移动文件并更新两处导入**

```bash
git mv avradar/api/fsops.py avradar/scheduler/fsops.py
```

`avradar/api/scheduler.py:11-13` 改为：

```python
from avradar.scheduler.fsops import (_delete_allowed_roots, _within_any_root,
    _is_safe_to_delete_dir, _cleanup_empty_parents,
    _find_output_dir_by_hardlink, _find_output_dir_by_template,
    delete_record_files)
```

`unittest/test_webui_auth.py:126` 改为 `from avradar.scheduler.fsops import _within_any_root`。

同时在 `avradar/scheduler/fsops.py` 头部 docstring 改为 `"""文件删除与输出目录定位的安全助手（scheduler 包内共享：API 路由与定期清理）"""`，并补 `import shutil`。

- [ ] **Step 2: 写失败测试**

新建 `unittest/test_fsops_delete.py`：

```python
"""delete_record_files 共享删除核心的离线测试（tmp_path 真文件）"""
import os
import sys
from pathlib import Path
from types import SimpleNamespace

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from avradar.scheduler.fsops import delete_record_files


def _record(files, output_dir=''):
    return SimpleNamespace(files=list(files), output_dir=output_dir)


def _touch(path, size=100):
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_bytes(b'x' * size)
    return str(path)


def test_deletes_source_and_output_inside_roots(tmp_path):
    src = _touch(tmp_path / 'input' / 'a.mp4', 500)
    out_dir = tmp_path / 'output' / 'X-1'
    _touch(out_dir / 'X-1.mp4', 500)
    _touch(out_dir / 'X-1.nfo', 10)
    result = delete_record_files(_record([src], str(out_dir)), allowed_roots=[str(tmp_path)])
    assert result['deleted_files'] == [src]
    assert result['deleted_dir'] == str(out_dir)
    assert result['freed_bytes'] == 1010 and result['warnings'] == []
    assert not os.path.exists(src) and not os.path.exists(out_dir)


def test_unsafe_output_dir_skipped(tmp_path, tmp_path_factory):
    outside = tmp_path_factory.mktemp('outside')
    out_dir = outside / 'evil'
    _touch(out_dir / 'x.mp4')
    src = _touch(tmp_path / 'input' / 'a.mp4')
    result = delete_record_files(_record([src], str(out_dir)), allowed_roots=[str(tmp_path)])
    assert result['deleted_dir'] == ''
    assert any('不安全' in w for w in result['warnings'])
    assert os.path.isdir(out_dir)      # 未被删
    assert result['deleted_files'] == [src]   # 源文件照常删


def test_source_outside_roots_skipped_with_warning(tmp_path, tmp_path_factory):
    outside = tmp_path_factory.mktemp('outside2')
    src_out = _touch(outside / 'b.mp4')
    result = delete_record_files(_record([src_out]), allowed_roots=[str(tmp_path)])
    assert result['deleted_files'] == []
    assert any('不在允许的目录内' in w for w in result['warnings'])
    assert os.path.isfile(src_out)


def test_freed_bytes_dedupes_hardlink(tmp_path):
    src = _touch(tmp_path / 'input' / 'a.mp4', 700)
    out_dir = tmp_path / 'output' / 'X-2'
    out_dir.mkdir(parents=True)
    os.link(src, out_dir / 'X-2.mp4')      # 同 inode：只应计一次
    result = delete_record_files(_record([src], str(out_dir)), allowed_roots=[str(tmp_path)])
    assert result['freed_bytes'] == 700
    # rmtree 已删掉硬链一侧，源文件 os.remove 成功（硬链计数归零才真正释放）
    assert result['deleted_files'] == [src]


def test_missing_files_are_silently_ignored(tmp_path):
    result = delete_record_files(
        _record([str(tmp_path / 'gone.mp4')], str(tmp_path / 'no-such-dir')),
        allowed_roots=[str(tmp_path)])
    assert result['deleted_files'] == [] and result['deleted_dir'] == ''
    assert result['freed_bytes'] == 0 and result['warnings'] == []
```

- [ ] **Step 3: 跑测试确认失败**

Run: `AVRADAR_CONFIG=config.yml uv run pytest unittest/test_fsops_delete.py -v`
Expected: FAIL — `ImportError: cannot import name 'delete_record_files'`

- [ ] **Step 4: 实现**

`avradar/scheduler/fsops.py` 末尾追加，并把 `_is_safe_to_delete_dir` 改为接受可选 roots（默认行为不变）：

```python
def _is_safe_to_delete_dir(path: str, roots: list = None) -> bool:
    """验证路径是否安全删除：绝对路径、组件数>1、且位于允许的根目录内"""
    if not path or not os.path.isabs(path):
        return False
    parts = pathlib.PurePath(path).parts
    if len(parts) <= 1:
        return False
    return _within_any_root(path, roots if roots is not None else _delete_allowed_roots())


def _collect_file_stats(paths) -> tuple:
    """收集仍存在的文件路径与按 (st_dev, st_ino) 去重后的总大小（硬链只计一次）"""
    total = 0
    seen = set()
    existing = []
    for p in paths:
        try:
            st = os.stat(p)
        except OSError:
            continue
        existing.append(p)
        key = (st.st_dev, st.st_ino)
        if key not in seen:
            seen.add(key)
            total += st.st_size
    return existing, total


def delete_record_files(record, allowed_roots: list = None) -> dict:
    """删除单条记录的源文件与输出目录（手动批量删除与定期清理共用）。

    返回 {deleted_files, deleted_dir, freed_bytes, warnings}；freed_bytes 为删除前
    统计（含被跳过路径的近似值），越界/失败只记警告不抛异常。
    """
    roots = allowed_roots if allowed_roots is not None else _delete_allowed_roots()
    deleted_files = []
    deleted_dir = ''
    warnings = []

    out_dir = getattr(record, 'output_dir', '') or ''
    candidates = []
    if out_dir and os.path.isdir(out_dir):
        for dirpath, _, filenames in os.walk(out_dir):
            candidates.extend(os.path.join(dirpath, fn) for fn in filenames)
    candidates.extend(record.files)
    _, freed_bytes = _collect_file_stats(candidates)

    if out_dir:
        if _is_safe_to_delete_dir(out_dir, roots) and os.path.isdir(out_dir):
            try:
                shutil.rmtree(out_dir)
                deleted_dir = out_dir
                _cleanup_empty_parents(out_dir)
            except Exception as e:
                warnings.append(f"删除输出目录失败: {e}")
        elif os.path.isdir(out_dir):
            warnings.append(f"输出目录路径不安全，跳过: {out_dir}")

    for f in record.files:
        if not os.path.isfile(f):
            continue
        if not _within_any_root(f, roots):
            warnings.append(f"源文件不在允许的目录内，跳过: {f}")
            continue
        try:
            os.remove(f)
            deleted_files.append(f)
        except Exception as e:
            warnings.append(f"删除源文件失败 {f}: {e}")

    return {
        "deleted_files": deleted_files,
        "deleted_dir": deleted_dir,
        "freed_bytes": freed_bytes,
        "warnings": warnings,
    }
```

- [ ] **Step 5: 跑测试确认通过 + 回归**

Run: `AVRADAR_CONFIG=config.yml uv run pytest unittest/test_fsops_delete.py unittest/test_webui_auth.py -v`
Expected: 全部 PASS

- [ ] **Step 6: 提交**

```bash
git add avradar/scheduler/fsops.py avradar/api/scheduler.py unittest/test_webui_auth.py unittest/test_fsops_delete.py
git commit -m "refactor(scheduler): move fsops out of api layer, add shared delete_record_files

Co-Authored-By: Claude Code <noreply@anthropic.com>"
```

---

### Task 2: ScanHistory 数据模型扩展（收藏 / 成功时刻 / 大小 / 到期判定）

**Files:**
- Modify: `avradar/scheduler/history.py`
- Test: `unittest/test_retention.py`（新建，本任务先写 history 部分）

**Interfaces:**
- Consumes: 无新依赖（大小统计只用 `os.walk`，不 import fsops——避免 history→fsops 耦合）
- Produces:
  - `ScanResult` 新字段 `favorite: bool = False`、`success_at: str = ''`、`size_bytes: int = 0`
  - `ScanHistory.set_favorite(key: str, favorite: bool) -> bool`
  - `ScanHistory.get_all(status_filter=None, favorite: bool = None) -> List[ScanResult]`（签名扩展，现有调用不变）
  - `ScanHistory.get_statistics()` 追加 `favorite: int`、`total_size: int`
  - `ScanHistory.is_favorite(key: str) -> bool`（锁内读，清理器删除前复查用）
  - 模块级 `is_expired(record: ScanResult, retain_days: int, now: datetime = None) -> bool`
  - `mark_success()` 顺带写 `success_at`；`update_output_dir()` 顺带统计 `size_bytes`

- [ ] **Step 1: 写失败测试**

新建 `unittest/test_retention.py`，先放 history 域用例：

```python
"""定期清理（反向保留）域测试：到期判定 / 收藏 / 大小 / 清理用例 / 删除台账"""
import json
import sys
from datetime import datetime, timedelta
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from avradar.scheduler.history import ScanHistory, ScanResult, is_expired


def _history(tmp_path):
    return ScanHistory(history_file=str(tmp_path / 'history.json'))


def test_is_expired_boundaries():
    now = datetime(2026, 10, 22, 12, 0, 0)
    base = dict(dvdid='X-1', cid=None, files=[], status='success',
                last_attempt=(now - timedelta(days=7, hours=1)).isoformat())
    old = ScanResult(**base)
    assert is_expired(old, 7, now) is True                    # 7.1 天 > 7 → 到期
    fresh = ScanResult(**{**base, 'last_attempt': (now - timedelta(days=6)).isoformat()})
    assert is_expired(fresh, 7, now) is False                 # 6 天未到
    exact = ScanResult(**{**base, 'last_attempt': (now - timedelta(days=7)).isoformat()})
    assert is_expired(exact, 7, now) is False                 # 恰好 7 天：严格大于才到期
    fav = ScanResult(**{**base, 'favorite': True})
    assert is_expired(fav, 7, now) is False                   # 收藏豁免
    failed = ScanResult(**{**base, 'status': 'failed'})
    assert is_expired(failed, 7, now) is False                # 只清 success


def test_is_expired_prefers_success_at_and_falls_back():
    now = datetime(2026, 10, 22, 12, 0, 0)
    kw = dict(dvdid='X-2', cid=None, files=[], status='success')
    # success_at 更新（1 天前）优先于更老的 last_attempt
    r = ScanResult(last_attempt=(now - timedelta(days=9)).isoformat(),
                   success_at=(now - timedelta(days=1)).isoformat(), **kw)
    assert is_expired(r, 7, now) is False
    # 缺 success_at 的旧记录回退 last_attempt
    legacy = ScanResult(last_attempt=(now - timedelta(days=8)).isoformat(), **kw)
    assert is_expired(legacy, 7, now) is True
    # 两者都解析失败 → 保守不过期
    bad = ScanResult(last_attempt='not-a-date', **kw)
    assert is_expired(bad, 7, now) is False


def test_set_favorite_and_filters(tmp_path):
    h = _history(tmp_path)
    h.add_pending('X-1', None, ['/a.mp4'])
    h.add_pending('X-2', None, ['/b.mp4'])
    assert h.set_favorite('X-1', True) is True
    assert h.set_favorite('NOPE', True) is False
    assert h.is_favorite('X-1') is True and h.is_favorite('X-2') is False
    assert [r.dvdid for r in h.get_all(favorite=True)] == ['X-1']
    assert [r.dvdid for r in h.get_all(favorite=False)] == ['X-2']
    # 持久化 roundtrip 后收藏仍在
    h2 = ScanHistory(history_file=str(tmp_path / 'history.json'))
    assert h2.is_favorite('X-1') is True


def test_loads_legacy_json_without_new_fields(tmp_path):
    f = tmp_path / 'history.json'
    f.write_text(json.dumps({'X-9': {
        'dvdid': 'X-9', 'cid': None, 'files': ['/x.mp4'], 'status': 'success',
        'last_attempt': '2026-10-01T00:00:00'}}), encoding='utf-8')
    h = ScanHistory(history_file=str(f))
    r = h.records['X-9']
    assert r.favorite is False and r.success_at == '' and r.size_bytes == 0


def test_mark_success_writes_success_at(tmp_path):
    h = _history(tmp_path)
    h.add_pending('X-3', None, ['/c.mp4'])
    h.mark_success('X-3')
    assert h.records['X-3'].success_at != ''


def test_update_output_dir_records_size(tmp_path):
    h = _history(tmp_path)
    h.add_pending('X-4', None, ['/d.mp4'])
    out = tmp_path / 'out' / 'X-4'
    (out).mkdir(parents=True)
    (out / 'X-4.mp4').write_bytes(b'x' * 300)
    (out / 'X-4.nfo').write_bytes(b'x' * 20)
    h.mark_success('X-4')
    h.update_output_dir('X-4', str(out), 'X-4')
    assert h.records['X-4'].size_bytes == 320
    # 目录不存在 → 大小归零不抛错
    h.update_output_dir('X-4', str(tmp_path / 'gone'), None)
    assert h.records['X-4'].size_bytes == 0


def test_statistics_favorite_and_total_size(tmp_path):
    h = _history(tmp_path)
    h.add_pending('X-5', None, ['/e.mp4']); h.add_pending('X-6', None, ['/f.mp4'])
    h.mark_success('X-5')
    h.records['X-5'].size_bytes = 1000
    h.set_favorite('X-5', True)
    stats = h.get_statistics()
    assert stats['favorite'] == 1
    assert stats['total_size'] == 1000      # 只累计 success 记录
```

- [ ] **Step 2: 跑测试确认失败**

Run: `AVRADAR_CONFIG=config.yml uv run pytest unittest/test_retention.py -v`
Expected: FAIL — `ImportError: cannot import name 'is_expired'`

- [ ] **Step 3: 实现 history.py**

`ScanResult` 字段区（`avradar/scheduler/history.py:13-24`）在 `error_message` 后追加：

```python
    favorite: bool = False    # 收藏（反向保留豁免标记）
    success_at: str = ''      # 最近一次成功时刻（到期计时起点；空=旧记录回退 last_attempt）
    size_bytes: int = 0       # 输出目录树大小（成功时统计；0=未知不计入总量）
```

`mark_success`（现 82-91 行）加一行：

```python
                self.records[key].status = 'success'
                self.records[key].success_at = datetime.now().isoformat()
```

`update_output_dir`（现 104-111 行）改为：

```python
    def update_output_dir(self, key: str, output_dir: str, basename: str = None):
        """更新记录的输出目录、basename 与输出目录树大小"""
        with self._lock:
            if key in self.records:
                self.records[key].output_dir = output_dir
                if basename:
                    self.records[key].basename = basename
                self.records[key].size_bytes = self._dir_size(output_dir)
                self._save()

    @staticmethod
    def _dir_size(path: str) -> int:
        """目录树内全部文件 st_size 之和；目录不存在/不可读返回 0"""
        total = 0
        if path and os.path.isdir(path):
            for dirpath, _, filenames in os.walk(path):
                for fn in filenames:
                    try:
                        total += os.path.getsize(os.path.join(dirpath, fn))
                    except OSError:
                        continue
        return total
```

新增方法与参数（放在 `get_all` / `get_statistics` 附近）：

```python
    def set_favorite(self, key: str, favorite: bool) -> bool:
        """设置收藏标记（任意状态可收藏）"""
        with self._lock:
            if key in self.records:
                self.records[key].favorite = bool(favorite)
                self._save()
                return True
            return False

    def is_favorite(self, key: str) -> bool:
        """锁内读取收藏状态（清理器删除前复查用）"""
        with self._lock:
            record = self.records.get(key)
            return bool(record.favorite) if record else False

    def get_all(self, status_filter: str = None, favorite: bool = None) -> List[ScanResult]:
        """获取记录，支持按状态与收藏过滤"""
        with self._lock:
            records = list(self.records.values())
        if status_filter and status_filter != 'all':
            records = [r for r in records if r.status == status_filter]
        if favorite is not None:
            records = [r for r in records if r.favorite == favorite]
        return records
```

`get_statistics` 追加两键：

```python
                "favorite": len([r for r in self.records.values() if r.favorite]),
                "total_size": sum(r.size_bytes for r in self.records.values() if r.status == 'success'),
```

模块级（`record_outcome` 之后）：

```python
def is_expired(record: ScanResult, retain_days: int, now: datetime = None) -> bool:
    """反向保留到期判定：success 且未收藏且距成功时刻超过 retain_days 天（严格大于）"""
    if record.status != 'success' or record.favorite:
        return False
    now = now or datetime.now()
    ref = record.success_at or record.last_attempt
    try:
        success_time = datetime.fromisoformat(ref)
    except (ValueError, TypeError):
        return False
    return (now - success_time).total_seconds() > retain_days * 86400
```

注意：原 `get_all` 在锁内做状态过滤；新实现把过滤挪到锁外（快照后过滤），`/records` 路由调用方式不变。`get_pending`/`get_failed` 不动。

- [ ] **Step 4: 跑测试确认通过 + 回归**

Run: `AVRADAR_CONFIG=config.yml uv run pytest unittest/test_retention.py unittest/test_history_recorder.py -v`
Expected: 全部 PASS

- [ ] **Step 5: 提交**

```bash
git add avradar/scheduler/history.py unittest/test_retention.py
git commit -m "feat(scheduler): favorite/success_at/size_bytes on scan history + expiry rule

Co-Authored-By: Claude Code <noreply@anthropic.com>"
```

---

### Task 3: 删除台账 `DeletionLogManager`

**Files:**
- Create: `avradar/scheduler/deletion_log.py`
- Modify: `avradar/scheduler/__init__.py`（导出）
- Test: `unittest/test_retention.py`（追加台账用例）

**Interfaces:**
- Produces:
  - `DeletionEntry` dataclass：`id: str; dvdid: str; cid: Optional[str]; deleted_at: str; trigger: str; files: List[str]; output_dir: str; freed_bytes: int; warnings: List[str]`
  - `DeletionLogManager(log_file: str = None, max_entries: int = 2000)`，方法 `add_entry(dvdid, cid, trigger, files, output_dir, freed_bytes, warnings) -> DeletionEntry`、`get_logs(page=1, page_size=20, search=None) -> dict`（`{logs, pagination}`，search 匹配 dvdid/cid 不区分大小写）、`clear_logs()`、`get_statistics() -> dict`（`{total_entries, total_freed_bytes}`）

- [ ] **Step 1: 写失败测试**（追加到 `unittest/test_retention.py`）

```python
# ---------- 删除台账 ----------

def _ledger(tmp_path):
    from avradar.scheduler.deletion_log import DeletionLogManager
    return DeletionLogManager(log_file=str(tmp_path / 'deletion_log.json'), max_entries=5)


def test_ledger_roundtrip_and_search(tmp_path):
    m = _ledger(tmp_path)
    e = m.add_entry('X-1', None, 'cleanup', ['/a.mp4'], '/o/X-1', 123, ['w1'])
    assert e.id and e.freed_bytes == 123
    m.add_entry('X-2', 'cid-9', 'manual', ['/b.mp4'], '/o/X-2', 456, [])
    m2 = _ledger(tmp_path)      # 重新加载
    data = m2.get_logs(search='x-2')
    assert data['pagination']['total'] == 1
    assert data['logs'][0]['dvdid'] == 'X-2' and data['logs'][0]['trigger'] == 'manual'
    assert m2.get_statistics() == {'total_entries': 2, 'total_freed_bytes': 579}


def test_ledger_ids_unique_within_same_second(tmp_path):
    m = _ledger(tmp_path)
    ids = {m.add_entry(f'X-{i}', None, 'manual', [], '', 0, []).id for i in range(3)}
    assert len(ids) == 3


def test_ledger_cap_rolls_and_clear(tmp_path):
    m = _ledger(tmp_path)
    for i in range(8):
        m.add_entry(f'X-{i}', None, 'cleanup', [], '', 0, [])
    assert m.get_statistics()['total_entries'] == 5
    m.clear_logs()
    assert m.get_statistics()['total_entries'] == 0
```

- [ ] **Step 2: 跑测试确认失败**

Run: `AVRADAR_CONFIG=config.yml uv run pytest unittest/test_retention.py -v -k ledger`
Expected: FAIL — `ModuleNotFoundError: No module named 'avradar.scheduler.deletion_log'`

- [ ] **Step 3: 实现 `avradar/scheduler/deletion_log.py`**

结构照 `logs.py` 的 ExecutionLogManager 模式（锁 + 全量 JSON 落盘 + 头插 + 上限裁剪）：

```python
"""删除台账：所有删除动作（自动清理/手动删除）的持久审计记录"""
import os
import json
import threading
import logging
from datetime import datetime
from typing import Dict, Any, List, Optional
from dataclasses import dataclass, asdict

logger = logging.getLogger(__name__)


@dataclass
class DeletionEntry:
    """单条删除记录：何时删了什么番号的哪些路径、释放了多少空间"""
    id: str                 # 时间戳_序号（同秒内递增，避免批量删除撞号）
    dvdid: str
    cid: Optional[str]
    deleted_at: str
    trigger: str            # cleanup（自动清理） / manual（手动删除）
    files: List[str]        # 实际删除的源文件路径
    output_dir: str         # 实际删除的输出目录（空=未删）
    freed_bytes: int
    warnings: List[str]


class DeletionLogManager:
    """删除台账管理器（append-only，上限滚动淘汰）"""

    def __init__(self, log_file: str = None, max_entries: int = 2000):
        if log_file is None:
            data_dir = os.environ.get('AVRADAR_DATA_DIR') or os.environ.get('JAVSP_DATA_DIR', '/app/config')
            log_file = os.path.join(data_dir, 'deletion_log.json')
        self.log_file = log_file
        self.max_entries = max_entries
        self.entries: List[DeletionEntry] = []
        self._lock = threading.Lock()
        self._seq = 0
        self._load()

    def _load(self):
        if os.path.exists(self.log_file):
            try:
                with open(self.log_file, 'r', encoding='utf-8') as f:
                    data = json.load(f)
                self.entries = [DeletionEntry(**e) for e in data]
                logger.info(f"已加载 {len(self.entries)} 条删除台账")
            except Exception as e:
                logger.error(f"加载删除台账失败: {e}")
                self.entries = []

    def _save(self):
        try:
            os.makedirs(os.path.dirname(self.log_file), exist_ok=True)
            with open(self.log_file, 'w', encoding='utf-8') as f:
                json.dump([asdict(e) for e in self.entries], f, ensure_ascii=False, indent=2)
        except Exception as e:
            logger.error(f"保存删除台账失败: {e}")

    def add_entry(self, dvdid: str, cid: Optional[str], trigger: str,
                  files: List[str], output_dir: str, freed_bytes: int,
                  warnings: List[str]) -> DeletionEntry:
        with self._lock:
            now = datetime.now()
            self._seq += 1
            entry = DeletionEntry(
                id=now.strftime('%Y%m%d_%H%M%S') + f'_{self._seq}',
                dvdid=dvdid, cid=cid, deleted_at=now.isoformat(), trigger=trigger,
                files=list(files or []), output_dir=output_dir or '',
                freed_bytes=int(freed_bytes or 0), warnings=list(warnings or []))
            self.entries.insert(0, entry)
            if len(self.entries) > self.max_entries:
                self.entries = self.entries[:self.max_entries]
            self._save()
            return entry

    def get_logs(self, page: int = 1, page_size: int = 20, search: str = None) -> Dict[str, Any]:
        with self._lock:
            entries = list(self.entries)
        if search:
            s = search.lower()
            entries = [e for e in entries
                       if s in (e.dvdid or '').lower() or s in (e.cid or '').lower()]
        total = len(entries)
        start = (page - 1) * page_size
        return {
            "logs": [asdict(e) for e in entries[start:start + page_size]],
            "pagination": {
                "page": page, "page_size": page_size, "total": total,
                "total_pages": (total + page_size - 1) // page_size if total > 0 else 0,
            },
        }

    def clear_logs(self):
        with self._lock:
            self.entries = []
            self._save()

    def get_statistics(self) -> Dict[str, Any]:
        with self._lock:
            return {
                "total_entries": len(self.entries),
                "total_freed_bytes": sum(e.freed_bytes for e in self.entries),
            }
```

`avradar/scheduler/__init__.py` 追加导出行与 `__all__` 项：

```python
from avradar.scheduler.deletion_log import DeletionLogManager, DeletionEntry
```

- [ ] **Step 4: 跑测试确认通过**

Run: `AVRADAR_CONFIG=config.yml uv run pytest unittest/test_retention.py -v`
Expected: 全部 PASS

- [ ] **Step 5: 提交**

```bash
git add avradar/scheduler/deletion_log.py avradar/scheduler/__init__.py unittest/test_retention.py
git commit -m "feat(scheduler): persistent deletion ledger for audit traceability

Co-Authored-By: Claude Code <noreply@anthropic.com>"
```

---

### Task 4: 清理用例 `run_cleanup_once()` + `RetentionCleaner` 线程

**Files:**
- Create: `avradar/scheduler/retention.py`
- Modify: `avradar/scheduler/scheduler.py:37`（`ScanScheduler.__init__` 挂 `self.deletion_log = DeletionLogManager()`）
- Modify: `avradar/scheduler/__init__.py`（导出）
- Test: `unittest/test_retention.py`（追加清理用例）

**Interfaces:**
- Consumes: Task 1 `delete_record_files`、Task 2 `is_expired`/`ScanHistory.is_favorite`、Task 3 `DeletionLogManager`、`ExecutionLogManager.create_log/complete_log`
- Produces:
  - `run_cleanup_once(history, execution_logs, deletion_log, retain_days, now=None, allowed_roots=None) -> dict`（`{expired: int, deleted: int, freed_bytes: int, warnings: List[str]}`；`allowed_roots` 仅供测试注入）
  - `is_still_expired(history, key, retain_days, now=None) -> bool`（删除前锁内复查：记录仍在、未收藏、仍到期）
  - `RetentionCleaner` 单例：`configure(enabled, retain_days)`、`start()`、`stop()`、`run_once() -> dict`、`get_status() -> dict`；`get_retention_cleaner() -> RetentionCleaner`

- [ ] **Step 1: 写失败测试**（追加到 `unittest/test_retention.py`）

```python
# ---------- 清理用例 ----------

def _setup_cleanup_fixture(tmp_path):
    """临时输入/输出目录 + 三条记录：到期未收藏 / 到期已收藏 / 未到期"""
    from avradar.scheduler.logs import ExecutionLogManager
    inp = tmp_path / 'input'; out = tmp_path / 'output'
    h = _history(tmp_path)
    now = datetime.now()
    old = now - timedelta(days=9)

    def _mk(key, out_name, days, favorite=False):
        src = inp / f'{key}.mp4'
        src.parent.mkdir(parents=True, exist_ok=True)
        src.write_bytes(b'x' * 100)
        od = out / out_name
        od.mkdir(parents=True, exist_ok=True)
        (od / f'{key}.mp4').write_bytes(b'x' * 200)
        (od / f'{key}.nfo').write_bytes(b'x' * 10)
        h.records[key] = ScanResult(
            dvdid=key, cid=None, files=[str(src)], status='success',
            last_attempt=(now - timedelta(days=days)).isoformat(),
            success_at=(now - timedelta(days=days)).isoformat(),
            output_dir=str(od), favorite=favorite)
        return str(src), str(od)

    s_old, _d = _mk('OLD-1', 'o1', 9)
    s_fav, _ = _mk('FAV-1', 'o2', 9, favorite=True)
    s_new, _ = _mk('NEW-1', 'o3', 1)
    os.makedirs(out.parent, exist_ok=True)
    h._save()
    led = _ledger(tmp_path)
    logs = ExecutionLogManager(log_file=str(tmp_path / 'task_logs.json'))
    return h, led, logs, [s_old, s_fav, s_new]


def test_run_cleanup_once_deletes_only_expired_unfavorited(tmp_path):
    from avradar.scheduler.retention import run_cleanup_once
    import os as _os
    h, led, logs, (s_old, s_fav, s_new) = _setup_cleanup_fixture(tmp_path)
    roots = [str(tmp_path)]
    report = run_cleanup_once(h, logs, led, retain_days=7, allowed_roots=roots)
    assert report['expired'] == 1 and report['deleted'] == 1
    assert report['freed_bytes'] == 310          # 源 100 + 输出 200 + nfo 10
    assert not _os.path.exists(s_old)
    assert _os.path.exists(s_fav) and _os.path.exists(s_new)
    assert 'OLD-1' not in h.records and 'FAV-1' in h.records and 'NEW-1' in h.records
    # 台账与执行日志各留痕
    entry = led.get_logs()['logs'][0]
    assert entry['dvdid'] == 'OLD-1' and entry['trigger'] == 'cleanup'
    log = logs.get_logs()['logs'][0]
    assert log['trigger_type'] == 'cleanup' and log['status'] == 'success'
    assert len(log['details']) == 1


def test_run_cleanup_once_partial_on_warnings(tmp_path):
    from avradar.scheduler.retention import run_cleanup_once
    h, led, logs, _ = _setup_cleanup_fixture(tmp_path)
    h.set_favorite('FAV-1', False)               # 两条都到期
    h.records['NEW-1'].success_at = (datetime.now() - timedelta(days=9)).isoformat()
    h.records['NEW-1'].last_attempt = h.records['NEW-1'].success_at
    h._save()
    report = run_cleanup_once(h, logs, led, retain_days=7,
                              allowed_roots=[str(tmp_path / 'output')])   # 源文件根外→警告
    assert report['deleted'] == 2
    assert report['warnings'] and led.get_logs()['logs'][0]['warnings']
    assert logs.get_logs()['logs'][0]['status'] == 'partial'


def test_still_expired_respects_late_favorite(tmp_path):
    """快照后、删除前收藏 → 锁内复查豁免（竞态防护）"""
    from avradar.scheduler.retention import run_cleanup_once, is_still_expired
    import os as _os
    h, led, logs, (s_old, _f, _n) = _setup_cleanup_fixture(tmp_path)
    now = datetime.now()
    assert is_still_expired(h, 'OLD-1', 7, now) is True
    h.set_favorite('OLD-1', True)
    assert is_still_expired(h, 'OLD-1', 7, now) is False
    assert is_still_expired(h, 'GONE-1', 7, now) is False
    h.set_favorite('OLD-1', False)
    # end-to-end：到期但复查前被收藏的不删
    report = run_cleanup_once(h, logs, led, retain_days=7, allowed_roots=[str(tmp_path)])
    assert report['deleted'] == 1 and _os.path.exists(s_old) is False


def test_cleaner_configure_and_status(tmp_path):
    from avradar.scheduler.retention import RetentionCleaner
    c = RetentionCleaner()
    c.configure(enabled=False, retain_days=3)
    c.stop()
    status = c.get_status()
    assert status['enabled'] is False and status['retain_days'] == 3
    assert 'last_cleanup_time' in status and 'cleanup_count' in status
```

- [ ] **Step 2: 跑测试确认失败**

Run: `AVRADAR_CONFIG=config.yml uv run pytest unittest/test_retention.py -v -k "cleanup or cleaner or still_expired"`
Expected: FAIL — `ModuleNotFoundError: No module named 'avradar.scheduler.retention'`

- [ ] **Step 3: 实现 `avradar/scheduler/retention.py`**

```python
"""定期清理（反向保留）：独立守护线程 + 清理用例

语义：success 且未收藏且距成功时刻超过 retain_days 天（严格大于）的记录，
源文件与输出目录一并删除并移除记录；收藏永久豁免。与手动删除共用
fsops.delete_record_files 安全核心，所有删除动作写入删除台账。
"""
import threading
import logging
from datetime import datetime
from typing import Dict

from avradar.scheduler.fsops import delete_record_files
from avradar.scheduler.history import ScanHistory, is_expired

logger = logging.getLogger(__name__)

CHECK_INTERVAL_SECONDS = 1800   # 线程检查周期：日级清理粒度下 30 分钟足够反馈及时


def is_still_expired(history: ScanHistory, key: str, retain_days: int,
                     now: datetime = None) -> bool:
    """删除前的锁内复查：记录仍在、未收藏、仍到期（防快照后收藏的竞态）"""
    now = now or datetime.now()
    with history._lock:
        record = history.records.get(key)
        if record is None or record.favorite:
            return False
        snapshot = ScanResult_snapshot(record)
    return is_expired(snapshot, retain_days, now)


def ScanResult_snapshot(record):
    """锁内浅快照：is_expired 只读 status/favorite/success_at/last_attempt"""
    import copy
    return copy.copy(record)


def run_cleanup_once(history: ScanHistory, execution_logs, deletion_log,
                     retain_days: int, now: datetime = None,
                     allowed_roots=None) -> Dict:
    """执行一轮清理：选出到期记录 → 逐条删除 → 台账/执行日志留痕 → 移除记录"""
    now = now or datetime.now()
    expired = [r for r in history.get_all('success')
               if is_expired(r, retain_days, now)]
    report = {"expired": len(expired), "deleted": 0, "freed_bytes": 0, "warnings": []}
    details = []
    keys_to_remove = []

    for record in expired:
        key = record.dvdid or record.cid
        if not key or not is_still_expired(history, key, retain_days, now):
            details.append({"dvdid": record.dvdid, "status": "skipped",
                            "reason": "删除前复查不再到期（已收藏/记录变动）"})
            continue
        result = delete_record_files(record, allowed_roots=allowed_roots)
        deletion_log.add_entry(
            dvdid=record.dvdid, cid=record.cid, trigger='cleanup',
            files=result['deleted_files'], output_dir=result['deleted_dir'],
            freed_bytes=result['freed_bytes'], warnings=result['warnings'])
        keys_to_remove.append(key)
        report['deleted'] += 1
        report['freed_bytes'] += result['freed_bytes']
        report['warnings'].extend(result['warnings'])
        details.append({"dvdid": record.dvdid, "status": "deleted",
                        "freed_bytes": result['freed_bytes'],
                        "warnings": result['warnings']})

    if expired:
        log = execution_logs.create_log(trigger_type='cleanup')
        execution_logs.complete_log(
            log.id,
            status='partial' if report['warnings'] else 'success',
            processed_count=len(expired), success_count=report['deleted'],
            error_message=(f"清理完成: 到期 {len(expired)}, 删除 {report['deleted']}, "
                           f"释放 {report['freed_bytes']} 字节"),
            details=details)
    if keys_to_remove:
        history.batch_remove_records(keys_to_remove)
    logger.info(f"定期清理: 到期 {report['expired']}, 删除 {report['deleted']}, "
                f"释放 {report['freed_bytes']} 字节, 警告 {len(report['warnings'])}")
    return report


class RetentionCleaner:
    """定期清理守护线程（单例）；生命周期由 server lifespan 管理"""

    _instance = None

    def __new__(cls):
        if cls._instance is None:
            cls._instance = super().__new__(cls)
            cls._instance._initialized = False
        return cls._instance

    def __init__(self):
        if self._initialized:
            return
        self._initialized = True
        self.enabled = False
        self.retain_days = 7
        self.last_cleanup_time = None
        self.cleanup_count = 0
        self._stop_event = threading.Event()
        self._thread = None
        self._lock = threading.Lock()

    def configure(self, enabled: bool, retain_days: int):
        self.enabled = bool(enabled)
        self.retain_days = max(1, min(3650, int(retain_days)))
        logger.info(f"定期清理配置: enabled={self.enabled}, retain_days={self.retain_days}")

    def start(self):
        if self._thread and self._thread.is_alive():
            return
        if not self.enabled:
            logger.info("定期清理未启用")
            return
        self._stop_event.clear()
        self._thread = threading.Thread(target=self._run_loop, daemon=True)
        self._thread.start()
        logger.info(f"定期清理线程已启动，保留 {self.retain_days} 天，"
                    f"每 {CHECK_INTERVAL_SECONDS // 60} 分钟检查一次")

    def stop(self):
        self._stop_event.set()
        if self._thread:
            self._thread.join(timeout=5)
        logger.info("定期清理线程已停止")

    def _run_loop(self):
        while not self._stop_event.is_set():
            if self.enabled:
                try:
                    self.run_once()
                except Exception as e:
                    logger.exception(f"定期清理出错: {e}")
            self._stop_event.wait(CHECK_INTERVAL_SECONDS)

    def run_once(self) -> Dict:
        """手动/线程共用的单轮执行入口（依赖经调度器单例解析）"""
        from avradar.scheduler.scheduler import get_scheduler
        from avradar.config import Cfg
        scheduler = get_scheduler()
        report = run_cleanup_once(
            history=scheduler.history,
            execution_logs=scheduler.execution_logs,
            deletion_log=scheduler.deletion_log,
            retain_days=Cfg().retention.retain_days)
        with self._lock:
            self.last_cleanup_time = datetime.now().isoformat()
            self.cleanup_count += 1
        return report

    def get_status(self) -> Dict:
        return {
            "enabled": self.enabled,
            "retain_days": self.retain_days,
            "last_cleanup_time": self.last_cleanup_time,
            "cleanup_count": self.cleanup_count,
        }


def get_retention_cleaner() -> RetentionCleaner:
    """获取全局清理器实例"""
    return RetentionCleaner()
```

注意：`is_still_expired` 里的 `ScanResult_snapshot` 辅助是模块私有小函数，用 `copy.copy` 做浅快照即可（不需要完整 import copy，写成模块顶部 `from copy import copy`，函数体内直接 `return copy(record)`——按此实现，别保留上面示例的局部 import 写法）。另外 `history.get_all()` 已在锁内取快照列表，`is_still_expired` 再逐条复查即可。

`avradar/scheduler/scheduler.py` 的 `ScanScheduler.__init__`（37 行附近）在 `self.execution_logs = ExecutionLogManager()` 后加：

```python
        self.deletion_log = DeletionLogManager()
```

并在头部 import 区加 `from avradar.scheduler.deletion_log import DeletionLogManager`。

`avradar/scheduler/__init__.py` 追加：

```python
from avradar.scheduler.retention import RetentionCleaner, get_retention_cleaner, run_cleanup_once
```

并加入 `__all__`。

- [ ] **Step 4: 跑测试确认通过 + 回归**

Run: `AVRADAR_CONFIG=config.yml uv run pytest unittest/test_retention.py unittest/test_history_recorder.py unittest/test_scheduler_logs.py -v`
Expected: 全部 PASS（`test_scheduler_logs` 验证 logs 集成未被破坏）

- [ ] **Step 5: 提交**

```bash
git add avradar/scheduler/retention.py avradar/scheduler/scheduler.py avradar/scheduler/__init__.py unittest/test_retention.py
git commit -m "feat(scheduler): retention cleaner thread + cleanup use case with audit trail

Co-Authored-By: Claude Code <noreply@anthropic.com>"
```

---

### Task 5: 配置段 `retention`（schema + 模板 + 持久化）

**Files:**
- Modify: `avradar/config.py:47-51` 后新增 `RetentionConfig`；`:262` 后新增 `Cfg.retention`
- Modify: `data/config.yml`（`scheduler:` 段后加 `retention:` 段）
- Modify: `data/config.default.yml`（同上；**不加注释**）
- Modify: `avradar/api/scheduler.py`（`save_retention_config_to_file`，紧邻 `save_scheduler_config_to_file`）
- Test: `unittest/test_retention.py`（追加配置用例）

**Interfaces:**
- Produces:
  - `Cfg().retention` → `RetentionConfig(enabled: bool = False, retain_days: PositiveInt = 7)`
  - `save_retention_config_to_file(enabled: bool, retain_days: int)`（api/scheduler.py，供 configure 路由调用）
  - 环境变量覆盖可用：`AVRADAR_RETENTION__ENABLED` / `AVRADAR_RETENTION__RETAIN_DAYS`（confz 自动）

- [ ] **Step 1: 写失败测试**（追加到 `unittest/test_retention.py`；文件顶部 import 区补 `import pytest`）

```python
# ---------- 配置 ----------
# 注意：confz 的 FileSource 在类定义时冻结路径，改 AVRADAR_CONFIG 后必须同时
# 刷新 Cfg.CONFIG_SOURCES（照 test_webui_auth.py 的 fixture 模式），否则读到旧文件。

@pytest.fixture
def fresh_config_env():
    """测试期间把配置源指向仓库部署模板，退出时还原全部状态"""
    import os
    from avradar import config as avconfig
    saved = {k: os.environ.get(k) for k in
             ('AVRADAR_CONFIG', 'AVRADAR_RETENTION__ENABLED', 'AVRADAR_RETENTION__RETAIN_DAYS')}
    os.environ['AVRADAR_CONFIG'] = str(Path(__file__).parent.parent / 'data' / 'config.yml')
    for k in ('AVRADAR_RETENTION__ENABLED', 'AVRADAR_RETENTION__RETAIN_DAYS'):
        os.environ.pop(k, None)
    avconfig.Cfg.confz_instance = None
    avconfig.Cfg.CONFIG_SOURCES = avconfig.get_config_source()
    yield avconfig
    for k, v in saved.items():
        if v is None:
            os.environ.pop(k, None)
        else:
            os.environ[k] = v
    avconfig.Cfg.confz_instance = None
    avconfig.Cfg.CONFIG_SOURCES = avconfig.get_config_source()


def test_retention_config_defaults_when_section_absent(fresh_config_env):
    """data/config.yml 无 retention 段 → 默认关闭/7 天（旧配置直接兼容）"""
    cfg = fresh_config_env.Cfg()
    assert cfg.retention.enabled is False and cfg.retention.retain_days == 7


def test_retention_config_env_override(fresh_config_env):
    import os
    os.environ['AVRADAR_RETENTION__ENABLED'] = 'true'
    os.environ['AVRADAR_RETENTION__RETAIN_DAYS'] = '14'
    fresh_config_env.Cfg.confz_instance = None
    cfg = fresh_config_env.Cfg()
    assert cfg.retention.enabled is True and cfg.retention.retain_days == 14


def test_save_retention_config_preserves_other_keys(tmp_path):
    from avradar.api.scheduler import save_retention_config_to_file
    import yaml
    f = tmp_path / 'config.yml'
    f.write_text('scanner:\n  input_directory: /keep/me\nscheduler:\n  enabled: true\n',
                 encoding='utf-8')
    import os
    old = os.environ.get('AVRADAR_CONFIG')
    os.environ['AVRADAR_CONFIG'] = str(f)
    try:
        save_retention_config_to_file(enabled=True, retain_days=30)
        data = yaml.safe_load(f.read_text(encoding='utf-8'))
        assert data['retention'] == {'enabled': True, 'retain_days': 30}
        assert data['scanner']['input_directory'] == '/keep/me'
        assert data['scheduler']['enabled'] is True
    finally:
        if old is None:
            os.environ.pop('AVRADAR_CONFIG', None)
        else:
            os.environ['AVRADAR_CONFIG'] = old
```

- [ ] **Step 2: 跑测试确认失败**

Run: `AVRADAR_CONFIG=config.yml uv run pytest unittest/test_retention.py -v -k retention_config`
Expected: FAIL — `Cfg` 无 `retention` 属性（AttributeError）

- [ ] **Step 3: 实现**

`avradar/config.py` 在 `class SchedulerConfig` 定义后加：

```python
class RetentionConfig(BaseConfig):
    """定期清理（反向保留）配置"""
    enabled: bool = False
    retain_days: PositiveInt = 7
```

`Cfg`（254-263 行）`scheduler` 行后加：

```python
    retention: RetentionConfig = RetentionConfig()
```

`data/config.yml` 在 `scheduler:` 段（57-60 行）后插入（保持字母序无所谓，跟 scheduler 相邻即可）：

```yaml
retention:
  enabled: false
  retain_days: 7
```

`data/config.default.yml` 在 `scheduler:` 段（110-113 行）后插入同样三行（**无注释**）。

`avradar/api/scheduler.py` 在 `save_scheduler_config_to_file` 后加：

```python
def save_retention_config_to_file(enabled: bool, retain_days: int):
    """将定期清理配置保存到配置文件（读旧→只改 retention 键→写回）"""
    config_path = get_config_path()

    if os.path.exists(config_path):
        with open(config_path, 'r', encoding='utf-8') as f:
            existing_config = yaml.safe_load(f) or {}
    else:
        existing_config = {}

    existing_config['retention'] = {'enabled': enabled, 'retain_days': retain_days}

    with open(config_path, 'w', encoding='utf-8') as f:
        yaml.dump(existing_config, f, allow_unicode=True, default_flow_style=False)

    Cfg.confz_instance = None
    logger.info(f"定期清理配置已保存到: {config_path}")
```

注意：`test_retention_config_defaults_when_section_absent` 操纵了进程级 `AVRADAR_CONFIG`；若与 `test_webui_auth.py` 的模块级 fixture 在同一 pytest 进程内交互，两个测试文件都用"改环境→清缓存→还原"模式，先跑全量确认无串扰（Step 5）。

- [ ] **Step 4: 跑本文件测试确认通过**

Run: `AVRADAR_CONFIG=config.yml uv run pytest unittest/test_retention.py -v`
Expected: 全部 PASS

- [ ] **Step 5: 全量回归（重点看配置测试串扰）**

Run: `AVRADAR_CONFIG=config.yml uv run pytest unittest/ -m "not online and not exe" -v`
Expected: 全部 PASS；模板 schema 测试（`test_config_template_is_schema_valid`）继续通过

- [ ] **Step 6: 提交**

```bash
git add avradar/config.py data/config.yml data/config.default.yml avradar/api/scheduler.py unittest/test_retention.py
git commit -m "feat(config): top-level retention section with safe defaults

Co-Authored-By: Claude Code <noreply@anthropic.com>"
```

---

### Task 6: API 路由（收藏 / retention 四端点 / 台账两端点 / batch-delete 走共享核心）

**Files:**
- Modify: `avradar/api/scheduler.py`（新路由 + `batch_delete_files` 重构）
- Test: `unittest/test_retention_api.py`（新建）

**Interfaces:**
- Consumes: Task 1-5 全部产物
- Produces（全部挂在现有 `/api/scheduler` 前缀下）:
  - `POST /record/favorite` body `{key: str, favorite: bool}` → `{success, key, favorite}`；记录不存在 404
  - `GET /records?favorite=true|false`（新查询参数，与 status 正交叠加）
  - `GET /retention` → `{success, config: {enabled, retain_days}, last_cleanup_time, cleanup_count, expired_count}`
  - `GET /retention/preview` → `{success, items: [{key, dvdid, success_at, age_days, remaining_days, size_bytes}]}`（未收藏 success 记录，按剩余天数升序）
  - `POST /retention/configure` body `{enabled: bool, retain_days: int (ge=1)}` → 持久化 + 清理器即时起停 → `{success, message, status}`
  - `POST /retention/run` → 直出 run_cleanup_once 报告
  - `GET /deletions?page=&page_size=&search=` → `{success, logs, pagination, statistics}`
  - `POST /deletions/clear` → `{success, message}`
  - `batch_delete_files`：内部改调 `delete_record_files`，每条写台账（trigger='manual'），响应在原键基础上每条追加 `freed_bytes`

- [ ] **Step 1: 写失败测试**

新建 `unittest/test_retention_api.py`：

```python
"""收藏 / 定期清理 / 删除台账 API 的离线测试（隔离单例状态）"""
import os
import sys
from datetime import datetime, timedelta
from pathlib import Path

sys.path.insert(0, os.path.abspath(os.path.join(os.path.dirname(__file__), '..')))

import pytest
from fastapi.testclient import TestClient


@pytest.fixture(scope='module', autouse=True)
def deployment_config():
    os.environ['AVRADAR_CONFIG'] = str(Path(__file__).parent.parent / 'data' / 'config.yml')
    from avradar import config as avconfig
    avconfig.Cfg.confz_instance = None
    avconfig.Cfg.CONFIG_SOURCES = avconfig.get_config_source()
    yield
    avconfig.Cfg.confz_instance = None
    os.environ.pop('AVRADAR_CONFIG', None)
    avconfig.Cfg.CONFIG_SOURCES = avconfig.get_config_source()


@pytest.fixture
def client():
    from avradar.server import app
    return TestClient(app)


@pytest.fixture
def isolated_scheduler(tmp_path, monkeypatch):
    """把调度器单例的 history/execution_logs/deletion_log 换成临时实例"""
    from avradar.scheduler import get_scheduler
    from avradar.scheduler.history import ScanHistory
    from avradar.scheduler.logs import ExecutionLogManager
    from avradar.scheduler.deletion_log import DeletionLogManager
    s = get_scheduler()
    monkeypatch.setattr(s, 'history', ScanHistory(history_file=str(tmp_path / 'h.json')))
    monkeypatch.setattr(s, 'execution_logs',
                        ExecutionLogManager(log_file=str(tmp_path / 'l.json')))
    monkeypatch.setattr(s, 'deletion_log',
                        DeletionLogManager(log_file=str(tmp_path / 'd.json')))
    return s


def test_favorite_toggle_and_filter(client, isolated_scheduler):
    isolated_scheduler.history.add_pending('X-1', None, ['/a.mp4'])
    r = client.post('/api/scheduler/record/favorite', json={'key': 'X-1', 'favorite': True})
    assert r.status_code == 200 and r.json()['favorite'] is True
    recs = client.get('/api/scheduler/records', params={'favorite': 'true'}).json()
    assert [x['dvdid'] for x in recs['records']] == ['X-1']
    r = client.post('/api/scheduler/record/favorite', json={'key': 'X-1', 'favorite': False})
    assert r.json()['favorite'] is False
    recs = client.get('/api/scheduler/records', params={'favorite': 'true'}).json()
    assert recs['records'] == []
    assert client.post('/api/scheduler/record/favorite',
                       json={'key': 'NOPE', 'favorite': True}).status_code == 404


def test_records_carry_new_fields(client, isolated_scheduler):
    isolated_scheduler.history.add_pending('X-2', None, ['/b.mp4'])
    isolated_scheduler.history.mark_success('X-2')
    rec = client.get('/api/scheduler/records').json()['records'][0]
    assert rec['favorite'] is False and rec['success_at'] != ''
    assert 'size_bytes' in rec and 'favorite' in client.get(
        '/api/scheduler/statistics').json()['statistics']


def test_retention_status_and_preview(client, isolated_scheduler):
    from avradar.scheduler.history import ScanResult
    h = isolated_scheduler.history
    now = datetime.now()
    h.records['OLD-1'] = ScanResult(
        dvdid='OLD-1', cid=None, files=[], status='success',
        last_attempt=(now - timedelta(days=9)).isoformat(),
        success_at=(now - timedelta(days=9)).isoformat(), size_bytes=42)
    h.records['FAV-1'] = ScanResult(
        dvdid='FAV-1', cid=None, files=[], status='success',
        last_attempt=(now - timedelta(days=9)).isoformat(),
        success_at=(now - timedelta(days=9)).isoformat(), favorite=True)
    status = client.get('/api/scheduler/retention').json()
    assert status['config']['retain_days'] == 7 and status['expired_count'] == 1
    items = client.get('/api/scheduler/retention/preview').json()['items']
    assert [i['dvdid'] for i in items] == ['OLD-1']
    assert items[0]['remaining_days'] < 0 and items[0]['size_bytes'] == 42


def test_retention_configure_rejects_bad_days(client, isolated_scheduler, tmp_path, monkeypatch):
    from avradar.api import scheduler as api_scheduler
    cfg_file = tmp_path / 'config.yml'
    cfg_file.write_text('scanner:\n  input_directory: null\n', encoding='utf-8')
    monkeypatch.setattr(api_scheduler, 'get_config_path', lambda: str(cfg_file))
    assert client.post('/api/scheduler/retention/configure',
                       json={'enabled': True, 'retain_days': 0}).status_code == 422
    r = client.post('/api/scheduler/retention/configure',
                    json={'enabled': False, 'retain_days': 14})
    assert r.status_code == 200
    import yaml
    assert yaml.safe_load(cfg_file.read_text(encoding='utf-8'))['retention'] == {
        'enabled': False, 'retain_days': 14}


def test_retention_run_returns_report(client, isolated_scheduler, monkeypatch):
    from avradar.api import scheduler as api_scheduler
    stub = {'expired': 2, 'deleted': 1, 'freed_bytes': 123, 'warnings': ['w']}
    monkeypatch.setattr(api_scheduler, 'run_cleanup_once',
                        lambda **kw: stub)
    r = client.post('/api/scheduler/retention/run')
    assert r.status_code == 200 and r.json()['report'] == stub


def test_deletions_list_and_clear(client, isolated_scheduler):
    isolated_scheduler.deletion_log.add_entry('X-1', None, 'cleanup', [], '/o', 10, [])
    data = client.get('/api/scheduler/deletions').json()
    assert data['statistics']['total_entries'] == 1
    assert data['logs'][0]['dvdid'] == 'X-1'
    assert client.get('/api/scheduler/deletions',
                      params={'search': 'zzz'}).json()['pagination']['total'] == 0
    assert client.post('/api/scheduler/deletions/clear').status_code == 200
    assert client.get('/api/scheduler/deletions').json()['statistics']['total_entries'] == 0
```

- [ ] **Step 2: 跑测试确认失败**

Run: `AVRADAR_CONFIG=config.yml uv run pytest unittest/test_retention_api.py -v`
Expected: FAIL — 404 on `/api/scheduler/retention` 等新端点

- [ ] **Step 3: 实现路由**

`avradar/api/scheduler.py`：

头部 import 区改造——`from avradar.scheduler import get_scheduler` 后追加：

```python
from avradar.scheduler.retention import get_retention_cleaner, run_cleanup_once
from avradar.scheduler.history import is_expired
from datetime import datetime
```

（`datetime` 若已导入则跳过；本文件当前未导入。）

请求模型区（`BatchDeleteFilesRequest` 后）追加：

```python
class FavoriteRequest(BaseModel):
    """收藏切换请求"""
    key: str
    favorite: bool


class RetentionConfigureRequest(BaseModel):
    """定期清理配置请求"""
    enabled: bool
    retain_days: int = Field(ge=1, le=3650)
```

`from pydantic import BaseModel` 改为 `from pydantic import BaseModel, Field`。

`GET /records`（192-242 行）加参数并传递：

```python
    favorite: bool = Query(None, description="按收藏状态过滤（与 status 叠加）"),
```

```python
        records = scheduler.history.get_all(status_filter, favorite=favorite)
```

新路由追加到 `batch_delete_files` 之后：

```python
@router.post("/record/favorite")
async def set_record_favorite(request: FavoriteRequest):
    """切换记录收藏（反向保留豁免标记）"""
    scheduler = get_scheduler()
    if not scheduler.history.set_favorite(request.key, request.favorite):
        raise HTTPException(status_code=404, detail=f"未找到记录: {request.key}")
    return {"success": True, "key": request.key, "favorite": request.favorite}


@router.get("/retention")
async def get_retention_status():
    """定期清理当前配置与状态"""
    cfg = Cfg().retention
    cleaner = get_retention_cleaner()
    expired = sum(1 for r in get_scheduler().history.get_all('success')
                  if is_expired(r, cfg.retain_days))
    status = cleaner.get_status()
    return {
        "success": True,
        "config": {"enabled": cfg.enabled, "retain_days": cfg.retain_days},
        "last_cleanup_time": status['last_cleanup_time'],
        "cleanup_count": status['cleanup_count'],
        "expired_count": expired,
    }


@router.get("/retention/preview")
async def get_retention_preview():
    """未收藏成功记录的到期预览（remaining_days<0 即已到期）"""
    cfg = Cfg().retention
    now = datetime.now()
    items = []
    for r in get_scheduler().history.get_all('success', favorite=False):
        ref = r.success_at or r.last_attempt
        try:
            age = (now - datetime.fromisoformat(ref)).total_seconds() / 86400
        except (ValueError, TypeError):
            continue
        items.append({
            "key": r.dvdid or r.cid, "dvdid": r.dvdid, "success_at": ref,
            "age_days": round(age, 2),
            "remaining_days": round(cfg.retain_days - age, 2),
            "size_bytes": r.size_bytes,
        })
    items.sort(key=lambda x: x['remaining_days'])
    return {"success": True, "items": items}


@router.post("/retention/configure")
async def configure_retention(request: RetentionConfigureRequest):
    """配置定期清理：持久化 + 清理线程即时起停"""
    cleaner = get_retention_cleaner()
    cleaner.configure(enabled=request.enabled, retain_days=request.retain_days)
    save_retention_config_to_file(enabled=request.enabled,
                                  retain_days=request.retain_days)
    if request.enabled:
        cleaner.start()
    else:
        cleaner.stop()
    return {
        "success": True,
        "message": "定期清理配置已更新并保存",
        "status": cleaner.get_status(),
    }


@router.post("/retention/run")
async def run_retention_now():
    """手动立即执行一轮清理"""
    scheduler = get_scheduler()
    report = run_cleanup_once(
        history=scheduler.history,
        execution_logs=scheduler.execution_logs,
        deletion_log=scheduler.deletion_log,
        retain_days=Cfg().retention.retain_days)
    return {"success": True, "report": report}


@router.get("/deletions")
async def get_deletions(
    page: int = Query(1, ge=1),
    page_size: int = Query(20, ge=1, le=100),
    search: str = Query(None),
):
    """删除台账分页查询"""
    scheduler = get_scheduler()
    return {
        "success": True,
        **scheduler.deletion_log.get_logs(page=page, page_size=page_size, search=search),
        "statistics": scheduler.deletion_log.get_statistics(),
    }


@router.post("/deletions/clear")
async def clear_deletions():
    """清空删除台账"""
    get_scheduler().deletion_log.clear_logs()
    return {"success": True, "message": "已清空删除台账"}
```

最后重构 `batch_delete_files`（280-365 行）：快照部分不变，删除段（314-341 行的输出目录/源文件双层循环）整体替换为：

```python
        result = delete_record_files(record)
        deleted_files = result['deleted_files']
        deleted_dir = result['deleted_dir']
        errors = list(result['warnings'])

        scheduler.deletion_log.add_entry(
            dvdid=record.dvdid, cid=record.cid, trigger='manual',
            files=deleted_files, output_dir=deleted_dir,
            freed_bytes=result['freed_bytes'], warnings=errors)
```

快照对象需要补 dvdid/cid 字段才能写台账——把 `ScanResultSnapshot.__init__` 扩为：

```python
class ScanResultSnapshot:
    """Read-only snapshot of a ScanResult for batch operations"""
    def __init__(self, status, output_dir, files, dvdid='', cid=None):
        self.status = status
        self.output_dir = output_dir
        self.files = files
        self.dvdid = dvdid
        self.cid = cid
```

构造处相应传 `dvdid=record.dvdid, cid=record.cid`（锁内快照循环里 `record = scheduler.history.records.get(key)` 已有原始记录可取）。响应结构保持原有 `deleted_source_files`/`deleted_output_dir`/`warnings` 键并追加 `freed_bytes`：

```python
        results.append({
            "key": key,
            "success": True,
            "deleted_source_files": deleted_files,
            "deleted_output_dir": deleted_dir,
            "freed_bytes": result['freed_bytes'],
            **({"warnings": errors} if errors else {}),
        })
```

（原实现 warning/无-warning 两个分支合并为上面一个，保持响应键兼容。）

- [ ] **Step 4: 跑测试确认通过**

Run: `AVRADAR_CONFIG=config.yml uv run pytest unittest/test_retention_api.py unittest/test_webui_auth.py -v`
Expected: 全部 PASS

- [ ] **Step 5: 提交**

```bash
git add avradar/api/scheduler.py unittest/test_retention_api.py
git commit -m "feat(api): favorite toggle, retention status/preview/configure/run, deletion ledger routes

Co-Authored-By: Claude Code <noreply@anthropic.com>"
```

---

### Task 7: server lifespan 接线（清理线程随配置起停）

**Files:**
- Modify: `avradar/server.py:29-67`（lifespan）
- Test: `unittest/test_retention_api.py`（追加接线用例）

**Interfaces:**
- Consumes: `get_retention_cleaner`
- Produces: 进程启动即按 `cfg.retention` 配置清理器并按需 start；关闭时 stop

- [ ] **Step 1: 写失败测试**（追加到 `unittest/test_retention_api.py`）

```python
def test_lifespan_configures_cleaner():
    """server 启动时清理器按配置初始化（默认关闭 → 不启动线程）"""
    from avradar.server import app
    from avradar.scheduler.retention import get_retention_cleaner
    cleaner = get_retention_cleaner()
    cleaner.configure(enabled=True, retain_days=999)   # 哨兵：lifespan 必须把它重置回配置值
    with TestClient(app) as c:      # with 块触发 lifespan
        assert c.get('/api/scheduler/retention').status_code == 200
    # data/config.yml 无 retention 段 → 默认 关闭/7 天；enabled False → start() 不起线程
    assert cleaner.enabled is False and cleaner.retain_days == 7
    cleaner.stop()
```

- [ ] **Step 2: 跑测试确认失败**

Run: `AVRADAR_CONFIG=config.yml uv run pytest unittest/test_retention_api.py -v -k lifespan`
Expected: FAIL — `cleaner.retain_days` 仍为哨兵 999（lifespan 尚未 configure 清理器）

- [ ] **Step 3: 实现**

`avradar/server.py` 头部（17 行 scheduler 导入旁）加：

```python
from avradar.scheduler.retention import get_retention_cleaner
```

lifespan 内、scheduler 配置块（48-61 行）之后加：

```python
    # 定期清理（反向保留）：独立于定时扫描的守护线程
    try:
        cleaner = get_retention_cleaner()
        if hasattr(cfg, 'retention') and cfg.retention:
            cleaner.configure(
                enabled=cfg.retention.enabled,
                retain_days=cfg.retention.retain_days
            )
            if cfg.retention.enabled:
                cleaner.start()
                logger.info(f"定期清理已启用，保留 {cfg.retention.retain_days} 天")
    except Exception as e:
        logger.warning(f"加载定期清理配置失败: {e}")
```

`yield` 之后的清理段（66 行 `scheduler.stop()` 旁）加：

```python
    get_retention_cleaner().stop()
```

注意：`cfg` 变量在现有 try 块内定义；若该 try 失败 cfg 可能未定义——把上面代码放进自己的 try 内并重新 `cfg = Cfg()`（照 scheduler 块之前的 `cfg = Cfg()` 模式，稳妥起见独立取一次）。

- [ ] **Step 4: 跑测试确认通过 + 回归**

Run: `AVRADAR_CONFIG=config.yml uv run pytest unittest/test_retention_api.py unittest/test_webui_auth.py -v`
Expected: 全部 PASS

- [ ] **Step 5: 提交**

```bash
git add avradar/server.py unittest/test_retention_api.py
git commit -m "feat(server): wire retention cleaner lifecycle into app lifespan

Co-Authored-By: Claude Code <noreply@anthropic.com>"
```

---

### Task 8: 前端 api.js + 影片库「删除日志」tab + cleanup 徽章

**Files:**
- Modify: `avradar/webui/js/api.js`（scheduler 组追加 8 个方法）
- Modify: `avradar/webui/js/pages/library.js`（第三 tab + 徽章）
- Modify: `avradar/webui/css/pages.css`（删除日志行样式）

**Interfaces:**
- Consumes: Task 6 的全部端点
- Produces（供 Task 9/10 及本任务使用的 JS API）:
  - `api.scheduler.favorite(key, favorite)`、`api.scheduler.retentionStatus()`、`api.scheduler.retentionPreview()`、`api.scheduler.retentionConfigure(cfg)`、`api.scheduler.retentionRun()`、`api.scheduler.deletions(page, pageSize, search)`、`api.scheduler.deletionsClear()`
  - `api.scheduler.records(status, page, pageSize, search, favorite)`（第 5 参新 增，缺省 null 不发送）

- [ ] **Step 1: api.js 扩展**

`scheduler` 组内（`backfillOutputDir` 之后）追加：

```js
        /** POST /scheduler/record/favorite 切换收藏（body: {key, favorite}） */
        favorite: (key, favorite) => request('POST', '/scheduler/record/favorite', { key, favorite }),
        /** GET /scheduler/retention 清理配置与状态（expired_count 等） */
        retentionStatus: () => request('GET', '/scheduler/retention'),
        /** GET /scheduler/retention/preview 到期预览（items 含 remaining_days/size_bytes） */
        retentionPreview: () => request('GET', '/scheduler/retention/preview'),
        /** POST /scheduler/retention/configure 更新清理配置并即时起停线程 */
        retentionConfigure: (cfg) => request('POST', '/scheduler/retention/configure', cfg),
        /** POST /scheduler/retention/run 手动立即清理一轮，直出报告 */
        retentionRun: () => request('POST', '/scheduler/retention/run'),
        /** GET /scheduler/deletions 删除台账分页（含 statistics 累计释放） */
        deletions: (page = 1, pageSize = 20, search = null) => {
            let url = `/scheduler/deletions?page=${page}&page_size=${pageSize}`;
            if (search) url += `&search=${encodeURIComponent(search)}`;
            return request('GET', url);
        },
        /** POST /scheduler/deletions/clear 清空删除台账 */
        deletionsClear: () => request('POST', '/scheduler/deletions/clear'),
```

`records` 方法签名改为（URL 追加 favorite 参数）：

```js
        records: (status = 'all', page = 1, pageSize = 50, search = null, favorite = null) => {
            let url = `/scheduler/records?status=${status}&page=${page}&page_size=${pageSize}`;
            if (search) url += `&search=${encodeURIComponent(search)}`;
            if (favorite !== null) url += `&favorite=${favorite}`;
            return request('GET', url);
        },
```

- [ ] **Step 2: library.js 第三 tab**

按任务历史 tab 的既有模式（懒加载 + 脏标记 + 独立分页 + 渲染代数）扩展：

1. 文件头注释的 tab 说明补一行「删除日志」。
2. `PAGE_TABS` 加 `{ id: 'deletions', label: '删除日志' }`。
3. 模块状态区追加（放在历史 tab 状态旁）：

```js
// ---- 删除日志 tab 独立状态（照任务历史 tab 模式） ----
let delLoaded = false;
let delDirty = false;
let delPage = 1;
let delTotal = 0;
let delTotalPages = 1;
let delLogs = [];
let delGen = 0;
let delSearchText = '';
let delSearchTimer = null;
let delBusy = false;           // 清空台账防重入
```

4. `mount()` 重置块（`histExpanded = null;` 附近）追加：

```js
    delLoaded = false;
    delDirty = false;
    delPage = 1;
    delTotal = 0;
    delTotalPages = 1;
    delSearchText = '';
    delGen++;
```

`unmount()` 追加（`clearTimeout(searchTimer)` 与 `histGen++;` 之间）：

```js
    clearTimeout(delSearchTimer);
    delSearchTimer = null;
    delGen++;
```
5. `buildSkeleton()` 的历史视图后追加第三视图并纳入返回容器：

```js
    // 4. 视图 C：删除日志（搜索 + 累计释放 + 行列表 + 分页器；初始隐藏，切入懒加载）
    ui.delSearchInput = el('input', {
        type: 'search', className: 'lib-search', placeholder: '搜索番号',
        oninput: onDelSearchInput,
    });
    ui.delSummary = el('span', { className: 'lib-del-summary' }, '');
    ui.delClearBtn = el('button', { className: 'btn danger', onClick: confirmClearDeletions }, '清空台账');
    ui.delListBox = el('div', { className: 'lib-hist-list' },
        el('div', { className: 'empty-state' }, '加载删除日志…'));
    ui.delPager = el('div', { className: 'lib-pager' });
    ui.deletionsView = el('div', { className: 'lib-view', hidden: true },
        el('div', { className: 'lib-toolbar' }, ui.delSearchInput, ui.delSummary, ui.delClearBtn),
        ui.delListBox,
        ui.delPager);
```

`switchTab` 整体替换为三视图互斥版本：

```js
function switchTab(id) {
    if (!PAGE_TABS.some(t => t.id === id) || activePageTab === id) return;
    activePageTab = id;
    renderPageTabs();
    if (!ui) return;
    for (const t of PAGE_TABS) {
        const view = { records: ui.recordsView, history: ui.historyView, deletions: ui.deletionsView }[t.id];
        if (view) view.hidden = t.id !== activePageTab;
    }
    if (activePageTab === 'history' && (!histLoaded || histDirty)) refreshHistory();
    if (activePageTab === 'deletions' && (!delLoaded || delDirty)) refreshDeletions();
    if (activePageTab === 'records' && recordsDirty) {
        recordsDirty = false;
        refresh();
    }
}
```

（原 records 脏重载分支语义保留：切回 records 时若脏则刷新。）

`onProgress` 终态分支（`if (histLoaded) histDirty = true;` 旁）追加一行：

```js
        if (delLoaded) delDirty = true;
```

6. 数据加载与渲染（照 `refreshHistory`/`renderHistLogs`/`logRow` 模式新写）：

```js
async function refreshDeletions() {
    if (!ui) return;
    const gen = ++delGen;
    ui.delListBox.replaceChildren(el('div', { className: 'empty-state' }, '加载删除日志…'));
    let data;
    try {
        data = await api.scheduler.deletions(delPage, HIST_PAGE_SIZE, delSearchText || null);
    } catch (e) {
        if (!ui || gen !== delGen) return;
        ui.delListBox.replaceChildren(el('div', { className: 'empty-state' },
            '删除日志加载失败：' + api.errText(e)));
        return;
    }
    if (!ui || gen !== delGen) return;
    delLoaded = true;
    delDirty = false;
    delLogs = data?.logs || [];
    const pg = data?.pagination || {};
    delTotal = pg.total || 0;
    delTotalPages = Math.max(1, pg.total_pages || 1);
    if (delPage > delTotalPages) { delPage = delTotalPages; refreshDeletions(); return; }
    const freed = data?.statistics?.total_freed_bytes || 0;
    ui.delSummary.replaceChildren(`累计释放 ${fmtBytes(freed)}`);
    renderDelLogs(delLogs);
    renderDelPager();
}

function renderDelLogs(logs) {
    if (!ui) return;
    if (!logs.length) {
        ui.delListBox.replaceChildren(el('div', { className: 'empty-state' },
            delSearchText ? `没有匹配「${delSearchText}」的删除记录` : '暂无删除记录'));
        return;
    }
    ui.delListBox.replaceChildren(...logs.map(delRow));
}

/** 单条删除记录行：番号 + 时间 + 触发徽章 + 释放大小 */
function delRow(entry) {
    const trigger = entry.trigger === 'cleanup'
        ? { cls: 'accent', text: '自动清理' }
        : { cls: 'skip', text: '手动' };
    const key = entry.dvdid || entry.cid || '未知番号';
    return el('div', { className: 'lib-hist-item' },
        el('div', { className: 'lib-hist-row' },
            el('span', { className: `badge ${trigger.cls}` }, trigger.text),
            el('span', { className: 'lib-num' }, key),
            el('span', { className: 'lib-hist-time' }, fmt.datetime(entry.deleted_at)),
            el('span', { className: 'lib-hist-counts' },
                el('span', {}, `文件 ${entry.files?.length || 0} 个`),
                el('span', { className: 'ok-num' }, fmtBytes(entry.freed_bytes || 0))),
            entry.warnings?.length
                ? el('span', { className: 'badge fail' }, `警告 ${entry.warnings.length}`)
                : null));
}

function renderDelPager() {
    if (!ui) return;
    ui.delPager.replaceChildren(
        el('button', { className: 'btn', disabled: delPage <= 1 ? '' : null,
            onClick: () => goDelPage(delPage - 1) }, '上一页'),
        el('span', { className: 'lib-pager-info' },
            delTotal ? `第 ${delPage} / ${delTotalPages} 页 · 共 ${delTotal} 条` : '共 0 条'),
        el('button', { className: 'btn', disabled: delPage >= delTotalPages ? '' : null,
            onClick: () => goDelPage(delPage + 1) }, '下一页'));
}

function goDelPage(p) {
    const target = Math.min(Math.max(1, p), delTotalPages);
    if (target === delPage) return;
    delPage = target;
    refreshDeletions();
}

function onDelSearchInput(e) {
    clearTimeout(delSearchTimer);
    const value = e.target.value;
    delSearchTimer = setTimeout(() => {
        const text = value.trim();
        if (text === delSearchText) return;
        delSearchText = text;
        delPage = 1;
        refreshDeletions();
    }, SEARCH_DEBOUNCE_MS);
}

function confirmClearDeletions() {
    if (!ui || delBusy) return;
    openModal({
        title: '清空删除台账',
        body: el('div', {},
            el('p', {}, '将删除全部删除审计记录，此操作不可撤销。'),
            el('p', { className: 'lib-batch-note' }, '影片文件不受影响；仅清空追溯记录。')),
        actions: [
            { label: '取消' },
            { label: '清空', className: 'danger', onClick: () => { doClearDeletions(); } },
        ],
    });
}

async function doClearDeletions() {
    if (!ui || delBusy) return;
    const mg = mountGen;
    delBusy = true;
    try {
        await api.scheduler.deletionsClear();
        if (!ui || mg !== mountGen) return;
        toast('已清空删除台账', 'success');
        delPage = 1;
        refreshDeletions();
    } catch (e) {
        if (!ui || mg !== mountGen) return;
        toast('清空失败：' + api.errText(e), 'error');
    } finally {
        if (ui && mg === mountGen) delBusy = false;
    }
}
```

7. `fmtBytes` 工具函数（放文件底工具区）：

```js
/** 字节数 → 可读大小（<1MB 保留整数 KB；否则两位小数 GB/MB） */
function fmtBytes(n) {
    const v = Number(n) || 0;
    if (v < 1024 * 1024) return `${(v / 1024).toFixed(0)} KB`;
    if (v < 1024 ** 3) return `${(v / 1024 ** 2).toFixed(1)} MB`;
    return `${(v / 1024 ** 3).toFixed(2)} GB`;
}
```

8. cleanup 徽章：`logRow` 内触发徽章的 `manual` 三元改为查表：

```js
const TRIGGER_BADGES = {
    manual: { cls: 'accent', text: '手动' },
    scheduled: { cls: 'skip', text: '定时' },
    cleanup: { cls: 'ok', text: '清理' },
};
```

`logRow` 内 `const trig = TRIGGER_BADGES[log.trigger_type] || { cls: 'skip', text: log.trigger_type || '未知' };`，徽章处用 `trig`；`histDetailContent` 的"触发方式"行同步用 `trig.text`。

- [ ] **Step 3: pages.css 追加样式**

在 lib-hist 相关样式块附近追加：

```css
.lib-del-summary {
    color: var(--text-muted);
    font-size: 0.85rem;
    align-self: center;
}
```

（行结构复用 `.lib-hist-item`/`.lib-hist-row`，无需新布局类。）

- [ ] **Step 4: 语法校验**

```bash
cp avradar/webui/js/api.js /tmp/api.check.mjs && node --check /tmp/api.check.mjs
cp avradar/webui/js/pages/library.js /tmp/library.check.mjs && node --check /tmp/library.check.mjs
node unittest/js/yaml.test.mjs
```

Expected: 两个 `--check` 无输出（通过）；yaml 测试 PASS

- [ ] **Step 5: 提交**

```bash
git add avradar/webui/js/api.js avradar/webui/js/pages/library.js avradar/webui/css/pages.css
git commit -m "feat(webui): deletion ledger tab + cleanup trigger badge

Co-Authored-By: Claude Code <noreply@anthropic.com>"
```

---

### Task 9: 前端 星标 + 已收藏筛选 + 批量收藏

**Files:**
- Modify: `avradar/webui/js/pages/library.js`
- Modify: `avradar/webui/css/pages.css`

**Interfaces:**
- Consumes: `api.scheduler.favorite`、`api.scheduler.records` 第 5 参、Task 6 `GET /records?favorite=`
- Produces: 卡片星标交互（Task 10 的到期提示挂在同一卡片头部）

- [ ] **Step 1: 星标按钮（recordCard）**

`recordCard` 的 `lib-head` 内、状态徽章之后插入：

```js
    const favBtn = el('button', {
        className: `lib-star${r.favorite ? ' fav' : ''}`,
        title: r.favorite ? '取消收藏（将恢复到期清理）' : '收藏（永久保留）',
        'aria-pressed': String(!!r.favorite),
        onClick: e => toggleFavorite(r, e.currentTarget),
    }, r.favorite ? '★' : '☆');
```

`lib-head` 子节点顺序：`番号、badge、favBtn、重试按钮`。

- [ ] **Step 2: 切换逻辑（局部更新，免整页重渲）**

```js
async function toggleFavorite(r, btn) {
    const key = r.dvdid || r.cid;
    if (!key || !ui) return;
    const next = !r.favorite;
    const mg = mountGen;
    btn.disabled = true;
    try {
        await api.scheduler.favorite(key, next);
        if (!ui || mg !== mountGen) return;
        r.favorite = next;                       // 页内记录对象同步，翻页前保持一致
        btn.textContent = next ? '★' : '☆';
        btn.classList.toggle('fav', next);
        btn.setAttribute('aria-pressed', String(next));
        btn.title = next ? '取消收藏（将恢复到期清理）' : '收藏（永久保留）';
        // 卡片上的到期提示随之显隐（Task 10 提供 hintEl；本任务先留空调用点）
        syncExpiryHint(r);
        if (stats && Number.isFinite(stats.favorite)) {
            stats.favorite = Math.max(0, (stats.favorite || 0) + (next ? 1 : -1));
            renderStatusTabs();
        }
    } catch (e) {
        if (!ui || mg !== mountGen) return;
        toast('收藏操作失败：' + api.errText(e), 'error');
    } finally {
        if (btn.isConnected) btn.disabled = false;
    }
}

/** 到期提示局部刷新（Task 10 实现；先定义占位以保持调用点稳定） */
function syncExpiryHint() { /* Task 10 填充 */ }
```

- [ ] **Step 3: 「已收藏」筛选 tab**

`STATUS_TABS` 追加 `{ id: 'favorite', label: '已收藏' }`；`renderStatusTabs` 计数取值 `stats[t.id === 'all' ? 'total' : t.id]` 已天然覆盖（后端 statistics 新增 favorite 键）。`refresh()` 内请求改为：

```js
    const isFav = statusFilter === 'favorite';
    data = await api.scheduler.records(
        isFav ? 'all' : statusFilter, page, PAGE_SIZE, searchText || null,
        isFav ? true : null);
```

（favorite 与 status 筛选互斥：点「已收藏」即 statusFilter='favorite'，点回任一状态 tab 自动取消收藏过滤——单状态变量天然互斥。）

- [ ] **Step 4: 批量收藏/取消收藏（batch bar）**

`renderBatchBar` 的 `lib-batch-actions` 内、删除文件按钮前插入两个按钮：

```js
            el('button', {
                className: 'btn', onClick: () => batchFavorite(true), disabled: busy ? '' : null,
            }, '收藏所选'),
            el('button', {
                className: 'btn', onClick: () => batchFavorite(false), disabled: busy ? '' : null,
            }, '取消收藏'),
```

```js
/** 批量收藏/取消收藏（任意状态可选；聚合成功/失败 toast 后刷新） */
async function batchFavorite(fav) {
    if (busy || !selected.size) return;
    const mg = mountGen;
    busy = true;
    renderBatchBar();
    const keys = [...selected];
    let ok = 0, fail = 0;
    for (const key of keys) {
        try {
            await api.scheduler.favorite(key, fav);
            ok += 1;
        } catch {
            fail += 1;
        }
        if (!ui || mg !== mountGen) return;
    }
    toast(fail ? `收藏操作完成：成功 ${ok}，失败 ${fail}` : `已${fav ? '收藏' : '取消收藏'} ${ok} 条记录`,
        fail ? 'warning' : 'success');
    busy = false;
    refresh();
}
```

- [ ] **Step 5: pages.css 星标样式**

```css
.lib-star {
    background: none;
    border: none;
    cursor: pointer;
    font-size: 1.1rem;
    line-height: 1;
    padding: 2px 4px;
    color: var(--text-muted);
    transition: color 0.15s ease, transform 0.1s ease;
}
.lib-star:hover { transform: scale(1.2); }
.lib-star.fav { color: var(--accent, #e0a832); }
.lib-star:disabled { opacity: 0.5; cursor: wait; }
```

（`--accent` 若 tokens.css 未定义则用注释里的回退值写法如上；实现时先查 `avradar/webui/css/tokens.css` 确认变量名，存在就删掉回退。）

- [ ] **Step 6: 语法校验 + 提交**

```bash
cp avradar/webui/js/pages/library.js /tmp/library.check.mjs && node --check /tmp/library.check.mjs
git add avradar/webui/js/pages/library.js avradar/webui/css/pages.css
git commit -m "feat(webui): record favorite star, filter tab, batch favorite

Co-Authored-By: Claude Code <noreply@anthropic.com>"
```

---

### Task 10: 前端 大小显示 + 到期提示 + 视频库总量

**Files:**
- Modify: `avradar/webui/js/pages/library.js`

**Interfaces:**
- Consumes: `records` 响应的 `size_bytes`/`success_at`/`favorite` 字段、statistics 的 `total_size`、`api.scheduler.retentionStatus()`
- Produces: `syncExpiryHint(r)` 真实现（Task 9 占位填充）、`ensureRetentionInfo()` 缓存取数、工具条总量行

- [ ] **Step 1: retention 信息缓存（进程内一次）**

模块状态区加 `let retentionInfo = null;`（unmount 不清——配置级信息，跨页缓存合理；页面重新 mount 后 `refresh()` 会再取）。

```js
/** 取清理配置（进程内缓存一次；失败按功能关闭渲染） */
async function ensureRetentionInfo() {
    if (retentionInfo) return retentionInfo;
    try {
        const d = await api.scheduler.retentionStatus();
        retentionInfo = d?.config || null;
    } catch {
        retentionInfo = null;
    }
    return retentionInfo;
}
```

注意失败时返回 null 且下次重试；`if (retentionInfo)` 缓存命中条件对 `{enabled:false}` 对象也为真（对象非空恒真），失败与未取过都重试——可接受。

- [ ] **Step 2: refresh() 内并行取数并下发**

`refresh()` 里 `const pattern = await coverPattern();` 旁加：

```js
    await ensureRetentionInfo();
    if (!ui || gen !== recordsGen) return;
```

`renderRecords(records, cgen, pattern)` 调用保持签名（retentionInfo 走模块变量）。

- [ ] **Step 3: 卡片大小 + 到期提示（recordCard）**

`lib-meta` 行内追加大小（成功且有统计时）：

```js
            el('div', { className: 'lib-meta' },
                isSuccess && r.size_bytes > 0
                    ? el('span', { className: 'lib-size' }, fmtBytes(r.size_bytes)) : null,
                el('span', {}, `尝试 ${r.attempt_count ?? 0} 次`),
                ...),
```

到期提示节点（`lib-head` 的 favBtn 之后、meta 之前均可——放头部行尾）：

```js
    const hintEl = el('span', { className: 'lib-expiry-hint', hidden: true });
    if (key) expiryHints.set(key, hintEl);   // 模块级 Map：syncExpiryHint 局部刷新用
```

渲染时调用 `applyExpiryHint(r, hintEl)`（新函数，逻辑与 `syncExpiryHint` 共用）：

```js
/** 到期提示：功能开启且未收藏的成功卡显示剩余天数；其余隐藏 */
function applyExpiryHint(r, hintEl) {
    if (!hintEl) return;
    const info = retentionInfo;
    if (!info?.enabled || !r || r.favorite || r.status !== 'success' || !r.success_at) {
        hintEl.hidden = true;
        return;
    }
    const ageDays = (Date.now() - new Date(r.success_at).getTime()) / 86400000;
    if (!Number.isFinite(ageDays)) { hintEl.hidden = true; return; }
    const remaining = info.retain_days - ageDays;
    if (remaining <= 0) {
        hintEl.textContent = '已到期';
        hintEl.classList.add('due');
    } else {
        hintEl.textContent = `${Math.ceil(remaining)} 天后清理`;
        hintEl.classList.remove('due');
    }
    hintEl.hidden = false;
}

function syncExpiryHint(r) {
    const key = r?.dvdid || r?.cid;
    const hintEl = key ? expiryHints.get(key) : null;
    if (hintEl) applyExpiryHint(r, hintEl);
}
```

（删除 Task 9 的占位 `syncExpiryHint`，以本实现为准；`recordCard` 构造时 `applyExpiryHint(r, hintEl)` 初次填充；模块状态区加 `let expiryHints = new Map();` 并在 `renderRecords` 重建时随 `cardEls` 一起重建、`unmount` 清空。）

- [ ] **Step 4: 工具条总量行**

`recordsView` 骨架：`ui.summary = el('div', { className: 'lib-summary', hidden: true });` 插在 `ui.batchBar` 之前；`refresh()` 末尾（`renderBatchBar()` 后）：

```js
    renderSummary();

function renderSummary() {
    if (!ui || !stats) return;
    const successCount = stats.success || 0;
    const size = stats.total_size || 0;
    ui.summary.hidden = !(successCount || size);
    if (successCount || size) {
        ui.summary.replaceChildren(
            `已整理 ${successCount} 部`,
            size ? el('span', {}, ` · 总占用 ${fmtBytes(size)}`) : null,
            stats.favorite ? el('span', {}, ` · 收藏 ${stats.favorite}`) : null);
    }
}
```

- [ ] **Step 5: pages.css 补样式**

```css
.lib-summary {
    color: var(--text-muted);
    font-size: 0.85rem;
    padding: 0 2px 6px;
}
.lib-expiry-hint {
    font-size: 0.75rem;
    color: var(--text-muted);
    border: 1px solid var(--border-color, rgba(128, 128, 128, 0.4));
    border-radius: 999px;
    padding: 1px 8px;
    white-space: nowrap;
}
.lib-expiry-hint.due { color: var(--danger, #e05555); border-color: currentColor; }
.lib-size { color: var(--text-muted); }
```

（同 Task 9：先查 tokens.css 实际变量名再定稿，存在即去掉回退字面量。）

- [ ] **Step 6: 语法校验 + 提交**

```bash
cp avradar/webui/js/pages/library.js /tmp/library.check.mjs && node --check /tmp/library.check.mjs
git add avradar/webui/js/pages/library.js avradar/webui/css/pages.css
git commit -m "feat(webui): per-record size, library occupancy, retention countdown hints

Co-Authored-By: Claude Code <noreply@anthropic.com>"
```

---

### Task 11: 前端 设置页「定期清理」区块

**Files:**
- Modify: `avradar/webui/js/pages/settings.js`

**Interfaces:**
- Consumes: `api.scheduler.retentionConfigure`、`GET /config` 的 `retention` 段、`api.scheduler.retentionPreview`
- Produces: 设置页表单可编辑 `retention.enabled` / `retention.retain_days`，保存走 PUT /config + POST /scheduler/retention/configure（照 scheduler 组模式）

- [ ] **Step 1: 新分组卡片**

`buildGroupScheduler()` 函数后新增，并插入 `buildSkeleton()` 的 `ui.groupsBox`（`buildGroupScheduler(),` 之后）：

```js
function buildGroupRetention() {
    return el('section', { className: 'card st-group' },
        el('h2', {}, '定期清理'),
        fieldRow('retention.enabled', '启用定期清理', checkRow('retention.enabled'),
            '到期未收藏的记录将自动删除源文件与整理后数据；收藏（影片库星标）的内容永久豁免'),
        fieldRow('retention.retain_days', '保留天数',
            ctl('retention.retain_days', el('input', {
                type: 'number', className: 'st-input', min: 1, step: 1,
            })),
            '未收藏内容自刮削成功起保留的天数（不小于 1）；删除动作记入删除台账可追溯'));
}
```

- [ ] **Step 2: 基线 / 回填 / 收集**

`applyConfig` 的 `baseline` 对象（`sched_retry` 行后）加：

```js
        ret_enabled: !!cfg.retention?.enabled,
        ret_days: Number.isFinite(Number(cfg.retention?.retain_days))
            ? Number(cfg.retention.retain_days) : 7,
```

`fillForm()` 加：

```js
    ui.f['retention.enabled'].ctrl.checked = baseline.ret_enabled;
    v('retention.retain_days', String(baseline.ret_days));
```

`collect()` 加：

```js
        ret_enabled: ui.f['retention.enabled'].ctrl.checked,
        ret_days: Number(val('retention.retain_days')),
```

- [ ] **Step 3: 校验**

`fieldError` 的 switch 加：

```js
        case 'retention.retain_days': {
            const n = Number(v);
            return v.trim() !== '' && Number.isInteger(n) && n >= 1 ? null : '须为不小于 1 的整数';
        }
```

- [ ] **Step 4: 保存流**

`saveForm()` 内 `schedChanged` 旁加：

```js
    const retChanged = cur.ret_enabled !== baseline.ret_enabled
        || cur.ret_days !== baseline.ret_days;
```

`payload` 的 `scheduler` 键后加：

```js
        retention: {
            enabled: cur.ret_enabled,
            retain_days: cur.ret_days,
        },
```

`schedChanged` 的 configure 调用块后加（同一 try/catch 风格）：

```js
        if (retChanged) {
            // 清理线程即时起停（端点同时幂等回写文件）
            try {
                await api.scheduler.retentionConfigure({
                    enabled: cur.ret_enabled,
                    retain_days: cur.ret_days,
                });
            } catch (e) {
                toast('配置已保存，但同步定期清理失败：' + api.errText(e), 'warning');
            }
        }
```

- [ ] **Step 5: 预览提示行**

分组卡片头部（h2 之后）插 `ui.retPreview = el('div', { className: 'st-hint' }, '')`；`load()` 成功后异步填充：

```js
async function refreshRetentionPolicyHint() {
    if (!ui?.retPreview) return;
    try {
        const d = await api.scheduler.retentionPreview();
        if (!ui?.retPreview?.isConnected) return;
        const expired = (d?.items || []).filter(i => i.remaining_days <= 0);
        if (!expired.length) {
            ui.retPreview.replaceChildren('当前没有已到期待清理的记录');
            return;
        }
        const freed = expired.reduce((s, i) => s + (i.size_bytes || 0), 0);
        ui.retPreview.replaceChildren(
            `已到期 ${expired.length} 条，启用后下一轮将释放约 ${fmtHintBytes(freed)}`);
    } catch {
        ui.retPreview?.replaceChildren('');
    }
}
```

`fmtHintBytes` 为 settings.js 内自持的小函数（零构建前端无跨页共享模块约束，照 `fmt.datetime` 各页自持的先例），放文件底工具区：

```js
/** 字节数 → 可读大小（与影片库页 fmtBytes 同口径） */
function fmtHintBytes(n) {
    const v = Number(n) || 0;
    if (v < 1024 * 1024) return `${(v / 1024).toFixed(0)} KB`;
    if (v < 1024 ** 3) return `${(v / 1024 ** 2).toFixed(1)} MB`;
    return `${(v / 1024 ** 3).toFixed(2)} GB`;
}
```

`load()` 的 `applyConfig(data?.config || {})` 后调用 `refreshRetentionPolicyHint();`。

- [ ] **Step 6: 语法校验 + 提交**

```bash
cp avradar/webui/js/pages/settings.js /tmp/settings.check.mjs && node --check /tmp/settings.check.mjs
git add avradar/webui/js/pages/settings.js
git commit -m "feat(webui): retention settings group with expiry preview hint

Co-Authored-By: Claude Code <noreply@anthropic.com>"
```

---

### Task 12: CLAUDE.md 同步 + 全量回归 + 本地冒烟

**Files:**
- Modify: `CLAUDE.md`

**Interfaces:**
- Consumes: 全部前序任务
- Produces: 文档与仓库一致；全量测试绿

- [ ] **Step 1: CLAUDE.md 更新**

1. Package Layout 图中 `scheduler/` 行改为：

```
├── scheduler/             # scheduler.py(线程调度) + history.py(扫描历史+进度事件记录器+到期判定)
│                          # + logs.py(执行日志) + flow.py(定时扫描用例 run_scheduled_scan)
│                          # + retention.py(定期清理线程+用例) + deletion_log.py(删除台账)
│                          # + fsops.py(删除安全助手+共享删除核心 delete_record_files)
```

2. `api/` 行去掉 fsops 描述（改为 `# 路由`）。
3. Configuration 节加一行：`retention`: 定期清理（`enabled` 默认 false、`retain_days` 默认 7；收藏豁免，见 `scheduler/retention.py`）。
4. WebUI Architecture 前端说明：四页 SPA 描述中 library 页补「三页内 tab：影片记录/任务历史/删除日志；星标收藏与到期提示」。
5. Debugging Tips 或 Common Pitfalls 若无新坑则不加（不硬造）。

- [ ] **Step 2: 全量回归**

```bash
AVRADAR_CONFIG=config.yml uv run pytest unittest/ -m "not online and not exe"
uv run flake8 avradar/scheduler avradar/api --select=F
uv run flake8 avradar/ --select=F821
node unittest/js/yaml.test.mjs
for f in avradar/webui/js/api.js avradar/webui/js/pages/library.js avradar/webui/js/pages/settings.js; do cp "$f" /tmp/check.mjs && node --check /tmp/check.mjs; done
```

Expected: pytest 全绿；两个 flake8 零输出；yaml 测试通过；三个 `--check` 通过。

- [ ] **Step 3: 本地冒烟（手动，可选但推荐）**

```bash
AVRADAR_CONFIG=config.yml AVRADAR_DATA_DIR=$(mktemp -d) AVRADAR_WEBUI__PORT=18099 uv run python -m avradar.server
```

另开终端逐项验证（无 token 模式）：

```bash
curl -s localhost:18099/api/scheduler/retention
curl -s "localhost:18099/api/scheduler/retention/preview"
curl -s -X POST localhost:18099/api/scheduler/retention/configure -H 'Content-Type: application/json' -d '{"enabled": true, "retain_days": 7}'
curl -s -X POST localhost:18099/api/scheduler/retention/run
curl -s "localhost:18099/api/scheduler/deletions"
```

浏览器开 `http://localhost:18099`：影片库三 tab、星标切换、设置页定期清理区块保存后回显、卡删到期提示。检查完 Ctrl-C 停服。

- [ ] **Step 4: 提交**

```bash
git add CLAUDE.md
git commit -m "docs: retention cleanup feature in CLAUDE.md

Co-Authored-By: Claude Code <noreply@anthropic.com>"
```
