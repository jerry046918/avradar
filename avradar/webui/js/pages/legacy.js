// 旧版界面壳：注入旧 index.html 正文 DOM + 动态加载旧三件套脚本
// 旧 app.js 是 DOMContentLoaded->initApp 的一次性全局经典脚本，
// 不能作为模块常驻引入（新骨架 DOM 会让它当场崩），因此：
//   mount   -> 注入旧 DOM -> 依次加载 api.js -> websocket.js -> legacy/app.js
//              （每个 await onload 再下一个，模块级标记保证只执行一次）
//              -> 全部就绪后手动调全局 initApp()（DOMContentLoaded 早已触发）
//   unmount -> 仅移除旧 DOM（由路由清空 main 完成）；脚本与全局变量保留，
//              下次 mount 重注 DOM 后再调 initApp()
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

// 三件套只加载一次（重复加载会因顶层 const/函数声明直接抛错）。
// promise 记忆化：并发 mount 共享同一次加载；失败时清空记忆，下次 mount 可重试。
let scriptsPromise = null;

function loadScript(src) {
  return new Promise((resolve, reject) => {
    const s = document.createElement('script');
    s.src = src;
    s.onload = () => resolve();
    s.onerror = () => reject(new Error('旧版脚本加载失败: ' + src));
    document.head.appendChild(s);
  });
}

function ensureLegacyScripts() {
  if (!scriptsPromise) {
    scriptsPromise = (async () => {
      await loadScript('/static/js/api.js');
      await loadScript('/static/js/websocket.js');
      await loadScript('/static/js/legacy/app.js');
    })().catch(e => {
      scriptsPromise = null;   // 允许下次 mount 重试
      throw e;
    });
  }
  return scriptsPromise;
}

export async function mount(container) {
  container.innerHTML = LEGACY_DOM;
  try {
    await ensureLegacyScripts();
  } catch (e) {
    console.error(e);
    toast('旧版界面加载失败：' + e.message, 'error');
    container.innerHTML = '<div class="empty-state">旧版脚本加载失败，请检查网络后刷新页面重试</div>';
    return;
  }
  // 脚本加载期间用户可能已导航离开：旧 DOM 不在文档中则放弃启动
  if (!document.getElementById('config-tab')?.isConnected) return;
  // DOMContentLoaded 早已触发，手动启动旧应用（经典脚本顶层函数即全局）
  if (typeof initApp !== 'function') {
    console.error('legacy: 旧 app.js 未定义全局 initApp');
    return;
  }
  initApp();
}

export function unmount() {
  // 仅移除旧 DOM（路由已清空 main）；脚本与全局变量保留给下次 mount
}
