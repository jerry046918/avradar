import os
import sys

import pytest

sys.path.insert(0, os.path.abspath(os.path.join(os.path.dirname(__file__), '..')))
from avradar.web.proxyfree import get_proxy_free_url

pytestmark = pytest.mark.online


def test_unknown_site_raises():
    with pytest.raises(Exception, match="proxy-free url"):
        get_proxy_free_url('nosuchsite')


def test_prefer_url_passthrough():
    # 可直连的 prefer_url 直接返回（免代理地址解析的快速路径）
    assert get_proxy_free_url('jav321', 'https://www.baidu.com') == 'https://www.baidu.com'
