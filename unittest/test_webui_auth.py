"""WebUI token 鉴权的离线测试（不依赖网络与用户本机 config.yml）。

CI 环境没有仓库根的 config.yml（个人配置已退库），因此统一将
AVRADAR_CONFIG 指向仓库自带的部署模板 data/config.yml。
"""
import os
import sys
from pathlib import Path

sys.path.insert(0, os.path.abspath(os.path.join(os.path.dirname(__file__), '..')))

import pytest
from fastapi.testclient import TestClient


@pytest.fixture(scope='module', autouse=True)
def deployment_config():
    """让 Cfg() 使用仓库内的部署模板，保证 CI/本地行为一致"""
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
def require_token(monkeypatch):
    """启用鉴权：固定 token"""
    from avradar.api import auth
    monkeypatch.setattr(auth, 'get_webui_token', lambda: 'test-token-123')
    return 'test-token-123'


@pytest.fixture
def no_token(monkeypatch):
    from avradar.api import auth
    monkeypatch.setattr(auth, 'get_webui_token', lambda: None)


def test_no_token_configured_allows_all(client, no_token):
    """未配置 token 时（默认本地模式）API 直接放行"""
    assert client.get('/api/crawlers').status_code == 200


def test_missing_token_returns_401(client, require_token):
    assert client.get('/api/crawlers').status_code == 401


def test_wrong_token_returns_401(client, require_token):
    r = client.get('/api/crawlers', headers={'X-API-Token': 'wrong-token'})
    assert r.status_code == 401


def test_custom_header_token_ok(client, require_token):
    r = client.get('/api/crawlers', headers={'X-API-Token': require_token})
    assert r.status_code == 200


def test_bearer_token_ok(client, require_token):
    r = client.get('/api/crawlers', headers={'Authorization': f'Bearer {require_token}'})
    assert r.status_code == 200


def test_health_always_open(client, require_token):
    """/health 供 Docker HEALTHCHECK 使用，必须豁免鉴权"""
    assert client.get('/health').status_code == 200


def test_websocket_rejected_without_token(client, require_token):
    """WS 握手未带 token 时在 accept 前被拒"""
    with pytest.raises(Exception):
        with client.websocket_connect('/ws/progress'):
            pass
