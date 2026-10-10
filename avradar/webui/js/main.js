// SPA 骨架入口：hash 路由 + 导航高亮
// 页面协议：export mount(container) / unmount()
const routes = {
  dashboard: () => import('./pages/dashboard.js'),
  library:   () => import('./pages/library.js'),
  crawlers:  () => import('./pages/crawlers.js'),
  settings:  () => import('./pages/settings.js'),
  legacy:    () => import('./pages/legacy.js'),
};
let active = null;
async function route() {
  const name = (location.hash.replace(/^#\/?/, '').split('/')[0]) || 'dashboard';
  const mod = await (routes[name] || routes.dashboard)();
  const main = document.getElementById('main');
  if (active?.unmount) active.unmount();
  main.replaceChildren();
  active = mod;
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
route();
