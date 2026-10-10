"""进度事件 → 历史记录共享逻辑的测试（Task 4 DRY 合并）"""
import sys
from pathlib import Path
sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from avradar.scheduler.history import ScanHistory, ScanOutcome, classify_progress_event, record_outcome


def _history(tmp_path):
    return ScanHistory(history_file=str(tmp_path / 'history.json'))


def test_classify_ignores_non_complete_events():
    assert classify_progress_event({'type': 'movie_start', 'dvdid': 'X-1'}) is None
    assert classify_progress_event({'type': 'step', 'step': '翻译影片信息'}) is None


def test_classify_success_and_exists_and_failed():
    ok = classify_progress_event({'type': 'movie_complete', 'dvdid': 'X-1', 'success': True, 'save_dir': '/o/X-1'})
    assert ok == ScanOutcome(dvdid='X-1', success=True, save_dir='/o/X-1')
    ex = classify_progress_event({'type': 'movie_complete', 'dvdid': 'X-2', 'success': True, 'already_exists': True})
    assert ex.already_exists is True
    bad = classify_progress_event({'type': 'movie_complete', 'dvdid': 'X-3', 'success': False, 'error': 'ValueError: x'})
    assert bad.success is False and bad.error == 'ValueError: x'


def test_record_outcome_semantics(tmp_path):
    h = _history(tmp_path)
    h.add_pending('X-1', None, ['/a.mp4']); h.add_pending('X-2', None, ['/b.mp4']); h.add_pending('X-3', None, ['/c.mp4'])
    assert record_outcome(h, ScanOutcome(dvdid='X-1', success=True, save_dir='/o/X-1')) == 'success'
    assert record_outcome(h, ScanOutcome(dvdid='X-2', success=True, already_exists=True, save_dir='/o/X-2')) == 'exists'
    assert record_outcome(h, ScanOutcome(dvdid='X-3', success=False, error='boom')) == 'failed'
    assert h.records['X-1'].status == 'success' and h.records['X-1'].output_dir == '/o/X-1'
    assert h.records['X-2'].status == 'success'
    assert h.records['X-3'].status == 'failed' and 'boom' in h.records['X-3'].error_message


def test_classify_already_exists_forces_success():
    """already_exists 意味着此前已整理成功，优先于 success 标志（旧定时流语义）"""
    out = classify_progress_event({'type': 'movie_complete', 'dvdid': 'X-9', 'success': False, 'already_exists': True})
    assert out.success is True and out.already_exists is True
    h_out = classify_progress_event({'type': 'movie_complete', 'dvdid': 'X-9', 'success': True, 'already_exists': True})
    assert h_out.success is True


def test_record_failed_defaults_error_message(tmp_path):
    """失败事件缺 error 时持久化 '未知错误'，与 task_manager 日志口径一致"""
    h = _history(tmp_path)
    h.add_pending('X-8', None, ['/h.mp4'])
    assert record_outcome(h, ScanOutcome(dvdid='X-8', success=False)) == 'failed'
    assert h.records['X-8'].error_message == '未知错误'
