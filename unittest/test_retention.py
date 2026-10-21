"""定期清理（反向保留）域测试：到期判定 / 收藏 / 大小 / 清理用例 / 删除台账"""
import json
import sys
from datetime import datetime, timedelta
from pathlib import Path

import pytest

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


# ---------- 删除台账 ----------

def _ledger(tmp_path):
    from avradar.scheduler.deletion_log import DeletionLogManager
    return DeletionLogManager(log_file=str(tmp_path / 'deletion_log.json'), max_entries=5)


def test_ledger_roundtrip_and_search(tmp_path):
    m = _ledger(tmp_path)
    e = m.add_entry('X-1', None, 'cleanup', ['/a.mp4'], '/o/X-1', 123, ['w1'])
    assert e.id and e.freed_bytes == 123
    m.add_entry('X-2', 'cid-9', 'manual', ['/b.mp4'], '/o/X-2', 456, [])
    m2 = _ledger(tmp_path)      # 重新加载
    data = m2.get_logs(search='x-2')
    assert data['pagination']['total'] == 1
    assert data['logs'][0]['dvdid'] == 'X-2' and data['logs'][0]['trigger'] == 'manual'
    assert m2.get_statistics() == {'total_entries': 2, 'total_freed_bytes': 579}


def test_ledger_ids_unique_within_same_second(tmp_path):
    m = _ledger(tmp_path)
    ids = {m.add_entry(f'X-{i}', None, 'manual', [], '', 0, []).id for i in range(3)}
    assert len(ids) == 3


def test_ledger_cap_rolls_and_clear(tmp_path):
    m = _ledger(tmp_path)
    for i in range(8):
        m.add_entry(f'X-{i}', None, 'cleanup', [], '', 0, [])
    assert m.get_statistics()['total_entries'] == 5
    m.clear_logs()
    assert m.get_statistics()['total_entries'] == 0


# ---------- 清理用例 ----------

def _setup_cleanup_fixture(tmp_path):
    """临时输入/输出目录 + 三条记录：到期未收藏 / 到期已收藏 / 未到期"""
    from avradar.scheduler.logs import ExecutionLogManager
    inp = tmp_path / 'input'; out = tmp_path / 'output'
    h = _history(tmp_path)
    now = datetime.now()

    def _mk(key, out_name, days, favorite=False):
        src = inp / f'{key}.mp4'
        src.parent.mkdir(parents=True, exist_ok=True)
        src.write_bytes(b'x' * 100)
        od = out / out_name
        od.mkdir(parents=True, exist_ok=True)
        (od / f'{key}.mp4').write_bytes(b'x' * 200)
        (od / f'{key}.nfo').write_bytes(b'x' * 10)
        h.records[key] = ScanResult(
            dvdid=key, cid=None, files=[str(src)], status='success',
            last_attempt=(now - timedelta(days=days)).isoformat(),
            success_at=(now - timedelta(days=days)).isoformat(),
            output_dir=str(od), favorite=favorite)
        return str(src), str(od)

    _mk('OLD-1', 'o1', 9)
    _mk('FAV-1', 'o2', 9, favorite=True)
    _mk('NEW-1', 'o3', 1)
    h._save()
    led = _ledger(tmp_path)
    logs = ExecutionLogManager(log_file=str(tmp_path / 'task_logs.json'))
    return h, led, logs


def test_run_cleanup_once_deletes_only_expired_unfavorited(tmp_path):
    from avradar.scheduler.retention import run_cleanup_once
    import os as _os
    h, led, logs = _setup_cleanup_fixture(tmp_path)
    s_old = h.records['OLD-1'].files[0]
    s_fav = h.records['FAV-1'].files[0]
    s_new = h.records['NEW-1'].files[0]
    report = run_cleanup_once(h, logs, led, retain_days=7, allowed_roots=[str(tmp_path)])
    assert report['expired'] == 1 and report['deleted'] == 1
    assert report['freed_bytes'] == 310          # 源 100 + 输出 200 + nfo 10
    assert not _os.path.exists(s_old)
    assert _os.path.exists(s_fav) and _os.path.exists(s_new)
    assert 'OLD-1' not in h.records and 'FAV-1' in h.records and 'NEW-1' in h.records
    # 台账与执行日志各留痕
    entry = led.get_logs()['logs'][0]
    assert entry['dvdid'] == 'OLD-1' and entry['trigger'] == 'cleanup'
    log = logs.get_logs()['logs'][0]
    assert log['trigger_type'] == 'cleanup' and log['status'] == 'success'
    assert len(log['details']) == 1


def test_run_cleanup_once_partial_on_warnings(tmp_path):
    from avradar.scheduler.retention import run_cleanup_once
    h, led, logs = _setup_cleanup_fixture(tmp_path)
    h.set_favorite('FAV-1', False)               # 三条全部到期
    h.records['NEW-1'].success_at = (datetime.now() - timedelta(days=9)).isoformat()
    h.records['NEW-1'].last_attempt = h.records['NEW-1'].success_at
    h._save()
    report = run_cleanup_once(h, logs, led, retain_days=7,
                              allowed_roots=[str(tmp_path / 'output')])   # 源文件根外→警告
    assert report['deleted'] == 3
    assert report['warnings'] and led.get_logs()['logs'][0]['warnings']
    assert logs.get_logs()['logs'][0]['status'] == 'partial'


def test_still_expired_respects_late_favorite(tmp_path):
    """快照后、删除前收藏 → 锁内复查豁免（竞态防护）"""
    from avradar.scheduler.retention import run_cleanup_once, is_still_expired
    import os as _os
    h, led, logs = _setup_cleanup_fixture(tmp_path)
    now = datetime.now()
    assert is_still_expired(h, 'OLD-1', 7, now) is True
    h.set_favorite('OLD-1', True)
    assert is_still_expired(h, 'OLD-1', 7, now) is False
    assert is_still_expired(h, 'GONE-1', 7, now) is False
    h.set_favorite('OLD-1', False)
    # end-to-end：到期但复查前被收藏的不删
    report = run_cleanup_once(h, logs, led, retain_days=7, allowed_roots=[str(tmp_path)])
    assert report['deleted'] == 1


def test_cleaner_configure_and_status(tmp_path):
    from avradar.scheduler.retention import RetentionCleaner
    c = RetentionCleaner()
    c.configure(enabled=False, retain_days=3)
    c.stop()
    status = c.get_status()
    assert status['enabled'] is False and status['retain_days'] == 3
    assert 'last_cleanup_time' in status and 'cleanup_count' in status


# ---------- 配置 ----------
# 注意：confz 的 FileSource 在类定义时冻结路径，改 AVRADAR_CONFIG 后必须同时
# 刷新 Cfg.CONFIG_SOURCES（照 test_webui_auth.py 的 fixture 模式），否则读到旧文件。

@pytest.fixture
def fresh_config_env():
    """测试期间把配置源指向仓库部署模板，退出时还原全部状态"""
    import os
    from avradar import config as avconfig
    saved = {k: os.environ.get(k) for k in
             ('AVRADAR_CONFIG', 'AVRADAR_RETENTION__ENABLED', 'AVRADAR_RETENTION__RETAIN_DAYS')}
    os.environ['AVRADAR_CONFIG'] = str(Path(__file__).parent.parent / 'data' / 'config.yml')
    for k in ('AVRADAR_RETENTION__ENABLED', 'AVRADAR_RETENTION__RETAIN_DAYS'):
        os.environ.pop(k, None)
    avconfig.Cfg.confz_instance = None
    avconfig.Cfg.CONFIG_SOURCES = avconfig.get_config_source()
    yield avconfig
    for k, v in saved.items():
        if v is None:
            os.environ.pop(k, None)
        else:
            os.environ[k] = v
    avconfig.Cfg.confz_instance = None
    avconfig.Cfg.CONFIG_SOURCES = avconfig.get_config_source()


def test_retention_config_defaults_when_section_absent(fresh_config_env):
    """data/config.yml 无 retention 段 → 默认关闭/7 天（旧配置直接兼容）"""
    cfg = fresh_config_env.Cfg()
    assert cfg.retention.enabled is False and cfg.retention.retain_days == 7


def test_retention_config_env_override(fresh_config_env):
    import os
    os.environ['AVRADAR_RETENTION__ENABLED'] = 'true'
    os.environ['AVRADAR_RETENTION__RETAIN_DAYS'] = '14'
    fresh_config_env.Cfg.confz_instance = None
    cfg = fresh_config_env.Cfg()
    assert cfg.retention.enabled is True and cfg.retention.retain_days == 14


def test_save_retention_config_preserves_other_keys(tmp_path):
    from avradar.api.scheduler import save_retention_config_to_file
    import yaml
    import os
    f = tmp_path / 'config.yml'
    f.write_text('scanner:\n  input_directory: /keep/me\nscheduler:\n  enabled: true\n',
                 encoding='utf-8')
    old = os.environ.get('AVRADAR_CONFIG')
    os.environ['AVRADAR_CONFIG'] = str(f)
    try:
        save_retention_config_to_file(enabled=True, retain_days=30)
        data = yaml.safe_load(f.read_text(encoding='utf-8'))
        assert data['retention'] == {'enabled': True, 'retain_days': 30}
        assert data['scanner']['input_directory'] == '/keep/me'
        assert data['scheduler']['enabled'] is True
    finally:
        if old is None:
            os.environ.pop('AVRADAR_CONFIG', None)
        else:
            os.environ['AVRADAR_CONFIG'] = old
