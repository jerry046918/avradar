# 2026-10-10 全项目审查与修复归档

三份审查（一致性/过时、安全、Docker 栈）+ 同日修复落地。本文档是逐项去向的权威记录。

**基线**：离线套件在修复开始前为 80 passed + 2 个既有失败（`test_avid.py::test_from_file`〔testdata 第 47 行番号不匹配〕、`test_file.py::test_scan_movies__1_video_with_ad`）——两者在修复前的已提交代码上即失败，与本轮改动无关，另行排查。

## 修复提交对照

| 提交 | 内容 |
|---|---|
| `e3f3789` | WS0 仓库卫生：M5 requests 升级、A15、A14、B14、.dockerignore 堵漏(B3 部分) |
| `61926f7` | WS1 死爬虫清理：A2、A9、A8⑥、L3(arzon 随站点死亡消解)、CLAUDE.md cookie 表 |
| `f16d7bf` | WS2 管线去重：B1、A6、A5、A3、A4、B15 |
| `15bfb04` | WS3 鉴权：H1、M3、A11(server 模板 media_dir)、data/config.yml 非法时长 |
| `d55075a` | WS4 安全：H2、H3、H4、H5、M1、M2、M6、L1、L2、B5 |
| `a17bb1d` | WS5 代码健康：A1、A8①-⑤、A10、A12、A13、B6、B9、B10、B11(TODO 化)、B12、B18、B20 |
| `3abd8f0` | WS6 配置/前端：B4、B19、B7、B8、B13、B16、A11(文档)、A16 |
| WS7 提交 | Docker 流水线：B2、B3(收口)、M4(非 root)、tools/release_image.sh |

## 安全审查（H/M/L）

| ID | 问题 | 去向 |
|---|---|---|
| H1 | 无鉴权 + 0.0.0.0 + CORS `*`+credentials | ✅ WS3：配置化 token（X-API-Token/Bearer/WS query）、默认 127.0.0.1、CORS 整段移除（前端同源） |
| H2 | /api/files 任意路径枚举整盘 | ✅ WS4：browse/list/create-folder/父目录导航全部围栏在媒体根内 + 7 个离线测试 |
| H3 | 无鉴权 rmtree 任意目录 | ✅ WS4：删除限制在 输入目录/媒体目录/输出根 三根内，`_within_any_root` 双侧解析 |
| H4 | API 明文返回 JavDB cookie 与翻译 key；PUT 配置任意写 | ✅ WS4：GET 脱敏(占位符)+PUT 剔除占位符不覆盖真值；cookie PUT 落盘持久化(B5)；WS6 补 PUT schema 校验(B19) |
| H5 | 自动更新无完整性校验即执行下载产物 | ✅ WS4：移除下载-执行链；更新方式=重建镜像/exe |
| M1 | 翻译错误 repr 整个配置对象致 api_key 进日志 | ✅ WS4：错误消息只含 engine 名+错误码 |
| M2 | 封面 URL 扩展名可构造写往 save_dir 外 | ✅ WS4：扩展名白名单 jpg/jpeg/png/webp/gif |
| M3 | WS 无来源校验 | ✅ WS3：握手前 token 校验(4401)；token 未设时局域网内网使用为接受边界 |
| M4 | Docker root 运行 | ✅ WS7：非 root(UID/GID build-arg + chown + compose `user:` 覆盖说明) |
| M5 | requests 2.31.0 已知 CVE | ✅ WS0：≥2.32.4（锁定 2.34.2） |
| M6 | open_in_chrome shell 注入面 | ✅ WS4：不再 import 期猴补 webbrowser.open，shell=False 列表参数 |
| L1 | os.system('shutdown -s') | ✅ WS4：subprocess 列表调用 |
| L2 | Cookies 临时副本异常残留 | ✅ WS4：try/finally 清理 |
| L3 | arzon 明文 http 年龄验证 | ✅ 随 WS1 站点死亡消解 |
| L4 | Windows 保留设备名未处理 | 暂不修（功能增强性质，非安全问题；replace_illegal_chars 已覆盖主要风险） |
| L5 | diagnose_all_sites.py verify=False | 保留（开发诊断工具，本机使用；不入生产链路） |
| L6 | config.yml 被 git 跟踪可能误提交秘密 | ✅ WS0 退库 + gitignore；H4 脱敏后 GET 也不再回明文 |

已核查无发现：XXE（全部走 lxml.html）、NFO/XML 注入（lxml builder 自动转义）、反序列化（仅 json/yaml.safe_load 本地文件）、符号链接逃逸（staticfiles 与 create-folder 均有 realpath 校验）、SQL 注入（内部常量）、CI 供应链（无 pull_request_target/secrets 回显）。

## 一致性/过时审查（A/B）

| ID | 问题 | 去向 |
|---|---|---|
| A1 | CRAWLER_INFO 测试 URL 与实际不符 | ✅ WS5：airav/avwiki/javmenu/gyutto 对齐 + use_scraper 修正 |
| A2 | 死爬虫仍全量注册 | ✅ WS1 |
| A3 | retry_failed 配置被忽略 | ✅ WS2 |
| A4 | crawler_status 死管道 / task_stopped 无消费者 | ✅ WS2 |
| A5 | 完成回调分叉 + task_manager chdir 不恢复 | ✅ WS2（already_exists 统一语义 + finally 恢复） |
| A6 | 双管线 ~200 行重复 + alias 仅 CLI 加载 | ✅ WS2（_scrape_movies + ensure_alias_map_loaded） |
| A7 | use_javdb_cover:fallback 默认 vs javdb 不在默认 selection | 消解：根 config.yml(个人配置)已退库；部署模板 selection 含 javdb 自洽 |
| A8 | base.py 六项 | ✅ WS1⑥ + WS4⑤ + WS5①②③④ |
| A9 | proxyfree 死域名函数 | ✅ WS1（仅留 javlib） |
| A10 | claude 旧模型 + 拼写错误 | ✅ WS5：model 可配置，默认 claude-haiku-4-5 |
| A11 | name_max_length/webui.media_dir 三源分裂 | ✅ WS3+WS6：模板补齐、media_dir 从 schema/文档移除（机制=环境变量） |
| A12 | file.py 死函数 | ✅ WS5 |
| A13 | heydouga 小写/过时 TODO/注释块 | ✅ WS1+WS2+WS5 |
| A14 | 根 config.yml 被跟踪含个人路径 | ✅ WS0 退库 |
| A15 | pywin32-ctypes 依赖错位 | ✅ WS0 移 dev |
| A16 | CLAUDE.md 过时内容 | ✅ WS1/WS3/WS6/WS7 分批校对 |
| B1 | parse_clean_data 生产从不调用（genre 归一化失效） | ✅ WS2 |
| B2 | 根 Dockerfile 构建必败（builder 缺源码） | ✅ WS7 |
| B3 | .dockerignore 缺口（540MB tar/个人配置入镜像） | ✅ WS0+WS7 |
| B4 | 配置模板过不了自身 schema | ✅ WS6（+ data/config.yml 时长 WS3） |
| B5 | cookie 保存只改内存 | ✅ WS4 落盘 |
| B6 | 执行日志字段恒 0/空 | ✅ WS5（skipped/scanned 接线） |
| B7 | test_exe.py 测不存在的参数 | ✅ WS6 删除 |
| B8 | check_genre.py 无法 import | ✅ WS6 重写至当前 schema |
| B9 | 版本三源分裂/恒"未知版本" | ✅ WS5（entry 容错注入 + func 容错） |
| B10 | javdb 不可达日志 | ✅ WS5 |
| B11 | fc2ppvdb 预览图封面死分支 | TODO 化：站点自本机网络不可达（SSLError），选择器无法真页验证；代码注释指回本文档，待站点可访问后补 |
| B12 | use_scraper 标志失真 | ✅ WS5 |
| B13 | 前端后端契约大量悬空 | ✅ WS6：trigger 按钮/统计卡/WS 断连轮询兜底（其余单侧悬空方法保留待用） |
| B14 | 死导入簇 | ✅ WS0 |
| B15 | 失败影片不计数(completed<total) | ✅ WS2 |
| B16 | workflows submodules 不存在 | ✅ WS6 |
| B17 | chromium Linux 解密实现错误 | known-issue：用户环境为 Windows（DPAPI 路径正常）；Linux 正确实现需引入 secretstorage 重写，暂挂 |
| B18 | gyutto 未绑定变量 | ✅ WS5（实施时一度遗漏，归档时补上并同步本表） |
| B19 | PUT 配置无校验直写 | ✅ WS6 |
| B20 | Movie.new_paths 动态注入 | ✅ WS5 |

## Docker 栈盘点要点与去向

- 根 Dockerfile builder 缺源码构建必败（B2）→ WS7 修复；两阶段保留
- 版本注入：`ARG AVRADAR_VERSION` → `SETUPTOOLS_SCM_PRETEND_VERSION`（hatch-vcs 认可，构建后实测包版本）
- docker/Dockerfile 与 docker-build.yml（ghcr 推送）与 tar 分发决策冲突 → WS7 删除
- 发布流：`tools/release_image.sh`（构建双 tag → 独立冒烟容器含鉴权断言 → docker save + sha256 → NAS 指引）
- compose：显式 `AVRADAR_WEBUI__HOST=0.0.0.0`（默认值改 127.0.0.1 后的不变量）、TOKEN 注释示例、`user:` 覆盖示例

## 遗留清单

1. `test_avid.py::test_from_file`（testdata_avid.txt 第 47 行）与 `test_file.py::test_scan_movies__1_video_with_ad` 两个既有失败（修复前已存在）
2. B11：fc2ppvdb 预览图封面（待站点可访问）
3. B17：chromium Linux 解密（known-issue）
4. L4：Windows 保留设备名（功能增强）
