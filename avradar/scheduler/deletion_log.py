"""删除台账：所有删除动作（自动清理/手动删除）的持久审计记录"""
import os
import json
import threading
import logging
from datetime import datetime
from typing import Dict, Any, List, Optional
from dataclasses import dataclass, asdict

logger = logging.getLogger(__name__)


@dataclass
class DeletionEntry:
    """单条删除记录：何时删了什么番号的哪些路径、释放了多少空间"""
    id: str                 # 时间戳_序号（同秒内递增，避免批量删除撞号）
    dvdid: str
    cid: Optional[str]
    deleted_at: str
    trigger: str            # cleanup（自动清理） / manual（手动删除）
    files: List[str]        # 实际删除的源文件路径
    output_dir: str         # 实际删除的输出目录（空=未删）
    freed_bytes: int
    warnings: List[str]


class DeletionLogManager:
    """删除台账管理器（append-only，上限滚动淘汰）"""

    def __init__(self, log_file: str = None, max_entries: int = 2000):
        if log_file is None:
            data_dir = os.environ.get('AVRADAR_DATA_DIR') or os.environ.get('JAVSP_DATA_DIR', '/app/config')
            log_file = os.path.join(data_dir, 'deletion_log.json')
        self.log_file = log_file
        self.max_entries = max_entries
        self.entries: List[DeletionEntry] = []
        self._lock = threading.Lock()
        self._seq = 0
        self._load()

    def _load(self):
        if os.path.exists(self.log_file):
            try:
                with open(self.log_file, 'r', encoding='utf-8') as f:
                    data = json.load(f)
                self.entries = [DeletionEntry(**e) for e in data]
                logger.info(f"已加载 {len(self.entries)} 条删除台账")
            except Exception as e:
                logger.error(f"加载删除台账失败: {e}")
                self.entries = []

    def _save(self):
        try:
            os.makedirs(os.path.dirname(self.log_file), exist_ok=True)
            with open(self.log_file, 'w', encoding='utf-8') as f:
                json.dump([asdict(e) for e in self.entries], f, ensure_ascii=False, indent=2)
        except Exception as e:
            logger.error(f"保存删除台账失败: {e}")

    def add_entry(self, dvdid: str, cid: Optional[str], trigger: str,
                  files: List[str], output_dir: str, freed_bytes: int,
                  warnings: List[str]) -> DeletionEntry:
        with self._lock:
            now = datetime.now()
            self._seq += 1
            entry = DeletionEntry(
                id=now.strftime('%Y%m%d_%H%M%S') + f'_{self._seq}',
                dvdid=dvdid, cid=cid, deleted_at=now.isoformat(), trigger=trigger,
                files=list(files or []), output_dir=output_dir or '',
                freed_bytes=int(freed_bytes or 0), warnings=list(warnings or []))
            self.entries.insert(0, entry)
            if len(self.entries) > self.max_entries:
                self.entries = self.entries[:self.max_entries]
            self._save()
            return entry

    def get_logs(self, page: int = 1, page_size: int = 20, search: str = None) -> Dict[str, Any]:
        with self._lock:
            entries = list(self.entries)
        if search:
            s = search.lower()
            entries = [e for e in entries
                       if s in (e.dvdid or '').lower() or s in (e.cid or '').lower()]
        total = len(entries)
        start = (page - 1) * page_size
        return {
            "logs": [asdict(e) for e in entries[start:start + page_size]],
            "pagination": {
                "page": page, "page_size": page_size, "total": total,
                "total_pages": (total + page_size - 1) // page_size if total > 0 else 0,
            },
        }

    def clear_logs(self):
        with self._lock:
            self.entries = []
            self._save()

    def get_statistics(self) -> Dict[str, Any]:
        with self._lock:
            return {
                "total_entries": len(self.entries),
                "total_freed_bytes": sum(e.freed_bytes for e in self.entries),
            }
