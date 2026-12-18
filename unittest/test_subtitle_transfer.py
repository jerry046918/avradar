"""外挂字幕随影片转移的离线测试（find_subtitle_files / Movie.rename_files / 配置模板）"""
import os
import sys
from pathlib import Path

import logging
from types import SimpleNamespace

import pytest
from avradar import datatype
from avradar.datatype import Movie

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from avradar.utils.fs import SUBTITLE_EXTENSIONS, find_subtitle_files


@pytest.fixture(autouse=True)
def _run_on_tmp_drive(tmp_path, monkeypatch):
    """move_file 记日志时用 os.path.relpath，而它无法跨盘符计算相对路径
    （pytest 的 tmp_path 在 C:，仓库工作目录在 D:）；把工作目录切到 tmp_path
    所在盘，保证 rename_files 的日志路径计算可用"""
    monkeypatch.chdir(tmp_path)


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


def test_find_ignores_directories_with_subtitle_names(tmp_path):
    _touch(tmp_path / 'ABC-123.mp4')
    (tmp_path / 'ABC-123.chs.srt').mkdir()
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


def _cfg(monkeypatch, transfer=True):
    """替换 datatype 命名空间里的 Cfg：只提供 rename_files 用到的 path 配置"""
    cfg = SimpleNamespace(summarizer=SimpleNamespace(
        path=SimpleNamespace(transfer_subtitles=transfer)))
    monkeypatch.setattr(datatype, 'Cfg', lambda: cfg)


def _movie(tmp_path, videos):
    """videos: [(源文件名, 内容)]；返回 (movie, 源目录 Path, 输出目录 Path)

    videos 里既有影片也有字幕，但只有影片文件能进 movie.files（字幕由
    rename_files 通过 find_subtitle_files 自行发现），否则会被当作分片
    """
    src = tmp_path / 'in'
    for name, data in videos:
        _touch(src / name, data)
    out = tmp_path / 'out' / 'X'
    out.mkdir(parents=True)
    movie = Movie('ABC-123')
    movie.files = [str(src / name) for name, _ in videos
                   if os.path.splitext(name)[1].lower() == '.mp4']
    movie.save_dir = str(out)
    movie.basename = 'ABC-123'
    return movie, src, out


def test_transfer_subtitles_defaults_to_true():
    """配置文件缺这一项时视为开启"""
    from avradar.config import PathSummarize
    path = PathSummarize(output_folder_pattern='output/{num}', basename_pattern='{num}',
                         length_maximum=200, length_by_byte=False, hard_link=False)
    assert path.transfer_subtitles is True


def test_hardlink_mode_links_subtitles_under_new_names(tmp_path, monkeypatch):
    _cfg(monkeypatch)
    movie, src, out = _movie(tmp_path, [
        ('ABC-123.mp4', b'v'), ('ABC-123.chs.srt', b's'), ('ABC-123.ass', b'a')])
    movie.rename_files(use_hardlink=True)
    assert sorted(os.listdir(out)) == ['ABC-123.ass', 'ABC-123.chs.srt', 'ABC-123.mp4']
    assert os.path.samefile(src / 'ABC-123.chs.srt', out / 'ABC-123.chs.srt')
    assert os.path.samefile(src / 'ABC-123.ass', out / 'ABC-123.ass')
    assert movie.subtitle_files == [str(src / 'ABC-123.ass'), str(src / 'ABC-123.chs.srt')]
    assert movie.new_paths == [str(out / 'ABC-123.mp4')]


def test_move_mode_moves_subtitles_and_removes_empty_source_dir(tmp_path, monkeypatch):
    _cfg(monkeypatch)
    movie, src, out = _movie(tmp_path, [('ABC-123.mp4', b'v'), ('ABC-123.chs.srt', b's')])
    movie.rename_files()
    assert (out / 'ABC-123.chs.srt').read_bytes() == b's'
    assert not src.exists()
    assert movie.subtitle_files == [str(src / 'ABC-123.chs.srt')]


@pytest.mark.parametrize('slices', [('CD1', 'CD2'), ('1', '2')])
def test_multipart_parts_match_their_own_subtitles(tmp_path, monkeypatch, slices):
    _cfg(monkeypatch)
    a, b = slices
    sep = '-' if a.startswith('CD') else '.'
    movie, src, out = _movie(tmp_path, [
        (f'ABC-123{sep}{a}.mp4', b'1'), (f'ABC-123{sep}{b}.mp4', b'2'),
        (f'ABC-123{sep}{a}.chs.srt', b's1'), (f'ABC-123{sep}{b}.srt', b's2')])
    movie.rename_files(use_hardlink=True)
    assert sorted(os.listdir(out)) == [
        'ABC-123-CD1.chs.srt', 'ABC-123-CD1.mp4', 'ABC-123-CD2.mp4', 'ABC-123-CD2.srt']
    assert (out / 'ABC-123-CD1.chs.srt').read_bytes() == b's1'
    assert (out / 'ABC-123-CD2.srt').read_bytes() == b's2'


def test_existing_subtitle_target_is_kept(tmp_path, monkeypatch):
    _cfg(monkeypatch)
    movie, src, out = _movie(tmp_path, [('ABC-123.mp4', b'v'), ('ABC-123.chs.srt', b'new')])
    _touch(out / 'ABC-123.chs.srt', b'old')
    movie.rename_files(use_hardlink=True)
    assert (out / 'ABC-123.chs.srt').read_bytes() == b'old'
    assert (src / 'ABC-123.chs.srt').read_bytes() == b'new'      # 源字幕留在原位
    assert movie.subtitle_files == []


def test_subtitle_failure_is_only_a_warning(tmp_path, monkeypatch, caplog):
    _cfg(monkeypatch)
    movie, src, out = _movie(tmp_path, [
        ('ABC-123.mp4', b'v'), ('ABC-123.ass', b'a'), ('ABC-123.chs.srt', b's')])
    real_link = os.link

    def flaky_link(src_path, dst_path):
        if src_path.endswith('.srt'):
            raise OSError(18, 'Invalid cross-device link')
        real_link(src_path, dst_path)

    monkeypatch.setattr(os, 'link', flaky_link)
    with caplog.at_level(logging.WARNING, logger='avradar.datatype'):
        movie.rename_files(use_hardlink=True)
    assert (out / 'ABC-123.mp4').exists()                         # 影片照常成功
    assert (src / 'ABC-123.chs.srt').read_bytes() == b's'        # 失败的字幕留在原位
    assert (out / 'ABC-123.ass').exists()                         # 其余字幕照常转移
    assert movie.subtitle_files == [str(src / 'ABC-123.ass')]
    assert any(r.levelno == logging.WARNING and 'ABC-123.chs.srt' in r.getMessage()
               for r in caplog.records)


def test_subtitle_discovery_error_is_only_a_warning(tmp_path, monkeypatch, caplog):
    """字幕目录读取失败不能把已转移的影片判为失败"""
    _cfg(monkeypatch)
    movie, src, out = _movie(tmp_path, [('ABC-123.mp4', b'v'), ('ABC-123.chs.srt', b's')])
    real_listdir = os.listdir
    raised = []

    def flaky_listdir(path='.'):
        if str(path) == str(src) and not raised:
            raised.append(path)
            raise PermissionError(13, 'Permission denied')
        return real_listdir(path)

    monkeypatch.setattr(os, 'listdir', flaky_listdir)
    with caplog.at_level(logging.WARNING, logger='avradar.datatype'):
        movie.rename_files(use_hardlink=True)
    assert (out / 'ABC-123.mp4').exists()
    assert movie.subtitle_files == []
    assert any(r.levelno == logging.WARNING and str(src / 'ABC-123.mp4') in r.getMessage()
               for r in caplog.records)


def test_existing_video_target_leaves_subtitles_untouched(tmp_path, monkeypatch):
    _cfg(monkeypatch)
    movie, src, out = _movie(tmp_path, [('ABC-123.mp4', b'v'), ('ABC-123.chs.srt', b's')])
    _touch(out / 'ABC-123.mp4', b'old')
    with pytest.raises(FileExistsError):
        movie.rename_files(use_hardlink=True)
    assert (src / 'ABC-123.chs.srt').exists()
    assert not (out / 'ABC-123.chs.srt').exists()
    assert movie.subtitle_files == []


def test_switch_off_leaves_subtitles_alone(tmp_path, monkeypatch):
    _cfg(monkeypatch, transfer=False)
    movie, src, out = _movie(tmp_path, [('ABC-123.mp4', b'v'), ('ABC-123.chs.srt', b's')])
    movie.rename_files()
    assert (src / 'ABC-123.chs.srt').exists() and src.is_dir()
    assert os.listdir(out) == ['ABC-123.mp4']
    assert movie.subtitle_files == []


def test_transferred_subtitle_sources_flow_to_history_and_deletion(tmp_path, monkeypatch):
    """链路：rename_files → movie_complete 事件 → 历史记录 → 删除记录时源字幕一并清除"""
    from avradar.core.progress import CallbackProgress
    from avradar.scheduler import fsops
    from avradar.scheduler.history import ScanHistory, classify_progress_event, record_outcome

    _cfg(monkeypatch)
    monkeypatch.setattr(fsops, 'Cfg',
                        lambda: SimpleNamespace(scanner=SimpleNamespace(input_directory=None)))
    movie, src, out = _movie(tmp_path, [('ABC-123.mp4', b'v'), ('ABC-123.chs.srt', b's')])
    history = ScanHistory(history_file=str(tmp_path / 'history.json'))
    history.add_pending('ABC-123', None, movie.files)

    events = []
    hook = CallbackProgress(lambda data: events.append(data))
    movie.rename_files(use_hardlink=True)
    hook.movie_complete(movie, 'ABC-123', success=True, save_dir=movie.save_dir)
    hook.close()
    record_outcome(history, classify_progress_event(events[0]))
    assert history.records['ABC-123'].subtitle_files == [str(src / 'ABC-123.chs.srt')]

    result = fsops.delete_record_files(history.records['ABC-123'], allowed_roots=[str(tmp_path)])
    assert result['deleted_files'] == [str(src / 'ABC-123.mp4'), str(src / 'ABC-123.chs.srt')]
    assert not (src / 'ABC-123.chs.srt').exists() and not out.exists()


def test_config_templates_list_the_switch():
    """两份 YAML 模板都列出开关；默认配置模板的 {media_dir} 令牌仍恰好出现一次"""
    import yaml
    root = Path(__file__).resolve().parents[1]
    for name in ('data/config.yml', 'data/config.default.yml'):
        text = (root / name).read_text(encoding='utf-8')
        assert yaml.safe_load(text)['summarizer']['path']['transfer_subtitles'] is True
    assert (root / 'data' / 'config.default.yml').read_text(encoding='utf-8').count('{media_dir}') == 1
