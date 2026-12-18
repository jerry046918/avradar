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


# ---------- 路径围栏（H2/H3）与秘密脱敏（H4） ----------

@pytest.fixture
def media_root(tmp_path, monkeypatch):
    """把媒体根指到临时目录"""
    from avradar.api import files as api_files
    media = tmp_path / 'media'
    media.mkdir()
    (media / 'inside').mkdir()
    monkeypatch.setattr(api_files, 'DEFAULT_MEDIA_DIR', str(media))
    return media


def test_browse_outside_media_root_forbidden(client, no_token, media_root):
    r = client.get('/api/files/browse', params={'path': str(media_root.parent)})
    assert r.status_code == 403


def test_browse_inside_media_root_ok(client, no_token, media_root):
    r = client.get('/api/files/browse', params={'path': str(media_root / 'inside')})
    assert r.status_code == 200


def test_browse_parent_not_exposed_above_root(client, no_token, media_root):
    """媒体根本身的父目录不得外泄"""
    r = client.get('/api/files/browse', params={'path': str(media_root)})
    assert r.status_code == 200
    assert r.json()['parent_path'] is None


def test_list_outside_media_root_forbidden(client, no_token, media_root):
    r = client.get('/api/files/list', params={'path': str(media_root.parent)})
    assert r.status_code == 403


def test_create_folder_outside_media_root_forbidden(client, no_token, media_root):
    r = client.post('/api/files/create-folder', params={'path': str(media_root.parent / 'evil')})
    assert r.status_code == 403


def test_within_any_root():
    from avradar.scheduler.fsops import _within_any_root
    roots = [r'C:\media', '/tmp/out']
    assert _within_any_root(r'C:\media\sub\dir', roots)
    assert not _within_any_root(r'C:\Windows\system32', roots)
    assert _within_any_root('/tmp/out/x', roots)
    assert not _within_any_root('/etc', roots)


def test_mask_secrets_masks_keys_and_cookies():
    from avradar.api.config import _mask_secrets, _strip_placeholders, SECRET_PLACEHOLDER
    cfg = {
        'translator': {'engine': 'baidu', 'baidu': {'api_key': 'SECRET', 'app_id': 'id1'}},
        'crawler_cookies': {'javdb': {'cookies': {'_jdb_session': 'VALUE'}}},
        'scanner': {'input_directory': '/x'},
    }
    masked = _mask_secrets(cfg)
    assert masked['translator']['baidu']['api_key'] == SECRET_PLACEHOLDER
    assert masked['translator']['baidu']['app_id'] == SECRET_PLACEHOLDER
    assert masked['crawler_cookies']['javdb']['cookies']['_jdb_session'] == SECRET_PLACEHOLDER
    # 占位符回传时被剔除，不会覆盖真实值（空 dict 深合并时保留原有键）
    stripped = _strip_placeholders(masked)
    assert 'api_key' not in stripped['translator']['baidu']
    assert stripped['crawler_cookies']['javdb']['cookies'] == {}


def test_config_template_is_schema_valid(client, no_token):
    """WebUI 提供的配置模板必须能通过自身 schema 校验（B4）"""
    import yaml
    from avradar.config import Cfg
    r = client.get('/api/config/template')
    assert r.status_code == 200
    template = yaml.safe_load(r.json()['template'])
    Cfg.model_validate(template)


def test_config_template_lists_subtitle_switch(client, no_token):
    import yaml
    template = yaml.safe_load(client.get('/api/config/template').json()['template'])
    assert template['summarizer']['path']['transfer_subtitles'] is True


def test_put_config_rejects_invalid(client, no_token, media_root, monkeypatch, tmp_path):
    """PUT 非法配置必须被拒绝且不落盘（B19）"""
    import yaml
    from avradar.api import config as api_config
    cfg_file = tmp_path / 'config.yml'
    cfg_file.write_text('scanner:\n  input_directory: null\n', encoding='utf-8')
    monkeypatch.setattr(api_config, 'get_config_path', lambda: str(cfg_file))
    # 顶层塞一个 schema 外的非法结构（duration 非法值）
    r = client.put('/api/config', json={'network': {'timeout': 'not-a-duration'}})
    assert r.status_code == 400
    # 原文件未被写坏
    assert 'not-a-duration' not in cfg_file.read_text(encoding='utf-8')



def test_static_assets_revalidate(client, no_token):
    """主页与静态资源必须 no-cache：否则镜像升级后浏览器启发式缓存旧 SPA（2026-10-22 实际踩坑）"""
    r1 = client.get('/')
    assert r1.status_code == 200
    assert r1.headers.get('cache-control') == 'no-cache'
    r2 = client.get('/static/js/main.js')
    assert r2.status_code == 200
    assert r2.headers.get('cache-control') == 'no-cache'
    r3 = client.get('/static/css/tokens.css')
    assert r3.status_code == 200
    assert r3.headers.get('cache-control') == 'no-cache'
