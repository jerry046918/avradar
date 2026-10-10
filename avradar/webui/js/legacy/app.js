/**
 * AVRadar 主应用
 */

// 全局状态
const app = {
    scannedMovies: [],
    taskRunning: false,
    browseCallback: null,  // 目录选择回调
    currentBrowsePath: null,
    mediaDir: null,
    subdirectories: [],
    schedulerStatus: null,
    // 历史记录状态
    history: {
        currentPage: 1,
        pageSize: 50,
        statusFilter: 'all',
        searchQuery: '',
        statistics: { total: 0, success: 0, failed: 0, pending: 0 }
    },
    // 执行日志状态
    executionLogs: {
        currentPage: 1,
        pageSize: 10
    }
};

/**
 * 初始化应用
 */
function initApp() {
    // 初始化标签页切换
    initTabs();

    // 初始化配置页面
    initConfigPage();

    // 初始化爬虫管理页面
    initCrawlersPage();

    // 初始化任务监控页面
    initTasksPage();

    // 初始化历史记录页面
    initHistoryPage();

    // 初始化模态框
    initModal();

    // 初始化目录浏览器
    initDirectoryBrowser();

    // 连接 WebSocket
    initWebSocket();

    // 加载配置
    loadConfig();

    // 加载媒体目录信息
    loadMediaDirs();
}

/**
 * 初始化目录浏览器
 */
function initDirectoryBrowser() {
    // 绑定浏览按钮事件
    document.getElementById('browse-input').addEventListener('click', () => {
        showDirectoryPicker((selectedPath) => {
            document.getElementById('input-directory').value = selectedPath;
            // 同步更新扫描目录
            document.getElementById('scan-directory').value = selectedPath;
        });
    });

    document.getElementById('browse-output').addEventListener('click', () => {
        showDirectoryPicker((selectedPath) => {
            const currentPattern = document.getElementById('output-pattern').value;
            // 如果当前有模板变量，追加到选择的路径后面
            if (currentPattern && currentPattern.includes('{')) {
                const existingVars = currentPattern.match(/\{[^}]+\}/g);
                if (existingVars) {
                    document.getElementById('output-pattern').value = selectedPath + '/' + existingVars.join('/');
                    return;
                }
            }
            document.getElementById('output-pattern').value = selectedPath + '/{num}';
        });
    });
}

/**
 * 显示目录选择器
 */
async function showDirectoryPicker(onSelect) {
    app.browseCallback = onSelect;

    // 显示模态框
    const modal = document.getElementById('directory-modal');
    modal.classList.add('show');

    // 从媒体目录开始浏览
    await loadDirectory(null);
}

/**
 * 加载目录内容
 */
async function loadDirectory(path) {
    const container = document.getElementById('directory-list');
    const currentPathEl = document.getElementById('current-browse-path');

    container.innerHTML = '<div class="loading">加载中...</div>';

    try {
        const result = await API.files.browse(path);

        currentPathEl.textContent = result.current_path;
        app.currentBrowsePath = result.current_path;

        let html = '';

        // 添加选择当前目录选项
        html += `
            <div class="dir-item select-current" onclick="selectDirectory('${result.current_path}')">
                <span class="dir-icon">✓</span>
                <span class="dir-name">选择当前目录: ${result.current_path}</span>
            </div>
        `;

        // 添加父目录选项
        if (result.parent_path) {
            html += `
                <div class="dir-item parent" onclick="loadDirectory('${result.parent_path}')">
                    <span class="dir-icon">📁</span>
                    <span class="dir-name">.. (上级目录)</span>
                </div>
            `;
        }

        // 添加子目录
        if (result.directories.length === 0) {
            html += '<div class="no-dirs">此目录下没有子目录</div>';
        } else {
            for (const dir of result.directories) {
                html += `
                    <div class="dir-item" onclick="loadDirectory('${escapeHtml(dir.path)}')">
                        <span class="dir-icon">📁</span>
                        <span class="dir-name">${escapeHtml(dir.name)}</span>
                        <span class="dir-path">${escapeHtml(dir.path)}</span>
                    </div>
                `;
            }
        }

        container.innerHTML = html;

    } catch (error) {
        container.innerHTML = `<div class="error">加载失败: ${error.message}</div>`;
    }
}

/**
 * 选择目录
 */
function selectDirectory(path) {
    if (app.browseCallback) {
        app.browseCallback(path);
    }
    closeDirectoryPicker();
}

/**
 * 关闭目录选择器
 */
function closeDirectoryPicker() {
    const modal = document.getElementById('directory-modal');
    modal.classList.remove('show');
    app.browseCallback = null;
}

/**
 * 创建新文件夹
 */
async function createNewFolder() {
    const folderName = document.getElementById('new-folder-name').value.trim();
    if (!folderName) {
        showToast('请输入文件夹名称', 'warning');
        return;
    }

    if (!app.currentBrowsePath) {
        showToast('请先选择一个目录', 'warning');
        return;
    }

    const newPath = app.currentBrowsePath + '/' + folderName;

    try {
        await API.files.createFolder(newPath);
        showToast('文件夹已创建', 'success');
        document.getElementById('new-folder-name').value = '';
        // 刷新当前目录
        await loadDirectory(app.currentBrowsePath);
    } catch (error) {
        showToast('创建文件夹失败: ' + error.message, 'error');
    }
}

/**
 * 加载媒体目录信息
 */
async function loadMediaDirs() {
    try {
        const result = await API.files.getMediaDir();
        if (result.success) {
            // 如果配置中没有设置输入目录，显示媒体目录让用户选择
            const inputDir = document.getElementById('input-directory').value;
            const scanDir = document.getElementById('scan-directory').value;

            // 保存媒体根目录供后续使用
            app.mediaDir = result.media_dir;
            app.subdirectories = result.subdirectories;
        }
    } catch (error) {
        console.error('加载媒体目录失败:', error);
    }
}

/**
 * 加载定时扫描设置
 */
async function loadSchedulerConfig() {
    try {
        const result = await API.scheduler.getStatus();
        if (result.success) {
            const status = result.status;
            document.getElementById('auto-scan').checked = status.enabled;
            document.getElementById('scan-interval').value = status.interval_minutes;
            document.getElementById('retry-failed').checked = status.retry_failed;

            updateSchedulerStatus(status);
        }
    } catch (error) {
        console.error('加载定时设置失败:', error);
    }
}

/**
 * 更新调度器状态显示
 */
function updateSchedulerStatus(status) {
    const statusEl = document.getElementById('scheduler-status');
    if (statusEl) {
        let statusText = status.enabled ? (status.running ? '运行中' : '已停止') : '未启用';
        let statusClass = status.enabled ? (status.running ? 'running' : 'stopped') : 'disabled';

        if (status.last_scan_time) {
            const lastScan = new Date(status.last_scan_time).toLocaleString();
            statusText += ` | 上次扫描: ${lastScan}`;
        }

        statusEl.textContent = statusText;
        statusEl.className = `scheduler-status ${statusClass}`;
    }
}

/**
 * 初始化标签页切换
 */
function initTabs() {
    const navBtns = document.querySelectorAll('.nav-btn');
    const tabs = document.querySelectorAll('.tab');

    navBtns.forEach(btn => {
        btn.addEventListener('click', () => {
            const tabId = btn.dataset.tab;

            // 更新按钮状态
            navBtns.forEach(b => b.classList.remove('active'));
            btn.classList.add('active');

            // 切换标签页
            tabs.forEach(tab => {
                tab.classList.toggle('active', tab.id === `${tabId}-tab`);
            });
        });
    });
}

/**
 * 初始化配置页面
 */
function initConfigPage() {
    // 保存目录配置
    document.getElementById('save-config').addEventListener('click', async () => {
        const inputDir = document.getElementById('input-directory').value;
        const outputPattern = document.getElementById('output-pattern').value;
        const moveFiles = document.getElementById('move-files').checked;
        const hardLink = document.getElementById('hard-link').checked;

        try {
            // 更新目录配置
            await API.config.setFolders({
                input_directory: inputDir || null,
                output_folder_pattern: outputPattern || null
            });

            // 更新文件处理配置
            await API.config.update({
                summarizer: {
                    move_files: moveFiles,
                    path: {
                        hard_link: hardLink
                    }
                }
            });

            showToast('配置已保存', 'success');

            // 同步更新扫描目录
            if (inputDir) {
                document.getElementById('scan-directory').value = inputDir;
            }
        } catch (error) {
            showToast('保存配置失败: ' + error.message, 'error');
        }
    });

    // 保存定时设置
    document.getElementById('save-schedule').addEventListener('click', async () => {
        const enabled = document.getElementById('auto-scan').checked;
        const intervalMinutes = parseInt(document.getElementById('scan-interval').value) || 30;
        const retryFailed = document.getElementById('retry-failed').checked;

        try {
            const result = await API.scheduler.configure({
                enabled: enabled,
                interval_minutes: intervalMinutes,
                retry_failed: retryFailed
            });

            if (result.success) {
                showToast('定时设置已保存', 'success');
                updateSchedulerStatus(result.status);
            }
        } catch (error) {
            showToast('保存定时设置失败: ' + error.message, 'error');
        }
    });

    // 查看模板
    document.getElementById('view-template').addEventListener('click', async () => {
        try {
            const result = await API.config.getTemplate();
            showModal('配置模板', `<pre>${escapeHtml(result.template)}</pre>`);
        } catch (error) {
            showToast('获取模板失败: ' + error.message, 'error');
        }
    });

    // 加载定时设置
    loadSchedulerConfig();
}

/**
 * 加载配置
 */
async function loadConfig() {
    try {
        const result = await API.config.getFolders();
        if (result.success) {
            const folders = result.folders;
            // 只有配置有值时才显示
            if (folders.input_directory) {
                document.getElementById('input-directory').value = folders.input_directory;
                document.getElementById('scan-directory').value = folders.input_directory;
            }
            if (folders.output_folder_pattern) {
                document.getElementById('output-pattern').value = folders.output_folder_pattern;
            }
            document.getElementById('move-files').checked = folders.move_files;
            document.getElementById('hard-link').checked = folders.hard_link;
        }
    } catch (error) {
        console.error('加载配置失败:', error);
    }
}

/**
 * 初始化爬虫管理页面
 */
function initCrawlersPage() {
    // 测试全部爬虫
    document.getElementById('test-all-crawlers').addEventListener('click', async () => {
        showToast('开始测试所有爬虫连通性...', 'info');

        try {
            const result = await API.crawlers.testAll();
            if (result.success) {
                updateCrawlersTestResults(result.results);
                const successCount = result.results.filter(r => r.success).length;
                showToast(`测试完成: ${successCount}/${result.results.length} 个爬虫连接正常`, 'success');
            }
        } catch (error) {
            showToast('测试失败: ' + error.message, 'error');
        }
    });

    // 加载爬虫列表
    loadCrawlers();
}

/**
 * 加载爬虫列表
 */
async function loadCrawlers() {
    const container = document.getElementById('crawlers-list');
    container.innerHTML = '<div class="loading">加载中...</div>';

    try {
        const result = await API.crawlers.list();
        if (result.success) {
            container.innerHTML = result.crawlers.map(crawler => {
                // 根据cookie类型显示不同的标签
                let cookieBadge = '';
                if (crawler.cookie_type === 'none') {
                    cookieBadge = '';
                } else if (crawler.cookie_type === 'builtin') {
                    cookieBadge = '<span class="cookie-badge builtin">内置验证</span>';
                } else if (crawler.cookie_type === 'auto') {
                    cookieBadge = '<span class="cookie-badge auto">自动获取</span>';
                } else if (crawler.cookie_type === 'login') {
                    cookieBadge = crawler.has_custom_cookies
                        ? '<span class="cookie-badge configured">已配置</span>'
                        : '<span class="cookie-badge needed">需要登录</span>';
                }

                // 只有需要登录cookie的爬虫才显示Cookie按钮
                const cookieButton = crawler.needs_cookie_config
                    ? `<button class="btn btn-small btn-secondary" onclick="editCookies('${crawler.id}')">Cookie</button>`
                    : '';

                return `
                    <div class="crawler-card" data-id="${crawler.id}">
                        <div class="crawler-header">
                            <span class="crawler-name">${crawler.name}</span>
                            <span class="crawler-status pending" id="status-${crawler.id}">未测试</span>
                        </div>
                        <div class="crawler-url">${crawler.url || '无URL'}</div>
                        <div class="crawler-meta">
                            ${crawler.cookie_note ? `<span class="cookie-note">${crawler.cookie_note}</span>` : ''}
                        </div>
                        <div class="crawler-actions">
                            ${cookieBadge}
                            <button class="btn btn-small btn-secondary" onclick="testCrawler('${crawler.id}')">测试</button>
                            ${cookieButton}
                        </div>
                    </div>
                `;
            }).join('');
        }
    } catch (error) {
        container.innerHTML = `<div class="loading" style="color: var(--danger-color);">加载失败: ${error.message}</div>`;
    }
}

/**
 * 测试单个爬虫
 */
async function testCrawler(id) {
    const statusEl = document.getElementById(`status-${id}`);
    statusEl.textContent = '测试中...';
    statusEl.className = 'crawler-status pending';

    try {
        const result = await API.crawlers.test(id);
        statusEl.textContent = result.success ? `${result.response_time_ms}ms` : '失败';
        statusEl.className = `crawler-status ${result.success ? 'success' : 'failed'}`;
    } catch (error) {
        statusEl.textContent = '错误';
        statusEl.className = 'crawler-status failed';
    }
}

/**
 * 编辑 Cookie
 */
async function editCookies(id) {
    try {
        const result = await API.crawlers.getCookies(id);
        const cookies = result.cookies || {};

        let html = `
            <div class="cookie-editor" id="cookie-editor">
                <div class="help-text">每行一个 Cookie，格式: name=value</div>
                <textarea id="cookie-text" style="width: 100%; height: 200px; font-family: monospace; padding: 10px; border: 1px solid var(--border-color); border-radius: 6px;">${escapeHtml(Object.entries(cookies).map(([k, v]) => `${k}=${v}`).join('\n'))}</textarea>
            </div>
        `;

        showModal(`编辑 ${id} 的 Cookie`, html, async () => {
            const text = document.getElementById('cookie-text').value;
            const newCookies = {};

            text.split('\n').forEach(line => {
                const trimmed = line.trim();
                if (trimmed && trimmed.includes('=')) {
                    const idx = trimmed.indexOf('=');
                    const name = trimmed.substring(0, idx).trim();
                    const value = trimmed.substring(idx + 1).trim();
                    if (name) {
                        newCookies[name] = value;
                    }
                }
            });

            try {
                await API.crawlers.setCookies(id, newCookies);
                showToast('Cookie 已保存', 'success');
                loadCrawlers(); // 刷新列表
            } catch (error) {
                showToast('保存 Cookie 失败: ' + error.message, 'error');
            }
        });
    } catch (error) {
        showToast('获取 Cookie 失败: ' + error.message, 'error');
    }
}

/**
 * 更新爬虫测试结果
 */
function updateCrawlersTestResults(results) {
    results.forEach(result => {
        const statusEl = document.getElementById(`status-${result.crawler_id}`);
        if (statusEl) {
            statusEl.textContent = result.success ? `${result.response_time_ms}ms` : '失败';
            statusEl.className = `crawler-status ${result.success ? 'success' : 'failed'}`;
        }
    });
}

/**
 * 初始化任务监控页面
 */
function initTasksPage() {
    // 扫描影片
    document.getElementById('scan-movies').addEventListener('click', scanMovies);

    // 开始刮削
    document.getElementById('start-scraping').addEventListener('click', startScraping);

    // 停止任务
    document.getElementById('stop-scraping').addEventListener('click', stopScraping);
}

/**
 * 初始化历史记录页面
 */
function initHistoryPage() {
    // 状态过滤
    document.getElementById('history-status-filter').addEventListener('change', (e) => {
        app.history.statusFilter = e.target.value;
        app.history.currentPage = 1;
        loadHistoryRecords();
    });

    // 搜索
    let searchTimeout;
    document.getElementById('history-search').addEventListener('input', (e) => {
        clearTimeout(searchTimeout);
        searchTimeout = setTimeout(() => {
            app.history.searchQuery = e.target.value.trim();
            app.history.currentPage = 1;
            loadHistoryRecords();
        }, 300);
    });

    // 刷新按钮
    document.getElementById('refresh-history').addEventListener('click', () => {
        loadHistoryRecords();
        loadHistoryStatistics();
        loadExecutionLogs();
    });

    // 清除记录按钮
    document.getElementById('clear-history-records').addEventListener('click', showClearHistoryDialog);

    // 全选复选框
    document.getElementById('select-all-records').addEventListener('change', (e) => {
        const checkboxes = document.querySelectorAll('.record-checkbox:not(:disabled)');
        checkboxes.forEach(cb => { cb.checked = e.target.checked; });
        updateBatchDeleteButton();
    });

    // 批量删除按钮
    document.getElementById('batch-delete-files').addEventListener('click', batchDeleteFiles);

    // 补全路径按钮
    document.getElementById('backfill-output-dir').addEventListener('click', backfillOutputDir);

    // 执行日志相关事件
    const refreshExecLogsBtn = document.getElementById('refresh-exec-logs');
    if (refreshExecLogsBtn) {
        refreshExecLogsBtn.addEventListener('click', loadExecutionLogs);
    }

    const clearExecLogsBtn = document.getElementById('clear-exec-logs');
    if (clearExecLogsBtn) {
        clearExecLogsBtn.addEventListener('click', clearExecutionLogs);
    }

    // 立即扫描一次（触发定时任务的手动执行入口）
    const triggerScanBtn = document.getElementById('trigger-scan-now');
    if (triggerScanBtn) {
        triggerScanBtn.addEventListener('click', async () => {
            if (!confirm('立即按当前输入目录扫描并刮削一次？')) return;
            triggerScanBtn.disabled = true;
            try {
                const result = await API.scheduler.trigger();
                if (result.success) {
                    showToast(result.message || '已触发扫描', 'success');
                    setTimeout(loadExecutionLogs, 2000);
                } else {
                    showToast(result.message || '触发失败', 'error');
                }
            } catch (error) {
                showToast(`触发失败: ${error.message}`, 'error');
            } finally {
                triggerScanBtn.disabled = false;
            }
        });
    }

    // 初始加载
    loadHistoryRecords();
    loadHistoryStatistics();
    loadExecutionLogs();
}

/**
 * 加载历史记录
 */
async function loadHistoryRecords() {
    const container = document.getElementById('history-list');
    container.innerHTML = '<div class="loading">加载中...</div>';

    try {
        const result = await API.scheduler.getRecords(
            app.history.statusFilter,
            app.history.currentPage,
            app.history.pageSize,
            app.history.searchQuery || null
        );

        if (result.success) {
            displayHistoryRecords(result.records);
            displayHistoryPagination(result.pagination);

            // 更新统计信息
            app.history.statistics = result.statistics;
            updateStatisticsDisplay(result.statistics);
        }
    } catch (error) {
        container.innerHTML = `<div class="error">加载失败: ${error.message}</div>`;
    }
}

/**
 * 加载统计信息
 */
async function loadHistoryStatistics() {
    try {
        const result = await API.scheduler.getStatistics();
        if (result.success) {
            app.history.statistics = result.statistics;
            updateStatisticsDisplay(result.statistics);
        }
    } catch (error) {
        console.error('加载统计信息失败:', error);
    }
}

/**
 * 更新统计信息显示
 */
function updateStatisticsDisplay(stats) {
    const statsContainer = document.getElementById('history-stats');
    if (!statsContainer) return;

    const items = statsContainer.querySelectorAll('.stat-item');
    if (items.length >= 4) {
        items[0].querySelector('.stat-value').textContent = stats.total;
        items[1].querySelector('.stat-value').textContent = stats.success;
        items[2].querySelector('.stat-value').textContent = stats.failed;
        items[3].querySelector('.stat-value').textContent = stats.pending;
    }
}

/**
 * 显示历史记录列表
 */
function displayHistoryRecords(records) {
    const container = document.getElementById('history-list');

    if (records.length === 0) {
        container.innerHTML = '<div class="empty-state">暂无记录</div>';
        return;
    }

    container.innerHTML = records.map(record => {
        const statusClass = record.status;
        const statusText = getStatusText(record.status);
        const movieId = record.dvdid || record.cid || '未知';
        const files = record.files || [];
        const lastAttempt = record.last_attempt ? new Date(record.last_attempt).toLocaleString() : '-';
        const canSelect = record.status === 'success';
        const tooltip = (canSelect && !record.output_dir)
            ? 'title="该记录无输出目录信息，仅删除源文件"'
            : '';

        return `
            <div class="history-item ${statusClass}">
                <div class="history-item-wrapper">
                    <div class="history-item-select">
                        <input type="checkbox" class="record-checkbox" data-key="${escapeHtml(movieId)}" ${canSelect ? '' : 'disabled'} ${tooltip} onchange="updateBatchDeleteButton()">
                    </div>
                    <div class="history-item-content">
                        <div class="history-item-header">
                            <span class="history-item-id">${escapeHtml(movieId)}</span>
                            <span class="history-item-status ${statusClass}">${statusText}</span>
                        </div>
                        <div class="history-item-paths">
                            ${files.length > 0 ? files.map(f => `<div class="path-row"><span class="path-label">输入</span><span class="path-value" title="${escapeHtml(f)}">${escapeHtml(f)}</span></div>`).join('') : ''}
                            ${record.output_dir
                                ? `<div class="path-row"><span class="path-label path-label-output">输出</span><span class="path-value" title="${escapeHtml(record.output_dir)}">${escapeHtml(record.output_dir)}</span></div>`
                                : (record.status === 'success'
                                    ? '<div class="path-row"><span class="path-label path-label-missing">输出</span><span class="path-value path-value-missing">未记录</span></div>'
                                    : '')}
                        </div>
                        <div class="history-item-footer">
                            <span class="history-item-time">最后尝试: ${lastAttempt}</span>
                            ${record.attempt_count > 0 ? `<span class="history-item-attempts">尝试次数: ${record.attempt_count}</span>` : ''}
                            ${record.error_message ? `<span class="history-item-error" title="${escapeHtml(record.error_message)}">错误: ${escapeHtml(record.error_message.substring(0, 50))}${record.error_message.length > 50 ? '...' : ''}</span>` : ''}
                        </div>
                        <div class="history-item-actions">
                            <button class="btn btn-small btn-secondary" onclick="retryRecord('${escapeHtml(movieId)}')" ${record.status === 'success' ? 'disabled' : ''}>重试</button>
                            <button class="btn btn-small btn-danger" onclick="deleteHistoryRecord('${escapeHtml(movieId)}', ${canSelect})">删除</button>
                        </div>
                    </div>
                </div>
            </div>
        `;
    }).join('');

    // Reset select-all checkbox state
    document.getElementById('select-all-records').checked = false;
    updateBatchDeleteButton();
}

/**
 * 显示分页控件
 */
function displayHistoryPagination(pagination) {
    const container = document.getElementById('history-pagination');

    if (pagination.total_pages <= 1) {
        container.innerHTML = `<div class="pagination-info">共 ${pagination.total} 条记录</div>`;
        return;
    }

    let html = `<div class="pagination-info">共 ${pagination.total} 条记录，第 ${pagination.page}/${pagination.total_pages} 页</div>`;
    html += '<div class="pagination-controls">';

    // 上一页
    html += `<button class="btn btn-small btn-secondary" onclick="goToHistoryPage(${pagination.page - 1})" ${pagination.page <= 1 ? 'disabled' : ''}>上一页</button>`;

    // 页码
    const maxButtons = 5;
    let startPage = Math.max(1, pagination.page - Math.floor(maxButtons / 2));
    let endPage = Math.min(pagination.total_pages, startPage + maxButtons - 1);

    if (endPage - startPage < maxButtons - 1) {
        startPage = Math.max(1, endPage - maxButtons + 1);
    }

    if (startPage > 1) {
        html += `<button class="btn btn-small btn-secondary" onclick="goToHistoryPage(1)">1</button>`;
        if (startPage > 2) {
            html += '<span class="pagination-ellipsis">...</span>';
        }
    }

    for (let i = startPage; i <= endPage; i++) {
        if (i === pagination.page) {
            html += `<button class="btn btn-small btn-primary">${i}</button>`;
        } else {
            html += `<button class="btn btn-small btn-secondary" onclick="goToHistoryPage(${i})">${i}</button>`;
        }
    }

    if (endPage < pagination.total_pages) {
        if (endPage < pagination.total_pages - 1) {
            html += '<span class="pagination-ellipsis">...</span>';
        }
        html += `<button class="btn btn-small btn-secondary" onclick="goToHistoryPage(${pagination.total_pages})">${pagination.total_pages}</button>`;
    }

    // 下一页
    html += `<button class="btn btn-small btn-secondary" onclick="goToHistoryPage(${pagination.page + 1})" ${pagination.page >= pagination.total_pages ? 'disabled' : ''}>下一页</button>`;

    html += '</div>';
    container.innerHTML = html;
}

/**
 * 跳转到指定页
 */
function goToHistoryPage(page) {
    if (page < 1) return;
    app.history.currentPage = page;
    loadHistoryRecords();
}

/**
 * 删除历史记录
 */
async function deleteHistoryRecord(key, hasFiles) {
    const msg = hasFiles
        ? `确定要删除 "${key}" 吗？\n\n此操作将同时删除关联的源文件和输出目录，不可恢复。`
        : `确定要删除记录 "${key}" 吗？`;
    if (!confirm(msg)) {
        return;
    }

    try {
        if (hasFiles) {
            const result = await API.scheduler.batchDeleteFiles([key]);
            if (result.success) {
                const r = result.results[0];
                if (r && r.success) {
                    const parts = [];
                    if (r.deleted_output_dir) parts.push('输出目录');
                    if (r.deleted_source_files && r.deleted_source_files.length > 0) parts.push(`${r.deleted_source_files.length} 个源文件`);
                    showToast(`已删除 "${key}"${parts.length ? '（含' + parts.join('、') + '）' : ''}`, 'success');
                    if (r.warnings && r.warnings.length > 0) {
                        showToast(r.warnings.join('; '), 'warning');
                    }
                } else {
                    showToast(r ? r.error : '删除失败', 'error');
                }
            }
        } else {
            const result = await API.scheduler.deleteRecord(key);
            if (result.success) {
                showToast(result.message, 'success');
            } else {
                showToast(result.message, 'warning');
            }
        }
        loadHistoryRecords();
        loadHistoryStatistics();
    } catch (error) {
        showToast('删除失败: ' + error.message, 'error');
    }
}

/**
 * 重试记录（跳转到任务监控页面进行刮削）
 */
function retryRecord(key) {
    showToast(`请扫描包含 "${key}" 的目录后进行刮削`, 'info');
    // 切换到任务监控标签页
    document.querySelector('.nav-btn[data-tab="tasks"]').click();
}

/**
 * 更新批量删除按钮状态
 */
function updateBatchDeleteButton() {
    const selected = document.querySelectorAll('.record-checkbox:checked');
    const btn = document.getElementById('batch-delete-files');
    btn.disabled = selected.length === 0;
    if (selected.length > 0) {
        btn.textContent = `批量删除文件 (${selected.length})`;
    } else {
        btn.textContent = '批量删除文件';
    }
}

/**
 * 批量删除文件
 */
async function batchDeleteFiles() {
    const checkboxes = document.querySelectorAll('.record-checkbox:checked');
    if (checkboxes.length === 0) return;

    const keys = Array.from(checkboxes).map(cb => cb.dataset.key);

    if (!confirm(`确定删除选中的 ${keys.length} 条记录及其所有文件？`)) {
        return;
    }

    const btn = document.getElementById('batch-delete-files');
    btn.disabled = true;
    btn.textContent = '删除中...';

    try {
        const result = await API.scheduler.batchDeleteFiles(keys);

        let successCount = 0;
        let failCount = 0;

        for (const r of result.results) {
            if (r.success) {
                successCount++;
                if (r.warnings && r.warnings.length > 0) {
                    showToast(`${r.key}: ${r.warnings.join('; ')}`, 'warning');
                }
            } else {
                failCount++;
                showToast(`${r.key}: ${r.error}`, 'error');
            }
        }

        if (successCount > 0) {
            showToast(`成功删除 ${successCount} 条记录${failCount > 0 ? `，${failCount} 条失败` : ''}`, 'success');
        }

        loadHistoryRecords();
        loadHistoryStatistics();
    } catch (error) {
        showToast('批量删除失败: ' + error.message, 'error');
    } finally {
        updateBatchDeleteButton();
    }
}

/**
 * 显示清除历史记录对话框
 */
function showClearHistoryDialog() {
    const html = `
        <div class="clear-options">
            <p>请选择要清除的记录类型:</p>
            <div class="clear-option">
                <label>
                    <input type="radio" name="clear-type" value="success" checked>
                    清除成功记录
                </label>
            </div>
            <div class="clear-option">
                <label>
                    <input type="radio" name="clear-type" value="failed">
                    清除失败记录
                </label>
            </div>
            <div class="clear-option">
                <label>
                    <input type="radio" name="clear-type" value="pending">
                    清除待处理记录
                </label>
            </div>
            <div class="clear-option">
                <label>
                    <input type="radio" name="clear-type" value="all">
                    清除所有记录
                </label>
            </div>
        </div>
    `;

    showModal('清除刮削记录', html, async () => {
        const selectedType = document.querySelector('input[name="clear-type"]:checked').value;

        try {
            const result = await API.scheduler.clearRecords(selectedType);
            if (result.success) {
                showToast(result.message, 'success');
                loadHistoryRecords();
                loadHistoryStatistics();
            } else {
                showToast(result.message, 'warning');
            }
        } catch (error) {
            showToast('清除失败: ' + error.message, 'error');
        }
    });
}

// ==================== 执行日志相关函数 ====================

/**
 * 加载执行日志
 */
async function loadExecutionLogs() {
    const container = document.getElementById('execution-logs-list');
    if (!container) return;

    container.innerHTML = '<div class="loading">加载中...</div>';
    loadExecutionLogStats();

    try {
        const result = await API.scheduler.getLogs(
            app.executionLogs.currentPage,
            app.executionLogs.pageSize
        );

        if (result.success) {
            displayExecutionLogs(result.logs);
            displayExecutionLogsPagination(result.pagination);
        }
    } catch (error) {
        container.innerHTML = `<div class="error">加载失败: ${error.message}</div>`;
    }
}

/**
 * 加载执行日志统计（总执行/成功/失败次数）
 */
async function loadExecutionLogStats() {
    const el = document.getElementById('execution-log-stats');
    if (!el) return;
    try {
        const result = await API.scheduler.getLogsStatistics();
        if (result.success) {
            const s = result.statistics;
            const values = el.querySelectorAll('strong');
            if (values.length >= 3) {
                values[0].textContent = s.total_runs ?? 0;
                values[1].textContent = s.success_runs ?? 0;
                values[2].textContent = s.failed_runs ?? 0;
            }
        }
    } catch (e) {
        // 统计卡加载失败不打扰主列表
    }
}

/**
 * 显示执行日志列表
 */
function displayExecutionLogs(logs) {
    const container = document.getElementById('execution-logs-list');
    if (!container) return;

    if (logs.length === 0) {
        container.innerHTML = '<div class="empty-state">暂无执行日志</div>';
        return;
    }

    container.innerHTML = logs.map(log => {
        const startTime = log.start_time ? new Date(log.start_time).toLocaleString() : '-';
        const endTime = log.end_time ? new Date(log.end_time).toLocaleString() : '进行中';
        const duration = log.start_time && log.end_time
            ? Math.round((new Date(log.end_time) - new Date(log.start_time)) / 1000) + '秒'
            : '-';

        const statusClass = log.status;
        const statusText = getStatusText(log.status);
        const triggerText = log.trigger_type === 'manual' ? '手动触发' : '定时触发';

        return `
            <div class="exec-log-item ${statusClass}">
                <div class="exec-log-header">
                    <span class="exec-log-id">#${log.id}</span>
                    <span class="exec-log-trigger">${triggerText}</span>
                    <span class="exec-log-status ${statusClass}">${statusText}</span>
                </div>
                <div class="exec-log-stats">
                    <span>处理: <strong>${log.processed_count}</strong></span>
                    <span>成功: <strong class="text-success">${log.success_count}</strong></span>
                    <span>失败: <strong class="text-danger">${log.failed_count}</strong></span>
                    <span>跳过: <strong>${log.skipped_count}</strong></span>
                </div>
                <div class="exec-log-times">
                    <span>开始: ${startTime}</span>
                    <span>结束: ${endTime}</span>
                    <span>耗时: ${duration}</span>
                </div>
                ${log.error_message ? `<div class="exec-log-error">错误: ${escapeHtml(log.error_message)}</div>` : ''}
                <div class="exec-log-actions">
                    <button class="btn btn-small btn-secondary" onclick="viewExecutionLogDetails('${log.id}')">详情</button>
                    <button class="btn btn-small btn-danger" onclick="deleteExecutionLog('${log.id}')">删除</button>
                </div>
            </div>
        `;
    }).join('');
}

/**
 * 显示执行日志分页
 */
function displayExecutionLogsPagination(pagination) {
    const container = document.getElementById('execution-logs-pagination');
    if (!container) return;

    if (pagination.total_pages <= 1) {
        container.innerHTML = `<div class="pagination-info">共 ${pagination.total} 条日志</div>`;
        return;
    }

    let html = `<div class="pagination-info">共 ${pagination.total} 条日志，第 ${pagination.page}/${pagination.total_pages} 页</div>`;
    html += '<div class="pagination-controls">';

    html += `<button class="btn btn-small btn-secondary" onclick="goToExecLogsPage(${pagination.page - 1})" ${pagination.page <= 1 ? 'disabled' : ''}>上一页</button>`;
    html += `<button class="btn btn-small btn-secondary" onclick="goToExecLogsPage(${pagination.page + 1})" ${pagination.page >= pagination.total_pages ? 'disabled' : ''}>下一页</button>`;

    html += '</div>';
    container.innerHTML = html;
}

/**
 * 跳转到执行日志指定页
 */
function goToExecLogsPage(page) {
    if (page < 1) return;
    app.executionLogs.currentPage = page;
    loadExecutionLogs();
}

/**
 * 查看执行日志详情
 */
async function viewExecutionLogDetails(logId) {
    try {
        const result = await API.scheduler.getLog(logId);
        if (result.success) {
            const log = result.log;
            let detailsHtml = '';

            if (log.details && log.details.length > 0) {
                detailsHtml = `
                    <h4>处理详情</h4>
                    <div class="log-details-list">
                        ${log.details.map(d => `
                            <div class="log-detail-item ${d.status}">
                                <span class="detail-id">${escapeHtml(d.dvdid || d.cid)}</span>
                                <span class="detail-status">${getStatusText(d.status)}</span>
                                ${d.error ? `<span class="detail-error">${escapeHtml(d.error)}</span>` : ''}
                            </div>
                        `).join('')}
                    </div>
                `;
            }

            const html = `
                <div class="exec-log-detail">
                    <div class="detail-row">
                        <label>执行ID:</label>
                        <span>${log.id}</span>
                    </div>
                    <div class="detail-row">
                        <label>触发类型:</label>
                        <span>${log.trigger_type === 'manual' ? '手动触发' : '定时触发'}</span>
                    </div>
                    <div class="detail-row">
                        <label>状态:</label>
                        <span class="exec-log-status ${log.status}">${getStatusText(log.status)}</span>
                    </div>
                    <div class="detail-row">
                        <label>开始时间:</label>
                        <span>${log.start_time ? new Date(log.start_time).toLocaleString() : '-'}</span>
                    </div>
                    <div class="detail-row">
                        <label>结束时间:</label>
                        <span>${log.end_time ? new Date(log.end_time).toLocaleString() : '进行中'}</span>
                    </div>
                    <div class="detail-row">
                        <label>扫描数量:</label>
                        <span>${log.scanned_count}</span>
                    </div>
                    <div class="detail-row">
                        <label>处理数量:</label>
                        <span>${log.processed_count}</span>
                    </div>
                    <div class="detail-row">
                        <label>成功数量:</label>
                        <span class="text-success">${log.success_count}</span>
                    </div>
                    <div class="detail-row">
                        <label>失败数量:</label>
                        <span class="text-danger">${log.failed_count}</span>
                    </div>
                    <div class="detail-row">
                        <label>跳过数量:</label>
                        <span>${log.skipped_count}</span>
                    </div>
                    ${log.error_message ? `
                        <div class="detail-row">
                            <label>错误信息:</label>
                            <span class="text-danger">${escapeHtml(log.error_message)}</span>
                        </div>
                    ` : ''}
                    ${detailsHtml}
                </div>
            `;

            showModal(`执行日志 #${log.id}`, html);
        }
    } catch (error) {
        showToast('获取日志详情失败: ' + error.message, 'error');
    }
}

/**
 * 删除执行日志
 */
async function deleteExecutionLog(logId) {
    if (!confirm(`确定要删除执行日志 #${logId} 吗？`)) {
        return;
    }

    try {
        const result = await API.scheduler.deleteLog(logId);
        if (result.success) {
            showToast(result.message, 'success');
            loadExecutionLogs();
        } else {
            showToast(result.message, 'warning');
        }
    } catch (error) {
        showToast('删除失败: ' + error.message, 'error');
    }
}

/**
 * 清除所有执行日志
 */
async function clearExecutionLogs() {
    if (!confirm('确定要清除所有执行日志吗？此操作不可恢复。')) {
        return;
    }

    try {
        const result = await API.scheduler.clearLogs();
        if (result.success) {
            showToast(result.message, 'success');
            loadExecutionLogs();
        }
    } catch (error) {
        showToast('清除失败: ' + error.message, 'error');
    }
}

/**
 * 扫描影片
 */
async function scanMovies() {
    const directory = document.getElementById('scan-directory').value;
    if (!directory) {
        showToast('请选择扫描目录', 'warning');
        return;
    }

    const btn = document.getElementById('scan-movies');
    btn.disabled = true;
    btn.textContent = '扫描中...';

    try {
        const result = await API.tasks.scan(directory);
        if (result.success) {
            app.scannedMovies = result.movies;
            displayMovies(result.movies);
            showToast(`扫描完成，找到 ${result.total} 部影片`, 'success');
        }
    } catch (error) {
        showToast('扫描失败: ' + error.message, 'error');
    } finally {
        btn.disabled = false;
        btn.textContent = '扫描影片';
    }
}

/**
 * 显示扫描到的影片
 */
function displayMovies(movies) {
    const card = document.getElementById('movies-card');
    const list = document.getElementById('movies-list');
    const count = document.getElementById('movies-count');

    count.textContent = `(${movies.length} 部)`;

    list.innerHTML = movies.map((movie, index) => `
        <div class="movie-item">
            <div>
                <div class="movie-id">${movie.dvdid || movie.cid || '未知ID'}</div>
                <div class="movie-files">${movie.files.length} 个文件</div>
            </div>
            <span class="movie-src">${movie.data_src}</span>
        </div>
    `).join('');

    card.style.display = 'block';
}

/**
 * 开始刮削
 */
async function startScraping() {
    if (app.scannedMovies.length === 0) {
        showToast('请先扫描影片', 'warning');
        return;
    }

    const directory = document.getElementById('scan-directory').value;

    try {
        const result = await API.tasks.start(app.scannedMovies, directory);
        if (result.success) {
            app.taskRunning = true;
            updateTaskButtons(true);
            document.getElementById('progress-card').style.display = 'block';
            showToast(result.message, 'success');
        }
    } catch (error) {
        showToast('启动任务失败: ' + error.message, 'error');
    }
}

/**
 * 停止任务
 */
async function stopScraping() {
    try {
        const result = await API.tasks.stop();
        showToast(result.message, result.success ? 'success' : 'warning');
        if (result.success) {
            app.taskRunning = false;
            updateTaskButtons(false);
        }
    } catch (error) {
        showToast('停止任务失败: ' + error.message, 'error');
    }
}

/**
 * 更新任务按钮状态
 */
function updateTaskButtons(running) {
    document.getElementById('start-scraping').style.display = running ? 'none' : 'inline-block';
    document.getElementById('stop-scraping').style.display = running ? 'inline-block' : 'none';
}

/**
 * 初始化 WebSocket
 */
function initWebSocket() {
    wsClient.on('progress', handleProgress);

    // WS 断连期间降级为 HTTP 轮询进度，避免进度界面卡死
    let pollTimer = null;
    const startPolling = () => {
        if (pollTimer) return;
        pollTimer = setInterval(async () => {
            try {
                const result = await API.tasks.getProgress();
                if (result.success) {
                    handleProgress({ data: result.progress });
                }
            } catch (e) { /* 断线期间的轮询失败忽略，等下一轮 */ }
        }, 3000);
    };
    const stopPolling = () => {
        if (pollTimer) {
            clearInterval(pollTimer);
            pollTimer = null;
        }
    };

    wsClient.on('ws-status', (e) => {
        if (e.connected) {
            stopPolling();
        } else {
            showToast('WebSocket 连接断开，已切换为 HTTP 轮询进度', 'warning');
            startPolling();
        }
    });

    wsClient.connect();
}

/**
 * 处理进度更新
 */
function handleProgress(data) {
    const progress = data.data;

    // 更新总体进度
    document.getElementById('progress-completed').textContent = progress.completed_movies;
    document.getElementById('progress-total').textContent = progress.total_movies;

    const percent = progress.total_movies > 0
        ? Math.round((progress.completed_movies / progress.total_movies) * 100)
        : 0;
    document.getElementById('progress-bar').style.width = `${percent}%`;

    // 更新状态
    const statusEl = document.getElementById('progress-status');
    statusEl.textContent = getStatusText(progress.status);
    statusEl.className = `progress-status ${progress.status}`;

    // 更新当前影片
    const currentMovieEl = document.getElementById('current-movie');
    if (progress.current_movie) {
        currentMovieEl.style.display = 'block';

        const movie = progress.current_movie;
        document.getElementById('current-movie-id').textContent = movie.dvdid;
        document.getElementById('current-step').textContent = movie.step;
        document.getElementById('step-index').textContent = movie.step_index;
        document.getElementById('total-steps').textContent = movie.total_steps;

        const stepPercent = movie.total_steps > 0
            ? Math.round((movie.step_index / movie.total_steps) * 100)
            : 0;
        document.getElementById('step-progress-bar').style.width = `${stepPercent}%`;
    } else {
        currentMovieEl.style.display = 'none';
    }

    // 更新任务状态
    if (progress.status === 'completed') {
        app.taskRunning = false;
        updateTaskButtons(false);
        showToast('所有任务已完成', 'success');
    } else if (progress.status === 'error') {
        app.taskRunning = false;
        updateTaskButtons(false);
        showToast('任务出错: ' + progress.error_message, 'error');
    } else if (progress.status === 'stopped') {
        app.taskRunning = false;
        updateTaskButtons(false);
        showToast('任务已停止', 'warning');
    } else if (progress.status === 'running') {
        app.taskRunning = true;
        updateTaskButtons(true);
    }
}

/**
 * 获取状态文本
 */
function getStatusText(status) {
    const statusMap = {
        'idle': '空闲',
        'pending': '等待中',
        'running': '运行中',
        'success': '成功',
        'completed': '已完成',
        'failed': '失败',
        'error': '错误',
        'stopped': '已停止'
    };
    return statusMap[status] || status;
}

/**
 * 初始化模态框
 */
function initModal() {
    const modal = document.getElementById('modal');

    document.getElementById('modal-close').addEventListener('click', hideModal);
    document.getElementById('modal-cancel').addEventListener('click', hideModal);

    modal.addEventListener('click', (e) => {
        if (e.target === modal) {
            hideModal();
        }
    });
}

/**
 * 显示模态框
 */
function showModal(title, content, onConfirm = null) {
    document.getElementById('modal-title').textContent = title;
    document.getElementById('modal-body').innerHTML = content;

    const confirmBtn = document.getElementById('modal-confirm');
    confirmBtn.style.display = onConfirm ? 'inline-block' : 'none';

    if (onConfirm) {
        confirmBtn.onclick = () => {
            onConfirm();
            hideModal();
        };
    }

    document.getElementById('modal').classList.add('show');
}

/**
 * 隐藏模态框
 */
function hideModal() {
    document.getElementById('modal').classList.remove('show');
}

/**
 * 显示 Toast 提示
 */
function showToast(message, type = 'info') {
    const container = document.getElementById('toast-container');
    const toast = document.createElement('div');
    toast.className = `toast ${type}`;
    toast.textContent = message;

    container.appendChild(toast);

    setTimeout(() => {
        toast.style.opacity = '0';
        toast.style.transform = 'translateX(100%)';
        setTimeout(() => toast.remove(), 300);
    }, 3000);
}

/**
 * HTML 转义
 */
function escapeHtml(text) {
    const div = document.createElement('div');
    div.textContent = text;
    return div.innerHTML;
}

// 导出全局函数
window.testCrawler = testCrawler;
window.editCookies = editCookies;
window.loadDirectory = loadDirectory;
window.selectDirectory = selectDirectory;
window.closeDirectoryPicker = closeDirectoryPicker;
window.createNewFolder = createNewFolder;
window.goToHistoryPage = goToHistoryPage;
window.deleteHistoryRecord = deleteHistoryRecord;
window.retryRecord = retryRecord;
window.goToExecLogsPage = goToExecLogsPage;
window.viewExecutionLogDetails = viewExecutionLogDetails;
window.deleteExecutionLog = deleteExecutionLog;
window.clearExecutionLogs = clearExecutionLogs;
window.updateBatchDeleteButton = updateBatchDeleteButton;

/**
 * 补全历史记录的 output_dir
 */
async function backfillOutputDir() {
    if (!confirm('将根据配置的输出目录模板，为缺少路径的成功记录补全输出目录。是否继续？')) {
        return;
    }

    const btn = document.getElementById('backfill-output-dir');
    btn.disabled = true;
    btn.textContent = '补全中...';

    try {
        const result = await API.scheduler.backfillOutputDir();
        if (result.success) {
            showToast(result.message, 'success');
            loadHistoryRecords();
        }
    } catch (error) {
        showToast('补全失败: ' + error.message, 'error');
    } finally {
        btn.disabled = false;
        btn.textContent = '补全路径';
    }
}
window.batchDeleteFiles = batchDeleteFiles;
window.backfillOutputDir = backfillOutputDir;

// 初始化应用
document.addEventListener('DOMContentLoaded', initApp);
