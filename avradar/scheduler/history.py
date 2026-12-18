"""扫描历史记录：持久化影片整理结果 + 进度事件归档"""
import os
import json
import threading
import logging
from datetime import datetime
from typing import Dict, List, Optional
from dataclasses import dataclass, asdict, field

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
    favorite: bool = False    # 收藏（反向保留豁免标记）
    success_at: str = ''      # 最近一次成功时刻（到期计时起点；空=旧记录回退 last_attempt）
    size_bytes: int = 0       # 输出目录树大小（成功时统计；0=未知不计入总量）
    subtitle_files: List[str] = field(default_factory=list)  # 随影片转移的外挂字幕源路径（移动模式下源已不在原位，删除时跳过）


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
                now = datetime.now().isoformat()
                self.records[key].last_attempt = now
                self.records[key].success_at = now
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

    def update_output_dir(self, key: str, output_dir: str, basename: str = None,
                          subtitle_files: List[str] = None):
        """更新记录的输出目录、basename、字幕源路径与输出目录树大小"""
        with self._lock:
            if key in self.records:
                self.records[key].output_dir = output_dir
                if basename:
                    self.records[key].basename = basename
                if subtitle_files:
                    self.records[key].subtitle_files = list(subtitle_files)
                self.records[key].size_bytes = self._dir_size(output_dir)
                self._save()

    @staticmethod
    def _dir_size(path: str) -> int:
        """目录树内全部文件 st_size 之和；目录不存在/不可读返回 0"""
        total = 0
        if path and os.path.isdir(path):
            for dirpath, _, filenames in os.walk(path):
                for fn in filenames:
                    try:
                        total += os.path.getsize(os.path.join(dirpath, fn))
                    except OSError:
                        continue
        return total

    def set_favorite(self, key: str, favorite: bool) -> bool:
        """设置收藏标记（任意状态可收藏）"""
        with self._lock:
            if key in self.records:
                self.records[key].favorite = bool(favorite)
                self._save()
                return True
            return False

    def is_favorite(self, key: str) -> bool:
        """锁内读取收藏状态（清理器删除前复查用）"""
        with self._lock:
            record = self.records.get(key)
            return bool(record.favorite) if record else False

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

    def get_all(self, status_filter: str = None, favorite: bool = None) -> List[ScanResult]:
        """获取记录，支持按状态与收藏过滤"""
        with self._lock:
            records = list(self.records.values())
        if status_filter and status_filter != 'all':
            records = [r for r in records if r.status == status_filter]
        if favorite is not None:
            records = [r for r in records if r.favorite == favorite]
        return records

    def get_statistics(self) -> Dict[str, int]:
        """获取统计信息"""
        with self._lock:
            return {
                "total": len(self.records),
                "success": len([r for r in self.records.values() if r.status == 'success']),
                "failed": len([r for r in self.records.values() if r.status == 'failed']),
                "pending": len([r for r in self.records.values() if r.status == 'pending']),
                "favorite": len([r for r in self.records.values() if r.favorite]),
                "total_size": sum(r.size_bytes for r in self.records.values() if r.status == 'success')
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
    subtitle_files: List[str] = field(default_factory=list)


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
        subtitle_files=list(event.get('subtitle_files') or []),
    )


def record_outcome(history: ScanHistory, outcome: ScanOutcome) -> str:
    """写入历史记录；already_exists 视为成功。返回 'success'|'failed'|'exists'"""
    if not outcome.success:
        history.mark_failed(outcome.dvdid, outcome.error or '未知错误')
        return 'failed'
    history.mark_success(outcome.dvdid)
    if outcome.save_dir:
        history.update_output_dir(outcome.dvdid, outcome.save_dir,
                                  outcome.basename or None, outcome.subtitle_files or None)
    return 'exists' if outcome.already_exists else 'success'


def is_expired(record: ScanResult, retain_days: int, now: datetime = None) -> bool:
    """反向保留到期判定：success 且未收藏且距成功时刻超过 retain_days 天（严格大于）"""
    if record.status != 'success' or record.favorite:
        return False
    now = now or datetime.now()
    ref = record.success_at or record.last_attempt
    try:
        success_time = datetime.fromisoformat(ref)
    except (ValueError, TypeError):
        return False
    return (now - success_time).total_seconds() > retain_days * 86400
