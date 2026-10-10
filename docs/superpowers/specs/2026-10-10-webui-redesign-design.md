# WebUI 重构设计（信息架构 + 代码重组）

日期：2026-10-10
状态：已与用户确认定稿

## 背景与动机

现有 WebUI 为 vanilla JS 单页应用（index.html 285 行 / style.css 1357 行 / app.js 1575 行 47 函数 / api.js 247 行 / websocket.js 165 行），四个 tab（配置/爬虫管理/任务监控/刮削记录）。2026-10-10 本地容器实测暴露的问题：

1. **三套记录概念混在一页**：执行日志（task_logs，每轮任务一条）、影片记录（records，每部影片一条）、重试队列（history，仅 pending/failed）—— 用户实际使用中两次迷失（找不到成功记录；成功徽章携带旧错误文案的 bug 更加剧混乱）。
2. **执行模型不可见**："选目录→扫描→输出到配置模板路径"的模型没有任何 UI 传达，用户误以为需要预置 input/output 目录。
3. **配置 = 裸 YAML 编辑**：`crawler.selection` 这类关键决策（曾因模板滞后于生产配置踩坑）无结构化控件。
4. **缺总览**：调度器状态、任务进度、最近结果散落多页。
5. **代码巨石**：app.js 单文件 47 函数、全局 `app` 状态对象、页面逻辑互相引用、无生命周期管理。

## 已确认的决策（用户拍板）

| 决策点 | 结论 |
|---|---|
| 技术路线 | **vanilla ES modules 重组**，零构建工具、零新运行时依赖；不引入框架 |
| 目标设备 | **桌面 + 手机双端**，响应式（一套代码两档断点） |
| 信息架构 | **仪表盘中心式**：仪表盘 / 影片库 / 爬虫 / 设置 四页 |
| 配置形态 | **结构化表单为主 + 高级 YAML 编辑器兜底**，两者读写同一 config.yml |
| 视觉风格 | **深色媒体库风**（单主题，不做双主题切换） |
| 后端改动 | **仅两处小补充**（评审后修订，见"后端补充"节）：WS 爬虫步骤事件转发 + 只读图片端点；其余 37 端点零改动 |

## 信息架构与路由

- 四页：`仪表盘` `影片库` `爬虫` `设置`
- **hash 路由**（`#/dashboard` `#/library` `#/crawlers` `#/settings`）：支持深链与浏览器前进后退，vanilla 实现（监听 `hashchange`）
- 桌面端顶部导航；手机端（<768px）底部 tab 栏
- 三套记录概念收敛为二：**影片记录**（主数据视图）与**任务历史**（执行日志，降级为影片库的次级 tab）；重试队列不再独立存在，表现为影片记录的"失败"筛选

## 前端代码结构

```
avradar/webui/
  index.html            # 仅骨架：header/nav/main 容器，页面内容由 JS 渲染
  css/
    tokens.css          # 深色主题设计变量（颜色/间距/字号/圆角/阴影）
    base.css            # reset、排版、表单基础
    components.css      # 卡片、徽章、按钮、表格、模态、toast、进度条
    pages.css           # 各页专属样式
  js/
    main.js             # hash 路由、导航渲染、应用启动
    store.js            # 轻量 pub/sub 状态中心：get/set/subscribe
    api.js              # 现有 API 封装按 router 分组整理（接口不变）
    ws.js               # WebSocket 连接与重连（自现有 websocket.js 演进；固定 3s 重连改为指数退避属新行为，非平移）
    ui/
      dom.js            # el()/h() 元素构建、escapeHtml（收敛 XSS 防御）
      toast.js          # 统一提示
      modal.js          # 模态框（含手机端全屏形态）
    pages/
      dashboard.js      # 仪表盘
      library.js        # 影片库（记录 + 任务历史次级 tab）
      crawlers.js       # 爬虫管理
      settings.js       # 设置
```

**页面模块协议**：每页导出 `mount(container)` / `unmount()`。mount 渲染并订阅 store/定时器；unmount 清理订阅与定时器。路由切换时先 unmount 旧页 —— 根治状态泄漏。

**渲染方式**：保持模板字符串 + innerHTML（规模适配），但 DOM 构建与转义统一经 `ui/dom.js`，禁止裸拼接未转义内容。

**store**：`set(key, value)` 触发订阅者回调；WS 推送（任务进度/爬虫进度）写入 store，订阅页面自动重渲染。换页后回到页面按 store 现值立即呈现，不丢任务状态。

## 页面设计

### 仪表盘（默认首页）

自上而下：

1. **状态卡行**：累计成功 / 累计失败 / 待重试（均来自 `/api/scheduler/statistics` 聚合值）+ 下轮扫描时间（调度器关则显示"未启用"+ 开关入口）。注：下轮时间为前端由 `last_scan_time + interval` 得出的**近似值**（status 接口无该字段）
2. **进行中任务卡**（无任务时隐藏）：当前影片 + 总进度条 + **每爬虫状态列**（数据依赖后端补充①：爬虫步骤事件转发，详见"后端补充"节）；任务完成显示结果摘要与"查看记录"链接
3. **最近刮削记录**：最近 N 条影片记录横向卡片（封面缩略图（依赖后端补充②）、番号、状态徽章、耗时）
4. **主 CTA「扫描」**：打开目录树模态（复用现有 /api/files/browse）选目录 → 显示"输出将保存到 → 路径预览"（读配置模板渲染示例）→ 确认扫描

### 影片库

- **主视图 = 影片记录**：卡片列表（封面缩略图（依赖后端补充②，加载失败降级为番号占位块）/ 番号 / 状态徽章 / 输入路径 → 输出路径 / 尝试次数 / 错误信息仅失败时展示）；搜索框 + 状态筛选（全部/成功/失败/待处理）+ 分页（复用现有 records API 参数）
- **批量操作**：多选 → 批量删除文件 / 批量移除记录。注意两个服务端约束：`batch-delete-files` **仅接受 success 状态记录**（失败记录的文件删除入口在单卡片）；"批量移除记录"无批量端点，前端按选中项循环调 `DELETE /api/scheduler/record`
- **失败记录**：卡片带"重试"按钮 —— 属**新组合逻辑**而非现有代码平移：由记录的 `files` 推导其根目录 → `POST /api/tasks/scan`（该 root）→ `POST /api/tasks/start`（仅该影片）。现有 `retryRecord()` 仅是 toast 占位，不可复用
- **次级 tab「任务历史」**：执行日志列表（scanned/processed/success/failed 计数、触发类型、耗时、详情展开）—— 即现有 logs API 的呈现，归属到此

### 爬虫

- **选择器**（新增，本页核心）：按类型分组（普通/fc2/cid/getchu/gyutto）列出全部可用爬虫；每项 = 启用开关 + 徽章（免登录 / 需 cookie / 内置年龄验证）+ 组内上移/下移按钮（顺序即优先级，写回 `crawler.selection`）；不做拖拽（手机端不可用且实现重）
- 保留现有：单个测试、全部测试、cookie 查看/编辑（`/api/crawlers/*`）

### 设置

- **表单区**（结构化，保存走现有 schema 校验 PUT /api/config）：目录配置（输入目录、命名模板两个 pattern、硬链接开关）、定时扫描（开关/间隔/重试失败项）、网络（代理服务器）、翻译（引擎/字段）、WebUI（端口/token）
- **高级区**（折叠，默认收起）：YAML 全文编辑器（现有能力平移），顶部提示"表单已覆盖常用项，此处修改全量生效"

## 数据流与 API

- 后端改动**仅限下节"后端补充"的两项**；其余 37 个现有端点零改动；仪表盘统计由前端组合 `/api/scheduler/statistics` + `/api/scheduler/status` + `/api/tasks/status`
- WS 消息 → `ws.js` 归一化 → `store.set()` → 订阅页面重渲染
- API 错误统一处理：非 2xx → toast（含可重试动作）；会话过期/token 失效 → 跳登录提示

## 后端补充（仅此两处，其余零改动）

**① 爬虫步骤事件转发（progress_tracker.py + task_manager.py）**
管道内 step 事件已到达 task_manager 回调（movie_start/step/movie_complete/task_stopped），但未进 WS 广播。补充：在 TaskProgress 的 `current_movie` 内嵌 `crawlers` 列表（每项 `{name, status: running|ok|failed|skipped, detail?}`），step 回调时更新对应项并广播。前端仪表盘"每爬虫状态列"消费此数据。

**② 只读图片端点（api/files.py）**
`GET /api/files/image?path=<绝对路径>`：仅允许 media 根目录（`AVRADAR_MEDIA_DIR`）内的**图片扩展名**文件，复用 files.py 现有路径 confinement 校验，`FileResponse` 返回。前端用 `${output_dir}/${num}.jpg` 取封面，404/无 output_dir 时降级占位块。

## 迁移期新旧共存

P1 上线路由骨架后，尚未迁移的旧页面经 `#/legacy/<tab>` hash 路由保留（导航右侧临时"旧版界面"入口）；P2/P3/P4 每完成一页即下线对应 legacy 路由，P4 结束全部移除。避免双轨长期并存。

## 响应式策略

- 断点唯一：`768px`
- ≥768px：顶部导航、多列网格（状态卡 3 列、记录卡片 2-3 列）、表格呈现
- <768px：底部 tab 导航（固定）、单列卡片、表格降级为卡片、目录树模态全屏、批量操作经长按/复选框进入

## 视觉体系（tokens.css）

```
--bg: #131319          页面底色
--surface: #1e1e28     卡片/面板
--surface-2: #2a2a38   嵌套面/输入框
--border: #2a2a38
--text: #e2e2ea        主文字
--text-muted: #8b8b9e  次文字
--accent: #2563eb      主行动色
--success: #22c55e     成功徽章/状态
--danger: #ef4444      失败/删除
--warning: #f59e0b     受限/警告
间距: 8pt 栅格 (4/8/12/16/24/32)
圆角: 卡片 10px / 输入 6px / 徽章 4px
字号: 12/13/14/16/20 阶梯
```

## 错误处理与空状态

- WS 断线：顶部固定提示条"连接已断开，重连中…"，恢复自动消失；指数退避重连
- 空影片库：引导态（说明 media 目录位置 + 扫描按钮）
- 空仪表盘任务区：不显示占位框，直接隐藏（避免"幽灵面板"）
- 所有破坏性操作（批量删除/清空记录）保留现有确认模态

## 测试与验证

- 后端补充①：单测断言 WS 广播 payload 含 crawlers 列表及状态迁移（unittest 内构造回调链直接断言，不起真实 WS）
- 后端补充②：单测覆盖路径 confinement（media 根外 403/404、非图片扩展名拒绝、正常返回 200）
- 其余后端零改动 → 现有 unittest 全兜底
- 前端无构建无单测框架，验证走**容器冒烟**：每阶段完成后 `docker compose up -d --build` 本地部署，人工 + curl 检查（/health、四页路由可达、关键 API 调用正常）
- 既有 test_webui_auth 不受影响

## 分阶段迁移（每阶段独立可发布）

| 阶段 | 内容 | 验收 |
|---|---|---|
| P1 | tokens/base 样式、路由骨架、store、导航、**仪表盘** | 深色新壳可跑，仪表盘数据实时 |
| P2 | **影片库**（记录 + 任务历史 + 批量 + 重试） | 三概念收敛，记录操作全可用 |
| P3 | **爬虫**（选择器 + 现有测试/cookie 平移） | selection 可视化读写，测试功能不回退 |
| P4 | **设置**（表单化 + YAML 高级区平移） | 表单保存过 schema 校验，YAML 兜底可用 |

每阶段完成后旧页面对应功能下线，避免双轨。

## 明确不做（Out of Scope）

- 框架/构建工具引入（Vue/Vite/打包器）
- 双主题或主题切换
- 除"后端补充"两处之外的任何后端 API 变更
- 拖拽排序、虚拟列表、国际化
- 影片详情页/海报墙等影片库增强（本次仅记录视图）
