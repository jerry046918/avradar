"""文件删除与输出目录定位的安全助手（API 层共享）"""
import os
import re
import pathlib
from typing import List

from avradar.config import Cfg


def _output_root() -> str:
    """解析输出根目录：取 output_folder_pattern 中第一个模板变量之前的静态前缀"""
    try:
        cfg = Cfg()
        pattern = str(cfg.summarizer.path.output_folder_pattern)
        static_prefix = re.split(r'\{[^}]+\}', pattern)[0]
        return os.path.normpath(static_prefix)
    except Exception:
        return ''


def _delete_allowed_roots() -> list:
    """允许删除操作发生的根目录集合（输入目录、媒体目录、输出根）"""
    roots = []
    try:
        cfg = Cfg()
        if cfg.scanner.input_directory:
            roots.append(str(cfg.scanner.input_directory))
    except Exception:
        pass
    roots.append(os.environ.get('AVRADAR_MEDIA_DIR') or os.environ.get('JAVSP_MEDIA_DIR', '/app/media'))
    output_root = _output_root()
    if output_root:
        roots.append(output_root)
    allowed = []
    for r in roots:
        try:
            resolved = str(pathlib.Path(os.path.abspath(r)).resolve())
            # 排除根目录/当前目录这类过宽的边界
            if resolved not in ('', '/', '\\') and len(pathlib.PurePath(resolved).parts) > 1:
                allowed.append(resolved)
        except Exception:
            continue
    return allowed


def _within_any_root(path: str, roots: list) -> bool:
    """判断路径是否位于任一允许的根目录内（根与路径都解析后比较）"""
    try:
        p = pathlib.Path(os.path.abspath(path)).resolve()
    except Exception:
        return False
    for r in roots:
        try:
            p.relative_to(pathlib.Path(os.path.abspath(r)).resolve())
        except ValueError:
            continue
        return True
    return False


def _is_safe_to_delete_dir(path: str) -> bool:
    """验证路径是否安全删除：绝对路径、组件数>1、且位于允许的根目录内"""
    if not path or not os.path.isabs(path):
        return False
    parts = pathlib.PurePath(path).parts
    if len(parts) <= 1:
        return False
    return _within_any_root(path, _delete_allowed_roots())


def _cleanup_empty_parents(deleted_path: str):
    """递归删除空的父目录，直到输出根目录为止"""
    output_root = _output_root()
    if not output_root:
        return

    if not output_root or not os.path.isdir(output_root):
        return

    parent = os.path.dirname(os.path.normpath(deleted_path))
    while parent and parent != output_root and parent.startswith(output_root):
        try:
            if not os.path.isdir(parent):
                break
            if os.listdir(parent):
                break
            os.rmdir(parent)
            parent = os.path.dirname(parent)
        except OSError:
            break


def _find_output_dir_by_hardlink(source_files: List[str], output_root: str) -> str:
    """通过硬链追踪查找输出目录：在 output_root 下搜索与源文件共享 inode 的文件"""
    # 找到第一个仍然存在的源文件
    source = ""
    for f in source_files:
        if os.path.isfile(f):
            source = f
            break
    if not source:
        return ""

    for dirpath, dirnames, filenames in os.walk(output_root):
        for fname in filenames:
            fpath = os.path.join(dirpath, fname)
            try:
                if os.path.samefile(source, fpath):
                    return dirpath
            except OSError:
                continue
    return ""


def _find_output_dir_by_template(num: str, pattern: str) -> str:
    """通过模板路径重建查找输出目录"""
    candidate = pattern.replace("{num}", num)
    if "{" not in candidate:
        return candidate if os.path.isdir(candidate) else ""

    import re
    static_prefix = re.split(r"\{[^}]+\}", pattern)[0]
    output_root = os.path.normpath(static_prefix)
    if not os.path.isdir(output_root):
        return ""

    for dirpath, dirnames, filenames in os.walk(output_root):
        dirname = os.path.basename(dirpath)
        if dirname.startswith(num) or f"{num}.nfo" in filenames:
            return dirpath
    return ""
