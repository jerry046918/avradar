"""jav321 搜索结果番号校验的离线测试（不依赖网络）"""
import os
import sys

sys.path.insert(0, os.path.abspath(os.path.join(os.path.dirname(__file__), '..')))
import pytest
from lxml import html as lxml_html

from avradar.datatype import MovieInfo
from avradar.web.exceptions import MovieNotFoundError

import avradar.web.jav321 as jav321


def _stub_page(page_url, with_fields=True):
    fields = ''
    if with_fields:
        fields = '<b>品番</b>: SNOS-377<b>配信開始日</b>: 2026-09-18'
    return lxml_html.fromstring(f'''
    <html><body>
    <ul class="dropdown-menu"><li><a href="{page_url}">x</a></li></ul>
    <div class="panel-heading"><h3>Plain Test Title</h3></div>
    <div class="col-md-9">{fields}</div>
    </body></html>''')


def _run(movie_id, page_url, with_fields=True):
    movie = MovieInfo(movie_id)
    original = jav321.post_html
    jav321.post_html = lambda url, data=None: _stub_page(page_url, with_fields)
    try:
        jav321.parse_data(movie)
        return movie
    finally:
        jav321.post_html = original


def test_search_hit_with_matching_id_parses():
    movie = _run('SNOS-377', 'https://www.jav321.com/video/snos00377')
    assert movie.title == 'Plain Test Title'
    assert movie.dvdid == 'SNOS-377'


def test_search_hit_with_padded_id_is_accepted():
    # URL cid 是 dmm 风格零填充(如snos00377),与查询番号SNOS-377应视为一致
    movie = _run('snos-377', 'https://www.jav321.com/video/snos00377')
    assert movie.title == 'Plain Test Title'


def test_search_hit_with_different_id_raises_not_found():
    # 站点模糊搜索返回相近番号的影片时应放弃,防止错误数据进入汇总
    with pytest.raises(MovieNotFoundError):
        _run('SNOS-377', 'https://www.jav321.com/video/mida00746')


def test_search_no_result_still_raises_not_found():
    with pytest.raises(MovieNotFoundError):
        _run('SNOS-377', 'https://www.jav321.com/search', with_fields=False)


def test_numeric_prefix_id_is_compared_after_normalization():
    # MGSTAGE风格的番号如345SIMM-542,数字开头,归一化后应判等
    movie = _run('345SIMM-542', 'https://www.jav321.com/video/345simm542')
    assert movie.title == 'Plain Test Title'


def test_dmm_renumbered_cid_is_accepted():
    # jav321对部分影片使用dmm重编号cid(如DCV-137在站内是277dcv-137),属合法匹配不应拒绝
    movie = _run('DCV-137', 'https://www.jav321.com/video/277dcv-137')
    assert movie.title == 'Plain Test Title'


def test_near_miss_number_is_rejected():
    # 相近番号(SNOS-377查到SNOS-3777)是典型的模糊错配,应拒绝
    with pytest.raises(MovieNotFoundError):
        _run('SNOS-377', 'https://www.jav321.com/video/snos03777')


def test_actress_alias_resolves_parenthesized_variant():
    # 女优名变体(如jav321的"河北彩花（河北彩伽）")应能通过别名表归一
    import json
    import avradar.core.alias as alias_mod
    original = alias_mod.actressAliasMap
    with open(os.path.join(os.path.dirname(__file__), '..', 'data', 'actress_alias.json'),
              encoding='utf-8') as f:
        alias_mod.actressAliasMap = json.load(f)
    try:
        assert alias_mod.resolve_alias('河北彩花（河北彩伽）') == '河北彩花'
        assert alias_mod.resolve_alias('河北彩花') == '河北彩花'
        assert alias_mod.resolve_alias('河北彩伽') == '河北彩花'
    finally:
        alias_mod.actressAliasMap = original
