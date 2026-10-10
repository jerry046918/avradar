// YAML 子集序列化 / 解析（纯函数，无 DOM 依赖，Node 可直接跑离线测试）
// 覆盖配置文件用到的块风格结构：
//   - 嵌套映射 / 块序列（含 PyYAML 默认的“序列与父键同缩进”风格）
//   - 序列项内联映射（- key: value 续行）
//   - 流式集合 {} []（含嵌套）、单/双引号标量、纯文本标量
//   - 注释（# 整行与行尾，引号内 # 不受影响）
// 有意不支持（解析时明确报错，宁可拒绝也不静默丢内容）：
//   块标量 | >、锚点 &a / 别名 *a、标签 !!str、多文档 ---
// 类型解析与 PyYAML safe_load 对齐：null/~/true/false/yes/no/on/off、
//   十进制与 0x/0o 整数、浮点；其余（含 PT30S、URL）一律字符串

const INDENT = 2;

// ==================== 序列化（JSON 值 → YAML 文本） ====================

export function yamlDump(value) {
    if (value == null || typeof value !== 'object') return yamlScalar(value) + '\n';
    const lines = Array.isArray(value) ? dumpSeq(value, 0) : dumpMap(value, 0);
    return lines.join('\n') + '\n';
}

function dumpMap(obj, indent) {
    const pad = ' '.repeat(indent);
    const out = [];
    for (const [k, v] of Object.entries(obj)) {
        const key = yamlScalar(k) + ':';
        if (v == null || isScalar(v)) {
            out.push(`${pad}${key} ${yamlScalar(v)}`);
        } else if (Array.isArray(v)) {
            if (!v.length) out.push(`${pad}${key} []`);
            else out.push(`${pad}${key}`, ...dumpSeq(v, indent));   // 序列与父键同缩进（PyYAML 风格）
        } else {
            if (!Object.keys(v).length) out.push(`${pad}${key} {}`);
            else out.push(`${pad}${key}`, ...dumpMap(v, indent + INDENT));
        }
    }
    return out;
}

function dumpSeq(arr, indent) {
    const pad = ' '.repeat(indent);
    const out = [];
    for (const item of arr) {
        if (item == null || isScalar(item)) {
            out.push(`${pad}- ${yamlScalar(item)}`);
        } else if (Array.isArray(item)) {
            if (!item.length) out.push(`${pad}- []`);
            else out.push(`${pad}-`, ...dumpSeq(item, indent + INDENT));
        } else if (!Object.keys(item).length) {
            out.push(`${pad}- {}`);
        } else {
            const sub = dumpMap(item, indent + INDENT);
            // 首个键上提到 “- ” 之后，其余行照常缩进（PyYAML 同款形态）
            out.push(`${pad}- ${sub[0].trimStart()}`, ...sub.slice(1));
        }
    }
    return out;
}

function isScalar(v) {
    return v === null || v === undefined
        || typeof v === 'boolean' || typeof v === 'number' || typeof v === 'string';
}

function yamlScalar(v) {
    if (v == null) return 'null';
    if (typeof v === 'boolean') return v ? 'true' : 'false';
    if (typeof v === 'number') {
        if (!Number.isFinite(v)) throw new Error(`数值无法写入 YAML：${v}`);
        return String(v);
    }
    return quoteString(v);
}

/** 字符串引号策略：能安全用纯文本就用纯文本，否则单引号（'' 转义）；控制字符走双引号 */
function quoteString(s) {
    if (/[\n\r\t\u0000-\u001f]/.test(s)) return JSON.stringify(s);   // YAML 双引号转义与 JSON 兼容
    const needQuote =
        s === ''
        || /^ /.test(s) || / $/.test(s)
        || /^[-?:,\[\]{}#&*!|>'"%@`]/.test(s)          // 行首指示符
        || s.includes(': ') || s.endsWith(':')          // 映射分隔歧义
        || s.includes(' #')                             // 行尾注释歧义
        || /^(true|false|yes|no|on|off|null|~)$/i.test(s)   // 会被解析成布尔/空值
        || /^[+-]?(\d+\.?\d*|\.\d+)([eE][+-]?\d+)?$/.test(s) // 会被解析成数字
        || /^0[xXoObB]/.test(s)
        || /^\d{4}-\d{1,2}-\d{1,2}/.test(s);            // 会被解析成日期
    if (!needQuote) return s;
    return `'${s.replace(/'/g, "''")}'`;
}

// ==================== 解析（YAML 文本 → JSON 值） ====================

export function yamlLoad(text) {
    const lines = [];
    const rawLines = String(text).split('\n');
    for (let i = 0; i < rawLines.length; i++) {
        const content = stripComment(rawLines[i].replace(/\r$/, ''));
        if (!content.trim()) continue;
        const indent = content.match(/^ */)[0].length;
        const body = content.slice(indent);
        if (body.startsWith('\t')) throw new Error(`第 ${i + 1} 行：缩进不能使用 Tab`);
        lines.push({ indent, text: body.replace(/\s+$/, ''), no: i + 1 });
    }
    let start = 0;
    if (lines.length && lines[0].indent === 0 && lines[0].text === '---') start = 1;
    if (start >= lines.length) return null;
    const [value, next] = parseNode(lines, start);
    if (next < lines.length) throw new Error(`第 ${lines[next].no} 行：无法归入上层结构（缩进或语法异常）`);
    return value;
}

/** 去行尾注释：# 前须为空白或行首，且不在引号内 */
function stripComment(line) {
    let quote = null;
    for (let i = 0; i < line.length; i++) {
        const c = line[i];
        if (quote === "'") {
            if (c === "'") quote = null;
        } else if (quote === '"') {
            if (c === '\\') i++;
            else if (c === '"') quote = null;
        } else if (c === "'" || c === '"') {
            quote = c;
        } else if (c === '#' && (i === 0 || line[i - 1] === ' ' || line[i - 1] === '\t')) {
            return line.slice(0, i);
        }
    }
    return line;
}

function parseNode(lines, i) {
    const ln = lines[i];
    if (ln.text === '-' || ln.text.startsWith('- ')) return parseSeq(lines, i, ln.indent);
    return parseMap(lines, i, ln.indent);
}

function parseMap(lines, i, indent) {
    const map = {};
    let idx = i;
    while (idx < lines.length) {
        const ln = lines[idx];
        if (ln.indent < indent) break;
        if (ln.indent > indent) throw new Error(`第 ${ln.no} 行：缩进异常`);
        if (ln.text === '-' || ln.text.startsWith('- ')) {
            throw new Error(`第 ${ln.no} 行：此处应为“键: 值”，却是序列项`);
        }
        const { key, rest } = splitKey(ln);
        if (rest !== '') {
            map[key] = parseInline(rest, ln.no);
            idx++;
        } else {
            const nxt = lines[idx + 1];
            if (!nxt || nxt.indent < indent) {
                map[key] = null;
                idx++;
            } else if (nxt.indent === indent && (nxt.text === '-' || nxt.text.startsWith('- '))) {
                // PyYAML 风格：序列与父键同缩进
                const [v, ni] = parseSeq(lines, idx + 1, indent);
                map[key] = v;
                idx = ni;
            } else if (nxt.indent > indent) {
                const [v, ni] = parseNode(lines, idx + 1);
                map[key] = v;
                idx = ni;
            } else {
                map[key] = null;   // 同缩进的兄弟键：当前键为空值
                idx++;
            }
        }
    }
    return [map, idx];
}

function parseSeq(lines, i, indent) {
    const arr = [];
    let idx = i;
    while (idx < lines.length) {
        const ln = lines[idx];
        if (ln.indent < indent) break;
        if (ln.indent > indent) throw new Error(`第 ${ln.no} 行：缩进异常`);
        if (!(ln.text === '-' || ln.text.startsWith('- '))) break;   // 回到上层结构
        let rest = ln.text === '-' ? '' : ln.text.slice(2).replace(/\s+$/, '');
        if (rest === '') {
            const nxt = lines[idx + 1];
            if (nxt && nxt.indent > indent) {
                const [v, ni] = parseNode(lines, idx + 1);
                arr.push(v);
                idx = ni;
            } else {
                arr.push(null);
                idx++;
            }
        } else if (isKeyStart(rest, ln.no)) {
            // 序列项内联映射：把 “- ” 后视作独立行参与映射解析（列位置还原）
            const lead = rest.length - rest.replace(/^ +/, '').length;
            const col = indent + 2 + lead;
            lines[idx] = { indent: col, text: rest.replace(/^ +/, ''), no: ln.no };
            const [m, ni] = parseMap(lines, idx, col);
            arr.push(m);
            idx = ni;
        } else {
            arr.push(parseInline(rest.replace(/^ +/, ''), ln.no));
            idx++;
        }
    }
    return [arr, idx];
}

/** 该行文本是否是 “键:” 或 “键: 值” 形态（含引号键） */
function isKeyStart(s, no) {
    const t = s.replace(/^ +/, '');
    if (t.startsWith("'") || t.startsWith('"')) {
        const { next } = readQuoted(t, 0, no);
        return /^\s*:(\s|$)/.test(t.slice(next));
    }
    return /:(\s|$)/.test(t);
}

function splitKey(ln) {
    const t = ln.text;
    if (t.startsWith("'") || t.startsWith('"')) {
        const { value, next } = readQuoted(t, 0, ln.no);
        const rest = t.slice(next).replace(/^\s+/, '');
        if (!rest.startsWith(':')) throw new Error(`第 ${ln.no} 行：键后应为 “:”`);
        return { key: value, rest: rest.slice(1).trim() };
    }
    const m = t.match(/:(\s|$)/);
    if (!m) throw new Error(`第 ${ln.no} 行：无法解析为 “键: 值”`);
    return { key: t.slice(0, m.index).replace(/\s+$/, ''), rest: t.slice(m.index + 1).trim() };
}

/** 行内值：标量或流式集合 */
function parseInline(s, no) {
    const t = s.trim();
    if (t === '') return null;
    if (t.startsWith('{') || t.startsWith('[')) return parseFlow(t, no);
    if (t.startsWith('|') || t.startsWith('>')) {
        throw new Error(`第 ${no} 行：暂不支持块标量（| 或 >），请改用引号包裹的单行文本`);
    }
    if (t.startsWith('&') || t.startsWith('*') || t.startsWith('!')) {
        throw new Error(`第 ${no} 行：暂不支持锚点 / 别名 / 标签`);
    }
    if (t.startsWith("'") || t.startsWith('"')) {
        const { value, next } = readQuoted(t, 0, no);
        const tail = t.slice(next).trim();
        if (tail) throw new Error(`第 ${no} 行：引号标量后有多余内容：${tail}`);
        return value;
    }
    return plainScalar(t);
}

/** 引号标量：返回值与结束下标；单引号 '' 转义，双引号支持常用转义 */
function readQuoted(s, start, no) {
    const q = s[start];
    let out = '';
    let i = start + 1;
    while (i < s.length) {
        const c = s[i];
        if (q === "'") {
            if (c === "'") {
                if (s[i + 1] === "'") { out += "'"; i += 2; continue; }
                return { value: out, next: i + 1 };
            }
            out += c;
            i++;
        } else {
            if (c === '\\') {
                const e = s[i + 1];
                const esc = { n: '\n', t: '\t', r: '\r', '"': '"', '\\': '\\', '/': '/', '0': '\0' };
                if (e === 'u' && /^[0-9a-fA-F]{4}$/.test(s.slice(i + 2, i + 6))) {
                    out += String.fromCharCode(parseInt(s.slice(i + 2, i + 6), 16));
                    i += 6;
                    continue;
                }
                if (e in esc) { out += esc[e]; i += 2; continue; }
                throw new Error(`第 ${no} 行：不支持的转义 \\${e}`);
            }
            if (c === '"') return { value: out, next: i + 1 };
            out += c;
            i++;
        }
    }
    throw new Error(`第 ${no} 行：引号未闭合`);
}

/** 纯文本标量 → 类型还原（与 PyYAML safe_load 对齐） */
function plainScalar(t) {
    if (t === '' || /^(~|null|Null|NULL)$/.test(t)) return null;
    if (/^(true|True|TRUE|false|False|FALSE)$/.test(t)) return t.toLowerCase() === 'true';
    if (/^(yes|Yes|YES|no|No|NO|on|On|ON|off|Off|OFF)$/.test(t)) return /^(yes|on)/i.test(t);
    if (/^[+-]?\d+$/.test(t)) return parseInt(t, 10);
    if (/^0[xX][0-9a-fA-F]+$/.test(t)) return parseInt(t, 16);
    if (/^0[oO][0-7]+$/.test(t)) return parseInt(t.slice(2), 8);
    if (/^[+-]?(\d+\.\d*|\.\d+|\d+)([eE][+-]?\d+)?$/.test(t) && /[.eE]/.test(t)) return parseFloat(t);
    return t;
}

/** 流式集合 {..} / [..]（含嵌套） */
function parseFlow(s, no) {
    let i = 0;
    const skip = () => { while (i < s.length && (s[i] === ' ' || s[i] === '\t')) i++; };
    function parseValue() {
        skip();
        const c = s[i];
        if (c === '{') {
            i++;
            const obj = {};
            skip();
            if (s[i] === '}') { i++; return obj; }
            for (;;) {
                skip();
                let key;
                if (s[i] === '"' || s[i] === "'") {
                    const r = readQuoted(s, i, no);
                    key = r.value;
                    i = r.next;
                } else {
                    const j = i;
                    while (i < s.length && !':,}]'.includes(s[i])) i++;
                    key = s.slice(j, i).trim();
                }
                skip();
                if (s[i] !== ':') throw new Error(`第 ${no} 行：流式映射中缺少 “:”`);
                i++;
                obj[key] = parseValue();
                skip();
                if (s[i] === ',') { i++; continue; }
                if (s[i] === '}') { i++; return obj; }
                throw new Error(`第 ${no} 行：流式映射格式错误`);
            }
        }
        if (c === '[') {
            i++;
            const arr = [];
            skip();
            if (s[i] === ']') { i++; return arr; }
            for (;;) {
                arr.push(parseValue());
                skip();
                if (s[i] === ',') { i++; continue; }
                if (s[i] === ']') { i++; return arr; }
                throw new Error(`第 ${no} 行：流式序列格式错误`);
            }
        }
        if (c === '"' || c === "'") {
            const r = readQuoted(s, i, no);
            i = r.next;
            return r.value;
        }
        const j = i;
        while (i < s.length && !',}]'.includes(s[i])) i++;
        return plainScalar(s.slice(j, i).trim());
    }
    const v = parseValue();
    skip();
    if (i < s.length) throw new Error(`第 ${no} 行：流式集合后有多余内容`);
    return v;
}
