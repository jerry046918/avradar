"""收藏 / 定期清理 / 删除台账 API 的离线测试（隔离单例状态）"""
import os
import sys
from datetime import datetime, timedelta
from pathlib import Path

sys.path.insert(0, os.path.abspath(os.path.join(os.path.dirname(__file__), '..')))

import pytest
from fastapi.testclient import TestClient


@pytest.fixture(scope='module', autouse=True)
def deployment_config():
    os.environ['AVRADAR_CONFIG'] = str(Path(__file__).parent.parent / 'data' / 'config.yml')
    from avradar import config as avconfig
    avconfig.Cfg.confz_instance = None
    avconfig.Cfg.CONFIG_SOURCES = avconfig.get_config_source()
    yield
    avconfig.Cfg.confz_instance = None
    os.environ.pop('AVRADAR_CONFIG', None)
    avconfig.Cfg.CONFIG_SOURCES = avconfig.get_config_source()


@pytest.fixture
def client():
    from avradar.server import app
    return TestClient(app)


@pytest.fixture
def isolated_scheduler(tmp_path, monkeypatch):
    """把调度器单例的 history/execution_logs/deletion_log 换成临时实例"""
    from avradar.scheduler import get_scheduler
    from avradar.scheduler.history import ScanHistory
    from avradar.scheduler.logs import ExecutionLogManager
    from avradar.scheduler.deletion_log import DeletionLogManager
    s = get_scheduler()
    monkeypatch.setattr(s, 'history', ScanHistory(history_file=str(tmp_path / 'h.json')))
    monkeypatch.setattr(s, 'execution_logs',
                        ExecutionLogManager(log_file=str(tmp_path / 'l.json')))
    monkeypatch.setattr(s, 'deletion_log',
                        DeletionLogManager(log_file=str(tmp_path / 'd.json')))
    return s


def test_favorite_toggle_and_filter(client, isolated_scheduler):
    isolated_scheduler.history.add_pending('X-1', None, ['/a.mp4'])
    r = client.post('/api/scheduler/record/favorite', json={'key': 'X-1', 'favorite': True})
    assert r.status_code == 200 and r.json()['favorite'] is True
    recs = client.get('/api/scheduler/records', params={'favorite': 'true'}).json()
    assert [x['dvdid'] for x in recs['records']] == ['X-1']
    r = client.post('/api/scheduler/record/favorite', json={'key': 'X-1', 'favorite': False})
    assert r.json()['favorite'] is False
    recs = client.get('/api/scheduler/records', params={'favorite': 'true'}).json()
    assert recs['records'] == []
    assert client.post('/api/scheduler/record/favorite',
                       json={'key': 'NOPE', 'favorite': True}).status_code == 404


def test_records_carry_new_fields(client, isolated_scheduler):
    isolated_scheduler.history.add_pending('X-2', None, ['/b.mp4'])
    isolated_scheduler.history.mark_success('X-2')
    rec = client.get('/api/scheduler/records').json()['records'][0]
    assert rec['favorite'] is False and rec['success_at'] != ''
    assert 'size_bytes' in rec and 'favorite' in client.get(
        '/api/scheduler/statistics').json()['statistics']


def test_retention_status_and_preview(client, isolated_scheduler):
    from avradar.scheduler.history import ScanResult
    h = isolated_scheduler.history
    now = datetime.now()
    h.records['OLD-1'] = ScanResult(
        dvdid='OLD-1', cid=None, files=[], status='success',
        last_attempt=(now - timedelta(days=9)).isoformat(),
        success_at=(now - timedelta(days=9)).isoformat(), size_bytes=42)
    h.records['FAV-1'] = ScanResult(
        dvdid='FAV-1', cid=None, files=[], status='success',
        last_attempt=(now - timedelta(days=9)).isoformat(),
        success_at=(now - timedelta(days=9)).isoformat(), favorite=True)
    status = client.get('/api/scheduler/retention').json()
    assert status['config']['retain_days'] == 7 and status['expired_count'] == 1
    items = client.get('/api/scheduler/retention/preview').json()['items']
    assert [i['dvdid'] for i in items] == ['OLD-1']
    assert items[0]['remaining_days'] < 0 and items[0]['size_bytes'] == 42


def test_retention_configure_rejects_bad_days(client, isolated_scheduler, tmp_path, monkeypatch):
    from avradar.api import scheduler as api_scheduler
    cfg_file = tmp_path / 'config.yml'
    cfg_file.write_text('scanner:\n  input_directory: null\n', encoding='utf-8')
    monkeypatch.setattr(api_scheduler, 'get_config_path', lambda: str(cfg_file))
    assert client.post('/api/scheduler/retention/configure',
                       json={'enabled': True, 'retain_days': 0}).status_code == 422
    r = client.post('/api/scheduler/retention/configure',
                    json={'enabled': False, 'retain_days': 14})
    assert r.status_code == 200
    import yaml
    assert yaml.safe_load(cfg_file.read_text(encoding='utf-8'))['retention'] == {
        'enabled': False, 'retain_days': 14}


def test_retention_run_returns_report(client, isolated_scheduler, monkeypatch):
    from avradar.api import scheduler as api_scheduler
    stub = {'expired': 2, 'deleted': 1, 'freed_bytes': 123, 'warnings': ['w']}
    monkeypatch.setattr(api_scheduler, 'run_cleanup_once',
                        lambda **kw: stub)
    r = client.post('/api/scheduler/retention/run')
    assert r.status_code == 200 and r.json()['report'] == stub


def test_deletions_list_and_clear(client, isolated_scheduler):
    isolated_scheduler.deletion_log.add_entry('X-1', None, 'cleanup', [], '/o', 10, [])
    data = client.get('/api/scheduler/deletions').json()
    assert data['statistics']['total_entries'] == 1
    assert data['logs'][0]['dvdid'] == 'X-1'
    assert client.get('/api/scheduler/deletions',
                      params={'search': 'zzz'}).json()['pagination']['total'] == 0
    assert client.post('/api/scheduler/deletions/clear').status_code == 200
    assert client.get('/api/scheduler/deletions').json()['statistics']['total_entries'] == 0


def test_lifespan_configures_cleaner():
    """server 启动时清理器按配置初始化（默认关闭 → 不启动线程）"""
    from avradar.server import app
    from avradar.scheduler.retention import get_retention_cleaner
    cleaner = get_retention_cleaner()
    cleaner.configure(enabled=True, retain_days=999)   # 哨兵：lifespan 必须把它重置回配置值
    with TestClient(app) as c:      # with 块触发 lifespan
        assert c.get('/api/scheduler/retention').status_code == 200
    # data/config.yml 无 retention 段 → 默认 关闭/7 天；enabled False → start() 不起线程
    assert cleaner.enabled is False and cleaner.retain_days == 7
    cleaner.stop()


def test_backfill_refreshes_size_for_existing_output_dirs(client, isolated_scheduler, tmp_path):
    """已有 output_dir 的存量记录：backfill 应刷新 size_bytes（原来直接跳过）"""
    from avradar.scheduler.history import ScanResult
    h = isolated_scheduler.history
    out = tmp_path / 'o' / 'X-7'
    out.mkdir(parents=True)
    (out / 'X-7.mp4').write_bytes(b'x' * 900)
    (out / 'X-7.nfo').write_bytes(b'x' * 25)
    now = datetime.now().isoformat()
    h.records['X-7'] = ScanResult(
        dvdid='X-7', cid=None, files=[], status='success',
        last_attempt=now, success_at=now,
        output_dir=str(out), basename='X-7', size_bytes=0)
    # 目录已不存在的记录：跳过且不动原值
    h.records['GONE-1'] = ScanResult(
        dvdid='GONE-1', cid=None, files=[], status='success',
        last_attempt=now, success_at=now,
        output_dir=str(tmp_path / 'vanished'), size_bytes=123)
    r = client.post('/api/scheduler/backfill-output-dir')
    assert r.status_code == 200
    assert h.records['X-7'].size_bytes == 925          # 刷新为目录树实际大小
    assert h.records['X-7'].basename == 'X-7'          # 已有 basename 不被清掉
    assert h.records['GONE-1'].size_bytes == 123       # 目录缺失：保守不动


def test_batch_delete_files_removes_subtitle_sources(client, isolated_scheduler, tmp_path, monkeypatch):
    """手动批量删除：快照透传 subtitle_files，留在输入目录的源字幕一并删除并入台账"""
    from avradar.api import scheduler as api_scheduler
    from avradar.scheduler.history import ScanResult
    real_delete = api_scheduler.delete_record_files
    monkeypatch.setattr(api_scheduler, 'delete_record_files',
                        lambda record: real_delete(record, allowed_roots=[str(tmp_path)]))
    (tmp_path / 'inbox').mkdir()
    src = tmp_path / 'inbox' / 'X-3.mp4'
    srt = tmp_path / 'inbox' / 'X-3.chs.srt'
    src.write_bytes(b'v')
    srt.write_bytes(b's')
    out_dir = tmp_path / 'output' / 'X-3'
    out_dir.mkdir(parents=True)
    now = datetime.now().isoformat()
    isolated_scheduler.history.records['X-3'] = ScanResult(
        dvdid='X-3', cid=None, files=[str(src)], status='success',
        last_attempt=now, success_at=now,
        output_dir=str(out_dir), subtitle_files=[str(srt)])
    r = client.post('/api/scheduler/batch-delete-files', json={'keys': ['X-3']})
    assert r.status_code == 200
    result = r.json()['results'][0]
    assert result['success']
    assert sorted(result['deleted_source_files']) == sorted([str(src), str(srt)])
    assert not srt.exists()
    entry = client.get('/api/scheduler/deletions').json()['logs'][0]
    assert sorted(entry['files']) == sorted([str(src), str(srt)])
