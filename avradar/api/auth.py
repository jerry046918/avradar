"""WebUI 访问令牌鉴权。

未配置 token 时完全不鉴权（本地 127.0.0.1 场景零负担）；
配置后所有 /api/* 端点与 /ws/progress 均要求携带令牌：
- HTTP: X-API-Token 头 或 Authorization: Bearer <token>
- WebSocket: 连接 URL 的 ?token= 查询参数（浏览器 WS 无法自定义请求头）
/health 与静态页面豁免（Docker HEALTHCHECK 与登录页需要）。
"""
import secrets

from fastapi import HTTPException, Request, WebSocket

_cached_token = None


def get_webui_token():
    """读取当前生效的 WebUI token（配置热更新后即时生效）。

    每次请求实时读取 Cfg 单例；配置暂时不可用时沿用上次成功值，
    避免配置文件被写坏的瞬间把整个 WebUI 锁死。
    """
    global _cached_token
    try:
        from avradar.config import Cfg
        _cached_token = Cfg().webui.token
    except Exception:
        pass
    return _cached_token


async def verify_token(request: Request):
    """FastAPI 路由依赖：校验请求携带的访问令牌"""
    token = get_webui_token()
    if not token:
        return
    supplied = request.headers.get("x-api-token")
    if not supplied:
        auth = request.headers.get("authorization", "")
        if auth.lower().startswith("bearer "):
            supplied = auth[7:]
    if not supplied or not secrets.compare_digest(
            supplied.encode('utf-8'), token.encode('utf-8')):
        raise HTTPException(status_code=401, detail="缺少或错误的访问令牌")


def ws_token_ok(websocket: WebSocket) -> bool:
    """WebSocket 握手前校验 ?token= 查询参数"""
    token = get_webui_token()
    if not token:
        return True
    supplied = websocket.query_params.get("token", "")
    return secrets.compare_digest(
        supplied.encode('utf-8'), token.encode('utf-8'))
