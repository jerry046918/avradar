"""定期清理（反向保留）：独立守护线程 + 清理用例

语义：success 且未收藏且距成功时刻超过 retain_days 天（严格大于）的记录，
源文件与输出目录一并删除并移除记录；收藏永久豁免。与手动删除共用
fsops.delete_record_files 安全核心，所有删除动作写入删除台账。
"""
import threading
import logging
from copy import copy
from datetime import datetime
from typing import Dict

from avradar.scheduler.fsops import delete_record_files
from avradar.scheduler.history import ScanHistory, is_expired

logger = logging.getLogger(__name__)

CHECK_INTERVAL_SECONDS = 1800   # 线程检查周期：日级清理粒度下 30 分钟足够反馈及时


def is_still_expired(history: ScanHistory, key: str, retain_days: int,
                     now: datetime = None) -> bool:
    """删除前的锁内复查：记录仍在、未收藏、仍到期（防快照后收藏的竞态）"""
    now = now or datetime.now()
    with history._lock:
        record = history.records.get(key)
        if record is None or record.favorite:
            return False
        snapshot = copy(record)
    return is_expired(snapshot, retain_days, now)


def run_cleanup_once(history: ScanHistory, execution_logs, deletion_log,
                     retain_days: int, now: datetime = None,
                     allowed_roots=None) -> Dict:
    """执行一轮清理：选出到期记录 → 逐条删除 → 台账/执行日志留痕 → 移除记录"""
    now = now or datetime.now()
    expired = [r for r in history.get_all('success')
               if is_expired(r, retain_days, now)]
    report = {"expired": len(expired), "deleted": 0, "freed_bytes": 0, "warnings": []}
    details = []
    keys_to_remove = []

    for record in expired:
        key = record.dvdid or record.cid
        if not key or not is_still_expired(history, key, retain_days, now):
            details.append({"dvdid": record.dvdid, "status": "skipped",
                            "reason": "删除前复查不再到期（已收藏/记录变动）"})
            continue
        result = delete_record_files(record, allowed_roots=allowed_roots)
        deletion_log.add_entry(
            dvdid=record.dvdid, cid=record.cid, trigger='cleanup',
            files=result['deleted_files'], output_dir=result['deleted_dir'],
            freed_bytes=result['freed_bytes'], warnings=result['warnings'])
        keys_to_remove.append(key)
        report['deleted'] += 1
        report['freed_bytes'] += result['freed_bytes']
        report['warnings'].extend(result['warnings'])
        details.append({"dvdid": record.dvdid, "status": "deleted",
                        "freed_bytes": result['freed_bytes'],
                        "warnings": result['warnings']})

    if expired:
        log = execution_logs.create_log(trigger_type='cleanup')
        execution_logs.complete_log(
            log.id,
            status='partial' if report['warnings'] else 'success',
            processed_count=len(expired), success_count=report['deleted'],
            error_message=(f"清理完成: 到期 {len(expired)}, 删除 {report['deleted']}, "
                           f"释放 {report['freed_bytes']} 字节"),
            details=details)
    if keys_to_remove:
        history.batch_remove_records(keys_to_remove)
    logger.info(f"定期清理: 到期 {report['expired']}, 删除 {report['deleted']}, "
                f"释放 {report['freed_bytes']} 字节, 警告 {len(report['warnings'])}")
    return report


class RetentionCleaner:
    """定期清理守护线程（单例）；生命周期由 server lifespan 管理"""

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
        self.retain_days = 7
        self.last_cleanup_time = None
        self.cleanup_count = 0
        self._stop_event = threading.Event()
        self._thread = None
        self._lock = threading.Lock()

    def configure(self, enabled: bool, retain_days: int):
        self.enabled = bool(enabled)
        self.retain_days = max(1, min(3650, int(retain_days)))
        logger.info(f"定期清理配置: enabled={self.enabled}, retain_days={self.retain_days}")

    def start(self):
        if self._thread and self._thread.is_alive():
            return
        if not self.enabled:
            logger.info("定期清理未启用")
            return
        self._stop_event.clear()
        self._thread = threading.Thread(target=self._run_loop, daemon=True)
        self._thread.start()
        logger.info(f"定期清理线程已启动，保留 {self.retain_days} 天，"
                    f"每 {CHECK_INTERVAL_SECONDS // 60} 分钟检查一次")

    def stop(self):
        self._stop_event.set()
        if self._thread:
            self._thread.join(timeout=5)
        logger.info("定期清理线程已停止")

    def _run_loop(self):
        while not self._stop_event.is_set():
            if self.enabled:
                try:
                    self.run_once()
                except Exception as e:
                    logger.exception(f"定期清理出错: {e}")
            self._stop_event.wait(CHECK_INTERVAL_SECONDS)

    def run_once(self) -> Dict:
        """手动/线程共用的单轮执行入口（依赖经调度器单例解析）"""
        from avradar.scheduler.scheduler import get_scheduler
        from avradar.config import Cfg
        scheduler = get_scheduler()
        report = run_cleanup_once(
            history=scheduler.history,
            execution_logs=scheduler.execution_logs,
            deletion_log=scheduler.deletion_log,
            retain_days=Cfg().retention.retain_days)
        with self._lock:
            self.last_cleanup_time = datetime.now().isoformat()
            self.cleanup_count += 1
        return report

    def get_status(self) -> Dict:
        return {
            "enabled": self.enabled,
            "retain_days": self.retain_days,
            "last_cleanup_time": self.last_cleanup_time,
            "cleanup_count": self.cleanup_count,
        }


def get_retention_cleaner() -> RetentionCleaner:
    """获取全局清理器实例"""
    return RetentionCleaner()
