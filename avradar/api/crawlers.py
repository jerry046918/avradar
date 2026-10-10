"""爬虫管理相关的 API 路由"""
import os
import logging
import asyncio
from typing import Dict
from fastapi import APIRouter, HTTPException
from pydantic import BaseModel

from avradar.config import Cfg, CrawlerID
from avradar.web.base import Request

logger = logging.getLogger(__name__)
router = APIRouter()

# 爬虫信息
# cookie_type: none=不需要cookie, builtin=内置固定cookie, auto=自动获取, login=需要登录
CRAWLER_INFO = {
    "airav": {"name": "Airav", "url": "https://airav.io", "use_scraper": False, "cookie_type": "none"},
    "avwiki": {"name": "AVWiki", "url": "https://avwiki.net", "use_scraper": False, "cookie_type": "none"},
    "dl_getchu": {"name": "DL Getchu", "url": "https://dl.getchu.com", "use_scraper": False, "cookie_type": "none"},
    "fanza": {"name": "Fanza", "url": "https://www.dmm.co.jp", "use_scraper": False, "cookie_type": "builtin", "cookie_note": "内置年龄验证"},
    "fc2": {"name": "FC2", "url": "https://adult.contents.fc2.com", "use_scraper": False, "cookie_type": "none"},
    "fc2ppvdb": {"name": "FC2PPVDB", "url": "https://fc2ppvdb.com", "use_scraper": False, "cookie_type": "none"},
    "gyutto": {"name": "Gyutto", "url": "https://www.gyutto.com", "use_scraper": False, "cookie_type": "none"},
    "jav321": {"name": "JAV321", "url": "https://www.jav321.com", "use_scraper": False, "cookie_type": "none"},
    "javbus": {"name": "JavBus", "url": "https://www.javbus.com", "use_scraper": False, "cookie_type": "none"},
    "javdb": {"name": "JavDB", "url": "https://javdb.com", "use_scraper": True, "cookie_type": "login", "cookie_note": "需要登录Cookie"},
    "javlib": {"name": "JavLib", "url": "https://www.javlibrary.com", "use_scraper": False, "cookie_type": "none"},
    "javmenu": {"name": "JavMenu", "url": "https://javmenu.com", "use_scraper": False, "cookie_type": "none"},
    "mgstage": {"name": "MGStage", "url": "https://www.mgstage.com", "use_scraper": False, "cookie_type": "builtin", "cookie_note": "内置年龄验证"},
    "prestige": {"name": "Prestige", "url": "https://www.prestige-av.com", "use_scraper": False, "cookie_type": "builtin", "cookie_note": "内置年龄验证"},
}


class CookiesUpdate(BaseModel):
    cookies: Dict[str, str]


class TestResult(BaseModel):
    crawler_id: str
    success: bool
    message: str
    response_time_ms: float = 0


@router.get("")
async def list_crawlers():
    """列出所有爬虫"""
    try:
        cfg = Cfg()
        crawlers = []

        for crawler_id in CrawlerID:
            info = CRAWLER_INFO.get(crawler_id.value, {})
            cookie_type = info.get("cookie_type", "none")
            has_custom_cookies = crawler_id in cfg.crawler_cookies and bool(cfg.crawler_cookies[crawler_id].cookies)

            crawlers.append({
                "id": crawler_id.value,
                "name": info.get("name", crawler_id.value),
                "url": info.get("url", ""),
                "use_scraper": info.get("use_scraper", False),
                "cookie_type": cookie_type,
                "cookie_note": info.get("cookie_note", ""),
                "has_custom_cookies": has_custom_cookies,
                "needs_cookie_config": cookie_type == "login"  # 只有login类型需要用户配置
            })

        return {
            "success": True,
            "crawlers": crawlers
        }
    except Exception as e:
        logger.exception(f"获取爬虫列表失败: {e}")
        raise HTTPException(status_code=500, detail=str(e))


@router.get("/{crawler_id}")
async def get_crawler(crawler_id: str):
    """获取单个爬虫详情"""
    try:
        if crawler_id not in [c.value for c in CrawlerID]:
            raise HTTPException(status_code=404, detail=f"未知的爬虫: {crawler_id}")

        cfg = Cfg()
        info = CRAWLER_INFO.get(crawler_id, {})
        crawler_enum = CrawlerID(crawler_id)
        has_cookies = crawler_enum in cfg.crawler_cookies and bool(cfg.crawler_cookies[crawler_enum].cookies)

        return {
            "success": True,
            "crawler": {
                "id": crawler_id,
                "name": info.get("name", crawler_id),
                "url": info.get("url", ""),
                "use_scraper": info.get("use_scraper", False),
                "has_cookies": has_cookies
            }
        }
    except HTTPException:
        raise
    except Exception as e:
        logger.exception(f"获取爬虫详情失败: {e}")
        raise HTTPException(status_code=500, detail=str(e))


@router.get("/{crawler_id}/cookies")
async def get_crawler_cookies(crawler_id: str):
    """获取爬虫的Cookie配置"""
    try:
        if crawler_id not in [c.value for c in CrawlerID]:
            raise HTTPException(status_code=404, detail=f"未知的爬虫: {crawler_id}")

        cfg = Cfg()
        crawler_enum = CrawlerID(crawler_id)

        if crawler_enum in cfg.crawler_cookies:
            cookies = cfg.crawler_cookies[crawler_enum].cookies
        else:
            cookies = {}

        # 不回传明文 cookie（登录态凭据），只返回字段名与占位值
        return {
            "success": True,
            "set": bool(cookies),
            "cookie_count": len(cookies),
            "cookies": {name: "******" for name in cookies}
        }
    except HTTPException:
        raise
    except Exception as e:
        logger.exception(f"获取Cookie失败: {e}")
        raise HTTPException(status_code=500, detail=str(e))


@router.put("/{crawler_id}/cookies")
async def set_crawler_cookies(crawler_id: str, data: CookiesUpdate):
    """设置爬虫的Cookie配置（并持久化到配置文件）"""
    try:
        if crawler_id not in [c.value for c in CrawlerID]:
            raise HTTPException(status_code=404, detail=f"未知的爬虫: {crawler_id}")

        # GET 返回的占位值视为"用户未修改该项"，过滤后不覆盖原值
        cleaned = {k: v for k, v in data.cookies.items() if v != "******"}

        # 持久化到配置文件
        import yaml
        from avradar.api.config import get_config_path
        config_path = get_config_path()
        if os.path.exists(config_path):
            with open(config_path, 'r', encoding='utf-8') as f:
                existing_config = yaml.safe_load(f) or {}
        else:
            existing_config = {}
        existing_config.setdefault('crawler_cookies', {})[crawler_id] = {'cookies': cleaned}
        with open(config_path, 'w', encoding='utf-8') as f:
            yaml.dump(existing_config, f, allow_unicode=True, default_flow_style=False)

        # 重新加载配置单例，使内存态与文件一致
        Cfg.confz_instance = None
        Cfg()

        return {
            "success": True,
            "message": f"已更新并保存 {crawler_id} 的Cookie配置"
        }
    except HTTPException:
        raise
    except Exception as e:
        logger.exception(f"设置Cookie失败: {e}")
        raise HTTPException(status_code=500, detail=str(e))


@router.post("/{crawler_id}/test", response_model=TestResult)
async def test_crawler(crawler_id: str):
    """测试爬虫连通性"""
    try:
        if crawler_id not in [c.value for c in CrawlerID]:
            raise HTTPException(status_code=404, detail=f"未知的爬虫: {crawler_id}")

        info = CRAWLER_INFO.get(crawler_id, {})
        url = info.get("url", "")

        if not url:
            return TestResult(
                crawler_id=crawler_id,
                success=False,
                message="该爬虫没有配置测试URL"
            )

        import time
        start_time = time.time()

        try:
            # 创建请求并应用自定义Cookie
            req = Request(use_scraper=info.get("use_scraper", False))
            crawler_enum = CrawlerID(crawler_id)

            # 应用自定义Cookie
            from avradar.web.base import apply_custom_cookies
            apply_custom_cookies(req, crawler_enum)

            # 发送测试请求
            resp = req.get(url)
            elapsed_ms = (time.time() - start_time) * 1000

            return TestResult(
                crawler_id=crawler_id,
                success=True,
                message=f"连接成功 (HTTP {resp.status_code})",
                response_time_ms=round(elapsed_ms, 2)
            )
        except Exception as e:
            elapsed_ms = (time.time() - start_time) * 1000
            return TestResult(
                crawler_id=crawler_id,
                success=False,
                message=f"连接失败: {str(e)}",
                response_time_ms=round(elapsed_ms, 2)
            )
    except HTTPException:
        raise
    except Exception as e:
        logger.exception(f"测试爬虫失败: {e}")
        raise HTTPException(status_code=500, detail=str(e))


@router.post("/test-all")
async def test_all_crawlers():
    """测试所有爬虫连通性"""
    results = []

    async def test_single(crawler_id: str):
        result = await test_crawler(crawler_id)
        return result

    # 并发测试所有爬虫
    tasks = [test_single(c.value) for c in CrawlerID]
    results = await asyncio.gather(*tasks)

    return {
        "success": True,
        "results": [r.model_dump() for r in results]
    }
