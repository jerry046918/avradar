"""sanitize_page.py 的离线单元测试(不访问网络)"""
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))  # 仓库根,导入根级脚本

import pytest

import sanitize_page as sp

# 合成的中性测试页:结构仿照真实站点,内容无敏感文本
HTML = (
    '<html><head><title>Some Page Title</title>'
    '<script>var x = 1;</script><style>.a{color:red}</style>'
    '<meta name="description" content="words and words"/></head>'
    '<body><!-- hidden comment -->'
    '<div class="container" id="main" data-id="12345">'
    '<h3>Keyword ABC-123 title</h3>'
    '<a class="bigImage" href="https://pics.example.com/big/2023/cover.jpg">'
    '<img src="/thumbs/abc123.jpg" data-src="https://cdn.example.net/v/xyz456.webp" alt="photo words"/></a>'
    '<p><span class="header">識別碼:</span>ABP-647</p>'
    '<a href="/videos/list?page=3&amp;sort=new">link text</a>'
    '</div></body></html>'
)


def run(labels=None):
    return sp.sanitize_html(HTML, labels or {'識別碼:'}, 'https://example.com/test')


def test_whitelist_label_kept_verbatim():
    assert '識別碼:' in run()


def test_nonwhitelist_text_replaced_with_char_count():
    out = run()
    assert 'Some Page Title' not in out
    assert '⟨text:15⟩' in out   # <title> 15 字符
    assert 'Keyword ABC-123 title' not in out
    assert '⟨text:21⟩' in out   # <h3> 21 字符


def test_tail_text_sanitized():
    # "ABP-647" 是 <span> 的 tail(javbus 从 .tail 读日期,必须覆盖)
    out = run()
    assert 'ABP-647' not in out
    assert '⟨text:7⟩' in out
    assert 'link text' not in out
    assert '⟨text:9⟩' in out


def test_script_style_element_kept_content_placeholder():
    out = run()
    assert '<script' in out and '</script>' in out and '⟨js:10⟩' in out
    assert 'var x' not in out
    assert '<style' in out and '⟨css:13⟩' in out and 'color:red' not in out


def test_comments_removed_provenance_header_present():
    out = run()
    assert 'hidden comment' not in out
    assert out.startswith('<!-- sanitized: https://example.com/test | ')
    assert 'rules v1 -->' in out


def test_whitespace_only_text_normalized():
    # pretty_print 会重新引入缩进空白,所以直接单测 helper
    assert sp._sanitize_text('\n   ', set()) == ' '
    assert sp._sanitize_text('', set()) == ''
    assert sp._sanitize_text(None, set()) is None
