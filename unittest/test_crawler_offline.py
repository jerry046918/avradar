"""离线测试爬虫的请求构造与异常分类逻辑（不依赖网络）"""
import os
import sys

sys.path.insert(0, os.path.abspath(os.path.join(os.path.dirname(__file__), '..')))
import pytest

from avradar.datatype import MovieInfo
from avradar.web.exceptions import SiteBlocked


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
