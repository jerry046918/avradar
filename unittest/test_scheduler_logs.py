"""ExecutionLogManager 参数透传测试（回归 complete_log 签名漂移）"""
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from avradar.scheduler import ExecutionLogManager, ScanHistory


def test_complete_log_accepts_all_frontend_fields(tmp_path):
    """complete_log 必须接受 TaskExecutionLog 全部统计字段并持久化（含 scanned_count）"""
    mgr = ExecutionLogManager(log_file=str(tmp_path / 'task_logs.json'))
    log = mgr.create_log(trigger_type='scheduled')

    mgr.complete_log(
        log.id, status='success',
        processed_count=3, success_count=2, failed_count=1, skipped_count=4,
        scanned_count=7, error_message='',
    )

    loaded = mgr.get_log(log.id)
    assert loaded is not None
    assert loaded.scanned_count == 7
    assert loaded.processed_count == 3
    assert loaded.success_count == 2
    assert loaded.failed_count == 1
    assert loaded.skipped_count == 4
    assert loaded.status == 'success'
    assert loaded.end_time is not None

    # 持久化往返：新实例应读到相同值
    mgr2 = ExecutionLogManager(log_file=str(tmp_path / 'task_logs.json'))
    assert mgr2.get_log(log.id).scanned_count == 7


def test_mark_success_clears_stale_error(tmp_path):
    """成功记录不得残留此前失败的 error_message（前端会原样展示）"""
    h = ScanHistory(history_file=str(tmp_path / 'scan_history.json'))
    h.add_pending('DASS-510', None, ['/app/media/DASS-510.mp4'])
    h.mark_failed('DASS-510', error='为其配置的3个抓取器均未获取到影片信息')
    assert h.records['DASS-510'].error_message != ''

    h.mark_success('DASS-510')

    rec = h.records['DASS-510']
    assert rec.status == 'success'
    assert rec.error_message == ''
    # 持久化往返同样干净
    h2 = ScanHistory(history_file=str(tmp_path / 'scan_history.json'))
    assert h2.records['DASS-510'].error_message == ''
