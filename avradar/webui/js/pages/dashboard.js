// 仪表盘页：状态卡行 / 进行中任务实时进度 / 最近刮削记录 / 扫描 CTA
// 数据来源：
//   - 状态卡：/scheduler/status + /scheduler/statistics（mount 拉取 + 30s 轮询）
//   - 任务卡：store.taskProgress（WS 推送，订阅即回放现值）；running 才渲染
//     （含「停止任务」按钮：轻确认模态 → POST /tasks/stop，服务端只发停止信号、
//     任务转 stopped 后 WS 推终态，卡片自动切摘要），终态摘要仅在本页会话内
//     见过 running 后展示，否则整卡隐藏不留占位
//   - 最近刮削：/scheduler/records 前 6 条横向卡片；taskProgress 终态迁移自动刷新；
//     封面探测/回收统一走 ui/cover.js（.jpg→.png→.webp，blob 按渲染代数键控）
//   - 扫描 CTA：配置了 scanner.input_directory 时直达确认视图（/config 取
//     input_directory + output_folder_pattern 做输出预览）；未配置/读取失败
//     回退 /files/browse 逐级浏览（含返回上级）→ /tasks/scan + /tasks/start
//     （scan 响应的 movies 原样透传给 start；确认视图可随时「更换目录」）
// 渲染纪律：动态内容一律经 dom.js 的 el() 以文本子节点写入（等价 escapeHtml），
//   不拼 HTML 字符串；封面 blob URL 于重渲染/卸载前统一 revoke
import { api } from '../api.js';
import * as store from '../store.js';
import { el, fmt } from '../ui/dom.js';
import { openModal, closeModal } from '../ui/modal.js';
import { toast } from '../ui/toast.js';
import { loadCover, nextGen as nextCoverGen, revokeAll as revokeCovers, coverPattern } from '../ui/cover.js';

const REFRESH_MS = 30000;   // 状态卡轮询间隔
const RECORDS_COUNT = 6;    // 最近刮削展示条数
const TERMINAL = ['completed', 'error', 'stopped'];

// ---- 页面可变状态（mount 重建 / unmount 清空；异步回调用 ui 判活） ----
let ui = null;              // 骨架元素引用集合
let cardsTimer = null;      // 状态卡轮询句柄
let unsubProgress = null;   // taskProgress 订阅退订句柄
let recordsGen = 0;         // 记录区渲染代数：过期响应不落 DOM
let browseSeq = 0;          // 目录浏览代数：快速连点目录时旧响应作废
let seenRunning = false;    // 本页会话内是否见过 running（决定终态摘要去留）
let lastStatus = null;      // taskProgress 上次状态（检测 running→终态迁移）
let scanBusy = false;       // CTA 确认按钮防重入
let stopBusy = false;       // 停止任务防重入

export function mount(container) {
    seenRunning = false;
    lastStatus = null;
    scanBusy = false;
    stopBusy = false;
    recordsGen++;
    container.replaceChildren(buildSkeleton());
    refreshCards();
    cardsTimer = setInterval(refreshCards, REFRESH_MS);
    refreshRecords();
    // 订阅即回放现值：刷新页面时正在跑的任务立即上卡
    unsubProgress = store.subscribe('taskProgress', onProgress);
}

export function unmount() {
    clearInterval(cardsTimer);
    cardsTimer = null;
    unsubProgress?.();
    unsubProgress = null;
    revokeCovers();        // 封面 blob 全回收 + 在途请求作废
    recordsGen++;          // 在途记录请求作废
    closeModal();          // 页面协议：modal-root 在 #main 外，切页必须清
    ui = null;
}

// ==================== 骨架 ====================

function buildSkeleton() {
    ui = {};
    // 1. 状态卡行
    ui.nextScan = el('div', { className: 'dash-card-value' }, '—');
    ui.nextSub = el('div', { className: 'dash-card-sub' }, '加载中…');
    ui.statDone = el('span', { className: 'dash-num ok' }, '—');
    ui.statFail = el('span', { className: 'dash-num fail' }, '—');
    ui.statPending = el('div', { className: 'dash-card-value' }, '—');
    const cards = el('section', { className: 'dash-cards' },
        el('div', { className: 'card dash-card' },
            el('div', { className: 'dash-card-label' }, '下轮扫描'),
            ui.nextScan,
            ui.nextSub),
        el('div', { className: 'card dash-card' },
            el('div', { className: 'dash-card-label' }, '累计成功 / 失败'),
            el('div', { className: 'dash-card-value' },
                ui.statDone, el('span', { className: 'dash-sep' }, ' 成功 · '),
                ui.statFail, el('span', { className: 'dash-sep' }, ' 失败')),
            el('div', { className: 'dash-card-sub' }, '刮削记录累计统计')),
        el('div', { className: 'card dash-card' },
            el('div', { className: 'dash-card-label' }, '待重试'),
            ui.statPending,
            el('div', { className: 'dash-card-sub' }, '等待下轮重试的影片')));

    // 2. 进行中任务卡（running / 本会话终态摘要；其余整卡隐藏）
    ui.taskCard = el('section', { className: 'card dash-task', hidden: true });

    // 3. 最近刮削记录
    ui.recordsBox = el('div', { className: 'dash-records' });
    const records = el('section', { className: 'dash-section' },
        el('h2', {}, '最近刮削'),
        ui.recordsBox);

    // 4. 主 CTA（任务进行中禁用，省一次服务端拒绝；onProgress 实时切换）
    ui.scanBtn = el('button', { className: 'btn primary dash-scan-btn', onClick: openScanModal }, '扫描');
    const cta = el('section', { className: 'card dash-cta' },
        ui.scanBtn,
        el('p', { className: 'dash-cta-sub' }, '选择媒体目录，预览输出路径后发起一轮刮削'));

    return el('div', { className: 'dash' }, cards, ui.taskCard, records, cta);
}

// ==================== 1. 状态卡 ====================

async function refreshCards() {
    if (!ui) return;
    // 下轮扫描 = last_scan_time + interval（前端近似值）
    try {
        const data = await api.scheduler.status();
        if (!ui) return;
        const st = data?.status || {};
        if (!st.enabled) {
            ui.nextScan.replaceChildren('未启用');
            ui.nextSub.replaceChildren(
                '定时扫描未启用，',
                el('a', { href: '#/settings' }, '前往设置开启'));
        } else if (st.last_scan_time) {
            const next = new Date(st.last_scan_time).getTime() + (st.interval_minutes || 0) * 60000;
            if (Number.isFinite(next)) {
                ui.nextScan.replaceChildren(fmt.datetime(next));
                const overdue = next <= Date.now() ? ' · 已到期，等待执行' : '';
                ui.nextSub.replaceChildren(
                    `每 ${st.interval_minutes ?? '?'} 分钟一轮 · 上次 ${fmt.datetime(st.last_scan_time)}${overdue}`);
            } else {
                ui.nextScan.replaceChildren('—');
                ui.nextSub.replaceChildren('上次扫描时间无法解析');
            }
        } else {
            ui.nextScan.replaceChildren('即将开始');
            ui.nextSub.replaceChildren(`每 ${st.interval_minutes ?? '?'} 分钟一轮 · 等待首轮扫描`);
        }
    } catch (e) {
        if (!ui) return;
        ui.nextScan.replaceChildren('—');
        ui.nextSub.replaceChildren('读取失败：' + api.errText(e));
    }
    // 累计成功/失败 + 待重试
    try {
        const data = await api.scheduler.statistics();
        if (!ui) return;
        const s = data?.statistics || {};
        ui.statDone.textContent = String(s.success ?? 0);
        ui.statFail.textContent = String(s.failed ?? 0);
        ui.statPending.textContent = String(s.pending ?? 0);
    } catch (e) {
        if (!ui) return;
        ui.statDone.textContent = '—';
        ui.statFail.textContent = '—';
        ui.statPending.textContent = '—';
    }
}

// ==================== 2. 进行中任务卡 ====================

function onProgress(p) {
    if (!ui) return;
    renderTaskCard(p);
    // 扫描 CTA：任务进行中禁用（服务端会拒，前端先省一次往返）
    ui.scanBtn.disabled = p?.status === 'running';
    // running -> 终态迁移：记录与统计立即刷新（无需等 30s 轮询）
    const status = p?.status || null;
    if (lastStatus === 'running' && TERMINAL.includes(status)) {
        refreshRecords();
        refreshCards();
    }
    lastStatus = status;
}

function renderTaskCard(p) {
    if (!ui) return;
    if (p?.status === 'running') {
        seenRunning = true;
        ui.taskCard.hidden = false;
        ui.taskCard.replaceChildren(renderRunning(p));
    } else if (seenRunning && TERMINAL.includes(p?.status)) {
        ui.taskCard.hidden = false;
        ui.taskCard.replaceChildren(renderSummary(p));
    } else {
        ui.taskCard.hidden = true;   // idle / 未见 running 的旧终态：整卡隐藏
    }
}

function renderRunning(p) {
    const total = p.total_movies || 0;
    const done = p.completed_movies || 0;
    const pct = total > 0 ? Math.min(100, Math.round(done / total * 100)) : 0;
    const cm = p.current_movie;
    const crawlerRows = (cm?.crawlers || []).map(crawlerRow);
    return el('div', {},
        el('div', { className: 'dash-task-head' },
            el('h2', {}, '刮削进行中'),
            el('div', { className: 'dash-task-tools' },
                el('span', { className: 'dash-task-count' }, `${done} / ${total} 部 · ${pct}%`),
                // 仅 running 卡渲染此按钮（renderRunning 只在 running 态被调）
                el('button', { className: 'btn danger', onClick: confirmStopTask }, '停止任务'))),
        el('div', { className: 'progress dash-progress' },
            el('div', { className: 'progress-fill', style: { width: pct + '%' } })),
        cm
            ? el('div', { className: 'dash-cur' },
                el('div', { className: 'dash-cur-title' },
                    el('span', { className: 'dash-cur-id' }, cm.dvdid || '…'),
                    el('span', { className: 'dash-cur-step' },
                        `${cm.step || '-'}（${cm.step_index || 0}/${cm.total_steps || 0}）`)),
                el('div', { className: 'dash-crawlers' },
                    crawlerRows.length
                        ? crawlerRows
                        : el('div', { className: 'dash-muted' }, '爬虫任务派发中…')))
            : el('div', { className: 'dash-muted dash-cur' }, '正在切换下一部影片…'));
}

/** 爬虫状态行：名字 + 徽章（running 转圈 / ok 绿 / skipped 灰 / failed 红）+ 失败 detail */
function crawlerRow(c) {
    const st = c.status || '';
    let badge;
    if (st === 'running') {
        badge = el('span', { className: 'badge running' }, el('span', { className: 'spinner' }), '进行中');
    } else if (st === 'ok') {
        badge = el('span', { className: 'badge ok' }, '成功');
    } else if (st === 'skipped') {
        badge = el('span', { className: 'badge skip' }, '跳过');
    } else if (st === 'failed') {
        badge = el('span', { className: 'badge fail' }, '失败');
    } else {
        badge = el('span', { className: 'badge' }, st || '未知');
    }
    return el('div', { className: 'dash-crawler-row' },
        el('span', { className: 'dash-crawler-name' }, c.name || '?'),
        badge,
        // detail 仅失败时展示；文本节点写入即转义
        st === 'failed' && c.detail
            ? el('span', { className: 'dash-crawler-detail' }, c.detail)
            : null);
}

function renderSummary(p) {
    const title = p.status === 'completed' ? '任务完成' : p.status === 'stopped' ? '任务已停止' : '任务出错';
    // 摘要进度条按实际处理量渲染：completed 才是 100%，error/stopped 反映
    // 中断时的真实进度（此前恒 100% 具有误导性）
    const total = p.total_movies || 0;
    const done = p.completed_movies || 0;
    const pct = p.status === 'completed'
        ? 100
        : (total > 0 ? Math.min(100, Math.round(done / total * 100)) : 0);
    return el('div', {},
        el('div', { className: 'dash-task-head' },
            el('h2', {}, title),
            el('span', { className: 'dash-task-count' }, `已处理 ${done} / ${total} 部`)),
        el('div', { className: 'progress dash-progress' },
            el('div', {
                className: `progress-fill ${p.status === 'completed' ? 'ok' : p.status === 'error' ? 'fail' : ''}`,
                style: { width: pct + '%' },
            })),
        p.error_message ? el('p', { className: 'dash-error' }, p.error_message) : null,
        el('a', { className: 'dash-link', href: '#/library' }, '查看记录 ›'));
}

/** 停止确认：轻量模态（误点代价 = 停一轮扫描，加一层确认防手滑） */
function confirmStopTask() {
    if (!ui || stopBusy) return;
    openModal({
        title: '停止任务',
        body: el('div', {},
            el('p', {}, '确定停止当前刮削任务吗？'),
            el('p', { className: 'dash-muted' },
                '已处理的记录会保留，未处理的影片留待下次扫描重试。')),
        actions: [
            { label: '取消' },
            { label: '停止任务', className: 'danger', onClick: () => { doStopTask(); } },
        ],
    });
}

/**
 * 停止任务：POST /tasks/stop。服务端语义 = 只发停止信号（置 stop 标志），
 * 当前影片收尾后任务转 stopped 并由 WS 推终态（本页 onProgress 切摘要卡）。
 * 200 + success=false（无任务在跑）/ 200 + success=true 均为正常回包，按文案 toast
 */
async function doStopTask() {
    if (!ui || stopBusy) return;
    stopBusy = true;
    try {
        const data = await api.tasks.stop();
        if (!ui) return;
        if (data?.success) {
            toast(data?.message || '已发送停止信号', 'success');
        } else {
            toast(data?.message || '没有正在运行的任务', 'info');
        }
    } catch (e) {
        if (!ui) return;
        toast('停止失败：' + api.errText(e), 'error');
    } finally {
        stopBusy = false;
    }
}

// ==================== 3. 最近刮削记录 ====================

async function refreshRecords() {
    if (!ui) return;
    const gen = ++recordsGen;
    const cgen = nextCoverGen();   // 翻代：上一轮封面 blob 回收 + 在途请求作废
    try {
        // 封面文件名模板取自配置（进程内缓存，仅首次产生一次请求）
        const [data, pattern] = await Promise.all([
            api.scheduler.records('all', 1, RECORDS_COUNT),
            coverPattern(),
        ]);
        if (!ui || gen !== recordsGen) return;
        const records = data?.records || [];
        // replaceChildren 不拍平数组（数组会被按 DOMString 字符串化），必须展开
        ui.recordsBox.replaceChildren(...(records.length
            ? records.map(r => recordCard(r, cgen, pattern))
            : [el('div', { className: 'empty-state dash-records-empty' }, '暂无刮削记录')]));
    } catch (e) {
        if (!ui || gen !== recordsGen) return;
        ui.recordsBox.replaceChildren(
            el('div', { className: 'empty-state dash-records-empty' }, '记录加载失败：' + api.errText(e)));
    }
}

/**
 * 单条记录卡：封面（ui/cover.js 探测 .jpg/.png/.webp，miss 降级番号占位块）
 * + 番号 + 状态徽章 + 时间
 */
function recordCard(r, cgen, pattern) {
    const num = r.dvdid || r.cid || '未知番号';
    const status = r.status || '';
    const badgeClass = status === 'success' ? 'ok' : status === 'failed' ? 'fail' : 'pending';
    const badgeText = status === 'success' ? '成功' : status === 'failed' ? '失败' : '待处理';

    const cover = el('div', { className: 'dash-cover' },
        el('span', { className: 'dash-cover-ph' }, num));
    loadCover({ output_dir: r.output_dir, dvdid: r.dvdid || r.cid, basename: r.basename, pattern }, cgen)
        .then(url => {
            // null = 无封面/网络失败/已翻代（迟到 blob 模块内已自行回收）
            if (!url || !cover.isConnected) return;
            cover.replaceChildren(
                el('img', { className: 'dash-cover-img', src: url, alt: num, loading: 'lazy' }));
        });

    return el('div', { className: 'dash-record' },
        cover,
        el('div', { className: 'dash-record-info' },
            el('div', { className: 'dash-record-num' }, num),
            el('div', { className: 'dash-record-meta' },
                el('span', { className: `badge ${badgeClass}` }, badgeText),
                r.last_attempt
                    ? el('span', { className: 'dash-record-time' }, fmt.datetime(r.last_attempt))
                    : null)));
}

// ==================== 4. 扫描 CTA（目录浏览 → 输出预览 → scan+start） ====================

function openScanModal() {
    const body = el('div', {});
    openModal({ title: '扫描媒体目录', body });
    body.replaceChildren(el('div', { className: 'dash-muted' }, '读取配置…'));
    (async () => {
        let inputDir = null;
        try {
            const data = await api.config.get();
            inputDir = data?.config?.scanner?.input_directory || null;
        } catch (e) {   // 配置读取失败 → 回退目录浏览，与未配置同路径
            inputDir = null;
        }
        if (!body.isConnected) return;   // 模态已关闭则作废
        if (inputDir) {
            renderConfirmView(body, inputDir);   // 设置页已选过输入目录：跳过目录浏览直达确认
        } else {
            renderBrowseView(body);
        }
    })();
}

/** 目录逐级浏览：当前路径 + 返回上级 + 子目录列表 + 选定当前目录 */
async function renderBrowseView(body, path = null) {
    const seq = ++browseSeq;
    body.replaceChildren(el('div', { className: 'dash-muted' }, '加载目录…'));
    let data;
    try {
        data = await api.files.browse(path);
    } catch (e) {
        if (seq !== browseSeq || !body.isConnected) return;
        body.replaceChildren(
            el('p', { className: 'dash-error' }, '目录读取失败：' + api.errText(e)),
            el('button', { className: 'btn', onClick: () => renderBrowseView(body, path) }, '重试'));
        return;
    }
    if (seq !== browseSeq || !body.isConnected) return;

    const current = data?.current_path || '';
    const dirs = data?.directories || [];
    const rows = [];
    if (data?.parent_path) {
        rows.push(el('button', { className: 'dir-row parent', onClick: () => renderBrowseView(body, data.parent_path) },
            el('span', { className: 'dir-icon' }, '↩'),
            el('span', { className: 'dir-name' }, '返回上级')));
    }
    for (const d of dirs) {
        rows.push(el('button', { className: 'dir-row', onClick: () => renderBrowseView(body, d.path) },
            el('span', { className: 'dir-icon' }, '▸'),
            el('span', { className: 'dir-name' }, d.name || d.path),
            el('span', { className: 'dir-open' }, '进入 ›')));
    }
    body.replaceChildren(
        el('div', { className: 'scan-path' },
            el('span', { className: 'dash-muted' }, '当前目录：'),
            el('code', {}, current || '/')),
        rows.length
            ? el('div', { className: 'scan-dir-list' }, rows)
            : el('div', { className: 'dash-muted' }, '（无子目录）'),
        el('div', { className: 'scan-actions' },
            el('button', { className: 'btn primary', onClick: () => renderConfirmView(body, current) }, '选定此目录')));
}

/** 选定目录后的确认视图：扫描根 + 输出路径预览（模板原样展示，未配置变量不替换） */
async function renderConfirmView(body, root) {
    body.replaceChildren(el('div', { className: 'dash-muted' }, '读取输出路径配置…'));
    let pattern = '';
    try {
        const data = await api.config.get();
        pattern = data?.config?.summarizer?.path?.output_folder_pattern || '';
    } catch (e) {   // 配置读取失败不阻断扫描，仅无预览
        pattern = '';
    }
    if (!body.isConnected) return;
    const preview = pattern
        ? (/[\\/]$/.test(pattern) ? pattern : pattern + '/')
        : '（未配置，输出路径取决于服务端默认值）';
    const startBtn = el('button', { className: 'btn primary', onClick: e => startScan(root, e.currentTarget, body) }, '开始扫描');
    body.replaceChildren(
        el('div', { className: 'scan-confirm' },
            el('div', { className: 'scan-field' },
                el('div', { className: 'scan-field-label' }, '扫描目录'),
                el('code', { className: 'scan-path-value' }, root)),
            el('div', { className: 'scan-field' },
                el('div', { className: 'scan-field-label' }, '输出路径预览（{num} 等变量原样保留）'),
                el('code', { className: 'scan-path-value' }, preview)),
            el('div', { className: 'scan-actions' },
                el('button', { className: 'btn ghost', onClick: () => renderBrowseView(body, root) }, '更换目录'),
                startBtn)));
}

/** 确认：scan 拿 movies 原样传 start；成功关模态，失败保留确认视图（重选/重试都在原位） */
async function startScan(root, btn, body) {
    if (scanBusy) return;
    scanBusy = true;
    btn.disabled = true;
    btn.textContent = '扫描中…';
    try {
        const scan = await api.tasks.scan(root);
        if (!scan?.total) {
            toast('未发现待处理的影片（可能均已成功处理）', 'info');
            closeModal();
            return;
        }
        btn.textContent = `发现 ${scan.total} 部，启动刮削…`;
        await api.tasks.start(scan.movies, root);   // movies 原样透传
        toast(`已开始处理 ${scan.total} 部影片`, 'success');
        closeModal();
    } catch (e) {
        toast('扫描失败：' + api.errText(e), 'error');
        // 保留模态并回到确认视图：用户不必重新导航目录树即可重试或重选目录
        renderConfirmView(body, root);
    } finally {
        scanBusy = false;
    }
}
