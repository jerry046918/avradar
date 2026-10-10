// 爬虫页：按影片类型分组的选择器（启用开关 + 组内优先级排序）+ 连通性测试 / Cookie 管理
// 数据合成：
//   - /crawlers 列表（name/cookie_type/has_custom_cookies/needs_cookie_config）
//   - /config 的 crawler.selection（类型 -> 已启用爬虫 id 数组，数组顺序即聚合优先级）
// 分组：normal（DVD 番号）/ fc2 / cid（FANZA 数字番号）/ getchu / gyutto，14 个爬虫
//   恰好按候选表分进 5 组；selection 里出现但不在候选表内的 id 防御性归入 normal 渲染
// 交互：
//   - 启用开关：勾选追加到组末（优先级最低，上移自行调），取消即从数组移除
//   - 上移/下移：交换相邻位（首/尾对应按钮禁用）；仅已启用行有排序按钮
//   - 保存：组装 {crawler:{selection}} 走 PUT /config（schema 校验兜底，失败 toast
//     后端逐字段校验信息）→ 成功后重拉 /config 确认落盘并重建基线
//   - 脏状态离开拦截：导出 beforeLeave()（main.js 路由询问）+ beforeunload（刷新/关页）
//   - 单个/全部测试：POST /crawlers/{id}/test、/crawlers/test-all，结果徽章含耗时，
//     失败 detail 进 title 提示与 toast；全部测试期间各行按钮禁用防交叉
//   - Cookie 模态（login 型）：GET 读出（值为 ****** 脱敏）→ textarea 逐行 name=value
//     → PUT 保存（后端过滤 ****** 行）→ 刷新列表更新「已配置」徽章
// 渲染纪律：动态内容一律经 dom.js 的 el() 以文本子节点写入（等价 escapeHtml），
//   不拼 HTML 字符串；异步回包后写 UI 前查 ui 判活，unmount 全清理
import { api } from '../api.js';
import { el } from '../ui/dom.js';
import { openModal, closeModal } from '../ui/modal.js';
import { toast } from '../ui/toast.js';

// 类型分组与候选爬虫（与后端 CRAWLER_INFO / 配置模板的默认分组一致）
const GROUPS = [
    { id: 'normal', label: '普通影片', desc: 'DVD 番号影片（如 ABC-001）', candidates: ['javbus', 'javdb', 'javlib', 'jav321', 'javmenu', 'mgstage', 'prestige', 'airav', 'avwiki'] },
    { id: 'fc2', label: 'FC2', desc: 'FC2 PPV 影片（FC2-1234567）', candidates: ['fc2', 'fc2ppvdb'] },
    { id: 'cid', label: '数字番号', desc: 'FANZA/DMM 数字内容番号影片', candidates: ['fanza'] },
    { id: 'getchu', label: 'DLgetchu', desc: 'DLgetchu 数字作品', candidates: ['dl_getchu'] },
    { id: 'gyutto', label: 'Gyutto', desc: 'Gyutto 数字作品', candidates: ['gyutto'] },
];

// ---- 页面可变状态（mount 重建 / unmount 清空；异步回调用 ui 判活） ----
let ui = null;                  // 骨架元素引用集合
let mountGen = 0;               // mount 代数：unmount 后在途回包自弃
let crawlerMap = new Map();     // id -> /crawlers 列表项
let extraCandidates = [];       // 不在候选表内的爬虫 id（防御，并入 normal 组）
let selection = null;           // 工作副本 {type: [id]}（顺序即优先级）
let savedSelection = null;      // 已保存基线（脏比较用）
let testResults = new Map();    // id -> {pending} | {success,response_time_ms,message}
let testingAll = false;         // 全部测试进行中（禁用行内测试按钮）
let saveBusy = false;           // 保存防重入
let cookieBusy = false;         // Cookie 模态保存防重入
let leavePending = null;        // 离开确认 Promise（并发导航共享同一次弹窗）
let unloadHandler = null;       // beforeunload 句柄

export function mount(container) {
    mountGen++;
    crawlerMap = new Map();
    extraCandidates = [];
    selection = null;
    savedSelection = null;
    testResults = new Map();
    testingAll = false;
    saveBusy = false;
    cookieBusy = false;
    leavePending = null;
    unloadHandler = e => {
        if (isDirty()) { e.preventDefault(); e.returnValue = ''; }
    };
    window.addEventListener('beforeunload', unloadHandler);
    container.replaceChildren(buildSkeleton());
    loadData();
}

export function unmount() {
    mountGen++;
    window.removeEventListener('beforeunload', unloadHandler);
    unloadHandler = null;
    closeModal();          // 页面协议：modal-root 在 #main 外，切页必须清
    ui = null;
}

/** 路由离开询问（main.js 调用）：脏状态弹确认，false = 留在本页 */
export function beforeLeave() {
    if (!isDirty()) return true;
    if (!leavePending) {
        leavePending = confirmDiscard().finally(() => { leavePending = null; });
    }
    return leavePending;
}

// ==================== 骨架 ====================

function buildSkeleton() {
    ui = {};
    ui.saveBtn = el('button', { className: 'btn primary', disabled: true, onClick: save }, '保存选择');
    ui.testAllBtn = el('button', { className: 'btn', onClick: testAll }, '全部测试');
    ui.dirtyBadge = el('span', { className: 'badge pending', hidden: true }, '有未保存更改');
    ui.groupsBox = el('div', { className: 'crw-groups' });
    return el('div', { className: 'crw' },
        el('section', { className: 'card crw-intro' },
            el('p', {}, '勾选参与刮削的爬虫并调整优先级。启用的爬虫越多，单部影片刮削越慢；'),
            el('p', {}, '组内顺序即数据聚合优先级——同名数据以靠前的爬虫为准，新启用的爬虫排在组末。'),
            el('div', { className: 'crw-actions' },
                ui.saveBtn,
                ui.testAllBtn,
                ui.dirtyBadge)),
        ui.groupsBox);
}

// ==================== 数据加载 ====================

async function loadData() {
    if (!ui) return;
    const gen = mountGen;
    ui.groupsBox.replaceChildren(el('div', { className: 'crw-muted crw-loading' }, '加载爬虫与配置…'));
    let list, cfg;
    try {
        [list, cfg] = await Promise.all([api.crawlers.list(), api.config.get()]);
    } catch (e) {
        if (!ui || gen !== mountGen) return;
        ui.groupsBox.replaceChildren(
            el('div', { className: 'crw-muted crw-loading' }, '加载失败：' + api.errText(e)),
            el('button', { className: 'btn', onClick: loadData }, '重试'));
        return;
    }
    if (!ui || gen !== mountGen) return;
    applyCrawlers(list?.crawlers || []);
    savedSelection = normalizeSelection(cfg?.config?.crawler?.selection);
    selection = JSON.parse(JSON.stringify(savedSelection));
    renderAll();
}

/** 建 id->详情索引；不在任何候选表内的爬虫防御性并入 normal 组 */
function applyCrawlers(list) {
    crawlerMap = new Map(list.map(c => [c.id, c]));
    const known = new Set(GROUPS.flatMap(g => g.candidates));
    extraCandidates = list.map(c => c.id).filter(id => !known.has(id));
}

/** selection 归一化：五组齐全、去重、保持数组顺序 */
function normalizeSelection(raw) {
    const out = {};
    for (const g of GROUPS) {
        const arr = Array.isArray(raw?.[g.id]) ? raw[g.id].map(String) : [];
        out[g.id] = [...new Set(arr)];
    }
    return out;
}

// ==================== 渲染 ====================

function renderAll() {
    if (!ui) return;
    ui.groupsBox.replaceChildren(...GROUPS.map(buildGroup));
    updateActionBar();
}

function updateActionBar() {
    if (!ui) return;
    const dirty = isDirty();
    ui.saveBtn.disabled = !dirty || saveBusy;
    ui.saveBtn.textContent = saveBusy ? '保存中…' : '保存选择';
    ui.dirtyBadge.hidden = !dirty;
}

function buildGroup(g) {
    const enabledIds = selection[g.id];
    const enabledSet = new Set(enabledIds);
    const candidates = g.id === 'normal' ? g.candidates.concat(extraCandidates) : g.candidates;
    const disabledIds = candidates.filter(id => !enabledSet.has(id) && crawlerMap.has(id));
    const rows = [];
    // selection 里的 id 优先按配置顺序渲染（API 缺详情时以 id 兜底展示）
    enabledIds.forEach((id, i) => rows.push(buildRow(crawlerMap.get(id) || { id, name: id, cookie_type: 'none' }, g.id, i)));
    disabledIds.forEach(id => rows.push(buildRow(crawlerMap.get(id), g.id, -1)));
    return el('section', { className: 'card crw-group' },
        el('div', { className: 'crw-group-head' },
            el('h2', {}, g.label),
            el('span', { className: 'crw-group-count' }, `${enabledIds.length} 启用 / 共 ${enabledIds.length + disabledIds.length}`)),
        el('p', { className: 'crw-group-sub' }, `${g.desc}；顺序即聚合优先级`),
        enabledIds.length === 0
            && el('div', { className: 'crw-warn' }, '该组未启用任何爬虫，对应类型影片将无法刮削'),
        el('div', { className: 'crw-rows' }, rows));
}

/** 单行：优先序号 + 上移/下移（未启用行为占位）+ 启用开关 + 名称 + cookie 徽章 + 测试结果 + 操作 */
function buildRow(c, groupId, idx) {
    const enabled = idx >= 0;
    const last = selection[groupId].length - 1;
    const [bcls, btext] = cookieBadge(c);
    const tr = testResults.get(c.id);
    return el('div', { className: `crw-row${enabled ? '' : ' off'}`, dataset: { id: c.id, type: groupId } },
        el('span', { className: 'crw-idx' }, enabled ? String(idx + 1) : ''),
        // 未启用行渲染等宽占位，保持列对齐（可勾选启用，无排序按钮）
        enabled
            ? el('button', { className: 'crw-move', title: '上移（提高优先级）', disabled: idx === 0, onClick: () => move(groupId, idx, -1) }, '↑')
            : el('span', { className: 'crw-move ph', 'aria-hidden': 'true' }, '↑'),
        enabled
            ? el('button', { className: 'crw-move', title: '下移（降低优先级）', disabled: idx === last, onClick: () => move(groupId, idx, 1) }, '↓')
            : el('span', { className: 'crw-move ph', 'aria-hidden': 'true' }, '↓'),
        el('label', { className: 'crw-toggle' },
            el('input', { type: 'checkbox', checked: enabled, onChange: ev => toggle(groupId, c.id, ev.target.checked) }),
            el('span', { className: 'crw-name' }, c.name || c.id)),
        el('span', { className: `badge ${bcls}` }, btext),
        testBadge(c.id, tr),
        el('span', { className: 'crw-row-actions' },
            el('button', { className: 'btn crw-mini-btn', disabled: tr?.pending, onClick: () => testOne(c.id) }, '测试'),
            c.needs_cookie_config
                ? el('button', { className: 'btn crw-mini-btn', onClick: () => openCookieModal(c) }, 'Cookie')
                : null));
}

/** cookie_type -> 徽章：none=免登录 / builtin=内置验证 / login=已配置|需登录 */
function cookieBadge(c) {
    if (c.cookie_type === 'builtin') return ['pending', '内置验证'];
    if (c.cookie_type === 'login') return c.has_custom_cookies ? ['ok', '已配置'] : ['fail', '需登录'];
    return ['skip', '免登录'];
}

function testBadge(id, tr) {
    if (tr?.pending) return el('span', { className: 'crw-test badge pending' }, '测试中…');
    if (tr) {
        return el('span', {
            className: `crw-test badge ${tr.success ? 'ok' : 'fail'}`,
            title: tr.message || '',
        }, tr.success ? `${tr.response_time_ms ?? '?'}ms` : '失败');
    }
    return el('span', { className: 'crw-test' }, '未测试');
}

// ==================== 选择编辑（开关 / 排序） ====================

function toggle(groupId, id, on) {
    if (!ui) return;
    const arr = selection[groupId];
    const i = arr.indexOf(id);
    if (on && i === -1) arr.push(id);        // 新启用排组末，优先级最低
    else if (!on && i !== -1) arr.splice(i, 1);
    renderAll();
}

function move(groupId, idx, dir) {
    if (!ui) return;
    const arr = selection[groupId];
    const j = idx + dir;
    if (j < 0 || j >= arr.length) return;
    [arr[idx], arr[j]] = [arr[j], arr[idx]];
    renderAll();
}

function isDirty() {
    return !!selection && !!savedSelection
        && JSON.stringify(selection) !== JSON.stringify(savedSelection);
}

// ==================== 保存 ====================

async function save() {
    if (saveBusy || !isDirty()) return;
    saveBusy = true;
    updateActionBar();
    try {
        await api.config.put({ crawler: { selection: JSON.parse(JSON.stringify(selection)) } });
        if (!ui) return;
        // 重拉确认：以服务端落盘结果重建基线（而非盲目信任本地副本）
        const cfg = await api.config.get();
        if (!ui) return;
        savedSelection = normalizeSelection(cfg?.config?.crawler?.selection);
        selection = JSON.parse(JSON.stringify(savedSelection));
        toast('爬虫选择已保存并生效', 'success');
    } catch (e) {
        // 后端 schema 校验失败时 detail 内含逐字段错误信息，整段透传
        toast('保存失败：' + api.errText(e), 'error');
    } finally {
        saveBusy = false;
        if (ui) renderAll();
    }
}

// ==================== 连通性测试 ====================

async function testOne(id) {
    if (!ui || testingAll) return;
    const gen = mountGen;
    testResults.set(id, { pending: true });
    renderAll();
    try {
        const r = await api.crawlers.test(id);
        if (gen !== mountGen) return;
        testResults.set(id, {
            success: !!r?.success,
            response_time_ms: r?.response_time_ms,
            message: r?.message || '',
        });
        if (r && !r.success) toast(`${nameOf(id)} 测试失败：${r.message || '未知原因'}`, 'error');
    } catch (e) {
        if (gen !== mountGen) return;
        testResults.set(id, { success: false, response_time_ms: 0, message: api.errText(e) });
        toast(`${nameOf(id)} 测试失败：` + api.errText(e), 'error');
    }
    if (ui) renderAll();
}

async function testAll() {
    if (!ui || testingAll || !selection) return;   // 数据未就绪（加载中）不启动
    testingAll = true;
    const gen = mountGen;
    ui.testAllBtn.disabled = true;
    ui.testAllBtn.textContent = '测试中…';
    for (const id of crawlerMap.keys()) testResults.set(id, { pending: true });
    renderAll();
    let results = [];
    try {
        const r = await api.crawlers.testAll();
        if (gen !== mountGen) return;
        results = r?.results || [];
        for (const item of results) {
            testResults.set(item.crawler_id, {
                success: !!item.success,
                response_time_ms: item.response_time_ms,
                message: item.message || '',
            });
        }
        const ok = results.filter(x => x.success).length;
        toast(`测试完成：${ok}/${results.length} 个爬虫可连通`, ok === results.length ? 'success' : 'warning');
    } catch (e) {
        if (gen !== mountGen) return;
        for (const id of crawlerMap.keys()) testResults.delete(id);   // 整体失败清除进行中态
        toast('批量测试失败：' + api.errText(e), 'error');
    }
    testingAll = false;
    if (ui) {
        ui.testAllBtn.disabled = false;
        ui.testAllBtn.textContent = '全部测试';
        renderAll();
    }
}

function nameOf(id) {
    return crawlerMap.get(id)?.name || id;
}

// ==================== Cookie 模态（login 型） ====================

async function openCookieModal(c) {
    if (!ui) return;
    const gen = mountGen;
    const body = el('div', { className: 'crw-cookie-body' },
        el('div', { className: 'crw-muted' }, '读取 Cookie…'));
    openModal({ title: `Cookie · ${c.name || c.id}`, body });

    let data;
    try {
        data = await api.crawlers.cookies(c.id);
    } catch (e) {
        if (!body.isConnected || gen !== mountGen) return;
        body.replaceChildren(el('p', { className: 'crw-err' }, '读取失败：' + api.errText(e)));
        return;
    }
    if (!body.isConnected || gen !== mountGen) return;   // 模态已被关/unmount

    const entries = Object.entries(data?.cookies || {});
    const ta = el('textarea', {
        className: 'crw-cookie-ta',
        rows: 8,
        spellcheck: 'false',
        placeholder: '每行一个，格式 name=value',
    });
    ta.value = entries.map(([k, v]) => `${k}=${v}`).join('\n');
    const saveBtn = el('button', { className: 'btn primary', onClick: () => saveCookies(c, ta, saveBtn) }, '保存');
    body.replaceChildren(
        el('p', { className: 'crw-cookie-hint' },
            '已保存的 Cookie 以 ****** 显示（安全起见不回显原值）；保存时这些行会被移除，需要保留请重新输入完整值。'),
        ta,
        el('div', { className: 'crw-cookie-actions' },
            el('button', { className: 'btn ghost', onClick: () => closeModal() }, '取消'),
            saveBtn));
    ta.focus();
}

async function saveCookies(c, ta, btn) {
    if (cookieBusy) return;
    // 逐行解析 name=value（取第一个 =，忽略空行与无 = 行）
    const cookies = {};
    for (const line of ta.value.split('\n')) {
        const t = line.trim();
        if (!t || !t.includes('=')) continue;
        const i = t.indexOf('=');
        const name = t.slice(0, i).trim();
        if (name) cookies[name] = t.slice(i + 1).trim();
    }
    cookieBusy = true;
    btn.disabled = true;
    btn.textContent = '保存中…';
    try {
        await api.crawlers.putCookies(c.id, cookies);
        if (!ui) { closeModal(); return; }
        toast(`已保存 ${c.name || c.id} 的 Cookie（${Object.keys(cookies).length} 项）`, 'success');
        closeModal();
        refreshCrawlers();   // 更新「已配置」徽章
    } catch (e) {
        toast('保存 Cookie 失败：' + api.errText(e), 'error');
        btn.disabled = false;
        btn.textContent = '保存';
    } finally {
        cookieBusy = false;
    }
}

/** 重拉爬虫列表（Cookie 保存后刷新徽章用；不动 selection 基线） */
async function refreshCrawlers() {
    if (!ui) return;
    const gen = mountGen;
    try {
        const list = await api.crawlers.list();
        if (!ui || gen !== mountGen) return;
        applyCrawlers(list?.crawlers || []);
        renderAll();
    } catch { /* 徽章刷新失败不打扰，下次进页自会拉取 */ }
}

// ==================== 脏状态离开确认 ====================

function confirmDiscard() {
    return new Promise(resolve => {
        const overlay = openModal({
            title: '有未保存的更改',
            body: el('p', {}, '爬虫选择尚未保存，离开将丢弃更改。'),
            // noHistory：此时 hash 已被导航改走，关闭时的 history.back() 会把
            // 否决后的 replaceState 回写搅乱（回到旧页 hash 触发二次路由）
            noHistory: true,
            actions: [
                { label: '留在此页', onClick: () => resolve(false) },
                { label: '丢弃并离开', className: 'primary', onClick: () => resolve(true) },
            ],
        });
        // ESC / 遮罩 / 返回键关闭视为「留下」（resolve 幂等，按钮回调先到先得）
        new MutationObserver((_records, obs) => {
            if (!overlay.isConnected) {
                obs.disconnect();
                resolve(false);
            }
        }).observe(document.getElementById('modal-root'), { childList: true });
    });
}
