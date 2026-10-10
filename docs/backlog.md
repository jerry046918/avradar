# Backlog

WebUI 重构（2026-10-10/11，12-Task 计划）过程中发现、**计划范围外**的跟进项。按影响排序。

## 后端

1. **Cookie PUT 覆盖语义 bug（数据丢失级）** — `avradar/api/crawlers.py` `set_crawler_cookies`（~144-155 行）：GET 全量脱敏返回，PUT 过滤 `******` 后**整表替换**。注释写"不覆盖原值"但实际把被过滤项**删掉**：打开 cookie 模态只加一条新 cookie 会清空该爬虫其余全部 cookie。前端模态已如实提示（crawlers.js）。**修法**：cleaned 与已存 dict 合并而非替换；改完同步更新前端 hint 文案。（来源：Task 10 评审，经两轮独立确认）
2. **调度器路径扫描无 WS 进度** — 定时扫描/`/scheduler/trigger` 不经 TaskManager/ProgressTracker，前端 auto-refresh/脏标记只对 WebUI 发起的任务生效。修法：scheduler 路径接入 tracker 或加"日志有变"信号。（来源：Task 9 实现期发现）
3. **`webui.token` 明文回显** — `avradar/api/config.py` `_SECRET_KEYS`（:41）不含 `token`：GET /config 明文返回，设置页 YAML 区明文展示，与表单"不回显令牌"的姿态相悖。**修法**：token 加入 `_SECRET_KEYS`；YAML 区显示 `******`，PUT 侧 `_strip_placeholders` 已会剥离，表单侧留空=不改不受影响。改动一行 + 补 test_webui_auth 断言。（来源：Task 11 评审）

## 前端

4. **WS 断线无轮询兜底** — 任务终态 auto-refresh 依赖 WS `running→terminal` 转换；断线期间完成的任务不触发刷新（dashboard/library 共有）。api.js 注释提到 `/tasks/progress` 轮询但未实现。
5. **library.js 分页器重复** — `renderPager`/`renderHistPager`、`goToPage`/`goHistPage` 近乎复制（~30 行）；可抽共享分页器工厂。文件 833 行为最大页面，后续若再增逻辑考虑 `library/history.js` 子模块拆分。
6. **等宽字体栈三处硬编码** — `.scan-path code` / `.scan-path-value` / `.lib-path`；应提为 token。
7. **爬虫页小项** — 保存后确认性 GET 失败误报"保存失败"（实际已落盘，应拆分 catch 文案）；testAll 失败路径清空既有结果徽章；整行重渲染丢键盘焦点；veto 恢复仅还原首段 hash（未来有子路径页需截全 hash）。

## M-1 功能对齐（终检 lesser 回归，后续迭代补）

四个后端已具备、旧 UI 有、新 UI 缺入口的能力（api.js 均已封装、零调用）：

1. **调度器「立即触发」** — 手动触发一轮定时扫描无按钮入口（`api.scheduler.trigger`）。
2. **backfill-output-dir** — 为成功记录补全输出目录无入口（`api.scheduler.backfillOutputDir`）。
3. **按条删除执行日志** — 任务历史仅有「清空日志」，无单条删除（`api.scheduler.deleteLog`）。
4. **浏览器内新建文件夹** — 扫描目录浏览器无新建目录入口（`api.files.createFolder`）。

## 测试/环境

8. **test_avid/test_file 两例本机失败** — Windows 中文文件名 + 根目录个人 config.yml 环境性失败（stash/worktree 双重验证与代码无关）；CI 上不出现。可在容器内跑或加编码 shim 根治。
