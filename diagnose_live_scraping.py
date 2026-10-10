"""Live scrape diagnosis: use the project's own crawler code to live-test each site with the specified IDs.

Usage:
    uv run python diagnose_live_scraping.py            # via system proxy (Clash)
    uv run python diagnose_live_scraping.py --direct   # direct connection (NO_PROXY=*)
    uv run python diagnose_live_scraping.py --direct ID1 ID2
"""
import concurrent.futures
import io
import os
import re
import sys
import time

if '--direct' in sys.argv:
    os.environ['NO_PROXY'] = '*'
    os.environ['no_proxy'] = '*'

# Use a clean test config (empty proxy_free, retry=1) to avoid dead mirror domains polluting results
os.environ['AVRADAR_CONFIG'] = os.path.join(
    os.path.dirname(os.path.abspath(__file__)), 'diagnose_config.yml')

if sys.stdout.encoding and sys.stdout.encoding.lower() not in ('utf-8', 'utf8'):
    sys.stdout = io.TextIOWrapper(sys.stdout.buffer, encoding='utf-8', errors='replace')

from avradar.datatype import MovieInfo

CRAWLERS = ['jav321', 'airav', 'javbus', 'avwiki', 'mgstage', 'prestige',
            'javdb', 'javlib', 'fanza']
DEFAULT_IDS = ['SNOS-377', 'MIDA-746']

if '--only' in sys.argv:                      # --only a,b,c 只跑指定爬虫
    only = sys.argv[sys.argv.index('--only') + 1].split(',')
    CRAWLERS = [c for c in CRAWLERS if c in only]
    sys.argv.remove('--only')
    sys.argv.remove(','.join(only))            # 避免 --only 的值被当成番号


# 异常消息会内嵌真实站点 URL / host（base.py 的 SiteBlocked、requests 连接错误等），
# 打码后再输出，避免诊断输出积累真实域名触发内容过滤
_SENSITIVE_URL_RE = re.compile(r'https?://\S+|[a-zA-Z0-9][a-zA-Z0-9-]*(?:\.[a-zA-Z0-9-]+)+')


def import_crawler(name):
    mod_name = 'avradar.web.' + name
    __import__(mod_name)
    return sys.modules[mod_name]


def run_one(args):
    name, avid = args
    t0 = time.time()
    try:
        mod = import_crawler(name)
        parse = getattr(mod, 'parse_clean_data', None) or mod.parse_data
        movie = MovieInfo(avid)
        parse(movie)
        filled = [k for k, v in {
            'title': movie.title, 'cover': movie.cover, 'actress': movie.actress,
            'genre': movie.genre, 'date': movie.publish_date, 'duration': movie.duration,
        }.items() if v]
        n_actress = len(movie.actress) if movie.actress else 0
        n_genre = len(movie.genre) if movie.genre else 0
        verdict = 'OK[' + ','.join(filled) + ']'
        detail = f'actress={n_actress} genre={n_genre}'
    except Exception as e:
        verdict = type(e).__name__
        detail = _SENSITIVE_URL_RE.sub('<url>', str(e)).replace('\n', ' ')[:70]
    return name, avid, verdict, detail, round(time.time() - t0, 1)


ids = [a for a in sys.argv[1:] if not a.startswith('--')] or DEFAULT_IDS
mode = 'direct connection' if '--direct' in sys.argv else 'via proxy'
print(f'== Live scrape diagnosis ({mode}) IDs: {ids} ==')
tasks = [(c, i) for c in CRAWLERS for i in ids]
with concurrent.futures.ThreadPoolExecutor(max_workers=6) as ex:
    results = list(ex.map(run_one, tasks))

print(f"{'Crawler':<10}{'ID':<11}{'Result':<34}Detail  Time")
print('-' * 100)
for name, avid, verdict, detail, dt in results:
    print(f'{name:<10}{avid:<11}{verdict:<34}{detail}  {dt}s')
