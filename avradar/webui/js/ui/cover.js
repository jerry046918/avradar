// 记录封面加载共享模块（仪表盘"最近刮削" / 影片库记录列表共用）
// 探测顺序：配置 cover.basename_pattern（默认 {num}）渲染（{num} → 番号）出的
//   文件名依次尝试 .jpg → .png → .webp（404 才降级换扩展名），全 miss 返回 null
//   （调用方渲染番号占位块）。网络/权限等其他错误直接 null，不做无谓探测。
// blob 生命周期按"渲染代数"键控：
//   - nextGen()：新一轮渲染开始时调用——revoke 上一代全部 blob 并作废在途请求
//   - 翻代后才回包的成功请求由模块自行 revoke、不进注册表，兜死
//     "渲染 N 的请求在 N+1 revoke 之后回包"的泄漏窗口
import { api, ApiError } from '../api.js';

const EXT_CHAIN = ['jpg', 'png', 'webp'];
const DEFAULT_PATTERN = '{num}';

let currentGen = 0;
const liveBlobs = new Set();

/** 翻代：作废在途封面请求、revoke 现存 blob，返回新代数 */
export function nextGen() {
    currentGen += 1;
    for (const url of liveBlobs) URL.revokeObjectURL(url);
    liveBlobs.clear();
    return currentGen;
}

/** 页面卸载时的全量回收（语义别名，等价翻代） */
export function revokeAll() {
    nextGen();
}

let patternPromise = null;

/**
 * 读取封面文件名模板 cover.basename_pattern（默认 {num}）。
 * 进程内只请求一次——配置变更需刷新页面后生效；读取失败静默回退默认值。
 * 已知限制：模板仅替换 {num}，含其他变量（{title} 等）的模板渲染不出真实
 * 文件名，探测必然 miss → 走番号占位块
 */
export function coverPattern() {
    patternPromise ??= api.config.get()
        .then(d => d?.config?.summarizer?.cover?.basename_pattern || DEFAULT_PATTERN)
        .catch(() => DEFAULT_PATTERN);
    return patternPromise;
}

/**
 * 加载单条记录的封面
 * @param {{output_dir?:string, dvdid?:string, basename?:string, pattern?:string}} rec 记录信息
 * @param {number} gen 发起渲染时的代数（nextGen() 返回值）
 * @returns {Promise<string|null>} 成功返回已登记的 blob URL（调用方勿自行
 *   revoke，翻代/卸载时由本模块统一回收）；无封面或已翻代 → null
 */
export async function loadCover(rec, gen) {
    const { output_dir, dvdid } = rec || {};
    const pattern = rec?.pattern || DEFAULT_PATTERN;
    if (!output_dir || !dvdid) return null;
    // 整理时实际生成的basename（含-UC等属性后缀）优先；旧记录无此字段时
    // 回退到模板渲染（仅替换{num}的模板可命中）
    const stem = rec?.basename || String(pattern).replaceAll('{num}', dvdid);
    for (const ext of EXT_CHAIN) {
        let url;
        try {
            url = await api.files.image(`${output_dir}/${stem}.${ext}`);
        } catch (e) {
            if (e instanceof ApiError && e.status === 404) continue;   // 换扩展名再试
            return null;   // 网络层/鉴权等：直接占位
        }
        if (gen !== currentGen) {   // 迟到回包：即刻回收，不进注册表
            URL.revokeObjectURL(url);
            return null;
        }
        liveBlobs.add(url);
        return url;
    }
    return null;
}
