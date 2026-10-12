"""扫描历史记录：持久化影片整理结果 + 进度事件归档"""
import os
import json
import threading
import logging
from datetime import datetime
from typing import Dict, List, Optional
from dataclasses import dataclass, asdict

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
    basename: str = ""        # 整理时生成的basename（含属性后缀，封面按它定位）
    attempt_count: int = 0
    error_message: str = ""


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
                # 成功后清掉此前失败留下的错误文案，避免前端展示自相矛盾的状态
                self.records[key].error_message = ''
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

    def update_output_dir(self, key: str, output_dir: str, basename: str = None):
        """更新记录的输出目录与整理时的basename"""
        with self._lock:
            if key in self.records:
                self.records[key].output_dir = output_dir
                if basename:
                    self.records[key].basename = basename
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


@dataclass
class ScanOutcome:
    """从进度事件提取的单部影片整理结果"""
    dvdid: str
    success: bool
    already_exists: bool = False
    save_dir: str = ''
    basename: str = ''
    error: str = ''


def classify_progress_event(event: dict) -> Optional[ScanOutcome]:
    """从进度事件提取历史记录所需结果；非 movie_complete 事件返回 None"""
    if event.get('type') != 'movie_complete':
        return None
    dvdid = event.get('dvdid')
    if not dvdid:
        return None
    already = bool(event.get('already_exists'))
    return ScanOutcome(
        dvdid=dvdid,
        # already_exists 意味着目标文件已存在（此前已整理成功），优先于 success 标志
        success=True if already else event.get('success', True),
        already_exists=already,
        save_dir=event.get('save_dir', '') or '',
        basename=event.get('basename', '') or '',
        error=event.get('error', '') or '',
    )


def record_outcome(history: ScanHistory, outcome: ScanOutcome) -> str:
    """写入历史记录；already_exists 视为成功。返回 'success'|'failed'|'exists'"""
    if not outcome.success:
        history.mark_failed(outcome.dvdid, outcome.error or '未知错误')
        return 'failed'
    history.mark_success(outcome.dvdid)
    if outcome.save_dir:
        history.update_output_dir(outcome.dvdid, outcome.save_dir,
                                  outcome.basename or None)
    return 'exists' if outcome.already_exists else 'success'
