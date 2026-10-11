"""人工核对 missav 爬虫解析准确性的工具（输出真实元数据，仅供本地终端查看）。

用法:
    uv run python tools/verify_missav.py IPX-177 [SSIS-698 ...]
    uv run python tools/verify_missav.py --proxy http://127.0.0.1:7897 IPX-177
    uv run python tools/verify_missav.py --direct IPX-177

对每个番号打印全部解析出的字段（字段名 = 解析值），并给出详情页URL，
在浏览器打开该URL逐字段对照，即可人工判断解析是否正确。

注意:
- 目标域名被墙：默认走本机 Clash 代理(127.0.0.1:7897)，与 sanitize_page.py
  的默认值一致；--direct 强制直连（仅代理透明接管环境可用）
- 代理通过 AVRADAR_NETWORK__PROXY_SERVER 环境变量注入，覆盖当前加载配置中
  为 null 的 network.proxy_server，无需改动任何配置文件
- 输出包含真实标题/女优名等敏感内容，仅供本人在终端核对，
  严禁把输出粘贴回LLM会话或提交到仓库（内容过滤纪律）
"""
import argparse
import os
import sys

sys.path.insert(0, os.path.abspath(os.path.join(os.path.dirname(__file__), '..')))

from avradar.datatype import MovieInfo
from avradar.web.exceptions import CrawlerError
from avradar.web import missav

DEFAULT_PROXY = 'http://127.0.0.1:7897'


def main():
    ap = argparse.ArgumentParser(
        description='人工核对 missav 爬虫解析准确性',
        epilog='输出含真实元数据，仅供本地终端核对，勿粘贴回LLM会话。')
    ap.add_argument('avids', nargs='+', metavar='番号')
    ap.add_argument('--proxy', default=DEFAULT_PROXY,
                    help=f'代理地址，默认 {DEFAULT_PROXY}')
    ap.add_argument('--direct', action='store_true', help='不走代理（直连）')
    args = ap.parse_args()

    if not args.direct:
        # 须在首次Cfg()调用前设置；fetch_page运行时才读取，import阶段设置即可
        os.environ['AVRADAR_NETWORK__PROXY_SERVER'] = args.proxy

    for avid in args.avids:
        print(f'===== {avid} =====')
        info = MovieInfo(avid)
        try:
            missav.parse_data(info)
        except CrawlerError as e:
            print(f'  [爬取失败] {e}')
            continue
        except Exception as e:
            print(f'  [网络异常] {type(e).__name__}: {str(e)[:120]}')
            print('  提示: 目标域名被墙，需走代理。确认 Clash 在运行，'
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
