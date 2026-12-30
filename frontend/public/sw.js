// Requestarr's alerts in this browser (Web Push). The server sends each
// alert encrypted for this browser; the browser decrypts it and hands this
// worker { title, body, link }. Tapping it opens that page in Requestarr.
self.addEventListener('push', (event) => {
  let data;
  try {
    data = event.data ? event.data.json() : {};
  } catch {
    data = { title: event.data ? event.data.text() : '' };
  }
  const scope = self.registration.scope;
  event.waitUntil(
    self.registration.showNotification(data.title || 'Requestarr', {
      body: data.body || '',
      icon: new URL('icon-192.png', scope).href,
      badge: new URL('icon-192.png', scope).href,
      data: { link: data.link || '/alerts' },
    }),
  );
});

self.addEventListener('notificationclick', (event) => {
  event.notification.close();
  const scope = self.registration.scope;
  // Links are Requestarr's own pages, like /requests, under its address.
  const link = String(event.notification.data?.link || '/alerts').replace(/^\/+/, '');
  const url = new URL(link, scope);
  if (url.origin !== new URL(scope).origin) return;
  event.waitUntil(
    self.clients.matchAll({ type: 'window', includeUncontrolled: true }).then((open) => {
      const tab = open.find((c) => c.url.startsWith(scope) && 'focus' in c);
      if (!tab) return self.clients.openWindow(url.href);
      return tab
        .focus()
        .then(() => tab.navigate(url.href))
        .catch(() => self.clients.openWindow(url.href));
    }),
  );
});
