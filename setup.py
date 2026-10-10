import os
from typing import List, Tuple
from cx_Freeze import setup, Executable

# https://github.com/marcelotduarte/cx_Freeze/issues/1288
base = None

proj_root = os.path.abspath(os.path.dirname(__file__))


include_files: List[Tuple[str, str]] = [
    (f'{proj_root}/config.yml', 'config.yml'),
    (f'{proj_root}/data', 'data'),
    (f'{proj_root}/image', 'image')
]

includes = []

for file in os.listdir('avradar/web'):
    name, ext = os.path.splitext(file)
    if ext == '.py':
        includes.append('avradar.web.' + name)

packages = [ 
    'pendulum' # pydantic_extra_types depends on pendulum
]

build_exe = {
    'include_files': include_files,
    'includes': includes,
    'excludes': ['unittest'],
    'packages': packages,
}

avradar = Executable(
    './avradar/__main__.py',
    target_name='AVRadar',
    base=base,
    icon='./image/avradar.ico',
)

setup(
    name='AVRadar',
    options = {'build_exe': build_exe},
    executables=[avradar]
)

