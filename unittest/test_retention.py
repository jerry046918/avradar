"""定期清理（反向保留）域测试：到期判定 / 收藏 / 大小 / 清理用例 / 删除台账"""
import json
import sys
from datetime import datetime, timedelta
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from avradar.scheduler.history import ScanHistory, ScanResult, is_expired


def _history(tmp_path):
    return ScanHistory(history_file=str(tmp_path / 'history.json'))


def test_is_expired_boundaries():
    now = datetime(2026, 10, 22, 12, 0, 0)
    base = dict(dvdid='X-1', cid=None, files=[], status='success',
                last_attempt=(now - timedelta(days=7, hours=1)).isoformat())
    old = ScanResult(**base)
    assert is_expired(old, 7, now) is True                    # 7.1 天 > 7 → 到期
    fresh = ScanResult(**{**base, 'last_attempt': (now - timedelta(days=6)).isoformat()})
    assert is_expired(fresh, 7, now) is False                 # 6 天未到
    exact = ScanResult(**{**base, 'last_attempt': (now - timedelta(days=7)).isoformat()})
    assert is_expired(exact, 7, now) is False                 # 恰好 7 天：严格大于才到期
    fav = ScanResult(**{**base, 'favorite': True})
    assert is_expired(fav, 7, now) is False                   # 收藏豁免
    failed = ScanResult(**{**base, 'status': 'failed'})
    assert is_expired(failed, 7, now) is False                # 只清 success


def test_is_expired_prefers_success_at_and_falls_back():
    now = datetime(2026, 10, 22, 12, 0, 0)
    kw = dict(dvdid='X-2', cid=None, files=[], status='success')
    # success_at 更新（1 天前）优先于更老的 last_attempt
    r = ScanResult(last_attempt=(now - timedelta(days=9)).isoformat(),
                   success_at=(now - timedelta(days=1)).isoformat(), **kw)
    assert is_expired(r, 7, now) is False
    # 缺 success_at 的旧记录回退 last_attempt
    legacy = ScanResult(last_attempt=(now - timedelta(days=8)).isoformat(), **kw)
    assert is_expired(legacy, 7, now) is True
    # 两者都解析失败 → 保守不过期
    bad = ScanResult(last_attempt='not-a-date', **kw)
    assert is_expired(bad, 7, now) is False


def test_set_favorite_and_filters(tmp_path):
    h = _history(tmp_path)
    h.add_pending('X-1', None, ['/a.mp4'])
    h.add_pending('X-2', None, ['/b.mp4'])
    assert h.set_favorite('X-1', True) is True
    assert h.set_favorite('NOPE', True) is False
    assert h.is_favorite('X-1') is True and h.is_favorite('X-2') is False
    assert [r.dvdid for r in h.get_all(favorite=True)] == ['X-1']
    assert [r.dvdid for r in h.get_all(favorite=False)] == ['X-2']
    # 持久化 roundtrip 后收藏仍在
    h2 = ScanHistory(history_file=str(tmp_path / 'history.json'))
    assert h2.is_favorite('X-1') is True


def test_loads_legacy_json_without_new_fields(tmp_path):
    f = tmp_path / 'history.json'
    f.write_text(json.dumps({'X-9': {
        'dvdid': 'X-9', 'cid': None, 'files': ['/x.mp4'], 'status': 'success',
        'last_attempt': '2026-10-01T00:00:00'}}), encoding='utf-8')
    h = ScanHistory(history_file=str(f))
    r = h.records['X-9']
    assert r.favorite is False and r.success_at == '' and r.size_bytes == 0


def test_mark_success_writes_success_at(tmp_path):
    h = _history(tmp_path)
    h.add_pending('X-3', None, ['/c.mp4'])
    h.mark_success('X-3')
    assert h.records['X-3'].success_at != ''


def test_update_output_dir_records_size(tmp_path):
    h = _history(tmp_path)
    h.add_pending('X-4', None, ['/d.mp4'])
    out = tmp_path / 'out' / 'X-4'
    (out).mkdir(parents=True)
    (out / 'X-4.mp4').write_bytes(b'x' * 300)
    (out / 'X-4.nfo').write_bytes(b'x' * 20)
    h.mark_success('X-4')
    h.update_output_dir('X-4', str(out), 'X-4')
    assert h.records['X-4'].size_bytes == 320
    # 目录不存在 → 大小归零不抛错
    h.update_output_dir('X-4', str(tmp_path / 'gone'), None)
    assert h.records['X-4'].size_bytes == 0


def test_statistics_favorite_and_total_size(tmp_path):
    h = _history(tmp_path)
    h.add_pending('X-5', None, ['/e.mp4']); h.add_pending('X-6', None, ['/f.mp4'])
    h.mark_success('X-5')
    h.records['X-5'].size_bytes = 1000
    h.set_favorite('X-5', True)
    stats = h.get_statistics()
    assert stats['favorite'] == 1
    assert stats['total_size'] == 1000      # 只累计 success 记录
