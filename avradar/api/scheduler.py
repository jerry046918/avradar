"""定时扫描相关的 API 路由"""
import os
import shutil
import yaml
import logging
import pathlib
from typing import Optional, List
from fastapi import APIRouter, HTTPException, Query
from pydantic import BaseModel
from dataclasses import asdict

from avradar.scheduler import get_scheduler
from avradar.config import Cfg
from avradar.utils.misc import resource_path

logger = logging.getLogger(__name__)
router = APIRouter()


def get_config_path() -> str:
    """获取配置文件路径，与环境变量和 entry() 函数保持一致"""
    config_path = os.environ.get('AVRADAR_CONFIG') or os.environ.get('JAVSP_CONFIG')
    if not config_path:
        # Docker 环境下默认使用 /app/config/config.yml
        if os.path.exists('/.dockerenv') or os.path.exists('/app/config'):
            config_path = '/app/config/config.yml'
        else:
            config_path = resource_path('config.yml')
    return config_path


def save_scheduler_config_to_file(enabled: bool, interval_minutes: int, retry_failed: bool):
    """将定时扫描配置保存到配置文件"""
    config_path = get_config_path()

    # 读取现有配置
    if os.path.exists(config_path):
        with open(config_path, 'r', encoding='utf-8') as f:
            existing_config = yaml.safe_load(f) or {}
    else:
        existing_config = {}

    # 更新定时扫描配置
    if 'scheduler' not in existing_config:
        existing_config['scheduler'] = {}

    existing_config['scheduler']['enabled'] = enabled
    existing_config['scheduler']['interval_minutes'] = interval_minutes
    existing_config['scheduler']['retry_failed'] = retry_failed

    # 写回配置文件
    with open(config_path, 'w', encoding='utf-8') as f:
        yaml.dump(existing_config, f, allow_unicode=True, default_flow_style=False)

    # 清除配置单例缓存
    Cfg.confz_instance = None

    logger.info(f"定时扫描配置已保存到: {config_path}")


class SchedulerConfig(BaseModel):
    """调度器配置"""
    enabled: bool = False
    interval_minutes: int = 30
    retry_failed: bool = True


class DeleteRecordRequest(BaseModel):
    """删除记录请求"""
    key: str


class ClearRecordsRequest(BaseModel):
    """清除记录请求"""
    status: Optional[str] = None  # all, success, failed, pending


class BatchDeleteFilesRequest(BaseModel):
    """批量删除文件请求"""
    keys: List[str]


class ScanResultSnapshot:
    """Read-only snapshot of a ScanResult for batch operations"""
    def __init__(self, status, output_dir, files):
        self.status = status
        self.output_dir = output_dir
        self.files = files


def _output_root() -> str:
    """解析输出根目录：取 output_folder_pattern 中第一个模板变量之前的静态前缀"""
    try:
        cfg = Cfg()
        import re
        pattern = str(cfg.summarizer.path.output_folder_pattern)
        static_prefix = re.split(r'\{[^}]+\}', pattern)[0]
        return os.path.normpath(static_prefix)
    except Exception:
        return ''


def _delete_allowed_roots() -> list:
    """允许删除操作发生的根目录集合（输入目录、媒体目录、输出根）"""
    roots = []
    try:
        cfg = Cfg()
        if cfg.scanner.input_directory:
            roots.append(str(cfg.scanner.input_directory))
    except Exception:
        pass
    roots.append(os.environ.get('AVRADAR_MEDIA_DIR') or os.environ.get('JAVSP_MEDIA_DIR', '/app/media'))
    output_root = _output_root()
    if output_root:
        roots.append(output_root)
    allowed = []
    for r in roots:
        try:
            resolved = str(pathlib.Path(os.path.abspath(r)).resolve())
            # 排除根目录/当前目录这类过宽的边界
            if resolved not in ('', '/', '\\') and len(pathlib.PurePath(resolved).parts) > 1:
                allowed.append(resolved)
        except Exception:
            continue
    return allowed


def _within_any_root(path: str, roots: list) -> bool:
    """判断路径是否位于任一允许的根目录内（根与路径都解析后比较）"""
    try:
        p = pathlib.Path(os.path.abspath(path)).resolve()
    except Exception:
        return False
    for r in roots:
        try:
            p.relative_to(pathlib.Path(os.path.abspath(r)).resolve())
        except ValueError:
            continue
        return True
    return False


def _is_safe_to_delete_dir(path: str) -> bool:
    """验证路径是否安全删除：绝对路径、组件数>1、且位于允许的根目录内"""
    if not path or not os.path.isabs(path):
        return False
    parts = pathlib.PurePath(path).parts
    if len(parts) <= 1:
        return False
    return _within_any_root(path, _delete_allowed_roots())


def _cleanup_empty_parents(deleted_path: str):
    """递归删除空的父目录，直到输出根目录为止"""
    output_root = _output_root()
    if not output_root:
        return

    if not output_root or not os.path.isdir(output_root):
        return

    parent = os.path.dirname(os.path.normpath(deleted_path))
    while parent and parent != output_root and parent.startswith(output_root):
        try:
            if not os.path.isdir(parent):
                break
            if os.listdir(parent):
                break
            os.rmdir(parent)
            parent = os.path.dirname(parent)
        except OSError:
            break


@router.get("/status")
async def get_scheduler_status():
    """获取调度器状态"""
    try:
        scheduler = get_scheduler()
        status = scheduler.get_status()
        return {
            "success": True,
            "status": status
        }
    except Exception as e:
        logger.exception(f"获取调度器状态失败: {e}")
        raise HTTPException(status_code=500, detail=str(e))


@router.post("/configure")
async def configure_scheduler(config: SchedulerConfig):
    """配置调度器"""
    try:
        scheduler = get_scheduler()
        scheduler.configure(
            enabled=config.enabled,
            interval_minutes=config.interval_minutes,
            retry_failed=config.retry_failed
        )

        # 持久化配置到文件
        save_scheduler_config_to_file(
            enabled=config.enabled,
            interval_minutes=config.interval_minutes,
            retry_failed=config.retry_failed
        )

        # 如果启用，启动调度器
        if config.enabled:
            scheduler.start()
        else:
            scheduler.stop()

        return {
            "success": True,
            "message": "调度器配置已更新并保存",
            "status": scheduler.get_status()
        }
    except Exception as e:
        logger.exception(f"配置调度器失败: {e}")
        raise HTTPException(status_code=500, detail=str(e))


@router.post("/trigger")
async def trigger_scan():
    """手动触发一次扫描"""
    try:
        scheduler = get_scheduler()
        if scheduler.trigger_scan():
            return {
                "success": True,
                "message": "已触发扫描任务"
            }
        else:
            return {
                "success": False,
                "message": "扫描回调未设置，请先配置输入目录"
            }
    except Exception as e:
        logger.exception(f"触发扫描失败: {e}")
        raise HTTPException(status_code=500, detail=str(e))


@router.get("/history")
async def get_scan_history():
    """获取扫描历史（兼容旧API）"""
    try:
        scheduler = get_scheduler()
        pending = [asdict(r) for r in scheduler.history.get_pending()]
        failed = [asdict(r) for r in scheduler.history.get_failed()]

        return {
            "success": True,
            "history": {
                "pending": pending,
                "failed": failed
            }
        }
    except Exception as e:
        logger.exception(f"获取扫描历史失败: {e}")
        raise HTTPException(status_code=500, detail=str(e))


@router.get("/records")
async def get_all_records(
    status: str = Query("all", description="过滤状态: all, success, failed, pending"),
    page: int = Query(1, ge=1, description="页码"),
    page_size: int = Query(50, ge=1, le=500, description="每页数量"),
    search: str = Query(None, description="搜索关键词（匹配ID或文件名）")
):
    """获取所有刮削记录，支持分页和过滤"""
    try:
        scheduler = get_scheduler()

        # 获取过滤后的记录
        status_filter = None if status == "all" else status
        records = scheduler.history.get_all(status_filter)

        # 搜索过滤
        if search:
            search_lower = search.lower()
            records = [
                r for r in records
                if search_lower in (r.dvdid or "").lower()
                or search_lower in (r.cid or "").lower()
                or any(search_lower in f.lower() for f in r.files)
            ]

        # 按时间倒序排序
        records.sort(key=lambda x: x.last_attempt, reverse=True)

        # 统计信息
        stats = scheduler.history.get_statistics()

        # 分页
        total = len(records)
        start = (page - 1) * page_size
        end = start + page_size
        paginated_records = records[start:end]

        return {
            "success": True,
            "records": [asdict(r) for r in paginated_records],
            "pagination": {
                "page": page,
                "page_size": page_size,
                "total": total,
                "total_pages": (total + page_size - 1) // page_size
            },
            "statistics": stats
        }
    except Exception as e:
        logger.exception(f"获取刮削记录失败: {e}")
        raise HTTPException(status_code=500, detail=str(e))


@router.get("/statistics")
async def get_statistics():
    """获取刮削统计信息"""
    try:
        scheduler = get_scheduler()
        stats = scheduler.history.get_statistics()
        return {
            "success": True,
            "statistics": stats
        }
    except Exception as e:
        logger.exception(f"获取统计信息失败: {e}")
        raise HTTPException(status_code=500, detail=str(e))


@router.delete("/record")
async def delete_record(request: DeleteRecordRequest):
    """删除指定记录"""
    try:
        scheduler = get_scheduler()
        if scheduler.history.delete_record(request.key):
            return {
                "success": True,
                "message": f"已删除记录: {request.key}"
            }
        else:
            return {
                "success": False,
                "message": f"未找到记录: {request.key}"
            }
    except Exception as e:
        logger.exception(f"删除记录失败: {e}")
        raise HTTPException(status_code=500, detail=str(e))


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

    # 删除操作只允许发生在 输入目录/媒体目录/输出根 内
    delete_roots = _delete_allowed_roots()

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
                    _cleanup_empty_parents(record.output_dir)
                except Exception as e:
                    errors.append(f"删除输出目录失败: {e}")
            elif not _is_safe_to_delete_dir(record.output_dir):
                errors.append(f"输出目录路径不安全，跳过: {record.output_dir}")

        # Delete source files
        for f in record.files:
            if not os.path.isfile(f):
                continue
            if not _within_any_root(f, delete_roots):
                errors.append(f"源文件不在允许的目录内，跳过: {f}")
                continue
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


def _find_output_dir_by_hardlink(source_files: List[str], output_root: str) -> str:
    """通过硬链追踪查找输出目录：在 output_root 下搜索与源文件共享 inode 的文件"""
    # 找到第一个仍然存在的源文件
    source = ""
    for f in source_files:
        if os.path.isfile(f):
            source = f
            break
    if not source:
        return ""

    for dirpath, dirnames, filenames in os.walk(output_root):
        for fname in filenames:
            fpath = os.path.join(dirpath, fname)
            try:
                if os.path.samefile(source, fpath):
                    return dirpath
            except OSError:
                continue
    return ""


def _find_output_dir_by_template(num: str, pattern: str) -> str:
    """通过模板路径重建查找输出目录"""
    candidate = pattern.replace("{num}", num)
    if "{" not in candidate:
        return candidate if os.path.isdir(candidate) else ""

    import re
    static_prefix = re.split(r"\{[^}]+\}", pattern)[0]
    output_root = os.path.normpath(static_prefix)
    if not os.path.isdir(output_root):
        return ""

    for dirpath, dirnames, filenames in os.walk(output_root):
        dirname = os.path.basename(dirpath)
        if dirname.startswith(num) or f"{num}.nfo" in filenames:
            return dirpath
    return ""


@router.post("/backfill-output-dir")
async def backfill_output_dir():
    """补全历史记录中的 output_dir 字段（优先通过硬链追踪，fallback 模板重建）"""
    scheduler = get_scheduler()
    cfg = Cfg()
    pattern = str(cfg.summarizer.path.output_folder_pattern)

    updated = 0
    skipped = 0
    by_hardlink = 0
    by_template = 0

    # 提取 output 根目录用于硬链扫描
    import re
    static_prefix = re.split(r"\{[^}]+\}", pattern)[0]
    output_root = os.path.normpath(static_prefix)
    has_output_root = os.path.isdir(output_root)

    for key, record in list(scheduler.history.records.items()):
        if record.status != "success" or record.output_dir:
            continue

        num = record.dvdid or record.cid
        if not num:
            skipped += 1
            continue

        found_dir = ""

        # 优先：硬链追踪（源文件仍在，硬链到 output 目录）
        if has_output_root and record.files:
            found_dir = _find_output_dir_by_hardlink(record.files, output_root)
            if found_dir:
                by_hardlink += 1

        # Fallback：模板路径重建
        if not found_dir:
            found_dir = _find_output_dir_by_template(num, pattern)
            if found_dir:
                by_template += 1

        if found_dir:
            scheduler.history.update_output_dir(key, found_dir)
            updated += 1
        else:
            skipped += 1

    return {
        "success": True,
        "message": f"已补全 {updated} 条记录（硬链追踪 {by_hardlink}，模板重建 {by_template}），{skipped} 条未找到",
        "updated": updated,
        "by_hardlink": by_hardlink,
        "by_template": by_template,
        "skipped": skipped
    }


@router.post("/clear-records")
async def clear_records(request: ClearRecordsRequest = None):
    """清除记录"""
    try:
        scheduler = get_scheduler()

        if request and request.status:
            if request.status == "all":
                scheduler.history.clear_all()
                message = "已清除所有记录"
            else:
                scheduler.history.clear_by_status(request.status)
                message = f"已清除所有 {request.status} 状态的记录"
        else:
            # 兼容旧API，默认清除成功的记录
            scheduler.history.clear_success()
            message = "已清除成功的扫描记录"

        return {
            "success": True,
            "message": message
        }
    except Exception as e:
        logger.exception(f"清除记录失败: {e}")
        raise HTTPException(status_code=500, detail=str(e))


@router.post("/clear-history")
async def clear_scan_history():
    """清除成功的扫描历史（兼容旧API）"""
    try:
        scheduler = get_scheduler()
        scheduler.history.clear_success()
        return {
            "success": True,
            "message": "已清除成功的扫描记录"
        }
    except Exception as e:
        logger.exception(f"清除扫描历史失败: {e}")
        raise HTTPException(status_code=500, detail=str(e))


# ==================== 执行日志 API ====================

@router.get("/logs")
async def get_execution_logs(
    page: int = Query(1, ge=1, description="页码"),
    page_size: int = Query(20, ge=1, le=100, description="每页数量")
):
    """获取定时任务执行日志列表"""
    try:
        scheduler = get_scheduler()
        result = scheduler.execution_logs.get_logs(page=page, page_size=page_size)
        return {
            "success": True,
            **result
        }
    except Exception as e:
        logger.exception(f"获取执行日志失败: {e}")
        raise HTTPException(status_code=500, detail=str(e))


@router.get("/logs/{log_id}")
async def get_execution_log(log_id: str):
    """获取单个执行日志详情"""
    try:
        scheduler = get_scheduler()
        log = scheduler.execution_logs.get_log(log_id)
        if log:
            return {
                "success": True,
                "log": log.to_dict()
            }
        else:
            raise HTTPException(status_code=404, detail=f"日志不存在: {log_id}")
    except HTTPException:
        raise
    except Exception as e:
        logger.exception(f"获取执行日志详情失败: {e}")
        raise HTTPException(status_code=500, detail=str(e))


@router.delete("/logs/{log_id}")
async def delete_execution_log(log_id: str):
    """删除单个执行日志"""
    try:
        scheduler = get_scheduler()
        if scheduler.execution_logs.delete_log(log_id):
            return {
                "success": True,
                "message": f"已删除日志: {log_id}"
            }
        else:
            return {
                "success": False,
                "message": f"日志不存在: {log_id}"
            }
    except Exception as e:
        logger.exception(f"删除执行日志失败: {e}")
        raise HTTPException(status_code=500, detail=str(e))


@router.post("/logs/clear")
async def clear_execution_logs():
    """清除所有执行日志"""
    try:
        scheduler = get_scheduler()
        scheduler.execution_logs.clear_logs()
        return {
            "success": True,
            "message": "已清除所有执行日志"
        }
    except Exception as e:
        logger.exception(f"清除执行日志失败: {e}")
        raise HTTPException(status_code=500, detail=str(e))


@router.get("/logs-statistics")
async def get_logs_statistics():
    """获取执行日志统计"""
    try:
        scheduler = get_scheduler()
        stats = scheduler.execution_logs.get_statistics()
        return {
            "success": True,
            "statistics": stats
        }
    except Exception as e:
        logger.exception(f"获取执行统计失败: {e}")
        raise HTTPException(status_code=500, detail=str(e))
