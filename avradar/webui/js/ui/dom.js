// DOM 构建工具：全项目唯一 HTML 构建入口
// 纪律：模板字符串拼接 HTML 时，所有动态值必须经 escapeHtml

/**
 * HTML 转义（含引号，属性位插值安全）
 */
export function escapeHtml(s) {
  const div = document.createElement('div');
  div.textContent = s == null ? '' : String(s);
  return div.innerHTML.replace(/"/g, '&quot;').replace(/'/g, '&#39;');
}

/**
 * createElement 快捷方式
 * @param {string} tag 元素名
 * @param {Object} attrs 属性：on*(Function) 绑事件；className 类名；
 *   dataset 批量写 data-*；style 对象写内联样式；html 直写 innerHTML（调用方自行保证已转义）
 * @param {...(Node|string|Array|null|false)} children 子节点（数组拍平，null/false 跳过）
 */
export function el(tag, attrs = {}, ...children) {
  const node = document.createElement(tag);
  for (const [key, value] of Object.entries(attrs || {})) {
    if (value == null || value === false) continue;
    if (key.startsWith('on') && typeof value === 'function') {
      node.addEventListener(key.slice(2).toLowerCase(), value);
    } else if (key === 'className') {
      node.className = value;
    } else if (key === 'dataset') {
      Object.assign(node.dataset, value);
    } else if (key === 'style' && typeof value === 'object') {
      Object.assign(node.style, value);
    } else if (key === 'html') {
      node.innerHTML = value;   // 仅限已转义/受信内容
    } else {
      node.setAttribute(key, value);
    }
  }
  for (const child of children.flat(Infinity)) {
    if (child == null || child === false) continue;
    node.append(child.nodeType ? child : document.createTextNode(String(child)));
  }
  return node;
}

/**
 * 单次解析 HTML 字符串为 DocumentFragment（比逐段 innerHTML 拼接高效）
 * 内容必须已转义/受信
 */
export function fragment(html) {
  const t = document.createElement('template');
  t.innerHTML = html;
  return t.content;
}

/**
 * 格式化工具（占位：后续 Task 按需扩充）
 */
export const fmt = {
  /** 时间戳/Date -> HH:mm:ss */
  time(ts) { return new Date(ts).toLocaleTimeString('zh-CN', { hour12: false }); },
  /** 时间戳/Date -> YYYY-MM-DD */
  date(ts) { return new Date(ts).toLocaleDateString('zh-CN'); },
  /** 时间戳/Date/ISO 串 -> YYYY-MM-DD HH:mm（无法解析返回 — ） */
  datetime(v) {
    const d = new Date(v);
    if (Number.isNaN(d.getTime())) return '—';
    const p = n => String(n).padStart(2, '0');
    return `${d.getFullYear()}-${p(d.getMonth() + 1)}-${p(d.getDate())} ${p(d.getHours())}:${p(d.getMinutes())}`;
  },
};
