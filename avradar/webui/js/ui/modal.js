// 模态框：挂在 #modal-root（index.html 预置）
// body 为 Node 或字符串：字符串按纯文本渲染（经转义语义）；
// 富文本/交互内容必须用 dom.js 的 el() 构造 Node 传入
// <768px 全屏由 components.css 的 media query 负责；ESC、遮罩点击、
// 浏览器/安卓返回键（history pushState + popstate）均可关闭
import { el } from './dom.js';

const STATE_KEY = '__avradarModal';

let overlay = null;
let keyHandler = null;
let popHandler = null;
let closedByPop = false;

/**
 * 打开模态框
 * @param {Object} opts
 * @param {string} opts.title 标题（纯文本）
 * @param {Node|string} [opts.body] 内容
 * @param {Array<{label:string,onClick?:Function,className?:string}>} [opts.actions]
 *   底部按钮；onClick 返回 false 可阻止自动关闭
 * @param {boolean} [opts.noHistory] 不压 history 条目（适用于打开前后发生过 hash
 *   导航的场景，如路由离开确认——关闭时的 history.back() 会与导航方留下的
 *   hash 状态互相干扰）
 */
export function openModal({ title = '', body = null, actions = [], noHistory = false } = {}) {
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

  // 手机返回键语义：压入一条历史，back 触发 popstate 即关闭（noHistory 跳过）
  if (!noHistory) {
    history.pushState({ [STATE_KEY]: true }, '');
    closedByPop = false;
    popHandler = () => { closedByPop = true; closeModal(); };
    window.addEventListener('popstate', popHandler);
  }

  document.getElementById('modal-root').append(overlay);
  return overlay;
}

export function closeModal() {
  if (keyHandler) {
    document.removeEventListener('keydown', keyHandler);
    keyHandler = null;
  }
  if (popHandler) {
    window.removeEventListener('popstate', popHandler);
    popHandler = null;
    // 主动关闭时消耗掉自己压入的历史条目，避免多一次"无反应的返回"；
    // 若用户已通过 hash 导航离开（栈顶不再是本模态的条目），不再回退
    if (!closedByPop && history.state?.[STATE_KEY]) history.back();
  }
  closedByPop = false;
  if (overlay) {
    overlay.remove();
    overlay = null;
  }
}
