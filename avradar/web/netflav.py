"""从netflav抓取数据（两跳：搜索页按番号锚定 → 详情页内嵌JSON）"""
import json
import logging
import re

import requests


from avradar.web.base import Request
from avradar.web.exceptions import MovieNotFoundError
from avradar.datatype import MovieInfo

logger = logging.getLogger(__name__)
base_url = 'https://netflav.com'

# 该站对普通requests无CloudFlare挑战（实测2026-10），无需scraper/curl_cffi；
# 域名未被墙，代理可选。边缘节点偶发SSL掐断（约1/6概率），fetch内重试一次
request = Request()


def _norm_id(s: str) -> str:
    """番号归一化：取「字母标签+尾号」，与jav321的锚定校验同语义"""
    m = re.search(r'([A-Za-z]+)[-_]?0*(\d+)', s or '')
    if m:
        return f'{m.group(1).upper()}{int(m.group(2))}'
    return re.sub(r'[^A-Za-z0-9]', '', s or '').upper()


def _get(url: str):
    """GET页面，瞬时SSL/连接故障重试一次"""
    last_exc = None
    for _ in range(2):
        try:
            return request.get(url)
        except (requests.exceptions.SSLError,
                requests.exceptions.ConnectionError) as e:
            last_exc = e
            logger.debug(f'netflav请求瞬时失败，重试: {url}')
    raise last_exc


def _next_data(html_text: str) -> dict:
    """提取Next.js页面内嵌的__NEXT_DATA__ JSON"""
    m = re.search(r'<script id="__NEXT_DATA__"[^>]*>(.*?)</script>', html_text, re.S)
    if not m:
        # 页面为客户端渲染的壳，无内嵌JSON说明结构已变化
        raise MovieNotFoundError(__name__, 'page structure changed')
    return json.loads(m.group(1))


def _strip_lang_variants(items, prefer_east_asian=False) -> list:
    """netflav的列表字段混有多语言变体：'jp:名'/'zh:名'/'en:NAME'等语言前缀项
    与裸名并存。去掉前缀项并按原顺序去重；prefer_east_asian时优先保留东亚
    文字名（同一女优的汉字名与罗马字名会同时以裸名出现，全保留会让同一人
    变成两个条目，污染actress与命名模板）"""
    names, seen = [], set()
    for i in items or []:
        if not isinstance(i, str):
            continue
        i = i.strip()
        if not i or re.match(r'^[a-z]{2}:', i) or i in seen:
            continue
        seen.add(i)
        names.append(i)
    if prefer_east_asian:
        east_asian = [n for n in names if re.search(r'[一-鿿぀-ヿ가-힣]', n)]
        if east_asian:
            names = east_asian
    return names


def parse_data(movie: MovieInfo):
    """解析指定番号的影片数据"""
    avid = movie.dvdid
    # 第一跳：搜索页。结果在__NEXT_DATA__的search.docs中，每条自带code(番号)
    # 与videoId(详情页令牌)，按归一化番号精确锚定，防止模糊搜索错配
    resp = _get(f'{base_url}/search?type=title&keyword={avid}')
    resp.encoding = 'utf-8'
    search = _next_data(resp.text).get('props', {}).get('initialState', {}).get('search', {})
    docs = search.get('docs') or []
    target = next((d for d in docs if _norm_id(d.get('code', '')) == _norm_id(avid)), None)
    if target is None:
        raise MovieNotFoundError(__name__, avid)

    # 第二跳：详情页。元数据在initialState.video.data中
    movie.url = f"{base_url}/video?id={target.get('videoId', '')}"
    resp = _get(movie.url)
    resp.encoding = 'utf-8'
    v = _next_data(resp.text).get('props', {}).get('initialState', {}).get('video', {}).get('data') or {}
    code = v.get('code') or ''
    if not v or _norm_id(code) != _norm_id(avid):
        raise MovieNotFoundError(__name__, avid)

    # 标题：优先中文翻译，原题(通常为日文)存入ori_title；标题带番号前缀，剥离之
    title = (v.get('title_zh') or '').strip() or (v.get('title') or '').strip()
    if code and code in title:
        title = title.replace(code, '').strip(' -_|－')
    movie.title = title or None
    ori_title = (v.get('title') or '').strip()
    if ori_title and ori_title != movie.title:
        movie.ori_title = ori_title
    movie.plot = (v.get('description') or '').strip() or None
    movie.cover = (v.get('preview_hp') or '').strip() or (v.get('preview') or '').strip() or None

    movie.actress = _strip_lang_variants(v.get('actors'), prefer_east_asian=True) or None
    movie.genre = _strip_lang_variants(v.get('tags')) or None
    # videoDate为ISO 8601时间戳，截取日期部分
    date_str = v.get('videoDate') or ''
    if re.match(r'\d{4}-\d{2}-\d{2}', date_str):
        movie.publish_date = date_str[:10]
    # duration形如"N分钟"，取分钟数（字符串），与其他爬虫一致
    m = re.search(r'\d+', v.get('duration') or '')
    if m:
        movie.duration = m.group(0)
    movie.producer = (v.get('producer') or '').strip() or None
    movie.serial = (v.get('series') or '').strip() or None
    movie.director = (v.get('director') or '').strip() or None
    movie.publisher = (v.get('studio') or '').strip() or None
    movie.preview_pics = _strip_lang_variants(v.get('previewImages')) or None
    # category为中文类别串，含"无码/無碼"判定为无码
    category = v.get('category') or ''
    if category:
        movie.uncensored = '无码' in category or '無碼' in category


if __name__ == "__main__":
    import pretty_errors
    pretty_errors.configure(display_link=True)
    logger.root.handlers[1].level = logging.DEBUG

    movie = MovieInfo('SNOS-371')
    try:
        parse_data(movie)
        print(movie)
    except MovieNotFoundError as e:
        logger.error(e, exc_info=1)
