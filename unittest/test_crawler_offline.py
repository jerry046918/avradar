"""离线测试爬虫的请求构造与异常分类逻辑（不依赖网络）"""
import os
import sys

sys.path.insert(0, os.path.abspath(os.path.join(os.path.dirname(__file__), '..')))
import pytest

from avradar.datatype import MovieInfo
from avradar.web.exceptions import SiteBlocked, MovieNotFoundError


def test_avsox_search_url_format():
    """avsox的搜索URL必须在域名后包含路径分隔符，避免拼接出类似'javbus.comtw'的无效域名"""
    import avradar.web.avsox as avsox
    captured = {}

    def fake_get_html(url):
        captured['url'] = url
        raise MovieNotFoundError('avsox', 'TEST-001')  # 不需要真实解析页面

    original = avsox.get_html
    avsox.get_html = fake_get_html
    try:
        with pytest.raises(MovieNotFoundError):
            avsox.parse_data(MovieInfo('TEST-001'))
    finally:
        avsox.get_html = original
    assert captured['url'].count('://') == 1
    # 域名和tw之间必须有'/'
    from urllib.parse import urlsplit
    netloc = urlsplit(captured['url']).netloc
    assert netloc and 'tw' not in netloc, f"URL拼接错误: {captured['url']}"
    assert captured['url'].rstrip('/').endswith('/tw/search/TEST-001') or '/tw/search/TEST-001' in captured['url']


class _StubResponse:
    """模拟被重定向到driver-verify页面的Response"""
    def __init__(self):
        self.url = 'https://www.javbus.com/doc/driver-verify?referer=https%3A%2F%2Fwww.javbus.com%2FTEST-001'
        self.history = [type('Resp', (), {'status_code': 302, 'content': b''})()]


def test_javbus_driver_verify_raises_site_blocked():
    """JavBus重定向到年龄验证页(driver-verify)时应抛出SiteBlocked而非ParserError"""
    import avradar.web.javbus as javbus

    def fake_request_get(url, **kwargs):
        return _StubResponse()

    original = javbus.request_get
    javbus.request_get = fake_request_get
    try:
        with pytest.raises(SiteBlocked):
            javbus.parse_data(MovieInfo('TEST-001'))
    finally:
        javbus.request_get = original
