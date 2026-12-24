// Service worker của CRM: nhận thông báo đẩy (Web Push) khi không mở CRM, bấm thông báo thì mở / chuyển tới đúng trang.
self.addEventListener('install', () => self.skipWaiting());
self.addEventListener('activate', e => e.waitUntil(self.clients.claim()));

self.addEventListener('push', e => {
  let d = {};
  try { d = e.data ? e.data.json() : {}; } catch (_) { d = { body: e.data ? e.data.text() : '' }; }
  const jobs = [self.registration.showNotification(d.title || 'LB Global CRM', {
    body: d.body || '', icon: '/static/icon-192.png', badge: '/static/icon-192.png', data: { url: d.url || '/' }, lang: 'vi'
  })];
  if (d.unread != null && self.navigator && self.navigator.setAppBadge) jobs.push(self.navigator.setAppBadge(d.unread).catch(() => {}));
  e.waitUntil(Promise.all(jobs));
});

self.addEventListener('notificationclick', e => {
  e.notification.close();
  const url = new URL((e.notification.data && e.notification.data.url) || '/', self.location.origin);
  e.waitUntil(self.clients.matchAll({ type: 'window', includeUncontrolled: true }).then(list => {
    for (const c of list) {
      if (c.url.startsWith(self.location.origin)) { c.postMessage({ nav: url.hash }); return c.focus(); }
    }
    return self.clients.openWindow(url.href);
  }));
});
