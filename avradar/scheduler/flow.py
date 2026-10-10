"""定时/手动触发的扫描刮削用例（原 WebUI 服务层内的业务逻辑）"""
import os
import logging

from avradar.config import Cfg
from avradar.scanner import scan_movies
from avradar.core import run_normal_mode_with_callback
from avradar.scheduler.scheduler import get_scheduler
from avradar.scheduler.history import classify_progress_event, record_outcome

logger = logging.getLogger(__name__)


def run_scheduled_scan(include_failed: bool = True, failed_records: list = None):
    """定时/手动触发的扫描刮削用例：扫描→按历史过滤→刮削→记录"""
    scheduler = get_scheduler()

    # 重新加载配置，确保使用最新设置
    try:
        cfg = Cfg.reload()
    except Exception as e:
        logger.error(f"加载配置失败: {e}")
        return {"success": False, "message": f"加载配置失败: {e}", "processed": 0, "success_count": 0, "failed_count": 0}

    # 获取输入目录
    input_dir = cfg.scanner.input_directory
    if not input_dir:
        logger.warning("未设置输入目录，无法执行定时扫描")
        return {"success": False, "message": "未设置输入目录", "processed": 0, "success_count": 0, "failed_count": 0}

    input_dir = str(input_dir)
    if not os.path.isdir(input_dir):
        logger.warning(f"输入目录不存在: {input_dir}")
        return {"success": False, "message": f"输入目录不存在: {input_dir}", "processed": 0, "success_count": 0, "failed_count": 0}

    logger.info(f"开始定时扫描目录: {input_dir}")

    # 切换到输入目录
    original_dir = os.getcwd()
    os.chdir(input_dir)

    # 统计变量
    success_count = 0
    failed_count = 0
    skipped_count = 0
    file_exists_count = 0  # 文件已存在的计数

    try:
        # 扫描影片
        movies = scan_movies(input_dir)
        logger.info(f"扫描到 {len(movies)} 部影片")

        # 过滤已成功的记录；未启用失败重试时跳过此前失败的记录
        movies_to_process = []
        if failed_records:
            logger.debug(f"失败重试已启用，历史失败记录 {len(failed_records)} 条")

        for movie in movies:
            key = movie.dvdid or movie.cid
            record = scheduler.history.records.get(key)
            if key and record and record.status == 'success':
                skipped_count += 1
                logger.debug(f"跳过已成功的影片: {key}")
                continue
            if not include_failed and key and record and record.status == 'failed':
                skipped_count += 1
                logger.debug(f"跳过此前失败的影片（未启用失败重试）: {key}")
                continue
            movies_to_process.append(movie)

        logger.info(f"需处理 {len(movies_to_process)} 部影片，跳过 {skipped_count} 部已完成")

        if not movies_to_process:
            return {
                "success": True,
                "message": "没有新影片需要处理",
                "processed": 0,
                "success_count": 0,
                "failed_count": 0,
                "skipped_count": skipped_count
            }

        # 添加到待处理记录
        for movie in movies_to_process:
            scheduler.history.add_pending(
                movie.dvdid,
                movie.cid,
                movie.files
            )

        def history_callback(data):
            """回调函数，用于更新历史记录和统计"""
            nonlocal success_count, failed_count, file_exists_count
            outcome = classify_progress_event(data)
            if outcome is None:
                return
            result = record_outcome(scheduler.history, outcome)
            if result == 'failed':
                failed_count += 1
            elif result == 'exists':
                file_exists_count += 1
                logger.info(f"影片 {outcome.dvdid} 目标文件已存在，标记为成功")
            else:
                success_count += 1

        logger.info(f"开始刮削 {len(movies_to_process)} 部影片...")
        run_normal_mode_with_callback(movies_to_process, progress_callback=history_callback)
        logger.info(f"定时刮削完成: 成功 {success_count}, 文件已存在 {file_exists_count}, 失败 {failed_count}")

        return {
            "success": True,
            "message": f"已处理 {len(movies_to_process)} 部影片 (成功: {success_count}, 文件已存在: {file_exists_count}, 失败: {failed_count})",
            "processed": len(movies_to_process),
            "success_count": success_count + file_exists_count,
            "failed_count": failed_count,
            "skipped_count": skipped_count
        }

    except Exception as e:
        logger.exception(f"定时扫描失败: {e}")
        return {
            "success": False,
            "message": str(e),
            "processed": success_count + failed_count + file_exists_count,
            "success_count": success_count + file_exists_count,
            "failed_count": failed_count
        }
    finally:
        os.chdir(original_dir)
