"""任务管理器，管理刮削任务的执行"""
import asyncio
import logging
import threading
from typing import List, Optional, Callable
from pathlib import Path

from avradar.datatype import Movie
from avradar.scanner import scan_movies
from avradar.progress_tracker import get_tracker
from avradar.config import Cfg
from avradar.scheduler import get_scheduler

logger = logging.getLogger(__name__)


class TaskManager:
    """任务管理器，管理扫描和刮削任务"""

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
        self.tracker = get_tracker()
        self._stop_flag = threading.Event()
        self._is_running = False
        self._current_task: Optional[asyncio.Task] = None

    def is_running(self) -> bool:
        """检查任务是否正在运行"""
        return self._is_running

    def scan_movies_sync(self, root: str) -> List[Movie]:
        """同步扫描影片"""
        import os
        original_dir = os.getcwd()
        try:
            os.chdir(root)
            return scan_movies(root)
        finally:
            os.chdir(original_dir)

    async def scan_movies(self, root: str) -> List[dict]:
        """扫描指定目录的影片"""
        if not Path(root).exists():
            raise ValueError(f"目录不存在: {root}")

        # 在线程池中执行同步扫描
        loop = asyncio.get_event_loop()
        movies = await loop.run_in_executor(None, self.scan_movies_sync, root)

        # 获取调度器的历史记录
        scheduler = get_scheduler()

        # 过滤已成功的影片，返回简化的影片信息
        result = []
        skipped_count = 0
        for movie in movies:
            key = movie.dvdid or movie.cid
            # 检查是否已在历史记录中标记为成功
            if key:
                record = scheduler.history.records.get(key)
                if record and record.status == 'success':
                    skipped_count += 1
                    logger.debug(f"跳过已成功的影片: {key}")
                    continue
            result.append({
                "dvdid": movie.dvdid,
                "cid": movie.cid,
                "data_src": movie.data_src,
                "files": movie.files,
                "uncensored": movie.uncensored,
                "hard_sub": movie.hard_sub
            })

        if skipped_count > 0:
            logger.info(f"跳过 {skipped_count} 部已完成的影片")

        return result

    async def start_scraping(self, movies: List[dict], root: str):
        """开始刮削任务"""
        if self._is_running:
            raise RuntimeError("已有任务在运行中")

        self._is_running = True
        self._stop_flag.clear()
        self.tracker.reset()
        self.tracker.set_status("running")
        self.tracker.set_total_movies(len(movies))

        # 导入需要的模块
        from avradar.core import run_normal_mode_with_callback
        from avradar.datatype import Movie

        # 重建Movie对象
        movie_objects = []
        for m in movies:
            if m.get("cid") and not m.get("dvdid"):
                movie = Movie(cid=m["cid"])
                movie.data_src = m.get("data_src", "cid")
            else:
                movie = Movie(m.get("dvdid"))
                movie.data_src = m.get("data_src", "normal")
                if m.get("cid"):
                    movie.cid = m["cid"]
            movie.files = m.get("files", [])
            movie.uncensored = m.get("uncensored", False)
            movie.hard_sub = m.get("hard_sub", False)
            movie_objects.append(movie)

        # 添加到扫描历史记录
        scheduler = get_scheduler()
        for movie in movie_objects:
            scheduler.history.add_pending(
                movie.dvdid,
                movie.cid,
                movie.files
            )

        # 在线程池中运行刮削
        loop = asyncio.get_event_loop()

        async def progress_callback(progress_data):
            """进度回调函数"""
            if self._stop_flag.is_set():
                return

            if progress_data["type"] == "movie_start":
                await self.tracker.broadcast_movie_start(
                    progress_data["dvdid"],
                    progress_data["files"],
                    progress_data["total_steps"]
                )
            elif progress_data["type"] == "step":
                await self.tracker.broadcast_movie_step(
                    progress_data["step"],
                    progress_data["step_index"]
                )
            elif progress_data["type"] == "movie_complete":
                success = progress_data.get("success", True)
                dvdid = progress_data.get("dvdid")

                # 标记历史记录（目标已存在视为成功）
                if dvdid:
                    scheduler = get_scheduler()
                    if success:
                        scheduler.history.mark_success(dvdid)
                        save_dir = progress_data.get("save_dir", "")
                        if save_dir:
                            scheduler.history.update_output_dir(dvdid, save_dir)
                        logger.info(f"影片 {dvdid} 刮削成功，已记录")
                    else:
                        error = progress_data.get("error", "未知错误")
                        scheduler.history.mark_failed(dvdid, error)
                        logger.warning(f"影片 {dvdid} 刮削失败: {error}")

                await self.tracker.broadcast_movie_complete(success)
            elif progress_data["type"] == "crawler_done":
                await self.tracker.broadcast_crawler_done(
                    progress_data["name"],
                    progress_data["status"],
                    progress_data.get("detail", "")
                )
            elif progress_data["type"] == "task_stopped":
                # 用户停止任务，立即广播停止状态（线程收尾会再次确认）
                self.tracker.set_status("stopped")
                await self.tracker.broadcast_progress()

        def run_scraping():
            """在线程中运行刮削"""
            try:
                run_normal_mode_with_callback(
                    movie_objects,
                    progress_callback=progress_callback,
                    stop_flag=self._stop_flag
                )
            except Exception as e:
                logger.exception(f"刮削任务出错: {e}")
                return False
            return True

        # 运行刮削任务
        success = await loop.run_in_executor(None, run_scraping)

        # 更新状态
        if self._stop_flag.is_set():
            self.tracker.set_status("stopped")
        elif success:
            self.tracker.set_status("completed")
        else:
            self.tracker.set_status("error")

        self._is_running = False
        await self.tracker.broadcast_progress()

    def stop_task(self):
        """停止当前任务"""
        if self._is_running:
            self._stop_flag.set()
            return True
        return False

    def get_status(self) -> dict:
        """获取当前任务状态"""
        progress = self.tracker.get_progress()
        return progress.to_dict()


def get_task_manager() -> TaskManager:
    """获取全局任务管理器实例"""
    return TaskManager()
