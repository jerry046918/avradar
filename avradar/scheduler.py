"""定时扫描调度器"""
import os
import json
import asyncio
import logging
import threading
from pathlib import Path
from datetime import datetime
from typing import List, Optional, Dict, Any
from dataclasses import dataclass, field, asdict

logger = logging.getLogger(__name__)


@dataclass
class ScanResult:
    """扫描结果记录"""
    dvdid: str
    cid: Optional[str]
    files: List[str]
    status: str  # pending, success, failed
    last_attempt: str
    output_dir: str = ""      # 输出目录路径
    attempt_count: int = 0
    error_message: str = ""


@dataclass
class TaskExecutionLog:
    """定时任务执行日志"""
    id: str  # 唯一标识，使用时间戳
    start_time: str
    end_time: Optional[str] = None
    trigger_type: str = "scheduled"  # scheduled, manual
    status: str = "running"  # running, success, failed, partial
    scanned_count: int = 0
    processed_count: int = 0
    success_count: int = 0
    failed_count: int = 0
    skipped_count: int = 0
    error_message: str = ""
    details: List[Dict[str, Any]] = field(default_factory=list)

    def to_dict(self):
        return asdict(self)


class ExecutionLogManager:
    """执行日志管理器"""

    def __init__(self, log_file: str = None, max_logs: int = 100):
        if log_file is None:
            data_dir = os.environ.get('AVRADAR_DATA_DIR') or os.environ.get('JAVSP_DATA_DIR', '/app/config')
            log_file = os.path.join(data_dir, 'task_logs.json')
        self.log_file = log_file
        self.max_logs = max_logs
        self.logs: List[TaskExecutionLog] = []
        self._load()

    def _load(self):
        """从文件加载日志"""
        if os.path.exists(self.log_file):
            try:
                with open(self.log_file, 'r', encoding='utf-8') as f:
                    data = json.load(f)
                    self.logs = [TaskExecutionLog(**log) for log in data]
                logger.info(f"已加载 {len(self.logs)} 条执行日志")
            except Exception as e:
                logger.error(f"加载执行日志失败: {e}")
                self.logs = []

    def _save(self):
        """保存日志到文件"""
        try:
            os.makedirs(os.path.dirname(self.log_file), exist_ok=True)
            data = [log.to_dict() for log in self.logs]
            with open(self.log_file, 'w', encoding='utf-8') as f:
                json.dump(data, f, ensure_ascii=False, indent=2)
        except Exception as e:
            logger.error(f"保存执行日志失败: {e}")

    def create_log(self, trigger_type: str = "scheduled") -> TaskExecutionLog:
        """创建新的执行日志"""
        log = TaskExecutionLog(
            id=datetime.now().strftime("%Y%m%d_%H%M%S"),
            start_time=datetime.now().isoformat(),
            trigger_type=trigger_type,
            status="running"
        )
        # 添加到列表开头
        self.logs.insert(0, log)
        # 限制日志数量
        if len(self.logs) > self.max_logs:
            self.logs = self.logs[:self.max_logs]
        self._save()
        return log

    def update_log(self, log_id: str, **kwargs):
        """更新执行日志"""
        for log in self.logs:
            if log.id == log_id:
                for key, value in kwargs.items():
                    if hasattr(log, key):
                        setattr(log, key, value)
                self._save()
                return log
        return None

    def complete_log(self, log_id: str, status: str, processed_count: int = 0,
                     success_count: int = 0, failed_count: int = 0, skipped_count: int = 0,
                     error_message: str = "", details: List = None):
        """完成执行日志"""
        return self.update_log(
            log_id,
            end_time=datetime.now().isoformat(),
            status=status,
            processed_count=processed_count,
            success_count=success_count,
            failed_count=failed_count,
            skipped_count=skipped_count,
            error_message=error_message,
            details=details or []
        )

    def get_logs(self, page: int = 1, page_size: int = 20) -> Dict[str, Any]:
        """获取日志列表（分页）"""
        total = len(self.logs)
        start = (page - 1) * page_size
        end = start + page_size
        return {
            "logs": [log.to_dict() for log in self.logs[start:end]],
            "pagination": {
                "page": page,
                "page_size": page_size,
                "total": total,
                "total_pages": (total + page_size - 1) // page_size if total > 0 else 0
            }
        }

    def get_log(self, log_id: str) -> Optional[TaskExecutionLog]:
        """获取单个日志详情"""
        for log in self.logs:
            if log.id == log_id:
                return log
        return None

    def delete_log(self, log_id: str) -> bool:
        """删除指定日志"""
        for i, log in enumerate(self.logs):
            if log.id == log_id:
                self.logs.pop(i)
                self._save()
                return True
        return False

    def clear_logs(self):
        """清除所有日志"""
        self.logs = []
        self._save()

    def get_statistics(self) -> Dict[str, Any]:
        """获取执行统计"""
        if not self.logs:
            return {
                "total_runs": 0,
                "success_runs": 0,
                "failed_runs": 0,
                "total_processed": 0,
                "total_success": 0,
                "total_failed": 0
            }

        success_runs = sum(1 for log in self.logs if log.status == "success")
        failed_runs = sum(1 for log in self.logs if log.status == "failed")
        total_processed = sum(log.processed_count for log in self.logs)
        total_success = sum(log.success_count for log in self.logs)
        total_failed = sum(log.failed_count for log in self.logs)

        return {
            "total_runs": len(self.logs),
            "success_runs": success_runs,
            "failed_runs": failed_runs,
            "total_processed": total_processed,
            "total_success": total_success,
            "total_failed": total_failed
        }


class ScanHistory:
    """扫描历史记录，用于追踪失败的影片"""

    def __init__(self, history_file: str = None):
        if history_file is None:
            # 优先使用环境变量，否则使用默认路径
            history_file = (os.environ.get('AVRADAR_DATA_DIR') or os.environ.get('JAVSP_DATA_DIR', '/app/config')) + '/scan_history.json'
        self.history_file = history_file
        self.records: Dict[str, ScanResult] = {}
        self._lock = threading.Lock()
        self._load()

    def _load(self):
        """从文件加载历史记录"""
        if os.path.exists(self.history_file):
            try:
                with open(self.history_file, 'r', encoding='utf-8') as f:
                    data = json.load(f)
                    for key, value in data.items():
                        self.records[key] = ScanResult(**value)
                logger.info(f"已加载 {len(self.records)} 条扫描历史记录")
            except Exception as e:
                logger.error(f"加载扫描历史失败: {e}")
                self.records = {}

    def _save(self):
        """保存历史记录到文件"""
        try:
            os.makedirs(os.path.dirname(self.history_file), exist_ok=True)
            data = {k: asdict(v) for k, v in self.records.items()}
            with open(self.history_file, 'w', encoding='utf-8') as f:
                json.dump(data, f, ensure_ascii=False, indent=2)
        except Exception as e:
            logger.error(f"保存扫描历史失败: {e}")

    def add_pending(self, dvdid: str, cid: Optional[str], files: List[str]):
        """添加待处理的影片"""
        with self._lock:
            key = dvdid or cid
            if key in self.records:
                # 已存在的记录，如果是成功状态则跳过
                if self.records[key].status == 'success':
                    return False
                # 更新文件列表
                self.records[key].files = files
            else:
                self.records[key] = ScanResult(
                    dvdid=dvdid,
                    cid=cid,
                    files=files,
                    status='pending',
                    last_attempt=datetime.now().isoformat()
                )
            return True

    def mark_success(self, dvdid: str):
        """标记为成功"""
        with self._lock:
            key = dvdid
            if key in self.records:
                self.records[key].status = 'success'
                self.records[key].last_attempt = datetime.now().isoformat()
                self._save()

    def mark_failed(self, dvdid: str, error: str = ""):
        """标记为失败"""
        with self._lock:
            key = dvdid
            if key in self.records:
                self.records[key].status = 'failed'
                self.records[key].error_message = error
                self.records[key].attempt_count += 1
                self.records[key].last_attempt = datetime.now().isoformat()
                self._save()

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

    def get_failed(self) -> List[ScanResult]:
        """获取所有失败的记录"""
        with self._lock:
            return [r for r in self.records.values() if r.status == 'failed']

    def get_pending(self) -> List[ScanResult]:
        """获取所有待处理的记录"""
        with self._lock:
            return [r for r in self.records.values() if r.status == 'pending']

    def get_unprocessed(self, include_failed: bool = True) -> List[ScanResult]:
        """获取所有未成功处理的记录"""
        with self._lock:
            results = [r for r in self.records.values()
                       if r.status == 'pending' or (include_failed and r.status == 'failed')]
            return results

    def clear_success(self):
        """清除成功的记录"""
        with self._lock:
            self.records = {k: v for k, v in self.records.items() if v.status != 'success'}
            self._save()

    def get_all(self, status_filter: str = None) -> List[ScanResult]:
        """获取所有记录，支持按状态过滤"""
        with self._lock:
            if status_filter and status_filter != 'all':
                return [r for r in self.records.values() if r.status == status_filter]
            return list(self.records.values())

    def get_statistics(self) -> Dict[str, int]:
        """获取统计信息"""
        with self._lock:
            return {
                "total": len(self.records),
                "success": len([r for r in self.records.values() if r.status == 'success']),
                "failed": len([r for r in self.records.values() if r.status == 'failed']),
                "pending": len([r for r in self.records.values() if r.status == 'pending'])
            }

    def delete_record(self, key: str) -> bool:
        """删除指定记录"""
        with self._lock:
            if key in self.records:
                del self.records[key]
                self._save()
                return True
            return False

    def clear_all(self):
        """清除所有记录"""
        with self._lock:
            self.records = {}
            self._save()

    def clear_by_status(self, status: str):
        """清除指定状态的记录"""
        with self._lock:
            self.records = {k: v for k, v in self.records.items() if v.status != status}
            self._save()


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
                status = 'success' if result.get('success', True) else 'failed'

                self.execution_logs.complete_log(
                    exec_log.id,
                    status=status,
                    processed_count=processed,
                    success_count=success,
                    failed_count=failed,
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


# 全局调度器实例
def get_scheduler() -> ScanScheduler:
    """获取全局调度器实例"""
    return ScanScheduler()
