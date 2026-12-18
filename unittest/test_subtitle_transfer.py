"""外挂字幕随影片转移的离线测试（find_subtitle_files / Movie.rename_files / 配置模板）"""
import os
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from avradar.utils.fs import SUBTITLE_EXTENSIONS, find_subtitle_files


def _touch(path, data=b'x'):
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_bytes(data)
    return str(path)


def test_find_matches_same_name_and_tagged(tmp_path):
    _touch(tmp_path / 'ABC-123.mp4')
    _touch(tmp_path / 'ABC-123.srt')
    _touch(tmp_path / 'ABC-123.chs.srt')
    _touch(tmp_path / 'ABC-123.eng.forced.ass')
    assert find_subtitle_files(str(tmp_path / 'ABC-123.mp4')) == [
        (str(tmp_path / 'ABC-123.chs.srt'), '.chs'),
        (str(tmp_path / 'ABC-123.eng.forced.ass'), '.eng.forced'),
        (str(tmp_path / 'ABC-123.srt'), ''),
    ]


def test_find_is_case_insensitive_and_keeps_tag_case(tmp_path):
    _touch(tmp_path / 'abc-123.mp4')
    _touch(tmp_path / 'ABC-123.CHS.SRT')
    _touch(tmp_path / 'Abc-123.Vtt')
    assert find_subtitle_files(str(tmp_path / 'abc-123.mp4')) == [
        (str(tmp_path / 'ABC-123.CHS.SRT'), '.CHS'),
        (str(tmp_path / 'Abc-123.Vtt'), ''),
    ]


def test_find_ignores_unrelated_files(tmp_path):
    _touch(tmp_path / 'ABC-123.mp4')
    _touch(tmp_path / 'ABC-123.txt')          # 非字幕格式
    _touch(tmp_path / 'ABC-1234.srt')         # 前缀相近的另一个文件名
    _touch(tmp_path / 'ABC-123-extra.srt')    # 连字符接续，不是 "视频名." 开头
    assert find_subtitle_files(str(tmp_path / 'ABC-123.mp4')) == []


def test_find_only_looks_in_video_folder(tmp_path):
    _touch(tmp_path / 'Subs' / 'ABC-123.chs.srt')
    _touch(tmp_path / 'ABC-123.mp4')
    assert find_subtitle_files(str(tmp_path / 'ABC-123.mp4')) == []


def test_find_recognizes_all_listed_extensions(tmp_path):
    video = _touch(tmp_path / 'ABC-123.mp4')
    for ext in sorted(SUBTITLE_EXTENSIONS):
        _touch(tmp_path / f'ABC-123{ext}')
    assert {os.path.splitext(p)[1] for p, _ in find_subtitle_files(video)} == set(SUBTITLE_EXTENSIONS)


def test_find_works_after_video_is_gone(tmp_path):
    """移动模式下视频已不在原目录：仍按原文件名在原目录里找"""
    sub = _touch(tmp_path / 'ABC-123.chs.srt')
    assert find_subtitle_files(str(tmp_path / 'ABC-123.mp4')) == [(sub, '.chs')]
