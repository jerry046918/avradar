/**
 * AVRadar API 客户端
 */

/**
 * 访问令牌管理：服务器配置了 token 时，所有 API 请求与 WebSocket 连接都携带
 */
const TokenManager = {
    KEY: 'avradar_token',

    get() {
        return localStorage.getItem(this.KEY) || '';
    },

    set(token) {
        localStorage.setItem(this.KEY, token);
        // 令牌变更后重连 WebSocket（新令牌通过连接 URL 携带）
        if (window.wsClient) {
            window.wsClient.clearReconnectTimer();
            window.wsClient.connect();
        }
    }
};

const API = {
    baseUrl: '/api',

    /**
     * 发送 HTTP 请求（401 时提示输入令牌并重试一次）
     */
    async request(method, path, data = null, _retried = false) {
        const options = {
            method,
            headers: {
                'Content-Type': 'application/json'
            }
        };

        const token = TokenManager.get();
        if (token) {
            options.headers['X-API-Token'] = token;
        }

        if (data && (method === 'POST' || method === 'PUT')) {
            options.body = JSON.stringify(data);
        }

        try {
            const response = await fetch(`${this.baseUrl}${path}`, options);

            if (response.status === 401 && !_retried) {
                const input = window.prompt('访问被拒绝(401)。请输入 AVRadar 访问令牌：');
                if (input) {
                    TokenManager.set(input.trim());
                    return API.request(method, path, data, true);
                }
            }

            const result = await response.json();

            if (!response.ok) {
                throw new Error(result.detail || `HTTP ${response.status}`);
            }

            return result;
        } catch (error) {
            console.error(`API Error [${method} ${path}]:`, error);
            throw error;
        }
    },

    // 配置相关 API
    config: {
        async get() {
            return API.request('GET', '/config');
        },

        async update(data) {
            return API.request('PUT', '/config', data);
        },

        async getFolders() {
            return API.request('GET', '/config/folders');
        },

        async setFolders(data) {
            return API.request('PUT', '/config/folders', data);
        },

        async save() {
            return API.request('POST', '/config/save');
        },

        async getTemplate() {
            return API.request('GET', '/config/template');
        }
    },

    // 爬虫相关 API
    crawlers: {
        async list() {
            return API.request('GET', '/crawlers');
        },

        async get(id) {
            return API.request('GET', `/crawlers/${id}`);
        },

        async getCookies(id) {
            return API.request('GET', `/crawlers/${id}/cookies`);
        },

        async setCookies(id, cookies) {
            return API.request('PUT', `/crawlers/${id}/cookies`, { cookies });
        },

        async test(id) {
            return API.request('POST', `/crawlers/${id}/test`);
        },

        async testAll() {
            return API.request('POST', '/crawlers/test-all');
        }
    },

    // 任务相关 API
    tasks: {
        async scan(root) {
            return API.request('POST', '/tasks/scan', { root });
        },

        async start(movies, root) {
            return API.request('POST', '/tasks/start', { movies, root });
        },

        async stop() {
            return API.request('POST', '/tasks/stop');
        },

        async getStatus() {
            return API.request('GET', '/tasks/status');
        },

        async getProgress() {
            return API.request('GET', '/tasks/progress');
        }
    },

    // 文件系统相关 API
    files: {
        async browse(path = null) {
            const url = path ? `/files/browse?path=${encodeURIComponent(path)}` : '/files/browse';
            return API.request('GET', url);
        },

        async list(path) {
            return API.request('GET', `/files/list?path=${encodeURIComponent(path)}`);
        },

        async getMediaDir() {
            return API.request('GET', '/files/media-dir');
        },

        async createFolder(path) {
            return API.request('POST', `/files/create-folder?path=${encodeURIComponent(path)}`);
        }
    },

    // 定时扫描相关 API
    scheduler: {
        async getStatus() {
            return API.request('GET', '/scheduler/status');
        },

        async configure(config) {
            return API.request('POST', '/scheduler/configure', config);
        },

        async trigger() {
            return API.request('POST', '/scheduler/trigger');
        },

        async getHistory() {
            return API.request('GET', '/scheduler/history');
        },

        async clearHistory() {
            return API.request('POST', '/scheduler/clear-history');
        },

        // 新增：获取所有记录（分页）
        async getRecords(status = 'all', page = 1, pageSize = 50, search = null) {
            let url = `/scheduler/records?status=${status}&page=${page}&page_size=${pageSize}`;
            if (search) {
                url += `&search=${encodeURIComponent(search)}`;
            }
            return API.request('GET', url);
        },

        // 新增：获取统计信息
        async getStatistics() {
            return API.request('GET', '/scheduler/statistics');
        },

        // 新增：删除单条记录
        async deleteRecord(key) {
            return API.request('DELETE', '/scheduler/record', { key });
        },

        // 新增：清除指定状态的记录
        async clearRecords(status = null) {
            return API.request('POST', '/scheduler/clear-records', { status });
        },

        // 执行日志相关
        async getLogs(page = 1, pageSize = 20) {
            return API.request('GET', `/scheduler/logs?page=${page}&page_size=${pageSize}`);
        },

        async getLog(logId) {
            return API.request('GET', `/scheduler/logs/${logId}`);
        },

        async deleteLog(logId) {
            return API.request('DELETE', `/scheduler/logs/${logId}`);
        },

        async clearLogs() {
            return API.request('POST', '/scheduler/logs/clear');
        },

        async getLogsStatistics() {
            return API.request('GET', '/scheduler/logs-statistics');
        },

        async batchDeleteFiles(keys) {
            return API.request('POST', '/scheduler/batch-delete-files', { keys });
        },

        async backfillOutputDir() {
            return API.request('POST', '/scheduler/backfill-output-dir');
        }
    }
};

// 导出
window.API = API;
