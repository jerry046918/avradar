"""全站点可达性扫描：所有爬虫模块的站点，走代理 + 直连"""
import concurrent.futures
import warnings
warnings.filterwarnings('ignore')
import requests, urllib3
urllib3.disable_warnings()

headers = {'User-Agent': 'Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/115.0.0.0 Safari/537.36'}
PROXY = {'http': 'http://127.0.0.1:7897', 'https': 'http://127.0.0.1:7897'}
NOPROXY = {'http': None, 'https': None}

# (类型, 爬虫名, 测试URL)
SITES = [
    ('normal', 'jav321',   'https://www.jav321.com/'),
    ('normal', 'airav',    'https://www.airav.wiki/'),
    ('normal', 'javbus',   'https://www.javbus.com/'),
    ('normal', 'javdb',    'https://javdb.com/'),
    ('normal', 'javlib',   'https://www.javlibrary.com/cn/'),
    ('normal', 'avsox',    'https://avsox.website/'),
    ('normal', 'mgstage',  'https://www.mgstage.com/'),
    ('normal', 'prestige', 'https://www.prestige-av.com/'),
    ('normal', 'avwiki',   'https://av-wiki.net/'),
    ('fc2',    'fc2',      'https://adult.contents.fc2.com/'),
    ('fc2',    'fc2ppvdb', 'https://fc2ppvdb.com/'),
    ('fc2',    'javmenu',  'https://mrzyx.xyz/'),
    ('fc2',    'njav',     'https://njav.tv/ja'),
    ('cid',    'fanza',    'https://www.dmm.co.jp/'),
    ('getchu', 'dl_getchu','https://dl.getchu.com/'),
    ('gyutto', 'gyutto',   'http://gyutto.com/'),
    ('iv',     'arzon',    'https://www.arzon.jp/'),
]

def test(args):
    typ, name, url, use_proxy = args
    tag = '代理' if use_proxy else '直连'
    try:
        r = requests.get(url, headers=headers, proxies=PROXY if use_proxy else NOPROXY, timeout=12, verify=False)
        cf = 'CF挑战' if b'>Just a moment...<' in r.content else ''
        verdict = f'{r.status_code} {len(r.content)}B {cf}'.strip()
    except Exception as e:
        msg = str(e)
        if 'SSLEOFError' in msg or 'UNEXPECTED_EOF' in msg: verdict = 'SSL掐断'
        elif 'ConnectionResetError' in msg or 'Connection aborted' in msg: verdict = '被重置'
        elif 'ProxyError' in msg: verdict = '代理不可用'
        elif 'Read timed out' in msg: verdict = '读超时'
        elif 'ConnectTimeout' in msg or 'timed out' in msg: verdict = '连接超时'
        elif 'getaddrinfo' in msg: verdict = 'DNS失败'
        else: verdict = type(e).__name__
    return typ, name, tag, verdict

tasks = [(t, n, u, p) for t, n, u in SITES for p in (True, False)]
with concurrent.futures.ThreadPoolExecutor(max_workers=10) as ex:
    results = list(ex.map(test, tasks))

print(f"{'类型':<7} {'爬虫':<9} {'路径':<4} 结果")
print('-' * 55)
cur = None
for typ, name, tag, verdict in results:
    if (typ, name) != cur:
        print()
        cur = (typ, name)
    print(f"{typ:<7} {name:<9} {tag:<4} {verdict}")
