"""多线程并发抓取各站点数据"""
import sys
import threading
import logging
from typing import List

import requests
from tqdm import tqdm

from avradar.config import Cfg, CrawlerID
from avradar.datatype import Movie, MovieInfo
from avradar.web.exceptions import (MovieNotFoundError, MovieDuplicateError,
                                    SiteBlocked, SitePermissionError, CredentialError)

logger = logging.getLogger('main')  # 沿用重构前的日志通道名，保持日志输出不变


def parallel_crawler(movie: Movie, tqdm_bar=None, crawler_hook=None):
    """使用多线程抓取不同网站的数据

    crawler_hook(cname, status, detail) 接收单个爬虫的生命周期事件：
    启动时 ('running', '')，结束时为终态 ok | skipped(站点无此影片) | failed，
    失败时 detail 保留原因。hook 为 None（CLI 直接调用等场景）时行为与原先一致。
    """
    def wrapper(parser, info: MovieInfo, retry, cname):
        """对抓取器函数进行包装，便于更新提示信息和自动重试"""
        crawler_name = threading.current_thread().name
        movie_id = info.dvdid or info.cid or '未知'
        status, detail = 'failed', ''
        if crawler_hook:
            crawler_hook(cname, 'running', '')
        try:
            for cnt in range(retry):
                try:
                    parser(info)
                    logger.debug(f"{crawler_name}: 抓取成功: '{movie_id}': '{info.url}'")
                    setattr(info, 'success', True)
                    if isinstance(tqdm_bar, tqdm):
                        tqdm_bar.set_description(f'{crawler_name}: 抓取完成')
                    status, detail = 'ok', ''
                    break
                except MovieNotFoundError:
                    logger.debug(f'{crawler_name}: 未找到影片 {movie_id}')
                    status, detail = 'skipped', ''
                    break
                except MovieDuplicateError as e:
                    logger.warning(f'{crawler_name}: 影片重复 {movie_id}: {e}')
                    status, detail = 'failed', str(e)
                    break
                except (SiteBlocked, SitePermissionError, CredentialError) as e:
                    logger.error(f'{crawler_name}: 站点访问受限 {movie_id}: {e}')
                    status, detail = 'failed', str(e)
                    break
                except IndexError as e:
                    # IndexError 通常是网页结构变化或字段缺失导致，打印完整堆栈
                    import traceback
                    logger.error(f'{crawler_name}: 解析 {movie_id} 时网页结构异常 (IndexError): {e}')
                    logger.error(f'{crawler_name}: IndexError 完整堆栈:\n{traceback.format_exc()}')
                    status, detail = 'failed', f'网页结构异常: {e}'
                    break
                except requests.exceptions.RequestException as e:
                    logger.debug(f'{crawler_name}: 网络错误，正在重试 ({cnt+1}/{retry}): \n{repr(e)}')
                    if isinstance(tqdm_bar, tqdm):
                        tqdm_bar.set_description(f'{crawler_name}: 网络错误，正在重试')
                    detail = f'网络错误重试耗尽: {type(e).__name__}'
                except Exception as e:
                    # 通用异常不立即终止：继续消耗剩余重试预算（保持既有行为），后续成功会覆盖为 ok
                    import traceback
                    logger.warning(f'{crawler_name}: 抓取 {movie_id} 时发生错误: {type(e).__name__}: {e}')
                    logger.debug(f'{crawler_name}: 错误堆栈:\n{traceback.format_exc()}')
                    status, detail = 'failed', f'{type(e).__name__}: {e}'
        finally:
            if crawler_hook:
                crawler_hook(cname, status, detail)

    # 根据影片的数据源获取对应的抓取器
    crawler_mods: List[CrawlerID] = Cfg().crawler.selection[movie.data_src]

    # 兼容 CrawlerID 枚举成员与纯字符串（测试桩配置）两种形态
    all_info = {getattr(i, 'value', i): MovieInfo(movie) for i in crawler_mods}
    # 番号为cid但同时也有有效的dvdid时，也尝试使用普通模式进行抓取
    if movie.data_src == 'cid' and movie.dvdid:
        crawler_mods = crawler_mods + Cfg().crawler.selection.normal
        for i in all_info.values():
            i.dvdid = None
        for i in Cfg().crawler.selection.normal:
            all_info[getattr(i, 'value', i)] = MovieInfo(movie.dvdid)
    thread_pool = []
    for mod_partial, info in all_info.items():
        mod = f"avradar.web.{mod_partial}"
        # 优先使用爬虫的清洗入口（genre归一化/封面有效性校验），无则回退 parse_data
        parser = getattr(sys.modules[mod], 'parse_clean_data', None) or getattr(sys.modules[mod], 'parse_data')
        # 将all_info中的info实例传递给parser，parser抓取完成后，info实例的值已经完成更新
        # cname 使用爬虫短名（而非 avradar.web.* 线程名），供 crawler_hook 事件标识爬虫
        th = threading.Thread(target=wrapper, name=mod, args=(parser, info, Cfg().network.retry, mod_partial))
        th.start()
        thread_pool.append(th)
    # 等待所有线程结束
    # 单个爬虫的parse_data通常包含多个网络请求且每个请求都会重试，若仅按retry*timeout计算总等待
    # 时间，会过早丢弃尚在重试的爬虫（尤其在网络不稳定时），导致本可成功的数据源被放弃
    timeout = Cfg().network.retry * (Cfg().network.timeout.total_seconds() * 4 + 10)
    for th in thread_pool:
        th: threading.Thread
        th.join(timeout=timeout)
    # 根据抓取结果更新影片类型判定
    if movie.data_src == 'cid' and movie.dvdid:
        titles = [all_info[i].title for i in Cfg().crawler.selection[movie.data_src]]
        if any(titles):
            movie.dvdid = None
            all_info = {k: v for k, v in all_info.items() if k in Cfg().crawler.selection['cid']}
        else:
            logger.debug(f'自动更正影片数据源类型: {movie.dvdid} ({movie.cid}): normal')
            movie.data_src = 'normal'
            movie.cid = None
            all_info = {k: v for k, v in all_info.items() if k not in Cfg().crawler.selection['cid']}
    # 删除抓取失败的站点对应的数据
    all_info = {k:v for k,v in all_info.items() if hasattr(v, 'success')}
    for info in all_info.values():
        del info.success
    return all_info
