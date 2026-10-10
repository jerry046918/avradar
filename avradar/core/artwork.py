"""封面下载与海报处理（裁剪/角标）"""
import os
import re
import time
import logging
from functools import cache

import requests
from PIL import Image

from avradar.config import Cfg
from avradar.datatype import Movie
from avradar.cropper import get_cropper
from avradar.utils.images import add_label_to_poster, LabelPostion, valid_pic, get_pic_size
from avradar.utils.fs import get_fmt_size
from avradar.utils.misc import resource_path
from avradar.web.base import download

logger = logging.getLogger('main')  # 沿用重构前的日志通道名，保持日志输出不变


@cache
def _subtitle_mark():
    return Image.open(os.path.abspath(resource_path('image/sub_mark.png')))


@cache
def _uncensored_mark():
    return Image.open(os.path.abspath(resource_path('image/unc_mark.png')))


def process_poster(movie: Movie):
    def should_use_ai_crop_match(label):
        for r in Cfg().summarizer.cover.crop.on_id_pattern:
            if re.match(r, label):
                return True
        return False
    crop_engine = None
    if (movie.info.uncensored or
       movie.data_src == 'fc2' or
       should_use_ai_crop_match(movie.info.label.upper())):
        crop_engine = Cfg().summarizer.cover.crop.engine
    cropper = get_cropper(crop_engine)
    fanart_image = Image.open(movie.fanart_file)
    fanart_cropped = cropper.crop(fanart_image)

    if Cfg().summarizer.cover.add_label:
        if movie.hard_sub:
            fanart_cropped = add_label_to_poster(fanart_cropped, _subtitle_mark(), LabelPostion.BOTTOM_RIGHT)
        if movie.uncensored:
            fanart_cropped = add_label_to_poster(fanart_cropped, _uncensored_mark(), LabelPostion.BOTTOM_LEFT)
    fanart_cropped.save(movie.poster_file)


def download_cover(covers, fanart_path, big_covers=[]):
    """下载封面图片"""
    # 优先下载高清封面
    for url in big_covers:
        pic_path = get_pic_path(fanart_path, url)
        for _ in range(Cfg().network.retry):
            try:
                info = download(url, pic_path)
                if valid_pic(pic_path):
                    filesize = get_fmt_size(pic_path)
                    width, height = get_pic_size(pic_path)
                    elapsed = time.strftime("%M:%S", time.gmtime(info['elapsed']))
                    speed = get_fmt_size(info['rate']) + '/s'
                    logger.info(f"已下载高清封面: {width}x{height}, {filesize} [{elapsed}, {speed}]")
                    return (url, pic_path)
            except requests.exceptions.HTTPError:
                # HTTPError通常说明猜测的高清封面地址实际不可用，因此不再重试
                break
    # 如果没有高清封面或高清封面下载失败
    for url in covers:
        pic_path = get_pic_path(fanart_path, url)
        for _ in range(Cfg().network.retry):
            try:
                download(url, pic_path)
                if valid_pic(pic_path):
                    logger.debug(f"已下载封面: '{url}'")
                    return (url, pic_path)
                else:
                    logger.debug(f"图片无效或已损坏: '{url}'，尝试更换下载地址")
                    break
            except Exception as e:
                logger.debug(e, exc_info=True)
    logger.error("下载封面图片失败")
    logger.debug('big_covers:'+str(big_covers) + ', covers'+str(covers))
    return None


def get_pic_path(fanart_path, url):
    fanart_base = os.path.splitext(fanart_path)[0]
    pic_extend = url.split('.')[-1]
    # 判断 url 是否带？后面的参数
    if '?' in pic_extend:
        pic_extend = pic_extend.split('?')[0]
    # 扩展名白名单：站点返回的 URL 不可信，防止构造写往 save_dir 之外的路径
    if pic_extend.lower() not in ('jpg', 'jpeg', 'png', 'webp', 'gif'):
        pic_extend = 'jpg'
    pic_path = fanart_base + "." + pic_extend
    return pic_path
