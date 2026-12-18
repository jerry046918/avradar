"""delete_record_files 共享删除核心的离线测试（tmp_path 真文件）"""
import os
import sys
from pathlib import Path
from types import SimpleNamespace

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from avradar.scheduler.fsops import delete_record_files


def _record(files, output_dir=''):
    return SimpleNamespace(files=list(files), output_dir=output_dir)


def _touch(path, size=100):
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_bytes(b'x' * size)
    return str(path)


def test_deletes_source_and_output_inside_roots(tmp_path):
    src = _touch(tmp_path / 'input' / 'a.mp4', 500)
    out_dir = tmp_path / 'output' / 'X-1'
    _touch(out_dir / 'X-1.mp4', 500)
    _touch(out_dir / 'X-1.nfo', 10)
    result = delete_record_files(_record([src], str(out_dir)), allowed_roots=[str(tmp_path)])
    assert result['deleted_files'] == [src]
    assert result['deleted_dir'] == str(out_dir)
    assert result['freed_bytes'] == 1010 and result['warnings'] == []
    assert not os.path.exists(src) and not os.path.exists(out_dir)


def test_unsafe_output_dir_skipped(tmp_path, tmp_path_factory):
    outside = tmp_path_factory.mktemp('outside')
    out_dir = outside / 'evil'
    _touch(out_dir / 'x.mp4')
    src = _touch(tmp_path / 'input' / 'a.mp4')
    result = delete_record_files(_record([src], str(out_dir)), allowed_roots=[str(tmp_path)])
    assert result['deleted_dir'] == ''
    assert any('不安全' in w for w in result['warnings'])
    assert os.path.isdir(out_dir)      # 未被删
    assert result['deleted_files'] == [src]   # 源文件照常删


def test_source_outside_roots_skipped_with_warning(tmp_path, tmp_path_factory):
    outside = tmp_path_factory.mktemp('outside2')
    src_out = _touch(outside / 'b.mp4')
    result = delete_record_files(_record([src_out]), allowed_roots=[str(tmp_path)])
    assert result['deleted_files'] == []
    assert any('不在允许的目录内' in w for w in result['warnings'])
    assert os.path.isfile(src_out)


def test_freed_bytes_dedupes_hardlink(tmp_path):
    src = _touch(tmp_path / 'input' / 'a.mp4', 700)
    out_dir = tmp_path / 'output' / 'X-2'
    out_dir.mkdir(parents=True)
    os.link(src, out_dir / 'X-2.mp4')      # 同 inode：只应计一次
    result = delete_record_files(_record([src], str(out_dir)), allowed_roots=[str(tmp_path)])
    assert result['freed_bytes'] == 700
    # rmtree 已删掉硬链一侧，源文件 os.remove 成功（硬链计数归零才真正释放）
    assert result['deleted_files'] == [src]


def test_missing_files_are_silently_ignored(tmp_path):
    result = delete_record_files(
        _record([str(tmp_path / 'gone.mp4')], str(tmp_path / 'no-such-dir')),
        allowed_roots=[str(tmp_path)])
    assert result['deleted_files'] == [] and result['deleted_dir'] == ''
    assert result['freed_bytes'] == 0 and result['warnings'] == []


def test_source_empty_parent_dirs_reclaimed(tmp_path):
    """删除源文件后回收其空父目录（上界=输入目录；边界本身与非空兄弟不动）"""
    from avradar.scheduler import fsops
    inp = tmp_path / 'inbox'
    movie_dir = inp / 'DASS-1'
    movie_dir.mkdir(parents=True)
    src = movie_dir / 'a.mp4'
    src.write_bytes(b'x' * 50)
    keep = inp / 'keep.mp4'
    keep.write_bytes(b'y')
    result = fsops.delete_record_files(
        _record([str(src)]),
        allowed_roots=[str(tmp_path)], input_dir=str(inp))
    assert result['deleted_files'] == [str(src)]
    assert not movie_dir.exists()            # 空壳已回收
    assert inp.is_dir() and keep.exists()    # 输入目录本身与非空兄弟保留


def test_source_dirs_not_reclaimed_outside_boundary(tmp_path):
    """源目录不在输入目录边界内时不回收"""
    from avradar.scheduler import fsops
    d = tmp_path / 'elsewhere' / 'm'
    d.mkdir(parents=True)
    src = d / 'b.mp4'
    src.write_bytes(b'x')
    fsops.delete_record_files(
        _record([str(src)]),
        allowed_roots=[str(tmp_path)], input_dir=str(tmp_path / 'inbox'))
    assert d.is_dir() and d.exists()         # 边界外原样保留


def test_source_subtitles_deleted_with_record(tmp_path):
    """硬链接模式下留在输入目录的源字幕随记录一并删除；同 inode 只计一次；空目录照常回收"""
    from avradar.scheduler import fsops
    inp = tmp_path / 'inbox'
    src = _touch(inp / 'ABC-123' / 'ABC-123.mp4', 500)
    srt = _touch(inp / 'ABC-123' / 'ABC-123.chs.srt', 30)
    out_dir = tmp_path / 'output' / 'ABC-123'
    out_dir.mkdir(parents=True)
    os.link(src, out_dir / 'ABC-123.mp4')
    os.link(srt, out_dir / 'ABC-123.chs.srt')
    record = SimpleNamespace(files=[src], output_dir=str(out_dir), subtitle_files=[srt])
    result = fsops.delete_record_files(record, allowed_roots=[str(tmp_path)], input_dir=str(inp))
    assert result['deleted_files'] == [src, srt]
    assert result['freed_bytes'] == 530
    assert not os.path.exists(srt) and not inp.joinpath('ABC-123').exists()


def test_missing_or_foreign_subtitle_sources_are_tolerated(tmp_path, tmp_path_factory):
    """源字幕已不存在 → 静默忽略；不在允许目录内 → 记警告且不删除"""
    outside = tmp_path_factory.mktemp('outside3')
    foreign = _touch(outside / 'ABC-123.chs.srt')
    src = _touch(tmp_path / 'input' / 'ABC-123.mp4')
    record = SimpleNamespace(files=[src], output_dir='',
                             subtitle_files=[str(tmp_path / 'gone.srt'), foreign])
    result = delete_record_files(record, allowed_roots=[str(tmp_path)])
    assert result['deleted_files'] == [src]
    assert os.path.isfile(foreign)
    assert any(foreign in w for w in result['warnings'])
