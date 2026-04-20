"""文件系统浏览相关的 API 路由"""
import os
import logging
from pathlib import Path
from typing import List, Optional
from fastapi import APIRouter, HTTPException
from pydantic import BaseModel

logger = logging.getLogger(__name__)
router = APIRouter()

# 默认媒体目录
DEFAULT_MEDIA_DIR = os.environ.get('JAVSP_MEDIA_DIR', '/app/media')


class DirectoryInfo(BaseModel):
    """目录信息"""
    path: str
    name: str
    is_dir: bool = True


class BrowseResult(BaseModel):
    """浏览结果"""
    current_path: str
    parent_path: Optional[str] = None
    directories: List[DirectoryInfo] = []


@router.get("/browse")
async def browse_directory(path: Optional[str] = None):
    """浏览目录，返回子目录列表"""
    try:
        # 确定要浏览的目录
        if path:
            target_path = Path(path).resolve()
        else:
            # 默认从媒体目录开始
            target_path = Path(DEFAULT_MEDIA_DIR).resolve()
            # 如果媒体目录不存在，创建它
            if not target_path.exists():
                target_path.mkdir(parents=True, exist_ok=True)

        # 安全检查：确保路径存在且是目录
        if not target_path.exists():
            raise HTTPException(status_code=404, detail=f"目录不存在: {path}")

        if not target_path.is_dir():
            raise HTTPException(status_code=400, detail=f"不是有效的目录: {path}")

        # 获取子目录
        directories = []
        try:
            for item in sorted(target_path.iterdir()):
                if item.is_dir() and not item.name.startswith('.'):
                    directories.append(DirectoryInfo(
                        path=str(item),
                        name=item.name
                    ))
        except PermissionError:
            raise HTTPException(status_code=403, detail=f"没有权限访问目录: {target_path}")

        # 确定父目录（但不允许浏览到媒体目录之上）
        parent_path = None
        media_root = Path(DEFAULT_MEDIA_DIR).resolve()
        if target_path.parent != target_path and target_path != media_root:
            parent_path = str(target_path.parent)

        return BrowseResult(
            current_path=str(target_path),
            parent_path=parent_path,
            directories=directories
        )

    except HTTPException:
        raise
    except Exception as e:
        logger.exception(f"浏览目录失败: {e}")
        raise HTTPException(status_code=500, detail=str(e))


@router.get("/media-dir")
async def get_media_directory():
    """获取媒体根目录"""
    media_dir = Path(DEFAULT_MEDIA_DIR)

    # 确保媒体目录存在
    if not media_dir.exists():
        media_dir.mkdir(parents=True, exist_ok=True)

    # 列出媒体目录下的所有子目录
    subdirs = []
    if media_dir.exists():
        for item in sorted(media_dir.iterdir()):
            if item.is_dir() and not item.name.startswith('.'):
                subdirs.append({
                    "path": str(item),
                    "name": item.name
                })

    return {
        "success": True,
        "media_dir": str(media_dir),
        "subdirectories": subdirs
    }


@router.post("/create-folder")
async def create_folder(path: str):
    """创建文件夹"""
    try:
        target_path = Path(path)

        # 安全检查：确保路径在媒体目录内
        media_root = Path(DEFAULT_MEDIA_DIR).resolve()
        try:
            target_path.resolve().relative_to(media_root)
        except ValueError:
            raise HTTPException(status_code=403, detail="只能在媒体目录内创建文件夹")

        target_path.mkdir(parents=True, exist_ok=True)
        logger.info(f"已创建目录: {target_path}")

        return {
            "success": True,
            "message": "目录已创建",
            "path": str(target_path)
        }
    except HTTPException:
        raise
    except Exception as e:
        logger.exception(f"创建目录失败: {e}")
        raise HTTPException(status_code=500, detail=str(e))


@router.get("/list")
async def list_directory(path: str):
    """列出目录内容（包括文件）"""
    try:
        target_path = Path(path).resolve()

        if not target_path.exists():
            raise HTTPException(status_code=404, detail=f"目录不存在: {path}")

        if not target_path.is_dir():
            raise HTTPException(status_code=400, detail=f"不是有效的目录: {path}")

        items = []
        try:
            for item in sorted(target_path.iterdir()):
                if item.name.startswith('.'):
                    continue
                items.append({
                    "path": str(item),
                    "name": item.name,
                    "is_dir": item.is_dir(),
                    "size": item.stat().st_size if item.is_file() else None
                })
        except PermissionError:
            raise HTTPException(status_code=403, detail=f"没有权限访问目录: {target_path}")

        # 确定父目录（不超出媒体目录）
        parent_path = None
        media_root = Path(DEFAULT_MEDIA_DIR).resolve()
        if target_path.parent != target_path and target_path != media_root:
            parent_path = str(target_path.parent)

        return {
            "success": True,
            "current_path": str(target_path),
            "parent_path": parent_path,
            "items": items
        }

    except HTTPException:
        raise
    except Exception as e:
        logger.exception(f"列出目录失败: {e}")
        raise HTTPException(status_code=500, detail=str(e))
