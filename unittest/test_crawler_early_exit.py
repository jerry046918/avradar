"""parallel_crawler 短路收工（early_exit）的离线测试。

桩爬虫冒用合法枚举名（mgstage/prestige）注入 sys.modules（selection 的
枚举校验不允许任意名），配置基于 data/config.yml 生成。断言只涉及
爬虫名/字段名/耗时，不含任何字段值。
"""
import os
import re
import sys
import time
import types
from pathlib import Path

import pytest

sys.path.insert(0, os.path.abspath(os.path.join(os.path.dirname(__file__), '..')))

BASE_CONFIG = Path(__file__).parent.parent / 'data' / 'config.yml'
FAST, SLOW = 'mgstage', 'prestige'   # 冒用的爬虫名（selection 枚举合法值）
SLOW_DELAY = 2.5  # 慢桩耗时；须大于宽限期(2s)以验证短路、小于用例超时预算


def _make_stub(cname, fields, delay=0.0):
    mod = types.ModuleType(f'avradar.web.{cname}')

    def parse_data(info):
        if delay:
            time.sleep(delay)
        for key, value in fields.items():
            setattr(info, key, value)
    mod.parse_data = parse_data
    return mod


@pytest.fixture
def stubbed_config(tmp_path):
    """注入快/慢两个桩爬虫并按需覆写 early_exit；返回开关配置函数"""
    stubs = {
        f'avradar.web.{FAST}': _make_stub(FAST, {'title': 'T', 'actress': ['A'], 'cover': 'u'}),
        f'avradar.web.{SLOW}': _make_stub(SLOW, {'title': 'T2', 'plot': 'P'}, delay=SLOW_DELAY),
    }
    saved = {name: sys.modules.get(name) for name in stubs}
    sys.modules.update(stubs)

    original_env = os.environ.get('AVRADAR_CONFIG')
    from avradar import config as avconfig

    def use(early_exit: bool):
        text = BASE_CONFIG.read_text(encoding='utf-8')
        text = re.sub(r"(    normal:\n)(?:    - \w+\n)+",
                      rf"\g<1>    - {FAST}\n    - {SLOW}\n", text)
        if not early_exit:
            text = text.replace('  respect_site_avid: true\n',
                                '  respect_site_avid: true\n  early_exit: false\n')
        cfg = tmp_path / f'config_{early_exit}.yml'
        cfg.write_text(text, encoding='utf-8')
        os.environ['AVRADAR_CONFIG'] = str(cfg)
        avconfig.Cfg.confz_instance = None
        avconfig.Cfg.CONFIG_SOURCES = avconfig.get_config_source()

    yield use

    # 先还原环境再重派生配置源，避免把已删除的临时配置固化进类属性
    if original_env is None:
        os.environ.pop('AVRADAR_CONFIG', None)
    else:
        os.environ['AVRADAR_CONFIG'] = original_env
    for name, mod in saved.items():
        if mod is None:
            sys.modules.pop(name, None)
        else:
            sys.modules[name] = mod
    avconfig.Cfg.confz_instance = None
    avconfig.Cfg.CONFIG_SOURCES = avconfig.get_config_source()


def _scrape():
    from avradar.core.crawler import parallel_crawler
    from avradar.datatype import Movie
    movie = Movie('IPX-177')
    movie.files = ['/tmp/IPX-177.mp4']
    t0 = time.monotonic()
    all_info = parallel_crawler(movie)
    return all_info, time.monotonic() - t0


def test_early_exit_skips_slow_crawler(stubbed_config):
    stubbed_config(early_exit=True)
    all_info, elapsed = _scrape()
    # 快桩瞬时覆盖必填字段(title/actress)，宽限期后收工：不等慢桩
    assert FAST in all_info
    assert SLOW not in all_info
    assert elapsed < SLOW_DELAY + 1.0


def test_early_exit_disabled_waits_all(stubbed_config):
    stubbed_config(early_exit=False)
    all_info, elapsed = _scrape()
    assert FAST in all_info
    assert SLOW in all_info
    assert elapsed >= SLOW_DELAY
