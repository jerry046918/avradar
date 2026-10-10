"""女优别名表：加载与解析"""
import json
import threading
import logging

from avradar.config import Cfg
from avradar.utils.misc import resource_path

logger = logging.getLogger('main')  # 沿用重构前的日志通道名，保持日志输出不变


actressAliasMap = {}
_alias_lock = threading.Lock()
_alias_map_loaded = False


def ensure_alias_map_loaded():
    """加载女优别名表（幂等、线程安全）。

    CLI/WebUI/定时三条管线都会经过 _scrape_movies 的公共入口调用本函数，
    确保 normalize_actress_name 在任何入口下都生效。
    """
    global actressAliasMap, _alias_map_loaded
    if _alias_map_loaded or not Cfg().crawler.normalize_actress_name:
        return
    with _alias_lock:
        if _alias_map_loaded:
            return
        alias_file = resource_path("data/actress_alias.json")
        with open(alias_file, "r", encoding="utf-8") as file:
            actressAliasMap = json.load(file)
        _alias_map_loaded = True
        logger.debug(f'已加载女优别名表: {len(actressAliasMap)} 个条目')


def resolve_alias(name):
    """将别名解析为固定的名字"""
    for fixedName, aliases in actressAliasMap.items():
        if name in aliases:
            return fixedName
    return name
