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
