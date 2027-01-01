/* SalesPilot 最小 Service Worker
 *
 * 只满足「可安装到主屏」的要求，不提供离线缓存：所有同源 GET 仍然走网络、
 * 不缓存任何响应，避免旧页面 / 旧接口数据被 Service Worker 留下来
 * （首页本身已设置 Cache-Control: no-store）。 */
self.addEventListener('install', () => {
  self.skipWaiting();
});

self.addEventListener('activate', (event) => {
  event.waitUntil(self.clients.claim());
});

self.addEventListener('fetch', (event) => {
  if (event.request.method !== 'GET') return;
  const url = new URL(event.request.url);
  if (url.origin !== self.location.origin) return;
  event.respondWith(fetch(event.request));
});
