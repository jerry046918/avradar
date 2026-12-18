"""文件系统相关的格式化工具"""
import os
from typing import List, Tuple

# 外挂字幕的扩展名（小写）
SUBTITLE_EXTENSIONS = frozenset({'.srt', '.ass', '.ssa', '.sub', '.idx', '.vtt', '.smi'})


def find_subtitle_files(video_path: str) -> List[Tuple[str, str]]:
    """查找视频同目录下的外挂字幕文件

    匹配规则（大小写不敏感，标签保留原大小写）：
    - ``视频名.srt``            -> 标记 ''
    - ``视频名.chs.srt``        -> 标记 '.chs'
    - ``视频名.eng.forced.ass`` -> 标记 '.eng.forced'
    只在视频所在目录查找；视频文件本身可以已不存在（移动模式）。

    Args:
        video_path (str): 视频文件路径

    Returns:
        List[Tuple[str, str]]: (字幕文件路径, 语言标签)，按文件名排序
    """
    folder = os.path.dirname(video_path)
    video_stem = os.path.splitext(os.path.basename(video_path))[0]
    stem_lower = video_stem.lower()
    results = []
    for name in os.listdir(folder or '.'):
        full_path = os.path.join(folder, name)
        if not os.path.isfile(full_path):
            continue
        stem, ext = os.path.splitext(name)
        if ext.lower() not in SUBTITLE_EXTENSIONS:
            continue
        if stem.lower() == stem_lower:
            tag = ''
        elif stem.lower().startswith(stem_lower + '.'):
            tag = stem[len(video_stem):]
        else:
            continue
        results.append((full_path, tag))
    results.sort(key=lambda item: item[0])
    return results


def get_fmt_size(file_or_size) -> str:
    """获取格式化后的文件大小

    Args:
        file_or_size (str or int): 文件路径或者文件大小

    Returns:
        str: e.g. 20.21 MiB
    """
    if isinstance(file_or_size, (int, float)):
        size = file_or_size
    else:
        size = os.path.getsize(file_or_size)
    for unit in ['','Ki','Mi','Gi','Ti']:
        # 1023.995: to avoid rounding bug when format str, e.g. 1048571 -> 1024.0 KiB
        if abs(size) < 1023.995:
            return f"{size:3.2f} {unit}B"
        size /= 1024.0
