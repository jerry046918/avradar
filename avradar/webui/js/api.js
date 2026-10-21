// AVRadar API 客户端（ES module）：按后端 router 分组（config/crawlers/tasks/files/scheduler）
// 统一封装：
//   - 非 2xx 抛 ApiError（带 status 与后端 detail）
//   - 401 → 弹 token 重输模态（ui/modal），输入后保存令牌并重放原请求一次；
//     并发多个 401 共享同一次模态，取消则按原状态抛错
//   - token 存 localStorage（沿用旧 key 'avradar_token'），请求头 X-API-Token
//   - 令牌变更后通知 ws.js 立即按新 token 重连
import { openModal } from './ui/modal.js';
import { el } from './ui/dom.js';
import { reconnect } from './ws.js';

const BASE = '/api';
export const TOKEN_KEY = 'avradar_token';

/** API 错误：message 即后端 detail（旧实现语义），另附 status 方便调用方分支 */
export class ApiError extends Error {
    constructor(status, detail) {
        super(detail || `HTTP ${status}`);
        this.name = 'ApiError';
        this.status = status;
        this.detail = detail;
    }
}

/**
 * 统一取可读错误文案：ApiError 取后端 detail（构造时已并入 message），
 * 网络层原生 TypeError 取 message。供各页 toast/错误行共用
 */
export function errText(e) {
    return (e && (e.detail || e.message)) || '未知错误';
}

// ---------- 令牌管理 ----------

export function getToken() {
    return localStorage.getItem(TOKEN_KEY) || '';
}

export function setToken(token) {
    localStorage.setItem(TOKEN_KEY, token);
    // 令牌变更后 WS 需用新 token 重连
    reconnect();
}

export function clearToken() {
    localStorage.removeItem(TOKEN_KEY);
    reconnect();
}

// ---------- 401 令牌重输模态（并发去重） ----------

let pendingPrompt = null;

function openTokenModal() {
    return new Promise(resolve => {
        const input = el('input', {
            type: 'password',
            placeholder: '访问令牌',
            autocomplete: 'off',
            style: { width: '100%', boxSizing: 'border-box' },
        });
        const overlay = openModal({
            title: '需要访问令牌',
            body: el('div', {},
                el('p', {}, '服务器开启了访问鉴权，请输入 AVRadar 访问令牌：'),
                input),
            actions: [
                { label: '取消', onClick: () => resolve(null) },
                { label: '确定', className: 'btn-primary', onClick: () => resolve(input.value.trim()) },
            ],
        });
        input.focus();
        // ESC / 遮罩点击关闭时按钮回调不会触发：元素被移除即视为结束，
        // 已输入内容照常采纳，否则按取消（null）处理，避免 Promise 悬挂
        new MutationObserver((_records, obs) => {
            if (!overlay.isConnected) {
                obs.disconnect();
                resolve(input.value.trim() || null);
            }
        }).observe(document.getElementById('modal-root'), { childList: true });
    });
}

function promptForToken() {
    if (!pendingPrompt) {
        pendingPrompt = openTokenModal().finally(() => { pendingPrompt = null; });
    }
    return pendingPrompt;
}

// ---------- 请求核心 ----------

async function fetchRaw(method, path, data = null, _retried = false) {
    const options = { method, headers: {} };
    // DELETE 也允许 JSON 体（如 DELETE /scheduler/record 的 {key}）
    if (data != null && method !== 'GET' && method !== 'HEAD') {
        options.headers['Content-Type'] = 'application/json';
        options.body = JSON.stringify(data);
    }
    const token = getToken();
    if (token) options.headers['X-API-Token'] = token;

    let response;
    try {
        response = await fetch(`${BASE}${path}`, options);
    } catch (error) {
        // 网络层错误（断网/服务不可达）
        console.error(`API Error [${method} ${path}]:`, error);
        throw error;
    }

    if (response.status === 401 && !_retried) {
        const input = await promptForToken();
        if (input) {
            setToken(input);
            return fetchRaw(method, path, data, true);
        }
        // 用户取消：落到下方按 401 抛错
    }
    return response;
}

/**
 * 泛用 JSON 请求（旧 API.request 的签名）：非 2xx 抛 ApiError
 */
export async function request(method, path, data = null) {
    const response = await fetchRaw(method, path, data);
    const text = await response.text();
    let result = null;
    if (text) {
        try { result = JSON.parse(text); } catch { /* 非 JSON 响应体，保持 null */ }
    }
    if (!response.ok) {
        const error = new ApiError(response.status, result?.detail);
        console.error(`API Error [${method} ${path}]:`, error.message);
        throw error;
    }
    return result;
}

// ---------- 分组 API（路径/参数/响应形状与后端 @router 一一对应） ----------

export const api = {

    /** 统一错误文案（ApiError.detail / TypeError.message），页面共用 */
    errText,

    /** ---- /api/config 配置 ---- */
    config: {
        /** GET /config 当前配置（敏感字段脱敏） */
        get: () => request('GET', '/config'),
        /** PUT /config 深度合并更新配置 */
        put: (data) => request('PUT', '/config', data),
        /** GET /config/template 配置模板文本 */
        template: () => request('GET', '/config/template'),
        /** GET /config/folders 目录配置（input_directory/move_files/hard_link 等） */
        folders: () => request('GET', '/config/folders'),
        /** PUT /config/folders 更新目录配置 */
        putFolders: (data) => request('PUT', '/config/folders', data),
        /** POST /config/save 显式触发保存（PUT 已落盘，保留旧端点） */
        save: () => request('POST', '/config/save'),
    },

    /** ---- /api/crawlers 爬虫 ---- */
    crawlers: {
        /** GET /crawlers 爬虫列表（id/name/url/cookie_type 等） */
        list: () => request('GET', '/crawlers'),
        /** GET /crawlers/{id} 单个爬虫详情 */
        get: (id) => request('GET', `/crawlers/${id}`),
        /** GET /crawlers/{id}/cookies 读取已配置 cookie */
        cookies: (id) => request('GET', `/crawlers/${id}/cookies`),
        /** PUT /crawlers/{id}/cookies 写入 cookie（body: {cookies: {name:value}}） */
        putCookies: (id, cookies) => request('PUT', `/crawlers/${id}/cookies`, { cookies }),
        /** POST /crawlers/{id}/test 连通性测试（success/response_time_ms） */
        test: (id) => request('POST', `/crawlers/${id}/test`),
        /** POST /crawlers/test-all 批量测试（results 数组） */
        testAll: () => request('POST', '/crawlers/test-all'),
    },

    /** ---- /api/tasks 任务 ---- */
    tasks: {
        /** POST /tasks/scan 扫描目录（body: {root}）→ {success,total,movies} */
        scan: (root) => request('POST', '/tasks/scan', { root }),
        /** POST /tasks/start 开始刮削（body: {movies,root}） */
        start: (movies, root) => request('POST', '/tasks/start', { movies, root }),
        /** POST /tasks/stop 停止当前任务 */
        stop: () => request('POST', '/tasks/stop'),
        /** GET /tasks/status 任务状态 */
        status: () => request('GET', '/tasks/status'),
        /** GET /tasks/progress 任务进度（WS 断连时的轮询降级数据源） */
        progress: () => request('GET', '/tasks/progress'),
    },

    /** ---- /api/files 文件 ---- */
    files: {
        /** GET /files/browse?path= 浏览子目录（path 省略 = 媒体根） */
        browse: (path = null) => request('GET',
            path ? `/files/browse?path=${encodeURIComponent(path)}` : '/files/browse'),
        /** GET /files/media-dir 媒体根目录与一级子目录 */
        mediaDir: () => request('GET', '/files/media-dir'),
        /** GET /files/list?path= 列目录内容（含文件与大小） */
        list: (path) => request('GET', `/files/list?path=${encodeURIComponent(path)}`),
        /** POST /files/create-folder?path= 新建目录 */
        createFolder: (path) => request('POST', `/files/create-folder?path=${encodeURIComponent(path)}`),
        /**
         * GET /files/image?path= 读取媒体目录内图片。
         * 返回 blob: URL——<img src> 无法携带鉴权头，token 模式下直连原路径必 401，
         * 因此由 fetch 携带 token 取回后转对象 URL；调用方用完负责 URL.revokeObjectURL
         */
        image: async (path) => {
            const response = await fetchRaw('GET', `/files/image?path=${encodeURIComponent(path)}`);
            if (!response.ok) {
                let detail = null;
                try { detail = (await response.json())?.detail; } catch { /* 无 JSON 体 */ }
                const error = new ApiError(response.status, detail);
                console.error(`API Error [GET /files/image]:`, error.message);
                throw error;
            }
            return URL.createObjectURL(await response.blob());
        },
    },

    /** ---- /api/scheduler 定时扫描 / 刮削记录 / 执行日志 ---- */
    scheduler: {
        /** GET /scheduler/status 调度器状态（enabled/running/interval_minutes/...） */
        status: () => request('GET', '/scheduler/status'),
        /** POST /scheduler/configure 更新调度配置（enabled/interval_minutes/retry_failed） */
        configure: (config) => request('POST', '/scheduler/configure', config),
        /** POST /scheduler/trigger 立即触发一轮定时扫描 */
        trigger: () => request('POST', '/scheduler/trigger'),
        /** GET /scheduler/records?status=&page=&page_size=&search=&favorite= 分页记录列表 */
        records: (status = 'all', page = 1, pageSize = 50, search = null, favorite = null) => {
            let url = `/scheduler/records?status=${status}&page=${page}&page_size=${pageSize}`;
            if (search) url += `&search=${encodeURIComponent(search)}`;
            if (favorite !== null) url += `&favorite=${favorite}`;
            return request('GET', url);
        },
        /** GET /scheduler/statistics 记录统计（total/success/failed/pending） */
        statistics: () => request('GET', '/scheduler/statistics'),
        /** GET /scheduler/logs?page=&page_size= 分页执行日志 */
        logs: (page = 1, pageSize = 20) =>
            request('GET', `/scheduler/logs?page=${page}&page_size=${pageSize}`),
        /** GET /scheduler/logs/{id} 单条执行日志详情（含 details 明细） */
        logDetail: (logId) => request('GET', `/scheduler/logs/${logId}`),
        /** GET /scheduler/logs-statistics 执行日志统计 */
        logsStatistics: () => request('GET', '/scheduler/logs-statistics'),
        /** POST /scheduler/logs/clear 清空执行日志 */
        clearLogs: () => request('POST', '/scheduler/logs/clear'),
        /** DELETE /scheduler/logs/{id} 删除单条执行日志 */
        deleteLog: (logId) => request('DELETE', `/scheduler/logs/${logId}`),
        /** POST /scheduler/clear-records 按状态清除记录（body: {status}） */
        clearRecords: (status = null) => request('POST', '/scheduler/clear-records', { status }),
        /** POST /scheduler/clear-history 清除扫描历史（旧端点） */
        clearHistory: () => request('POST', '/scheduler/clear-history'),
        /** DELETE /scheduler/record 删除单条记录（body: {key}） */
        deleteRecord: (key) => request('DELETE', '/scheduler/record', { key }),
        /** POST /scheduler/batch-delete-files 批量删除记录及关联文件（body: {keys}） */
        batchDeleteFiles: (keys) => request('POST', '/scheduler/batch-delete-files', { keys }),
        /** POST /scheduler/backfill-output-dir 为成功记录补全输出目录 */
        backfillOutputDir: () => request('POST', '/scheduler/backfill-output-dir'),
        /** POST /scheduler/record/favorite 切换收藏（body: {key, favorite}） */
        favorite: (key, favorite) => request('POST', '/scheduler/record/favorite', { key, favorite }),
        /** GET /scheduler/retention 清理配置与状态（expired_count 等） */
        retentionStatus: () => request('GET', '/scheduler/retention'),
        /** GET /scheduler/retention/preview 到期预览（items 含 remaining_days/size_bytes） */
        retentionPreview: () => request('GET', '/scheduler/retention/preview'),
        /** POST /scheduler/retention/configure 更新清理配置并即时起停线程 */
        retentionConfigure: (cfg) => request('POST', '/scheduler/retention/configure', cfg),
        /** POST /scheduler/retention/run 手动立即清理一轮，直出报告 */
        retentionRun: () => request('POST', '/scheduler/retention/run'),
        /** GET /scheduler/deletions 删除台账分页（含 statistics 累计释放） */
        deletions: (page = 1, pageSize = 20, search = null) => {
            let url = `/scheduler/deletions?page=${page}&page_size=${pageSize}`;
            if (search) url += `&search=${encodeURIComponent(search)}`;
            return request('GET', url);
        },
        /** POST /scheduler/deletions/clear 清空删除台账 */
        deletionsClear: () => request('POST', '/scheduler/deletions/clear'),
    },
};
