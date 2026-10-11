"""人工核对 missav 爬虫解析准确性的工具（输出真实元数据，仅供本地终端查看）。

用法:
    uv run python tools/verify_missav.py IPX-177 [SSIS-698 ...]

对每个番号打印全部解析出的字段（字段名 = 解析值），并给出详情页URL，
在浏览器打开该URL逐字段对照，即可人工判断解析是否正确。

注意:
- 输出包含真实标题/女优名等敏感内容，仅供本人在终端核对，
  严禁把输出粘贴回LLM会话或提交到仓库（内容过滤纪律）。
- 使用当前环境的默认配置（含代理设置）。
"""
import os
import sys

sys.path.insert(0, os.path.abspath(os.path.join(os.path.dirname(__file__), '..')))

from avradar.datatype import MovieInfo
from avradar.web.exceptions import CrawlerError
from avradar.web import missav


def main(avids):
    for avid in avids:
        print(f'===== {avid} =====')
        info = MovieInfo(avid)
        try:
            missav.parse_data(info)
        except CrawlerError as e:
            print(f'  [爬取失败] {e}')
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
    if len(sys.argv) < 2:
        sys.exit(__doc__)
    main(sys.argv[1:])
