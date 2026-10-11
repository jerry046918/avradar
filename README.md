![AVRadar](./image/avradar.svg)

# AVRadar

**汇总多站点数据的 AV 元数据刮削器，内置 WebUI**

从影片文件名中提取番号，并行抓取多个站点的元数据，按数据源优先级聚合，为 Emby / Jellyfin / Kodi 等媒体库生成 NFO 与封面海报，并按可配置的命名规则整理影片文件。

> 本项目最初来自 [JavSP](https://github.com/Yuukiy/JavSP)。在沿用其 GPL-3.0 许可的前提下，抓取源、配置体系与功能已经过全面重写，并新增了 WebUI，与原项目不再保持兼容。

## 功能

- 番号自动识别（普通番号 / FC2 / cid / getchu / gyutto 等特殊格式），支持影片分片
- 多站点并行抓取，按数据源优先级聚合数据
- 生成 NFO、高清封面、海报（含基于 AI 人体分析的非常规封面裁剪）
- 标题与简介翻译（google / bing / baidu / openai / claude）
- 移动或硬链接方式整理文件，命名模板可配置
- **WebUI**：扫描与刮削任务管理、实时进度（WebSocket）、配置在线编辑、爬虫连通性测试、定时扫描与失败重试
- Docker 一键部署

## 快速开始

```bash
uv sync

# WebUI（默认 http://localhost:8080）
uv run server

# 或 CLI
uv run avradar
```

Docker 部署：

```bash
docker compose up -d
```

## 配置

编辑 `config.yml` 选择数据源、命名模板、翻译引擎等（各项均有注释说明），也可在 WebUI 中在线修改。部分数据源所在域名被墙，需在 `network.proxy_server` 配置代理（Docker 部署可用环境变量 `AVRADAR_NETWORK__PROXY_SERVER`，如指向宿主机 Clash）。

## 测试

```bash
# 测试依赖（pytest 等在 dev extra 中，裸 uv sync 不含）
uv sync --extra dev

# 离线单测（与 CI 一致）
uv run pytest unittest/ -m "not online and not exe"

# 在线爬虫结构测试（需网络；部分数据源需代理）
uv run pytest unittest/test_crawler_structure.py

# 前端 yaml.js 行为锚点测试（需 Node >= 22）
node unittest/js/yaml.test.mjs
```

## 许可

GPL-3.0（继承自原项目）。本软件仅供学习与技术交流使用，请遵守当地法律法规，禁止商用。
