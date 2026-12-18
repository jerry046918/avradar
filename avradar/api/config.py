"""配置相关的 API 路由"""
import os
import yaml
import logging
from typing import Optional
from fastapi import APIRouter, HTTPException
from pydantic import BaseModel

from avradar.config import Cfg
from avradar.utils.misc import resource_path

logger = logging.getLogger(__name__)
router = APIRouter()


def get_config_path() -> str:
    """获取配置文件路径，与环境变量和 entry() 函数保持一致"""
    config_path = os.environ.get('AVRADAR_CONFIG') or os.environ.get('JAVSP_CONFIG')
    if not config_path:
        # Docker 环境下默认使用 /app/config/config.yml
        if os.path.exists('/.dockerenv') or os.path.exists('/app/config'):
            config_path = '/app/config/config.yml'
        else:
            config_path = resource_path('config.yml')
    return config_path


class FolderConfig(BaseModel):
    input_directory: Optional[str] = None
    output_folder_pattern: Optional[str] = None


class ConfigResponse(BaseModel):
    success: bool
    config: dict
    message: str = ""


SECRET_PLACEHOLDER = "******"
_SECRET_KEYS = {'api_key', 'app_id', 'appid', 'app_secret', 'secret_key'}


def _mask_secrets(node):
    """递归脱敏：密钥类字段与 cookie 值替换为占位符（GET /api/config 响应用）"""
    if isinstance(node, dict):
        masked = {}
        for k, v in node.items():
            if k in _SECRET_KEYS and v:
                masked[k] = SECRET_PLACEHOLDER
            elif k == 'cookies' and isinstance(v, dict) and v:
                masked[k] = {name: SECRET_PLACEHOLDER for name in v}
            else:
                masked[k] = _mask_secrets(v)
        return masked
    if isinstance(node, list):
        return [_mask_secrets(i) for i in node]
    return node


def _strip_placeholders(node):
    """删除与脱敏占位符相同的值（PUT 回传时保持原值不变）"""
    if isinstance(node, dict):
        return {k: _strip_placeholders(v) for k, v in node.items()
                if v != SECRET_PLACEHOLDER}
    if isinstance(node, list):
        return [_strip_placeholders(i) for i in node if i != SECRET_PLACEHOLDER]
    return node


@router.get("")
async def get_config():
    """获取当前配置（敏感字段已脱敏）"""
    try:
        cfg = Cfg()
        config_dict = _mask_secrets(cfg.model_dump(mode='json'))
        return {
            "success": True,
            "config": config_dict
        }
    except Exception as e:
        logger.exception(f"获取配置失败: {e}")
        raise HTTPException(status_code=500, detail=str(e))


@router.put("")
async def update_config(config_data: dict):
    """更新配置"""
    try:
        # 这里我们只更新允许通过WebUI修改的配置项
        # 完整的配置验证由confz处理
        config_path = get_config_path()

        # 读取现有配置
        if os.path.exists(config_path):
            with open(config_path, 'r', encoding='utf-8') as f:
                existing_config = yaml.safe_load(f) or {}
        else:
            existing_config = {}

        # 深度合并配置
        def deep_merge(base, update):
            for key, value in update.items():
                if key in base and isinstance(base[key], dict) and isinstance(value, dict):
                    deep_merge(base[key], value)
                else:
                    base[key] = value

        merged_config = dict(existing_config)
        deep_merge(merged_config, _strip_placeholders(config_data))

        # 写盘前先过 schema 校验，杜绝一次错误提交把配置文件写坏
        try:
            from pydantic import ValidationError
            from avradar.config import Cfg as _Cfg
            _Cfg.model_validate(merged_config)
        except ValidationError as e:
            raise HTTPException(status_code=400, detail=f"配置校验失败，已拒绝写入: {e}")

        # 写回配置文件
        with open(config_path, 'w', encoding='utf-8') as f:
            yaml.dump(merged_config, f, allow_unicode=True, default_flow_style=False)

        # 清除配置单例缓存，强制下次调用Cfg()时重新加载
        Cfg.confz_instance = None

        return {
            "success": True,
            "message": "配置已更新并生效"
        }
    except HTTPException:
        raise
    except Exception as e:
        logger.exception(f"更新配置失败: {e}")
        raise HTTPException(status_code=500, detail=str(e))


@router.get("/folders")
async def get_folders():
    """获取目录配置"""
    try:
        cfg = Cfg()
        return {
            "success": True,
            "folders": {
                "input_directory": str(cfg.scanner.input_directory) if cfg.scanner.input_directory else None,
                "output_folder_pattern": cfg.summarizer.path.output_folder_pattern,
                "move_files": cfg.summarizer.move_files,
                "hard_link": cfg.summarizer.path.hard_link
            }
        }
    except Exception as e:
        logger.exception(f"获取目录配置失败: {e}")
        raise HTTPException(status_code=500, detail=str(e))


@router.put("/folders")
async def set_folders(folders: FolderConfig):
    """设置目录配置"""
    try:
        config_path = get_config_path()

        # 读取现有配置
        if os.path.exists(config_path):
            with open(config_path, 'r', encoding='utf-8') as f:
                existing_config = yaml.safe_load(f) or {}
        else:
            existing_config = {}

        # 更新目录配置
        if 'scanner' not in existing_config:
            existing_config['scanner'] = {}
        if 'summarizer' not in existing_config:
            existing_config['summarizer'] = {}
        if 'path' not in existing_config['summarizer']:
            existing_config['summarizer']['path'] = {}

        if folders.input_directory is not None:
            existing_config['scanner']['input_directory'] = folders.input_directory
        if folders.output_folder_pattern is not None:
            existing_config['summarizer']['path']['output_folder_pattern'] = folders.output_folder_pattern

        # 写回配置文件
        with open(config_path, 'w', encoding='utf-8') as f:
            yaml.dump(existing_config, f, allow_unicode=True, default_flow_style=False)

        # 清除配置单例缓存，强制下次调用Cfg()时重新加载
        Cfg.confz_instance = None

        return {
            "success": True,
            "message": "目录配置已更新并生效"
        }
    except Exception as e:
        logger.exception(f"设置目录配置失败: {e}")
        raise HTTPException(status_code=500, detail=str(e))


@router.post("/save")
async def save_config():
    """保存配置到文件"""
    try:
        # 配置已在update_config中保存，这里主要用于显式触发保存操作
        config_path = get_config_path()
        if os.path.exists(config_path):
            return {
                "success": True,
                "message": f"配置已保存到: {config_path}"
            }
        else:
            raise HTTPException(status_code=404, detail="配置文件不存在")
    except Exception as e:
        logger.exception(f"保存配置失败: {e}")
        raise HTTPException(status_code=500, detail=str(e))


@router.get("/template")
async def get_config_template():
    """获取配置模板"""
    template = """
# AVRadar 配置文件

scanner:
  input_directory: null  # 输入目录，null表示启动时选择
  filename_extensions:
    - mp4
    - avi
    - mkv
    - wmv
    - mov
    - flv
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
  proxy_server: null  # 代理服务器地址
  retry: 3
  timeout: PT30S  # ISO 8601 时长
  proxy_free: {}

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
  sleep_after_scraping: PT0S  # ISO 8601 时长
  use_javdb_cover: "fallback"
  normalize_actress_name: false

summarizer:
  move_files: true
  default:
    title: "未知影片"
    actress: "未知"
    series: "未知系列"
    director: "未知"
    producer: "未知制作商"
    publisher: "未知发行商"
  censor_options_representation:
    - "有码"
    - "无码"  # [0]=有码, [1]=无码
  path:
    output_folder_pattern: "output/{num}"
    basename_pattern: "{num}"
    length_maximum: 200
    length_by_byte: false
    max_actress_count: 10
    name_max_length: 255
    hard_link: false
    transfer_subtitles: true  # 整理影片时一并转移配套的外挂字幕
  title:
    remove_trailing_actor_name: false
  nfo:
    basename_pattern: "{num}"
    title_pattern: "{title}"
    custom_genres_fields: []
    custom_tags_fields: []
  cover:
    basename_pattern: "{num}"
    highres: true
    add_label: true
    crop:
      engine: null  # 人脸识别裁剪引擎，null=不裁剪
      on_id_pattern: []
  fanart:
    basename_pattern: "{num}-fanart"
  extra_fanarts:
    enabled: false
    scrap_interval: PT1S  # ISO 8601 时长

translator:
  engine: null  # 翻译引擎，null表示不翻译
  fields:
    title: true
    plot: true

other:
  interactive: false
  check_update: false
  auto_update: false

webui:
  host: "127.0.0.1"
  port: 8080
  auto_open_browser: false

crawler_cookies: {}
"""
    return {
        "success": True,
        "template": template.strip()
    }
