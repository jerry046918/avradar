"""刮削管线：单影片七步处理，CLI 与 WebUI 的公共核心"""
import os
import time
import logging

from pydantic_extra_types.pendulum_dt import Duration

from avradar.config import Cfg
from avradar.nfo import write_nfo
from avradar.web.base import download
from avradar.utils.images import valid_pic, get_pic_size
from avradar.utils.fs import get_fmt_size
from avradar.core.progress import TqdmProgress, CallbackProgress
from avradar.core.alias import ensure_alias_map_loaded
from avradar.core.crawler import parallel_crawler
from avradar.core.summarizer import info_summary
from avradar.core.naming import generate_names
from avradar.core.artwork import download_cover, process_poster
from avradar.core.translate import translate_movie_info

logger = logging.getLogger('main')  # 沿用重构前的日志通道名，保持日志输出不变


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
                    write_nfo(movie.info, movie.nfo_file,
                              poster_file=movie.poster_file,
                              fanart_file=movie.fanart_file)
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


def run_normal_mode(all_movies):
    """普通整理模式(CLI)。单部影片失败会记录并继续处理下一部"""
    return _scrape_movies(all_movies, TqdmProgress())


def run_normal_mode_with_callback(all_movies, progress_callback=None, stop_flag=None):
    """支持进度回调的整理模式，用于WebUI与定时任务"""
    return _scrape_movies(all_movies, CallbackProgress(progress_callback), stop_flag=stop_flag)
