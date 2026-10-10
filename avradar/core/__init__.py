"""刮削域核心：CLI 与 WebUI 共用的管线，零展示层依赖、零导入副作用"""
from avradar.core.registry import import_crawlers
from avradar.core.alias import ensure_alias_map_loaded
from avradar.core.crawler import parallel_crawler
from avradar.core.pipeline import run_normal_mode, run_normal_mode_with_callback

__all__ = ['import_crawlers', 'ensure_alias_map_loaded', 'parallel_crawler',
           'run_normal_mode', 'run_normal_mode_with_callback']
