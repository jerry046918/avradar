# Batch Delete Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** Add batch file deletion to the WebUI刮削记录 page, allowing users to select successful records and delete both source videos and output directories.

**Architecture:** Add `output_dir` tracking to `ScanResult`, expose a batch-delete API endpoint, and add checkbox-based multi-select UI with a confirm dialog to the existing records page.

**Tech Stack:** Python/FastAPI (backend), Vanilla JS (frontend), threading.Lock (concurrency)

**Spec:** `docs/superpowers/specs/2026-04-20-batch-delete-design.md`

---

### Task 1: Add `output_dir` field and `update_output_dir` method to `ScanHistory`

**Files:**
- Modify: `javsp/scheduler.py:15-24` (ScanResult dataclass)
- Modify: `javsp/scheduler.py:188-310` (ScanHistory class)

- [ ] **Step 1: Add `output_dir` field to `ScanResult`**

In `javsp/scheduler.py`, add `output_dir: str = ""` after the `files` field in the `ScanResult` dataclass:

```python
@dataclass
class ScanResult:
    """扫描结果记录"""
    dvdid: str
    cid: Optional[str]
    files: List[str]
    status: str  # pending, success, failed
    last_attempt: str
    output_dir: str = ""      # 输出目录路径（放在所有无默认值字段之后，避免 TypeError）
    attempt_count: int = 0
    error_message: str = ""
```

- [ ] **Step 2: Add `threading.Lock` to `ScanHistory.__init__`**

In `ScanHistory.__init__`, add a lock before `self._load()`:

```python
def __init__(self, history_file: str = None):
    if history_file is None:
        history_file = os.environ.get('JAVSP_DATA_DIR', '/app/config') + '/scan_history.json'
    self.history_file = history_file
    self.records: Dict[str, ScanResult] = {}
    self._lock = threading.Lock()
    self._load()
```

- [ ] **Step 3: Wrap existing mutation methods with lock**

Wrap `add_pending`, `mark_success`, `mark_failed`, `delete_record`, `clear_all`, `clear_by_status`, `clear_success` with `with self._lock:`. Each method's body (excluding the `def` line) goes inside the lock. Example for `mark_success`:

```python
def mark_success(self, dvdid: str):
    with self._lock:
        key = dvdid
        if key in self.records:
            self.records[key].status = 'success'
            self.records[key].last_attempt = datetime.now().isoformat()
            self._save()
```

Apply the same pattern to the other 6 methods listed above.

- [ ] **Step 4: Add `update_output_dir` and `batch_remove_records` methods**

Add after `mark_failed`:

```python
def update_output_dir(self, key: str, output_dir: str):
    """更新记录的输出目录"""
    with self._lock:
        if key in self.records:
            self.records[key].output_dir = output_dir
            self._save()

def batch_remove_records(self, keys: List[str]):
    """批量删除记录，单次保存"""
    with self._lock:
        for key in keys:
            self.records.pop(key, None)
        self._save()
```

- [ ] **Step 5: Commit**

```bash
git add javsp/scheduler.py
git commit -m "feat: add output_dir field and thread safety to ScanHistory"
```

---

### Task 2: Write `output_dir` on scrape success

**Files:**
- Modify: `javsp/__main__.py:728-746` (RunNormalModeWithCallback, step 8 + completion callback)
- Modify: `javsp/task_manager.py:141-154` (progress_callback, movie_complete handler)
- Modify: `javsp/server.py:109-126` (history_callback, movie_complete handler)

- [ ] **Step 1: Include `save_dir` in `movie_complete` callback from `RunNormalModeWithCallback`**

In `javsp/__main__.py`, modify the success `movie_complete` callback (around line 742) to include `save_dir` when `move_files` is True:

```python
# 发送完成回调
callback_data = {
    "type": "movie_complete",
    "dvdid": movie_id,
    "success": True
}
if Cfg().summarizer.move_files and movie.save_dir:
    callback_data["save_dir"] = movie.save_dir
sync_send_callback(callback_data)
```

- [ ] **Step 2: Write `output_dir` in `task_manager.py` callback**

In `javsp/task_manager.py`, inside `progress_callback` where it handles `movie_complete` and `success` (around line 148), add `update_output_dir`:

```python
if dvdid:
    scheduler = get_scheduler()
    if success:
        scheduler.history.mark_success(dvdid)
        save_dir = progress_data.get("save_dir", "")
        if save_dir:
            scheduler.history.update_output_dir(dvdid, save_dir)
        logger.info(f"影片 {dvdid} 刮削成功，已记录")
```

- [ ] **Step 3: Write `output_dir` in `server.py` callback**

In `javsp/server.py`, inside `history_callback`, there are two branches that call `mark_success`:

**Branch 1** — "File exists" case (around line 118):
```python
if "File exists" in error or "file exists" in error.lower():
    scheduler.history.mark_success(dvdid)
    save_dir = data.get("save_dir", "")
    if save_dir:
        scheduler.history.update_output_dir(dvdid, save_dir)
    file_exists_count += 1
```

**Branch 2** — normal success case (around line 121):
```python
elif data.get("success", True):
    scheduler.history.mark_success(dvdid)
    save_dir = data.get("save_dir", "")
    if save_dir:
        scheduler.history.update_output_dir(dvdid, save_dir)
    success_count += 1
```

- [ ] **Step 4: Commit**

```bash
git add javsp/__main__.py javsp/task_manager.py javsp/server.py
git commit -m "feat: persist output_dir on scrape success"
```

---

### Task 3: Add batch delete API endpoint

**Files:**
- Modify: `javsp/api/scheduler.py:1-15` (imports)
- Modify: `javsp/api/scheduler.py:233-251` (after delete_record endpoint)

- [ ] **Step 1: Add `import shutil, pathlib` to imports**

At the top of `javsp/api/scheduler.py`, add to existing imports:

```python
import shutil
import pathlib
```

- [ ] **Step 2: Add request model**

After the existing `ClearRecordsRequest` class (line 73), add:

```python
class BatchDeleteFilesRequest(BaseModel):
    """批量删除文件请求"""
    keys: List[str]
```

Also add `List` to the typing import:

```python
from typing import Optional, List
```

- [ ] **Step 3: Add path validation helper**

Before the route handlers, add:

```python
def _is_safe_to_delete_dir(path: str) -> bool:
    """验证路径是否安全删除"""
    if not path or not os.path.isabs(path):
        return False
    parts = pathlib.PurePath(path).parts
    if len(parts) <= 1:
        return False
    return True
```

- [ ] **Step 4: Add the batch-delete endpoint**

After the existing `delete_record` endpoint (after line 250), add:

```python
@router.post("/batch-delete-files")
async def batch_delete_files(request: BatchDeleteFilesRequest):
    """批量删除文件：删除源文件和输出目录"""
    if len(request.keys) > 100:
        raise HTTPException(status_code=400, detail="一次最多删除100条记录")

    scheduler = get_scheduler()
    results = []
    keys_to_remove = []

    # Snapshot records under lock to prevent concurrent modification
    with scheduler.history._lock:
        snapshot = {}
        for key in request.keys:
            record = scheduler.history.records.get(key)
            if record:
                snapshot[key] = ScanResultSnapshot(
                    status=record.status,
                    output_dir=record.output_dir,
                    files=list(record.files),
                )

    for key in request.keys:
        record = snapshot.get(key)
        if not record:
            results.append({"key": key, "success": False, "error": "记录不存在"})
            continue
        if record.status != "success":
            results.append({"key": key, "success": False, "error": "仅可删除成功的记录"})
            continue

        deleted_files = []
        deleted_dir = ""
        errors = []

        # Delete output directory
        if record.output_dir:
            if _is_safe_to_delete_dir(record.output_dir) and os.path.isdir(record.output_dir):
                try:
                    shutil.rmtree(record.output_dir)
                    deleted_dir = record.output_dir
                except Exception as e:
                    errors.append(f"删除输出目录失败: {e}")
            elif not _is_safe_to_delete_dir(record.output_dir):
                errors.append(f"输出目录路径不安全，跳过: {record.output_dir}")

        # Delete source files
        for f in record.files:
            if os.path.isfile(f):
                try:
                    os.remove(f)
                    deleted_files.append(f)
                except Exception as e:
                    errors.append(f"删除源文件失败 {f}: {e}")

        keys_to_remove.append(key)

        if errors:
            results.append({
                "key": key,
                "success": True,
                "deleted_source_files": deleted_files,
                "deleted_output_dir": deleted_dir,
                "warnings": errors
            })
        else:
            results.append({
                "key": key,
                "success": True,
                "deleted_source_files": deleted_files,
                "deleted_output_dir": deleted_dir
            })

    # Remove all processed records in a single locked save
    if keys_to_remove:
        scheduler.history.batch_remove_records(keys_to_remove)

    return {"success": True, "results": results}
```

Also add a small dataclass for the snapshot (before the endpoint, near the other models):

```python
class ScanResultSnapshot:
    """Read-only snapshot of a ScanResult for batch operations"""
    def __init__(self, status, output_dir, files):
        self.status = status
        self.output_dir = output_dir
        self.files = files
```

- [ ] **Step 5: Commit**

```bash
git add javsp/api/scheduler.py
git commit -m "feat: add POST /batch-delete-files endpoint"
```

---

### Task 4: Add batch delete API client method

**Files:**
- Modify: `javsp/webui/js/api.js:200` (end of scheduler section)

- [ ] **Step 1: Add `batchDeleteFiles` method**

In `javsp/webui/js/api.js`, inside the `scheduler` object, before the closing `}`, add:

```javascript
        async batchDeleteFiles(keys) {
            return API.request('POST', '/scheduler/batch-delete-files', { keys });
        },
```

Add it after the `getLogsStatistics` method (line 200).

- [ ] **Step 2: Commit**

```bash
git add javsp/webui/js/api.js
git commit -m "feat: add batchDeleteFiles API client method"
```

---

### Task 5: Add batch delete UI — HTML toolbar

**Files:**
- Modify: `javsp/webui/index.html:200-220` (刮削记录 card)

- [ ] **Step 1: Add select-all checkbox and batch delete button to toolbar**

In `javsp/webui/index.html`, inside the `history-filters` div (line 202), after the `filter-actions` div (line 216-219) and before the closing `</div>` of `history-filters` (line 220), add a new toolbar row:

Replace the existing `history-filters` section (lines 202-220) with:

```html
                    <div class="history-filters">
                        <div class="filter-group">
                            <label>状态筛选:</label>
                            <select id="history-status-filter">
                                <option value="all">全部</option>
                                <option value="success">成功</option>
                                <option value="failed">失败</option>
                                <option value="pending">待处理</option>
                            </select>
                        </div>
                        <div class="filter-group">
                            <label>搜索:</label>
                            <input type="text" id="history-search" placeholder="搜索ID或文件名...">
                        </div>
                        <div class="filter-actions">
                            <label class="checkbox-label batch-select-all">
                                <input type="checkbox" id="select-all-records">
                                <span>全选</span>
                            </label>
                            <button class="btn btn-danger" id="batch-delete-files" disabled>批量删除文件</button>
                            <button class="btn btn-secondary" id="refresh-history">刷新</button>
                            <button class="btn btn-danger" id="clear-history-records">清除记录</button>
                        </div>
                    </div>
```

- [ ] **Step 2: Commit**

```bash
git add javsp/webui/index.html
git commit -m "feat: add batch delete toolbar to records page"
```

---

### Task 6: Add batch delete UI — CSS styles

**Files:**
- Modify: `javsp/webui/css/style.css:838-843` (filter-actions section)

- [ ] **Step 1: Add styles for record checkboxes and batch toolbar**

At the end of `javsp/webui/css/style.css`, add:

```css
/* 批量删除相关样式 */
.batch-select-all {
    margin-right: 10px;
}

.history-item-select {
    display: flex;
    align-items: center;
    margin-right: 10px;
}

.history-item-select input[type="checkbox"] {
    width: 18px;
    height: 18px;
    cursor: pointer;
}

.history-item-select input[type="checkbox"]:disabled {
    cursor: not-allowed;
    opacity: 0.4;
}

.history-item-content {
    flex: 1;
    min-width: 0;
}

.history-item-wrapper {
    display: flex;
    align-items: flex-start;
}

.batch-delete-count {
    font-weight: bold;
    color: var(--danger-color);
}
```

- [ ] **Step 2: Commit**

```bash
git add javsp/webui/css/style.css
git commit -m "feat: add batch delete CSS styles"
```

---

### Task 7: Add batch delete UI — JavaScript logic

**Files:**
- Modify: `javsp/webui/js/app.js:556-600` (initHistoryPage)
- Modify: `javsp/webui/js/app.js:664-700` (displayHistoryRecords)
- Modify: `javsp/webui/js/app.js:1354-1368` (global exports)

- [ ] **Step 1: Add batch delete state and init in `initHistoryPage`**

In `initHistoryPage` function, add event listeners for the new controls. After the `clear-history-records` listener (around line 583), add:

```javascript
    // 全选复选框
    document.getElementById('select-all-records').addEventListener('change', (e) => {
        const checkboxes = document.querySelectorAll('.record-checkbox:not(:disabled)');
        checkboxes.forEach(cb => { cb.checked = e.target.checked; });
        updateBatchDeleteButton();
    });

    // 批量删除按钮
    document.getElementById('batch-delete-files').addEventListener('click', batchDeleteFiles);
```

- [ ] **Step 2: Add checkboxes to `displayHistoryRecords`**

Replace the `displayHistoryRecords` function (lines 664-700) with:

```javascript
function displayHistoryRecords(records) {
    const container = document.getElementById('history-list');

    if (records.length === 0) {
        container.innerHTML = '<div class="empty-state">暂无记录</div>';
        return;
    }

    container.innerHTML = records.map(record => {
        const statusClass = record.status;
        const statusText = getStatusText(record.status);
        const movieId = record.dvdid || record.cid || '未知';
        const files = record.files || [];
        const lastAttempt = record.last_attempt ? new Date(record.last_attempt).toLocaleString() : '-';
        const canSelect = record.status === 'success';
        const tooltip = (canSelect && !record.output_dir)
            ? 'title="该记录无输出目录信息，仅删除源文件"'
            : '';

        return `
            <div class="history-item ${statusClass}">
                <div class="history-item-wrapper">
                    <div class="history-item-select">
                        <input type="checkbox" class="record-checkbox" data-key="${escapeHtml(movieId)}" ${canSelect ? '' : 'disabled'} ${tooltip} onchange="updateBatchDeleteButton()">
                    </div>
                    <div class="history-item-content">
                        <div class="history-item-header">
                            <span class="history-item-id">${escapeHtml(movieId)}</span>
                            <span class="history-item-status ${statusClass}">${statusText}</span>
                        </div>
                        <div class="history-item-files">
                            ${files.length > 0 ? files.map(f => `<span class="file-tag">${escapeHtml(f)}</span>`).join('') : '<span class="no-files">无文件信息</span>'}
                        </div>
                        <div class="history-item-footer">
                            <span class="history-item-time">最后尝试: ${lastAttempt}</span>
                            ${record.attempt_count > 0 ? `<span class="history-item-attempts">尝试次数: ${record.attempt_count}</span>` : ''}
                            ${record.error_message ? `<span class="history-item-error" title="${escapeHtml(record.error_message)}">错误: ${escapeHtml(record.error_message.substring(0, 50))}${record.error_message.length > 50 ? '...' : ''}</span>` : ''}
                        </div>
                        <div class="history-item-actions">
                            <button class="btn btn-small btn-secondary" onclick="retryRecord('${escapeHtml(movieId)}')" ${record.status === 'success' ? 'disabled' : ''}>重试</button>
                            <button class="btn btn-small btn-danger" onclick="deleteHistoryRecord('${escapeHtml(movieId)}')">删除</button>
                        </div>
                    </div>
                </div>
            </div>
        `;
    }).join('');

    // Reset select-all checkbox state
    document.getElementById('select-all-records').checked = false;
    updateBatchDeleteButton();
}
```

- [ ] **Step 3: Add `updateBatchDeleteButton` function**

Add after `retryRecord` function (around line 795):

```javascript
/**
 * 更新批量删除按钮状态
 */
function updateBatchDeleteButton() {
    const selected = document.querySelectorAll('.record-checkbox:checked');
    const btn = document.getElementById('batch-delete-files');
    btn.disabled = selected.length === 0;
    if (selected.length > 0) {
        btn.textContent = `批量删除文件 (${selected.length})`;
    } else {
        btn.textContent = '批量删除文件';
    }
}
```

- [ ] **Step 4: Add `batchDeleteFiles` function**

Add after `updateBatchDeleteButton`:

```javascript
/**
 * 批量删除文件
 */
async function batchDeleteFiles() {
    const checkboxes = document.querySelectorAll('.record-checkbox:checked');
    if (checkboxes.length === 0) return;

    const keys = Array.from(checkboxes).map(cb => cb.dataset.key);

    if (!confirm(`确定删除选中的 ${keys.length} 条记录及其所有文件？`)) {
        return;
    }

    const btn = document.getElementById('batch-delete-files');
    btn.disabled = true;
    btn.textContent = '删除中...';

    try {
        const result = await API.scheduler.batchDeleteFiles(keys);

        let successCount = 0;
        let failCount = 0;

        for (const r of result.results) {
            if (r.success) {
                successCount++;
                if (r.warnings && r.warnings.length > 0) {
                    showToast(`${r.key}: ${r.warnings.join('; ')}`, 'warning');
                }
            } else {
                failCount++;
                showToast(`${r.key}: ${r.error}`, 'error');
            }
        }

        if (successCount > 0) {
            showToast(`成功删除 ${successCount} 条记录${failCount > 0 ? `，${failCount} 条失败` : ''}`, 'success');
        }

        loadHistoryRecords();
        loadHistoryStatistics();
    } catch (error) {
        showToast('批量删除失败: ' + error.message, 'error');
    } finally {
        updateBatchDeleteButton();
    }
}
```

- [ ] **Step 5: Export new global functions**

In the global exports section (around line 1354), add:

```javascript
window.updateBatchDeleteButton = updateBatchDeleteButton;
window.batchDeleteFiles = batchDeleteFiles;
```

- [ ] **Step 6: Commit**

```bash
git add javsp/webui/js/app.js
git commit -m "feat: add batch delete checkboxes and JS logic to records page"
```

---

### Task 8: Manual smoke test

- [ ] **Step 1: Start the WebUI server**

```bash
poetry run python -m javsp.server
```

- [ ] **Step 2: Verify in browser**

1. Open `http://localhost:8080`
2. Go to 刮削记录 tab
3. Verify checkboxes appear on success records only
4. Verify "全选" checkbox selects/deselects all visible success records
5. Verify "批量删除文件" button enables/disables correctly
6. Verify button shows count when items selected
7. Verify cancel on confirm dialog does nothing
8. (If test data available) Test actual deletion flow

- [ ] **Step 3: Commit final state if any fixes were needed**
