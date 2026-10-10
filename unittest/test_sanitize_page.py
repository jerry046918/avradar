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
    # v2: 溯源头里的域名也换代称(树内已有2个域,源URL排到host3),只留结构与时间戳
    assert out.startswith('<!-- sanitized: https://⟨host3⟩/⟨seg⟩ | ')
    assert 'rules v2 -->' in out


def test_whitespace_only_text_normalized():
    # pretty_print 会重新引入缩进空白,所以直接单测 helper
    assert sp._sanitize_text('\n   ', set()) == ' '
    assert sp._sanitize_text('', set()) == ''
    assert sp._sanitize_text(None, set()) is None


def test_structural_attrs_kept_verbatim():
    out = run()
    assert 'class="container"' in out
    assert 'id="main"' in out
    assert 'class="bigImage"' in out
    assert 'name="⟨text:11⟩"' in out       # v2: meta 的 name 一律占位(广告校验名带词根)


def test_content_attrs_placeholder():
    out = run()
    assert 'alt="⟨text:11⟩"' in out        # "photo words"
    assert 'data-id="⟨text:5⟩"' in out     # "12345"
    assert 'content="⟨text:15⟩"' in out    # "words and words"


def test_url_attrs_structure_kept():
    out = run()
    # 协议+路径保留,host 代称,最后一段脱敏;相对路径同样处理
    assert 'https://⟨host1⟩/big/2023/⟨seg⟩' in out
    assert '/thumbs/⟨seg⟩' in out
    # data-src 属 URL 形状的 data-*,走 URL 规则(host2=cdn.example.net)
    assert 'https://⟨host2⟩/v/⟨seg⟩' in out
    # query 参数名保留、值脱敏
    assert 'page=⟨qp⟩' in out and 'sort=⟨qp⟩' in out
    assert 'cover.jpg' not in out and 'abc123' not in out and 'xyz456' not in out


def test_srcset_multiple_urls():
    html = ('<img srcset="https://cdn.example.com/a/one.jpg 1x, '
            'https://cdn.example.com/a/two.jpg 2x"/>')
    out = sp.sanitize_html(html, set(), 'test')
    assert out.count('https://⟨host1⟩/a/⟨seg⟩') == 2    # v2: host 代称化
    assert '1x' in out and '2x' in out       # 尺寸描述符保留


def test_non_url_attr_value_treated_as_text():
    # javascript: 有 scheme,走 URL 规则:path='void(0)' 最后一段被替换
    out = sp.sanitize_html('<a href="javascript:void(0)">x</a>', set(), 't')
    assert 'href="javascript:⟨seg⟩"' in out


def test_all_original_text_gone():
    out = run()
    for original in ('Some Page Title', 'Keyword ABC-123 title', 'ABP-647',
                     'link text', 'photo words', 'words and words', '12345'):
        assert original not in out, original


def test_comment_tail_text_preserved_as_placeholder():
    # 注释删除时其 tail 文本需并入相邻文本节点,脱敏后仍体现为占位符
    out = sp.sanitize_html('<p>text<!-- c -->more</p>', set(), 't')
    assert 'textmore' not in out
    assert '⟨text:8⟩' in out


def test_srcset_junk_tokens_placeholderized():
    html = ('<img srcset="/a.jpg 1x, '
            'https://cdn.example.com/c/cover.jpg SECRET DATA"/>')
    out = sp.sanitize_html(html, set(), 't')
    assert 'SECRET' not in out and 'DATA' not in out
    assert '1x' in out                      # 合法描述符保留


def test_url_userinfo_stripped():
    out = sp.sanitize_html('<a href="https://user:secret@host.com/a/b.jpg">x</a>',
                           set(), 't')
    assert 'user:secret' not in out and 'secret' not in out
    assert 'https://⟨host1⟩/a/⟨seg⟩' in out      # v2: host 代称化


def test_malformed_url_does_not_crash():
    out = sp.sanitize_html('<a href="http://[::1/x">x</a>', set(), 't')
    assert '[::1/x' not in out              # 无泄露


def test_build_labels_merges_crawlers_base_and_cli(tmp_path):
    web = tmp_path / 'web'
    web.mkdir()
    (web / 'fake_crawler.py').write_text(
        'el = tree.xpath("//span[text()=\'レーベル:\']")\n', encoding='utf-8')
    labels = sp.build_labels(web, extra=['自定义标签:'])
    assert 'レーベル:' in labels       # 从爬虫源码提取
    assert '自定义标签:' in labels     # CLI 追加
    assert '識別碼:' in labels         # 兜底清单


def test_build_labels_missing_dir_falls_back_to_base(tmp_path):
    labels = sp.build_labels(tmp_path / 'nope', ())
    assert labels == sp.BASE_LABELS


def test_load_input_local_file(tmp_path):
    f = tmp_path / 'page.html'
    f.write_text('<html><body>hi</body></html>', encoding='utf-8')
    html, provenance = sp.load_input(str(f))
    assert 'hi' in html
    assert provenance.endswith('page.html')


def test_load_input_url_uses_proxy(monkeypatch):
    class FakeResp:
        text = '<html>net</html>'
        apparent_encoding = 'utf-8'
        def raise_for_status(self):
            pass
    captured = {}

    def fake_get(url, headers=None, proxies=None, timeout=None, verify=False):
        captured.update(url=url, headers=headers, proxies=proxies,
                        timeout=timeout, verify=verify)
        return FakeResp()

    monkeypatch.setattr(sp.requests, 'get', fake_get)
    html, provenance = sp.load_input('https://example.com/x', proxy='http://127.0.0.1:7897')
    assert html == '<html>net</html>'
    assert provenance == 'https://example.com/x'
    assert captured['url'] == 'https://example.com/x'
    assert captured['proxies'] == {'http': 'http://127.0.0.1:7897',
                                   'https': 'http://127.0.0.1:7897'}
    assert captured['headers'] == {'User-Agent': sp.UA}
    assert captured['timeout'] == 20
    assert captured['verify'] is False


def test_classify_error_common_cases():
    assert '代理不可用' in sp.classify_error(Exception('ProxyError: boom'))
    assert '连接超时' in sp.classify_error(Exception('ConnectTimeout: t'))
    assert '被重置' in sp.classify_error(Exception('Connection aborted'))


def test_default_output_naming():
    p = sp.default_output('https://www.javbus.com/ABP-647', {'www.javbus.com': 'host1'})
    assert p.parent == Path('skeleton')
    assert p.name.startswith('host1_') and p.suffix == '.html'
    assert 'javbus' not in p.name            # v2: 文件名本身不得带站点词根
    p2 = sp.default_output('my saved page.html')
    assert p2.name.startswith('my_saved_page_')   # stem 'my saved page' 空格归一化为下划线


def test_build_labels_tolerates_unreadable_and_nonutf8_files(tmp_path):
    web = tmp_path / 'web'
    web.mkdir()
    (web / 'fake.py').mkdir()                      # 目录名叫 .py:read_text 抛 OSError
    (web / 'gbk.py').write_bytes(                  # GBK 字节:UTF-8 解码抛 UnicodeDecodeError
        b'# \xd6\xd0\xce\xc4 comment\nel = tree.xpath("//span[text()=\'x\']")\n')
    labels = sp.build_labels(web)                  # 不应抛异常
    assert '識別碼:' in labels                     # 兜底清单仍在


def test_build_labels_extracts_double_quoted_literals(tmp_path):
    web = tmp_path / 'web'
    web.mkdir()
    (web / 'dq.py').write_text(
        'el = tree.xpath(\'//span[text()="double:"]\')\n', encoding='utf-8')
    labels = sp.build_labels(web)
    assert 'double:' in labels


def test_evaluate_xpaths_reports_hits(capsys):
    out = run()
    sp.evaluate_xpaths(out, ["//h3/text()", "//div[@class='nope']", 'count(//div)'])
    printed = capsys.readouterr().out
    assert '⟨text:21⟩' in printed       # 命中并展示脱敏后文本
    assert '0 个匹配' in printed and 'MISS' in printed
    assert '1.0' in printed             # count() 数字结果


def test_main_end_to_end_local_file(tmp_path, monkeypatch, capsys):
    monkeypatch.chdir(tmp_path)
    src = tmp_path / 'in.html'
    src.write_text(HTML, encoding='utf-8')
    with pytest.raises(SystemExit) as exc:
        sp.main([str(src), '--no-proxy', '--xpath', '//h3/text()'])
    assert exc.value.code == 0
    assert '[OK]' in capsys.readouterr().out
    files = list((tmp_path / 'skeleton').glob('*.html'))
    assert len(files) == 1
    content = files[0].read_text(encoding='utf-8')
    assert content.startswith('<!-- sanitized:')
    assert '識別碼:' in content
    assert 'ABP-647' not in content


def test_main_all_failed_exit_code(tmp_path, monkeypatch, capsys):
    monkeypatch.chdir(tmp_path)
    with pytest.raises(SystemExit) as exc:
        sp.main([str(tmp_path / 'missing.html')])
    assert exc.value.code == 1
    assert '[FAIL]' in capsys.readouterr().err


def test_classify_error_read_timeout():
    assert '读超时' in sp.classify_error(Exception('Read timed out. (read timeout=20)'))


def test_default_output_strips_userinfo():
    p = sp.default_output('https://USER:PaSS@javbus.com/x', {'javbus.com': 'host1'})
    assert p.name.startswith('host1_')
    assert 'USER' not in p.name and 'PaSS' not in p.name


def test_load_input_uppercase_scheme_is_url(monkeypatch):
    captured = {}

    def fake_get(url, headers=None, proxies=None, timeout=None, verify=False):
        captured['url'] = url
        return type('R', (), {'text': '<html/>', 'apparent_encoding': 'utf-8',
                              'raise_for_status': lambda self: None})()

    monkeypatch.setattr(sp.requests, 'get', fake_get)
    html, provenance = sp.load_input('HTTPS://example.com/x')
    assert captured['url'] == 'HTTPS://example.com/x'
    assert provenance == 'HTTPS://example.com/x'


def test_evaluate_xpaths_invalid_expression(capsys):
    out = run()
    sp.evaluate_xpaths(out, ["//div[@class="])
    printed = capsys.readouterr().out
    assert '[INVALID]' in printed


def test_main_mixed_success_failure_exit_zero(tmp_path, monkeypatch, capsys):
    monkeypatch.chdir(tmp_path)
    good = tmp_path / 'good.html'
    good.write_text(HTML, encoding='utf-8')
    with pytest.raises(SystemExit) as exc:
        sp.main([str(good), str(tmp_path / 'missing.html')])
    assert exc.value.code == 0
    captured = capsys.readouterr()
    assert '[OK]' in captured.out and '[FAIL]' in captured.err


def test_main_output_guard_rejects_multiple_inputs(tmp_path, monkeypatch):
    monkeypatch.chdir(tmp_path)
    a = tmp_path / 'a.html'
    a.write_text(HTML, encoding='utf-8')
    b = tmp_path / 'b.html'
    b.write_text(HTML, encoding='utf-8')
    with pytest.raises(SystemExit) as exc:
        sp.main([str(a), str(b), '-o', 'out.html'])
    assert exc.value.code == 2


def test_main_unwritable_output_counts_as_failure(tmp_path, monkeypatch, capsys):
    monkeypatch.chdir(tmp_path)
    good = tmp_path / 'good.html'
    good.write_text(HTML, encoding='utf-8')
    blocker = tmp_path / 'blocker'
    blocker.write_text('x', encoding='utf-8')      # 一个普通文件,当目录用必然失败
    with pytest.raises(SystemExit) as exc:
        sp.main([str(good), '-o', str(blocker / 'sub' / 'out.html')])
    assert exc.value.code == 1
    assert '[FAIL]' in capsys.readouterr().err


def test_main_same_second_same_stem_no_clobber(tmp_path, monkeypatch):
    monkeypatch.chdir(tmp_path)
    d1 = tmp_path / 'd1'
    d2 = tmp_path / 'd2'
    d1.mkdir()
    d2.mkdir()
    (d1 / 'page.html').write_text(HTML, encoding='utf-8')
    (d2 / 'page.html').write_text(HTML, encoding='utf-8')
    with pytest.raises(SystemExit) as exc:
        sp.main([str(d1 / 'page.html'), str(d2 / 'page.html')])
    assert exc.value.code == 0
    files = list((tmp_path / 'skeleton').glob('page_*.html'))
    assert len(files) == 2                          # 同秒同名输入不互相覆盖


# ---------- v2: 域名代称化 / meta name 占位 / 敏感词根兜底 ----------
# 实测 en.jav321.com 泄漏:jav321/dmm/juicyads/trafficjunky/ero_verify 等成人行业词根
# 经域名、meta name 属性和溯源注释存活,LLM 内容过滤仍会命中,因此 v2 加三层纵深。

SENS_HTML = (
    '<html><head>'
    '<meta name="juicyads-site-verification" content="abc"/>'
    '<meta name="ero_verify" content="xyz"/>'
    '<script type="text/javascript" src="https://js.juicyads.com/x/y.js"></script>'
    '</head><body>'
    '<div class="ero-banner" id="ad1">'
    '<a href="https://en.jav321.com/video/snos00377">t</a>'
    '<img src="https://pics.dmm.co.jp/a/b.jpg" alt="p"/>'
    '<img src="https://pics.dmm.co.jp/a/c.jpg" alt="q"/>'
    '</div><input name="sn"/></body></html>'
)


def run_sensitive():
    host_map = {}
    out = sp.sanitize_html(SENS_HTML, set(), 'https://en.jav321.com/video/snos00377', host_map)
    return out, host_map


def test_hosts_replaced_with_aliases():
    out, host_map = run_sensitive()
    for leak in ('jav321', 'juicyads', 'dmm.co.jp'):
        assert leak not in out
    # 编号按首次出现顺序:script src 的 js.juicyads.com 在树中最先出现
    assert host_map == {'js.juicyads.com': 'host1', 'en.jav321.com': 'host2',
                        'pics.dmm.co.jp': 'host3'}


def test_same_host_gets_stable_alias():
    out, _ = run_sensitive()
    assert out.count('⟨host3⟩') == 2          # 两处 pics.dmm.co.jp 引用共用同一别名


def test_meta_name_masked_but_input_name_kept():
    out, _ = run_sensitive()
    assert 'juicyads-site-verification' not in out
    assert 'ero_verify' not in out
    assert 'name="sn"' in out                  # <input name> 是解析用的结构信息,保留


def test_sensitive_class_masked():
    out, _ = run_sensitive()
    assert 'ero-banner' not in out             # 结构性属性值也要过敏感词根检查


def test_safe_tokens_not_masked():
    out, _ = run_sensitive()
    assert 'text/javascript' in out            # "jav" 不得误杀 javascript
    assert sp._contains_sensitive('hero-banner') is False   # "ero" 不得误杀 hero
    assert sp._contains_sensitive('trafficjunky') is True
    assert sp._contains_sensitive('type') is False


def test_provenance_comment_sanitized():
    out, _ = run_sensitive()
    first_line = out.splitlines()[0]
    assert 'jav321' not in first_line and 'snos00377' not in first_line


def test_default_output_uses_alias_and_masks_cjk(tmp_path):
    assert 'jav321' not in str(sp.default_output('https://en.jav321.com/x',
                                                 {'en.jav321.com': 'host1'}))
    local = str(sp.default_output('SNOS-377 河北彩花.html', {}))
    assert '河北彩花' not in local


def test_main_writes_host_map_file(tmp_path, monkeypatch, capsys):
    monkeypatch.chdir(tmp_path)
    good = tmp_path / 'good.html'
    good.write_text(HTML, encoding='utf-8')
    with pytest.raises(SystemExit) as exc:
        sp.main([str(good)])
    assert exc.value.code == 0
    maps = list((tmp_path / 'skeleton').glob('*.map.txt'))
    assert len(maps) == 1
    content = maps[0].read_text(encoding='utf-8')
    assert 'pics.example.com' in content       # 真实域名只落在伴随 map 文件里
    assert 'cdn.example.net' in content
    assert '.map.txt' in capsys.readouterr().out
