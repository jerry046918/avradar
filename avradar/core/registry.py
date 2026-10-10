"""按配置导入爬虫模块（运行时 __import__，冻结打包需显式包含）"""
import logging

from avradar.config import Cfg

logger = logging.getLogger('main')  # 沿用重构前的日志通道名，保持日志输出不变


def import_crawlers():
    """按配置文件的抓取器顺序将该字段转换为抓取器的函数列表"""
    unknown_mods = []
    for _, mods in Cfg().crawler.selection.items():
        valid_mods = []
        for name in mods:
            try:
                # CrawlerID 继承自 str，可以直接拼接
                import_name = 'avradar.web.' + name
                __import__(import_name)
                valid_mods.append(import_name)  # 抓取器有效: 使用完整模块路径，便于程序实际使用
            except ModuleNotFoundError:
                unknown_mods.append(str(name))       # 抓取器无效: 仅使用模块名，便于显示
            except ImportError as e:
                logger.warning(f'导入爬虫模块失败: {name}, 错误: {e}')
    if unknown_mods:
        logger.warning('配置的抓取器无效: ' + ', '.join(unknown_mods))
