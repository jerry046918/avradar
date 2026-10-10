import os
import re
import sys
import json
import time
import asyncio
import logging
from PIL import Image
from pydantic import ValidationError
from pydantic_extra_types.pendulum_dt import Duration
import requests
import queue
import threading
from typing import Dict, List

sys.stdout.reconfigure(encoding='utf-8')

import colorama
import pretty_errors
from colorama import Fore, Style
from tqdm import tqdm


pretty_errors.configure(display_link=True)


from avradar.print import TqdmOut
from avradar.cropper import Cropper, get_cropper


# 将StreamHandler的stream修改为TqdmOut，以与Tqdm协同工作
root_logger = logging.getLogger()
for handler in root_logger.handlers:
    if type(handler) == logging.StreamHandler:
        handler.stream = TqdmOut

logger = logging.getLogger('main')


from avradar.utils.misc import resource_path
from avradar.nfo import write_nfo
from avradar.scanner import scan_movies
from avradar.core.naming import replace_illegal_chars, truncate_name, get_remaining_path_len
from avradar.utils.fs import get_fmt_size
from avradar.func import *
from avradar.utils.images import valid_pic, get_pic_size, add_label_to_poster, LabelPostion
from avradar.utils.strings import remove_trail_actor_in_title, split_by_punc
from avradar.datatype import Movie, MovieInfo
from avradar.web.base import download
from avradar.web.exceptions import *
from avradar.web.translate import translate_movie_info

from avradar.config import Cfg, CrawlerID
from avradar.prompt import prompt

actressAliasMap = {}
_alias_lock = threading.Lock()
_alias_map_loaded = False


def ensure_alias_map_loaded():
    """加载女优别名表（幂等、线程安全）。

    CLI/WebUI/定时三条管线都会经过 _scrape_movies 的公共入口调用本函数，
    确保 normalize_actress_name 在任何入口下都生效。
    """
    global actressAliasMap, _alias_map_loaded
    if _alias_map_loaded or not Cfg().crawler.normalize_actress_name:
        return
    with _alias_lock:
        if _alias_map_loaded:
            return
        alias_file = resource_path("data/actress_alias.json")
        with open(alias_file, "r", encoding="utf-8") as file:
            actressAliasMap = json.load(file)
        _alias_map_loaded = True
        logger.debug(f'已加载女优别名表: {len(actressAliasMap)} 个条目')


def resolve_alias(name):
    """将别名解析为固定的名字"""
    for fixedName, aliases in actressAliasMap.items():
        if name in aliases:
            return fixedName
    return name  # 如果找不到别名对应的固定名字，则返回原名


def import_crawlers():
    """按配置文件的抓取器顺序将该字段转换为抓取器的函数列表"""
    unknown_mods = []
    for _, mods in Cfg().crawler.selection.items():
        valid_mods = []
        for name in mods:
            try:
                # CrawlerID 继承自 str，可以直接拼接
                import_name = 'avradar.web.' + name
                __import__(import_name)
                valid_mods.append(import_name)  # 抓取器有效: 使用完整模块路径，便于程序实际使用
            except ModuleNotFoundError:
                unknown_mods.append(str(name))       # 抓取器无效: 仅使用模块名，便于显示
            except ImportError as e:
                logger.warning(f'导入爬虫模块失败: {name}, 错误: {e}')
    if unknown_mods:
        logger.warning('配置的抓取器无效: ' + ', '.join(unknown_mods))


# 爬虫是IO密集型任务，可以通过多线程提升效率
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
                except MovieNotFoundError as e:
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


def info_summary(movie: Movie, all_info: Dict[str, MovieInfo]):
    """汇总多个来源的在线数据生成最终数据"""
    final_info = MovieInfo(movie)
    ########## 部分字段配置了专门的选取逻辑，先处理这些字段 ##########
    # genre
    if 'javdb' in all_info and all_info['javdb'].genre:
        final_info.genre = all_info['javdb'].genre

    ########## 移除所有抓取器数据中，标题尾部的女优名 ##########
    if Cfg().summarizer.title.remove_trailing_actor_name:
        for name, data in all_info.items():
            data.title = remove_trail_actor_in_title(data.title, data.actress)
    ########## 然后检查所有字段，如果某个字段还是默认值，则按照优先级选取数据 ##########
    # parser直接更新了all_info中的项目，而初始all_info是按照优先级生成的，已经符合配置的优先级顺序了
    # 按照优先级取出各个爬虫获取到的信息
    attrs = [i for i in dir(final_info) if not i.startswith('_')]
    covers, big_covers = [], []
    for name, data in all_info.items():
        absorbed = []
        # 遍历所有属性，如果某一属性当前值为空而爬取的数据中含有该属性，则采用爬虫的属性
        for attr in attrs:
            incoming = getattr(data, attr)
            current = getattr(final_info, attr)
            if attr == 'cover':
                if incoming and (incoming not in covers):
                    covers.append(incoming)
                    absorbed.append(attr)
            elif attr == 'big_cover':
                if incoming and (incoming not in big_covers):
                    big_covers.append(incoming)
                    absorbed.append(attr)
            elif attr == 'uncensored':
                if (current is None) and (incoming is not None):
                    setattr(final_info, attr, incoming)
                    absorbed.append(attr)
            else:
                if (not current) and (incoming):
                    setattr(final_info, attr, incoming)
                    absorbed.append(attr)
        if absorbed:
            logger.debug(f"从'{name}'中获取了字段: " + ' '.join(absorbed))
    # 使用网站的番号作为番号
    if Cfg().crawler.respect_site_avid:
        id_weight = {}
        for name, data in all_info.items():
            if data.title:
                if movie.dvdid:
                    id_weight.setdefault(data.dvdid, []).append(name)
                else:
                    id_weight.setdefault(data.cid, []).append(name)
        # 根据权重选择最终番号
        if id_weight:
            id_weight = {k:v for k, v in sorted(id_weight.items(), key=lambda x:len(x[1]), reverse=True)}
            final_id = list(id_weight.keys())[0]
            if movie.dvdid:
                final_info.dvdid = final_id
            else:
                final_info.cid = final_id
    # javdb封面有水印，优先采用其他站点的封面
    javdb_cover = getattr(all_info.get('javdb'), 'cover', None)
    if javdb_cover is not None:
        match Cfg().crawler.use_javdb_cover:
            case UseJavDBCover.fallback:
                covers.remove(javdb_cover)
                covers.append(javdb_cover)
            case UseJavDBCover.no:
                covers.remove(javdb_cover)

    setattr(final_info, 'covers', covers)
    setattr(final_info, 'big_covers', big_covers)
    # 对cover和big_cover赋值，避免后续检查必须字段时出错
    if covers:
        final_info.cover = covers[0]
    if big_covers:
        final_info.big_cover = big_covers[0]
    ########## 部分字段放在最后进行检查 ##########
    # 特殊的 genre
    if final_info.genre is None:
        final_info.genre = []
    if movie.hard_sub:
        final_info.genre.append('内嵌字幕')
    if movie.uncensored:
        final_info.genre.append('无码流出/破解')

    # 女优别名固定
    if Cfg().crawler.normalize_actress_name and bool(final_info.actress_pics):
        final_info.actress = [resolve_alias(i) for i in final_info.actress]
        if final_info.actress_pics:
            final_info.actress_pics = {
                resolve_alias(key): value for key, value in final_info.actress_pics.items()
            }

    # 检查是否所有必需的字段都已经获得了值
    for attr in Cfg().crawler.required_keys:
        if not getattr(final_info, attr, None):
            logger.error(f"所有抓取器均未获取到字段: '{attr}'，抓取失败")
            return False
    # 必需字段均已获得了值：将最终的数据附加到movie
    movie.info = final_info
    return True

def generate_names(movie: Movie):
    """按照模板生成相关文件的文件名"""

    def legalize_path(path: str):
        """
            Windows下文件名中不能包含换行 #467
            所以这里对文件路径进行合法化
        """
        return ''.join(c for c in path if c not in {'\n'})

    info = movie.info
    # 准备用来填充命名模板的字典
    d = info.get_info_dic()

    if info.actress and len(info.actress) > Cfg().summarizer.path.max_actress_count:
        logging.debug('女优人数过多，按配置保留了其中的前n个: ' + ','.join(info.actress))
        actress = info.actress[:Cfg().summarizer.path.max_actress_count] + ['…']
    else:
        actress = info.actress
    d['actress'] = ','.join(actress) if actress else Cfg().summarizer.default.actress

    # 保存label供后面判断裁剪图片的方式使用
    setattr(info, 'label', d['label'].upper())
    # 处理字段：替换不能作为文件名的字符，移除首尾的空字符
    for k, v in d.items():
        d[k] = replace_illegal_chars(v.strip())

    # 生成nfo文件中的影片标题
    nfo_title = Cfg().summarizer.nfo.title_pattern.format(**d)
    setattr(info, 'nfo_title', nfo_title)
    
    # 使用字典填充模板，生成相关文件的路径（多分片影片要考虑CD-x部分）
    cdx = '' if len(movie.files) <= 1 else '-CD1'
    if hasattr(info, 'title_break'):
        title_break = info.title_break
    else:
        title_break = split_by_punc(d['title'])
    if hasattr(info, 'ori_title_break'):
        ori_title_break = info.ori_title_break
    else:
        ori_title_break = split_by_punc(d['rawtitle'])
    copyd = d.copy()

    def legalize_info():
        if movie.save_dir != None:
            movie.save_dir = legalize_path(movie.save_dir)
        if movie.nfo_file != None:
            movie.nfo_file = legalize_path(movie.nfo_file)
        if movie.fanart_file != None:
            movie.fanart_file = legalize_path(movie.fanart_file)
        if movie.poster_file != None:
            movie.poster_file = legalize_path(movie.poster_file)
        if d['title'] != copyd['title']:
            logger.info(f"自动截短标题为:\n{copyd['title']}")
        if d['rawtitle'] != copyd['rawtitle']:
            logger.info(f"自动截短原始标题为:\n{copyd['rawtitle']}")
        return

    copyd['num'] = copyd['num'] + movie.attr_str
    # 确保 movie.files 不为空
    if not movie.files:
        raise ValueError("影片没有关联的文件")
    longest_ext = max((os.path.splitext(i)[1] for i in movie.files), key=len)
    for end in range(len(ori_title_break), 0, -1):
        copyd['rawtitle'] = replace_illegal_chars(''.join(ori_title_break[:end]).strip())
        for sub_end in range(len(title_break), 0, -1):
            copyd['title'] = replace_illegal_chars(''.join(title_break[:sub_end]).strip())
            if Cfg().summarizer.move_files:
                save_dir = os.path.normpath(Cfg().summarizer.path.output_folder_pattern.format(**copyd)).strip()
                basename = os.path.normpath(Cfg().summarizer.path.basename_pattern.format(**copyd)).strip()
                # 截断过长的文件名/目录名
                basename = truncate_name(basename)
                # 截断路径中最后一个目录名
                parent_dir = os.path.dirname(save_dir)
                last_dir = os.path.basename(save_dir)
                if last_dir:
                    last_dir = truncate_name(last_dir)
                    save_dir = os.path.join(parent_dir, last_dir)
            else:
                # 如果不整理文件，则保存抓取的数据到当前目录
                save_dir = os.path.dirname(movie.files[0])
                filebasename = os.path.basename(movie.files[0])
                ext = os.path.splitext(filebasename)[1]
                basename = filebasename.replace(ext, '')
            long_path = os.path.join(save_dir, basename+longest_ext)
            remaining = get_remaining_path_len(os.path.abspath(long_path))
            if remaining > 0:
                movie.save_dir = save_dir
                movie.basename = basename
                movie.nfo_file = os.path.join(save_dir, Cfg().summarizer.nfo.basename_pattern.format(**copyd) + '.nfo')
                movie.fanart_file = os.path.join(save_dir, Cfg().summarizer.fanart.basename_pattern.format(**copyd) + '.jpg')
                movie.poster_file = os.path.join(save_dir, Cfg().summarizer.cover.basename_pattern.format(**copyd) + '.jpg')
                return legalize_info()
    else:
        # 以防万一，当整理路径非常深或者标题起始很长一段没有标点符号时，硬性截短生成的名称
        copyd['title'] = copyd['title'][:remaining]
        copyd['rawtitle'] = copyd['rawtitle'][:remaining]
        # 如果不整理文件，则保存抓取的数据到当前目录
        if not Cfg().summarizer.move_files:
            save_dir = os.path.dirname(movie.files[0])
            filebasename = os.path.basename(movie.files[0])
            ext = os.path.splitext(filebasename)[1]
            basename = filebasename.replace(ext, '')
        else:
            save_dir = os.path.normpath(Cfg().summarizer.path.output_folder_pattern.format(**copyd)).strip()
            basename = os.path.normpath(Cfg().summarizer.path.basename_pattern.format(**copyd)).strip()
            # 截断过长的文件名/目录名
            basename = truncate_name(basename)
            # 截断路径中最后一个目录名
            parent_dir = os.path.dirname(save_dir)
            last_dir = os.path.basename(save_dir)
            if last_dir:
                last_dir = truncate_name(last_dir)
                save_dir = os.path.join(parent_dir, last_dir)
        movie.save_dir = save_dir
        movie.basename = basename

        movie.nfo_file = os.path.join(save_dir, Cfg().summarizer.nfo.basename_pattern.format(**copyd) + '.nfo')
        movie.fanart_file = os.path.join(save_dir, Cfg().summarizer.fanart.basename_pattern.format(**copyd) + '.jpg')
        movie.poster_file = os.path.join(save_dir, Cfg().summarizer.cover.basename_pattern.format(**copyd) + '.jpg')

        return legalize_info()

def reviewMovieID(all_movies, root):
    """人工检查每一部影片的番号"""
    count = len(all_movies)
    logger.info('进入手动模式检查番号: ')
    for i, movie in enumerate(all_movies, start=1):
        id = repr(movie)[7:-2]
        print(f'[{i}/{count}]\t{Fore.LIGHTMAGENTA_EX}{id}{Style.RESET_ALL}, 对应文件:')
        relpaths = [os.path.relpath(i, root) for i in movie.files]
        print('\n'.join(['  '+i for i in relpaths]))
        s = prompt("回车确认当前番号，或直接输入更正后的番号（如'ABC-123'或'cid:sqte00300'）", "更正后的番号")
        if not s:
            logger.info(f"已确认影片番号: {','.join(relpaths)}: {id}")
        else:
            s = s.strip()
            s_lc = s.lower()
            if s_lc.startswith(('cid:', 'cid=')):
                new_movie = Movie(cid=s_lc[4:])
                new_movie.data_src = 'cid'
                new_movie.files = movie.files
            elif s_lc.startswith('fc2'):
                new_movie = Movie(s)
                new_movie.data_src = 'fc2'
                new_movie.files = movie.files
            else:
                new_movie = Movie(s)
                new_movie.data_src = 'normal'
                new_movie.files = movie.files
            all_movies[i-1] = new_movie
            new_id = repr(new_movie)[7:-2]
            logger.info(f"已更正影片番号: {','.join(relpaths)}: {id} -> {new_id}")
        print()


SUBTITLE_MARK_FILE = Image.open(os.path.abspath(resource_path('image/sub_mark.png')))
UNCENSORED_MARK_FILE = Image.open(os.path.abspath(resource_path('image/unc_mark.png')))

def process_poster(movie: Movie):
    def should_use_ai_crop_match(label):
        for r in Cfg().summarizer.cover.crop.on_id_pattern:
            if re.match(r, label):
                return True
        return False
    crop_engine = None
    if (movie.info.uncensored or
       movie.data_src == 'fc2' or
       should_use_ai_crop_match(movie.info.label.upper())):
        crop_engine = Cfg().summarizer.cover.crop.engine
    cropper = get_cropper(crop_engine)
    fanart_image = Image.open(movie.fanart_file)
    fanart_cropped = cropper.crop(fanart_image)

    if Cfg().summarizer.cover.add_label:
        if movie.hard_sub:
            fanart_cropped = add_label_to_poster(fanart_cropped, SUBTITLE_MARK_FILE, LabelPostion.BOTTOM_RIGHT)
        if movie.uncensored:
            fanart_cropped = add_label_to_poster(fanart_cropped, UNCENSORED_MARK_FILE, LabelPostion.BOTTOM_LEFT)
    fanart_cropped.save(movie.poster_file)

class TqdmProgress:
    """CLI(终端 tqdm)进度适配器"""
    def __init__(self):
        self.outer = None
        self.inner = None

    def begin_batch(self, movies):
        self.outer = tqdm(movies, desc='整理影片', ascii=True, leave=False)

    def begin_movie(self, movie, movie_id, filenames, total_steps):
        self.inner = tqdm(total=total_steps, desc='步骤', ascii=True, leave=False)

    def step(self, index, name):
        if self.inner:
            self.inner.set_description(name)

    def advance(self):
        if self.inner:
            self.inner.update()

    def crawler_bar(self):
        return self.inner

    def crawler_done(self, *args, **kwargs):
        """协议兼容：CLI 终端模式不消费爬虫级事件（进度仍由 tqdm 描述展示）"""
        pass

    def movie_complete(self, movie, movie_id, success, save_dir=None,
                       already_exists=False, error=None):
        if self.inner:
            self.inner.close()
            self.inner = None
        if self.outer:
            self.outer.update()

    def end_batch(self):
        if self.outer:
            self.outer.close()
            self.outer = None


class CallbackProgress:
    """WebUI(进度回调)适配器；事件名与 payload 契约与前端 webui/js/ws.js 的 progress 消息保持一致"""
    def __init__(self, progress_callback):
        self.cb = progress_callback
        self._queue = queue.Queue()
        self._closed = threading.Event()
        self._is_coro = asyncio.iscoroutinefunction(progress_callback)
        # 转发线程在 __init__ 里即刻启动（懒启动在爬虫线程并发触发时存在双建竞态）
        self._fwd_thread = threading.Thread(target=self._forward, daemon=True)
        self._fwd_thread.start()

    def _forward(self):
        """单线程单事件循环串行跑协程回调，替代原先每次调用新建 event loop 的写法
        （跨 loop 并发会破坏 tracker 的 asyncio.Lock）。
        循环只认 None 哨兵退出：close() 先入队哨兵再置位，保证哨兵之前的事件全被排干"""
        loop = asyncio.new_event_loop()
        try:
            while True:
                data = self._queue.get()
                if data is None:
                    break
                try:
                    loop.run_until_complete(self.cb(data))
                except Exception as e:
                    logger.debug(f"进度回调失败: {e}")
        finally:
            loop.close()

    def _send(self, data):
        if not self.cb:
            return
        if self._is_coro:
            if self._closed.is_set():
                # close 后转发线程即将退出/已退出，入队只会无声丢失，这里显式丢弃
                logger.debug('进度回调已关闭，丢弃事件: %s', data.get('type'))
                return
            self._queue.put(data)          # 协程回调一律入队，由转发线程串行执行
        else:
            try:                            # 同步回调（定时任务路径）就地调用，语义不变
                self.cb(data)
            except Exception as e:
                logger.debug(f"进度回调失败: {e}")

    def close(self):
        """停转发线程并等队列排干（测试与 end_batch 调用）"""
        self._closed.set()
        self._queue.put(None)
        self._fwd_thread.join(timeout=5)

    def begin_batch(self, movies):
        pass

    def begin_movie(self, movie, movie_id, filenames, total_steps):
        self._send({
            "type": "movie_start",
            "dvdid": movie_id,
            "files": movie.files,
            "total_steps": total_steps
        })

    def step(self, index, name):
        self._send({"type": "step", "step": name, "step_index": index})

    def advance(self):
        pass

    def crawler_bar(self):
        return None

    def movie_complete(self, movie, movie_id, success, save_dir=None,
                       already_exists=False, error=None):
        data = {"type": "movie_complete", "dvdid": movie_id, "success": success}
        if already_exists:
            data["already_exists"] = True
        if save_dir:
            data["save_dir"] = save_dir
        if error:
            data["error"] = error
        self._send(data)

    def stopped(self):
        self._send({"type": "task_stopped", "message": "任务已被用户停止"})

    def crawler_done(self, name, status, detail=''):
        self._send({'type': 'crawler_done', 'name': name, 'status': status, 'detail': detail})

    def end_batch(self):
        self.close()   # 每轮刮削新建的 CallbackProgress 由此回收转发线程，避免 WebUI 长进程线程累积


def _scrape_movies(all_movies, hook, stop_flag=None):
    """普通整理模式的公共核心，进度输出经 hook 适配 CLI(tqdm)/WebUI(回调)两种形态。

    行为契约:
    - 单部影片失败记录后继续处理下一部（CLI 与 WebUI 语义统一）
    - 目标文件已存在(FileExistsError)视为成功(already_exists=True)
    - stop_flag 置位后尽快停止并发送 task_stopped
    """
    ensure_alias_map_loaded()

    total_step = 6
    if Cfg().translator.engine:
        total_step += 1
    if Cfg().summarizer.extra_fanarts.enabled:
        total_step += 1

    return_movies = []
    hook.begin_batch(all_movies)
    try:
        for movie in all_movies:
            # 检查停止信号
            if stop_flag and stop_flag.is_set():
                if hasattr(hook, 'stopped'):
                    hook.stopped()
                break

            movie_id = movie.dvdid or movie.cid or "未知"
            step_index = 0
            try:
                filenames = [os.path.split(i)[1] for i in movie.files]
                logger.info('正在整理: ' + ', '.join(filenames))
                hook.begin_movie(movie, movie_id, filenames, total_step)

                # 步骤1: 启动并发任务
                hook.step(step_index, '启动并发任务')
                try:
                    all_info = parallel_crawler(movie, hook.crawler_bar(), crawler_hook=hook.crawler_done)
                except Exception as e:
                    logger.error(f'[{movie_id}] 步骤 {step_index} 并发抓取失败: {type(e).__name__}: {e}')
                    raise
                if not all_info:
                    raise Exception(f'为其配置的{len(Cfg().crawler.selection[movie.data_src])}个抓取器均未获取到影片信息')
                hook.advance()
                step_index += 1

                # 步骤2: 汇总数据
                hook.step(step_index, '汇总数据')
                try:
                    has_required_keys = info_summary(movie, all_info)
                except Exception as e:
                    logger.error(f'[{movie_id}] 步骤 {step_index} 汇总数据失败: {type(e).__name__}: {e}')
                    raise
                if not has_required_keys:
                    raise Exception('汇总数据缺少必需字段')
                hook.advance()
                step_index += 1

                # 步骤3: 翻译（如果启用）
                if Cfg().translator.engine:
                    hook.step(step_index, '翻译影片信息')
                    try:
                        success = translate_movie_info(movie.info)
                    except Exception as e:
                        logger.error(f'[{movie_id}] 步骤 {step_index} 翻译失败: {type(e).__name__}: {e}')
                        raise
                    if not success:
                        raise Exception('翻译影片信息失败')
                    hook.advance()
                    step_index += 1

                # 步骤4: 生成文件名
                hook.step(step_index, '生成文件名')
                try:
                    generate_names(movie)
                except Exception as e:
                    logger.error(f'[{movie_id}] 步骤 {step_index} 生成文件名失败: {type(e).__name__}: {e}')
                    raise
                if not movie.save_dir:
                    raise Exception('无法按命名规则生成目标文件夹')
                if not os.path.exists(movie.save_dir):
                    os.makedirs(movie.save_dir)
                hook.advance()
                step_index += 1

                # 步骤5: 下载封面
                hook.step(step_index, '下载封面图片')
                try:
                    if Cfg().summarizer.cover.highres:
                        cover_dl = download_cover(movie.info.covers, movie.fanart_file, movie.info.big_covers)
                    else:
                        cover_dl = download_cover(movie.info.covers, movie.fanart_file)
                except Exception as e:
                    logger.error(f'[{movie_id}] 步骤 {step_index} 下载封面失败: {type(e).__name__}: {e}')
                    raise
                if not cover_dl:
                    raise Exception('下载封面图片失败')
                cover, pic_path = cover_dl
                # 确保实际下载的封面的url与即将写入到movie.info中的一致
                if cover != movie.info.cover:
                    movie.info.cover = cover
                # 根据实际下载的封面的格式更新fanart/poster等图片的文件名
                if pic_path != movie.fanart_file:
                    movie.fanart_file = pic_path
                    actual_ext = os.path.splitext(pic_path)[1]
                    movie.poster_file = os.path.splitext(movie.poster_file)[0] + actual_ext

                try:
                    process_poster(movie)
                except Exception as e:
                    logger.error(f'[{movie_id}] 步骤 {step_index} 处理封面失败: {type(e).__name__}: {e}')
                    raise
                hook.advance()
                step_index += 1

                # 步骤6: 下载剧照（如果启用）
                if Cfg().summarizer.extra_fanarts.enabled:
                    hook.step(step_index, '下载剧照')
                    scrape_interval = Cfg().summarizer.extra_fanarts.scrap_interval.total_seconds()
                    if movie.info.preview_pics:
                        extrafanartdir = movie.save_dir + '/extrafanart'
                        os.mkdir(extrafanartdir)
                        for (id, pic_url) in enumerate(movie.info.preview_pics):
                            if stop_flag and stop_flag.is_set():
                                break
                            fanart_destination = f"{extrafanartdir}/{id}.png"
                            try:
                                info = download(pic_url, fanart_destination)
                                if valid_pic(fanart_destination):
                                    filesize = get_fmt_size(fanart_destination)
                                    width, height = get_pic_size(fanart_destination)
                                    elapsed = time.strftime("%M:%S", time.gmtime(info['elapsed']))
                                    speed = get_fmt_size(info['rate']) + '/s'
                                    logger.info(f"已下载剧照{pic_url} {id}.png: {width}x{height}, {filesize} [{elapsed}, {speed}]")
                                else:
                                    logger.warning(f"下载剧照{id}: {pic_url}失败")
                            except Exception:
                                logger.warning(f"下载剧照{id}: {pic_url}失败")
                            time.sleep(scrape_interval)
                    hook.advance()
                    step_index += 1

                # 步骤7: 写入NFO
                hook.step(step_index, '写入NFO')
                try:
                    write_nfo(movie.info, movie.nfo_file)
                except Exception as e:
                    logger.error(f'[{movie_id}] 步骤 {step_index} 写入NFO失败: {type(e).__name__}: {e}')
                    raise
                hook.advance()
                step_index += 1

                # 步骤8: 移动文件
                already_exists = False
                if Cfg().summarizer.move_files:
                    hook.step(step_index, '移动影片文件')
                    try:
                        movie.rename_files(Cfg().summarizer.path.hard_link)
                    except FileExistsError:
                        logger.info(f'[{movie_id}] 目标文件已存在，跳过移动并视为成功: {movie.save_dir}')
                        already_exists = True
                    except Exception as e:
                        logger.error(f'[{movie_id}] 步骤 {step_index} 移动文件失败: {type(e).__name__}: {e}')
                        raise
                    hook.advance()
                    if not already_exists:
                        logger.info(f'整理完成，相关文件已保存到: {movie.save_dir}\n')
                else:
                    logger.info(f'刮削完成，相关文件已保存到: {movie.nfo_file}\n')
                step_index += 1

                save_dir = movie.save_dir if Cfg().summarizer.move_files and movie.save_dir else None
                hook.movie_complete(movie, movie_id, success=True, save_dir=save_dir,
                                    already_exists=already_exists)

                if movie != all_movies[-1] and Cfg().crawler.sleep_after_scraping > Duration(0):
                    time.sleep(Cfg().crawler.sleep_after_scraping.total_seconds())

                return_movies.append(movie)

            except Exception as e:
                import traceback
                error_type = type(e).__name__
                error_msg = f'{error_type}: {e}'
                # 对于 IndexError 等常见错误，打印完整堆栈便于调试
                if error_type in ('IndexError', 'KeyError', 'AttributeError', 'TypeError'):
                    logger.error(f'整理失败 [{movie_id}] 步骤 {step_index}: {error_msg}')
                    logger.error(f'堆栈追踪:\n{traceback.format_exc()}')
                else:
                    logger.error(f'整理失败 [{movie_id}]: {error_msg}')
                    logger.debug(f'堆栈追踪:\n{traceback.format_exc()}')
                hook.movie_complete(movie, movie_id, success=False, error=error_msg)

    finally:
        # 循环外异常（如 hook 自身抛错）也要结束批次，
        # 确保 CallbackProgress.end_batch 回收转发线程，避免 WebUI 长进程线程泄漏
        hook.end_batch()
    return return_movies


def RunNormalMode(all_movies):
    """普通整理模式(CLI)。单部影片失败会记录并继续处理下一部"""
    return _scrape_movies(all_movies, TqdmProgress())


def RunNormalModeWithCallback(all_movies, progress_callback=None, stop_flag=None):
    """支持进度回调的整理模式，用于WebUI与定时任务"""
    return _scrape_movies(all_movies, CallbackProgress(progress_callback), stop_flag=stop_flag)


def download_cover(covers, fanart_path, big_covers=[]):
    """下载封面图片"""
    # 优先下载高清封面
    for url in big_covers:
        pic_path = get_pic_path(fanart_path, url)
        for _ in range(Cfg().network.retry):
            try:
                info = download(url, pic_path)
                if valid_pic(pic_path):
                    filesize = get_fmt_size(pic_path)
                    width, height = get_pic_size(pic_path)
                    elapsed = time.strftime("%M:%S", time.gmtime(info['elapsed']))
                    speed = get_fmt_size(info['rate']) + '/s'
                    logger.info(f"已下载高清封面: {width}x{height}, {filesize} [{elapsed}, {speed}]")
                    return (url, pic_path)
            except requests.exceptions.HTTPError:
                # HTTPError通常说明猜测的高清封面地址实际不可用，因此不再重试
                break
    # 如果没有高清封面或高清封面下载失败
    for url in covers:
        pic_path = get_pic_path(fanart_path, url)
        for _ in range(Cfg().network.retry):
            try:
                download(url, pic_path)
                if valid_pic(pic_path):
                    logger.debug(f"已下载封面: '{url}'")
                    return (url, pic_path)
                else:
                    logger.debug(f"图片无效或已损坏: '{url}'，尝试更换下载地址")
                    break
            except Exception as e:
                logger.debug(e, exc_info=True)
    logger.error(f"下载封面图片失败")
    logger.debug('big_covers:'+str(big_covers) + ', covers'+str(covers))
    return None

def get_pic_path(fanart_path, url):
    fanart_base = os.path.splitext(fanart_path)[0]
    pic_extend = url.split('.')[-1]
    # 判断 url 是否带？后面的参数
    if '?' in pic_extend:
        pic_extend = pic_extend.split('?')[0]
    # 扩展名白名单：站点返回的 URL 不可信，防止构造写往 save_dir 之外的路径
    if pic_extend.lower() not in ('jpg', 'jpeg', 'png', 'webp', 'gif'):
        pic_extend = 'jpg'
    pic_path = fanart_base + "." + pic_extend
    return pic_path

def error_exit(success, err_info):
    """检查业务逻辑是否成功完成，如果失败则报错退出程序"""
    if not success:
        logger.error(err_info)
        sys.exit(1)


def entry():
    try:
        Cfg()
    except ValidationError as e:
        print(e.errors())
        exit(1)

    # 统一版本来源：已安装包元数据（源码直跑时容错跳过），供日志横幅与检查更新共用
    import importlib.metadata as importlib_metadata
    try:
        setattr(sys, 'avradar_version', importlib_metadata.version('avradar'))
    except importlib_metadata.PackageNotFoundError:
        pass

    ensure_alias_map_loaded()
    colorama.init(autoreset=True)

    # 检查更新
    version_info = 'AVRadar ' + getattr(sys, 'avradar_version', '未知版本/从代码运行')
    logger.debug(version_info.center(60, '='))
    check_update(Cfg().other.check_update, Cfg().other.auto_update)
    root = get_scan_dir(Cfg().scanner.input_directory)
    error_exit(root, '未选择要扫描的文件夹')
    # 导入抓取器，必须在chdir之前
    import_crawlers()
    os.chdir(root)

    print(f'扫描影片文件...')
    recognized = scan_movies(root)
    movie_count = len(recognized)
    recognize_fail = []
    error_exit(movie_count, '未找到影片文件')
    logger.info(f'扫描影片文件：共找到 {movie_count} 部影片')
    if Cfg().scanner.manual:
        reviewMovieID(recognized, root)
    RunNormalMode(recognized + recognize_fail)

    sys.exit(0)

if __name__ == "__main__":
    entry()
