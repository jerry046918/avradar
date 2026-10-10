"""按命名模板生成合法且不过长的文件名/路径"""
import os
import re
import logging
from sys import platform

from avradar.config import Cfg

logger = logging.getLogger(__name__)


_PARDIR_REPLACE = re.compile(r'\.{2,}')

def replace_illegal_chars(name):
    """将不能用于文件名的字符替换为形近的字符"""
    # 非法字符列表 https://stackoverflow.com/a/31976060/6415337
    if platform == 'win32': 
        # http://www.unicode.org/Public/security/latest/confusables.txt
        charmap = {'<': '❮',
                   '>': '❯',
                   ':': '：',
                   '"': '″',
                   '/': '／',
                   '\\': '＼',
                   '|': '｜',
                   '?': '？',
                   '*': '꘎'}
        for c, rep in charmap.items():
            name = name.replace(c, rep)
    elif platform == "darwin":  # MAC OS X
        name = name.replace(':', '：')
    else:   # 其余都当做Linux处理
        name = name.replace('/', '／')
    # 处理连续多个英文句点.
    if os.pardir in name:
        name = _PARDIR_REPLACE.sub('…', name)
    return name

def get_remaining_path_len(path):
    """计算当前系统支持的最大路径长度与给定路径长度的差值"""
    #TODO: 支持不同的操作系统
    fullpath = os.path.abspath(path)
    # Windows: If the length exceeds ~256 characters, you will be able to see the path/files via Windows/File Explorer, but may not be able to delete/move/rename these paths/files
    length = len(fullpath.encode('utf-8')) if Cfg().summarizer.path.length_by_byte else len(fullpath)
    remaining = Cfg().summarizer.path.length_maximum - length
    return remaining

def truncate_name(name: str) -> str:
    """截断文件名/目录名以避免超过文件系统限制

    Args:
        name: 原始文件名或目录名

    Returns:
        str: 截断后的名称，确保不超过配置的最大长度
    """
    max_length = Cfg().summarizer.path.name_max_length
    if max_length <= 0:
        return name

    # 按字节计算长度
    name_bytes = name.encode('utf-8')
    if len(name_bytes) <= max_length:
        return name

    # 需要截断，确保在UTF-8字符边界处截断
    truncated_bytes = name_bytes[:max_length]
    # 尝试解码，如果失败则逐步减少字节直到有效
    while truncated_bytes:
        try:
            truncated_name = truncated_bytes.decode('utf-8')
            logger.info(f"文件名过长，自动截断: '{name}' -> '{truncated_name}'")
            return truncated_name
        except UnicodeDecodeError:
            truncated_bytes = truncated_bytes[:-1]

    return name
