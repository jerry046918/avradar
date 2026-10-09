# HTML Sanitizer Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** Build `sanitize_page.py`, a standalone dev tool that converts AV-site pages (URL or browser-saved file) into a structure-only HTML skeleton — all DOM nodes, tags, class/id attribute names preserved; text, URLs, and content attribute values replaced with placeholders — so an LLM can develop xpath-based crawlers from structure without exposure to explicit content.

**Architecture:** Single root-level script (same habit as `diagnose_all_sites.py`), no imports from the `avradar` package. lxml parses the page, one recursive walk sanitizes text/tail/attributes in place and drops comments, output is pretty-printed to `skeleton/<name>_<timestamp>.html`. Label whitelist = literals grepped from `avradar/web/*.py` at runtime ∪ built-in base list ∪ `--label` CLI additions.

**Tech Stack:** Python 3.10+ (repo requires >=3.10,<3.14), lxml, requests. pytest for offline unit tests.

**Spec:** `docs/superpowers/specs/2026-10-10-html-sanitizer-design.md`

**CRITICAL constraint:** The working tree has unrelated uncommitted changes (`avradar/__main__.py`, `avradar/web/*.py`, untracked files). **Never** use `git add -A` / `git add .`. Stage only the exact files named in each task.

---

### Task 1: Core text sanitization in `sanitize_html`

**Files:**
- Create: `unittest/test_sanitize_page.py`
- Create: `sanitize_page.py`

- [ ] **Step 1: Capture the pre-existing test baseline**

Run: `uv run pytest unittest/ -q 2>&1 | tail -5`
Record the failure count/list BEFORE this plan's changes — do NOT hard-code expectations: on this machine the full suite has many pre-existing failures dominated by live-network tests in `test_crawlers.py`/`test_proxyfree.py`, and the run takes ~7–8 minutes (needs Clash up). `unittest/test_sanitize_page.py` alone is the fast signal during development. Task 6 compares against this recorded baseline — the plan is only responsible for `test_sanitize_page.py` being green and for not adding new failures elsewhere.

- [ ] **Step 2: Write failing tests (text rules only)**

Create `unittest/test_sanitize_page.py`:

```python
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
```

(Do NOT test attribute values here — attribute sanitization lands in Task 2.)

- [ ] **Step 3: Run tests to verify they fail**

Run: `uv run pytest unittest/test_sanitize_page.py -v`
Expected: collection error, `ModuleNotFoundError: No module named 'sanitize_page'`

- [ ] **Step 4: Implement the core in `sanitize_page.py`**

Create `sanitize_page.py` at repo root (attribute sanitization comes in Task 2 — note `sanitize_tree` does not touch `el.attrib` yet):

```python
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
```

- [ ] **Step 5: Run tests to verify they pass**

Run: `uv run pytest unittest/test_sanitize_page.py -v`
Expected: 6 passed

- [ ] **Step 6: Commit**

```bash
git add sanitize_page.py unittest/test_sanitize_page.py
git commit -m "feat: add sanitize_page core (text/tail/script/style/comment rules)"
```

---

### Task 2: Attribute sanitization (structural / URL / content / data-*)

**Files:**
- Modify: `sanitize_page.py`
- Modify: `unittest/test_sanitize_page.py`

- [ ] **Step 1: Write failing tests**

Append to `unittest/test_sanitize_page.py`:

```python
def test_structural_attrs_kept_verbatim():
    out = run()
    assert 'class="container"' in out
    assert 'id="main"' in out
    assert 'class="bigImage"' in out
    assert 'name="description"' in out


def test_content_attrs_placeholder():
    out = run()
    assert 'alt="⟨text:11⟩"' in out        # "photo words"
    assert 'data-id="⟨text:5⟩"' in out     # "12345"
    assert 'content="⟨text:15⟩"' in out    # "words and words"


def test_url_attrs_structure_kept():
    out = run()
    # 协议+域名+路径保留,最后一段脱敏;相对路径同样处理
    assert 'https://pics.example.com/big/2023/⟨seg⟩' in out
    assert '/thumbs/⟨seg⟩' in out
    # data-src 属 URL 形状的 data-*,走 URL 规则
    assert 'https://cdn.example.net/v/⟨seg⟩' in out
    # query 参数名保留、值脱敏
    assert 'page=⟨qp⟩' in out and 'sort=⟨qp⟩' in out
    assert 'cover.jpg' not in out and 'abc123' not in out and 'xyz456' not in out


def test_srcset_multiple_urls():
    html = ('<img srcset="https://cdn.example.com/a/one.jpg 1x, '
            'https://cdn.example.com/a/two.jpg 2x"/>')
    out = sp.sanitize_html(html, set(), 'test')
    assert out.count('https://cdn.example.com/a/⟨seg⟩') == 2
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
```

- [ ] **Step 2: Run tests to verify they fail**

Run: `uv run pytest unittest/test_sanitize_page.py -v`
Expected: 5 failed / 7 passed — the 5 new attribute tests fail (`alt="photo words"` still present — attributes untouched) while `test_structural_attrs_kept_verbatim` passes trivially (structural attrs are already left untouched). Task 1 tests stay green.

- [ ] **Step 3: Implement attribute rules + placeholder percent-encoding restore**

Add constants near the top of `sanitize_page.py` (after `UA`):

```python
# 值原样保留的结构性属性
STRUCTURAL_ATTRS = {'class', 'id', 'name', 'for', 'type', 'rel', 'role'}
# 值按 URL 规则脱敏的属性
URL_ATTRS = {'href', 'src', 'srcset', 'action', 'poster'}
# data-* 中值按 URL 规则脱敏的名字后缀(懒加载图片等)
URL_DATA_SUFFIXES = ('-src', '-url', '-original', '-bg')
```

Add functions:

```python
def sanitize_url(value: str) -> str:
    """保留 协议+域名+路径结构;最后一段路径与查询值脱敏"""
    value = value.strip()
    parts = urlsplit(value)
    looks_like_url = bool(parts.scheme or parts.netloc) or value.startswith('/')
    if not looks_like_url:
        return _ph('text', value)
    segs = parts.path.split('/')
    for i in range(len(segs) - 1, -1, -1):
        if segs[i]:
            segs[i] = '⟨seg⟩'
            break
    query = '&'.join(f'{k}=⟨qp⟩' for k, _ in parse_qsl(parts.query, keep_blank_values=True))
    return urlunsplit((parts.scheme, parts.netloc, '/'.join(segs), query, ''))


def sanitize_srcset(value: str) -> str:
    """srcset 含多个逗号分隔的 URL+描述符,逐项脱敏"""
    entries = []
    for entry in value.split(','):
        bits = entry.strip().split()
        if not bits:
            continue
        entries.append(' '.join([sanitize_url(bits[0])] + bits[1:]))
    return ', '.join(entries)


def _sanitize_attr(name: str, value: str) -> str:
    if not value:
        return value
    if name in STRUCTURAL_ATTRS:
        return value
    if name in URL_ATTRS:
        return sanitize_srcset(value) if name == 'srcset' else sanitize_url(value)
    if name.startswith('data-') and name.endswith(URL_DATA_SUFFIXES):
        return sanitize_url(value)
    return _ph('text', value)
```

Wire into `sanitize_tree` — inside the element loop, after the tail line:

```python
        for name in list(el.attrib):
            el.attrib[name] = _sanitize_attr(name, el.attrib[name])
```

**Critical serialization fix** — libxml2's HTML serializer percent-encodes non-ASCII characters in the URL attributes it recognizes (`href`, `src`, ...), turning `⟨seg⟩` into `%E2%9F%A8seg%E2%9F%A9` in the output (verified with lxml 6.1.0 / libxml2 2.11.9 in this repo's venv). Non-URL attributes (`alt`, `data-src`, `srcset`) and text nodes are NOT encoded. Restore the literal characters with a targeted post-processing step in `sanitize_html` — replace the whole return section of `sanitize_html` with:

```python
    body = etree.tostring(root, encoding='unicode', pretty_print=True, method='html')
    # libxml2 会对 href/src 等 URL 属性做百分号编码,把占位符尖括号编码成 %E2%9F%A8/%E2%9F%A9,还原之
    body = re.sub(r'%E2%9F%A8', '⟨', body, flags=re.IGNORECASE)
    body = re.sub(r'%E2%9F%A9', '⟩', body, flags=re.IGNORECASE)
    stamp = datetime.now().isoformat(timespec='seconds')
    return f'<!-- sanitized: {source} | {stamp} | rules v1 -->\n{body}'
```

This regex only touches the UTF-8 percent-encoded forms of `⟨`/`⟩` themselves. Original page content cannot leak through it, and whitelist labels surviving verbatim in text nodes are unaffected (text nodes are never percent-encoded by the serializer).

- [ ] **Step 4: Run tests to verify they pass**

Run: `uv run pytest unittest/test_sanitize_page.py -v`
Expected: 12 passed (6 from Task 1 + 6 new, including `test_all_original_text_gone`, deliberately deferred from Task 1 to here)

- [ ] **Step 5: Commit**

```bash
git add sanitize_page.py unittest/test_sanitize_page.py
git commit -m "feat: sanitize attributes (structural kept, URL-shaped, content placeholders)"
```

---

### Task 3: Label whitelist builder

**Files:**
- Modify: `sanitize_page.py`
- Modify: `unittest/test_sanitize_page.py`

- [ ] **Step 1: Write failing tests**

Append:

```python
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
```

- [ ] **Step 2: Run tests to verify they fail**

Run: `uv run pytest unittest/test_sanitize_page.py -v`
Expected: 2 FAIL with `AttributeError: module 'sanitize_page' has no attribute 'build_labels'`

- [ ] **Step 3: Implement `build_labels` and `BASE_LABELS`**

Add to `sanitize_page.py`:

```python
# 自动提取失败时的兜底白名单(各站常见字段标签,含繁中/日/英)
BASE_LABELS = {
    '識別碼:', '發行日期:', '長度:', '導演:', '制作商:', '發行商:', '系列:', '演員:', '出演者',
    '出演者:', '品番:', 'シリーズ:', 'メーカー:', 'レーベル:', '監督:', '収録時間:',
    'Release Date:', 'Director:', 'Maker:', 'Studio:', 'Label:', 'Series:', 'Runtime:', 'ID:',
}

# 匹配爬虫源码里的 text()='...' / text()="..." 字面量
TEXT_LITERAL_RE = re.compile(r"""text\(\)\s*=\s*(['"])(.+?)\1""")


def build_labels(web_dir: Path, extra=()) -> set:
    """白名单 = 爬虫源码提取 ∪ BASE_LABELS ∪ CLI 追加"""
    labels = set(BASE_LABELS) | set(extra)
    if web_dir.is_dir():
        for py in web_dir.glob('*.py'):
            try:
                src = py.read_text(encoding='utf-8')
            except OSError:
                continue
            for m in TEXT_LITERAL_RE.finditer(src):
                labels.add(m.group(2).strip())
    return labels
```

- [ ] **Step 4: Run tests to verify they pass**

Run: `uv run pytest unittest/test_sanitize_page.py -v`
Expected: 14 passed

- [ ] **Step 5: Sanity-check extraction against the real crawler tree**

Run: `uv run python -c "from pathlib import Path; import sanitize_page as sp; ls=sp.build_labels(Path('avradar/web')); print(len(ls)); print(sorted(ls)[:15])"`
Expected: prints a count well above `len(sp.BASE_LABELS)` (real crawlers contribute ~dozens of labels like `識別碼:`, `発行日:`, `シリーズ名:`)

- [ ] **Step 6: Commit**

```bash
git add sanitize_page.py unittest/test_sanitize_page.py
git commit -m "feat: build label whitelist from crawler sources + base list"
```

---

### Task 4: Input/output layer (load, classify errors, default output name)

**Files:**
- Modify: `sanitize_page.py`
- Modify: `unittest/test_sanitize_page.py`

- [ ] **Step 1: Write failing tests**

Append:

```python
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
        captured['proxies'] = proxies
        captured['url'] = url
        return FakeResp()

    monkeypatch.setattr(sp.requests, 'get', fake_get)
    html, provenance = sp.load_input('https://example.com/x', proxy='http://127.0.0.1:7897')
    assert html == '<html>net</html>'
    assert provenance == 'https://example.com/x'
    assert captured['url'] == 'https://example.com/x'
    assert captured['proxies'] == {'http': 'http://127.0.0.1:7897',
                                   'https': 'http://127.0.0.1:7897'}


def test_classify_error_common_cases():
    assert '代理不可用' in sp.classify_error(Exception('ProxyError: boom'))
    assert '连接超时' in sp.classify_error(Exception('ConnectTimeout: t'))
    assert '被重置' in sp.classify_error(Exception('Connection aborted'))


def test_default_output_naming():
    p = sp.default_output('https://www.javbus.com/ABP-647')
    assert p.parent == Path('skeleton')
    assert p.name.startswith('javbus.com_') and p.suffix == '.html'
    p2 = sp.default_output('my saved page.html')
    assert p2.name.startswith('my_saved_page_')   # stem 'my saved page' 空格归一化为下划线
```

- [ ] **Step 2: Run tests to verify they fail**

Run: `uv run pytest unittest/test_sanitize_page.py -v`
Expected: 4 FAIL (`AttributeError` on `load_input` / `classify_error` / `default_output`)

- [ ] **Step 3: Implement the IO layer**

Add to `sanitize_page.py`:

```python
def classify_error(exc: Exception) -> str:
    """把网络/文件异常归类成简短中文结论(风格同 diagnose_all_sites.py)"""
    msg = str(exc)
    if 'ProxyError' in msg:
        return '代理不可用'
    if 'ConnectTimeout' in msg or 'timed out' in msg:
        return '连接超时'
    if 'SSLEOFError' in msg or 'UNEXPECTED_EOF' in msg:
        return 'SSL掐断'
    if 'ConnectionResetError' in msg or 'Connection aborted' in msg:
        return '被重置'
    if 'getaddrinfo' in msg:
        return 'DNS失败'
    return f'{type(exc).__name__}: {msg[:80]}'


def load_input(source: str, proxy=None):
    """返回 (html文本, 溯源描述);URL 用 requests 抓取,否则按本地文件读"""
    if re.match(r'^https?://', source):
        proxies = {'http': proxy, 'https': proxy} if proxy else None
        resp = requests.get(source, headers={'User-Agent': UA}, proxies=proxies,
                            timeout=20, verify=False)
        resp.raise_for_status()
        resp.encoding = resp.apparent_encoding or 'utf-8'
        return resp.text, source
    path = Path(source)
    return path.read_text(encoding='utf-8', errors='replace'), str(path.resolve())


def default_output(source: str) -> Path:
    """URL 取 host(去 www.),本地文件取去扩展名文件名;非法字符转下划线"""
    ts = datetime.now().strftime('%Y%m%d-%H%M%S')
    m = re.match(r'^https?://([^/]+)', source)
    stem = m.group(1).removeprefix('www.') if m else Path(source).stem
    return Path('skeleton') / f'{re.sub(r"[^\w.-]", "_", stem)}_{ts}.html'
```

- [ ] **Step 4: Run tests to verify they pass**

Run: `uv run pytest unittest/test_sanitize_page.py -v`
Expected: 18 passed

- [ ] **Step 5: Commit**

```bash
git add sanitize_page.py unittest/test_sanitize_page.py
git commit -m "feat: add input/output layer (URL/file load, error classify, output naming)"
```

---

### Task 5: xpath evaluation + CLI `main()`

**Files:**
- Modify: `sanitize_page.py`
- Modify: `unittest/test_sanitize_page.py`

- [ ] **Step 1: Write failing tests**

Append:

```python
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
```

- [ ] **Step 2: Run tests to verify they fail**

Run: `uv run pytest unittest/test_sanitize_page.py -v`
Expected: 3 FAIL (`AttributeError` on `evaluate_xpaths` / `main`)

- [ ] **Step 3: Implement `evaluate_xpaths` and `main`**

Add to `sanitize_page.py`:

```python
def evaluate_xpaths(skeleton_text: str, xpaths):
    """对脱敏后的骨架逐条求值 xpath,打印命中情况"""
    parser = etree.HTMLParser(encoding='utf-8')
    root = etree.fromstring(skeleton_text.encode('utf-8'), parser=parser)
    for xp in xpaths:
        try:
            hits = root.xpath(xp)
        except etree.XPathError as e:
            print(f'  [INVALID] {xp} -> {e}')
            continue
        if not isinstance(hits, list):   # bool 或标量(count() 返回 float),没有 len()
            print(f'  [{"OK" if hits else "MISS"}] {xp} -> {hits}')
            continue
        print(f'  [{"OK" if hits else "MISS"}] {xp} -> {len(hits)} 个匹配')
        for h in hits[:3]:
            if isinstance(h, etree._Element):
                ident = h.get('id') or h.get('class') or ''
                suffix = f' #{ident}' if ident else ''
                print(f'      <{h.tag}{suffix}>')
            else:
                print(f'      {h}')


def main(argv=None):
    sys.stdout.reconfigure(errors='replace')   # Windows 控制台遇 ⟨⟩ 不炸
    ap = argparse.ArgumentParser(
        description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument('inputs', nargs='+', help='URL(http/https) 或本地 HTML 文件路径,可多个')
    ap.add_argument('-o', '--output', help='输出文件路径(仅单个输入时可用)')
    ap.add_argument('--proxy', default=DEFAULT_PROXY, help=f'代理地址,默认 {DEFAULT_PROXY}')
    ap.add_argument('--no-proxy', action='store_true', help='直连,不走代理')
    ap.add_argument('--label', action='append', default=[], metavar='TEXT',
                    help='追加白名单标签文本,可多次')
    ap.add_argument('--xpath', action='append', default=[], metavar='EXPR',
                    help='对脱敏结果测试 xpath,可多次')
    args = ap.parse_args(argv)

    if args.output and len(args.inputs) > 1:
        ap.error('--output 仅支持单个输入')

    labels = build_labels(Path(__file__).resolve().parent / 'avradar' / 'web', args.label)
    proxy = None if args.no_proxy else args.proxy

    failed = 0
    for source in args.inputs:
        try:
            html, provenance = load_input(source, proxy)
            skeleton = sanitize_html(html, labels, provenance)
        except Exception as e:
            print(f'[FAIL] {source}: {classify_error(e)}', file=sys.stderr)
            failed += 1
            continue
        out = Path(args.output) if args.output else default_output(source)
        out.parent.mkdir(parents=True, exist_ok=True)
        out.write_text(skeleton, encoding='utf-8')
        print(f'[OK] {source} -> {out} '
              f'(骨架 {len(skeleton) // 1024} KB, 原文 {len(html) // 1024} KB)')
        if args.xpath:
            print('xpath 测试:')
            evaluate_xpaths(skeleton, args.xpath)
    sys.exit(1 if failed == len(args.inputs) else 0)


if __name__ == '__main__':
    main()
```

Also add `import argparse` to the imports at the top.

- [ ] **Step 4: Run tests to verify they pass**

Run: `uv run pytest unittest/test_sanitize_page.py -v`
Expected: 21 passed

- [ ] **Step 5: Commit**

```bash
git add sanitize_page.py unittest/test_sanitize_page.py
git commit -m "feat: add CLI entry, multi-input loop and xpath testing flag"
```

---

### Task 6: Full regression + real-page manual verification

**Files:**
- Modify (only if fixes needed): `sanitize_page.py`, `unittest/test_sanitize_page.py`

- [ ] **Step 1: Run the entire test suite (offline regression)**

Run: `uv run pytest unittest/ -q 2>&1 | tail -5` (takes ~7–8 min, live-network tests included)
Expected: compare against the baseline captured in Task 1 Step 1 — `test_sanitize_page.py` fully green, and no NEW failures anywhere versus that baseline. Pre-existing failures (mostly live-network crawler tests) are not this plan's responsibility.

- [ ] **Step 2: Manual verification on a real page (needs network/Clash)**

```bash
uv run python sanitize_page.py "https://www.javbus.com/ABP-647" --xpath "//div[@class='container']" --xpath "//h3/text()" --xpath "//a[@class='bigImage']/img/@src"
```
Expected:
- `[OK] ... -> skeleton/javbus.com_<ts>.html (骨架 N KB, 原文 M KB)` with N ≪ M
- All three real javbus xpaths report `[OK]`
- Open the output file: explicit titles replaced by `⟨text:N⟩`, `識別碼:` etc. kept, image URLs show `⟨seg⟩`

If javbus is unreachable, save any detail page from a browser as HTML and run the same command against the file — the verification criteria are identical.

- [ ] **Step 3: Commit any fixes found in manual verification (skip if none)**

```bash
git add sanitize_page.py unittest/test_sanitize_page.py
git commit -m "fix: adjustments from real-page verification"
```

---

## Verification checklist (definition of done)

- [ ] `uv run pytest unittest/test_sanitize_page.py -v` fully green (21 passed)
- [ ] Full suite shows no new failures vs. the Task 1 Step 1 recorded baseline
- [ ] Real or saved page → skeleton file: no original text/URL/attr values survive, structure intact, provenance header present
- [ ] Whitelist labels from crawler sources survive verbatim
- [ ] `--xpath` reports hits against the skeleton (flag repeated per expression)
- [ ] No commits touched any pre-existing file
