"""在线爬虫结构测试（无 fixture）。

对每个活爬虫抓一个已知番号，只断言必需字段存在/非空。
纪律：失败信息只含 爬虫名/番号/字段名/类型，绝不含字段值——
本仓库元数据字段多为敏感内容，禁止进 pytest 输出。
环境性失败（SiteBlocked/CredentialError/网络层 RequestException）skip；
业务性失败（MovieNotFoundError 等 CrawlerError）fail。
"""
import os
import sys
import logging

import pytest
import requests

file_dir = os.path.dirname(__file__)
sys.path.insert(0, os.path.abspath(os.path.join(file_dir, '..')))

from avradar.datatype import MovieInfo
from avradar.web.exceptions import SiteBlocked, CredentialError

logger = logging.getLogger(__name__)

pytestmark = pytest.mark.online

# (爬虫, 番号/cid, 构造方式, 额外必填字段)
# 通用必填: url, title, cover。番号均来自既有 fixture 文件名（已验证可抓）。
CASES = [
    ('jav321',    'IPX-177',        'dvdid', ('actress', 'publish_date')),
    ('airav',     'IPX-177',        'dvdid', ('actress',)),
    ('avwiki',    'SSIS-698',       'dvdid', ('actress',)),
    ('mgstage',   'ABP-647',        'dvdid', ('actress', 'publish_date')),
    ('missav',    'IPX-177',        'dvdid', ('actress', 'publish_date')),
    ('netflav',   'SNOS-371',       'dvdid', ('actress', 'publish_date')),
    ('prestige',  'ABP-647',        'dvdid', ('actress',)),
    ('fc2',       'FC2-718323',     'dvdid', ('actress',)),
    ('fc2ppvdb',  'FC2-718323',     'dvdid', ('actress',)),
    ('dl_getchu', 'GETCHU-4041026', 'dvdid', ('actress',)),
    ('gyutto',    'GYUTTO-266923',  'dvdid', ()),   # 2026-10-11 日本节点复活；该作品页无 actress
]


@pytest.mark.parametrize('crawler,avid,kind,extra', CASES,
                         ids=[f'{c[0]}:{c[1]}' for c in CASES])
def test_crawler_structure(crawler, avid, kind, extra):
    info = MovieInfo(cid=avid) if kind == 'cid' else MovieInfo(avid)
    __import__('avradar.web.' + crawler)
    mod = sys.modules['avradar.web.' + crawler]
    parse = getattr(mod, 'parse_clean_data', None) or mod.parse_data

    try:
        parse(info)
    except (SiteBlocked, CredentialError) as e:
        pytest.skip(f'{crawler}: 环境受限 ({type(e).__name__})')
    except requests.exceptions.RequestException as e:
        # ReadTimeout/ConnectionError/ProxyError 等：网络层问题一律 skip（报告中可见），
        # 爬虫逻辑问题（MovieNotFoundError 等 CrawlerError）不接——那是回归信号，要 fail
        pytest.skip(f'{crawler}: 网络异常 ({type(e).__name__})')

    for field in ('url', 'title', 'cover') + tuple(extra):
        value = getattr(info, field, None)
        assert (value is not None and value != '' and value != [] and value != {}), (
            f"{crawler} [{avid}] 字段 '{field}' 为空 (类型 {type(value).__name__})")
