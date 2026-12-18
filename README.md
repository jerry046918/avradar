![AVRadar](./image/avradar.svg)

# AVRadar

**汇总多站点数据的 AV 元数据刮削器，内置 WebUI**

从影片文件名中提取番号，并行抓取多个站点的元数据，按数据源优先级聚合，为 Emby / Jellyfin / Kodi 等媒体库生成 NFO 与封面海报，并按可配置的命名规则整理影片文件。

> 本项目最初来自 [JavSP](https://github.com/Yuukiy/JavSP)。在沿用其 GPL-3.0 许可的前提下，抓取源、配置体系与功能已经过全面重写，并新增了 WebUI，与原项目不再保持兼容。

## 功能

- 番号自动识别（普通番号 / FC2 / cid / getchu / gyutto 等特殊格式），支持影片分片
- 多站点并行抓取，按数据源优先级聚合数据；支持代理与多个数据源提前收工
- 生成 NFO、高清封面、海报（含基于 AI 人体分析的非常规封面裁剪）
- 整理影片文件（移动或硬链接），外挂字幕（同名字幕文件）随影片一并转移并重命名
- 标题与简介翻译（google / bing / baidu / openai / claude）
- **WebUI**：扫描与刮削任务管理、实时进度（WebSocket）、配置在线编辑、爬虫连通性测试、定时扫描与失败重试
- 影片库：收藏、定期清理（反向保留）、删除台账、磁盘占用统计
- Docker 一键部署，GitHub Container Registry 提供预构建镜像

## 支持的爬虫源

当前内置的元数据源如下（实现位于 `avradar/web/<标识>.py`；默认启用顺序见 `data/config.yml` 的 `crawler.selection`）：

| 爬虫标识 | 名称 | 适用类型 | 凭据 | 备注 |
| --- | --- | --- | --- | --- |
| `mgstage` | MGStage | normal | 内置 | 站点自带年龄验证，自动处理 |
| `prestige` | Prestige | normal | 内置 | 站点自带年龄验证，自动处理 |
| `jav321` | JAV321 | normal | 不需要 | |
| `airav` | Airav | normal | 不需要 | |
| `avwiki` | AVWiki | normal | 不需要 | |
| `missav` | MissAV | normal | 不需要 | 站点带 Cloudflare 挑战，爬虫已内置 TLS 指纹处理；部分网络环境需要代理 |
| `netflav` | Netflav | normal | 不需要 | |
| `fc2` | FC2 | fc2 | 不需要 | |
| `fc2ppvdb` | FC2PPVDB | fc2 | 不需要 | |
| `dl_getchu` | DL Getchu | getchu | 不需要 | |
| `gyutto` | Gyutto | gyutto / cid | 不需要 | 部分网络环境需要为站点配置特定地区的代理路由 |
| `javdb` | JavDB | normal（可选） | 需要登录 Cookie | 在 WebUI「爬虫」页填写 Cookie，或配置 `crawler_cookies.javdb` |

说明：

- `normal` / `fc2` / `cid` / `getchu` / `gyutto` 是番号路由类型，不同影片类型会使用 `crawler.selection` 中对应组的爬虫
- 列表顺序就是汇总优先级（同名段以靠前的源为准，其余源补缺）
- 部分源在特定网络环境下需要配置 `network.proxy_server`（或用环境变量 `AVRADAR_NETWORK__PROXY_SERVER` 注入）；可在 WebUI「爬虫」页一键测试各源连通性
- 外部站点可用性会随时间变化，爬虫清单与可用状态以 `avradar/config.py` 的 `CrawlerID` 及 `avradar/api/crawlers.py` 的 `CRAWLER_INFO` 为准

## 快速开始

需要 [uv](https://github.com/astral-sh/uv)（推荐）或 Python 3.10–3.13。

### 本地运行

```bash
uv sync --extra dev

# 建议先把默认媒体根目录指到本机目录（首次启动前设置；也可以启动后编辑生成的 config.yml）
AVRADAR_MEDIA_DIR=/path/to/media uv run server
```

WebUI 默认监听 `http://127.0.0.1:8080`。首次启动会在仓库根目录生成 `config.yml`（模板见 `data/config.default.yml`），也可以在 WebUI 设置页里修改输入目录、输出模板等配置。

CLI 模式：

```bash
uv run avradar
```

### Docker 部署

仓库自带 `docker-compose.yml`，默认把 `./media` 挂到 `/app/media`、`./data` 挂到 `/app/config`：

```bash
mkdir -p media/input

# 方式一：拉取预构建镜像（GitHub Container Registry）
docker compose pull
docker compose up -d

# 方式二：本地构建（适用于其他架构或需要改代码时）
docker compose up -d --build
```

启动后访问 `http://localhost:8080`：

- 把待整理的视频放进 `media/input`，输出写入 `media/output`（可在 `data/config.yml` 的 `summarizer.path` 里改）
- `data/config.yml` 是容器使用的配置文件（挂载为 `/app/config/config.yml`），可先编辑再启动；扫描历史、任务日志等运行时文件也会写在这个目录
- 通过局域网暴露 WebUI 时建议设置访问令牌：在 `data/config.yml` 里填 `webui.token`，或在 compose 里取消注释 `AVRADAR_WEBUI__TOKEN`
- 若需要代理访问部分数据源：编辑 `data/config.yml` 的 `network.proxy_server`，或取消 compose 中的 `AVRADAR_NETWORK__PROXY_SERVER` 注释（Linux 宿主机把 `host.docker.internal` 换成宿主机 IP 或使用 `extra_hosts`）
- 非 amd64 架构（如 ARM/Apple Silicon）请用方式二本地构建

自定义拉取镜像名或版本时，也可以直接使用 `ghcr.io/jerry046918/avradar` 的 `latest` / 版本标签（见 [Packages](https://github.com/jerry046918/avradar/pkgs/container/avradar)）。若镜像尚未设为公开，需要先 `docker login ghcr.io`。

### Docker Compose 参数说明

以下是仓库自带 `docker-compose.yml` 中可配置的参数及默认值，按需修改后执行 `docker compose up -d` 生效：

| 参数 | 默认值 | 说明 |
| --- | --- | --- |
| `image` | `ghcr.io/jerry046918/avradar:latest` | 使用的镜像；本地构建或自建镜像时改这里 |
| `build.context` / `build.dockerfile` | `.` / `Dockerfile` | 本地构建的上下文与 Dockerfile 路径 |
| `build.args.AVRADAR_VERSION` | `${AVRADAR_VERSION:-0.0.0.dev0}` | 构建时注入的包版本，需为 PEP 440 格式（如 `0.0.0.dev0+g<sha>`）；可用同名环境变量或 `.env` 覆盖 |
| `container_name` | `avradar-webui` | 容器名称（`docker logs` / `docker exec` 用） |
| `user` | 未设置（镜像内 `app` 用户，UID/GID 1000） | 挂载目录属主不是 1000 时取消注释并设成 `"uid:gid"`，无需重建镜像；也可以构建时传 `--build-arg UID=... GID=...` |
| `ports` | `"8080:8080"` | 宿主机端口:容器端口；宿主机 8080 被占用时只改左侧，如 `"18080:8080"`，然后访问 `http://localhost:18080` |
| `volumes` | `./media:/app/media`<br>`./data:/app/config` | 媒体目录（输入、输出、硬链）与配置/运行数据目录 |
| `environment.TZ` | `Asia/Shanghai` | 容器时区 |
| `environment` → `AVRADAR_CONFIG` | `/app/config/config.yml` | 配置文件路径（位于挂载的 `./data` 中） |
| `environment` → `AVRADAR_DATA_DIR` | `/app/config` | 扫描历史、任务日志、删除台账等运行时 JSON 的目录 |
| `environment` → `AVRADAR_MEDIA_DIR` | `/app/media` | 媒体根目录；首次启动自动生成默认配置时用它替换路径模板中的 `{media_dir}` |
| `environment` → `AVRADAR_WEBUI__HOST` | `0.0.0.0` | WebUI 监听地址；容器内必须监听 `0.0.0.0` 才能从宿主机访问（配置文件默认值为 `127.0.0.1`） |
| `environment` → `AVRADAR_WEBUI__PORT` | `8080` | 容器内 WebUI 端口；改这里时记得同步修改 `ports` 映射的右侧 |
| `environment` → `AVRADAR_WEBUI__TOKEN` | 注释掉（不鉴权） | 访问令牌；设置后 HTTP API 需带 `X-API-Token` 头，WebSocket 需带 `?token=`；对外暴露时建议设置 |
| `environment` → `AVRADAR_NETWORK__PROXY_SERVER` | 注释掉（不使用代理） | 网络代理地址；Windows/macOS 宿主可用 `http://host.docker.internal:<端口>` 指向宿主代理，Linux 宿主改成宿主机 IP 或配合 `extra_hosts` |
| `restart` | `unless-stopped` | 容器重启策略（可选 `always` / `on-failure` / `no`） |
| `logging.driver` / `logging.options` | `json-file`，`max-size: 10m`，`max-file: 3` | 容器日志轮转，最多保留 3 个 10MB 日志文件 |

补充说明：

- 上述 `AVRADAR_*` 环境变量采用统一规则：前缀 `AVRADAR_` + `__` 表示配置文件的嵌套层级，可以覆盖 `data/config.yml` 中的任意配置项（例如 `AVRADAR_WEBUI__TOKEN` 对应 `webui.token`、`AVRADAR_NETWORK__PROXY_SERVER` 对应 `network.proxy_server`）；其余配置项直接改 `data/config.yml` 或在 WebUI 设置页修改即可
- 除 `${AVRADAR_VERSION:-...}` 外，compose 里的值都是直接写死的；需要环境变量替换时可以在仓库根目录放一个 `.env` 文件，或在 compose 中改成 `${变量:-默认值}` 写法
- 镜像内置了 `HEALTHCHECK`（每 30 秒请求 `/health`，启动宽限期 15 秒，重试 3 次），无需在 compose 里另配健康检查；`/health` 不需要访问令牌
- 修改 `image` 标签后先 `docker compose pull` 再 `docker compose up -d`；修改 `environment` 或 `volumes` 后直接 `docker compose up -d` 即可重建容器

## 配置

编辑 `config.yml`（本地）或 `data/config.yml`（Docker）选择数据源、命名模板、翻译引擎等，也可在 WebUI 设置页在线修改。完整字段说明见 `data/config.yml` 与 `data/config.default.yml`。常用项：

| 配置项 | 说明 |
| --- | --- |
| `scanner.input_directory` | 待扫描目录 |
| `scanner.filename_extensions` | 识别为视频的扩展名列表 |
| `crawler.selection` | 各视频类型使用的爬虫列表；列表顺序即汇总优先级 |
| `crawler.required_keys` | 汇总结果必须包含的字段，也成为多源抓取的提前退出条件 |
| `summarizer.move_files` | 是否整理（移动/硬链接）影片文件 |
| `summarizer.path.output_folder_pattern` / `basename_pattern` | 输出目录 / 文件名模板，支持 `{num}` `{title}` `{actress}` `{date}` `{year}` `{label}` `{genre}` 等变量 |
| `summarizer.path.hard_link` | 使用硬链接代替移动 |
| `summarizer.path.transfer_subtitles` | 是否把同名字幕文件一并转移并重命名（默认开启） |
| `scheduler.enabled` / `interval_minutes` / `retry_failed` | 定时扫描与失败重试 |
| `retention.enabled` / `retain_days` | 定期清理未收藏的成功记录（默认关闭） |
| `translator.engine` | 翻译引擎（google / bing / baidu / claude / openai） |
| `webui.host` / `port` / `token` | WebUI 监听地址、端口与访问令牌（不设 = 不鉴权） |

所有配置项都支持环境变量覆盖：前缀 `AVRADAR_`，嵌套键用 `__` 分隔，例如 `AVRADAR_WEBUI__TOKEN=...`、`AVRADAR_NETWORK__PROXY_SERVER=http://127.0.0.1:7890`。部分数据源所在域名被墙，需要配置 `network.proxy_server`（Docker 部署可用环境变量注入）。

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
