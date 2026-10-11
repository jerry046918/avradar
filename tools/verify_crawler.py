"""人工核对任意爬虫解析准确性的工具（输出真实元数据，仅供本地终端查看）。

用法:
    uv run python tools/verify_crawler.py <爬虫名> <番号> [更多番号...]
    例: uv run python tools/verify_crawler.py netflav SNOS-371 IPX-177
        uv run python tools/verify_crawler.py missav IPX-177

对每个番号打印全部解析出的字段（字段名 = 解析值），并给出详情页URL，
在浏览器打开该URL逐字段对照，即可人工判断解析是否正确。

注意:
- 部分目标域名被墙：默认注入本机 Clash 代理(127.0.0.1:7897)，
  会覆盖当前配置中为 null 的 network.proxy_server；--direct 强制直连
- 输出包含真实标题/女优名等敏感内容，仅供本人在终端核对，
  严禁把输出粘贴回LLM会话或提交到仓库（内容过滤纪律）
"""
import argparse
import importlib
import os
import sys

sys.path.insert(0, os.path.abspath(os.path.join(os.path.dirname(__file__), '..')))

from avradar.datatype import MovieInfo
from avradar.web.exceptions import CrawlerError

DEFAULT_PROXY = 'http://127.0.0.1:7897'


def main():
    ap = argparse.ArgumentParser(
        description='人工核对爬虫解析准确性',
        epilog='输出含真实元数据，仅供本地终端核对，勿粘贴回LLM会话。')
    ap.add_argument('crawler', metavar='爬虫名', help='如 missav / netflav / jav321')
    ap.add_argument('avids', nargs='+', metavar='番号')
    ap.add_argument('--proxy', default=DEFAULT_PROXY,
                    help=f'代理地址，默认 {DEFAULT_PROXY}')
    ap.add_argument('--direct', action='store_true', help='不走代理（直连）')
    args = ap.parse_args()

    if not args.direct:
        # 须在首次Cfg()调用前设置；fetch运行时才读取，import阶段设置即可
        os.environ['AVRADAR_NETWORK__PROXY_SERVER'] = args.proxy

    mod = importlib.import_module('avradar.web.' + args.crawler)
    parse = getattr(mod, 'parse_clean_data', None) or mod.parse_data

    for avid in args.avids:
        print(f'===== {args.crawler} / {avid} =====')
        info = MovieInfo(avid)
        try:
            parse(info)
        except CrawlerError as e:
            print(f'  [爬取失败] {e}')
            continue
        except Exception as e:
            print(f'  [网络异常] {type(e).__name__}: {str(e)[:120]}')
            print('  提示: 目标域名可能被墙需走代理。确认 Clash 在运行，'
                  '或用 --proxy 指定地址（默认 127.0.0.1:7897）。')
            continue
        print(f'  详情页(浏览器打开对照): {info.url}')
        for field, value in vars(info).items():
            if value in (None, '', [], {}):
                continue
            print(f'  {field:<14} = {value}')
        print()


if __name__ == '__main__':
    if hasattr(sys.stdout, 'reconfigure'):
        sys.stdout.reconfigure(errors='replace')   # Windows控制台遇特殊字符不炸
    main()
