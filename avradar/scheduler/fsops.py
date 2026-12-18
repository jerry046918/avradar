"""文件删除与输出目录定位的安全助手（scheduler 包内共享：API 路由与定期清理）"""
import os
import re
import shutil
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


def _is_safe_to_delete_dir(path: str, roots: list = None) -> bool:
    """验证路径是否安全删除：绝对路径、组件数>1、且位于允许的根目录内"""
    if not path or not os.path.isabs(path):
        return False
    parts = pathlib.PurePath(path).parts
    if len(parts) <= 1:
        return False
    return _within_any_root(path, roots if roots is not None else _delete_allowed_roots())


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


def _collect_file_stats(paths) -> tuple:
    """收集仍存在的文件路径与按 (st_dev, st_ino) 去重后的总大小（硬链只计一次）"""
    total = 0
    seen = set()
    existing = []
    for p in paths:
        try:
            st = os.stat(p)
        except OSError:
            continue
        existing.append(p)
        key = (st.st_dev, st.st_ino)
        if key not in seen:
            seen.add(key)
            total += st.st_size
    return existing, total


def _cleanup_empty_source_dirs(deleted_files, input_dir: str = None):
    """删除源文件后回收变空的父目录链（上界=输入目录，不含输入目录本身）。

    源文件常以"每部一个下载目录"落在输入目录内，只删文件会留空壳。
    input_dir 缺省读配置的 scanner.input_directory；解析失败一律不动。
    """
    if not deleted_files:
        return
    if not input_dir:
        try:
            cfg = Cfg()
            input_dir = str(cfg.scanner.input_directory) if cfg.scanner.input_directory else ''
        except Exception:
            return
    if not input_dir:
        return
    try:
        boundary = str(pathlib.Path(os.path.abspath(input_dir)).resolve())
    except Exception:
        return
    if not os.path.isdir(boundary):
        return
    for f in deleted_files:
        try:
            cur = str(pathlib.Path(os.path.abspath(os.path.dirname(f))).resolve())
        except Exception:
            continue
        while cur != boundary and _within_any_root(cur, [boundary]):
            try:
                if not os.path.isdir(cur):
                    break
                if os.listdir(cur):
                    break
                os.rmdir(cur)
                cur = os.path.dirname(cur)
            except OSError:
                break


def delete_record_files(record, allowed_roots: list = None, input_dir: str = None) -> dict:
    """删除单条记录的源文件与输出目录（手动批量删除与定期清理共用）。

    返回 {deleted_files, deleted_dir, freed_bytes, warnings}；freed_bytes 为删除前
    统计（含被跳过路径的近似值），越界/失败只记警告不抛异常。
    源侧与输出侧都会回收变空的父目录（输出侧上界=输出根，源侧上界=输入目录）。
    """
    roots = allowed_roots if allowed_roots is not None else _delete_allowed_roots()
    deleted_files = []
    deleted_dir = ''
    warnings = []

    out_dir = getattr(record, 'output_dir', '') or ''
    source_files = list(record.files) + list(getattr(record, 'subtitle_files', None) or [])
    candidates = []
    if out_dir and os.path.isdir(out_dir):
        for dirpath, _, filenames in os.walk(out_dir):
            candidates.extend(os.path.join(dirpath, fn) for fn in filenames)
    candidates.extend(source_files)
    _, freed_bytes = _collect_file_stats(candidates)

    if out_dir:
        if _is_safe_to_delete_dir(out_dir, roots) and os.path.isdir(out_dir):
            try:
                shutil.rmtree(out_dir)
                deleted_dir = out_dir
                _cleanup_empty_parents(out_dir)
            except Exception as e:
                warnings.append(f"删除输出目录失败: {e}")
        elif os.path.isdir(out_dir):
            warnings.append(f"输出目录路径不安全，跳过: {out_dir}")

    for f in source_files:
        if not os.path.isfile(f):
            continue
        if not _within_any_root(f, roots):
            warnings.append(f"源文件不在允许的目录内，跳过: {f}")
            continue
        try:
            os.remove(f)
            deleted_files.append(f)
        except Exception as e:
            warnings.append(f"删除源文件失败 {f}: {e}")

    if deleted_files:
        _cleanup_empty_source_dirs(deleted_files, input_dir=input_dir)

    return {
        "deleted_files": deleted_files,
        "deleted_dir": deleted_dir,
        "freed_bytes": freed_bytes,
        "warnings": warnings,
    }
