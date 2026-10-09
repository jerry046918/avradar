"""把站点页面脱敏为结构骨架,供 LLM 基于结构(而非内容)开发爬虫.

用法:
    uv run python sanitize_page.py <URL或本地HTML文件> [更多输入...] [选项]

规则详见 docs/superpowers/specs/2026-10-10-html-sanitizer-design.md
"""
import re
import sys
from datetime import datetime
from pathlib import Path
from urllib.parse import parse_qsl, urlsplit, urlunsplit

import requests
import urllib3
from lxml import etree

urllib3.disable_warnings()

DEFAULT_PROXY = 'http://127.0.0.1:7897'
UA = ('Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 '
      '(KHTML, like Gecko) Chrome/115.0.0.0 Safari/537.36')


def _ph(kind: str, text: str) -> str:
    """占位符:⟨kind:字符数⟩,数学尖括号不会与 HTML 语法混淆"""
    return f'⟨{kind}:{len(text)}⟩'


def _sanitize_text(text, labels, code_kind=None):
    """单个文本节点/tail 的脱敏;code_kind 传 'js'/'css' 时强制占位"""
    if text is None:
        return None
    if not text.strip():
        return ' ' if text else text      # 纯空白归一化为单空格
    if code_kind:
        return _ph(code_kind, text)
    if text.strip() in labels:
        return text
    return _ph('text', text)


def sanitize_tree(root, labels):
    """就地脱敏 lxml 树:节点全保留,只动文本,删注释/处理指令"""
    # 先物化列表再删,避免迭代中修改结构
    for node in list(root.iter()):
        if not isinstance(node.tag, str):          # 注释/PI 的 tag 不是字符串
            parent = node.getparent()
            if parent is not None:
                parent.remove(node)
    for el in root.iter():
        if not isinstance(el.tag, str):
            continue
        code_kind = {'script': 'js', 'style': 'css'}.get(el.tag)
        el.text = _sanitize_text(el.text, labels, code_kind)
        el.tail = _sanitize_text(el.tail, labels)


def sanitize_html(html: str, labels, source: str) -> str:
    """解析→脱敏→美化,返回带溯源头的完整骨架 HTML 文本"""
    parser = etree.HTMLParser(encoding='utf-8')
    root = etree.fromstring(html.encode('utf-8'), parser=parser)
    sanitize_tree(root, labels)
    body = etree.tostring(root, encoding='unicode', pretty_print=True, method='html')
    stamp = datetime.now().isoformat(timespec='seconds')
    return f'<!-- sanitized: {source} | {stamp} | rules v1 -->\n{body}'
