from argparse import ArgumentParser, RawTextHelpFormatter
from enum import Enum
from typing import Dict, List, Literal, Optional, TypeAlias, Union
from confz import BaseConfig, CLArgSource, EnvSource, FileSource
from pydantic import ByteSize, Field, NonNegativeInt, PositiveInt
from pydantic_extra_types.pendulum_dt import Duration
from pydantic_core import Url
from pathlib import Path

from avradar.utils.misc import resource_path

class Scanner(BaseConfig):
    ignored_id_pattern: List[str]
    input_directory: Path | None = None
    filename_extensions: List[str]
    ignored_folder_name_pattern: List[str]
    minimum_size: ByteSize
    skip_nfo_dir: bool
    manual: bool

class CrawlerID(str, Enum):
    airav = 'airav'
    avwiki = 'avwiki'
    dl_getchu = 'dl_getchu'
    fc2 = 'fc2'
    fc2ppvdb = 'fc2ppvdb'
    gyutto = 'gyutto'
    jav321 = 'jav321'
    javdb = 'javdb'
    mgstage = 'mgstage'
    missav = 'missav'
    netflav = 'netflav'
    prestige = 'prestige'


class CrawlerCookies(BaseConfig):
    cookies: Dict[str, str] = {}


class WebUIConfig(BaseConfig):
    host: str = "127.0.0.1"
    port: int = 8080
    auto_open_browser: bool = False
    token: str | None = None


class SchedulerConfig(BaseConfig):
    """定时扫描配置"""
    enabled: bool = False
    interval_minutes: int = 30
    retry_failed: bool = True

class RetentionConfig(BaseConfig):
    """定期清理（反向保留）配置"""
    enabled: bool = False
    retain_days: PositiveInt = 7

class Network(BaseConfig):
    proxy_server: Url | None
    retry: NonNegativeInt = 3
    timeout: Duration
    proxy_free: Dict[CrawlerID, Url]

class CrawlerSelect(BaseConfig):
    def items(self) -> List[tuple[str, list[CrawlerID]]]:
        return [
            ('normal', self.normal),
            ('fc2', self.fc2),
            ('cid', self.cid),
            ('getchu', self.getchu),
            ('gyutto', self.gyutto),
        ]

    def __getitem__(self, index) -> list[CrawlerID]:
        match index:
            case 'normal':
                return self.normal
            case 'fc2':
                return self.fc2
            case 'cid':
                return self.cid
            case 'getchu':
                return self.getchu
            case 'gyutto':
                return self.gyutto
        raise Exception("Unknown crawler type")

    normal: list[CrawlerID]
    fc2: list[CrawlerID]
    cid: list[CrawlerID]
    getchu: list[CrawlerID]
    gyutto: list[CrawlerID]

class MovieInfoField(str, Enum):
    dvdid = 'dvdid'
    cid = 'cid'
    url = 'url'
    plot = 'plot'
    cover = 'cover'
    big_cover = 'big_cover'
    genre = 'genre'
    genre_id = 'genre_id'
    genre_norm = 'genre_norm'
    score = 'score'
    title = 'title'
    ori_title = 'ori_title'
    magnet = 'magnet'
    serial = 'serial'
    actress = 'actress'
    actress_pics = 'actress_pics'
    director = 'director'
    duration = 'duration'
    producer = 'producer'
    publisher = 'publisher'
    uncensored = 'uncensored'
    publish_date = 'publish_date'
    preview_pics = 'preview_pics'
    preview_video = 'preview_video'

class UseJavDBCover(str, Enum):
    yes = "yes"
    no = "no"
    fallback = "fallback"

class Crawler(BaseConfig):
    selection: CrawlerSelect
    required_keys: list[MovieInfoField]
    # 必填字段集齐后提前收工，不再等待其余爬虫（详见 parallel_crawler）
    early_exit: bool = True
    hardworking: bool
    respect_site_avid: bool
    sleep_after_scraping: Duration
    use_javdb_cover: UseJavDBCover
    normalize_actress_name: bool

class MovieDefault(BaseConfig):
    title: str
    actress: str
    series: str
    director: str
    producer: str
    publisher: str

class PathSummarize(BaseConfig):
    output_folder_pattern: str
    basename_pattern: str
    length_maximum: PositiveInt
    length_by_byte: bool
    max_actress_count: PositiveInt = 10
    hard_link: bool
    name_max_length: PositiveInt = 255  # 单个文件名/目录名的最大长度（字节），默认255适配大多数Linux文件系统
    transfer_subtitles: bool = True  # 整理影片时一并转移配套的外挂字幕

class TitleSummarize(BaseConfig):
    remove_trailing_actor_name: bool

class NFOSummarize(BaseConfig):
    basename_pattern: str
    title_pattern: str
    custom_genres_fields: list[str]
    custom_tags_fields: list[str]

class ExtraFanartSummarize(BaseConfig):
    enabled: bool
    scrap_interval: Duration

class SlimefaceEngine(BaseConfig):
    name: Literal['slimeface']

class CoverCrop(BaseConfig):
  engine: SlimefaceEngine | None
  on_id_pattern: list[str]

class CoverSummarize(BaseConfig):
    basename_pattern: str
    highres: bool
    add_label: bool
    crop: CoverCrop

class FanartSummarize(BaseConfig):
    basename_pattern: str

class Summarizer(BaseConfig):
    default: MovieDefault
    censor_options_representation: list[str]
    title: TitleSummarize
    move_files: bool = True
    path: PathSummarize
    nfo: NFOSummarize
    cover: CoverSummarize
    fanart: FanartSummarize
    extra_fanarts: ExtraFanartSummarize

class BaiduTranslateEngine(BaseConfig):
    name: Literal['baidu']
    app_id: str
    api_key: str

class BingTranslateEngine(BaseConfig):
    name: Literal['bing']
    api_key: str

class ClaudeTranslateEngine(BaseConfig):
    name: Literal['claude']
    api_key: str
    model: str = 'claude-haiku-4-5'

class OpenAITranslateEngine(BaseConfig):
    name: Literal['openai']
    url: Url
    api_key: str
    model: str

class GoogleTranslateEngine(BaseConfig):
    name: Literal['google']

TranslateEngine: TypeAlias = Union[
        BaiduTranslateEngine,
        BingTranslateEngine,
        ClaudeTranslateEngine,
        OpenAITranslateEngine,
        GoogleTranslateEngine,
        None]

class TranslateField(BaseConfig):
    title: bool
    plot: bool

class Translator(BaseConfig):
    engine: TranslateEngine = Field(..., discriminator='name')
    fields: TranslateField

class Other(BaseConfig):
    interactive: bool
    check_update: bool
    auto_update: bool

def get_config_source():
    import os
    parser = ArgumentParser(prog='AVRadar', description='多源AV元数据刮削器', formatter_class=RawTextHelpFormatter)
    parser.add_argument('-c', '--config', help='使用指定的配置文件')
    args, _ = parser.parse_known_args()
    sources = []
    # 优先级: 命令行参数 > AVRADAR_CONFIG 环境变量 > Docker默认路径 > 默认路径
    if args.config is None:
        args.config = os.environ.get('AVRADAR_CONFIG') or os.environ.get('JAVSP_CONFIG')
        if args.config is None:
            # Docker 环境下默认使用 /app/config/config.yml
            if os.path.exists('/.dockerenv') or os.path.exists('/app/config'):
                args.config = '/app/config/config.yml'
            else:
                args.config = resource_path('config.yml')
    sources.append(FileSource(file=args.config))
    # nested_separator='__'：使 AVRADAR_WEBUI__HOST=0.0.0.0 之类的嵌套环境变量
    # 覆盖真正生效（confz 默认以 '.' 为分隔符，'__' 形式此前被静默忽略）
    sources.append(EnvSource(prefix='AVRADAR_', allow_all=True, nested_separator='__'))
    sources.append(CLArgSource(prefix='o'))
    return sources

class Cfg(BaseConfig):
    scanner: Scanner
    network: Network
    crawler: Crawler
    summarizer: Summarizer
    translator: Translator
    other: Other
    webui: WebUIConfig = WebUIConfig()
    scheduler: SchedulerConfig = SchedulerConfig()
    retention: RetentionConfig = RetentionConfig()
    crawler_cookies: Dict[CrawlerID, CrawlerCookies] = {}
    CONFIG_SOURCES=get_config_source()

    @classmethod
    def reload(cls):
        """重新加载配置（清除缓存并重新获取配置源）"""
        cls.confz_instance = None
        cls.CONFIG_SOURCES = get_config_source()
        return cls()
