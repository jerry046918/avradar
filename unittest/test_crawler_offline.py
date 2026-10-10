"""离线测试爬虫的请求构造与异常分类逻辑（不依赖网络）"""
import os
import sys

sys.path.insert(0, os.path.abspath(os.path.join(os.path.dirname(__file__), '..')))
import pytest

from avradar.datatype import MovieInfo
from avradar.web.exceptions import SiteBlocked

