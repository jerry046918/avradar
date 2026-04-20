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
| API pattern | Single batch request with multiple keys | Atomic operation, one round-trip |
| Output path tracking | Add `output_dir` field to `ScanResult` | Reliable; dynamic reconstruction is fragile |
| Write timing | Write `output_dir` on scrape success in `RunNormalModeWithCallback` | Only meaningful after successful completion |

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

### Write trigger

In `RunNormalModeWithCallback` (`javsp/__main__.py`), after successful scraping and file renaming:

```python
# After movie.rename_files() succeeds and movie.save_dir is set
scheduler.history.update_output_dir(movie.dvdid or movie.cid, movie.save_dir)
```

## API

### `DELETE /api/scheduler/batch-delete-files`

File: `javsp/api/scheduler.py`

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
2. If `output_dir` is non-empty and directory exists: `shutil.rmtree(output_dir)`.
3. For each path in `files`: delete file if it exists (skip missing files).
4. Remove the record from `ScanHistory.records`.
5. Persist updated history to JSON.
6. Return per-key result.

**Error handling:**
- Missing record → per-key error, continue processing others.
- File/directory not found → skip silently (already deleted).
- Permission error → per-key error with message.
- Partial failure → `success: true` at top level, individual results show failures.

## Frontend Changes

### Record list items — add checkboxes

File: `javsp/webui/js/app.js` — `displayHistoryRecords()`

Each `.history-item` gets a checkbox on the left:
- `status === "success"` → enabled checkbox.
- Other statuses → disabled checkbox, greyed out.
- Checkbox value is the record key (dvdid or cid).

### Toolbar — select all + batch delete button

File: `javsp/webui/index.html`

Above the records list, add:
- "全选" checkbox (selects/deselects all enabled checkboxes).
- Red "批量删除文件" button (visible when items are selected).

### Delete flow

1. User selects one or more records via checkboxes.
2. Clicks "批量删除文件".
3. `confirm("确定删除选中的 N 条记录及其所有文件？")` — user confirms or cancels.
4. POST to `DELETE /api/scheduler/batch-delete-files` with selected keys.
5. Show toast per result: success count, failure details.
6. Refresh records list and statistics.

### API client addition

File: `javsp/webui/js/api.js`

```javascript
async batchDeleteFiles(keys) {
    return API.request('DELETE', '/scheduler/batch-delete-files', { keys });
}
```

## Files Changed

| File | Change |
|------|--------|
| `javsp/scheduler.py` | Add `output_dir` field to `ScanResult`; add `update_output_dir()` method |
| `javsp/__main__.py` | Write `output_dir` after successful scrape in `RunNormalModeWithCallback` |
| `javsp/api/scheduler.py` | Add `DELETE /batch-delete-files` endpoint |
| `javsp/webui/js/api.js` | Add `batchDeleteFiles()` API client method |
| `javsp/webui/js/app.js` | Add checkboxes, select-all, batch delete UI logic |
| `javsp/webui/index.html` | Add toolbar HTML (select-all checkbox + delete button) |
| `javsp/webui/css/style.css` | Style checkboxes and batch delete toolbar |

## Out of Scope

- CLI-based deletion (future).
- Scanning output directory as fallback for missing records.
- Undo/restore deleted files.
- Deleting individual files within an output directory.
