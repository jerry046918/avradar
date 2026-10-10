"""定时任务执行日志的持久化"""
import os
import json
import logging
from datetime import datetime
from typing import Dict, Any, List, Optional
from dataclasses import dataclass, field, asdict

logger = logging.getLogger(__name__)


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

    def complete_log(self, log_id: str, status: str, scanned_count: int = 0,
                     processed_count: int = 0,
                     success_count: int = 0, failed_count: int = 0, skipped_count: int = 0,
                     error_message: str = "", details: List = None):
        """完成执行日志"""
        return self.update_log(
            log_id,
            end_time=datetime.now().isoformat(),
            status=status,
            scanned_count=scanned_count,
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
