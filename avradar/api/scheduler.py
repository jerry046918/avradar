"""定时扫描相关的 API 路由"""
import os
import yaml
import logging
from datetime import datetime
from typing import Optional, List
from fastapi import APIRouter, HTTPException, Query
from pydantic import BaseModel, Field
from dataclasses import asdict

from avradar.scheduler.fsops import (_find_output_dir_by_hardlink,
    _find_output_dir_by_template, delete_record_files)
from avradar.scheduler import get_scheduler
from avradar.scheduler.retention import get_retention_cleaner, run_cleanup_once
from avradar.scheduler.history import is_expired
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


class FavoriteRequest(BaseModel):
    """收藏切换请求"""
    key: str
    favorite: bool


class RetentionConfigureRequest(BaseModel):
    """定期清理配置请求"""
    enabled: bool
    retain_days: int = Field(ge=1, le=3650)


class ScanResultSnapshot:
    """Read-only snapshot of a ScanResult for batch operations"""
    def __init__(self, status, output_dir, files, dvdid='', cid=None, subtitle_files=None):
        self.status = status
        self.output_dir = output_dir
        self.files = files
        self.dvdid = dvdid
        self.cid = cid
        self.subtitle_files = list(subtitle_files or [])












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
    search: str = Query(None, description="搜索关键词（匹配ID或文件名）"),
    favorite: bool = Query(None, description="按收藏状态过滤（与 status 叠加）")
):
    """获取所有刮削记录，支持分页和过滤"""
    try:
        scheduler = get_scheduler()

        # 获取过滤后的记录
        status_filter = None if status == "all" else status
        records = scheduler.history.get_all(status_filter, favorite=favorite)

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
                    dvdid=record.dvdid,
                    cid=record.cid,
                    subtitle_files=getattr(record, 'subtitle_files', None),
                )

    for key in request.keys:
        record = snapshot.get(key)
        if not record:
            results.append({"key": key, "success": False, "error": "记录不存在"})
            continue
        if record.status != "success":
            results.append({"key": key, "success": False, "error": "仅可删除成功的记录"})
            continue

        result = delete_record_files(record)
        deleted_files = result['deleted_files']
        deleted_dir = result['deleted_dir']
        errors = list(result['warnings'])

        # 手动删除同样入删除台账（持久审计）
        scheduler.deletion_log.add_entry(
            dvdid=record.dvdid, cid=record.cid, trigger='manual',
            files=deleted_files, output_dir=deleted_dir,
            freed_bytes=result['freed_bytes'], warnings=errors)

        keys_to_remove.append(key)

        results.append({
            "key": key,
            "success": True,
            "deleted_source_files": deleted_files,
            "deleted_output_dir": deleted_dir,
            "freed_bytes": result['freed_bytes'],
            **({"warnings": errors} if errors else {}),
        })

    # Remove all processed records in a single locked save
    if keys_to_remove:
        scheduler.history.batch_remove_records(keys_to_remove)

    return {"success": True, "results": results}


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






@router.post("/backfill-output-dir")
async def backfill_output_dir():
    """补全/刷新历史记录：output_dir（优先硬链追踪，fallback 模板重建）与 size_bytes"""
    scheduler = get_scheduler()
    cfg = Cfg()
    pattern = str(cfg.summarizer.path.output_folder_pattern)

    updated = 0
    resized = 0
    skipped = 0
    by_hardlink = 0
    by_template = 0

    # 提取 output 根目录用于硬链扫描
    import re
    static_prefix = re.split(r"\{[^}]+\}", pattern)[0]
    output_root = os.path.normpath(static_prefix)
    has_output_root = os.path.isdir(output_root)

    for key, record in list(scheduler.history.records.items()):
        if record.status != "success":
            continue

        # 已有且仍存在的输出目录：只刷新大小（不动 output_dir/basename）
        if record.output_dir and os.path.isdir(record.output_dir):
            old_size = record.size_bytes
            scheduler.history.update_output_dir(key, record.output_dir,
                                                record.basename or None)
            if scheduler.history.records[key].size_bytes != old_size:
                resized += 1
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
            # basename 取目录内唯一nfo的文件名主干（整理时nfo即以basename命名）
            nfos = [f for f in os.listdir(found_dir) if f.lower().endswith('.nfo')]
            basename = nfos[0][:-4] if len(nfos) == 1 else None
            scheduler.history.update_output_dir(key, found_dir, basename)
            updated += 1
        else:
            skipped += 1

    return {
        "success": True,
        "message": (f"已补全 {updated} 条记录（硬链追踪 {by_hardlink}，模板重建 {by_template}），"
                    f"刷新大小 {resized} 条，{skipped} 条未找到"),
        "updated": updated,
        "resized": resized,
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
