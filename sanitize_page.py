"""把站点页面脱敏为结构骨架,供 LLM 基于结构(而非内容)开发爬虫.

用法:
    uv run python sanitize_page.py <URL或本地HTML文件> [更多输入...] [选项]

规则详见 docs/superpowers/specs/2026-10-10-html-sanitizer-design.md
"""
import argparse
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

# 值原样保留的结构性属性
STRUCTURAL_ATTRS = {'class', 'id', 'name', 'for', 'type', 'rel', 'role'}
# 值按 URL 规则脱敏的属性
URL_ATTRS = {'href', 'src', 'srcset', 'action', 'poster'}
# data-* 中值按 URL 规则脱敏的名字后缀(懒加载图片等)
URL_DATA_SUFFIXES = ('-src', '-url', '-original', '-bg')

# 敏感词根:域名/meta校验名/class值等任何残留位置命中即占位(v2 兜底,实测 en.jav321.com
# 的 juicyads/trafficjunky/ero_verify/jav/dmm 词根曾穿过 v1 规则触发内容过滤)
SENSITIVE_ROOTS = ('ero', 'porn', 'jav', 'juicy', 'junky', 'sex', 'xxx', 'adult',
                   'fuck', 'tits', 'nude', 'naked', 'hentai', 'milf', 'dmm',
                   'fanza', 'arzon', 'airav', 'avsox', 'mgstage', 'prestige-av',
                   'av-wiki', 'getchu', 'gyutto', 'fc2')
# 词根匹配前先剔除的安全子串(javascript 含 "jav"、hero 含 "ero",不能误杀)
SAFE_SUBSTRINGS = ('javascript', 'java', 'hero')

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
            except (OSError, UnicodeDecodeError):
                continue
            for m in TEXT_LITERAL_RE.finditer(src):
                labels.add(m.group(2).strip())
    return labels


def classify_error(exc: Exception) -> str:
    """把网络/文件异常归类成简短中文结论(风格同 diagnose_all_sites.py)"""
    msg = str(exc)
    if 'ProxyError' in msg:
        return '代理不可用'
    if 'Read timed out' in msg:
        return '读超时'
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
    if re.match(r'^https?://', source, re.IGNORECASE):
        proxies = {'http': proxy, 'https': proxy} if proxy else None
        resp = requests.get(source, headers={'User-Agent': UA}, proxies=proxies,
                            timeout=20, verify=False)
        resp.raise_for_status()
        resp.encoding = resp.apparent_encoding or 'utf-8'
        return resp.text, source
    path = Path(source)
    return path.read_text(encoding='utf-8', errors='replace'), str(path.resolve())


def _alias_host(netloc: str, host_map: dict) -> str:
    """host → ⟨hostN⟩ 代称;真实映射只落在伴随 .map.txt 里,不进 LLM 视野"""
    key = netloc.lower()
    if key not in host_map:
        host_map[key] = f'host{len(host_map) + 1}'
    return f'⟨{host_map[key]}⟩'


_CJK_RE = re.compile(r'[　-ヿ一-鿿＀-￯]+')


def _mask_local_name(name: str) -> str:
    """本地文件名里的 CJK(可能是女优名等)与敏感词根清掉,只留中性部分"""
    masked = _CJK_RE.sub('', name)
    scrubbed, _ = _scrub_output(masked)
    return re.sub(r'[^\w.-]', '_', scrubbed).strip('._-') or 'page'


def default_output(source: str, host_map: dict = None) -> Path:
    """URL 用 host 代称,本地文件用脱敏后的文件名;时间戳防同秒同名"""
    ts = datetime.now().strftime('%Y%m%d-%H%M%S')
    m = re.match(r'^https?://', source, re.IGNORECASE)
    if m:
        netloc = urlsplit(source).netloc.rsplit('@', 1)[-1]
        stem = _alias_host(netloc, host_map if host_map is not None else {}).strip('⟨⟩')
    else:
        stem = _mask_local_name(Path(source).stem)
    return Path('skeleton') / f'{stem}_{ts}.html'


def _ph(kind: str, text: str) -> str:
    """占位符:⟨kind:字符数⟩,数学尖括号不会与 HTML 语法混淆"""
    return f'⟨{kind}:{len(text)}⟩'


def _contains_sensitive(value: str) -> bool:
    """值里(剔除安全子串后)是否含敏感词根;域名/属性值/class 都用它兜底"""
    v = (value or '').lower()
    for safe in SAFE_SUBSTRINGS:
        v = v.replace(safe, '')
    return any(root in v for root in SENSITIVE_ROOTS)


_TOKEN_RE = re.compile(r'[A-Za-z0-9.-]+')


def _scrub_output(text: str):
    """对序列化结果做最后一道词根扫描,返回 (清洗后文本, 替换数)"""
    count = 0

    def repl(m):
        nonlocal count
        tok = m.group(0)
        if _contains_sensitive(tok):
            count += 1
            return _ph('masked', tok)
        return tok

    return _TOKEN_RE.sub(repl, text), count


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


def sanitize_url(value: str, host_map: dict = None) -> str:
    """保留 协议+路径结构;host 换代称,最后一段路径与查询值脱敏"""
    value = value.strip()
    try:
        parts = urlsplit(value)
    except ValueError:
        return _ph('text', value)
    looks_like_url = bool(parts.scheme or parts.netloc) or value.startswith('/')
    if not looks_like_url:
        return _ph('text', value)
    segs = parts.path.split('/')
    for i in range(len(segs) - 1, -1, -1):
        if segs[i]:
            segs[i] = '⟨seg⟩'
            break
    query = '&'.join(f'{k}=⟨qp⟩' for k, _ in parse_qsl(parts.query, keep_blank_values=True))
    netloc = parts.netloc.rsplit('@', 1)[-1]    # 去掉 userinfo(凭据形内容)
    if netloc and host_map is not None:
        netloc = _alias_host(netloc, host_map)  # 域名本身常带行业词根(jav/dmm/juicyads)
    return urlunsplit((parts.scheme, netloc, '/'.join(segs), query, ''))


SRCSET_DESCRIPTOR_RE = re.compile(r'^\d*\.?\d+[xwh]$', re.IGNORECASE)


def sanitize_srcset(value: str, host_map: dict = None) -> str:
    """srcset 含多个逗号分隔的 URL+描述符,逐项脱敏;非描述符的杂项 token 也占位化"""
    entries = []
    for entry in value.split(','):
        bits = entry.strip().split()
        if not bits:
            continue
        desc = [t if SRCSET_DESCRIPTOR_RE.match(t) else _ph('text', t) for t in bits[1:]]
        entries.append(' '.join([sanitize_url(bits[0], host_map)] + desc))
    return ', '.join(entries)


def _sanitize_attr(tag: str, name: str, value: str, host_map: dict = None) -> str:
    if not value:
        return value
    if tag == 'meta' and name == 'name':
        # meta 的 name 是广告校验名(如 juicyads-site-verification),对解析无用且带词根
        return _ph('text', value)
    if name in STRUCTURAL_ATTRS:
        # 结构值保留,但仍要过词根检查(class="ero-banner" 这类)
        return _ph('text', value) if _contains_sensitive(value) else value
    if name in URL_ATTRS:
        return sanitize_srcset(value, host_map) if name == 'srcset' else sanitize_url(value, host_map)
    if name.startswith('data-') and name.endswith(URL_DATA_SUFFIXES):
        return sanitize_url(value, host_map)
    return _ph('text', value)


def sanitize_tree(root, labels, host_map=None):
    """就地脱敏 lxml 树:节点全保留,只动文本,删注释/处理指令"""
    # 先物化列表再删,避免迭代中修改结构
    for node in list(root.iter()):
        if not isinstance(node.tag, str):          # 注释/PI 的 tag 不是字符串
            parent = node.getparent()
            if parent is not None:
                if node.tail:                      # 删除注释前把 tail 并入相邻文本,避免丢文本节点
                    prev = node.getprevious()
                    if prev is not None:
                        prev.tail = (prev.tail or '') + node.tail
                    else:
                        parent.text = (parent.text or '') + node.tail
                parent.remove(node)
    for el in root.iter():
        if not isinstance(el.tag, str):
            continue
        code_kind = {'script': 'js', 'style': 'css'}.get(el.tag)
        el.text = _sanitize_text(el.text, labels, code_kind)
        el.tail = _sanitize_text(el.tail, labels)
        for name in list(el.attrib):
            el.attrib[name] = _sanitize_attr(el.tag, name, el.attrib[name], host_map)


def sanitize_html(html: str, labels, source: str, host_map: dict = None) -> str:
    """解析→脱敏→美化,返回带溯源头的完整骨架 HTML 文本;host_map 会被就地填充"""
    if host_map is None:
        host_map = {}
    parser = etree.HTMLParser(encoding='utf-8')
    root = etree.fromstring(html.encode('utf-8'), parser=parser)
    sanitize_tree(root, labels, host_map)
    body = etree.tostring(root, encoding='unicode', pretty_print=True, method='html')
    # libxml2 会对 href/src 等 URL 属性做百分号编码,把占位符尖括号编码成 %E2%9F%A8/%E2%9F%A9,还原之
    body = re.sub(r'%E2%9F%A8', '⟨', body)
    body = re.sub(r'%E2%9F%A9', '⟩', body)
    body, scrubbed = _scrub_output(body)           # 兜底:任何位置的敏感词根最后再扫一遍
    if scrubbed:
        print(f'[WARN] 兜底脱敏替换了 {scrubbed} 处残留敏感词根', file=sys.stderr)
    # 溯源头本身也不能带原始域名/番号路径
    if re.match(r'^https?://', source, re.IGNORECASE):
        provenance = sanitize_url(source, host_map)
    else:
        provenance = _mask_local_name(source)
    stamp = datetime.now().isoformat(timespec='seconds')
    return f'<!-- sanitized: {provenance} | {stamp} | rules v2 -->\n{body}'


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
    if hasattr(sys.stdout, 'reconfigure'):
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
            host_map = {}
            skeleton = sanitize_html(html, labels, provenance, host_map)
            out = Path(args.output) if args.output else default_output(source, host_map)
            if not args.output:
                n = 1
                while out.exists():       # 同秒的同名输入(如不同目录同文件名)避免互相覆盖
                    n += 1
                    out = out.with_name(f'{out.stem}_{n}{out.suffix}')
            out.parent.mkdir(parents=True, exist_ok=True)
            out.write_text(skeleton, encoding='utf-8')
            if host_map:                  # 真实域名只写进伴随 map 文件,供本地对照
                map_path = out.with_suffix('.map.txt')
                lines = [f'原始输入: {provenance}', 'host 映射(编号=首次出现顺序):']
                lines += [f'  ⟨{alias}⟩ = {host}' for host, alias in host_map.items()]
                map_path.write_text('\n'.join(lines) + '\n', encoding='utf-8')
        except Exception as e:
            print(f'[FAIL] {source}: {classify_error(e)}', file=sys.stderr)
            failed += 1
            continue
        print(f'[OK] {source} -> {out} '
              f'(骨架 {len(skeleton) // 1024} KB, 原文 {len(html) // 1024} KB)')
        if host_map:
            print(f'      host 映射 -> {out.with_suffix(".map.txt")}')
        if args.xpath:
            print('xpath 测试:')
            evaluate_xpaths(skeleton, args.xpath)
    sys.exit(1 if failed == len(args.inputs) else 0)


if __name__ == '__main__':
    main()
