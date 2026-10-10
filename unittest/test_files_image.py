"""图片端点：confinement / 扩展名 / 正常返回（spec 后端补充②）。

沿用 test_webui_auth.py 的 deployment_config/no_token fixture 模式，
避免本机 config.yml 配置了 webui.token 时把 403/404/200 全变 401。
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
def no_token(monkeypatch):
    from avradar.api import auth
    monkeypatch.setattr(auth, 'get_webui_token', lambda: None)


@pytest.fixture
def media_root(tmp_path, monkeypatch):
    """把媒体根指到临时目录"""
    from avradar.api import files as api_files
    monkeypatch.setattr(api_files, 'DEFAULT_MEDIA_DIR', str(tmp_path))
    return tmp_path


def test_image_rejects_escape(client, no_token, media_root):
    """媒体根外的图片路径一律 403"""
    r = client.get('/api/files/image', params={'path': str(media_root.parent / 'secret.jpg')})
    assert r.status_code == 403


def test_image_rejects_non_image(client, no_token, media_root):
    """非图片扩展名拒绝（400/404 均可，按实现细节）"""
    p = media_root / 'a.txt'
    p.write_text('x', encoding='utf-8')
    r = client.get('/api/files/image', params={'path': str(p)})
    assert r.status_code in (400, 404)


def test_image_serves_jpg(client, no_token, media_root):
    """媒体根内的图片正常返回，Content-Type 为 image/jpeg"""
    p = media_root / 'poster.jpg'
    p.write_bytes(b'\xff\xd8fake')
    r = client.get('/api/files/image', params={'path': str(p)})
    assert r.status_code == 200
    assert r.headers['content-type'].startswith('image/jpeg')
    assert r.content == b'\xff\xd8fake'
