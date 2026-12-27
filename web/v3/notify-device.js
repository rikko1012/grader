/* notify-device.js (notify-1227; SCOUT_NOTIFY=0 takes it away): window.scoutPush, this phone's or browser's side of notifications. notify.js has
   the switches and the words. Nothing is asked and no request is made before somebody switches notifications on here.
     scoutPush.can()    'app' (the iPhone app, from the first build with push) | 'web' (a browser that has Web Push) | null
     scoutPush.state()  'on' | 'off' | 'blocked' (switched off in the phone's or browser's own settings)
     scoutPush.on()     asks and registers. Only straight from a tap on a button: nothing may be waited for before it
     scoutPush.off()    this device gets nothing any more
   A browser inside another site's frame (Whop) can show no question, and Safari on iPhone has Web Push only for sites on the Home Screen:
   there can() is null, by looking for the feature itself. */
(function () {
  'use strict';
  var W = window, N = navigator, API = '/api/upgrade/notify-device', first = null, waiting = [], lastToken = null;
  if (W.scoutPush) return;

  function bridge() { var k = W.webkit && W.webkit.messageHandlers; return W.pgPushOn && k && k.pgPush ? k.pgPush : null; }
  function can() {
    if (bridge()) return 'app';
    if (W.self !== W.top || !W.isSecureContext) return null;
    return 'serviceWorker' in N && 'PushManager' in W && 'Notification' in W && 'showNotification' in ServiceWorkerRegistration.prototype ? 'web' : null;
  }
  function call(body) {
    var c = new AbortController(), t = setTimeout(function () { c.abort(); }, 15000);
    return fetch(API, body ? {method: 'POST', credentials: 'same-origin', cache: 'no-store', signal: c.signal, headers: {'Content-Type': 'application/json'}, body: JSON.stringify(body)}
      : {credentials: 'same-origin', cache: 'no-store', signal: c.signal}).then(function (r) {
      return r.json().catch(function () { return {}; }).then(function (d) { return {status: r.status, ok: r.ok && !d.error, doc: d}; });
    }).catch(function () { return {status: 0, ok: false, doc: {}}; }).then(function (r) { clearTimeout(t); return r; });
  }

  /* ---- the iPhone app: it answers through window.pgPush({state, token, env, action}), and without an action when Apple gives the phone a new
     token by itself */
  function shell(action, ms) {
    return new Promise(function (done) {
      var one = function (m) { clearTimeout(t); waiting = waiting.filter(function (f) { return f !== one; }); done(m); };
      one.action = action;
      var t = setTimeout(function () { one(null); }, ms);
      waiting.push(one);
      try { bridge().postMessage({action: action}); } catch (e) { one(null); }
    });
  }
  function word(m) { return m && (m.state === 'on' || m.state === 'blocked') ? m.state : 'off'; }
  function appOn(m, auto) {                       /* m is an 'on' with a token: our server gets it. -> state */
    var d = {kind: 'apns', address: m.token, env: m.env === 'sandbox' ? 'sandbox' : 'production'};
    if (auto) d.auto = true;
    return call(d).then(function (r) {
      if (r.ok) { lastToken = m.token; return 'on'; }
      if (auto && r.status !== 409) return 'on';  /* our server was not there: the next start says it again */
      shell('off', 3000);
      return 'off';
    });
  }
  W.pgPush = function (m) {
    if (!m || typeof m !== 'object') return;
    var ask = m.action && waiting.filter(function (f) { return f.action === m.action; })[0];
    if (ask) return ask(m);
    if (m.state === 'on' && m.token && m.token !== lastToken) appOn(m, true);
  };

  /* ---- a browser */
  function worker() { return N.serviceWorker.getRegistration('/').then(function (r) { return r && r.pushManager ? r : null; }); }
  function subscription() { return worker().then(function (r) { return r ? r.pushManager.getSubscription() : null; }).catch(function () { return null; }); }
  function bytes(key) {
    var s = atob(key.replace(/-/g, '+').replace(/_/g, '/')), out = new Uint8Array(s.length);
    for (var i = 0; i < s.length; i++) out[i] = s.charCodeAt(i);
    return out;
  }
  function fits(sub, key) {                       /* made for our server's key. A browser that does not say which key it was made for: believed */
    var have = sub.options && sub.options.applicationServerKey, want = bytes(key);
    if (!have) return true;
    have = new Uint8Array(have);
    return have.length === want.length && have.every(function (b, i) { return b === want[i]; });
  }
  function subscribe(reg, key) {
    return reg.pushManager.getSubscription().then(function (sub) {
      if (sub && fits(sub, key)) return sub;
      return (sub ? sub.unsubscribe() : Promise.resolve()).then(function () {
        return reg.pushManager.subscribe({userVisibleOnly: true, applicationServerKey: bytes(key)});
      });
    });
  }
  function send(sub, auto) {
    var s = sub.toJSON(), d = {kind: 'web', address: {endpoint: s.endpoint, keys: s.keys}};
    if (auto) d.auto = true;
    return call(d);
  }
  function webAgain(sub) {                        /* at every start: the address may have changed, and our server may have a new key */
    return send(sub, true).then(function (r) {
      if (r.status === 409) return sub.unsubscribe().then(function () { return 'off'; }, function () { return 'off'; });
      if (!r.ok || !r.doc.key || fits(sub, r.doc.key)) return 'on';
      return worker().then(function (reg) { return subscribe(reg, r.doc.key); }).then(function (now) { return send(now, true); }).then(function () { return 'on'; });
    }).catch(function () { return 'on'; });
  }

  /* ---- once per page, when it is quiet or when somebody asks for the state */
  function start() {
    if (first) return first;
    var kind = can();
    if (kind === 'app') {
      first = shell('state', 6000).then(function (m) {
        if (!m) first = null;                     /* no answer: asked again the next time */
        return word(m) === 'on' && m.token ? appOn(m, true) : word(m);
      });
    } else if (kind === 'web' && Notification.permission === 'granted') {
      first = subscription().then(function (sub) { return sub ? webAgain(sub) : 'off'; });
    } else first = Promise.resolve('off');
    return first;
  }

  function state() {
    var kind = can();
    if (!kind) return Promise.resolve('off');
    return start().then(function (was) {
      if (kind === 'app') return shell('state', 6000).then(function (m) { return was === 'off' && word(m) === 'on' ? 'off' : word(m); });
      if (Notification.permission === 'denied') return 'blocked';
      return Notification.permission !== 'granted' ? 'off' : subscription().then(function (sub) { return sub ? 'on' : 'off'; });
    });
  }

  function on() {
    var kind = can();
    if (kind === 'app') {
      return shell('ask', 180000).then(function (m) {
        if (word(m) !== 'on') return word(m);
        if (!m.token) return 'off';
        return appOn(m, false).then(function (s) { first = Promise.resolve(s); return s; });
      });
    }
    if (kind !== 'web') return Promise.resolve('off');
    var asked = Notification.permission === 'default' ? Notification.requestPermission() : Promise.resolve(Notification.permission);
    var ready = N.serviceWorker.register('/sw.js', {scope: '/', updateViaCache: 'none'}).then(function () { return N.serviceWorker.ready; });
    ready.catch(function () {});
    return Promise.resolve(asked).then(function (p) {
      if (p === 'denied') return 'blocked';
      if (p !== 'granted') return 'off';
      return Promise.all([ready, call()]).then(function (got) {
        if (!got[1].ok || !got[1].doc.key) return 'off';
        return subscribe(got[0], got[1].doc.key).then(function (sub) {
          return send(sub, false).then(function (r) {
            if (r.ok) return 'on';
            return sub.unsubscribe().then(function () { return 'off'; }, function () { return 'off'; });
          });
        });
      });
    }).catch(function () { return 'off'; }).then(function (s) { first = Promise.resolve(s); return s; });
  }

  function off() {
    var kind = can();
    first = Promise.resolve('off');
    if (kind === 'app') return Promise.all([call({remove: true}), shell('off', 3000)]).then(function () { lastToken = null; return 'off'; });
    if (kind !== 'web') return Promise.resolve('off');
    return subscription().then(function (sub) {
      return Promise.all([call(sub ? {remove: true, address: {endpoint: sub.endpoint, keys: sub.toJSON().keys}} : {remove: true}),
        sub ? sub.unsubscribe().catch(function () {}) : null]);
    }).then(function () { return 'off'; });
  }

  W.scoutPush = {can: can, state: state, on: on, off: off};
  var kind = can();
  if (kind === 'app' || (kind === 'web' && Notification.permission === 'granted')) {
    var later = function () { setTimeout(start, 3000); };
    if (document.readyState === 'complete') later(); else W.addEventListener('load', later, {once: true});
  }
})();
