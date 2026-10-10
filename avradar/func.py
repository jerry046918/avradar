"""业务逻辑所需的或有一定通用性的函数"""
# 为了降低耦合度，也避免功能复杂后可能出现的循环导入的问题，这里尽量不导入项目内部的模块
# 如果需要获得配置信息，也应当由外部模块将配置项的值以参数的形式传入
import os
import sys
import time
import shutil
import logging
import platform
from datetime import datetime
from packaging import version
from colorama import Style
from pathlib import Path
import importlib.metadata as meta

# 判断系统是否可以使用tk
USE_GUI = True
try:
    from tkinter import filedialog, Tk
except ImportError:
    USE_GUI = False

from avradar.web.base import request_get
from avradar.utils.misc import resource_path

from avradar.prompt import prompt

__all__ = ['select_folder', 'get_scan_dir', 'shutdown', 'CLEAR_LINE', 'check_update']


CLEAR_LINE = '\r\x1b[K'
logger = logging.getLogger(__name__)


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
        # 自动更新已移除：下载-执行链路缺乏完整性校验（sha256/签名），
        # AVRadar 的更新方式是重新构建镜像/exe（见 tools/release_image.sh）


if __name__ == "__main__":
    setattr(sys, 'avradar_version', 'v0')  # kept for backward compat
    check_update()
