// WebSocket 进度通道（常连，由 main.js 启动时 connect）
// - 服务端配置 token 时校验握手 ?token=（缺失/错误 → 4401 关闭），
//   本模块从 localStorage 取 token 拼入 URL，key 与 api.js 的 TOKEN_KEY 一致
// - 断线指数退避重连：1s 起步、30s 封顶、+0~500ms 抖动
// - progress 消息写入 store.taskProgress（含 current_movie.crawlers），页面订阅渲染
import * as store from './store.js';

const TOKEN_KEY = 'avradar_token';   // 与 api.js 保持一致（api.js 会复用并 re-export）

let ws = null;
let attempt = 0;          // 退避计数（连接成功后清零）
let timer = null;         // 待执行的重连定时器
let intentional = false;  // 主动关闭时不走自动重连

function socketUrl() {
    const token = localStorage.getItem(TOKEN_KEY) || '';
    const qs = token ? `?token=${encodeURIComponent(token)}` : '';
    const proto = location.protocol === 'https:' ? 'wss' : 'ws';
    return `${proto}://${location.host}/ws/progress${qs}`;
}

export function connect() {
    clearTimeout(timer);
    // 已有连接或在途握手则不重复建连
    if (ws && (ws.readyState === WebSocket.CONNECTING || ws.readyState === WebSocket.OPEN)) return;
    intentional = false;
    ws = new WebSocket(socketUrl());
    ws.onopen = () => {
        attempt = 0;
        store.set('wsConnected', true);
    };
    ws.onmessage = (e) => {
        let msg;
        try { msg = JSON.parse(e.data); } catch { return; }   // 心跳/异常帧忽略
        if (msg?.type === 'progress') store.set('taskProgress', msg.data);
    };
    ws.onclose = () => {
        store.set('wsConnected', false);
        if (intentional) return;
        // 指数退避 + 抖动：连续失败越久间隔越长，封顶 30s
        const delay = Math.min(30000, 1000 * 2 ** attempt++) + Math.random() * 500;
        timer = setTimeout(connect, delay);
    };
    ws.onerror = () => { /* onerror 后必触发 onclose，重连统一由 onclose 处理 */ };
}

/** 摘除当前连接的全部回调再关闭：旧 socket 的 onclose 不会误触发重连/状态翻转 */
function teardown() {
    if (!ws) return;
    const old = ws;
    ws = null;
    old.onopen = old.onmessage = old.onclose = old.onerror = null;
    old.close();
}

/** 主动断开（不再重连） */
export function disconnect() {
    clearTimeout(timer);
    intentional = true;
    teardown();
    store.set('wsConnected', false);
}

/** 立即按当前 token 重连（重置退避计数）；api.js 在令牌变更后调用 */
export function reconnect() {
    clearTimeout(timer);
    attempt = 0;
    teardown();
    connect();
}
