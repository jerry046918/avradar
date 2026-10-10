"""CLI 终端副作用的安装契约（最终审查 Critical #1 的钉子）

- 导入零副作用（cli 模块 import 不劫持 print）——与 test_progress_events 的负向断言互补
- setup_cli_output() 真正安装副作用（正向断言）
- entry() 必须调用 setup_cli_output()（防"定义了但没人调"的回归）
"""
import builtins
import inspect
import sys
from pathlib import Path
sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

import avradar.cli as cli


def test_import_does_not_hijack_print():
    assert builtins.print is print


def test_setup_cli_output_installs_print_redirect_and_restores():
    orig = builtins.print
    try:
        cli.setup_cli_output()
        assert builtins.print is not orig, "setup 后 print 应被劫持为 tqdm 兼容版"
    finally:
        builtins.print = orig  # 恢复，避免影响同进程的其他测试


def test_entry_calls_setup_cli_output_first():
    src = inspect.getsource(cli.entry)
    body_first_stmts = [l.strip() for l in src.splitlines()[1:] if l.strip() and not l.strip().startswith(('#', '"', "'"))]
    assert body_first_stmts, "entry() 应有函数体"
    assert body_first_stmts[0] == 'setup_cli_output()', (
        f"entry() 第一条语句应为 setup_cli_output()，实际是: {body_first_stmts[0]!r}")
