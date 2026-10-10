// SPA 骨架入口：hash 路由 + 导航高亮 + WS 进度通道接线
// 页面协议：export mount(container) / unmount()
// 约定：页面拥有打开的 modal 时必须在 unmount 里调 closeModal()——
//   modal-root 挂在 #main 外，路由清空 #main 带不走遮罩，不清理会残留全屏遮罩挡住下一页
import { el } from './ui/dom.js';
import * as store from './store.js';
import * as ws from './ws.js';

const routes = {
  dashboard: () => import('./pages/dashboard.js'),
  library:   () => import('./pages/library.js'),
  crawlers:  () => import('./pages/crawlers.js'),
  settings:  () => import('./pages/settings.js'),
  legacy:    () => import('./pages/legacy.js'),
};
let active = null;
let activeName = '';
let navSeq = 0;   // 过期完成守卫：快速切 hash 时动态 import 乱序完成不挂错页
async function route() {
  const seq = ++navSeq;
  const name = (location.hash.replace(/^#\/?/, '').split('/')[0]) || 'dashboard';
  // 脏页离开确认：页面可导出 beforeLeave()（false / Promise<false> = 留在原页）。
  // 同名重挂载也会丢页面状态，故一并询问，由页面按脏状态自行秒过
  if (active?.beforeLeave) {
    let ok = true;
    try { ok = await active.beforeLeave(); } catch { ok = true; }
    if (seq !== navSeq) return;   // 等待确认期间又有新导航，本次作废
    if (ok === false) {
      // 否决：URL 回写为原页 hash；replaceState 不触发 hashchange，避免二次路由
      history.replaceState(null, '', `#/${activeName}`);
      return;
    }
  }
  const mod = await (routes[name] || routes.dashboard)();
  if (seq !== navSeq) return;   // 已有更新的导航，丢弃本次
  const main = document.getElementById('main');
  if (active?.unmount) active.unmount();
  main.replaceChildren();
  active = mod;
  activeName = name;
  mod.mount(main);
  // 高亮作用域限定骨架导航：旧版页内部也有 data-tab 按钮，由旧 app.js 自管
  document.querySelectorAll('.topbar [data-tab], .tabbar [data-tab]').forEach(b =>
    b.classList.toggle('active', b.dataset.tab === name));
}
// 顶栏/底栏导航按钮 -> hash 跳转（限定 .topbar/.tabbar 作用域，
// 避免误绑旧版页内部自己的 data-tab 导航）
document.querySelectorAll('.topbar [data-tab], .tabbar [data-tab]').forEach(b =>
  b.addEventListener('click', () => { location.hash = '/' + b.dataset.tab; }));
window.addEventListener('hashchange', route);

// ---- WS 接线：启动即常连，进度消息由 ws.js 写入 store.taskProgress，各页订阅 ----
ws.connect();

// ---- 顶栏断线提示条：wsConnected === false 时显示（初始未连接成功前不显示） ----
const wsBanner = el('div', { className: 'ws-banner', hidden: true }, '连接已断开，重连中…');
document.querySelector('.topbar')?.after(wsBanner);
store.subscribe('wsConnected', ok => { wsBanner.hidden = ok !== false; });

route();
