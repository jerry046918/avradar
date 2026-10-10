// 影片库页：刮削记录主视图（Task 9 将在页内 tab 追加"任务历史"次级视图）
// 结构：页内 tab 骨架（当前仅"影片记录"）→ 工具条（状态筛选 tab + 搜索框，300ms 防抖）
//   → 批量操作条（勾选 success 记录后出现）→ 记录卡片列表 → 分页器
// 数据：/scheduler/records（status/page/page_size/search；响应自带 pagination 与
//   statistics，筛选 tab 计数即取自后者）；封面探测/回收统一走 ui/cover.js
//   （.jpg→.png→.webp，blob 按渲染代数键控）
// 实时性：订阅 store.taskProgress，任务 running→终态迁移自动刷新当前页
// 单卡操作：失败卡「重试」= files[0] 父目录 scan → 按 dvdid/cid 匹配 → 只 start
//   这一部（匹配不到说明文件已被移动/删除，toast 说明；有任务在跑服务端会拒，
//   toast 转达）
// 批量操作：success 记录复选框进批量（服务端 batch-delete-files 仅收 success，
//   非 success 勾选禁用）→「删除文件」（确认模态列明数量）/「移除记录」
//   （逐项 deleteRecord，聚合成功/失败数 toast）；操作后刷新列表
// 渲染纪律：动态内容一律经 dom.js 的 el() 以文本子节点写入（等价 escapeHtml），
//   不拼 HTML 字符串；unmount 清订阅/防抖定时器/blob/modal
import { api } from '../api.js';
import * as store from '../store.js';
import { el, fmt } from '../ui/dom.js';
import { openModal, closeModal } from '../ui/modal.js';
import { toast } from '../ui/toast.js';
import { loadCover, nextGen as nextCoverGen, revokeAll as revokeCovers, coverPattern } from '../ui/cover.js';

const PAGE_SIZE = 12;               // 每页记录数
const SEARCH_DEBOUNCE_MS = 300;     // 搜索防抖
const TERMINAL = ['completed', 'error', 'stopped'];

// 页内 tab（Task 9 追加 { id: 'history', label: '任务历史' }）
const PAGE_TABS = [{ id: 'records', label: '影片记录' }];
// 状态筛选（all 与后端 /scheduler/records 的 status 参数一一对应）
const STATUS_TABS = [
    { id: 'all', label: '全部' },
    { id: 'success', label: '成功' },
    { id: 'failed', label: '失败' },
    { id: 'pending', label: '待处理' },
];

// ---- 页面可变状态（mount 重建 / unmount 清空；异步回调用 ui 判活） ----
let ui = null;                  // 骨架元素引用集合
let activePageTab = 'records';  // 页内 tab（当前仅一个，骨架留给 Task 9）
let statusFilter = 'all';
let searchText = '';
let page = 1;
let total = 0;
let totalPages = 1;
let stats = null;               // 最近一次 records 响应里的统计（筛选 tab 计数）
let pageRecords = [];           // 当前页记录（"全选当页 success"用）
let cardEls = new Map();        // key -> { card, checkbox }（勾选联动免整页重渲）
let selected = new Set();       // 已勾选记录 key（dvdid || cid，与服务端一致）
let recordsGen = 0;             // 渲染代数：过期响应不落 DOM
let mountGen = 0;               // mount 代数：跨实例僵尸异步循环守卫
                                // （unmount→remount 后仍在跑的循环/回包，据此识别并静默退出）
let searchTimer = null;         // 搜索防抖句柄
let unsubProgress = null;       // taskProgress 订阅退订句柄
let lastTaskStatus = null;      // 检测 running→终态迁移
let busy = false;               // 重试/批量操作防重入

export function mount(container) {
    mountGen++;                 // 新实例上线：旧实例的在途异步操作全部作废
    activePageTab = 'records';
    statusFilter = 'all';
    searchText = '';
    page = 1;
    total = 0;
    totalPages = 1;
    stats = null;
    pageRecords = [];
    cardEls = new Map();
    selected = new Set();
    lastTaskStatus = null;
    busy = false;
    recordsGen++;
    container.replaceChildren(buildSkeleton());
    refresh();
    // 订阅即回放现值；任务转终态自动刷新当前页（重试发起的刮削完成即见结果）
    unsubProgress = store.subscribe('taskProgress', onProgress);
}

export function unmount() {
    mountGen++;                 // 本实例下线：在途循环/回包按代数自弃
    unsubProgress?.();
    unsubProgress = null;
    clearTimeout(searchTimer);
    searchTimer = null;
    revokeCovers();       // 封面 blob 全回收 + 在途请求作废
    recordsGen++;         // 在途记录请求作废
    closeModal();         // 页面协议：modal-root 在 #main 外，切页必须清
    ui = null;
}

// ==================== 骨架 ====================

function buildSkeleton() {
    ui = {};
    // 1. 页内 tab 骨架
    ui.tabBar = el('div', { className: 'lib-tabs' });
    renderPageTabs();

    // 2. 工具条：状态筛选 tab + 搜索框
    ui.statusTabs = el('div', { className: 'lib-status-tabs' });
    ui.searchInput = el('input', {
        type: 'search',
        className: 'lib-search',
        placeholder: '搜索番号 / 文件名',
        oninput: onSearchInput,
    });

    // 3. 批量操作条（无选中时隐藏）
    ui.batchBar = el('div', { className: 'card lib-batch', hidden: true });

    // 4. 记录卡片列表
    ui.listBox = el('div', { className: 'lib-cards' },
        el('div', { className: 'empty-state' }, '加载记录…'));

    // 5. 分页器
    ui.pager = el('div', { className: 'lib-pager' });

    return el('div', { className: 'lib' },
        ui.tabBar,
        el('div', { className: 'lib-toolbar' }, ui.statusTabs, ui.searchInput),
        ui.batchBar,
        ui.listBox,
        ui.pager);
}

/** 页内 tab（Task 9 接入"任务历史"时扩展） */
function renderPageTabs() {
    ui.tabBar.replaceChildren(...PAGE_TABS.map(t => el('button', {
        className: `lib-tab${activePageTab === t.id ? ' active' : ''}`,
        onClick: () => switchTab(t.id),
    }, t.label)));
}

function switchTab(id) {
    if (!PAGE_TABS.some(t => t.id === id) || activePageTab === id) return;
    activePageTab = id;   // 骨架就位：当前仅 records，Task 9 在此分派次级视图
    renderPageTabs();
}

// ==================== 数据加载 ====================

async function refresh() {
    if (!ui) return;
    const gen = ++recordsGen;
    const cgen = nextCoverGen();   // 翻代：上一轮封面 blob 回收 + 在途请求作废
    ui.listBox.replaceChildren(el('div', { className: 'empty-state' }, '加载记录…'));
    let data;
    try {
        data = await api.scheduler.records(statusFilter, page, PAGE_SIZE, searchText || null);
    } catch (e) {
        if (!ui || gen !== recordsGen) return;
        ui.listBox.replaceChildren(
            el('div', { className: 'empty-state' }, '记录加载失败：' + api.errText(e)));
        return;
    }
    if (!ui || gen !== recordsGen) return;

    const records = data?.records || [];
    const pg = data?.pagination || {};
    total = pg.total || 0;
    totalPages = Math.max(1, pg.total_pages || 1);
    stats = data?.statistics || stats;

    // M6：批量移除后当前页可能越界（含整页删空 total=0 → totalPages 兜底 1），回拉重取
    if (page > totalPages) {
        page = totalPages;
        refresh();
        return;
    }

    renderStatusTabs();
    // 封面文件名模板取自配置（进程内缓存，仅首次产生一次请求；永不 reject）
    const pattern = await coverPattern();
    if (!ui || gen !== recordsGen) return;
    renderRecords(records, cgen, pattern);
    renderPager();
    renderBatchBar();
}

// ==================== 工具条：状态筛选 / 搜索 ====================

function renderStatusTabs() {
    if (!ui) return;
    ui.statusTabs.replaceChildren(...STATUS_TABS.map(t => {
        const count = stats ? stats[t.id === 'all' ? 'total' : t.id] : null;
        return el('button', {
            className: `lib-tab${statusFilter === t.id ? ' active' : ''}`,
            onClick: () => {
                if (statusFilter === t.id) return;
                statusFilter = t.id;
                page = 1;
                refresh();
            },
        }, t.label, count != null ? el('span', { className: 'lib-tab-count' }, String(count)) : null);
    }));
}

function onSearchInput(e) {
    clearTimeout(searchTimer);
    const value = e.target.value;
    searchTimer = setTimeout(() => {
        const text = value.trim();
        if (text === searchText) return;
        searchText = text;
        page = 1;
        refresh();
    }, SEARCH_DEBOUNCE_MS);
}

// ==================== 记录卡片 ====================

function renderRecords(records, cgen, pattern) {
    if (!ui) return;
    pageRecords = records;
    cardEls = new Map();
    if (!records.length) {
        ui.listBox.replaceChildren(el('div', { className: 'empty-state' },
            searchText ? `没有匹配「${searchText}」的记录` : '暂无刮削记录'));
        return;
    }
    ui.listBox.replaceChildren(...records.map(r => recordCard(r, cgen, pattern)));
}

/**
 * 单条记录卡：复选框（仅 success 可勾）+ 封面 + 番号/状态/重试 + 输入→输出 +
 * 尝试次数/时间 + 失败态错误信息
 */
function recordCard(r, cgen, pattern) {
    const key = r.dvdid || r.cid || '';
    const num = key || '未知番号';
    const status = r.status || '';
    const isFailed = status === 'failed';
    const isSuccess = status === 'success';
    const badgeClass = isSuccess ? 'ok' : isFailed ? 'fail' : 'pending';
    const badgeText = isSuccess ? '成功' : isFailed ? '失败' : '待处理';

    // 复选框：服务端 batch-delete-files 只收 success，非 success 勾选禁用
    const checkbox = el('input', {
        type: 'checkbox',
        className: 'lib-check',
        checked: selected.has(key) ? '' : null,
        disabled: !isSuccess || !key ? '' : null,
        onChange: () => toggleSelect(key),
        onClick: e => e.stopPropagation(),
    });

    // 封面：探测失败/无 output_dir 时保留番号占位块
    const cover = el('div', { className: 'lib-cover' },
        el('span', { className: 'lib-cover-ph' }, num));
    loadCover({ output_dir: r.output_dir, dvdid: key, pattern }, cgen)
        .then(url => {
            // null = 无封面/网络失败/已翻代（迟到 blob 模块内已自行回收）
            if (!url || !cover.isConnected) return;
            cover.replaceChildren(
                el('img', { className: 'lib-cover-img', src: url, alt: num, loading: 'lazy' }));
        });

    // 输入 files[0] → 输出 output_dir；成功但无 output_dir 显示"未记录"弱化标注
    const inputPath = r.files?.[0] || '';
    const outputEl = r.output_dir
        ? el('code', { className: 'lib-path' }, r.output_dir)
        : (isSuccess
            ? el('span', { className: 'lib-path muted' }, '未记录')
            : el('span', { className: 'lib-path muted' }, '—'));

    const card = el('div', { className: `lib-card${selected.has(key) ? ' selected' : ''}` },
        el('label', { className: 'lib-check-wrap', title: isSuccess ? '勾选加入批量操作' : '仅成功记录可批量操作' },
            checkbox),
        cover,
        el('div', { className: 'lib-body' },
            el('div', { className: 'lib-head' },
                el('span', { className: 'lib-num' }, num),
                el('span', { className: `badge ${badgeClass}` }, badgeText),
                isFailed && key && inputPath
                    ? el('button', {
                        className: 'btn lib-retry',
                        onClick: e => retryRecord(r, e.currentTarget),
                    }, '重试')
                    : null),
            el('div', { className: 'lib-paths' },
                el('div', { className: 'lib-path-row' },
                    el('span', { className: 'lib-path-label' }, '输入'),
                    inputPath
                        ? el('code', { className: 'lib-path' }, inputPath)
                        : el('span', { className: 'lib-path muted' }, '—')),
                el('div', { className: 'lib-path-row' },
                    el('span', { className: 'lib-path-label' }, '输出'),
                    outputEl)),
            el('div', { className: 'lib-meta' },
                el('span', {}, `尝试 ${r.attempt_count ?? 0} 次`),
                r.last_attempt ? el('span', {}, fmt.datetime(r.last_attempt)) : null),
            // 失败态才展示错误信息；文本节点写入即转义
            isFailed && r.error_message
                ? el('div', { className: 'lib-error' }, r.error_message)
                : null));
    if (key) cardEls.set(key, { card, checkbox });
    return card;
}

// ==================== 选中联动（免整页重渲，封面 blob 不重新探测） ====================

function toggleSelect(key) {
    if (selected.has(key)) selected.delete(key);
    else selected.add(key);
    syncCardSelected(key);
    renderBatchBar();
}

function syncCardSelected(key) {
    const entry = cardEls.get(key);
    if (!entry) return;
    entry.checkbox.checked = selected.has(key);
    entry.card.classList.toggle('selected', selected.has(key));
}

/** 全选当前页的 success 记录（跨页累计，选择在翻页/筛选间保留） */
function selectPageSuccess() {
    for (const r of pageRecords) {
        const key = r.dvdid || r.cid;
        if (r.status === 'success' && key) {
            selected.add(key);
            syncCardSelected(key);
        }
    }
    renderBatchBar();
}

function clearSelection() {
    selected.clear();
    for (const key of [...cardEls.keys()]) syncCardSelected(key);
    renderBatchBar();
}

function renderBatchBar() {
    if (!ui) return;
    const n = selected.size;
    ui.batchBar.hidden = n === 0;
    if (!n) return;
    ui.batchBar.replaceChildren(
        el('div', { className: 'lib-batch-info' },
            el('strong', {}, `已选 ${n} 项`),
            el('button', { className: 'btn ghost', onClick: selectPageSuccess }, '全选当页成功'),
            el('button', { className: 'btn ghost', onClick: clearSelection }, '清空选择')),
        el('div', { className: 'lib-batch-actions' },
            el('button', { className: 'btn danger', onClick: confirmDeleteFiles, disabled: busy ? '' : null }, '删除文件'),
            el('button', { className: 'btn', onClick: removeRecords, disabled: busy ? '' : null }, '移除记录')));
}

// ==================== 分页 ====================

function renderPager() {
    if (!ui) return;
    ui.pager.replaceChildren(
        el('button', {
            className: 'btn',
            disabled: page <= 1 ? '' : null,
            onClick: () => goToPage(page - 1),
        }, '上一页'),
        el('span', { className: 'lib-pager-info' },
            total ? `第 ${page} / ${totalPages} 页 · 共 ${total} 条` : '共 0 条'),
        el('button', {
            className: 'btn',
            disabled: page >= totalPages ? '' : null,
            onClick: () => goToPage(page + 1),
        }, '下一页'));
}

function goToPage(p) {
    const target = Math.min(Math.max(1, p), totalPages);
    if (target === page) return;
    page = target;
    refresh();
}

// ==================== 单卡操作：失败重试 ====================

/**
 * 重试单条失败记录（组合逻辑，非旧代码平移）：
 * root = files[0] 父目录 → scan → 在响应 movies 里按 dvdid/cid 匹配该记录 →
 * 只 start 匹配到的这一部。匹配不到说明文件已被移动/删除；有任务在跑时
 * 服务端拒绝（scan/start 都会 400），toast 转达
 */
async function retryRecord(r, btn) {
    const key = r.dvdid || r.cid;
    if (busy || !key || !r.files?.length) return;
    const mg = mountGen;         // I2：跨实例守卫
    busy = true;
    renderBatchBar();            // M3：busy 翻转即时反馈到批量按钮禁用态
    btn.disabled = true;
    btn.textContent = '重试中…';
    const reset = () => {
        busy = false;
        renderBatchBar();
        if (btn.isConnected) {   // 列表未重渲时恢复按钮；已重渲则无所谓
            btn.disabled = false;
            btn.textContent = '重试';
        }
    };
    const stale = () => !ui || mg !== mountGen;
    try {
        const root = parentDir(r.files[0]);
        const scan = await api.tasks.scan(root);
        if (stale()) return;     // 页面已卸载/重挂：静默退出，不碰新实例状态
        const movies = scan?.movies || [];
        const movie = movies.find(m => key === m.dvdid || key === m.cid);
        if (!movie) {
            toast(`未在 ${root} 下找到 ${key}（可能已被移动或删除）`, 'error');
            reset();
            return;
        }
        await api.tasks.start([movie], root);
        if (stale()) return;     // 迟到回包不复位新实例的 busy
        toast(`已开始重试 ${key}`, 'success');
        // C1：成功发起后立即复位（运行中的重复重试由服务端拒绝、toast 转达）；
        // 任务转终态时 onProgress 会再兜底清一次 busy 并刷新当前页
        reset();
    } catch (e) {
        if (stale()) return;     // 僵尸 catch：不动新实例状态
        toast('重试失败：' + api.errText(e), 'error');
        reset();
    }
}

// ==================== 批量操作 ====================

/** 删除文件：确认模态列明数量后执行 batchDeleteFiles */
function confirmDeleteFiles() {
    if (busy || !selected.size) return;
    const keys = [...selected];
    openModal({
        title: '删除文件',
        body: el('div', {},
            el('p', {}, `将删除 ${keys.length} 条记录的源文件与输出目录，并移除对应记录。此操作不可撤销。`),
            el('p', { className: 'lib-batch-note' },
                '不在允许目录（输入/媒体/输出根）内的文件会被跳过，并在结果里统计为警告。')),
        actions: [
            { label: '取消' },
            { label: `删除 ${keys.length} 项`, className: 'danger', onClick: () => { doDeleteFiles(keys); } },
        ],
    });
}

async function doDeleteFiles(keys) {
    if (busy) return;
    const mg = mountGen;         // I2：跨实例守卫
    busy = true;
    renderBatchBar();
    try {
        const data = await api.scheduler.batchDeleteFiles(keys);
        if (!ui || mg !== mountGen) return;   // 迟到回包不碰新实例状态
        const results = data?.results || [];
        const ok = results.filter(x => x.success).length;
        const failed = results.length - ok;
        const warnings = results.reduce((sum, x) => sum + (x.warnings?.length || 0), 0);
        let msg = `已删除 ${ok} 条记录的文件`;
        if (failed) msg += `，${failed} 条失败`;
        if (warnings) msg += `，${warnings} 处跳过/警告`;
        toast(msg, failed ? 'warning' : 'success');
        selected.clear();
        busy = false;
        refresh();
    } catch (e) {
        if (!ui || mg !== mountGen) return;
        busy = false;
        toast('删除失败：' + api.errText(e), 'error');
        renderBatchBar();
    }
}

/** 移除记录：逐项 deleteRecord（不动文件），聚合成功/失败数 toast */
async function removeRecords() {
    if (busy || !selected.size) return;
    const mg = mountGen;         // I2：跨实例守卫
    busy = true;
    renderBatchBar();
    const keys = [...selected];
    let ok = 0;
    let fail = 0;
    for (const key of keys) {
        try {
            const res = await api.scheduler.deleteRecord(key);
            if (res?.success !== false) ok += 1;
            else fail += 1;
        } catch {
            fail += 1;
        }
        // 页面已换实例：中止剩余删除与收尾（新实例的 selected/busy/列表不受僵尸循环干扰）
        if (!ui || mg !== mountGen) return;
    }
    toast(fail ? `移除完成：成功 ${ok}，失败 ${fail}` : `已移除 ${ok} 条记录`,
        fail ? 'warning' : 'success');
    selected.clear();
    busy = false;
    refresh();
}

// ==================== 任务终态自动刷新 ====================

function onProgress(p) {
    if (!ui) return;
    const status = p?.status || null;
    if (lastTaskStatus === 'running' && TERMINAL.includes(status)) {
        busy = false;        // C1 兜底：终态强制清 busy，任何路径遗漏都不会卡死按钮
        renderBatchBar();
        refresh();           // 任务转终态：当前页自动刷新（重试结果、批量期间的变更即时可见）
    }
    lastTaskStatus = status;
}

// ==================== 工具 ====================

/** 取父目录（兼容 / 与 \ 分隔符） */
function parentDir(p) {
    const s = String(p);
    const i = Math.max(s.lastIndexOf('/'), s.lastIndexOf('\\'));
    return i > 0 ? s.slice(0, i) : s;
}
