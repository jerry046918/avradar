"""任务管理相关的 API 路由"""
import logging
import os
from typing import List, Optional
from fastapi import APIRouter, HTTPException
from pydantic import BaseModel

from avradar.task_manager import get_task_manager
from avradar.progress_tracker import get_tracker

logger = logging.getLogger(__name__)
router = APIRouter()


class ScanRequest(BaseModel):
    root: str  # 扫描根目录


class StartRequest(BaseModel):
    movies: List[dict]  # 要处理的影片列表
    root: str  # 根目录（用于设置工作目录）


class TaskStatus(BaseModel):
    status: str
    total_movies: int
    completed_movies: int
    current_movie: Optional[dict] = None
    error_message: str = ""


@router.post("/scan")
async def scan_movies(request: ScanRequest):
    """扫描指定目录的影片"""
    try:
        manager = get_task_manager()

        if manager.is_running():
            raise HTTPException(status_code=400, detail="已有任务在运行中，无法扫描")

        if not os.path.isdir(request.root):
            raise HTTPException(status_code=400, detail=f"目录不存在: {request.root}")

        movies = await manager.scan_movies(request.root)

        return {
            "success": True,
            "total": len(movies),
            "movies": movies
        }
    except HTTPException:
        raise
    except Exception as e:
        logger.exception(f"扫描影片失败: {e}")
        raise HTTPException(status_code=500, detail=str(e))


@router.post("/start")
async def start_task(request: StartRequest):
    """开始刮削任务"""
    try:
        manager = get_task_manager()

        if manager.is_running():
            raise HTTPException(status_code=400, detail="已有任务在运行中")

        if not request.movies:
            raise HTTPException(status_code=400, detail="没有要处理的影片")

        # 在后台启动任务
        import asyncio
        asyncio.create_task(manager.start_scraping(request.movies, request.root))

        return {
            "success": True,
            "message": f"已开始处理 {len(request.movies)} 部影片"
        }
    except HTTPException:
        raise
    except Exception as e:
        logger.exception(f"启动任务失败: {e}")
        raise HTTPException(status_code=500, detail=str(e))


@router.post("/stop")
async def stop_task():
    """停止当前任务"""
    try:
        manager = get_task_manager()

        if not manager.is_running():
            return {
                "success": False,
                "message": "没有正在运行的任务"
            }

        stopped = manager.stop_task()

        return {
            "success": stopped,
            "message": "已发送停止信号" if stopped else "停止失败"
        }
    except Exception as e:
        logger.exception(f"停止任务失败: {e}")
        raise HTTPException(status_code=500, detail=str(e))


@router.get("/status")
async def get_task_status():
    """获取当前任务状态"""
    try:
        manager = get_task_manager()
        status = manager.get_status()

        return {
            "success": True,
            "status": status
        }
    except Exception as e:
        logger.exception(f"获取任务状态失败: {e}")
        raise HTTPException(status_code=500, detail=str(e))


@router.get("/progress")
async def get_progress():
    """获取当前进度（HTTP轮询备用）"""
    try:
        tracker = get_tracker()
        progress = tracker.get_progress()

        return {
            "success": True,
            "progress": progress.to_dict()
        }
    except Exception as e:
        logger.exception(f"获取进度失败: {e}")
        raise HTTPException(status_code=500, detail=str(e))
