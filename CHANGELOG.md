# 更新日志

## 2026-10

- 测试体系重构：移除 fixture 快照对比方案，改为无 fixture 的在线爬虫结构测试 + 离线桩测试，CI 只跑离线套件
- 爬虫源清洗：默认数据源切换为 mgstage / prestige / jav321 / airav / avwiki，清理大量已失效站点配置
- 修复并发抓取超时过早终止线程、汇总阶段数据源键名被错误截断等问题
- 历史遗留清理：更新检查与文档链接指向本仓库，移除上游 issue 模板与 config.ini 迁移工具

## 更早

本项目最初来自 [JavSP](https://github.com/Yuukiy/JavSP)，更早的变更历史请查阅原仓库。
