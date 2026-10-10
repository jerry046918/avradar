# WebUI 重构实现计划

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** 按spec（`docs/superpowers/specs/2026-10-10-webui-redesign-design.md`）重构 WebUI：深色四页新界面（仪表盘/影片库/爬虫/设置）+ vanilla ES modules 代码重组 + 两处后端补充（爬虫级WS事件、只读图片端点）。

**Architecture:** 后端先行的两处小补充（Task 1-4，纯 TDD），随后前端按 P1-P4 分四阶段重建（Task 5-12），迁移期经 `#/legacy/*` 路由保留旧页面，P4 结束删除旧代码。全程零构建工具、零新依赖。

**Tech Stack:** Python 3.12 / FastAPI（后端补充）；原生 ES modules / CSS custom properties（前端）；pytest（后端测试）；docker compose（每阶段冒烟）。

**部署冒烟命令**（前端各 Task 复用，下文简称「部署冒烟」）：
```bash
source <(sed -n '/^to_pep440/,/^}/p' tools/release_image.sh) && \
AVRADAR_VERSION="$(to_pep440 "$(git describe --tags --always --dirty)")" \
docker compose up -d --build && sleep 6 && curl -sf http://localhost:8080/health
```

**静态资源路径约定**：服务端把 webui 目录挂载在 **`/static`**（`avradar/server.py` 的 StaticFiles mount），因此所有新 UI 的资源引用一律 `/static/js/...`、`/static/css/...`（现有 index.html 即如此）。任何 smoke 命令里的资源 URL 都用 `/static/` 前缀 —— 不得新增根路径挂载（那会违反 spec 的"仅两处后端改动"）。

**内容纪律（每个 Task 都要遵守）**：本项目抓取成人内容站点。禁止在对话/提交信息/子代理 prompt 中引用真实站点域名；禁止粘贴抓取到的原始内容（日文标题、标签表）；测试断言只检查字段存在性，不检查字段值。

---

## 文件结构总览

**后端（修改 4 文件，新建 1 测试文件）**
- `avradar/progress_tracker.py` — MovieProgress 增 crawlers 字段；tracker 增 broadcast_crawler_done
- `avradar/__main__.py` — 回调协议增 crawler_done；CallbackProgress 线程安全转发器；parallel_crawler 发射事件
- `avradar/task_manager.py` — progress_callback 分发 crawler_done
- `avradar/api/files.py` — 新增 GET /image 只读图片端点
- `unittest/test_progress_events.py`（新建）、`unittest/test_files_image.py`（新建）

**前端（全部在 `avradar/webui/` 下）**
```
index.html            # 重写为骨架
css/tokens.css  css/base.css  css/components.css  css/pages.css   # 新（替代 style.css）
js/main.js            # hash 路由 + 导航
js/store.js           # pub/sub 状态中心
js/api.js             # 现有重组
js/ws.js              # 由 websocket.js 演进（指数退避）
js/ui/dom.js  js/ui/toast.js  js/ui/modal.js
js/pages/dashboard.js  js/pages/library.js  js/pages/crawlers.js  js/pages/settings.js
js/legacy/app.js  css/legacy.css   # 旧 app.js/style.css 平移暂存，Task 12 删除
```

---

## Task 1: MovieProgress.crawlers 字段与 tracker 广播

**Files:**
- Modify: `avradar/progress_tracker.py`
- Test: `unittest/test_progress_events.py`（新建）

- [ ] **Step 1: 写失败测试**

```python
"""爬虫级进度事件测试（spec 后端补充①）"""
import sys
from pathlib import Path
sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from avradar.progress_tracker import MovieProgress, ProgressTracker


def test_movie_progress_dict_contains_crawlers():
    mp = MovieProgress(dvdid='X', step='s', step_index=0, total_steps=6)
    mp.crawlers.append({'name': 'stub', 'status': 'running', 'detail': ''})
    d = mp.to_dict()
    assert d['crawlers'][0]['name'] == 'stub'


def test_tracker_crawler_done_appends_and_updates():
    t = ProgressTracker()
    t.reset()
    import asyncio
    asyncio.run(t.broadcast_movie_start('X', [], 6))
    asyncio.run(t.broadcast_crawler_done('stub', 'running', ''))
    asyncio.run(t.broadcast_crawler_done('stub', 'ok', ''))
    cur = t.get_progress().current_movie
    assert len(cur.crawlers) == 1          # 同名更新不追加
    assert cur.crawlers[0]['status'] == 'ok'
```

- [ ] **Step 2: 跑测试确认失败**

Run: `uv run pytest unittest/test_progress_events.py -q`
Expected: FAIL（AttributeError: crawlers / broadcast_crawler_done）

- [ ] **Step 3: 最小实现**

`progress_tracker.py`：
```python
@dataclass
class MovieProgress:
    dvdid: str
    step: str
    step_index: int
    total_steps: int
    files: List[str] = field(default_factory=list)
    crawlers: List[dict] = field(default_factory=list)   # {name, status: running|ok|failed|skipped, detail}

    def to_dict(self):
        return { ..., "crawlers": self.crawlers}   # 在现有 to_dict 基础上加一行
```
tracker 增方法（broadcast_movie_complete 里 `self.progress.current_movie = None` 不变，爬虫列表随之清空）：
```python
    async def broadcast_crawler_done(self, name: str, status: str, detail: str = ""):
        """更新当前影片的爬虫状态并广播"""
        if self.progress.current_movie:
            for c in self.progress.current_movie.crawlers:
                if c['name'] == name:
                    c.update(status=status, detail=detail)
                    break
            else:
                self.progress.current_movie.crawlers.append(
                    {'name': name, 'status': status, 'detail': detail})
            await self.broadcast_progress()
```

- [ ] **Step 4: 跑测试确认通过**

Run: `uv run pytest unittest/test_progress_events.py -q` → PASS

- [ ] **Step 5: Commit**

```bash
git add avradar/progress_tracker.py unittest/test_progress_events.py
git commit -m "feat(progress): per-crawler status in MovieProgress + tracker broadcast"
```

---

## Task 2: CallbackProgress 线程安全转发器 + crawler_done 事件

**Files:**
- Modify: `avradar/__main__.py`（CallbackProgress 类，约 506-561 行）
- Test: `unittest/test_progress_events.py`（追加）

- [ ] **Step 1: 写失败测试（并发安全是本 Task 核心）**

追加到 `unittest/test_progress_events.py`：
```python
def test_callback_progress_threadsafe_forwarding():
    """N 线程并发 _send 协程回调：事件全到、串行执行（转发器单线程单 loop）"""
    import threading, asyncio
    from avradar.__main__ import CallbackProgress

    received, loop_ids = [], set()

    async def cb(data):
        received.append(data['payload'])
        loop_ids.add(id(asyncio.get_running_loop()))

    cp = CallbackProgress(cb)
    def fire(i):
        cp._send({'payload': i})
    threads = [threading.Thread(target=fire, args=(i,)) for i in range(20)]
    [t.start() for t in threads]; [t.join() for t in threads]
    cp.close()   # 停转发线程

    assert sorted(received) == list(range(20))   # 不丢事件
    assert len(loop_ids) == 1                    # 单一事件循环


def test_callback_progress_crawler_done_event():
    import asyncio
    from avradar.__main__ import CallbackProgress
    got = []
    async def cb(data): got.append(data)
    cp = CallbackProgress(cb)
    cp.crawler_done('stub', 'failed', '受限')
    cp.close()
    assert got[-1]['type'] == 'crawler_done' and got[-1]['name'] == 'stub'
```

- [ ] **Step 2: 跑测试确认失败**

Run: `uv run pytest unittest/test_progress_events.py -q` → 新增两条 FAIL（无 close/crawler_done，且现实现每调用建新 loop）

- [ ] **Step 3: 实现**

`CallbackProgress` 重构 `_send`：
```python
class CallbackProgress:
    def __init__(self, progress_callback):
        self.cb = progress_callback
        self._queue = queue.Queue()
        self._closed = threading.Event()
        self._is_coro = asyncio.iscoroutinefunction(progress_callback)
        # 转发线程在 __init__ 里即刻启动（懒启动在爬虫线程并发触发时存在双建竞态）
        self._fwd_thread = threading.Thread(target=self._forward, daemon=True)
        self._fwd_thread.start()

    def _forward(self):
        """单线程单事件循环串行跑协程回调，替代原先每次调用新建 event loop 的写法
        （跨 loop 并发会破坏 tracker 的 asyncio.Lock）"""
        loop = asyncio.new_event_loop()
        self._fwd_loop = loop
        try:
            while not self._closed.is_set():
                data = self._queue.get()
                if data is None:
                    break
                try:
                    loop.run_until_complete(self.cb(data))
                except Exception as e:
                    logger.debug(f"进度回调失败: {e}")
        finally:
            loop.close()

    def _send(self, data):
        if not self.cb:
            return
        if self._is_coro:
            self._queue.put(data)          # 协程回调一律入队
        else:
            try:                            # 同步回调（定时任务路径）就地调用，语义不变
                self.cb(data)
            except Exception as e:
                logger.debug(f"进度回调失败: {e}")

    def close(self):
        """停转发线程并等队列排干（测试与 end_batch 调用）"""
        self._closed.set()
        self._queue.put(None)
        self._fwd_thread.join(timeout=5)
```
新增方法与生命周期：
```python
    def crawler_done(self, name, status, detail=''):
        self._send({'type': 'crawler_done', 'name': name, 'status': status, 'detail': detail})

    def end_batch(self):
        self.close()   # 每轮刮削新建的 CallbackProgress 由此回收转发线程，避免 WebUI 长进程线程累积
```
（原 `end_batch` 是 `pass`，此处赋予实际职责；CLI tqdm hook 的 `end_batch` 不动。）文件顶部确认 `import queue, threading`。

- [ ] **Step 4: 跑测试确认通过**

Run: `uv run pytest unittest/test_progress_events.py -q` → PASS（4 条）

- [ ] **Step 5: Commit**

```bash
git add avradar/__main__.py unittest/test_progress_events.py
git commit -m "feat(progress): thread-safe single-loop forwarder + crawler_done callback"
```

---

## Task 3: parallel_crawler 发射爬虫级事件 + 全链路分发

**Files:**
- Modify: `avradar/__main__.py`（parallel_crawler 约 104-168 行、_scrape_movies 调用点、CLI tqdm hook 类）
- Modify: `avradar/task_manager.py`（progress_callback 增分支）
- Test: `unittest/test_progress_events.py`（追加桩测试）

- [ ] **Step 1: 写失败测试（桩爬虫，无网络）**

```python
def test_parallel_crawler_emits_per_crawler_events(monkeypatch):
    """桩爬虫一成一败：事件序列 running→ok / running→failed，失败原因保留"""
    import types
    from types import SimpleNamespace
    import avradar.__main__ as M
    from avradar.datatype import Movie

    ok_mod = types.ModuleType('avradar.web.stub_ok')
    ok_mod.parse_data = lambda info: setattr(info, 'url', 'x')
    bad_mod = types.ModuleType('avradar.web.stub_bad')
    def boom(info): raise M.SitePermissionError('需要cookie')
    bad_mod.parse_data = boom
    monkeypatch.setitem(sys.modules, 'avradar.web.stub_ok', ok_mod)
    monkeypatch.setitem(sys.modules, 'avradar.web.stub_bad', bad_mod)

    cfg = SimpleNamespace(
        crawler=SimpleNamespace(selection={'normal': ['stub_ok', 'stub_bad']}),
        network=SimpleNamespace(retry=1, timeout=SimpleNamespace(total_seconds=lambda: 1)))
    monkeypatch.setattr(M, 'Cfg', lambda: cfg)

    movie = Movie('X-1'); movie.data_src = 'normal'   # task_manager.py 同款构造模式
    events = []
    M.parallel_crawler(movie, crawler_hook=lambda n, s, d: events.append((n, s, d)))
    by_name = {}
    for n, s, d in events: by_name.setdefault(n, []).append(s)
    assert by_name['stub_ok'] == ['running', 'ok']
    assert by_name['stub_bad'] == ['running', 'failed']
    assert any(d == '需要cookie' for _, s, d in events if s == 'failed')
```
实现侧配套（否则桩不通）：`all_info` 构造处 `i.value` 改为 `getattr(i, 'value', i)`（兼容 CrawlerID 枚举与测试传入的 str）；wrapper 保留现有逐异常 `logger.*` 日志（只增不改，CLI 可调试性不回退）；线程创建处把**短名**（`mod_partial` 解析出的 crawler id，非 `avradar.web.` 全路径线程名）作为 `cname` 显式传给 wrapper。

- [ ] **Step 2: 跑测试确认失败** → `uv run pytest unittest/test_progress_events.py -q`（新条 FAIL：unexpected keyword crawler_hook）

- [ ] **Step 3: 实现**

`parallel_crawler` 签名与 wrapper 发射点：
```python
def parallel_crawler(movie: Movie, tqdm_bar=None, crawler_hook=None):
    def wrapper(parser, info: MovieInfo, retry, cname):
        if crawler_hook: crawler_hook(cname, 'running', '')
        status, detail = 'failed', ''
        try:
            for cnt in range(retry):
                try:
                    parser(info)
                    setattr(info, 'success', True)
                    status = 'ok'; break
                except MovieNotFoundError:
                    status = 'skipped'; break
                except MovieDuplicateError as e:
                    status, detail = 'failed', str(e); break
                except (SiteBlocked, SitePermissionError, CredentialError) as e:
                    status, detail = 'failed', str(e); break
                except IndexError as e:
                    status, detail = 'failed', f'网页结构异常: {e}'; break
                except requests.exceptions.RequestException as e:
                    detail = f'网络错误重试耗尽: {type(e).__name__}'
                except Exception as e:
                    status, detail = 'failed', f'{type(e).__name__}: {e}'
                    # 注意：现实现通用异常**不 break**（继续耗重试预算），保持不变
        finally:
            if crawler_hook: crawler_hook(cname, status, detail)
```
线程创建处传 `cname = getattr(mod_partial, 'value', mod_partial)`。`_scrape_movies` 调用点改为 `parallel_crawler(movie, tqdm_bar=hook.crawler_bar(), crawler_hook=hook.crawler_done)`（CLI tqdm hook 类加 `crawler_done(self, *a): pass`）。`task_manager.py` progress_callback 增分支：
```python
            elif progress_data["type"] == "crawler_done":
                await self.tracker.broadcast_crawler_done(
                    progress_data["name"], progress_data["status"], progress_data.get("detail", ""))
```

- [ ] **Step 4: 全套件回归** → `uv run pytest unittest/ -m "not online and not exe" -q`（预期仅存量 2 个编码环境失败）

- [ ] **Step 5: 部署冒烟 + 真实链路验证**

跑「部署冒烟」命令；然后 `curl -X POST http://localhost:8080/api/tasks/scan -H 'Content-Type: application/json' -d '{"root":"/app/media"}'` 触发一次（若 media 有测试视频），`docker logs` 确认无异常、WS 层不炸。

- [ ] **Step 6: Commit** `feat(crawl): emit per-crawler outcome events through the callback chain`

---

## Task 4: 只读图片端点 GET /api/files/image

**Files:**
- Modify: `avradar/api/files.py`
- Test: `unittest/test_files_image.py`（新建）

- [ ] **Step 1: 写失败测试**

```python
"""图片端点：confinement / 扩展名 / 正常返回（spec 后端补充②）"""
import sys
from pathlib import Path
sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from fastapi.testclient import TestClient   # 项目已有 httpx/testclient 依赖（test_webui_auth 同款）

def _client(tmp_path, monkeypatch):
    monkeypatch.setattr('avradar.api.files.DEFAULT_MEDIA_DIR', str(tmp_path))
    from avradar.server import app
    return TestClient(app)

def test_image_rejects_escape(tmp_path, monkeypatch):
    c = _client(tmp_path, monkeypatch)
    r = c.get('/api/files/image', params={'path': str(tmp_path.parent / 'secret.jpg')})
    assert r.status_code == 403

def test_image_rejects_non_image(tmp_path, monkeypatch):
    p = tmp_path / 'a.txt'; p.write_text('x')
    r = _client(tmp_path, monkeypatch).get('/api/files/image', params={'path': str(p)})
    assert r.status_code in (400, 404)

def test_image_serves_jpg(tmp_path, monkeypatch):
    p = tmp_path / 'poster.jpg'; p.write_bytes(b'\xff\xd8fake')
    r = _client(tmp_path, monkeypatch).get('/api/files/image', params={'path': str(p)})
    assert r.status_code == 200 and r.headers['content-type'].startswith('image/jpeg')
```
（monkeypatch media 根；**沿用 `unittest/test_webui_auth.py` 的 `deployment_config`/`no_token` fixture 模式**构造无 token 配置再起 TestClient —— 否则本机 `config.yml` 若配置了 `webui.token`，预期的 403/404/200 会全变 401。）

- [ ] **Step 2: 确认失败** → 三条 404 FAIL

- [ ] **Step 3: 实现**（files.py 追加）

```python
IMAGE_EXTENSIONS = {'.jpg', '.jpeg', '.png', '.webp', '.gif'}

@router.get("/image")
async def get_image(path: str):
    """只读返回媒体目录内的图片（封面/fanart 供 WebUI 展示）"""
    target = _resolve_within_media_root(path)
    if target.suffix.lower() not in IMAGE_EXTENSIONS:
        raise HTTPException(status_code=400, detail="仅支持图片文件")
    if not target.is_file():
        raise HTTPException(status_code=404, detail="文件不存在")
    return FileResponse(target)
```
（`from fastapi.responses import FileResponse`）

- [ ] **Step 4: 确认通过** → `uv run pytest unittest/test_files_image.py -q` → PASS

- [ ] **Step 5: 回归 + Commit** → `feat(api): read-only image endpoint confined to media root`

---

## Task 5: 前端地基 — tokens/base 样式 + 骨架 + 路由 + store

**Files:**
- Create: `avradar/webui/css/tokens.css`、`css/base.css`、`css/components.css`、`css/pages.css`
- Create: `avradar/webui/js/store.js`、`js/main.js`、`js/ui/dom.js`、`js/ui/toast.js`、`js/ui/modal.js`
- Modify: `avradar/webui/index.html`（重写为骨架）
- Move: 旧 `js/app.js`→`js/legacy/app.js`、旧 `css/style.css`→`css/legacy.css`（git mv，内容不动，legacy 路由用）

- [ ] **Step 1: 旧资产平移**：`git mv avradar/webui/js/app.js avradar/webui/js/legacy/app.js`；`git mv avradar/webui/css/style.css avradar/webui/css/legacy.css`；`js/api.js`、`js/websocket.js` 保持原位（Task 6 整理）。

- [ ] **Step 2: tokens.css**（spec 视觉体系原样落地：`--bg:#131319 --surface:#1e1e28 --surface-2:#2a2a38 --border:#2a2a38 --text:#e2e2ea --text-muted:#8b8b9e --accent:#2563eb --success:#22c55e --danger:#ef4444 --warning:#f59e0b` + 8pt 间距/圆角/字号阶梯）。base.css：reset、`body{background/font}`、表单控件、滚动条。components.css：`.card .badge(.ok/.fail/.pending/.skip) .btn(.primary/.danger/.ghost) .modal .toast .progress .empty-state .topbar .tabbar(手机底部) .data-table`。pages.css 先建空壳（各页后续填）。

- [ ] **Step 3: store.js**（完整实现）

```javascript
// 轻量 pub/sub 状态中心：WS 推送写入，页面订阅重渲染
const state = {};
const subs = {};   // key -> Set<fn>
export function get(key) { return state[key]; }
export function set(key, value) {
  state[key] = value;
  (subs[key] || []).forEach(fn => fn(value));
}
export function update(key, patch) { set(key, { ...(state[key] || {}), ...patch }); }
export function subscribe(key, fn) {
  (subs[key] ??= new Set()).add(fn);
  if (key in state) fn(state[key]);          // 订阅即回放现值
  return () => subs[key].delete(fn);
}
```

- [ ] **Step 4: ui/dom.js**（`escapeHtml`、`el(tag, attrs, children)`、`fragment(html)`——全项目唯一 HTML 构建入口，禁止裸拼未转义内容）；`ui/toast.js`（`toast(msg, type)`，容器固定右上）；`ui/modal.js`（`openModal({title, body, actions})` / `closeModal()`，`<768px` 全屏，`history` 返回键关闭）。

- [ ] **Step 5: main.js 路由**（导航渲染与 tab 高亮直接内联在 main.js，不建独立 nav.js）

```javascript
const routes = {
  dashboard: () => import('./pages/dashboard.js'),
  library:   () => import('./pages/library.js'),
  crawlers:  () => import('./pages/crawlers.js'),
  settings:  () => import('./pages/settings.js'),
  legacy:    () => import('./pages/legacy.js'),       // Task 7 前先做占位
};
let active = null;
async function route() {
  const name = (location.hash.replace(/^#\/?/, '').split('/')[0]) || 'dashboard';
  const mod = await (routes[name] || routes.dashboard)();
  const main = document.getElementById('main');
  if (active?.unmount) active.unmount();
  main.replaceChildren();
  active = mod;
  mod.mount(main);
  document.querySelectorAll('[data-tab]').forEach(b =>
    b.classList.toggle('active', b.dataset.tab === name));
}
window.addEventListener('hashchange', route);
route();
```
本 Task 各 pages/*.js 先写占位（`mount(c){c.innerHTML='<div class="empty-state">建设中</div>'} unmount(){}`）。index.html 重写：`<header class="topbar">`（标题 + 4 个 `data-tab` 导航按钮 + ws 状态位）+ `<main id="main">` + 手机端 `.tabbar`（同 4 项）+ toast/modal 容器 + `<script type="module" src="/static/js/main.js">`（**`/static` 前缀，见文件头路径约定**）。

**legacy 壳的正确机制**（旧 app.js 是 `DOMContentLoaded→initApp` 一次性全局脚本，不能常驻引入 —— 新骨架 DOM 会让它当场崩）：
- `pages/legacy.js` 持有**旧 index.html 正文 DOM 模板**（原 28-280 行整块）
- **样式**：迁移期 index.html 常驻保留 `<link rel="stylesheet" href="/static/css/legacy.css">`（Task 12 删）
- mount：先注入旧 DOM → 依次动态加载三件套 script（旧 api.js → 旧 websocket.js → 旧 app.js，**每个 await onload** 再下一个；模块级 `loaded` 标记保证只执行一次）→ 全部就绪后手动调全局 `initApp()`（DOMContentLoaded 早已触发）
- unmount：移除旧 DOM（脚本与全局变量保留，下次 mount 重注 DOM 后再调 `initApp()`）
- 本 Task 验收：`#/legacy/config` 能打开旧配置页且表单可用（旧三件套整体自洽，无需桥）

- [ ] **Step 6: 部署冒烟**

跑「部署冒烟」；验收：
```bash
curl -sf http://localhost:8080/ | grep -q '/static/js/main.js' && echo SPA骨架OK
curl -sf http://localhost:8080/static/js/store.js | grep -q 'export' && echo 模块可加载
```
浏览器人工过一遍：`#/dashboard` `#/library` `#/crawlers` `#/settings` 四占位页 + `#/legacy/config` 旧配置页可用 + 手机宽度（devtools 375px）底部 tabbar 出现。

- [ ] **Step 7: Commit** `feat(webui): dark tokens, hash router, store, page protocol + legacy shell`

---

## Task 6: api.js 分组整理 + ws.js 指数退避 + legacy 全局桥 + store 接线

**Files:**
- Rewrite: `avradar/webui/js/api.js`（按 config/crawlers/tasks/files/scheduler 分组导出，路径与响应结构不变）
- Create: `avradar/webui/js/ws.js`；Delete: `avradar/webui/js/websocket.js`
- Modify: `avradar/webui/js/pages/legacy.js`（加载策略从"旧三件套整体加载"切换为"旧 app.js + 新代码桥接"）

- [ ] **Step 1: api.js 重组**：`export const api = { config: {get, put, template, folders}, crawlers: {list, cookies, putCookies, test, testAll}, tasks: {scan, start, stop, status, progress}, files: {browse, mediaDir, list, image}, scheduler: {status, configure, trigger, records, statistics, logs, ...} }`；fetch 统一封装：非 2xx 抛错（带 `status`），**401 → 触发 token 重输模态后重放原请求**（token 存 localStorage，头 `X-API-Token`——沿用现有实现细节）。
- [ ] **Step 2: ws.js**（注意 **token 鉴权参数** —— 服务端在配置 token 时对 WS 握手校验 `?token=`，缺失会被 4401 关闭，现有客户端就是这么传的）：

```javascript
import * as store from './store.js';
let ws, attempt = 0, timer = null;
export function connect() {
  const token = localStorage.getItem('avradar_token') || '';
  const qs = token ? `?token=${encodeURIComponent(token)}` : '';
  ws = new WebSocket(`${location.protocol === 'https:' ? 'wss' : 'ws'}://${location.host}/ws/progress${qs}`);
  ws.onopen = () => { attempt = 0; store.set('wsConnected', true); };
  ws.onmessage = e => {
    const msg = JSON.parse(e.data);
    if (msg.type === 'progress') store.set('taskProgress', msg.data);   // 含 current_movie.crawlers
  };
  ws.onclose = () => {
    store.set('wsConnected', false);
    const delay = Math.min(30000, 1000 * 2 ** attempt++) + Math.random() * 500;  // 指数退避+抖动，新行为
    timer = setTimeout(connect, delay);
  };
}
export function disconnect() { clearTimeout(timer); intentional = true; ws?.close(); }  // intentional 标志防 onclose 重连
```
main.js 启动时 `connect()`；顶栏渲染 `wsConnected===false` 时显示"连接已断开，重连中…"提示条（订阅实现）。
- [ ] **Step 3: legacy 桥**（本 Task 关键 — 旧 app.js 以经典 script 引用 30+ 处 `API.*`、`TokenManager`、`wsClient.on('progress')` 且 `initWebSocket()` 会无条件调 `wsClient.connect()`，新模块化后这些全局必须由桥提供，否则所有 legacy 页在本 Task 死掉）：
  - `pages/legacy.js` 的 mount 序列改为：先装桥 → 注入旧 DOM → 动态加载旧 app.js（await onload）→ 手动 `initApp()`
  - 桥三件：`window.API = 按旧调用面包装的新 api 模块`（动手前先 grep 旧 app.js 的 `API.` 全部 31 处调用点逐一映射）；`window.TokenManager = {get/set/clear 包装 localStorage}`；`window.wsClient = {on(evt,fn), off, connect(){/* no-op — 新 ws.js 已在 main.js 常连 */}}`，其 'progress' 事件由 store 订阅转发；**每次 mount 先清空 emitter 处理器列表**（旧代码每次 initApp 重注册 on('progress') 且从不 off，防累积）
  - 验收：`#/legacy/config`、`#/legacy/tasks` 全功能可用（含 WS 进度条）
- [ ] **Step 4: 通路验证**：部署冒烟后，浏览器开 `#/dashboard` 占位页，devtools console 手动 `import('/static/js/store.js').then(s=>s.subscribe('taskProgress', d=>console.log(d.current_movie?.crawlers)))`，触发一次扫描，确认 WS 数据流入 store（**含 crawlers 数组** — 后端 Task 1-3 的成果在此验收）。
- [ ] **Step 5: Commit** `feat(webui): grouped api client, token-auth backoff ws, legacy global bridges`

---

## Task 7: 仪表盘页

**Files:**
- Create: `avradar/webui/js/pages/dashboard.js`
- Modify: `avradar/webui/css/pages.css`

- [ ] **Step 1: 实现页面**（结构自上而下）：
  1. 状态卡行（3 卡）：`scheduler.status`（enabled/running/last_scan_time/interval_minutes → **下轮时间=last_scan_time+interval 近似值**，未启用显示开关引导）；`scheduler.statistics`（success/failed）；`statistics.pending`（待重试）。mount 时拉取 + 30s 定时刷新（unmount 清除）。
  2. 进行中任务卡：订阅 `taskProgress`；`status==='running'` 才渲染；总进度 `completed_movies/total_movies`；当前影片 step + **爬虫状态列**（`current_movie.crawlers` 每项一行：名字 + status 徽章 + detail，失败红/成功绿/运行中转圈/跳过灰）；完成时显示结果摘要 + "查看记录"链到 `#/library`。
  3. 最近刮削记录：`scheduler.records?page=1&page_size=6`，横向卡片（封面经 `/api/files/image`，Task 8 的 probe 逻辑先做成 `ui/cover.js` 共享模块：渲染名 404 → 试 `.png`/`.webp` → 番号占位块；文件名由 `config.summarizer.path`… 读 `cover.basename_pattern` 渲染）。本 Task 先内联简单版，Task 8 抽模块。
  4. 主 CTA「扫描」：模态内目录树（`files.browse` 逐级）→ 选中后显示**输出路径预览**（`config.get()` 的 `output_folder_pattern` + 默认变量渲染示例路径，如 `/app/media/output/{num}/`）→ `tasks.scan({root})` + `tasks.start`。
- [ ] **Step 2: 部署冒烟 + 人工验收**：触发一次真实扫描（media 放测试视频），仪表盘实时看到：进度条动、爬虫列逐个变绿/红（5 个爬虫）、完成摘要出现；`#/legacy/tasks` 旧页同时可用。
- [ ] **Step 3: Commit** `feat(webui): dashboard — status cards, live per-crawler progress, scan CTA`

---

## Task 8: 影片库 — 记录主视图

**Files:**
- Create: `avradar/webui/js/pages/library.js`、`avradar/webui/js/ui/cover.js`
- Modify: `avradar/webui/css/pages.css`

- [ ] **Step 1: cover.js 抽模块**（probe 逻辑：pattern 渲染名 → 404 试 `.png` → `.webp` → 占位；接受 `{output_dir, dvdid}` 与 config）。
- [ ] **Step 2: 记录卡片列表**：`scheduler.records?status=&search=&page=&page_size=`；卡片 = 封面 / 番号 / 状态徽章 / 输入 files → 输出 output_dir / 尝试次数 / 失败时 error_message；状态筛选 tab（全部/成功/失败/待处理——失败即重试队列）；搜索框（防抖 300ms）；分页器。mount 拉取 + 订阅 `taskProgress`（任务完成自动刷新第一页）。
- [ ] **Step 3: 单卡操作**：失败卡「重试」（**新组合逻辑**：`root = files[0] 的父目录` → `tasks.scan({root})` → 响应里找该 dvdid 的 movie → `tasks.start({movies:[该movie], root})`；找不到则 toast 提示）；成功卡勾选进批量。
- [ ] **Step 4: 批量操作**：多选条（全选/清空）→「删除文件」（`batch-delete-files`，仅 success 可选，非 success 勾选禁用）与「移除记录」（循环 `DELETE /api/scheduler/record`，逐条聚合结果）；确认模态。
- [ ] **Step 5: 部署冒烟 + 人工验收**：对 DASS-510 记录走一遍：封面加载/占位、重试按钮链路（可造一个失败记录验证）、批量移除。
- [ ] **Step 6: Commit** `feat(webui): library records view — filters, covers, retry, batch ops`

---

## Task 9: 影片库 — 任务历史次级 tab

**Files:** Modify: `avradar/webui/js/pages/library.js`

- [ ] **Step 1: 页内 tab**（影片记录 | 任务历史）：任务历史 = `scheduler.logs` 分页列表（scanned/processed/success/failed 计数、trigger_type、起止时间、耗时）+ 行展开 `scheduler.logs/{id}` 详情；顶部「清空」走现有 `/logs/clear` + 确认模态。
- [ ] **Step 2: 部署冒烟**：验证本地容器里已有真实执行日志（今天产生的）渲染正常。
- [ ] **Step 3: Commit** `feat(webui): execution-history secondary tab in library`

---

## Task 10: 爬虫页 — 选择器 + 测试/cookie 平移

**Files:** Create: `avradar/webui/js/pages/crawlers.js`

- [ ] **Step 1: 选择器**：`api.crawlers.list()`（含 `CRAWLER_INFO` 的 cookie_type）+ `api.config.get().crawler.selection` 合成视图：按类型分组（普通/fc2/cid/getchu/gyutto）；每行 = 启用开关 + 徽章（none=免登录 / login=需 cookie / builtin=内置年龄验证）+ 组内上移/下移按钮（交换数组相邻位）。保存 = 组装 `selection` 对象 → `api.config.put`（schema 校验兜底）→ toast。
- [ ] **Step 2: 平移现有功能**：单爬虫测试（结果徽章 + 耗时）、全部测试、cookie 查看/编辑（逻辑从 legacy/app.js 对应函数抄，改模块化调用）。
- [ ] **Step 3: 部署冒烟 + 验收**：改 selection 顺序 → `curl -s .../api/config | grep -A6 selection` 确认落盘；跑一次单爬虫测试。**修订（Task 10 质量评审）**：原"`#/legacy/crawlers` 下线（legacy 路由表删该项）"不可行也不必要 —— legacy 是单页整体（initApp 无条件绑定全部内部 tab 的 DOM），按 tab 单独摘除会崩且 Task 12 将整体删除；**legacy 退场统一由 Task 12 承担**，Task 11 的同款步骤同样顺延。
- [ ] **Step 4: Commit** `feat(webui): crawler selection UI with priority reorder + test/cookie migration`

---

## Task 11: 设置页 — 表单 + YAML 高级区

**Files:** Create: `avradar/webui/js/pages/settings.js`

- [ ] **Step 1: 表单区**（分组卡片）：目录（input_directory、basename_pattern、output_folder_pattern、hard_link 开关 — pattern 输入框旁实时预览渲染示例）；定时扫描（enabled/interval_minutes/retry_failed）；网络（proxy_server、timeout、retry）；翻译（engine 下拉 + fields）；WebUI（token — 写入时脱敏显示）。保存 = 深合并 PUT + 错误逐字段标红。
- [ ] **Step 2: 高级区**（默认折叠）：`<details>` 内 YAML 全文 textarea（`api.config.template()` 或 GET 原文），保存走同一 PUT 校验；顶部提示"表单已覆盖常用项"。
- [ ] **Step 3: 部署冒烟 + 验收**：表单改 interval → 保存 → scheduler status 反映；YAML 区改回 → 再验证；`#/legacy/config` 下线。
- [ ] **Step 4: Commit** `feat(webui): settings — validated forms + advanced YAML editor`

---

## Task 12: 旧代码退场 + 终验

**Files:** Delete: `avradar/webui/js/legacy/`、`avradar/webui/css/legacy.css`、`js/pages/legacy.js`；Modify: `js/main.js`（删 legacy 路由与"旧版"入口）

- [ ] **Step 1: 删除旧资产与 legacy 路由**；index.html 清掉旧 script 引用。
- [ ] **Step 2: 全链路终验**（部署冒烟后）：
```bash
uv run pytest unittest/ -m "not online and not exe" -q     # 全绿（除存量2编码失败）
curl -sf http://localhost:8080/health
# 以下 API 检查：若本地部署启用了 webui.token，需附加 -H "X-API-Token: <token>"
curl -s http://localhost:8080/api/scheduler/records | grep -q success
curl -s "http://localhost:8080/api/files/image?path=$(ls -d /path/not/exists 2>/dev/null)" -o /dev/null -w '%{http_code}\n'  # 403/404
```
浏览器四页 + 手机宽度全过一遍；真实扫描一轮看仪表盘爬虫列。
- [ ] **Step 3: Commit** `chore(webui): retire legacy UI, phase P4 complete`

---

## 验收总表（对应 spec）

| spec 要求 | 验收点 |
|---|---|
| 三套记录概念收敛 | Task 8/9：影片记录主视图 + 任务历史次级 tab，history 队列=失败筛选 |
| 执行模型显性化 | Task 7：扫描模态显示输出路径预览 |
| 爬虫选择结构化 | Task 10 |
| 每爬虫状态列 | Task 1-3（后端）+ Task 6/7（消费） |
| 封面缩略图 | Task 4（端点）+ Task 8（probe） |
| 响应式 | Task 5 起，各 Task 人工验收含 375px 宽度 |
| 旧功能不回退 | 各 Task 的 legacy 对照 + Task 12 全量终验 |
