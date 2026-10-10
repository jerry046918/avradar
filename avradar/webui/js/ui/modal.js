// 模态框：挂在 #modal-root（index.html 预置）
// body 为 Node 或字符串：字符串按纯文本渲染（经转义语义）；
// 富文本/交互内容必须用 dom.js 的 el() 构造 Node 传入
// <768px 全屏由 components.css 的 media query 负责；ESC 与遮罩点击关闭
import { el } from './dom.js';

let overlay = null;
let keyHandler = null;

/**
 * 打开模态框
 * @param {Object} opts
 * @param {string} opts.title 标题（纯文本）
 * @param {Node|string} [opts.body] 内容
 * @param {Array<{label:string,onClick?:Function,className?:string}>} [opts.actions]
 *   底部按钮；onClick 返回 false 可阻止自动关闭
 */
export function openModal({ title = '', body = null, actions = [] } = {}) {
  closeModal();

  const panel = el('div', { className: 'modal-panel' },
    el('div', { className: 'modal-header' },
      el('h3', {}, title),
      el('button', { className: 'modal-close', onClick: () => closeModal() }, '×')),
    el('div', { className: 'modal-body' }, body),
    actions.length
      ? el('div', { className: 'modal-footer' },
          actions.map(a => el('button', {
            className: `btn ${a.className || ''}`.trim(),
            onClick: () => { if (a.onClick?.() !== false) closeModal(); },
          }, a.label)))
      : null);

  overlay = el('div', { className: 'modal-overlay' }, panel);
  overlay.addEventListener('click', e => { if (e.target === overlay) closeModal(); });
  keyHandler = e => { if (e.key === 'Escape') closeModal(); };
  document.addEventListener('keydown', keyHandler);
  document.getElementById('modal-root').append(overlay);
  return overlay;
}

export function closeModal() {
  if (keyHandler) {
    document.removeEventListener('keydown', keyHandler);
    keyHandler = null;
  }
  if (overlay) {
    overlay.remove();
    overlay = null;
  }
}
