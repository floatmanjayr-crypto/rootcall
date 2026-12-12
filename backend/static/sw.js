// RootCaller service worker: shows phone notifications and opens the dashboard when tapped.
self.addEventListener('install', () => self.skipWaiting());
self.addEventListener('activate', event => event.waitUntil(self.clients.claim()));

self.addEventListener('push', event => {
    let data = {};
    try { data = event.data ? event.data.json() : {}; } catch (e) { data = {}; }
    const options = {
        body: data.body || 'Open RootCaller to see the details.',
        icon: '/static/icon-192.png',
        badge: '/static/badge-96.png', // Android status bar: white shape, transparent background
        data: { url: data.url || '/static/client-portal.html' }
    };
    if (data.tag) options.tag = data.tag; // calls have no tag, so each one shows separately
    event.waitUntil(self.registration.showNotification(data.title || 'RootCaller', options));
});

self.addEventListener('notificationclick', event => {
    event.notification.close();
    const target = (event.notification.data && event.notification.data.url) || '/static/client-portal.html';
    event.waitUntil(self.clients.matchAll({ type: 'window', includeUncontrolled: true }).then(windows => {
        for (const client of windows) {
            if (client.url.includes('/static/client-portal') && 'focus' in client) return client.focus();
        }
        return self.clients.openWindow(target);
    }));
});
