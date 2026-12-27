/* Prop Grader notifications: shows a message that our own server sent, and opens its page when it is tapped. Nothing else on purpose:
   no fetch handler and no cache, so this file can never stand between a member and a page or serve an old one. */
'use strict';
function pageOf(path) {
  try {
    var u = new URL(typeof path === 'string' && /^\/(?![\/\\])/.test(path) ? path : '/', self.location.origin);
    return u.origin === self.location.origin ? u.href : self.location.origin + '/';
  } catch (e) { return self.location.origin + '/'; }
}
self.addEventListener('push', function (e) {
  var m = null;
  try { m = e.data ? e.data.json() : null; } catch (x) { /* a message that cannot be read is still shown: a browser takes the permission away otherwise */ }
  if (!m || typeof m !== 'object') m = {};
  var o = {body: String(m.body || (m.title ? '' : 'Open the board to see what is new.')), icon: '/icon-192.png', data: {path: m.path}};
  if (m.tag) o.tag = String(m.tag);
  e.waitUntil(self.registration.showNotification(String(m.title || 'Prop Grader'), o));
});
self.addEventListener('notificationclick', function (e) {
  e.notification.close();
  var to = pageOf(e.notification.data && e.notification.data.path);
  e.waitUntil(self.clients.matchAll({type: 'window', includeUncontrolled: true}).then(function (all) {
    var own = all.filter(function (c) { return new URL(c.url).pathname === '/' && c.frameType !== 'nested'; });
    var c = own.filter(function (x) { return x.focused; })[0] || own.filter(function (x) { return x.visibilityState === 'visible'; })[0] || own[0];
    if (!c || !c.navigate) return self.clients.openWindow(to);
    /* a page this script does not look after yet (opened before it was there) cannot be sent anywhere: then a new one */
    return Promise.resolve(c.focus()).catch(function () {}).then(function () { return c.navigate(to); })
      .catch(function () { return self.clients.openWindow(to); });
  }));
});
