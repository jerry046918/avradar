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
from avradar.scheduler import get_scheduler, run_scheduled_scan
from avradar.scheduler.retention import get_retention_cleaner
from avradar.api import config, crawlers, tasks, files
from avradar.api import scheduler as scheduler_api
from avradar.utils.misc import resource_path

logger = logging.getLogger(__name__)

# 进度追踪器
tracker = get_tracker()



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
    scheduler.set_scan_callback(run_scheduled_scan)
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

    # 定期清理（反向保留）：独立于定时扫描的守护线程
    try:
        cfg = Cfg()
        cleaner = get_retention_cleaner()
        if hasattr(cfg, 'retention') and cfg.retention:
            cleaner.configure(
                enabled=cfg.retention.enabled,
                retain_days=cfg.retention.retain_days
            )
            if cfg.retention.enabled:
                cleaner.start()
                logger.info(f"定期清理已启用，保留 {cfg.retention.retain_days} 天")
    except Exception as e:
        logger.warning(f"加载定期清理配置失败: {e}")

    yield

    # 关闭时的清理
    scheduler.stop()
    get_retention_cleaner().stop()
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


# 静态 SPA 缓存纪律：主页与 /static 一律 no-cache（每次带 ETag 重验证，命中回 304）。
# 缺失该头时浏览器按启发式缓存扣住旧 JS/CSS，镜像升级后页面跑旧代码（2026-10-22 踩坑）
@app.middleware("http")
async def static_no_cache(request, call_next):
    response = await call_next(request)
    path = request.url.path
    if path == "/" or path.startswith("/static"):
        response.headers["Cache-Control"] = "no-cache"
    return response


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
        print("配置文件不存在，正在创建默认配置...")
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

    print("AVRadar WebUI 启动中...")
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
    """创建默认配置文件（模板：data/config.default.yml，{media_dir} 占位符替换）"""
    media_dir = os.environ.get('AVRADAR_MEDIA_DIR') or os.environ.get('JAVSP_MEDIA_DIR', '/app/media')
    template_file = resource_path('data/config.default.yml')
    with open(template_file, 'r', encoding='utf-8') as f:
        template = f.read()
    config_dir = os.path.dirname(config_path)
    if config_dir:
        os.makedirs(config_dir, exist_ok=True)
        logger.info(f"配置目录已就绪: {config_dir}")
    with open(config_path, 'w', encoding='utf-8') as f:
        f.write(template.replace('{media_dir}', media_dir))
    logger.info(f"已创建默认配置文件: {config_path}")


if __name__ == "__main__":
    entry()
