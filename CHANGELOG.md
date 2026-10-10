# 更新日志

## 2026-10

- 生产管线修复：`parse_clean_data`（genre 归一化、javdb 封面有效性校验）此前从未被生产调用，现已回归抓取路径
- CLI/WebUI 双管线去重为公共核心；**CLI 单片失败不再中止整批**（与 WebUI 语义一致，记录失败后继续）
- 目标文件已存在（FileExistsError）在三条管线中统一视为成功（already_exists）
- 进度百分比在含失败影片的批次下也能到达 100%
- 定时扫描的 `retry_failed` 配置真正生效（此前回调忽略该参数，失败影片总是被重试）
- 女优别名表在 WebUI/定时路径下正确加载（此前仅 CLI 加载，normalize_actress_name 静默失效）
- 测试体系重构：移除 fixture 快照对比方案，改为无 fixture 的在线爬虫结构测试 + 离线桩测试，CI 只跑离线套件
- 爬虫源清洗：默认数据源切换为 mgstage / prestige / jav321 / airav / avwiki，清理大量已失效站点配置
- 修复并发抓取超时过早终止线程、汇总阶段数据源键名被错误截断等问题
- 历史遗留清理：更新检查与文档链接指向本仓库，移除上游 issue 模板与 config.ini 迁移工具

## 更早

本项目最初来自 [JavSP](https://github.com/Yuukiy/JavSP)，更早的变更历史请查阅原仓库。
