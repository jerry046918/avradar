// 影片库页：页内三 tab —— 影片记录（主）+ 任务历史（次）+ 删除日志（审计）
// 结构：页内 tab → 三个互斥视图容器（.lib-view，切 tab 只显隐 + 懒加载，各自
//   页码/筛选/展开态在模块状态里互不干扰）：
//   [影片记录] 工具条（状态筛选 tab + 搜索框，300ms 防抖）→ 批量操作条（勾选
//   success 记录后出现）→ 记录卡片列表 → 分页器
//   [任务历史] 工具条（说明 + 清空按钮）→ 执行日志行列表（行点击展开详情）→ 分页器
//   [删除日志] 工具条（搜索框 + 累计释放 + 清空按钮）→ 删除台账行列表（行点击
//   展开路径明细与警告全文）→ 分页器
// 数据：记录 = /scheduler/records（status/page/page_size/search；响应自带
//   pagination 与 statistics，筛选 tab 计数即取自后者）；封面探测/回收统一走
//   ui/cover.js（.jpg→.png→.webp，blob 按渲染代数键控）。
//   历史 = /scheduler/logs 分页列表 + /scheduler/logs/{id} 展开详情（details 数组
//   逐条渲染；耗时 = end-start 前端计算）；清空 = /scheduler/logs/clear（确认模态）
// 实时性：订阅 store.taskProgress，任务 running→终态迁移自动刷新当前 tab，
//   另一已加载 tab 置脏、切回时重载
// 单卡操作：失败卡「重试」= files[0] 父目录 scan → 按 dvdid/cid 匹配 → 只 start
//   这一部（匹配不到说明文件已被移动/删除，toast 说明；有任务在跑服务端会拒，
//   toast 转达）
// 批量操作：全部状态的记录复选框均可进批量，批量条按选择构成分流——
//   纯 success 选择 →「删除文件」（确认模态列明数量）+「移除记录」双操作；
//   含非 success 选择 → 仅「移除记录」（服务端 batch-delete-files 仅收 success，
//   文件删除按钮禁用 + 提示文案说明）；「移除记录」逐项 deleteRecord（服务端
//   DELETE /scheduler/record 无状态约束），聚合成功/失败数 toast；操作后刷新列表
// 渲染纪律：动态内容一律经 dom.js 的 el() 以文本子节点写入（等价 escapeHtml），
//   不拼 HTML 字符串；unmount 清订阅/防抖定时器/blob/modal/两 tab 全部在途请求
import { api } from '../api.js';
import * as store from '../store.js';
import { el, fmt } from '../ui/dom.js';
import { openModal, closeModal } from '../ui/modal.js';
import { toast } from '../ui/toast.js';
import { loadCover, nextGen as nextCoverGen, revokeAll as revokeCovers, coverPattern } from '../ui/cover.js';

const PAGE_SIZE = 12;               // 每页记录数
const HIST_PAGE_SIZE = 12;          // 任务历史每页条数
const SEARCH_DEBOUNCE_MS = 300;     // 搜索防抖
const TERMINAL = ['completed', 'error', 'stopped'];

// 页内 tab：影片记录（主）+ 任务历史（次）+ 删除日志（审计）
const PAGE_TABS = [
    { id: 'records', label: '影片记录' },
    { id: 'history', label: '任务历史' },
    { id: 'deletions', label: '删除日志' },
];
// 状态筛选（all/success/failed/pending 对应后端 status 参数；favorite 走专用参数）
const STATUS_TABS = [
    { id: 'all', label: '全部' },
    { id: 'success', label: '成功' },
    { id: 'failed', label: '失败' },
    { id: 'pending', label: '待处理' },
    { id: 'favorite', label: '已收藏' },
];
// 执行日志状态 → 徽章（TaskExecutionLog.status：running/success/failed/partial）
const LOG_STATUS = {
    success: { cls: 'ok', text: '成功' },
    failed: { cls: 'fail', text: '失败' },
    partial: { cls: 'pending', text: '部分成功' },
    running: { cls: 'running', text: '进行中' },
};
// 执行日志触发方式 → 徽章（trigger_type：scheduled/manual/cleanup）
const TRIGGER_BADGES = {
    manual: { cls: 'accent', text: '手动' },
    scheduled: { cls: 'skip', text: '定时' },
    cleanup: { cls: 'ok', text: '清理' },
};
// details 明细条目状态文案（未知状态回退原值展示）
const DETAIL_STATUS = { success: '成功', failed: '失败', skipped: '跳过', pending: '待处理' };

// ---- 页面可变状态（mount 重建 / unmount 清空；异步回调用 ui 判活） ----
let ui = null;                  // 骨架元素引用集合
let activePageTab = 'records';  // 页内 tab（records / history）
let statusFilter = 'all';
let searchText = '';
let page = 1;
let total = 0;
let totalPages = 1;
let stats = null;               // 最近一次 records 响应里的统计（筛选 tab 计数）
let pageRecords = [];           // 当前页记录（"全选当页"用）
let recordMeta = new Map();     // key -> status（选择构成判定：是否含非 success）
let cardEls = new Map();        // key -> { card, checkbox }（勾选联动免整页重渲）
let selected = new Set();       // 已勾选记录 key（dvdid || cid，与服务端一致）
let recordsGen = 0;             // 渲染代数：过期响应不落 DOM
let mountGen = 0;               // mount 代数：跨实例僵尸异步循环守卫
                                // （unmount→remount 后仍在跑的循环/回包，据此识别并静默退出）
let searchTimer = null;         // 搜索防抖句柄
let unsubProgress = null;       // taskProgress 订阅退订句柄
let lastTaskStatus = null;      // 检测 running→终态迁移
let busy = false;               // 重试/批量操作防重入
let recordsDirty = false;       // records tab 脏标记（隐藏期间任务转终态置脏，切回重载）

// ---- 任务历史 tab 独立状态（与 records tab 各自保留，互不覆盖） ----
let histLoaded = false;         // 是否已加载过（切 tab 懒加载 + 脏重载判定）
let histDirty = false;          // 已加载但有新数据，下次切入重载
let histPage = 1;
let histTotal = 0;
let histTotalPages = 1;
let histExpanded = null;        // 当前展开行的日志 id（切 tab 保留，重载作废）
let histLogs = [];              // 当前页日志（行展开/收起局部重渲用）
let histGen = 0;                // 历史列表渲染代数：过期响应不落 DOM
let expandedDetailEl = null;    // 展开行的详情容器引用（重渲时重建）
let clearBusy = false;          // 清空日志防重入

// ---- 删除日志 tab 独立状态（照任务历史 tab 模式） ----
let delLoaded = false;          // 是否已加载过（切 tab 懒加载 + 脏重载判定）
let delDirty = false;           // 已加载但有新数据，下次切入重载
let delPage = 1;
let delTotal = 0;
let delTotalPages = 1;
let delLogs = [];               // 当前页台账条目（行展开局部重渲用）
let delExpanded = null;         // 当前展开行的台账 id（重载作废）
let delGen = 0;                 // 台账列表渲染代数：过期响应不落 DOM
let delSearchText = '';         // 台账搜索词（与记录 tab 搜索相互独立）
let delSearchTimer = null;      // 台账搜索防抖句柄
let delBusy = false;            // 清空台账防重入

// ---- 定期清理信息（mount 时重取一次：设置页启用后切回本页即见提示；失败按功能关闭渲染） ----
let retentionInfo = null;       // {enabled, retain_days} | null（未取到/取失败）
let expiryHints = new Map();    // key -> 到期提示 span（收藏切换局部刷新用）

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
    recordMeta = new Map();
    cardEls = new Map();
    selected = new Set();
    lastTaskStatus = null;
    busy = false;
    recordsDirty = false;
    recordsGen++;
    histLoaded = false;
    histDirty = false;
    histPage = 1;
    histTotal = 0;
    histTotalPages = 1;
    histExpanded = null;
    histLogs = [];
    histGen++;
    expandedDetailEl = null;
    clearBusy = false;
    delLoaded = false;
    delDirty = false;
    delPage = 1;
    delTotal = 0;
    delTotalPages = 1;
    delSearchText = '';
    delExpanded = null;
    delGen++;
    retentionInfo = null;       // 设置页可能刚启用/关闭清理：每次挂页重取，提示即时生效
    expiryHints = new Map();
    container.replaceChildren(buildSkeleton());
    refresh();
    // 订阅即回放现值；任务转终态自动刷新当前 tab（重试发起的刮削完成即见结果）
    unsubProgress = store.subscribe('taskProgress', onProgress);
}

export function unmount() {
    mountGen++;                 // 本实例下线：在途循环/回包按代数自弃
    unsubProgress?.();
    unsubProgress = null;
    clearTimeout(searchTimer);
    searchTimer = null;
    clearTimeout(delSearchTimer);
    delSearchTimer = null;
    revokeCovers();       // 封面 blob 全回收 + 在途请求作废
    recordsGen++;         // 在途记录请求作废
    histGen++;            // 在途任务历史请求作废
    delGen++;             // 在途删除日志请求作废
    expandedDetailEl = null;
    closeModal();         // 页面协议：modal-root 在 #main 外，切页必须清
    ui = null;
}

// ==================== 骨架 ====================

function buildSkeleton() {
    ui = {};
    // 1. 页内 tab 骨架
    ui.tabBar = el('div', { className: 'lib-tabs' });
    renderPageTabs();

    // 2. 视图 A：影片记录（工具条 + 批量条 + 卡片列表 + 分页器收拢为一个视图）
    ui.statusTabs = el('div', { className: 'lib-status-tabs' });
    ui.searchInput = el('input', {
        type: 'search',
        className: 'lib-search',
        placeholder: '搜索番号 / 文件名',
        oninput: onSearchInput,
    });
    ui.batchBar = el('div', { className: 'card lib-batch', hidden: true });   // 无选中时隐藏
    ui.listBox = el('div', { className: 'lib-cards' },
        el('div', { className: 'empty-state' }, '加载记录…'));
    ui.pager = el('div', { className: 'lib-pager' });
    ui.summary = el('div', { className: 'lib-summary', hidden: true });   // 全库占用行
    ui.recordsView = el('div', { className: 'lib-view' },
        el('div', { className: 'lib-toolbar' }, ui.statusTabs, ui.searchInput),
        ui.batchBar,
        ui.listBox,
        ui.pager,
        ui.summary);

    // 3. 视图 B：任务历史（清空按钮 + 日志行列表 + 分页器；初始隐藏，切入懒加载）
    ui.histClearBtn = el('button', { className: 'btn danger', onClick: confirmClearLogs }, '清空日志');
    ui.histListBox = el('div', { className: 'lib-hist-list' },
        el('div', { className: 'empty-state' }, '加载任务历史…'));
    ui.histPager = el('div', { className: 'lib-pager' });
    ui.historyView = el('div', { className: 'lib-view', hidden: true },
        el('div', { className: 'lib-toolbar' },
            el('span', { className: 'lib-hist-hint' }, '每次定时 / 手动扫描的执行记录'),
            ui.histClearBtn),
        ui.histListBox,
        ui.histPager);

    // 4. 视图 C：删除日志（搜索 + 累计释放 + 清空按钮 + 行列表 + 分页器；初始隐藏）
    ui.delSearchInput = el('input', {
        type: 'search', className: 'lib-search', placeholder: '搜索番号',
        oninput: onDelSearchInput,
    });
    ui.delSummary = el('span', { className: 'lib-del-summary' }, '');
    ui.delClearBtn = el('button', { className: 'btn danger', onClick: confirmClearDeletions }, '清空台账');
    ui.delListBox = el('div', { className: 'lib-hist-list' },
        el('div', { className: 'empty-state' }, '加载删除日志…'));
    ui.delPager = el('div', { className: 'lib-pager' });
    ui.deletionsView = el('div', { className: 'lib-view', hidden: true },
        el('div', { className: 'lib-toolbar' }, ui.delSearchInput, ui.delSummary, ui.delClearBtn),
        ui.delListBox,
        ui.delPager);

    return el('div', { className: 'lib' }, ui.tabBar, ui.recordsView, ui.historyView, ui.deletionsView);
}

/** 页内 tab 按钮（active 态随 activePageTab 重渲） */
function renderPageTabs() {
    ui.tabBar.replaceChildren(...PAGE_TABS.map(t => el('button', {
        className: `lib-tab${activePageTab === t.id ? ' active' : ''}`,
        onClick: () => switchTab(t.id),
    }, t.label)));
}

/**
 * 切页内 tab：只切换各视图容器的显隐，各自 DOM/状态原样保留；
 * 目标 tab 首次切入懒加载，期间被置脏（任务转终态）则重载
 */
function switchTab(id) {
    if (!PAGE_TABS.some(t => t.id === id) || activePageTab === id) return;
    activePageTab = id;
    renderPageTabs();
    if (!ui) return;
    for (const t of PAGE_TABS) {
        const view = { records: ui.recordsView, history: ui.historyView, deletions: ui.deletionsView }[t.id];
        if (view) view.hidden = t.id !== activePageTab;
    }
    if (activePageTab === 'history' && (!histLoaded || histDirty)) refreshHistory();
    if (activePageTab === 'deletions' && (!delLoaded || delDirty)) refreshDeletions();
    if (activePageTab === 'records' && recordsDirty) {
        recordsDirty = false;
        refresh();
    }
}

// ==================== 数据加载 ====================

async function refresh() {
    if (!ui) return;
    const gen = ++recordsGen;
    const cgen = nextCoverGen();   // 翻代：上一轮封面 blob 回收 + 在途请求作废
    ui.listBox.replaceChildren(el('div', { className: 'empty-state' }, '加载记录…'));
    let data;
    try {
        // favorite 伪筛选：status=all + favorite=true（与状态筛选单变量互斥）
        const isFav = statusFilter === 'favorite';
        data = await api.scheduler.records(
            isFav ? 'all' : statusFilter, page, PAGE_SIZE, searchText || null,
            isFav ? true : null);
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
    // 清理配置：mount 时已重置缓存，本次挂页首刷会重新拉取（含启用态切换）
    await ensureRetentionInfo();
    if (!ui || gen !== recordsGen) return;
    renderRecords(records, cgen, pattern);
    renderPager();
    renderBatchBar();
    renderSummary();
}

/** 取定期清理配置（mount 重置缓存后本挂页内只取一次；失败返回 null 下次重试） */
async function ensureRetentionInfo() {
    if (retentionInfo) return retentionInfo;
    try {
        const d = await api.scheduler.retentionStatus();
        retentionInfo = d?.config || null;
    } catch {
        retentionInfo = null;
    }
    return retentionInfo;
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
    expiryHints = new Map();
    // 记录 key -> status（勾选跨页/跨筛选累计，构成判定不能只看当前页；
    // 能被勾选的 key 必然渲染过，故 meta 覆盖所有可选 key）
    for (const r of records) {
        const key = r.dvdid || r.cid;
        if (key) recordMeta.set(key, r.status || '');
    }
    if (!records.length) {
        ui.listBox.replaceChildren(el('div', { className: 'empty-state' },
            searchText ? `没有匹配「${searchText}」的记录` : '暂无刮削记录'));
        return;
    }
    ui.listBox.replaceChildren(...records.map(r => recordCard(r, cgen, pattern)));
}

/**
 * 单条记录卡：复选框（所有状态可勾，批量操作按选择构成分流）+ 封面 +
 * 番号/状态/重试 + 输入→输出 + 尝试次数/时间 + 失败态错误信息
 */
function recordCard(r, cgen, pattern) {
    const key = r.dvdid || r.cid || '';
    const num = key || '未知番号';
    const status = r.status || '';
    const isFailed = status === 'failed';
    const isSuccess = status === 'success';
    const badgeClass = isSuccess ? 'ok' : isFailed ? 'fail' : 'pending';
    const badgeText = isSuccess ? '成功' : isFailed ? '失败' : '待处理';

    // 复选框：全部状态可勾（移除记录无状态约束）；仅缺 key 的脏数据禁用
    const checkbox = el('input', {
        type: 'checkbox',
        className: 'lib-check',
        checked: selected.has(key) ? '' : null,
        disabled: !key ? '' : null,
        onChange: () => toggleSelect(key),
        onClick: e => e.stopPropagation(),
    });

    // 收藏星标：任意状态可点（failed 记录收藏后将来重试成功即受保护）
    const favBtn = el('button', {
        className: `lib-star${r.favorite ? ' fav' : ''}`,
        title: r.favorite ? '取消收藏（将恢复到期清理）' : '收藏（永久保留）',
        'aria-pressed': String(!!r.favorite),
        onClick: e => toggleFavorite(r, e.currentTarget),
    }, r.favorite ? '★' : '☆');

    // 到期提示：功能开启且未收藏的成功卡显示剩余天数（收藏/关闭时隐藏）
    const hintEl = el('span', { className: 'lib-expiry-hint', hidden: true });
    if (key) expiryHints.set(key, hintEl);

    // 封面：探测失败/无 output_dir 时保留番号占位块
    const cover = el('div', { className: 'lib-cover' },
        el('span', { className: 'lib-cover-ph' }, num));
    loadCover({ output_dir: r.output_dir, dvdid: key, basename: r.basename, pattern }, cgen)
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
        el('label', { className: 'lib-check-wrap', title: '勾选加入批量操作' },
            checkbox),
        cover,
        el('div', { className: 'lib-body' },
            el('div', { className: 'lib-head' },
                el('span', { className: 'lib-num' }, num),
                el('span', { className: `badge ${badgeClass}` }, badgeText),
                favBtn,
                hintEl,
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
                isSuccess && r.size_bytes > 0
                    ? el('span', { className: 'lib-size' }, fmtBytes(r.size_bytes)) : null,
                el('span', {}, `尝试 ${r.attempt_count ?? 0} 次`),
                r.last_attempt ? el('span', {}, fmt.datetime(r.last_attempt)) : null),
            // 失败态才展示错误信息；文本节点写入即转义
            isFailed && r.error_message
                ? el('div', { className: 'lib-error' }, r.error_message)
                : null));
    if (key) cardEls.set(key, { card, checkbox });
    applyExpiryHint(r, hintEl);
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

/** 全选当前页的全部记录（不限状态；跨页累计，选择在翻页/筛选间保留） */
function selectPageAll() {
    for (const r of pageRecords) {
        const key = r.dvdid || r.cid;
        if (key) {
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

/** 选择里是否含非 success（未知状态按非 success 处理，文件删除保守禁用） */
function selectionHasNonSuccess() {
    for (const key of selected) {
        if (recordMeta.get(key) !== 'success') return true;
    }
    return false;
}

function renderBatchBar() {
    if (!ui) return;
    const n = selected.size;
    ui.batchBar.hidden = n === 0;
    if (!n) return;
    // 按选择构成分流：纯 success → 双操作；含非 success → 文件删除禁用 + 文案说明
    // （注意：replaceChildren 是原生 API，不像 el() 会跳过 null，条件子节点用 append 补挂）
    const hasNonSuccess = selectionHasNonSuccess();
    ui.batchBar.replaceChildren(
        el('div', { className: 'lib-batch-info' },
            el('strong', {}, `已选 ${n} 项`),
            el('button', { className: 'btn ghost', onClick: selectPageAll }, '全选当页'),
            el('button', { className: 'btn ghost', onClick: clearSelection }, '清空选择')),
        el('div', { className: 'lib-batch-actions' },
            el('button', {
                className: 'btn', onClick: () => batchFavorite(true), disabled: busy ? '' : null,
            }, '收藏所选'),
            el('button', {
                className: 'btn', onClick: () => batchFavorite(false), disabled: busy ? '' : null,
            }, '取消收藏'),
            el('button', {
                className: 'btn danger',
                onClick: confirmDeleteFiles,
                disabled: busy || hasNonSuccess ? '' : null,
                title: hasNonSuccess ? '选择中含非成功记录，文件删除仅适用于成功记录' : null,
            }, '删除文件'),
            el('button', { className: 'btn', onClick: removeRecords, disabled: busy ? '' : null }, '移除记录')));
    if (hasNonSuccess) {
        ui.batchBar.append(el('p', { className: 'lib-batch-note' },
            '选择中含非成功记录：文件删除仅适用于成功记录，可先「移除记录」或仅勾选成功记录后再删除文件'));
    }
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

// ==================== 任务历史 tab ====================

/** 加载任务历史列表（histGen 键控：过期响应/切页后的回包不落 DOM） */
async function refreshHistory() {
    if (!ui) return;
    const gen = ++histGen;
    expandedDetailEl = null;
    ui.histListBox.replaceChildren(el('div', { className: 'empty-state' }, '加载任务历史…'));
    let data;
    try {
        data = await api.scheduler.logs(histPage, HIST_PAGE_SIZE);
    } catch (e) {
        if (!ui || gen !== histGen) return;
        ui.histListBox.replaceChildren(el('div', { className: 'empty-state' },
            '任务历史加载失败：' + api.errText(e)));
        return;
    }
    if (!ui || gen !== histGen) return;
    histLoaded = true;
    histDirty = false;
    const logs = data?.logs || [];
    const pg = data?.pagination || {};
    histTotal = pg.total || 0;
    histTotalPages = Math.max(1, pg.total_pages || 1);   // 后端 total=0 时给 0，兜底 1
    histExpanded = null;          // 行随重载重建，展开态作废
    // 后端日志条数上限裁剪可能使当前页越界（含清空后 total=0），回拉重取
    if (histPage > histTotalPages) {
        histPage = histTotalPages;
        refreshHistory();
        return;
    }
    renderHistLogs(logs);
    renderHistPager();
}

function renderHistLogs(logs) {
    if (!ui) return;
    histLogs = logs;
    expandedDetailEl = null;
    if (!logs.length) {
        ui.histListBox.replaceChildren(
            el('div', { className: 'empty-state' }, '暂无任务执行记录'));
        return;
    }
    ui.histListBox.replaceChildren(...logs.map(logRow));
}

/**
 * 单条执行日志行：触发徽章（定时/手动）/ 起止时间 / 耗时（前端算）/ 四计数 /
 * 状态徽章；整行可点击（Enter/空格同效）展开详情面板
 */
function logRow(log) {
    const id = String(log.id ?? '');
    const expanded = histExpanded === id;
    const st = LOG_STATUS[log.status] || { cls: 'skip', text: log.status || '未知' };
    const trig = TRIGGER_BADGES[log.trigger_type] || { cls: 'skip', text: log.trigger_type || '未知' };
    const dur = fmtDuration(log.start_time, log.end_time);
    const detail = el('div', { className: 'lib-hist-detail', hidden: expanded ? null : '' },
        expanded ? el('div', { className: 'lib-hist-detail-inner' }, '加载详情…') : null);
    if (expanded) expandedDetailEl = detail;
    return el('div', {
        className: `lib-hist-item${expanded ? ' expanded' : ''}`,
        role: 'button',
        tabindex: '0',
        'aria-expanded': String(expanded),
        // 详情面板是行的子节点：在其中点击/选中文本不得触发行折叠（质量评审 Issue 1）
        onClick: e => {
            if (e.target.closest('.lib-hist-detail')) return;
            toggleHistRow(id);
        },
        onKeydown: e => {
            if (e.key === 'Enter' || e.key === ' ') {
                e.preventDefault();   // 空格不触发页面滚动
                if (e.target.closest('.lib-hist-detail')) return;
                toggleHistRow(id);
            }
        },
    },
        el('div', { className: 'lib-hist-row' },
            el('span', { className: `badge ${trig.cls}` }, trig.text),
            el('span', { className: 'lib-hist-id' }, `#${id || '—'}`),
            el('span', { className: 'lib-hist-time' },
                `${fmtLogTime(log.start_time)} → ${log.end_time ? fmtLogTime(log.end_time) : '进行中'}`,
                dur != null ? `（${dur}）` : null),
            el('span', { className: 'lib-hist-counts' },
                el('span', {}, `扫描 ${log.scanned_count ?? 0}`),
                el('span', {}, `处理 ${log.processed_count ?? 0}`),
                el('span', { className: 'ok-num' }, `成功 ${log.success_count ?? 0}`),
                el('span', { className: 'fail-num' }, `失败 ${log.failed_count ?? 0}`)),
            el('span', { className: `badge ${st.cls} lib-hist-status` }, st.text),
            el('span', { className: 'lib-hist-caret' }, expanded ? '▾' : '▸')),
        detail);
}

/** 行展开/收起：整表局部重渲（无封面开销）+ 拉取详情填充展开面板 */
function toggleHistRow(id) {
    if (!ui) return;
    histExpanded = histExpanded === id ? null : id;
    renderHistLogs(histLogs);
    if (histExpanded === id) loadHistDetail(id);
}

/** 展开行详情：logDetail(id) 的 details 数组逐条渲染（文本节点写入即转义） */
async function loadHistDetail(id) {
    if (!ui || histExpanded !== id) return;
    const gen = histGen;
    const mg = mountGen;             // I2：跨实例守卫
    const box = expandedDetailEl;
    if (!box) return;
    box.replaceChildren(el('div', { className: 'lib-hist-detail-inner' }, '加载详情…'));
    let data;
    try {
        data = await api.scheduler.logDetail(id);
    } catch (e) {
        if (!ui || mg !== mountGen || gen !== histGen || histExpanded !== id || !box.isConnected) return;
        box.replaceChildren(el('div', { className: 'lib-hist-detail-inner lib-error' },
            '详情加载失败：' + api.errText(e)));
        return;
    }
    if (!ui || mg !== mountGen || gen !== histGen || histExpanded !== id || !box.isConnected) return;
    box.replaceChildren(el('div', { className: 'lib-hist-detail-inner' },
        ...histDetailContent(data?.log || {})));
}

/** 详情面板内容：起止/耗时/五计数 + error_message + details 逐条明细 */
function histDetailContent(log) {
    const st = LOG_STATUS[log.status] || { cls: 'skip', text: log.status || '未知' };
    const trig = TRIGGER_BADGES[log.trigger_type] || { cls: 'skip', text: log.trigger_type || '未知' };
    const dur = fmtDuration(log.start_time, log.end_time);
    const details = Array.isArray(log.details) ? log.details : [];
    const drow = (label, ...values) => el('div', { className: 'lib-hist-drow' },
        el('span', { className: 'lib-hist-dlabel' }, label), ...values);
    return [
        el('div', { className: 'lib-hist-drows' },
            drow('触发方式', `${trig.text}触发`),
            drow('状态', el('span', { className: `badge ${st.cls}` }, st.text)),
            drow('开始时间', fmtLogTime(log.start_time)),
            drow('结束时间', log.end_time ? fmtLogTime(log.end_time) : '进行中'),
            drow('耗时', dur != null ? dur : '—'),
            drow('计数', `扫描 ${log.scanned_count ?? 0} · 处理 ${log.processed_count ?? 0}`
                + ` · 成功 ${log.success_count ?? 0} · 失败 ${log.failed_count ?? 0}`
                + ` · 跳过 ${log.skipped_count ?? 0}`)),
        // 后端把整轮摘要也写进 error_message：仅失败态红色呈现，其余弱化展示
        log.error_message
            ? el('div', { className: log.status === 'failed' ? 'lib-error' : 'lib-hist-note' },
                log.error_message)
            : null,
        el('div', { className: 'lib-hist-details-head' }, `处理明细（${details.length} 条）`),
        details.length
            ? el('div', { className: 'lib-hist-details' }, details.map(histDetailItem))
            : el('div', { className: 'lib-hist-details-empty' }, '（本轮无逐条明细）'),
    ];
}

/** details 单条：番号 + 状态 + 错误文本（均以文本子节点写入，天然转义） */
function histDetailItem(d) {
    if (d == null || typeof d !== 'object') {
        return el('div', { className: 'lib-hist-ditem' }, String(d ?? ''));
    }
    const num = d.dvdid || d.cid || d.num || d.id || '';
    const status = d.status != null ? (DETAIL_STATUS[d.status] || String(d.status)) : '';
    const error = d.error || d.error_message || d.message || '';
    return el('div', { className: 'lib-hist-ditem' },
        el('span', { className: 'lib-hist-ditem-num' }, num || '未知番号'),
        status ? el('span', { className: 'lib-hist-ditem-status' }, status) : null,
        error ? el('span', { className: 'lib-hist-ditem-err' }, error) : null);
}

/** 任务历史分页器（与 records 同形态，独立页码） */
function renderHistPager() {
    if (!ui) return;
    ui.histPager.replaceChildren(
        el('button', {
            className: 'btn',
            disabled: histPage <= 1 ? '' : null,
            onClick: () => goHistPage(histPage - 1),
        }, '上一页'),
        el('span', { className: 'lib-pager-info' },
            histTotal ? `第 ${histPage} / ${histTotalPages} 页 · 共 ${histTotal} 条` : '共 0 条'),
        el('button', {
            className: 'btn',
            disabled: histPage >= histTotalPages ? '' : null,
            onClick: () => goHistPage(histPage + 1),
        }, '下一页'));
}

function goHistPage(p) {
    const target = Math.min(Math.max(1, p), histTotalPages);
    if (target === histPage) return;
    histPage = target;
    refreshHistory();
}

/** 清空全部任务日志：确认模态 → clearLogs → toast + 回第一页刷新 */
function confirmClearLogs() {
    if (!ui || clearBusy) return;
    openModal({
        title: '清空任务历史',
        body: el('div', {},
            el('p', {}, '将删除全部任务执行日志，此操作不可撤销。'),
            el('p', { className: 'lib-batch-note' },
                '影片刮削记录不受影响；日志会随下一轮扫描自动再产生。')),
        actions: [
            { label: '取消' },
            { label: '清空', className: 'danger', onClick: () => { doClearLogs(); } },
        ],
    });
}

async function doClearLogs() {
    if (!ui || clearBusy) return;
    const mg = mountGen;             // I2：跨实例守卫
    clearBusy = true;
    try {
        await api.scheduler.clearLogs();
        if (!ui || mg !== mountGen) return;   // 迟到回包不碰新实例状态
        toast('已清空任务日志', 'success');
        histPage = 1;
        refreshHistory();
    } catch (e) {
        if (!ui || mg !== mountGen) return;
        toast('清空失败：' + api.errText(e), 'error');
    } finally {
        if (ui && mg === mountGen) clearBusy = false;
    }
}

/** 全库占用行：已整理部数 · 总占用 · 收藏数（statistics 随 records 响应带回） */
function renderSummary() {
    if (!ui || !stats) return;
    const successCount = stats.success || 0;
    const size = stats.total_size || 0;
    ui.summary.hidden = !(successCount || size);
    if (successCount || size) {
        // 拼成单条文本：replaceChildren 是原生 API，null 子节点会变成字面量 "null"
        const parts = [`已整理 ${successCount} 部`];
        if (size) parts.push(` · 总占用 ${fmtBytes(size)}`);
        if (stats.favorite) parts.push(` · 收藏 ${stats.favorite}`);
        ui.summary.replaceChildren(parts.join(''));
    }
}

// ==================== 收藏（反向保留豁免） ====================

/**
 * 切换单卡收藏：局部更新按钮态（免整页重渲，封面 blob 不重新探测），
 * 同步页内记录对象与筛选 tab 计数；到期提示随之显隐（Task 10 接入）
 */
async function toggleFavorite(r, btn) {
    const key = r.dvdid || r.cid;
    if (!key || !ui) return;
    const next = !r.favorite;
    const mg = mountGen;             // I2：跨实例守卫
    btn.disabled = true;
    try {
        await api.scheduler.favorite(key, next);
        if (!ui || mg !== mountGen) return;
        r.favorite = next;                       // 页内记录对象同步，翻页前保持一致
        btn.textContent = next ? '★' : '☆';
        btn.classList.toggle('fav', next);
        btn.setAttribute('aria-pressed', String(next));
        btn.title = next ? '取消收藏（将恢复到期清理）' : '收藏（永久保留）';
        syncExpiryHint(r);
        if (stats && Number.isFinite(stats.favorite)) {
            stats.favorite = Math.max(0, (stats.favorite || 0) + (next ? 1 : -1));
            renderStatusTabs();
        }
    } catch (e) {
        if (!ui || mg !== mountGen) return;
        toast('收藏操作失败：' + api.errText(e), 'error');
    } finally {
        if (btn.isConnected) btn.disabled = false;
    }
}

/** 到期提示局部刷新（收藏切换后调用；key 不在当前页时无操作） */
function syncExpiryHint(r) {
    const key = r?.dvdid || r?.cid;
    const hintEl = key ? expiryHints.get(key) : null;
    if (hintEl) applyExpiryHint(r, hintEl);
}

/**
 * 到期提示填充：功能开启且未收藏的成功卡显示剩余天数（向上取整天数）；
 * remaining ≤ 0 显示"已到期"（与后端 preview 的负数语义一致）
 */
function applyExpiryHint(r, hintEl) {
    if (!hintEl) return;
    const info = retentionInfo;
    if (!info?.enabled || !r || r.favorite || r.status !== 'success' || !r.success_at) {
        hintEl.hidden = true;
        return;
    }
    const ageDays = (Date.now() - new Date(r.success_at).getTime()) / 86400000;
    if (!Number.isFinite(ageDays)) {
        hintEl.hidden = true;
        return;
    }
    const remaining = info.retain_days - ageDays;
    if (remaining <= 0) {
        hintEl.textContent = '已到期';
        hintEl.classList.add('due');
    } else {
        hintEl.textContent = `${Math.ceil(remaining)} 天后清理`;
        hintEl.classList.remove('due');
    }
    hintEl.hidden = false;
}

/** 批量收藏/取消收藏（任意状态可选；聚合成功/失败 toast 后刷新） */
async function batchFavorite(fav) {
    if (busy || !selected.size) return;
    const mg = mountGen;             // I2：跨实例守卫
    busy = true;
    renderBatchBar();
    const keys = [...selected];
    let ok = 0;
    let fail = 0;
    for (const key of keys) {
        try {
            await api.scheduler.favorite(key, fav);
            ok += 1;
        } catch {
            fail += 1;
        }
        // 页面已换实例：中止剩余操作与收尾（新实例状态不受僵尸循环干扰）
        if (!ui || mg !== mountGen) return;
    }
    toast(fail ? `收藏操作完成：成功 ${ok}，失败 ${fail}` : `已${fav ? '收藏' : '取消收藏'} ${ok} 条记录`,
        fail ? 'warning' : 'success');
    busy = false;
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

/** 删除文件：确认模态列明数量后执行 batchDeleteFiles（仅纯 success 选择可达） */
function confirmDeleteFiles() {
    if (busy || !selected.size) return;
    if (selectionHasNonSuccess()) return;   // 双保险：按钮已禁用，防其它路径误入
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

// ==================== 删除日志 tab ====================

/** 加载删除台账（delGen 键控：过期响应/切页后的回包不落 DOM） */
async function refreshDeletions() {
    if (!ui) return;
    const gen = ++delGen;
    ui.delListBox.replaceChildren(el('div', { className: 'empty-state' }, '加载删除日志…'));
    let data;
    try {
        data = await api.scheduler.deletions(delPage, HIST_PAGE_SIZE, delSearchText || null);
    } catch (e) {
        if (!ui || gen !== delGen) return;
        ui.delListBox.replaceChildren(el('div', { className: 'empty-state' },
            '删除日志加载失败：' + api.errText(e)));
        return;
    }
    if (!ui || gen !== delGen) return;
    delLoaded = true;
    delDirty = false;
    delLogs = data?.logs || [];
    delExpanded = null;          // 行随重载重建，展开态作废
    const pg = data?.pagination || {};
    delTotal = pg.total || 0;
    delTotalPages = Math.max(1, pg.total_pages || 1);
    // 后端台账条数上限裁剪可能使当前页越界（含清空后 total=0），回拉重取
    if (delPage > delTotalPages) {
        delPage = delTotalPages;
        refreshDeletions();
        return;
    }
    const freed = data?.statistics?.total_freed_bytes || 0;
    ui.delSummary.replaceChildren(`累计释放 ${fmtBytes(freed)}`);
    renderDelLogs(delLogs);
    renderDelPager();
}

function renderDelLogs(logs) {
    if (!ui) return;
    if (!logs.length) {
        ui.delListBox.replaceChildren(el('div', { className: 'empty-state' },
            delSearchText ? `没有匹配「${delSearchText}」的删除记录` : '暂无删除记录'));
        return;
    }
    ui.delListBox.replaceChildren(...logs.map(delRow));
}

/**
 * 单条删除记录行：触发徽章 + 番号 + 删除时间 + 文件数/释放大小 + 警告徽章；
 * 整行可点击展开明细面板（路径与警告全文——数据已在条目内，无需二次请求）
 */
function delRow(entry) {
    const id = String(entry.id ?? '');
    const expanded = delExpanded === id;
    const trigger = entry.trigger === 'cleanup'
        ? { cls: 'accent', text: '自动清理' }
        : { cls: 'skip', text: '手动' };
    const key = entry.dvdid || entry.cid || '未知番号';
    const detail = el('div', { className: 'lib-hist-detail', hidden: expanded ? null : '' },
        expanded ? el('div', { className: 'lib-hist-detail-inner' },
            ...delDetailContent(entry)) : null);
    return el('div', {
        className: `lib-hist-item${expanded ? ' expanded' : ''}`,
        role: 'button',
        tabindex: '0',
        'aria-expanded': String(expanded),
        // 明细面板是行的子节点：在其中点击/选中文本不得触发行折叠（与任务历史行一致）
        onClick: e => {
            if (e.target.closest('.lib-hist-detail')) return;
            toggleDelRow(id);
        },
        onKeydown: e => {
            if (e.key === 'Enter' || e.key === ' ') {
                e.preventDefault();   // 空格不触发页面滚动
                if (e.target.closest('.lib-hist-detail')) return;
                toggleDelRow(id);
            }
        },
    },
        el('div', { className: 'lib-hist-row' },
            el('span', { className: `badge ${trigger.cls}` }, trigger.text),
            el('span', { className: 'lib-num' }, key),
            el('span', { className: 'lib-hist-time' }, fmt.datetime(entry.deleted_at)),
            el('span', { className: 'lib-hist-counts' },
                el('span', {}, `文件 ${entry.files?.length || 0} 个`),
                el('span', { className: 'ok-num' }, fmtBytes(entry.freed_bytes || 0))),
            entry.warnings?.length
                ? el('span', { className: 'badge fail' }, `警告 ${entry.warnings.length}`)
                : null,
            el('span', { className: 'lib-hist-caret' }, expanded ? '▾' : '▸')),
        detail);
}

/** 行展开/收起：整表局部重渲（台账数据在条目内，无网络开销） */
function toggleDelRow(id) {
    if (!ui) return;
    delExpanded = delExpanded === id ? null : id;
    renderDelLogs(delLogs);
}

/** 展开面板内容：输出目录 + 删除文件路径清单 + 警告全文（审计追溯） */
function delDetailContent(entry) {
    const drow = (label, ...values) => el('div', { className: 'lib-hist-drow' },
        el('span', { className: 'lib-hist-dlabel' }, label), ...values);
    const files = entry.files || [];
    return [
        el('div', { className: 'lib-hist-drows' },
            drow('输出目录', entry.output_dir ? el('code', {}, entry.output_dir) : '—'),
            drow('删除文件', `${files.length} 个`),
            drow('释放大小', fmtBytes(entry.freed_bytes || 0))),
        files.length
            ? el('div', { className: 'lib-hist-details' },
                files.map(f => el('div', { className: 'lib-hist-ditem' },
                    el('code', {}, f))))
            : el('div', { className: 'lib-hist-details-empty' }, '（无文件路径记录）'),
        entry.warnings?.length
            ? el('div', { className: 'lib-error' },
                ...entry.warnings.map(w => el('div', {}, w)))
            : null,
    ];
}

/** 台账分页器（与任务历史同形态，独立页码） */
function renderDelPager() {
    if (!ui) return;
    ui.delPager.replaceChildren(
        el('button', {
            className: 'btn',
            disabled: delPage <= 1 ? '' : null,
            onClick: () => goDelPage(delPage - 1),
        }, '上一页'),
        el('span', { className: 'lib-pager-info' },
            delTotal ? `第 ${delPage} / ${delTotalPages} 页 · 共 ${delTotal} 条` : '共 0 条'),
        el('button', {
            className: 'btn',
            disabled: delPage >= delTotalPages ? '' : null,
            onClick: () => goDelPage(delPage + 1),
        }, '下一页'));
}

function goDelPage(p) {
    const target = Math.min(Math.max(1, p), delTotalPages);
    if (target === delPage) return;
    delPage = target;
    refreshDeletions();
}

function onDelSearchInput(e) {
    clearTimeout(delSearchTimer);
    const value = e.target.value;
    delSearchTimer = setTimeout(() => {
        const text = value.trim();
        if (text === delSearchText) return;
        delSearchText = text;
        delPage = 1;
        refreshDeletions();
    }, SEARCH_DEBOUNCE_MS);
}

/** 清空全部删除台账：确认模态（不可撤销，仅清审计记录不动文件） */
function confirmClearDeletions() {
    if (!ui || delBusy) return;
    openModal({
        title: '清空删除台账',
        body: el('div', {},
            el('p', {}, '将删除全部删除审计记录，此操作不可撤销。'),
            el('p', { className: 'lib-batch-note' }, '影片文件不受影响；仅清空追溯记录。')),
        actions: [
            { label: '取消' },
            { label: '清空', className: 'danger', onClick: () => { doClearDeletions(); } },
        ],
    });
}

async function doClearDeletions() {
    if (!ui || delBusy) return;
    const mg = mountGen;             // I2：跨实例守卫
    delBusy = true;
    try {
        await api.scheduler.deletionsClear();
        if (!ui || mg !== mountGen) return;
        toast('已清空删除台账', 'success');
        delPage = 1;
        refreshDeletions();
    } catch (e) {
        if (!ui || mg !== mountGen) return;
        toast('清空失败：' + api.errText(e), 'error');
    } finally {
        if (ui && mg === mountGen) delBusy = false;
    }
}

// ==================== 任务终态自动刷新 ====================

function onProgress(p) {
    if (!ui) return;
    const status = p?.status || null;
    if (lastTaskStatus === 'running' && TERMINAL.includes(status)) {
        busy = false;        // C1 兜底：终态强制清 busy，任何路径遗漏都不会卡死按钮
        renderBatchBar();
        // 任务转终态：当前 tab 立即刷新；其余已加载 tab 置脏，切回时重载（各自页码保留）
        if (activePageTab === 'history') {
            refreshHistory();
            recordsDirty = true;
        } else if (activePageTab === 'deletions') {
            refreshDeletions();
            recordsDirty = true;
        } else {
            refresh();
            if (histLoaded) histDirty = true;
        }
        if (delLoaded) delDirty = true;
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

/** ISO 时间 → MM-DD HH:mm:ss（无法解析返回 — ） */
function fmtLogTime(v) {
    const d = new Date(v);
    if (!v || Number.isNaN(d.getTime())) return '—';
    const p = n => String(n).padStart(2, '0');
    return `${p(d.getMonth() + 1)}-${p(d.getDate())} `
        + `${p(d.getHours())}:${p(d.getMinutes())}:${p(d.getSeconds())}`;
}

/** 起止时间差 → 可读时长（缺 end / 解析失败 / 负值返回 null，调用方自行兜底） */
function fmtDuration(start, end) {
    if (!start || !end) return null;
    const s = new Date(start);
    const e = new Date(end);
    if (Number.isNaN(s.getTime()) || Number.isNaN(e.getTime())) return null;
    const sec = (e - s) / 1000;
    if (sec < 0) return null;
    if (sec < 60) return `${sec.toFixed(1)} 秒`;
    const m = Math.floor(sec / 60);
    if (m < 60) return `${m} 分 ${Math.floor(sec % 60)} 秒`;   // floor：round 会出现"60 秒"
    return `${Math.floor(m / 60)} 时 ${m % 60} 分`;
}

/** 字节数 → 可读大小（<1MB 保留整数 KB；否则一位小数 MB / 两位小数 GB） */
function fmtBytes(n) {
    const v = Number(n) || 0;
    if (v < 1024 * 1024) return `${(v / 1024).toFixed(0)} KB`;
    if (v < 1024 ** 3) return `${(v / 1024 ** 2).toFixed(1)} MB`;
    return `${(v / 1024 ** 3).toFixed(2)} GB`;
}
