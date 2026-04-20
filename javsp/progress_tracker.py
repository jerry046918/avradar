"""进度追踪器，用于跟踪和广播刮削任务的进度"""
from dataclasses import dataclass, field
from typing import Dict, List, Optional
import asyncio
import json
from fastapi import WebSocket


@dataclass
class CrawlerProgress:
    """单个爬虫的进度"""
    name: str
    status: str  # pending, running, success, failed
    message: str = ""

    def to_dict(self):
        return {
            "name": self.name,
            "status": self.status,
            "message": self.message
        }


@dataclass
class MovieProgress:
    """单个影片的进度"""
    dvdid: str
    step: str
    step_index: int
    total_steps: int
    crawler_progress: Dict[str, CrawlerProgress] = field(default_factory=dict)
    files: List[str] = field(default_factory=list)

    def to_dict(self):
        return {
            "dvdid": self.dvdid,
            "step": self.step,
            "step_index": self.step_index,
            "total_steps": self.total_steps,
            "crawler_progress": {k: v.to_dict() for k, v in self.crawler_progress.items()},
            "files": self.files
        }


@dataclass
class TaskProgress:
    """整体任务的进度"""
    status: str  # idle, running, completed, error, stopped
    total_movies: int = 0
    completed_movies: int = 0
    current_movie: Optional[MovieProgress] = None
    error_message: str = ""

    def to_dict(self):
        return {
            "status": self.status,
            "total_movies": self.total_movies,
            "completed_movies": self.completed_movies,
            "current_movie": self.current_movie.to_dict() if self.current_movie else None,
            "error_message": self.error_message
        }


class ProgressTracker:
    """进度追踪器，管理WebSocket连接和进度广播"""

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
        self.active_connections: List[WebSocket] = []
        self.progress: TaskProgress = TaskProgress(status="idle")
        self._lock = asyncio.Lock()

    async def connect(self, websocket: WebSocket):
        """接受新的WebSocket连接"""
        await websocket.accept()
        async with self._lock:
            self.active_connections.append(websocket)
        # 发送当前进度
        await websocket.send_json({
            "type": "progress",
            "data": self.progress.to_dict()
        })

    async def disconnect(self, websocket: WebSocket):
        """断开WebSocket连接"""
        async with self._lock:
            if websocket in self.active_connections:
                self.active_connections.remove(websocket)

    async def broadcast(self, message: dict):
        """向所有连接广播消息"""
        async with self._lock:
            disconnected = []
            for connection in self.active_connections:
                try:
                    await connection.send_json(message)
                except Exception:
                    disconnected.append(connection)
            for conn in disconnected:
                self.active_connections.remove(conn)

    def set_status(self, status: str, error_message: str = ""):
        """设置任务状态"""
        self.progress.status = status
        self.progress.error_message = error_message

    def set_total_movies(self, total: int):
        """设置总影片数"""
        self.progress.total_movies = total

    def set_current_movie(self, movie_progress: MovieProgress):
        """设置当前处理的影片"""
        self.progress.current_movie = movie_progress

    def increment_completed(self):
        """增加已完成数量"""
        self.progress.completed_movies += 1

    def reset(self):
        """重置进度"""
        self.progress = TaskProgress(status="idle")

    def get_progress(self) -> TaskProgress:
        """获取当前进度"""
        return self.progress

    async def broadcast_progress(self):
        """广播当前进度"""
        await self.broadcast({
            "type": "progress",
            "data": self.progress.to_dict()
        })

    async def broadcast_movie_start(self, dvdid: str, files: List[str], total_steps: int):
        """广播开始处理影片"""
        movie_progress = MovieProgress(
            dvdid=dvdid,
            step="启动并发任务",
            step_index=0,
            total_steps=total_steps,
            files=files
        )
        self.set_current_movie(movie_progress)
        await self.broadcast_progress()

    async def broadcast_movie_step(self, step: str, step_index: int):
        """广播影片处理步骤"""
        if self.progress.current_movie:
            self.progress.current_movie.step = step
            self.progress.current_movie.step_index = step_index
            await self.broadcast_progress()

    async def broadcast_crawler_status(self, crawler_name: str, status: str, message: str = ""):
        """广播爬虫状态"""
        if self.progress.current_movie:
            self.progress.current_movie.crawler_progress[crawler_name] = CrawlerProgress(
                name=crawler_name,
                status=status,
                message=message
            )
            await self.broadcast_progress()

    async def broadcast_movie_complete(self, success: bool = True):
        """广播影片处理完成"""
        if success:
            self.increment_completed()
        self.progress.current_movie = None
        await self.broadcast_progress()

    async def broadcast_task_complete(self, status: str = "completed"):
        """广播任务完成"""
        self.set_status(status)
        await self.broadcast_progress()


# 全局进度追踪器实例
def get_tracker() -> ProgressTracker:
    """获取全局进度追踪器实例"""
    return ProgressTracker()
