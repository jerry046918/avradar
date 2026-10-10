// 轻量 pub/sub 状态中心：WS 推送写入，页面订阅重渲染
const state = {};
const subs = {};   // key -> Set<fn>
export function get(key) { return state[key]; }
export function set(key, value) {
  state[key] = value;
  (subs[key] || []).forEach(fn => fn(value));
}
export function update(key, patch) { set(key, { ...(state[key] || {}), ...patch }); }
export function subscribe(key, fn) {
  (subs[key] ??= new Set()).add(fn);
  if (key in state) fn(state[key]);          // 订阅即回放现值
  return () => subs[key].delete(fn);
}
