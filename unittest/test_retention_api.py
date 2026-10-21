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
