// 设置页：常用配置表单（五组卡片）+ 高级 YAML 全文编辑
// 数据流：
//   - GET /config → 表单基线（脏比较）+ YAML 区初始文本（ui/yaml.js 序列化）
//   - 表单保存 = PUT /config 深合并（后端 schema 校验，400 detail 逐字段标红）；
//     scheduler 组有改动时追加 POST /scheduler/configure——PUT 只写文件并清配置缓存，
//     运行中的调度器单例要靠 configure 同步（该端点同时幂等回写文件）；
//     保存带了新令牌时先 setToken 再发后续请求，免 401 重输
//   - 未保存草稿保护：表单保存不冲掉 YAML 草稿、YAML 保存不冲掉表单编辑
//     （applyConfig 按 keep*Draft + 当前脏态跳过对应回填）；载入注释模板
//     在 YAML 脏时先弹确认
//   - YAML 保存 = 同一 PUT；****** 脱敏项由后端 _strip_placeholders 剔除，原密钥保持不变
//   - webui.token：GET 不脱敏该字段但表单不回显，输入留空 = payload 省略该键（不修改）
//   - translator.engine：仅切换时发送（{name} 或 null）；需密钥引擎的凭据请在 YAML 区
//     补全（切换缺凭据会被后端校验拦下并在引擎下拉处标红）
//   - pattern 实时预览：模拟 str.format 填充样例值，未知变量就地警示
//   - 脏状态离开拦截：导出 beforeLeave()（main.js 路由询问）+ beforeunload（刷新/关页）
// 渲染纪律：动态内容一律经 dom.js 的 el() 以文本子节点写入（等价 escapeHtml），
//   不拼 HTML 字符串；异步回包后写 UI 前查 ui 判活，unmount 全清理
import { api, setToken } from '../api.js';
import { el } from '../ui/dom.js';
import { openModal, closeModal } from '../ui/modal.js';
import { toast } from '../ui/toast.js';
import { yamlDump, yamlLoad } from '../ui/yaml.js';

// 翻译引擎固定清单（与 config.py 的 TranslateEngine 判别分支一致；''= 不翻译）
const ENGINES = [
    { id: '', label: '不翻译' },
    { id: 'google', label: 'Google' },
    { id: 'bing', label: 'Bing（需 api_key）' },
    { id: 'baidu', label: '百度（需 app_id / api_key）' },
    { id: 'claude', label: 'Claude（需 api_key）' },
    { id: 'openai', label: 'OpenAI（需 url / api_key / model）' },
];
const CRED_ENGINES = new Set(['bing', 'baidu', 'claude', 'openai']);
// ISO 8601 时长（与后端 pendulum Duration 对齐；P 后至少一个设计符，T 后至少一位数字）
const ISO_DURATION_RE = /^-?P(?!$)(\d+Y)?(\d+M)?(\d+W)?(\d+D)?(T(?=\d)(\d+H)?(\d+M)?(\d+(\.\d+)?S)?)?$/;

// 命名模板预览样例（键集与 datatype.get_info_dic 一致）
const SAMPLE = {
    num: 'ABC-001', title: '示例标题', rawtitle: '示例原名', actress: '示例演员',
    score: '8.0', censor: '有码', serial: '示例系列', director: '示例导演',
    producer: '示例制作', publisher: '示例发行', date: '2026-01-31',
    year: '2026', label: 'ABC', genre: '题材A,题材B',
};
const PATTERN_VARS = '可用变量：{num} {title} {actress} {date} {year} {label} {genre} {censor} {serial} {score} 等';

// ---- 页面可变状态（mount 重建 / unmount 清空；异步回调用 ui 判活） ----
let ui = null;              // 骨架元素引用集合（含 ui.f: path -> {wrap, ctrl, err}）
let mountGen = 0;           // mount 代数：unmount 后在途回包自弃
let baseline = null;        // 已保存基线（与 collect() 同构，脏比较用）
let tokenSet = false;       // 当前是否已设置访问令牌（仅展示，不参与脏比较）
let yamlBaseText = '';      // YAML 区基线文本
let loaded = false;         // 基线加载完成（完成前禁止保存/判脏）
let saveBusy = false;       // 表单保存防重入
let yamlBusy = false;       // YAML 保存防重入
let leavePending = null;    // 离开确认 Promise（并发导航共享同一次弹窗）
let unloadHandler = null;   // beforeunload 句柄
let browseSeq = 0;          // 目录浏览代数：快速连点目录时旧响应作废

export function mount(container) {
    mountGen++;
    baseline = null;
    tokenSet = false;
    yamlBaseText = '';
    loaded = false;
    saveBusy = false;
    yamlBusy = false;
    leavePending = null;
    browseSeq = 0;
    unloadHandler = e => {
        if (isDirty()) { e.preventDefault(); e.returnValue = ''; }
    };
    window.addEventListener('beforeunload', unloadHandler);
    container.replaceChildren(buildSkeleton());
    load();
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
    ui.f = {};   // 字段注册表：path -> {wrap, ctrl, err }

    ui.saveBtn = el('button', { className: 'btn primary', disabled: true, onClick: saveForm }, '保存设置');
    ui.resetBtn = el('button', { className: 'btn', disabled: true, onClick: resetForm }, '放弃更改');
    ui.dirtyBadge = el('span', { className: 'badge pending', hidden: true }, '有未保存更改');
    ui.loadState = el('div', { className: 'st-muted' }, '正在加载配置…');

    ui.groupsBox = el('div', { className: 'st-groups' },
        buildGroupDirectory(),
        buildGroupScheduler(),
        buildGroupRetention(),
        buildGroupNetwork(),
        buildGroupTranslator(),
        buildGroupWebUI());

    ui.yamlTa = el('textarea', {
        className: 'st-yaml-ta', spellcheck: 'false', wrap: 'off',
        disabled: true, placeholder: '配置加载中…', onInput: onYamlInput,
    });
    ui.yamlErr = el('div', { className: 'st-yaml-err', hidden: true });
    ui.yamlSaveBtn = el('button', { className: 'btn primary', disabled: true, onClick: saveYaml }, '保存 YAML');
    ui.yamlRestoreBtn = el('button', { className: 'btn', disabled: true, onClick: restoreYaml }, '恢复当前配置');
    ui.yamlTplBtn = el('button', { className: 'btn ghost', disabled: true, onClick: loadYamlTemplate }, '载入注释模板');

    return el('div', { className: 'st' },
        el('section', { className: 'card st-intro' },
            el('p', {}, '常用设置已按分组列出，修改后保存即写入配置文件并即时生效。'),
            ui.loadState,
            el('div', { className: 'st-actions' },
                ui.saveBtn,
                ui.resetBtn,
                ui.dirtyBadge)),
        ui.groupsBox,
        el('details', { className: 'card st-yaml' },
            el('summary', {}, '高级 · YAML 全文编辑'),
            el('p', { className: 'st-hint' },
                '上方表单已覆盖常用项，此处编辑完整配置 YAML、修改全量生效；',
                '显示为 ****** 的密钥保持原值。保存前会要求确认。'),
            ui.yamlErr,
            ui.yamlTa,
            el('div', { className: 'st-actions' },
                ui.yamlRestoreBtn,
                ui.yamlTplBtn,
                ui.yamlSaveBtn)));
}

// ---- 分组卡片 ----

function buildGroupDirectory() {
    return el('section', { className: 'card st-group' },
        el('h2', {}, '目录与命名'),
        fieldRow('scanner.input_directory', '输入目录',
            el('div', { className: 'st-control-row' },
                ctl('scanner.input_directory', el('input', {
                    type: 'text', className: 'st-input', placeholder: '/app/media',
                    autocomplete: 'off',
                })),
                el('button', { className: 'btn', onClick: openDirPicker }, '浏览…')),
            '待扫描视频所在目录；浏览仅限媒体根目录内，根外路径请直接填写'),
        fieldRow('summarizer.path.output_folder_pattern', '输出目录模板',
            ctl('summarizer.path.output_folder_pattern', el('input', {
                type: 'text', className: 'st-input', placeholder: 'output/{num}',
                autocomplete: 'off',
            })),
            el('div', { className: 'st-stack' },
                el('div', { className: 'st-hint' }, PATTERN_VARS),
                ui.previewDir = el('div', { className: 'st-preview' }))),
        fieldRow('summarizer.path.basename_pattern', '文件名模板',
            el('div', { className: 'st-stack' },
                ctl('summarizer.path.basename_pattern', el('input', {
                    type: 'text', className: 'st-input', placeholder: '{num}',
                    autocomplete: 'off',
                })),
                ui.previewBase = el('div', { className: 'st-preview' })),
            '文件重命名的基础名（不含扩展名）'),
        fieldRow('summarizer.path.hard_link', '使用硬链接',
            checkRow('summarizer.path.hard_link'),
            '整理文件时以硬链接代替移动，原文件保留在原位'),
        fieldRow('summarizer.path.transfer_subtitles', '一并转移外挂字幕',
            checkRow('summarizer.path.transfer_subtitles'),
            '整理影片时，把与视频同名的字幕文件（.srt / .ass 等）一并带到输出目录并改成新文件名'));
}

function buildGroupScheduler() {
    return el('section', { className: 'card st-group' },
        el('h2', {}, '定时扫描'),
        fieldRow('scheduler.enabled', '启用定时扫描', checkRow('scheduler.enabled'),
            '按固定间隔自动扫描输入目录并刮削新影片'),
        fieldRow('scheduler.interval_minutes', '扫描间隔（分钟）',
            ctl('scheduler.interval_minutes', el('input', {
                type: 'number', className: 'st-input', min: 1, step: 1,
            })),
            '整数分钟；调度器实际按 1–1440 分钟区间执行，超出会有提示但不阻止保存'),
        fieldRow('scheduler.retry_failed', '重试失败项', checkRow('scheduler.retry_failed'),
            '每轮扫描时顺带重试上次失败的影片'));
}

function buildGroupRetention() {
    return el('section', { className: 'card st-group' },
        el('h2', {}, '定期清理'),
        ui.retPreview = el('div', { className: 'st-hint' }, ''),
        fieldRow('retention.enabled', '启用定期清理', checkRow('retention.enabled'),
            '到期未收藏的记录将自动删除源文件与整理后数据；收藏（影片库星标）的内容永久豁免'),
        fieldRow('retention.retain_days', '保留天数',
            ctl('retention.retain_days', el('input', {
                type: 'number', className: 'st-input', min: 1, step: 1,
            })),
            '未收藏内容自刮削成功起保留的天数（不小于 1）；删除动作记入删除台账可追溯'));
}

function buildGroupNetwork() {
    return el('section', { className: 'card st-group' },
        el('h2', {}, '网络'),
        fieldRow('network.proxy_server', '代理服务器',
            ctl('network.proxy_server', el('input', {
                type: 'text', className: 'st-input', placeholder: 'http://127.0.0.1:7890',
                autocomplete: 'off',
            })),
            '需含协议（http:// 或 socks5:// 等）；留空 = 不使用代理'),
        fieldRow('network.timeout', '请求超时',
            ctl('network.timeout', el('input', {
                type: 'text', className: 'st-input', placeholder: 'PT30S',
                autocomplete: 'off',
            })),
            'ISO 8601 时长格式：PT30S、PT1M30S、PT1H（30s 这类写法无效）'),
        fieldRow('network.retry', '失败重试次数',
            ctl('network.retry', el('input', {
                type: 'number', className: 'st-input', min: 0, step: 1,
            })),
            '不小于 0 的整数'));
}

function buildGroupTranslator() {
    const sel = el('select', { className: 'st-input' },
        ENGINES.map(e => el('option', { value: e.id }, e.label)));
    ui.credHint = el('div', { className: 'st-warn', hidden: true },
        '该引擎需要 API 密钥等凭据：请先在下方「YAML 高级编辑」中补全，再切换到此引擎，否则保存会被校验拒绝');
    return el('section', { className: 'card st-group' },
        el('h2', {}, '翻译'),
        fieldRow('translator.engine', '翻译引擎',
            el('div', { className: 'st-stack' },
                ctl('translator.engine', sel),
                ui.credHint),
            '将标题等字段翻译为目标语言；引擎凭据（api_key 等）在 YAML 高级编辑中配置'),
        fieldRow('translator.fields', '翻译字段',
            el('div', { className: 'st-checks' },
                checkRow('translator.fields.title', '标题'),
                checkRow('translator.fields.plot', '简介'))));
}

function buildGroupWebUI() {
    ui.tokenBadge = el('span', { className: 'badge skip' }, '未设置');
    return el('section', { className: 'card st-group' },
        el('h2', {}, 'WebUI'),
        fieldRow('webui.token', '访问令牌',
            el('div', { className: 'st-stack' },
                el('div', { className: 'st-control-row' },
                    ctl('webui.token', el('input', {
                        type: 'password', className: 'st-input',
                        placeholder: '留空 = 不修改', autocomplete: 'new-password',
                    })),
                    ui.tokenBadge)),
            '出于安全不回显已保存的令牌：留空保存即保持现状；填写后保存会立即启用鉴权，'
            + '后续请求需携带该令牌；清除令牌请在 YAML 区将 token 设为 null'));
}

// ---- 字段构件 ----

/** 登记字段包装行：label + 控件 + 提示 + 警告/错误位（data-path 供后端校验错误定位） */
function fieldRow(path, label, control, hint) {
    const warn = el('div', { className: 'st-warn', hidden: true });
    const err = el('div', { className: 'st-err', hidden: true });
    const wrap = el('div', { className: 'st-field', dataset: { path } },
        el('label', { className: 'st-label' }, label),
        control,
        typeof hint === 'string' ? el('div', { className: 'st-hint' }, hint) : hint || null,
        warn,
        err);
    // ctl()/checkRow() 先注册了 ctrl，这里补 wrap/warn/err（合并而非覆盖）
    ui.f[path] = { ...(ui.f[path] || {}), wrap, warn, err };
    wrap.classList.add('st-off');   // 加载完成前禁用态
    return wrap;
}

/** 文本/数字/下拉类控件：输入即清错并刷新脏状态，失焦时做格式校验 */
function ctl(path, input) {
    ui.f[path] = ui.f[path] || {};
    input.disabled = true;
    input.addEventListener('input', () => {
        clearError(path);
        // 超界间隔的黄色警示随输入实时出现；红错仍等 change/保存（避免打字中途闪红）
        if (path === 'scheduler.interval_minutes') setFieldWarn(path, fieldWarn(path));
        onFieldInput(path);
        updateState();
    });
    input.addEventListener('change', () => { clearError(path); validateField(path); onFieldInput(path); updateState(); });
    // fieldRow 稍后回填 err/wrap；先记控件
    const prev = ui.f[path];
    ui.f[path] = { ...prev, ctrl: input };
    return input;
}

/** 复选框行：label 文本可点 */
function checkRow(path, text) {
    const input = el('input', { type: 'checkbox' });
    input.disabled = true;
    input.addEventListener('change', () => { clearError(path); updateState(); });
    ui.f[path] = { ctrl: input };
    return el('label', { className: 'st-check' }, input, text || '');
}

function onFieldInput(path) {
    if (path === 'summarizer.path.basename_pattern'
        || path === 'summarizer.path.output_folder_pattern') {
        renderPreviews();
    }
}

// ==================== 数据加载 ====================

async function load() {
    if (!ui) return;
    const gen = mountGen;
    let data;
    try {
        data = await api.config.get();
    } catch (e) {
        if (!ui || gen !== mountGen) return;
        ui.loadState.className = 'st-err-text';
        ui.loadState.replaceChildren(
            '配置加载失败：' + api.errText(e) + '，',
            el('button', { className: 'btn st-retry', onClick: load }, '重试'));
        return;
    }
    if (!ui || gen !== mountGen) return;
    applyConfig(data?.config || {});
    refreshRetentionPolicyHint();
}

/** 定期清理区块的到期预览提示行（失败静默置空，不阻断表单） */
async function refreshRetentionPolicyHint() {
    if (!ui?.retPreview) return;
    try {
        const d = await api.scheduler.retentionPreview();
        if (!ui?.retPreview?.isConnected) return;
        const expired = (d?.items || []).filter(i => i.remaining_days <= 0);
        if (!expired.length) {
            ui.retPreview.replaceChildren('当前没有已到期待清理的记录');
            return;
        }
        const freed = expired.reduce((s, i) => s + (i.size_bytes || 0), 0);
        ui.retPreview.replaceChildren(
            `已到期 ${expired.length} 条，启用后下一轮将释放约 ${fmtHintBytes(freed)}`);
    } catch {
        ui.retPreview?.replaceChildren('');
    }
}

/**
 * 以服务端配置重建基线并回填表单与 YAML 区（加载与保存后共用）。
 * 未保存草稿保护（评审 I1）：opts.keepYamlDraft / keepFormDraft 为真且对应区
 * 当前为脏时跳过回填——表单保存不冲掉 YAML 草稿，YAML 保存不冲掉表单编辑，
 * 脏标记与徽章继续反映"仍待保存"的状态
 */
function applyConfig(cfg, opts = {}) {
    const keepYaml = !!opts.keepYamlDraft && yamlDirty();
    const keepForm = !!opts.keepFormDraft && formDirty();
    baseline = {
        input_directory: str(cfg.scanner?.input_directory),
        output_folder_pattern: str(cfg.summarizer?.path?.output_folder_pattern),
        basename_pattern: str(cfg.summarizer?.path?.basename_pattern),
        hard_link: !!cfg.summarizer?.path?.hard_link,
        transfer_subtitles: cfg.summarizer?.path?.transfer_subtitles !== false,
        sched_enabled: !!cfg.scheduler?.enabled,
        sched_interval: Number.isFinite(Number(cfg.scheduler?.interval_minutes))
            ? Number(cfg.scheduler.interval_minutes) : 30,
        sched_retry: !!cfg.scheduler?.retry_failed,
        ret_enabled: !!cfg.retention?.enabled,
        ret_days: Number.isFinite(Number(cfg.retention?.retain_days))
            ? Number(cfg.retention.retain_days) : 7,
        proxy: str(cfg.network?.proxy_server),
        timeout: str(cfg.network?.timeout),
        retry: Number.isFinite(Number(cfg.network?.retry)) ? Number(cfg.network.retry) : 0,
        engine: cfg.translator?.engine?.name ?? null,
        f_title: !!cfg.translator?.fields?.title,
        f_plot: !!cfg.translator?.fields?.plot,
        token_entered: false,   // 令牌不回显：基线恒为“未输入”
    };
    tokenSet = cfg.webui?.token != null;
    updateTokenBadge();
    if (!keepForm) fillForm();
    yamlBaseText = yamlDump(cfg);
    if (!keepYaml) ui.yamlTa.value = yamlBaseText;
    loaded = true;
    // 解除禁用（translator.fields 之类的纯分组包装行没有自己的控件）
    for (const f of Object.values(ui.f)) {
        if (f.ctrl) f.ctrl.disabled = false;
        f.wrap?.classList.remove('st-off');
    }
    ui.yamlTa.disabled = false;
    ui.yamlRestoreBtn.disabled = false;
    ui.yamlTplBtn.disabled = false;
    ui.loadState.replaceChildren('配置已加载（以服务端当前值为准）');
    ui.loadState.className = 'st-muted';
    clearAllErrors();
    hideYamlError();
    // 基线值本身可能带超界取值（如 YAML 手写了 2000 分钟）：载入即亮黄条（不阻断）
    for (const p of Object.keys(ui.f)) validateField(p);
    renderPreviews();
    updateState();
}

function fillForm() {
    const v = (p, val) => { ui.f[p].ctrl.value = val; };
    v('scanner.input_directory', baseline.input_directory);
    v('summarizer.path.output_folder_pattern', baseline.output_folder_pattern);
    v('summarizer.path.basename_pattern', baseline.basename_pattern);
    ui.f['summarizer.path.hard_link'].ctrl.checked = baseline.hard_link;
    ui.f['summarizer.path.transfer_subtitles'].ctrl.checked = baseline.transfer_subtitles;
    ui.f['scheduler.enabled'].ctrl.checked = baseline.sched_enabled;
    v('scheduler.interval_minutes', String(baseline.sched_interval));
    ui.f['scheduler.retry_failed'].ctrl.checked = baseline.sched_retry;
    ui.f['retention.enabled'].ctrl.checked = baseline.ret_enabled;
    v('retention.retain_days', String(baseline.ret_days));
    v('network.proxy_server', baseline.proxy);
    v('network.timeout', baseline.timeout);
    v('network.retry', String(baseline.retry));
    fillEngine(baseline.engine);
    ui.f['translator.fields.title'].ctrl.checked = baseline.f_title;
    ui.f['translator.fields.plot'].ctrl.checked = baseline.f_plot;
    v('webui.token', '');
}

/** 令牌状态徽章（独立于 fillForm：表单草稿被保留时也要反映服务端实况） */
function updateTokenBadge() {
    if (!ui?.tokenBadge) return;
    ui.tokenBadge.textContent = tokenSet ? '已设置' : '未设置';
    ui.tokenBadge.className = `badge ${tokenSet ? 'ok' : 'skip'}`;
}

/** 引擎下拉：当前配置的引擎不在固定清单时补一个临时选项，避免显示错位 */
function fillEngine(name) {
    const sel = ui.f['translator.engine'].ctrl;
    const known = new Set(ENGINES.map(e => e.id));
    [...sel.options].forEach(o => { if (o.dataset.dynamic) o.remove(); });
    if (name && !known.has(name)) {
        sel.append(el('option', { value: name, dataset: { dynamic: 'true' } }, `${name}（当前配置）`));
    }
    sel.value = name || '';
}

// ==================== 预览 / 校验 / 脏状态 ====================

function renderPreviews() {
    if (!ui || !loaded) return;
    renderPatternPreview(ui.f['summarizer.path.basename_pattern'].ctrl.value, ui.previewBase);
    renderPatternPreview(ui.f['summarizer.path.output_folder_pattern'].ctrl.value, ui.previewDir);
}

/** 模拟 str.format 填充样例值；未知变量与大括号不配平就地警示（真跑会 KeyError/ValueError） */
function renderPatternPreview(pattern, box) {
    const r = formatTemplate(pattern);
    // 注意：replaceChildren 的 null 实参会按 WebIDL 转成 "null" 文本节点，先过滤
    const kids = [
        el('span', { className: 'st-preview-label' }, '示例：'),
        el('code', {}, r.text || '（空）'),
    ];
    if (r.unknown.length) {
        kids.push(el('span', { className: 'st-preview-warn' }, `　未知变量：${r.unknown.join(' ')}`));
    }
    if (r.bad) {
        kids.push(el('span', { className: 'st-preview-warn' }, '　大括号不配对，实际整理文件时会报错'));
    }
    box.replaceChildren(...kids);
}

function formatTemplate(tpl) {
    let out = '';
    const unknown = [];
    let bad = false;
    let i = 0;
    while (i < tpl.length) {
        const c = tpl[i];
        if (c === '{') {
            if (tpl[i + 1] === '{') { out += '{'; i += 2; continue; }
            const j = tpl.indexOf('}', i + 1);
            if (j === -1) { out += tpl.slice(i); bad = true; break; }
            const name = tpl.slice(i + 1, j);
            if (/^[A-Za-z_]\w*$/.test(name)) {
                if (name in SAMPLE) out += SAMPLE[name];
                else unknown.push(`{${name}}`);
            } else {
                out += `{${name}}`;
                bad = true;
            }
            i = j + 1;
        } else if (c === '}' && tpl[i + 1] === '}') {
            out += '}';
            i += 2;
        } else {
            if (c === '}') bad = true;
            out += c;
            i += 1;
        }
    }
    return { text: out, unknown, bad };
}

/** 单字段格式校验：错误（红，阻断保存）与警告（黄，不阻断）分别落位；返回是否有阻断错误 */
function validateField(path) {
    if (!ui || !loaded) return true;
    const err = fieldError(path);
    const warn = fieldWarn(path);
    if (err) setFieldError(path, err);
    else setFieldWarn(path, warn);
    return !err;
}

function fieldError(path) {
    const f = ui.f[path];
    if (!f?.ctrl) return null;
    const v = f.ctrl.value;
    switch (path) {
        case 'network.timeout':
            return ISO_DURATION_RE.test(v) ? null : '须为 ISO 8601 时长：PT30S、PT1M30S、PT1H（30s 这类写法无效）';
        case 'scheduler.interval_minutes': {
            // 只拦“不是整数”（Number('') === 0 须排除）；超界降级为警告
            //（后端 schema 无上限，调度器运行时按 1–1440 夹取）
            return v.trim() !== '' && Number.isInteger(Number(v)) ? null : '须为整数（分钟）';
        }
        case 'network.retry': {
            const n = Number(v);
            return v.trim() !== '' && Number.isInteger(n) && n >= 0 ? null : '须为不小于 0 的整数';
        }
        case 'retention.retain_days': {
            const n = Number(v);
            return v.trim() !== '' && Number.isInteger(n) && n >= 1 ? null : '须为不小于 1 的整数';
        }
        default:
            return null;
    }
}

/** 非阻断警告（后端 schema 放行、但与运行时行为有出入的取值） */
function fieldWarn(path) {
    if (path !== 'scheduler.interval_minutes') return null;
    const f = ui.f[path];
    const n = Number(f?.ctrl?.value);
    if (!Number.isInteger(n) || (n >= 1 && n <= 1440)) return null;
    return `间隔超出调度器实际执行区间（1–1440 分钟）：配置仍会保存，运行中的调度器按边界值执行`;
}

/** 收集表单当前值（与 baseline 同构） */
function collect() {
    if (!ui || !loaded) return null;
    const val = p => ui.f[p].ctrl.value;
    return {
        input_directory: val('scanner.input_directory'),
        output_folder_pattern: val('summarizer.path.output_folder_pattern'),
        basename_pattern: val('summarizer.path.basename_pattern'),
        hard_link: ui.f['summarizer.path.hard_link'].ctrl.checked,
        transfer_subtitles: ui.f['summarizer.path.transfer_subtitles'].ctrl.checked,
        sched_enabled: ui.f['scheduler.enabled'].ctrl.checked,
        sched_interval: Number(val('scheduler.interval_minutes')),
        sched_retry: ui.f['scheduler.retry_failed'].ctrl.checked,
        ret_enabled: ui.f['retention.enabled'].ctrl.checked,
        ret_days: Number(val('retention.retain_days')),
        proxy: val('network.proxy_server'),
        timeout: val('network.timeout'),
        retry: Number(val('network.retry')),
        engine: val('translator.engine') || null,
        f_title: ui.f['translator.fields.title'].ctrl.checked,
        f_plot: ui.f['translator.fields.plot'].ctrl.checked,
        token_entered: val('webui.token') !== '',
    };
}

function formDirty() {
    const cur = collect();
    return !!cur && !!baseline && JSON.stringify(cur) !== JSON.stringify(baseline);
}

function yamlDirty() {
    return loaded && ui?.yamlTa.value !== yamlBaseText;
}

function isDirty() {
    return formDirty() || yamlDirty();
}

function updateState() {
    if (!ui) return;
    const dirty = isDirty();
    ui.dirtyBadge.hidden = !dirty;
    ui.saveBtn.disabled = !formDirty() || saveBusy;
    ui.resetBtn.disabled = !formDirty() || saveBusy;
    ui.yamlSaveBtn.disabled = !yamlDirty() || yamlBusy;
    ui.yamlRestoreBtn.disabled = !yamlDirty() || yamlBusy;
    ui.credHint.hidden = !CRED_ENGINES.has(ui.f['translator.engine'].ctrl?.value || '');
}

// ==================== 错误标红（后端校验 detail → 字段） ====================

function clearError(path) {
    const f = ui?.f?.[path];
    if (!f) return;
    f.wrap?.classList.remove('error');
    if (f.err) { f.err.hidden = true; f.err.textContent = ''; }
    if (f.warn) { f.warn.hidden = true; f.warn.textContent = ''; }
}

function clearAllErrors() {
    for (const p of Object.keys(ui?.f || {})) clearError(p);
}

function setFieldError(path, msg) {
    const f = ui?.f?.[path];
    if (!f) return;
    f.wrap?.classList.add('error');
    if (f.err) { f.err.textContent = msg; f.err.hidden = false; }
    if (f.warn) { f.warn.hidden = true; f.warn.textContent = ''; }
}

/** 警告与错误互斥落位：msg 为空时清警告并确保无错误态 */
function setFieldWarn(path, msg) {
    const f = ui?.f?.[path];
    if (!f) return;
    f.wrap?.classList.remove('error');
    if (f.err) { f.err.hidden = true; f.err.textContent = ''; }
    if (f.warn) { f.warn.textContent = msg || ''; f.warn.hidden = !msg; }
}

/**
 * 解析后端 400 detail 中的 pydantic 校验错误块（形如
 * “N validation errors for Cfg\n<loc>\n  <msg>”），映射到表单字段标红；
 * 无法映射的错误项仍由 toast 全文兜底
 */
function showFieldErrors(detail) {
    if (!ui || typeof detail !== 'string' || !detail.includes('validation error')) return;
    const lines = detail.split('\n');
    let loc = null;
    const msgs = new Map();   // path -> 文本（多错累加）
    const flush = () => {
        if (!loc) return;
        const path = matchFieldPath(loc);
        if (path) msgs.set(path, (msgs.get(path) ? msgs.get(path) + '\n' : '') + `${loc}：${locMsgs.join('；')}`);
        loc = null;
        locMsgs = [];
    };
    let locMsgs = [];
    for (let i = 1; i < lines.length; i++) {
        const line = lines[i];
        if (/^\S/.test(line) && /^[\w][\w.-]*$/.test(line)) {
            flush();
            loc = line;
        } else if (loc && line.startsWith('  ')) {
            const t = line.trim();
            if (t && !t.startsWith('For further information')) locMsgs.push(t);
        }
    }
    flush();
    for (const [path, text] of msgs) setFieldError(path, text);
}

/** loc（如 translator.engine.baidu.app_id）匹配到最长前缀的表单字段 */
function matchFieldPath(loc) {
    let best = null;
    for (const p of Object.keys(ui?.f || {})) {
        if (loc === p || loc.startsWith(p + '.')) {
            if (!best || p.length > best.length) best = p;
        }
    }
    return best;
}

// ==================== 表单保存 ====================

async function saveForm() {
    if (!ui || saveBusy || !loaded) return;
    clearAllErrors();
    // 逐字段前端校验（ISO 时长 / 数字范围），第一个不过的字段聚焦
    let firstBad = null;
    for (const p of Object.keys(ui.f)) {
        if (!validateField(p) && !firstBad) firstBad = p;
    }
    if (firstBad) {
        toast('请先修正标红字段的格式', 'error');
        ui.f[firstBad].ctrl?.focus();
        return;
    }
    const cur = collect();
    if (!cur || JSON.stringify(cur) === JSON.stringify(baseline)) return;
    const schedChanged = cur.sched_enabled !== baseline.sched_enabled
        || cur.sched_interval !== baseline.sched_interval
        || cur.sched_retry !== baseline.sched_retry;
    const retChanged = cur.ret_enabled !== baseline.ret_enabled
        || cur.ret_days !== baseline.ret_days;

    const payload = {
        scanner: { input_directory: cur.input_directory || null },
        summarizer: { path: {
            output_folder_pattern: cur.output_folder_pattern,
            basename_pattern: cur.basename_pattern,
            hard_link: cur.hard_link,
            transfer_subtitles: cur.transfer_subtitles,
        } },
        scheduler: {
            enabled: cur.sched_enabled,
            interval_minutes: cur.sched_interval,
            retry_failed: cur.sched_retry,
        },
        retention: {
            enabled: cur.ret_enabled,
            retain_days: cur.ret_days,
        },
        network: {
            proxy_server: cur.proxy || null,
            timeout: cur.timeout,
            retry: cur.retry,
        },
        translator: { fields: { title: cur.f_title, plot: cur.f_plot } },
    };
    if (cur.engine !== baseline.engine) {
        payload.translator.engine = cur.engine === null ? null : { name: cur.engine };
    }
    if (cur.token_entered) payload.webui = { token: ui.f['webui.token'].ctrl.value };

    saveBusy = true;
    ui.saveBtn.disabled = true;
    ui.saveBtn.textContent = '保存中…';
    try {
        await api.config.put(payload);
        if (!ui) return;
        // 刚设置的令牌立即生效：先写入本地令牌，后续 configure/重拉请求免 401 重输
        if (cur.token_entered) setToken(ui.f['webui.token'].ctrl.value);
        if (schedChanged) {
            // PUT 只落盘+清缓存，运行中的调度器单例需 configure 同步（幂等回写同值）
            try {
                await api.scheduler.configure({
                    enabled: cur.sched_enabled,
                    interval_minutes: cur.sched_interval,
                    retry_failed: cur.sched_retry,
                });
            } catch (e) {
                toast('配置已保存，但同步定时调度器失败：' + api.errText(e), 'warning');
            }
        }
        if (retChanged) {
            // 清理线程即时起停（该端点同时幂等回写文件）
            try {
                await api.scheduler.retentionConfigure({
                    enabled: cur.ret_enabled,
                    retain_days: cur.ret_days,
                });
            } catch (e) {
                toast('配置已保存，但同步定期清理失败：' + api.errText(e), 'warning');
            }
        }
        if (!ui) return;
        const ok = await reloadBaseline({ keepYamlDraft: true });   // 不冲掉 YAML 草稿
        if (ok) toast('设置已保存并生效', 'success');
        else toast('设置已保存，但刷新显示失败，请刷新页面确认', 'warning');
    } catch (e) {
        if (!ui) return;
        showFieldErrors(api.errText(e));
        toast('保存失败：' + api.errText(e), 'error');
    } finally {
        saveBusy = false;
        if (ui) {
            ui.saveBtn.textContent = '保存设置';
            updateState();
        }
    }
}

/** 重拉配置并以服务端结果重建基线（保存成功后调用）；opts 透传 applyConfig 草稿保护 */
async function reloadBaseline(opts = {}) {
    const gen = mountGen;
    try {
        const data = await api.config.get();
        if (!ui || gen !== mountGen) return true;   // 页面已切走：保存本身已成功
        applyConfig(data?.config || {}, opts);
        return true;
    } catch {
        return false;
    }
}

function resetForm() {
    if (!ui || !baseline) return;
    fillForm();
    clearAllErrors();
    renderPreviews();
    updateState();
}

// ==================== YAML 高级编辑 ====================

function onYamlInput() {
    hideYamlError();
    updateState();
}

function hideYamlError() {
    if (!ui) return;
    ui.yamlErr.hidden = true;
    ui.yamlErr.textContent = '';
}

function showYamlError(text) {
    if (!ui) return;
    ui.yamlErr.textContent = text;
    ui.yamlErr.hidden = false;
}

function restoreYaml() {
    if (!ui || !loaded) return;
    ui.yamlTa.value = yamlBaseText;
    hideYamlError();
    updateState();
}

async function loadYamlTemplate() {
    if (!ui || !loaded) return;
    // 脏草稿先确认再替换（评审 I1：与 YAML 覆盖确认对齐）
    if (yamlDirty() && !(await confirmDiscardYamlDraft())) return;
    const gen = mountGen;
    try {
        const data = await api.config.template();
        if (!ui || gen !== mountGen) return;
        ui.yamlTa.value = String(data?.template || '').trim() + '\n';
        hideYamlError();
        updateState();
        toast('已载入注释模板：保存前请按当前环境修改各项取值', 'info');
    } catch (e) {
        toast('模板载入失败：' + api.errText(e), 'error');
    }
}

async function saveYaml() {
    if (!ui || yamlBusy || !loaded) return;
    const text = ui.yamlTa.value;
    if (text === yamlBaseText) return;
    hideYamlError();
    let obj;
    try {
        obj = yamlLoad(text);
    } catch (e) {
        showYamlError('YAML 解析失败：' + (e?.message || e));
        return;
    }
    if (!obj || typeof obj !== 'object' || Array.isArray(obj)) {
        showYamlError('顶层必须是非空映射（“键: 值”结构）');
        return;
    }
    if (!(await confirmYamlOverwrite())) return;
    yamlBusy = true;
    ui.yamlSaveBtn.disabled = true;
    ui.yamlSaveBtn.textContent = '保存中…';
    try {
        await api.config.put(obj);
        if (!ui) return;
        const ok = await reloadBaseline({ keepFormDraft: true });   // 不冲掉表单未保存编辑
        if (ok) toast('YAML 配置已保存并生效', 'success');
        else toast('配置已保存，但刷新显示失败，请刷新页面确认', 'warning');
    } catch (e) {
        if (!ui) return;
        showYamlError('保存失败：' + api.errText(e));
        toast('YAML 保存失败：' + api.errText(e), 'error');
    } finally {
        yamlBusy = false;
        if (ui) {
            ui.yamlSaveBtn.textContent = '保存 YAML';
            updateState();
        }
    }
}

/** 通用确认模态（ESC/遮罩/返回键关闭 = 取消；resolve 幂等，按钮回调先到先得） */
function confirmModal({ title, body, okLabel, okClass = 'danger' }) {
    return new Promise(resolve => {
        const overlay = openModal({
            title,
            body,
            actions: [
                { label: '取消', onClick: () => resolve(false) },
                { label: okLabel, className: okClass, onClick: () => resolve(true) },
            ],
        });
        new MutationObserver((_records, obs) => {
            if (!overlay.isConnected) {
                obs.disconnect();
                resolve(false);
            }
        }).observe(document.getElementById('modal-root'), { childList: true });
    });
}

/** YAML 全量覆盖确认 */
function confirmYamlOverwrite() {
    return confirmModal({
        title: '确认覆盖配置',
        body: el('div', { className: 'st-stack' },
            el('p', {}, '即将以编辑器中的 YAML 保存配置：'),
            el('ul', { className: 'st-confirm-list' },
                el('li', {}, '编辑器内出现的每一项都会写入配置文件（未列出的项保持原值）'),
                el('li', {}, '配置文件将被整体重写，原有注释与排版会丢失'),
                el('li', {}, '显示为 ****** 的密钥项保持原值不变'),
                el('li', {}, '保存后立即生效，语法或取值错误会被服务端校验拒绝'))),
        okLabel: '确认覆盖',
    });
}

/** 载入注释模板前：替换未保存 YAML 草稿的确认 */
function confirmDiscardYamlDraft() {
    return confirmModal({
        title: '替换未保存的草稿？',
        body: el('p', {}, 'YAML 编辑区有未保存的草稿，载入注释模板将丢弃草稿内容。'),
        okLabel: '丢弃草稿并载入',
    });
}

// ==================== 输入目录浏览（/files/browse，限媒体根内） ====================

function openDirPicker() {
    if (!ui) return;
    const body = el('div', {});
    openModal({ title: '选择输入目录', body });
    renderDirBrowse(body, null);
}

async function renderDirBrowse(body, path) {
    const seq = ++browseSeq;
    body.replaceChildren(el('div', { className: 'st-muted' }, '加载目录…'));
    let data;
    try {
        data = await api.files.browse(path);
    } catch (e) {
        if (seq !== browseSeq || !body.isConnected) return;
        body.replaceChildren(
            el('p', { className: 'st-err-text' }, '目录读取失败：' + api.errText(e)),
            el('p', { className: 'st-hint' }, '浏览仅限媒体根目录内；目标目录在媒体根之外时请关闭后直接手动填写路径'),
            el('div', { className: 'st-actions' },
                el('button', { className: 'btn ghost', onClick: () => closeModal() }, '关闭')));
        return;
    }
    if (seq !== browseSeq || !body.isConnected) return;
    const current = data?.current_path || '';
    const rows = [];
    if (data?.parent_path) {
        rows.push(el('button', { className: 'dir-row parent', onClick: () => renderDirBrowse(body, data.parent_path) },
            el('span', { className: 'dir-icon' }, '↩'),
            el('span', { className: 'dir-name' }, '返回上级')));
    }
    for (const d of data?.directories || []) {
        rows.push(el('button', { className: 'dir-row', onClick: () => renderDirBrowse(body, d.path) },
            el('span', { className: 'dir-icon' }, '▸'),
            el('span', { className: 'dir-name' }, d.name || d.path),
            el('span', { className: 'dir-open' }, '进入 ›')));
    }
    body.replaceChildren(
        el('div', { className: 'scan-path' },
            el('span', { className: 'st-muted' }, '当前目录：'),
            el('code', {}, current || '/')),
        rows.length
            ? el('div', { className: 'scan-dir-list' }, rows)
            : el('div', { className: 'st-muted' }, '（无子目录）'),
        el('div', { className: 'st-actions' },
            el('button', { className: 'btn ghost', onClick: () => closeModal() }, '取消'),
            el('button', { className: 'btn primary', onClick: () => pickDir(current) }, '选定此目录')));
}

function pickDir(path) {
    if (!ui || !path) return;
    ui.f['scanner.input_directory'].ctrl.value = path;
    clearError('scanner.input_directory');
    updateState();
    closeModal();
}

// ==================== 脏状态离开确认 ====================

function confirmDiscard() {
    return new Promise(resolve => {
        const overlay = openModal({
            title: '有未保存的更改',
            body: el('p', {}, '设置尚未保存，离开将丢弃更改。'),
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

function str(v) {
    return v == null ? '' : String(v);
}

/** 字节数 → 可读大小（与影片库页 fmtBytes 同口径） */
function fmtHintBytes(n) {
    const v = Number(n) || 0;
    if (v < 1024 * 1024) return `${(v / 1024).toFixed(0)} KB`;
    if (v < 1024 ** 3) return `${(v / 1024 ** 2).toFixed(1)} MB`;
    return `${(v / 1024 ** 3).toFixed(2)} GB`;
}
