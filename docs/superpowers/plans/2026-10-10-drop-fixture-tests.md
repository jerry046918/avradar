# 废除 fixture 式爬虫测试，改用无 fixture 在线结构测试 — 实施计划

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** 删除 fixture 快照对比测试方案（81 个 JSON + test_crawlers.py + conftest.py + 相关死代码/CI），代之以一个输出零敏感内容的在线结构测试，消除仓库里最大宗、最常被 review/diff/CI 日志波及的敏感资产。

**Architecture:** 新测试 `unittest/test_crawler_structure.py` 用静态参数表（爬虫, 已验证番号, cid/dvdid, 额外必填字段）驱动，动态 `__import__('avradar.web.'+name)` 调 `parse_clean_data or parse_data`，只断言字段存在/非空，**失败信息只含爬虫名/番号/字段名/类型，绝不含字段值**。环境性失败（SiteBlocked/CredentialError/网络层 RequestException）skip，业务性失败（MovieNotFoundError 等）fail。pytest 加 `online`/`exe` marker，CI 改跑 `-m "not online and not exe"` 的全量离线套件。

**Tech Stack:** pytest 8.x（pyproject `[tool.pytest.ini_options]` 新增 markers）、GitHub Actions YAML、现有 avradar.web 动态导入模式（同 `diagnose_live_scraping.py:38-49`）。

---

## Context（为什么做）

1. **敏感内容反复进对话/日志**：fixture JSON 存原始日文标题/标签/演员名。review diff、pytest 失败输出（裸 assert 会 repr 字段值）、CI 的 `--showlocals`（`test-web-funcs.yml:25` 会把 `local_vars`/`online_vars` 两个完整 dict 打进日志）、对比失败时自动 `online.dump()` 覆写 fixture——四个泄漏口都挂在这套方案上。
2. **方案本身不划算**：在线快照对活站点假失败率高（站点改版→人工刷 fixture，工作区现挂 10 个被自动覆写的 fixture）；死站 fixture 在 CI 里每周撞墙；双空格文件名的 fixture 从未被收集（覆盖率是假的）。
3. 用户已批准方向：放弃该方案，替代为「离线桩测试（已有，另行按需扩容）+ 无 fixture 在线结构测试 + 开发期双源比对/冒烟（已有 diagnose 脚本）」。

**git 纪律（全程适用）**：用户工作区有未提交自有改动（`avradar/__main__.py`、`avradar/web/*.py` 等）——**绝不 `git add -A`**，每次只 add 本任务明确列出的文件。提交信息末尾加 `Co-Authored-By: Claude Code <noreply@anthropic.com>`。

**敏感纪律（全程适用）**：本计划及所有执行日志中不得出现任何 fixture 字段值原文；番号、爬虫名、字段名可以。

---

## File Structure（改动地图）

| 动作 | 文件 | 说明 |
|---|---|---|
| 新建 | `unittest/test_crawler_structure.py` | 在线结构测试（唯一新代码） |
| 修改 | `pyproject.toml` | 加 `[tool.pytest.ini_options]` markers |
| 修改 | `unittest/test_proxyfree.py` | 模块级 `pytestmark = pytest.mark.online` |
| 修改 | `unittest/test_exe.py` | 模块级 `pytestmark = [pytest.mark.online, pytest.mark.exe]` |
| 删除 | `unittest/test_crawlers.py`、`unittest/conftest.py`、`unittest/data/`（81 个 JSON）、`tools/call_crawler.py` | 旧方案本体（conftest 全文件均为其专用，已核实无他者依赖） |
| 删除 | `.github/workflows/test-web-funcs.yml` | 唯一跑 test_crawlers 的 CI；test_proxyfree 归入离线 CI 的 online 排除集（proxyfree.py 死域清算是另一个待办） |
| 修改 | `.github/workflows/test-basic-funcs.yml` | 三条显式 pytest 行改为 `-m "not online and not exe"` 全量离线 |
| 修改 | `avradar/datatype.py` | 删 `from_file` 参数、`load()`、`dump()`（删测试后零调用者；dump 是 fixture 写入机器） |
| 修改 | `avradar/nfo.py` | 删 `__main__` 演示块（硬编码 fixture 路径，本就失效） |
| 修改 | `CLAUDE.md` | L31-35 测试命令、L201 新增爬虫第 5 步 |
| 新建 | `docs/superpowers/plans/2026-10-10-drop-fixture-tests.md` | 本计划入库副本 |

---

### Task 1: pytest markers 配置 + 新在线结构测试

**Files:**
- Modify: `pyproject.toml`（`[project]` 段之后加）
- Modify: `unittest/test_proxyfree.py`、`unittest/test_exe.py`（各加模块级 pytestmark）
- Create: `unittest/test_crawler_structure.py`

- [ ] **Step 1: pyproject.toml 加 markers**

```toml
[tool.pytest.ini_options]
markers = [
    "online: 需要真实网络访问的测试（结构测试/免代理域名解析）",
    "exe: 需要本地 cx_Freeze 构建产物的端到端测试",
]
```

- [ ] **Step 2: 给既有联网/端到端测试打 marker**

两文件目前均未 import pytest，需先补 `import pytest`，再加模块级标记：

`unittest/test_proxyfree.py`：
```python
pytestmark = pytest.mark.online
```
`unittest/test_exe.py`：
```python
pytestmark = [pytest.mark.online, pytest.mark.exe]
```

- [ ] **Step 3: 写 `unittest/test_crawler_structure.py`（完整内容）**

```python
"""在线爬虫结构测试（无 fixture）。

对每个活爬虫抓一个已知番号，只断言必需字段存在/非空。
纪律：失败信息只含 爬虫名/番号/字段名/类型，绝不含字段值——
本仓库元数据字段多为敏感内容，禁止进 pytest 输出。
环境性失败（SiteBlocked/CredentialError/网络层 RequestException）skip；
业务性失败（MovieNotFoundError 等 CrawlerError）fail。
"""
import os
import sys
import logging

import pytest
import requests

file_dir = os.path.dirname(__file__)
sys.path.insert(0, os.path.abspath(os.path.join(file_dir, '..')))

from avradar.datatype import MovieInfo
from avradar.web.exceptions import SiteBlocked, CredentialError

logger = logging.getLogger(__name__)

pytestmark = pytest.mark.online

# (爬虫, 番号/cid, 构造方式, 额外必填字段)
# 通用必填: url, title, cover。番号均来自既有 fixture 文件名（已验证可抓）。
CASES = [
    ('jav321',    'IPX-177',        'dvdid', ('actress', 'publish_date')),
    ('airav',     'IPX-177',        'dvdid', ('actress',)),
    ('avwiki',    'SSIS-698',       'dvdid', ('actress',)),
    ('mgstage',   'ABP-647',        'dvdid', ('actress', 'publish_date')),
    ('prestige',  'ABP-647',        'dvdid', ('actress',)),
    ('fc2',       'FC2-718323',     'dvdid', ('actress',)),
    ('fc2ppvdb',  'FC2-718323',     'dvdid', ('actress',)),
    ('fanza',     'sqte00300',      'cid',   ('actress',)),
    ('dl_getchu', 'GETCHU-4041026', 'dvdid', ('actress',)),
    ('gyutto',    'GYUTTO-266923',  'dvdid', ('actress',)),
]


@pytest.mark.parametrize('crawler,avid,kind,extra', CASES,
                         ids=[f'{c[0]}:{c[1]}' for c in CASES])
def test_crawler_structure(crawler, avid, kind, extra):
    info = MovieInfo(cid=avid) if kind == 'cid' else MovieInfo(avid)
    __import__('avradar.web.' + crawler)
    mod = sys.modules['avradar.web.' + crawler]
    parse = getattr(mod, 'parse_clean_data', None) or mod.parse_data

    try:
        parse(info)
    except (SiteBlocked, CredentialError) as e:
        pytest.skip(f'{crawler}: 环境受限 ({type(e).__name__})')
    except requests.exceptions.RequestException as e:
        # ReadTimeout/ConnectionError/ProxyError 等：网络层问题一律 skip（报告中可见），
        # 爬虫逻辑问题（MovieNotFoundError 等 CrawlerError）不接——那是回归信号，要 fail
        pytest.skip(f'{crawler}: 网络异常 ({type(e).__name__})')

    for field in ('url', 'title', 'cover') + tuple(extra):
        value = getattr(info, field, None)
        assert (value is not None and value != '' and value != [] and value != {}), (
            f"{crawler} [{avid}] 字段 '{field}' 为空 (类型 {type(value).__name__})")
```

- [ ] **Step 4: 跑新测试，逐个调稳**

Run: `uv run pytest unittest/test_crawler_structure.py -v`
Expected: 10 个用例 pass 或 skip（环境受限的站点 skip）；不允许 fail。
调稳规则（只在这一步允许改 CASES 表）：
- `fc2ppvdb` 若 `FC2-718323` 报 MovieNotFoundError → 换 `FC2-10000`；仍不行则该行注释掉并在行尾注明原因（留待补号）
- 某站稳定填不出 `publish_date` → 从该行 extra 里去掉该字段（以首次实跑结果为准，以后这就是回归基线）
- mgstage/prestige 需要走根 `config.yml` 的代理配置（用户 Clash 7897），确认本机 config 可达后再跑

- [ ] **Step 5: 验证 marker 过滤生效**

Run: `uv run pytest unittest/ -m "not online and not exe" --collect-only -q | tail -5`
Expected: 收集列表里没有 test_crawler_structure / test_proxyfree / test_exe 的用例。

- [ ] **Step 6: 提交**

```bash
git add pyproject.toml unittest/test_proxyfree.py unittest/test_exe.py unittest/test_crawler_structure.py unittest/test_crawler_offline.py
git commit -m "test: add fixture-free online crawler structure test

只断言字段存在/非空，失败信息不含字段值，替代快照对比方案的第一步。
pyproject 增加 online/exe markers 用于离线 CI 过滤。
顺带提交既有的 test_crawler_offline.py（此前未跟踪）——Task 3 的 CI 全量
离线命令会跑到它，不入库则 CI 收益落空。"
```

---

### Task 2: 删除旧 fixture 方案

**Files:**
- Delete: `unittest/test_crawlers.py`、`unittest/conftest.py`、`unittest/data/`（81 JSON）、`tools/call_crawler.py`

- [ ] **Step 1: 确认无残余引用**

Run: `grep -rn "test_crawlers\|call_crawler" --include="*.py" --include="*.yml" --include="*.toml" avradar/ unittest/ tools/ .github/`
Expected: 命中仅限三类、全部在本次删除/修改范围内——`.github/workflows/test-web-funcs.yml`（Task 3 删）、`unittest/conftest.py`（注释里含该词，本任务下一步删）、`tools/call_crawler.py`（自身文件名，本任务下一步删）。CLAUDE.md 不在本 grep 范围（.md 不在 --include），由 Task 5 处理。

- [ ] **Step 2: 删除（10 个 fixture 有本地改动，需 -f；已有 patch 备份 + git 历史）**

```bash
git rm -f unittest/test_crawlers.py unittest/conftest.py tools/call_crawler.py
git rm -rf unittest/data
```

- [ ] **Step 3: 验证离线套件不受影响**

Run: `uv run pytest unittest/ -m "not online and not exe"`
Expected: 全 pass（与删除前基线一致；test_avid/test_file/test_func/test_lib/test_sanitize_page/test_jav321_offline/test_crawler_offline 均自带头部，不依赖 conftest）。

- [ ] **Step 4: 提交**

```bash
git commit -m "test: remove fixture-based crawler test scheme

81 个快照 JSON 是仓库敏感内容密度最高的资产，且对比失败会 repr 字段值、
CI --showlocals 打印完整 dict、失败自动 dump 覆写 fixture——四个泄漏口。
快照对活站点假失败率高、死站 fixture 持续撞墙，方案本身不划算。
替代: test_crawler_structure.py（Task 1）+ 离线桩测试 + diagnose 冒烟。"
```

---

### Task 3: CI 调整

**Files:**
- Delete: `.github/workflows/test-web-funcs.yml`
- Modify: `.github/workflows/test-basic-funcs.yml`

- [ ] **Step 1: 删除 test-web-funcs.yml**（`git rm .github/workflows/test-web-funcs.yml`）

- [ ] **Step 2: test-basic-funcs.yml 的三条显式 pytest 行（L41-46）合并为一行**

```yaml
- name: Run offline unit tests
  run: uv run pytest unittest/ -m "not online and not exe"
```
同时删掉该文件里如果存在的 `PYTEST_ADDOPTS` 类环境变量（不能带 `--showlocals`）。test-basic-funcs.yml 现无此变量则跳过。
收益：test_lib / test_sanitize_page / test_jav321_offline / test_crawler_offline 四个原本无 CI 覆盖的离线测试自动入 CI。

- [ ] **Step 3: 本地预演同款命令**

Run: `uv run pytest unittest/ -m "not online and not exe"`
Expected: 全 pass（与 Task 2 Step 3 相同）。

- [ ] **Step 4: 提交**

```bash
git add .github/workflows/test-basic-funcs.yml
git commit -m "ci: run full offline suite via markers; drop online workflow"
```

---

### Task 4: datatype.py / nfo.py 死代码清理

**Files:**
- Modify: `avradar/datatype.py`（删 `from_file` 参数及校验、`load()`、`dump()`）
- Modify: `avradar/nfo.py`（删 `__main__` 演示块）

- [ ] **Step 1: nfo.py 删除 `if __name__ == '__main__':` 演示块**（L120 附近，硬编码 fixture 路径 `from_file=...` 的那段，整块删）

- [ ] **Step 2: datatype.py 删三处**：`__init__` 签名里的 `from_file` keyword 参数及 docstring/arg_count 相关分支（L17/21/23/56-60）、`dump()`（L79-88）、`load()`（L90-97）

- [ ] **Step 3: 确认零残余引用**

Run: `grep -rn "from_file\|\.load(\|\.dump(" avradar/ unittest/ tools/ --include="*.py" | grep -v "json.dump\|json.load\|yaml.dump\|test_avid"`
Expected: 输出中仅剩 `avradar/image.py` 的 `img.load()`（PIL，无关，保留）；`json.load(...)`/`json.dump`/`yaml.dump`/`test_avid` 已被过滤器排除。不应出现任何 MovieInfo 相关命中。

- [ ] **Step 4: 跑离线套件 + 冒烟导入**

Run: `uv run pytest unittest/ -m "not online and not exe" && uv run python -c "from avradar.datatype import MovieInfo; m = MovieInfo('IPX-177'); print(m.dvdid)"`
Expected: 测试全 pass；输出 `IPX-177`。

- [ ] **Step 5: 提交**

```bash
git add avradar/datatype.py avradar/nfo.py
git commit -m "refactor: drop MovieInfo fixture I/O (from_file/load/dump)

fixture 方案废除后零调用者；dump() 正是快照写入机器，从生产数据类移除。"
```

---

### Task 5: CLAUDE.md 与计划入库

**Files:**
- Modify: `CLAUDE.md`（L31-35、L201）
- Create: `docs/superpowers/plans/2026-10-10-drop-fixture-tests.md`（本文件副本）

- [ ] **Step 1: CLAUDE.md「Build & Test」段替换测试命令**

```markdown
# Run all unit tests (includes online crawler structure test; needs network)
uv run pytest unittest/

# Run offline unit tests only (same as CI)
uv run pytest unittest/ -m "not online and not exe"

# Run online crawler structure test (single crawler via -k)
uv run pytest unittest/test_crawler_structure.py -k jav321
```
并删除 "uses JSON fixtures in unittest/data/" 与 `--only javbus` 两处描述。

- [ ] **Step 2: CLAUDE.md「Adding a New Crawler」第 5 步替换**

原 "Add test fixture JSON to `unittest/data/<avid> (<name>).json`" 改为：
"在 `unittest/test_crawler_structure.py` 的 CASES 表加一行（爬虫名, 已验证番号, dvdid/cid, 额外必填字段），跑 `uv run pytest unittest/test_crawler_structure.py -k <name>` 确认通过"

- [ ] **Step 3: 本计划文件复制到 `docs/superpowers/plans/2026-10-10-drop-fixture-tests.md`**

- [ ] **Step 4: 提交**

```bash
git add CLAUDE.md docs/superpowers/plans/2026-10-10-drop-fixture-tests.md
git commit -m "docs: update test workflow after fixture scheme removal"
```

---

### Task 6: memory 更新（不入 git）

- [ ] `avradar-crawler-dev-workflow.md`：四步验证流第 2 步「fixture 回归」改为「结构测试 `uv run pytest unittest/test_crawler_structure.py`」
- [ ] `avradar-sanitizer-usage-discipline.md`：补记 fixture 资产类已于 2026-10-10 整体移除，剩余敏感资产为 `data/genre_*.csv` 与本机 `map.txt`/`skeleton/`

---

## Verification（端到端验证）

1. `uv run pytest unittest/ -m "not online and not exe"` → 全 pass（离线层完整）
2. `uv run pytest unittest/test_crawler_structure.py -v` → 10 用例 pass/skip、0 fail（在线层完整）
3. `git status` → 只剩用户自有未提交改动（`avradar/__main__.py`、`avradar/web/{avsox,avwiki,javbus}.py`、diagnose 脚本、avradar-webui.tar、patch 备份），无本次任务遗漏文件
4. `grep -rn "unittest/data\|test_crawlers\|from_file" avradar/ tools/ .github/ CLAUDE.md --include="*" | grep -v docs/superpowers` → 零命中
5. 抽查 `git log --oneline -5` → 5 个提交（Task 1-5 各一个），信息含 Co-Authored-By 行

## Risks / Notes

- **fc2ppvdb 无已验证番号**（三处 selection 都有它但从未有 fixture）：Task 1 Step 4 现场调稳，实在不行注释该行留 TODO
- **javbus/javdb/javlib 不进结构测试**：用户网络环境不可达（2026-10 已用 mgstage/prestige/jav321/airav/avwiki 替换），测了只会常年 skip；将来网络恢复再加 CASES 行即可
- **test_crawler_offline.py**：此前未跟踪，已随 Task 1 提交入库；它测的 avsox/javbus 属另一桩「死爬虫清理」待办，届时随对应模块一起删
- **proxyfree.py / test_proxyfree.py**：死域名代码，属死爬虫清理待办，本计划只给它打 marker 不动逻辑
- 10 个被自动 dump 覆写过的 fixture 直接删除，内容已有 `user_uncommitted_backup_20261010.patch` + git 历史双备份
