// 旧版界面壳：注入旧 index.html 正文 DOM + 动态加载旧 app.js + 新模块桥
// 旧 app.js 是 DOMContentLoaded->initApp 的一次性全局经典脚本，引用三个全局：
//   API（31 处调用）/ TokenManager / wsClient（on('progress') 且 initWebSocket 无条件
//   调 wsClient.connect()）。旧 api.js / websocket.js 已删除、由新模块（api.js / ws.js）
//   取代，这些全局由本文件装桥供给：
//     mount   -> 注入旧 DOM -> 装桥（每次重装，wsClient 处理器清空防累积）
//                -> 动态加载旧 legacy/app.js（仅一次，await onload）-> 手动 initApp()
//     unmount -> 退订 store 转发 + 清空处理器 + closeModal()（modal-root 在 #main 外）
import * as store from '../store.js';
import * as apiclient from '../api.js';
import { closeModal } from '../ui/modal.js';
import { toast } from '../ui/toast.js';

const LEGACY_DOM = `
<div id="app">
    <header class="header">
        <h1>AVRadar</h1>
        <div class="connection-status" id="connection-status">
            <span class="status-dot"></span>
            <span class="status-text">未连接</span>
        </div>
    </header>

    <nav class="nav">
        <button class="nav-btn active" data-tab="config">配置</button>
        <button class="nav-btn" data-tab="crawlers">爬虫管理</button>
        <button class="nav-btn" data-tab="tasks">任务监控</button>
        <button class="nav-btn" data-tab="history">刮削记录</button>
    </nav>

    <main class="main">
        <!-- 配置页面 -->
        <section id="config-tab" class="tab active">
            <div class="card">
                <h2>目录配置</h2>
                <div class="form-group">
                    <label for="input-directory">输入目录（待刮削的视频文件）</label>
                    <div class="input-group">
                        <input type="text" id="input-directory" placeholder="点击浏览选择目录">
                        <button class="btn btn-secondary" id="browse-input" type="button">浏览</button>
                    </div>
                    <p class="help-text">选择包含视频文件的目录</p>
                </div>
                <div class="form-group">
                    <label for="output-pattern">输出目录模式</label>
                    <div class="input-group">
                        <input type="text" id="output-pattern" placeholder="例如: /app/media/output/{num}">
                        <button class="btn btn-secondary" id="browse-output" type="button">浏览</button>
                    </div>
                    <p class="help-text">刮削结果保存路径，支持变量: {num}, {title}, {actress} 等</p>
                </div>
                <div class="form-group">
                    <label class="checkbox-label">
                        <input type="checkbox" id="move-files">
                        <span>整理文件到输出目录</span>
                    </label>
                    <p class="help-text">勾选后会整理文件，否则只生成NFO和图片</p>
                </div>
                <div class="form-group">
                    <label class="checkbox-label">
                        <input type="checkbox" id="hard-link">
                        <span>使用硬链接（而非移动文件）</span>
                    </label>
                    <p class="help-text">硬链接可以节省磁盘空间，但要求输入输出在同一文件系统</p>
                </div>
                <div class="form-actions">
                    <button class="btn btn-primary" id="save-config">保存配置</button>
                </div>
            </div>

            <div class="card">
                <h2>定时扫描</h2>
                <div class="form-group">
                    <label class="checkbox-label">
                        <input type="checkbox" id="auto-scan">
                        <span>启用定时自动扫描</span>
                    </label>
                </div>
                <div class="form-group">
                    <label for="scan-interval">扫描间隔（分钟）</label>
                    <input type="number" id="scan-interval" min="1" max="1440" value="30">
                    <p class="help-text">每隔多少分钟自动扫描输入目录</p>
                </div>
                <div class="form-group">
                    <label class="checkbox-label">
                        <input type="checkbox" id="retry-failed">
                        <span>重试失败的影片</span>
                    </label>
                    <p class="help-text">每次扫描时重新尝试之前刮削失败的影片</p>
                </div>
                <div class="form-actions">
                    <button class="btn btn-primary" id="save-schedule">保存定时设置</button>
                    <button class="btn btn-secondary" id="trigger-scan-now">立即扫描一次</button>
                </div>
            </div>

            <div class="card">
                <h2>配置模板</h2>
                <p class="help-text">查看完整的配置模板，了解所有可用的配置选项。</p>
                <button class="btn btn-secondary" id="view-template">查看模板</button>
            </div>
        </section>

        <!-- 爬虫管理页面 -->
        <section id="crawlers-tab" class="tab">
            <div class="card">
                <h2>爬虫列表</h2>
                <div class="actions">
                    <button class="btn btn-primary" id="test-all-crawlers">测试全部连通性</button>
                </div>
                <div class="crawlers-grid" id="crawlers-list">
                    <div class="loading">加载中...</div>
                </div>
            </div>
        </section>

        <!-- 任务监控页面 -->
        <section id="tasks-tab" class="tab">
            <div class="card">
                <h2>扫描影片</h2>
                <div class="form-group">
                    <label>扫描目录（使用配置中的输入目录）</label>
                    <div class="input-group">
                        <input type="text" id="scan-directory" readonly placeholder="请先在配置页面设置输入目录">
                    </div>
                    <p class="help-text">扫描目录自动使用配置页面中保存的输入目录</p>
                </div>
                <div class="form-actions">
                    <button class="btn btn-primary" id="scan-movies">扫描影片</button>
                </div>
            </div>

            <div class="card" id="movies-card" style="display: none;">
                <h2>扫描结果 <span id="movies-count"></span></h2>
                <div class="movies-list" id="movies-list"></div>
                <div class="form-actions">
                    <button class="btn btn-primary" id="start-scraping">开始刮削</button>
                    <button class="btn btn-danger" id="stop-scraping" style="display: none;">停止任务</button>
                </div>
            </div>

            <div class="card" id="progress-card" style="display: none;">
                <h2>处理进度</h2>
                <div class="progress-info">
                    <div class="progress-stats">
                        <span>总进度: <strong id="progress-completed">0</strong> / <strong id="progress-total">0</strong></span>
                        <span class="progress-status" id="progress-status">空闲</span>
                    </div>
                    <div class="progress-bar-container">
                        <div class="progress-bar" id="progress-bar"></div>
                    </div>
                </div>
                <div class="current-movie" id="current-movie" style="display: none;">
                    <h3>当前处理: <span id="current-movie-id"></span></h3>
                    <div class="movie-steps">
                        <div class="step-info">
                            <span>步骤: <span id="current-step">-</span></span>
                            <span>(<span id="step-index">0</span> / <span id="total-steps">0</span>)</span>
                        </div>
                        <div class="step-progress-bar-container">
                            <div class="step-progress-bar" id="step-progress-bar"></div>
                        </div>
                    </div>
                </div>
            </div>
        </section>

        <!-- 刮削记录页面 -->
        <section id="history-tab" class="tab">
            <div class="card">
                <h2>刮削统计</h2>
                <div class="history-stats" id="history-stats">
                    <div class="stat-item total">
                        <span class="stat-value">0</span>
                        <span class="stat-label">总计</span>
                    </div>
                    <div class="stat-item success">
                        <span class="stat-value">0</span>
                        <span class="stat-label">成功</span>
                    </div>
                    <div class="stat-item failed">
                        <span class="stat-value">0</span>
                        <span class="stat-label">失败</span>
                    </div>
                    <div class="stat-item pending">
                        <span class="stat-value">0</span>
                        <span class="stat-label">待处理</span>
                    </div>
                </div>
            </div>

            <div class="card">
                <h2>定时任务执行日志</h2>
                <div class="execution-log-stats" id="execution-log-stats">
                    <span>总执行: <strong>0</strong> 次</span>
                    <span>成功: <strong>0</strong> 次</span>
                    <span>失败: <strong>0</strong> 次</span>
                </div>
                <div class="execution-logs-list" id="execution-logs-list">
                    <div class="loading">加载中...</div>
                </div>
                <div class="execution-logs-pagination" id="execution-logs-pagination"></div>
            </div>

            <div class="card">
                <h2>刮削记录</h2>
                <div class="history-filters">
                    <div class="filter-group">
                        <label>状态筛选:</label>
                        <select id="history-status-filter">
                            <option value="all">全部</option>
                            <option value="success">成功</option>
                            <option value="failed">失败</option>
                            <option value="pending">待处理</option>
                        </select>
                    </div>
                    <div class="filter-group">
                        <label>搜索:</label>
                        <input type="text" id="history-search" placeholder="搜索ID或文件名...">
                    </div>
                    <div class="filter-actions">
                        <label class="checkbox-label batch-select-all">
                            <input type="checkbox" id="select-all-records">
                            <span>全选</span>
                        </label>
                        <button class="btn btn-danger" id="batch-delete-files" disabled>批量删除文件</button>
                        <button class="btn btn-secondary" id="backfill-output-dir">补全路径</button>
                        <button class="btn btn-secondary" id="refresh-history">刷新</button>
                        <button class="btn btn-danger" id="clear-history-records">清除记录</button>
                    </div>
                </div>
                <div class="history-list" id="history-list">
                    <div class="loading">加载中...</div>
                </div>
                <div class="history-pagination" id="history-pagination">
                    <!-- 分页控件 -->
                </div>
            </div>
        </section>
    </main>

    <!-- 模态框 -->
    <div class="modal" id="modal">
        <div class="modal-content">
            <div class="modal-header">
                <h3 id="modal-title">标题</h3>
                <button class="modal-close" id="modal-close">&times;</button>
            </div>
            <div class="modal-body" id="modal-body"></div>
            <div class="modal-footer">
                <button class="btn btn-secondary" id="modal-cancel">取消</button>
                <button class="btn btn-primary" id="modal-confirm">确定</button>
            </div>
        </div>
    </div>

    <!-- 目录选择器模态框 -->
    <div class="modal" id="directory-modal">
        <div class="modal-content directory-picker">
            <div class="modal-header">
                <h3>选择目录</h3>
                <button class="modal-close" onclick="closeDirectoryPicker()">&times;</button>
            </div>
            <div class="modal-body">
                <div class="current-path">
                    当前路径: <strong id="current-browse-path">/</strong>
                </div>
                <div class="new-folder-section">
                    <input type="text" id="new-folder-name" placeholder="新文件夹名称">
                    <button class="btn btn-small btn-secondary" onclick="createNewFolder()">新建文件夹</button>
                </div>
                <div class="directory-list" id="directory-list">
                    <div class="loading">加载中...</div>
                </div>
            </div>
            <div class="modal-footer">
                <button class="btn btn-secondary" onclick="closeDirectoryPicker()">取消</button>
            </div>
        </div>
    </div>

    <!-- Toast 提示 -->
    <div class="toast-container" id="toast-container"></div>
</div>
`;

// ==================== 旧全局桥 ====================

/**
 * window.API：旧方法名 → 新 api 分组方法。
 * 映射自旧 app.js 的 31 处 API.* 调用点（config 6 / crawlers 5 / tasks 5 /
 * files 4 / scheduler 13，去重后按组罗列）；泛用 request() 照旧签名保留。
 */
function buildLegacyAPI() {
    const { api, request } = apiclient;
    return {
        request: (method, path, data) => request(method, path, data),
        config: {
            get: api.config.get,
            update: api.config.put,          // 旧 update → 新 put
            getFolders: api.config.folders,
            setFolders: api.config.putFolders,
            save: api.config.save,
            getTemplate: api.config.template,
        },
        crawlers: {
            list: api.crawlers.list,
            get: api.crawlers.get,
            getCookies: api.crawlers.cookies,
            setCookies: api.crawlers.putCookies,
            test: api.crawlers.test,
            testAll: api.crawlers.testAll,
        },
        tasks: {
            scan: api.tasks.scan,
            start: api.tasks.start,
            stop: api.tasks.stop,
            getStatus: api.tasks.status,
            getProgress: api.tasks.progress,
        },
        files: {
            browse: api.files.browse,
            list: api.files.list,
            getMediaDir: api.files.mediaDir,
            createFolder: api.files.createFolder,
            image: api.files.image,
        },
        scheduler: {
            getStatus: api.scheduler.status,
            configure: api.scheduler.configure,
            trigger: api.scheduler.trigger,
            getHistory: () => request('GET', '/scheduler/history'),   // 旧端点，新 api 未收录
            clearHistory: api.scheduler.clearHistory,
            getRecords: api.scheduler.records,
            getStatistics: api.scheduler.statistics,
            deleteRecord: api.scheduler.deleteRecord,
            clearRecords: api.scheduler.clearRecords,
            getLogs: api.scheduler.logs,
            getLog: api.scheduler.logDetail,
            deleteLog: api.scheduler.deleteLog,
            clearLogs: api.scheduler.clearLogs,
            getLogsStatistics: api.scheduler.logsStatistics,
            batchDeleteFiles: api.scheduler.batchDeleteFiles,
            backfillOutputDir: api.scheduler.backfillOutputDir,
        },
    };
}

// wsClient 事件桥：旧 emitter 语义（on/off + 多处理器）
const wsHandlers = new Map();        // evt -> [fn]
let unsubProgress = null;            // store.taskProgress → 'progress' 事件的转发退订句柄
let unsubConnState = null;           // wsConnected → 旧页头指示灯的订阅退订句柄

function emit(evt, payload) {
    (wsHandlers.get(evt) || []).forEach(fn => {
        try {
            fn(payload);
        } catch (e) {
            console.error(`legacy wsClient handler error [${evt}]:`, e);
        }
    });
}

function buildLegacyWsClient() {
    return {
        on(evt, fn) {
            if (!wsHandlers.has(evt)) wsHandlers.set(evt, []);
            wsHandlers.get(evt).push(fn);
        },
        off(evt, fn) {
            const arr = wsHandlers.get(evt);
            if (!arr) return;
            const i = arr.indexOf(fn);
            if (i > -1) arr.splice(i, 1);
        },
        // 新 ws.js 已随 main.js 常连并自带重连，旧 initWebSocket() 的
        // wsClient.connect() 与旧 TokenManager.set 的 clearReconnectTimer() 在此吞掉
        connect() {},
        disconnect() {},
        clearReconnectTimer() {},
        send() {},
    };
}

/**
 * 装桥（每次 mount 重装）。重装前必须清空 wsClient 处理器与 store 转发订阅：
 * 旧 initApp 每次都重注册 on('progress') 且从不 off，不清会逐次累积。
 */
function installBridges() {
    wsHandlers.clear();
    unsubProgress?.();
    unsubConnState?.();

    window.API = buildLegacyAPI();
    window.TokenManager = {
        KEY: apiclient.TOKEN_KEY,
        get: apiclient.getToken,
        set: apiclient.setToken,      // 内部会触发 WS 按新 token 重连（等价旧行为）
        clear: apiclient.clearToken,
    };
    window.wsClient = buildLegacyWsClient();

    // 'progress' 事件：store.taskProgress → 旧 handler 载荷形状 { data }
    //（旧 websocket.js 剥掉 type 后透传，handleProgress 读的是 data.data）
    unsubProgress = store.subscribe('taskProgress', data => emit('progress', { data }));

    // 旧页头 #connection-status 指示灯（旧 websocket.js updateStatus 的职责）；
    // 订阅即回放现值，mount 后立刻反映当前连接状态
    unsubConnState = store.subscribe('wsConnected', ok => {
        const statusEl = document.getElementById('connection-status');
        if (!statusEl) return;
        statusEl.querySelector('.status-dot')?.classList.toggle('connected', ok);
        const text = statusEl.querySelector('.status-text');
        if (text) text.textContent = ok ? '已连接' : '未连接';
    });

    // 注：旧代码 wsClient.on('ws-status', fn) 注册后从未被触发——旧实现把连接状态
    // 发的是 window CustomEvent 而非 emitter 事件。桥保持该语义，不把 wsConnected
    // 转发为 'ws-status' 事件，避免激活旧页的 HTTP 轮询降级
    //（其 pollTimer 离开旧页后不会停止，会留下跨页常驻定时器）。
}

// ==================== 加载与挂载 ====================

// 旧 app.js 只加载一次（重复加载会因顶层 const/函数声明直接抛错）。
// promise 记忆化：并发 mount 共享同一次加载；失败时清空记忆，下次 mount 可重试。
let scriptsPromise = null;
let mountGen = 0;   // I-R1 守卫：加载窗口内快速离开又返回时不 double-initApp

function loadScript(src) {
  return new Promise((resolve, reject) => {
    const s = document.createElement('script');
    s.src = src;
    s.onload = () => resolve();
    s.onerror = () => reject(new Error('旧版脚本加载失败: ' + src));
    document.head.appendChild(s);
  });
}

function ensureLegacyApp() {
  if (!scriptsPromise) {
    scriptsPromise = loadScript('/static/js/legacy/app.js').catch(e => {
      scriptsPromise = null;   // 允许下次 mount 重试
      throw e;
    });
  }
  return scriptsPromise;
}

export async function mount(container) {
  const gen = ++mountGen;
  container.innerHTML = LEGACY_DOM;
  installBridges();
  try {
    await ensureLegacyApp();
  } catch (e) {
    if (gen !== mountGen) return;   // 用户已离开，过期实例不再写错误占位
    console.error(e);
    toast('旧版界面加载失败：' + e.message, 'error');
    container.innerHTML = '<div class="empty-state">旧版脚本加载失败，请检查网络后刷新页面重试</div>';
    return;
  }
  // 双守卫（Task 6 质量评审 Issue 1）：gen 只在 legacy 重新 mount 时递增，
  // 离开 legacy 去其他页（unmount 清 DOM 但不动 gen）的情况由 isConnected 兜住，
  // 两个条件互补 —— 过期实例一律不得对已脱离的 DOM 调 initApp
  if (gen !== mountGen || !document.getElementById('config-tab')?.isConnected) return;
  // DOMContentLoaded 早已触发，手动启动旧应用（经典脚本顶层函数即全局）
  if (typeof initApp !== 'function') {
    console.error('legacy: 旧 app.js 未定义全局 initApp');
    return;
  }
  initApp();
}

export function unmount() {
  // 退订 store 转发并清空处理器；脚本与全局变量保留给下次 mount（只加载一次）
  unsubProgress?.();
  unsubProgress = null;
  unsubConnState?.();
  unsubConnState = null;
  wsHandlers.clear();
  // 页面协议约定：页面拥有打开的 modal 时必须在 unmount 调 closeModal()——
  // modal-root 在 #main 外，路由清空 #main 带不走遮罩（如 token 重输模态）
  closeModal();
}
