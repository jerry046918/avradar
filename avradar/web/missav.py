"""从missav抓取数据（简体中文元数据源）"""
import re
import logging

from curl_cffi import requests as cffi_requests


from avradar.web.base import read_proxy, resp2html
from avradar.web.exceptions import MovieNotFoundError, SiteBlocked, WebsiteError
from avradar.config import Cfg
from avradar.datatype import MovieInfo

logger = logging.getLogger(__name__)
base_url = 'https://missav.ws'

# 整站位于Cloudflare managed challenge之后，cloudscraper无法通过（实测2026-10）；
# curl_cffi的Chrome TLS指纹模拟可直接通过。域名被墙，必须走配置中的代理。
# 会话复用可保持CF下发的cookie，减少重复触发挑战的概率
session = cffi_requests.Session(impersonate='chrome')


def fetch_page(url: str, avid: str):
    """抓取指定页面并处理状态码/挑战页，返回Response"""
    r = session.get(url, proxies=read_proxy(),
                    timeout=Cfg().network.timeout.total_seconds())
    if r.status_code == 404:
        raise MovieNotFoundError(__name__, avid)
    # 用content(bytes)判断，避免提前访问text后无法再设置encoding（resp2html需要）
    if b'Just a moment' in r.content:
        # 代理出口信誉变化等情况下，Cloudflare可能重新弹出挑战页
        raise SiteBlocked(f'{__name__}: 无法通过CloudFlare检测: {url}')
    if r.status_code != 200:
        raise WebsiteError(f'{__name__}: 意外的状态码: {r.status_code}')
    return r


def _clean(items):
    """去首尾空白并按原顺序去重"""
    seen = set()
    result = []
    for i in items:
        i = i.strip()
        if i and i not in seen:
            seen.add(i)
            result.append(i)
    return result


def _first(items):
    """取清洗后列表的首个元素，空列表返回None"""
    items = _clean(items)
    return items[0] if items else None


def parse_data(movie: MovieInfo):
    """解析指定番号的影片数据（页面内容为简体中文翻译元数据）"""
    avid = movie.dvdid
    url = f'{base_url}/dm247/cn/{avid}'
    r = fetch_page(url, avid)
    html = resp2html(r)

    movie.url = url
    titles = html.xpath('//h1/text()')
    if not titles:
        raise MovieNotFoundError(__name__, avid)
    title = titles[0].strip()
    # 部分标题自带番号前缀，去掉以免与NFO中的num字段重复
    if avid in title:
        title = title.replace(avid, '').strip(' -_|－')
    movie.title = title or None
    movie.plot = _first(html.xpath('//meta[@property="og:description"]/@content'))
    movie.cover = _first(html.xpath('//meta[@property="og:image"]/@content'))

    # 信息面板每行为 div.text-secondary > span{标签:} + 值元素。页面顶部的导航
    # 下拉区也含女优/标签链接，因此以行class + 链接class双重限定范围；用链接
    # 的路径段(/cn/genres/等)而非中文标签文本定位字段，对文案变化更稳健
    row = '//div[contains(@class,"text-secondary")]'
    link = f'{row}//a[contains(@class,"font-medium")]'

    publish_dates = html.xpath(f'{row}//time/@datetime')
    if publish_dates:
        # datetime为ISO 8601格式（含时区），截取日期部分
        movie.publish_date = publish_dates[0].strip()[:10]
    durations = html.xpath(f'{row}[span[contains(normalize-space(.), "时长") '
                           f'or contains(normalize-space(.), "片长") '
                           f'or contains(normalize-space(.), "時長")]]'
                           '/span[contains(@class,"font-medium")]/text()')
    if not durations:
        # 面板无时长行时，回退到og:video:duration（单位：秒）
        secs = _first(html.xpath('//meta[@property="og:video:duration"]/@content'))
        if secs and re.fullmatch(r'\d+', secs):
            durations = [f'{int(secs) // 60} 分钟']
    if durations:
        m = re.search(r'\d+', durations[0])
        if m:
            movie.duration = m.group(0)    # 单位：分钟（字符串），与其他爬虫一致

    # 女优优先取页面下方的卡片列表（多人时更完整），回退到面板行
    movie.actress = (_clean(html.xpath('//h3//a[contains(@href,"/cn/actresses/")]/text()'))
                     or _clean(html.xpath(f'{link}[contains(@href,"/cn/actresses/")]/text()'))
                     or None)
    movie.genre = _clean(html.xpath(f'{link}[contains(@href,"/cn/genres/")]/text()')) or None
    movie.serial = _first(html.xpath(f'{link}[contains(@href,"/cn/series/")]/text()'))
    movie.director = _first(html.xpath(f'{link}[contains(@href,"/cn/directors/")]/text()'))
    # 站点将厂商行标注为"发行商"，按多数站点的惯例映射到producer（制作商）
    movie.producer = _first(html.xpath(f'{link}[contains(@href,"/cn/makers/")]/text()'))


if __name__ == "__main__":
    import pretty_errors
    pretty_errors.configure(display_link=True)
    logger.root.handlers[1].level = logging.DEBUG

    movie = MovieInfo('IPX-177')
    try:
        parse_data(movie)
        print(movie)
    except (MovieNotFoundError, SiteBlocked, WebsiteError) as e:
        logger.error(e, exc_info=1)
