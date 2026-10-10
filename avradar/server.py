"""AVRadar WebUI 服务器入口"""
import logging
import os
import sys
from pathlib import Path
from contextlib import asynccontextmanager

from fastapi import FastAPI, WebSocket, WebSocketDisconnect, APIRouter, Depends
from fastapi.staticfiles import StaticFiles
from fastapi.responses import FileResponse
import uvicorn

from avradar.api import auth

from avradar.config import Cfg
from avradar.progress_tracker import get_tracker
from avradar.scheduler import get_scheduler
from avradar.api import config, crawlers, tasks, files
from avradar.api import scheduler as scheduler_api
from avradar.utils.misc import resource_path

logger = logging.getLogger(__name__)

# 进度追踪器
tracker = get_tracker()


def scheduled_scan_callback(include_failed: bool = True, failed_records: list = None):
    """定时扫描回调函数"""
    import os
    from avradar.scanner import scan_movies
    from avradar.datatype import Movie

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

        # 直接同步执行刮削（定时任务在独立线程中运行）
        from avradar.core import run_normal_mode_with_callback

        def history_callback(data):
            """回调函数，用于更新历史记录和统计"""
            nonlocal success_count, failed_count, file_exists_count
            if data.get("type") == "movie_complete":
                dvdid = data.get("dvdid")
                if dvdid:
                    if data.get("already_exists"):
                        # 目标文件已存在（此前已成功整理过），视为成功
                        scheduler.history.mark_success(dvdid)
                        save_dir = data.get("save_dir", "")
                        if save_dir:
                            scheduler.history.update_output_dir(dvdid, save_dir)
                        file_exists_count += 1
                        logger.info(f"影片 {dvdid} 目标文件已存在，标记为成功")
                    elif data.get("success", True):
                        scheduler.history.mark_success(dvdid)
                        save_dir = data.get("save_dir", "")
                        if save_dir:
                            scheduler.history.update_output_dir(dvdid, save_dir)
                        success_count += 1
                    else:
                        scheduler.history.mark_failed(dvdid, data.get("error", ""))
                        failed_count += 1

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


@asynccontextmanager
async def lifespan(app: FastAPI):
    """应用生命周期管理"""
    # 启动时的初始化
    logger.info("AVRadar WebUI 正在启动...")

    # 尝试导入爬虫模块
    try:
        from avradar.core import import_crawlers, ensure_alias_map_loaded
        import_crawlers()
        ensure_alias_map_loaded()  # 启动即预热，尽早暴露别名表文件缺失
    except Exception as e:
        logger.warning(f"导入爬虫模块失败: {e}")

    # 设置定时扫描回调
    scheduler = get_scheduler()
    scheduler.set_scan_callback(scheduled_scan_callback)
    logger.info("已设置定时扫描回调函数")

    # 从配置文件加载定时扫描设置
    try:
        cfg = Cfg()
        if hasattr(cfg, 'scheduler') and cfg.scheduler:
            scheduler.configure(
                enabled=cfg.scheduler.enabled,
                interval_minutes=cfg.scheduler.interval_minutes,
                retry_failed=cfg.scheduler.retry_failed
            )
            if cfg.scheduler.enabled:
                scheduler.start()
                logger.info(f"定时扫描已启用，间隔 {cfg.scheduler.interval_minutes} 分钟")
    except Exception as e:
        logger.warning(f"加载定时扫描配置失败: {e}")

    yield

    # 关闭时的清理
    scheduler.stop()
    logger.info("AVRadar WebUI 正在关闭...")


# 创建FastAPI应用
app = FastAPI(
    title="AVRadar WebUI",
    description="AVRadar 元数据刮削器 Web 管理界面",
    version="1.0.0",
    lifespan=lifespan
)

# 注册API路由：统一挂到带令牌鉴权的 api_router 下（/health 与静态页面豁免）
# 前端与 API 同源部署，无需 CORS
api_router = APIRouter(dependencies=[Depends(auth.verify_token)])
api_router.include_router(config.router, prefix="/config", tags=["配置"])
api_router.include_router(crawlers.router, prefix="/crawlers", tags=["爬虫"])
api_router.include_router(tasks.router, prefix="/tasks", tags=["任务"])
api_router.include_router(files.router, prefix="/files", tags=["文件"])
api_router.include_router(scheduler_api.router, prefix="/scheduler", tags=["定时任务"])
app.include_router(api_router, prefix="/api")


# WebSocket端点
@app.websocket("/ws/progress")
async def websocket_progress(websocket: WebSocket):
    """WebSocket端点，用于实时推送进度"""
    if not auth.ws_token_ok(websocket):
        # accept 之前关闭，握手被拒（前端会走重连循环，用户补填 token 后恢复）
        await websocket.close(code=4401)
        return
    await tracker.connect(websocket)
    try:
        while True:
            # 等待客户端消息（保持连接）
            data = await websocket.receive_text()
            # 可以处理客户端发来的命令
            if data == "ping":
                await websocket.send_json({"type": "pong"})
    except WebSocketDisconnect:
        await tracker.disconnect(websocket)
    except Exception as e:
        logger.error(f"WebSocket错误: {e}")
        await tracker.disconnect(websocket)


# 静态文件服务
webui_path = Path(__file__).parent / "webui"
if webui_path.exists():
    app.mount("/static", StaticFiles(directory=str(webui_path)), name="static")


# 主页路由
@app.get("/")
async def index():
    """返回主页"""
    index_path = webui_path / "index.html"
    if index_path.exists():
        return FileResponse(str(index_path))
    return {"message": "AVRadar WebUI", "status": "running"}


# 健康检查
@app.get("/health")
async def health():
    """健康检查端点"""
    return {"status": "healthy"}


def open_browser(url: str):
    """在浏览器中打开URL"""
    import webbrowser
    try:
        webbrowser.open(url)
    except Exception as e:
        logger.warning(f"无法打开浏览器: {e}")


def entry():
    """WebUI入口函数"""
    # 配置日志
    logging.basicConfig(
        level=logging.INFO,
        format='%(asctime)s - %(name)s - %(levelname)s - %(message)s'
    )

    # 检查并设置配置文件路径
    # 优先级：环境变量 > Docker默认路径 > 本地开发路径
    config_path = os.environ.get('AVRADAR_CONFIG') or os.environ.get('JAVSP_CONFIG')

    # 如果没有设置环境变量，检查是否在 Docker 环境中
    if not config_path:
        # Docker 环境下默认使用 /app/config/config.yml
        if os.path.exists('/.dockerenv') or os.path.exists('/app/config'):
            config_path = '/app/config/config.yml'

    if config_path:
        # 设置命令行参数，让 config.py 使用指定的配置文件
        sys.argv = [sys.argv[0], '-c', config_path]

    # 检查配置文件是否存在，不存在则创建默认配置
    config_file = config_path or resource_path('config.yml')
    print(f"配置文件路径: {config_file}")

    if not os.path.exists(config_file):
        print(f"配置文件不存在，正在创建默认配置...")
        create_default_config(config_file)
    else:
        print(f"使用现有配置文件: {config_file}")

    try:
        cfg = Cfg()
    except Exception as e:
        print(f"配置加载失败: {e}")
        print("使用默认 WebUI 配置启动...")
        # 使用默认配置
        from avradar.config import WebUIConfig
        webui_cfg = WebUIConfig()
    else:
        webui_cfg = cfg.webui

    host = webui_cfg.host
    port = webui_cfg.port
    url = f"http://{host}:{port}"

    print(f"AVRadar WebUI 启动中...")
    print(f"访问地址: {url}")

    # 自动打开浏览器
    if webui_cfg.auto_open_browser:
        # 延迟打开浏览器，等服务器启动
        import threading
        timer = threading.Timer(1.0, open_browser, args=[url])
        timer.start()

    # 启动服务器
    uvicorn.run(
        app,
        host=host,
        port=port,
        log_level="info",
        access_log=False  # 减少日志输出
    )


def create_default_config(config_path: str):
    """创建默认配置文件"""
    # 获取媒体目录（支持环境变量覆盖）
    media_dir = os.environ.get('AVRADAR_MEDIA_DIR') or os.environ.get('JAVSP_MEDIA_DIR', '/app/media')

    try:
        # 确保目录存在
        config_dir = os.path.dirname(config_path)
        if config_dir:
            os.makedirs(config_dir, exist_ok=True)
            logger.info(f"配置目录已就绪: {config_dir}")
    except Exception as e:
        logger.error(f"创建配置目录失败: {e}")
        raise

    default_config = f"""# AVRadar 默认配置文件
# 详细配置说明请参考: https://github.com/jerry046918/avradar

scanner:
  input_directory: null
  filename_extensions:
    - mp4
    - avi
    - mkv
    - wmv
    - mov
    - flv
    - iso
  ignored_folder_name_pattern:
    - ".unwanted"
    - ".ignore"
    - "@Recycle"
    - "#回收站"
  ignored_id_pattern: []
  minimum_size: 50MB
  skip_nfo_dir: false
  manual: false

network:
  proxy_server: null
  retry: 3
  timeout: PT30S
  proxy_free: {{}}

crawler:
  selection:
    normal:
      - mgstage
      - prestige
      - jav321
      - airav
      - avwiki
    fc2:
      - fc2
      - fc2ppvdb
    cid: []
    getchu:
      - dl_getchu
    gyutto:
      - gyutto
  required_keys:
    - title
    - actress
  hardworking: false
  respect_site_avid: true
  sleep_after_scraping: PT0S
  use_javdb_cover: "fallback"
  normalize_actress_name: false

summarizer:
  move_files: true
  default:
    title: "未知影片"
    actress: "未知"
    series: ""
    director: ""
    producer: ""
    publisher: ""
  censor_options_representation: []
  title:
    remove_trailing_actor_name: false
  path:
    output_folder_pattern: "{media_dir}/output/{{num}}"
    basename_pattern: "{{num}}"
    length_maximum: 200
    length_by_byte: false
    max_actress_count: 10
    hard_link: false
  nfo:
    basename_pattern: "{{num}}"
    title_pattern: "{{title}}"
    custom_genres_fields: []
    custom_tags_fields: []
  cover:
    basename_pattern: "{{num}}"
    highres: true
    add_label: true
    crop:
      engine: null
      on_id_pattern: []
  fanart:
    basename_pattern: "{{num}}-fanart"
  extra_fanarts:
    enabled: false
    scrap_interval: PT1S

translator:
  engine: null
  fields:
    title: true
    plot: true

other:
  interactive: false
  check_update: false
  auto_update: false

webui:
  host: 127.0.0.1
  port: 8080
  auto_open_browser: false
  # 访问令牌：设置后 WebUI 所有 API 与 WebSocket 均要求携带；留空 = 不鉴权
  # token: "change-me"

scheduler:
  enabled: false
  interval_minutes: 30
  retry_failed: true

crawler_cookies: {{}}
"""

    try:
        with open(config_path, 'w', encoding='utf-8') as f:
            f.write(default_config)
        logger.info(f"已创建默认配置文件: {config_path}")
    except Exception as e:
        logger.error(f"写入配置文件失败: {e}")
        raise


if __name__ == "__main__":
    entry()
