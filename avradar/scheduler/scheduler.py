"""定时扫描调度器（线程循环与手动触发）"""
import threading
import logging
from datetime import datetime
from typing import Any, Dict, Optional

from avradar.scheduler.history import ScanHistory
from avradar.scheduler.logs import ExecutionLogManager
from avradar.scheduler.deletion_log import DeletionLogManager

logger = logging.getLogger(__name__)


class ScanScheduler:
    """定时扫描调度器"""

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
        self.interval_minutes = 30
        self.retry_failed = True
        self.last_scan_time: Optional[datetime] = None
        self.scan_count = 0
        self._stop_event = threading.Event()
        self._thread: Optional[threading.Thread] = None
        self.history = ScanHistory()
        self.execution_logs = ExecutionLogManager()
        self.deletion_log = DeletionLogManager()
        self._scan_callback = None
        self._lock = threading.Lock()
        self._current_log_id: Optional[str] = None

    def configure(self, enabled: bool, interval_minutes: int, retry_failed: bool):
        """配置调度器"""
        self.enabled = enabled
        self.interval_minutes = max(1, min(1440, interval_minutes))
        self.retry_failed = retry_failed
        logger.info(f"调度器配置: enabled={enabled}, interval={interval_minutes}min, retry_failed={retry_failed}")

    def set_scan_callback(self, callback):
        """设置扫描回调函数"""
        self._scan_callback = callback

    def start(self):
        """启动调度器"""
        if self._thread and self._thread.is_alive():
            logger.warning("调度器已在运行中")
            return

        if not self.enabled:
            logger.info("定时扫描未启用")
            return

        if not self._scan_callback:
            logger.warning("未设置扫描回调函数，无法启动定时扫描")
            return

        self._stop_event.clear()
        self._thread = threading.Thread(target=self._run_loop, daemon=True)
        self._thread.start()
        logger.info(f"定时扫描调度器已启动，间隔 {self.interval_minutes} 分钟，即将开始首次扫描")

    def stop(self):
        """停止调度器"""
        self._stop_event.set()
        if self._thread:
            self._thread.join(timeout=5)
        logger.info("定时扫描调度器已停止")

    def _run_loop(self):
        """调度循环"""
        while not self._stop_event.is_set():
            try:
                self._do_scan()
            except Exception as e:
                logger.exception(f"定时扫描出错: {e}")

            # 等待下一次扫描
            self._stop_event.wait(self.interval_minutes * 60)

    def _do_scan(self, trigger_type: str = "scheduled"):
        """执行扫描"""
        if not self._scan_callback:
            logger.warning("未设置扫描回调函数")
            return

        self.last_scan_time = datetime.now()
        self.scan_count += 1

        # 创建执行日志
        exec_log = self.execution_logs.create_log(trigger_type=trigger_type)
        self._current_log_id = exec_log.id

        logger.info(f"开始定时扫描 (第 {self.scan_count} 次), 日志ID: {exec_log.id}")

        try:
            # 调用回调函数执行扫描和刮削
            result = self._scan_callback(
                include_failed=self.retry_failed,
                failed_records=self.history.get_failed() if self.retry_failed else []
            )
            logger.info(f"定时扫描完成: {result}")

            # 更新执行日志
            if isinstance(result, dict):
                processed = result.get('processed', 0)
                success = result.get('success_count', processed)
                failed = result.get('failed_count', 0)
                skipped = result.get('skipped_count', 0)
                status = 'success' if result.get('success', True) else 'failed'

                self.execution_logs.complete_log(
                    exec_log.id,
                    status=status,
                    processed_count=processed,
                    success_count=success,
                    failed_count=failed,
                    skipped_count=skipped,
                    scanned_count=processed + skipped,
                    error_message=result.get('message', '')
                )
            else:
                self.execution_logs.complete_log(
                    exec_log.id,
                    status='success',
                    error_message=str(result)
                )

        except Exception as e:
            logger.exception(f"定时扫描执行失败: {e}")
            self.execution_logs.complete_log(
                exec_log.id,
                status='failed',
                error_message=str(e)
            )
        finally:
            self._current_log_id = None

    def get_status(self) -> Dict[str, Any]:
        """获取调度器状态"""
        return {
            "enabled": self.enabled,
            "running": self._thread.is_alive() if self._thread else False,
            "interval_minutes": self.interval_minutes,
            "retry_failed": self.retry_failed,
            "last_scan_time": self.last_scan_time.isoformat() if self.last_scan_time else None,
            "scan_count": self.scan_count,
            "pending_count": len(self.history.get_pending()),
            "failed_count": len(self.history.get_failed())
        }

    def trigger_scan(self):
        """手动触发一次扫描"""
        if self._scan_callback:
            threading.Thread(target=self._do_scan, kwargs={"trigger_type": "manual"}, daemon=True).start()
            return True
        return False


def get_scheduler() -> ScanScheduler:
    """获取全局调度器实例"""
    return ScanScheduler()
