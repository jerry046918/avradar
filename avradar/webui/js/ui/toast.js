// Toast 通知：右上角，3.5s 自动消失
// 容器 #toast-container 由 index.html 预置
import { el } from './dom.js';

export function toast(message, type = 'info') {
  const container = document.getElementById('toast-container');
  if (!container) {
    console.warn('toast: #toast-container 不存在', message);
    return;
  }
  const t = el('div', { className: `toast ${type}` }, String(message));
  container.append(t);
  setTimeout(() => {
    t.classList.add('leaving');
    setTimeout(() => t.remove(), 300);
  }, 3500);
}
