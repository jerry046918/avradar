"""AVRadar CLI 交互层：终端副作用（print 劫持/tqdm/pretty_errors）、用户交互与程序入口"""
import inspect
import logging
import importlib.metadata as meta
import os
import platform
import shutil
import sys
import time
from datetime import datetime
from pathlib import Path

import colorama
import pretty_errors
from pydantic import ValidationError
from colorama import Fore, Style
from packaging import version

from avradar.config import Cfg
from avradar.datatype import Movie
from avradar.core import run_normal_mode, import_crawlers, ensure_alias_map_loaded
from avradar.scanner import scan_movies
from avradar.utils.misc import resource_path
from avradar.web.base import request_get

logger = logging.getLogger('main')

# 判断系统是否可以使用tk
USE_GUI = True
try:
    from tkinter import filedialog, Tk
except ImportError:
    USE_GUI = False


builtin_print = print


def _install_tqdm_print():
    """将内置print重定向到tqdm.write，避免普通输出与进度条相互错乱（仅CLI入口安装）"""
    import tqdm
    def flex_print(*args, **kwargs):
        try:
            tqdm.tqdm.write(*args, **kwargs)
        except Exception:
            builtin_print(*args, **kwargs)
    inspect.builtins.print = flex_print


class TqdmOut:
    """用于将logging的stream输出重定向到tqdm"""
    @classmethod
    def write(cls, s, file=None, nolock=False):
        import tqdm
        tqdm.tqdm.write(s, file=file, end='', nolock=nolock)


def setup_cli_output():
    """安装 CLI 终端输出环境：UTF-8 stdout、pretty_errors、tqdm 兼容的 print/logging"""
    sys.stdout.reconfigure(encoding='utf-8')
    pretty_errors.configure(display_link=True)
    root_logger = logging.getLogger()
    for handler in root_logger.handlers:
        if type(handler) == logging.StreamHandler:
            handler.stream = TqdmOut
    _install_tqdm_print()


CLEAR_LINE = '\r\x1b[K'


def select_folder(default_dir=''):
    """使用文件对话框提示用户选择一个文件夹"""
    if not USE_GUI:
        logger.error("无法打开窗口，请通过命令行的方式输入扫描路径")
        exit(1)
    window = Tk()
    window.withdraw()
    window.iconbitmap(resource_path('image/avradar.ico'))
    path = filedialog.askdirectory(initialdir=default_dir)
    if path != '':
        return os.path.normpath(path)


def get_scan_dir(cfg_scan_dir: Path | None) -> str | None:
    """综合命令参数、配置文件等信息，返回要扫描影片的文件夹"""
    # 目前config模块负责处理来自命令行和来自文件的配置，cfg_scan_dir已经是综合了这两处后得到的结果
    if cfg_scan_dir:
        if cfg_scan_dir.exists():
            return str(cfg_scan_dir)
        else:
            logger.error(f"配置的待整理文件夹无效：'{cfg_scan_dir}'")
    else:
        if platform.system().lower() == 'windows':
            print('请选择要整理的文件夹：', end='')
            root = select_folder()
        else:
            root = prompt('请选择要整理的文件夹路径，必须是绝对路径: ', "要整理的文件夹")
        print(root)
        return root


def shutdown(timeout=120):
    """关闭计算机"""
    try:
        for i in reversed(range(timeout)):
            print(CLEAR_LINE + f"AVRadar整理完成，将在 {i} 秒后关机。按'Ctrl+C'取消", end='')
            time.sleep(1)
        logger.info('整理完成，自动关机')
        #TODO: 当前仅支持Windows平台
        import subprocess
        subprocess.run(['shutdown', '/s'], shell=False, check=False)
    except KeyboardInterrupt:
        return


def utc2local(utc_str):
    """将UTC时间转换为本地时间"""
    # python不支持 ISO-8601 中的Z后缀
    now = time.time()
    offset = datetime.fromtimestamp(now) - datetime.utcfromtimestamp(now)
    utc_str = utc_str.replace('Z', '+00:00')
    utc_time = datetime.fromisoformat(utc_str)
    local_time = utc_time + offset
    return local_time


def get_actual_width(mix_str: str) -> int:
    """给定一个中英混合的字符串，返回实际的显示宽度"""
    width = len(mix_str)
    for c in mix_str:
        if u'\u4e00' <= c <= u'\u9fa5':
            width += 1
    return width


def align_center(mix_str: str, total_width: int) -> str:
    """给定一个中英混合的字符串，根据其实际显示宽度中心对齐"""
    actual_width = get_actual_width(mix_str)
    add_space = int((total_width - actual_width) / 2)
    aligned_str = ' ' * add_space + mix_str
    return aligned_str


def check_update(allow_check=True, auto_update=True):
    """检查版本更新"""

    def print_header(title, info=[]):
        title_width = max([get_actual_width(i) for i in title])
        if info:
            info_width = max([get_actual_width(i) for i in info])
        else:
            info_width = 0
        terminal_width = shutil.get_terminal_size().columns
        display_width = min(max(title_width, info_width) + 6, terminal_width)
        print('=' * display_width)
        for line in title:
            print(align_center(line, display_width))
        if info:
            print('-' * display_width)
            for line in info:
                print(line)
        print('=' * display_width)
        print('')

    # 从已安装的包元数据读取版本；直接从源码运行（未 pip install）时容错跳过版本检查
    try:
        local_version = meta.version('avradar')
    except meta.PackageNotFoundError:
        return
    # 检查更新
    if allow_check:
        api_url = 'https://api.github.com/repos/jerry046918/avradar/releases/latest'
        release_url = 'https://github.com/jerry046918/avradar/releases/latest'
        print('正在检查更新...', end='')
        try:
            data = request_get(api_url, timeout=3).json()
            latest_version = data['tag_name']
            release_time = utc2local(data['published_at'])
            release_date = release_time.isoformat().split('T')[0]
            if version.parse(local_version) < version.parse(latest_version):
                update_status = 'new_version'
            else:
                update_status = 'already_latest'
        except Exception as e:
            logger.debug('检查版本更新时出错: ' + repr(e))
            update_status = 'fail_to_check'
    else:
        update_status = 'disallow'
    # 根据检查更新的情况输出软件版本信息和更新信息
    print(CLEAR_LINE, end='')
    if update_status == 'disallow':
        title = f'AVRadar: {local_version}'
        print_header([title])
    elif update_status == 'already_latest':
        title = f'AVRadar: {local_version} (已是最新版)'
        print_header([title])
    elif update_status == 'fail_to_check':
        titles = [f'AVRadar: {local_version}']
        info = ['检查更新失败，请前往以下地址查看最新版本:', '  '+release_url]
        print_header(titles, info)
    elif update_status == 'new_version':
        titles = [f'AVRadar: {local_version}']
        titles.append(f'↓ 有新版本可下载: {latest_version} ↓')
        titles.append(release_url)
        # 提取changelog消息
        try:
            enable_msg_head = True
            lines = data['body'].splitlines()
            changelog = [f'更新时间: {release_date}']
            for line in lines:
                if line.startswith('## '):
                    enable_msg_head = False
                    changelog.append(Style.BRIGHT + line[3:] + Style.RESET_ALL)
                elif line.startswith('- '):
                    enable_msg_head = False
                    changelog.append(line)
                elif enable_msg_head:
                    changelog.append(line)
            print_header(titles, changelog)
        except:
            print_header(titles)


def prompt(message: str, what: str) -> str:
    if Cfg().other.interactive:
        return input(message)
    else:
        print(f"缺少{what}")
        exit(1)


def review_movie_id(all_movies, root):
    """人工检查每一部影片的番号"""
    count = len(all_movies)
    logger.info('进入手动模式检查番号: ')
    for i, movie in enumerate(all_movies, start=1):
        id = repr(movie)[7:-2]
        print(f'[{i}/{count}]\t{Fore.LIGHTMAGENTA_EX}{id}{Style.RESET_ALL}, 对应文件:')
        relpaths = [os.path.relpath(i, root) for i in movie.files]
        print('\n'.join(['  '+i for i in relpaths]))
        s = prompt("回车确认当前番号，或直接输入更正后的番号（如'ABC-123'或'cid:sqte00300'）", "更正后的番号")
        if not s:
            logger.info(f"已确认影片番号: {','.join(relpaths)}: {id}")
        else:
            s = s.strip()
            s_lc = s.lower()
            if s_lc.startswith(('cid:', 'cid=')):
                new_movie = Movie(cid=s_lc[4:])
                new_movie.data_src = 'cid'
                new_movie.files = movie.files
            elif s_lc.startswith('fc2'):
                new_movie = Movie(s)
                new_movie.data_src = 'fc2'
                new_movie.files = movie.files
            else:
                new_movie = Movie(s)
                new_movie.data_src = 'normal'
                new_movie.files = movie.files
            all_movies[i-1] = new_movie
            new_id = repr(new_movie)[7:-2]
            logger.info(f"已更正影片番号: {','.join(relpaths)}: {id} -> {new_id}")
        print()


def error_exit(success, err_info):
    """检查业务逻辑是否成功完成，如果失败则报错退出程序"""
    if not success:
        logger.error(err_info)
        sys.exit(1)


def entry():
    setup_cli_output()
    try:
        Cfg()
    except ValidationError as e:
        print(e.errors())
        exit(1)

    # 统一版本来源：已安装包元数据（源码直跑时容错跳过），供日志横幅与检查更新共用
    import importlib.metadata as importlib_metadata
    try:
        setattr(sys, 'avradar_version', importlib_metadata.version('avradar'))
    except importlib_metadata.PackageNotFoundError:
        pass

    ensure_alias_map_loaded()
    colorama.init(autoreset=True)

    # 检查更新
    version_info = 'AVRadar ' + getattr(sys, 'avradar_version', '未知版本/从代码运行')
    logger.debug(version_info.center(60, '='))
    check_update(Cfg().other.check_update, Cfg().other.auto_update)
    root = get_scan_dir(Cfg().scanner.input_directory)
    error_exit(root, '未选择要扫描的文件夹')
    # 导入抓取器，必须在chdir之前
    import_crawlers()
    os.chdir(root)

    print('扫描影片文件...')
    recognized = scan_movies(root)
    movie_count = len(recognized)
    recognize_fail = []
    error_exit(movie_count, '未找到影片文件')
    logger.info(f'扫描影片文件：共找到 {movie_count} 部影片')
    if Cfg().scanner.manual:
        review_movie_id(recognized, root)
    run_normal_mode(recognized + recognize_fail)

    sys.exit(0)

if __name__ == "__main__":
    entry()
