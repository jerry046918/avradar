"""测试默认配置：未显式指定 AVRADAR_CONFIG 时使用仓库内的部署模板 data/config.yml"""
import os
from pathlib import Path

os.environ.setdefault(
    'AVRADAR_CONFIG',
    str(Path(__file__).parent.parent / 'data' / 'config.yml'),
)
