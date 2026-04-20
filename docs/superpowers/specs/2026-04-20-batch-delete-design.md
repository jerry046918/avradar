# Batch Delete Feature Design

## Goal

Allow users to select and batch-delete scraped AV content from the WebUI, removing both source video files and scraped output (hardlinked files, NFO, images, entire output directory).

## Context

- JavSP scrapes metadata and organizes files: source videos are hardlinked/moved to output directories, along with NFO files, fanart, and poster images.
- The WebUI has a "刮削记录" tab listing scan history via `GET /api/scheduler/records`.
- Each `ScanResult` record stores source file paths (`files`) but not output paths.
- Existing deletion only removes metadata records, not actual files.

## Design Decisions

| Decision | Choice | Rationale |
|----------|--------|-----------|
| UI surface | Extend existing records page | Reuse list/search/pagination, minimal dev effort |
| Delete scope | Source files + entire output directory | User confirmed full cleanup |
| Selection | Checkbox per record, only `status=success` selectable | Only successful records have valid output |
| Confirmation | Simple `confirm()` dialog | Per user preference |
| API pattern | Single batch `POST` request with multiple keys | Existing `API.request()` silently drops body for non-POST/PUT; POST is consistent with codebase |
| Output path tracking | Add `output_dir` field to `ScanResult` | Reliable; dynamic reconstruction is fragile |
| Write timing | Write `output_dir` only when `move_files=True` | When `move_files=False`, `save_dir` points to source directory |

## Data Model Change

### `ScanResult` — new field

File: `javsp/scheduler.py`

```python
@dataclass
class ScanResult:
    dvdid: str
    cid: Optional[str]
    files: List[str]
    output_dir: str = ""      # NEW: output directory path, written on scrape success
    status: str = "pending"
    last_attempt: str = ""
    attempt_count: int = 0
    error_message: str = ""
```

- Default value `""` ensures backward compatibility with existing JSON files.
- Persisted to `scan_history.json` alongside existing fields.

### `ScanHistory` — new method + thread safety

File: `javsp/scheduler.py`

Add a `threading.Lock` to `ScanHistory.__init__` and wrap `_save()` and record mutations (`add_pending`, `mark_success`, `mark_failed`, `update_output_dir`, `remove_record`) with the lock. This prevents data loss when batch delete and scraping run concurrently.

Add `update_output_dir(key, output_dir)` method:
```python
def update_output_dir(self, key: str, output_dir: str):
    with self._lock:
        if key in self.records:
            self.records[key].output_dir = output_dir
            self._save()
```

### Write trigger

In `RunNormalModeWithCallback` (`javsp/__main__.py`), after successful scraping — but **only when `Cfg().summarizer.move_files` is `True`**:

```python
if Cfg().summarizer.move_files and movie.save_dir:
    scheduler.history.update_output_dir(movie.dvdid or movie.cid, movie.save_dir)
```

When `move_files=False`, `movie.save_dir` is the source directory; writing it as `output_dir` would cause the delete endpoint to delete the user's source directory.

### Known limitation: old records

Records created before this feature will have `output_dir=""`. For these records, the delete endpoint will only delete source files, not the output directory. The UI will show this clearly: records without `output_dir` display a note in the checkbox tooltip.

## API

### `POST /api/scheduler/batch-delete-files`

File: `javsp/api/scheduler.py`

We use `POST` instead of `DELETE` because the existing `API.request()` JS client silently drops the request body for non-POST/PUT methods. All other body-carrying endpoints in this codebase use POST.

**Request:**
```json
{
    "keys": ["ABC-123", "DEF-456"]
}
```

**Response:**
```json
{
    "success": true,
    "results": [
        {
            "key": "ABC-123",
            "deleted_source_files": ["/downloads/ABC-123.mp4"],
            "deleted_output_dir": "/media/output/ABC-123",
            "success": true
        },
        {
            "key": "DEF-456",
            "error": "record not found or not successful",
            "success": false
        }
    ]
}
```

**Logic per key:**
1. Look up record by key (dvdid or cid). Fail if not found or `status != "success"`.
2. If `output_dir` is non-empty:
   - Validate: must be an absolute path, must not be a root path (e.g., `/`, `C:\`), and must contain at least 2 path components. If validation fails, skip directory deletion and report a warning.
   - If directory exists: `shutil.rmtree(output_dir)`.
3. For each path in `files`: delete file if it exists (skip missing files).
4. Remove the record from `ScanHistory.records`.
5. Persist updated history to JSON (single `_save()` after all keys processed).
6. Return per-key result.

**Path validation for `shutil.rmtree`:**
```python
def _is_safe_to_delete_dir(path: str) -> bool:
    if not path or not os.path.isabs(path):
        return False
    # Reject root-like paths (/, C:\, etc.)
    parts = pathlib.PurePath(path).parts
    if len(parts) <= 1:
        return False
    return True
```

**Error handling:**
- Missing record → per-key error, continue processing others.
- File/directory not found → skip silently (already deleted).
- Permission error → per-key error with message.
- Path validation failure → skip directory deletion, include warning in result.
- Partial failure → `success: true` at top level, individual results show failures.

**Batch size limit:** Maximum 100 keys per request. Return error if exceeded.

## Frontend Changes

### Record list items — add checkboxes

File: `javsp/webui/js/app.js` — `displayHistoryRecords()`

Each `.history-item` gets a checkbox on the left:
- `status === "success"` → enabled checkbox.
  - If record has no `output_dir`, add `title="该记录无输出目录信息，仅删除源文件"` tooltip.
- Other statuses → disabled checkbox, greyed out.
- Checkbox value is the record key (dvdid or cid).

### Toolbar — select all + batch delete button

File: `javsp/webui/index.html`

Above the records list, add:
- "全选" checkbox (selects/deselects all enabled checkboxes **on the current page only**).
- Red "批量删除文件" button (always visible, disabled when no items selected).

### Delete flow

1. User selects one or more records via checkboxes on the current page.
2. Clicks "批量删除文件".
3. `confirm("确定删除选中的 N 条记录及其所有文件？")` — user confirms or cancels.
4. Disable the delete button to prevent double-submission.
5. POST to `/api/scheduler/batch-delete-files` with selected keys.
6. Re-enable the button after response.
7. Show toast: success count, failure details if any.
8. Refresh records list and statistics.

### API client addition

File: `javsp/webui/js/api.js`

```javascript
async batchDeleteFiles(keys) {
    return API.request('POST', '/scheduler/batch-delete-files', { keys });
}
```

## Files Changed

| File | Change |
|------|--------|
| `javsp/scheduler.py` | Add `output_dir` field to `ScanResult`; add `_lock` + `update_output_dir()` + `remove_record()` methods; wrap mutations with lock |
| `javsp/__main__.py` | Write `output_dir` after successful scrape in `RunNormalModeWithCallback` (only when `move_files=True`) |
| `javsp/api/scheduler.py` | Add `POST /batch-delete-files` endpoint with path validation and batch size limit |
| `javsp/webui/js/api.js` | Add `batchDeleteFiles()` API client method |
| `javsp/webui/js/app.js` | Add checkboxes, select-all (current page only), batch delete UI logic |
| `javsp/webui/index.html` | Add toolbar HTML (select-all checkbox + delete button) |
| `javsp/webui/css/style.css` | Style checkboxes and batch delete toolbar |

## Out of Scope

- CLI-based deletion (future).
- Scanning output directory as fallback for missing records.
- Undo/restore deleted files.
- Deleting individual files within an output directory.
