/* New-version notice for open tabs (owner point 6, 2026-11-30). server.build_stamp puts this script inline in the <head> of every
   member page, after <meta name="scout-build" content="<deployed commit>">; it is never served on its own and it adds no request.

   - Every same-origin fetch answer carries X-Scout-Build (server.Handler._write_response, 304s included). An answer whose build
     differs from the page's shows one small notice: "The Grader was updated. Refresh to get the latest version." + Refresh.
     No timer: the page's own reads carry the header. A missing header (another origin, a proxy error) says nothing.
     Before the notice shows, one small uncached request asks the server itself (owner, 2026-12-24: "This refresh button never works"):
     an answer the browser kept (the board's art stays a week) still carries the stamp of the day it was kept, so the notice came back
     after every Refresh. A stamp the server does not confirm is an old copy's and is left alone for a minute.
   - Refresh says so on the button and reloads once the site answers with the page: a tap during a restart waits, it never ends on the
     host's error page.
   - Never reloads by itself, never moves focus, never opens a dialog. Dismissed once per build (localStorage, per browser).
   - Refresh first writes a one-shot draft copy to sessionStorage: the form fields on the page (search boxes, filters, Auto-build /
     stake inputs, My Picks forms; never passwords) plus whatever the pages hand in through scoutBuild.onBeforeRefresh(save =>
     save(key, value)). The reload keeps the address and its #route; after it each field is put back once it renders (only where
     the value differs and the member has not typed there since) and the pages read their own part with scoutBuild.takeDraft(key).
     Slips the pages already keep in localStorage are left alone.
   - A same-origin script or stylesheet that fails to load, or a lazily loaded module whose import() fails (the pages' catch calls
     scoutBuild.assetFailed()), triggers one small check (/scout-ui.css); a new build there shows the same notice instead of
     leaving a broken screen unexplained.
   - While the notice shows, the scroller under it gets the notice's height as extra bottom room (the end of a list is never stuck
     under it); dismissing gives the room back. It sits 8 px clear of fixed bars and controls, and is placed again after a scroll
     (a Back to top button shows only once the page is scrolled). */
(function () {
  'use strict';
  if (window.scoutBuild) return;
  var SNAP = 'scout.build.drafts', SEEN = 'scout.build.dismissed', MAX_AGE = 10 * 60 * 1000;
  var meta = document.querySelector('meta[name="scout-build"]');
  var BASE = (meta && meta.getAttribute('content')) || '';
  var hooks = [], snap = null, latest = '', box = null, probed = false, nativeFetch = window.fetch;

  function ss(fn) { try { return fn(window.sessionStorage); } catch (e) { return null; } }
  function ls(fn) { try { return fn(window.localStorage); } catch (e) { return null; } }

  /* ---- the draft copy written by Refresh, read once after the reload */
  ss(function (s) {
    var raw = s.getItem(SNAP);
    if (raw == null) return;
    s.removeItem(SNAP);                                              /* one shot: a later plain reload never re-applies it */
    var d = JSON.parse(raw);
    if (d && d.path === location.pathname + location.search && Date.now() - (+d.at || 0) < MAX_AGE) snap = d;
  });

  function takeDraft(key) {
    if (!snap || !snap.drafts || !Object.prototype.hasOwnProperty.call(snap.drafts, key)) return undefined;
    var v = snap.drafts[key];
    delete snap.drafts[key];
    return v;
  }

  var SKIP = /^(password|hidden|file|submit|button|reset|image)$/i;
  function fieldKey(el) {
    if (el.id) return '#' + (window.CSS && CSS.escape ? CSS.escape(el.id) : el.id);
    var tag = el.tagName.toLowerCase();
    var attrs = ['name', 'aria-label', 'placeholder'];
    for (var i = 0; i < attrs.length; i++) {
      var v = el.getAttribute(attrs[i]);
      if (!v) continue;
      var sel = tag + '[' + attrs[i] + '="' + v.replace(/["\\]/g, '\\$&') + '"]';
      try { if (document.querySelectorAll(sel).length === 1) return sel; } catch (e) { /* unusual attribute text */ }
    }
    var val = el.getAttribute('value'), box = el.parentElement && el.parentElement.closest('[id]');
    if ((el.type === 'checkbox' || el.type === 'radio') && val && box) {   /* a box in a named group: the group's id + its value */
      var q = '#' + (window.CSS && CSS.escape ? CSS.escape(box.id) : box.id) + ' input[value="' + val.replace(/["\\]/g, '\\$&') + '"]';
      try { if (document.querySelectorAll(q).length === 1) return q; } catch (e) { /* unusual attribute text */ }
    }
    return '';
  }
  /* every keyed field as it stands: many pages draw their controls from their own state (the drawn value is the default), so
     "changed from the default" would miss them; the restore below only touches a field whose value differs */
  function collect() {
    var out = [], list = document.querySelectorAll('input,textarea,select');
    for (var i = 0; i < list.length && out.length < 300; i++) {
      var el = list[i];
      if (SKIP.test(el.type || '') || el.multiple || el.disabled || el.readOnly || el.closest('[data-no-draft]')) continue;
      if (/one-time-code|cc-/.test(el.getAttribute('autocomplete') || '')) continue;
      if (el.type === 'radio' && !el.checked) continue;               /* the chosen radio carries the group */
      var k = fieldKey(el);
      if (!k) continue;
      var check = el.type === 'checkbox' || el.type === 'radio';
      var v = check ? el.checked : String(el.value);
      if (!check && v.length > 4000) continue;
      out.push([k, v]);
    }
    return out;
  }

  function saveDrafts() {
    var d = {path: location.pathname + location.search, hash: location.hash, at: Date.now(), fields: [], drafts: {}};
    try { d.fields = collect(); } catch (e) { /* the pages' own copies still stand */ }
    hooks.forEach(function (fn) {
      try { fn(function (k, v) { d.drafts[String(k)] = v; }); } catch (e) { /* one page part failing never blocks the rest */ }
    });
    var ok = ss(function (s) { s.setItem(SNAP, JSON.stringify(d)); return true; });
    return !!ok;
  }

  var going = false;
  function refresh() {
    if (going) return;
    going = true;
    var go = box && box.querySelector('.bn-go'), text = box && box.querySelector('p'), end = Date.now() + 60000;
    if (go) { go.textContent = 'Refreshing\u2026'; go.setAttribute('aria-disabled', 'true'); }
    function reload() { saveDrafts(); location.reload(); }
    function sorry() {
      going = false;
      if (go) { go.textContent = 'Try again'; go.removeAttribute('aria-disabled'); }
      if (text) text.textContent = 'No answer yet. Check your connection and try again.';
      if (!go) reload();
    }
    (function ask() {
      if (!nativeFetch) return reload();
      var c = window.AbortController ? new AbortController() : null, t = setTimeout(function () { if (c) c.abort(); }, 12000);
      nativeFetch.call(window, location.pathname + location.search, {cache: 'reload', credentials: 'same-origin', signal: c ? c.signal : undefined}).then(function (r) {
        clearTimeout(t);
        if (r.status < 500) return reload();                         /* the new page, now also the browser's own copy of it */
        throw 0;
      }).catch(function () {
        clearTimeout(t);
        if (Date.now() < end) setTimeout(ask, 1500); else sorry();
      });
    })();
  }

  /* ---- put the fields back as they render (at most 20 s; each field once; never one the member is in or has typed in since the
     reload; a select only once the saved option exists, so a list still loading is never blanked) */
  var touched = [];
  function mark(e) { if (e.isTrusted && e.target && touched.indexOf(e.target) < 0) touched.push(e.target); }
  function restoreFields() {
    if (!snap || !snap.fields || !snap.fields.length) return;
    document.addEventListener('input', mark, true);
    document.addEventListener('change', mark, true);
    var pending = snap.fields.slice(), until = Date.now() + 20000, mo = null, t = 0;
    function done() {
      if (mo) { mo.disconnect(); mo = null; }
      document.removeEventListener('input', mark, true);
      document.removeEventListener('change', mark, true);
      touched = [];
    }
    function apply() {
      t = 0;
      pending = pending.filter(function (f) {
        var el = null, v = f[1];
        try { el = document.querySelector(f[0]); } catch (e) { return false; }
        if (!el) return true;
        if (el === document.activeElement || touched.indexOf(el) >= 0) return false;
        if (typeof v === 'boolean') {
          if (el.checked === v) return false;
          el.checked = v;
        } else {
          if (el.value === v) return false;
          if (el.tagName === 'SELECT' && ![].some.call(el.options, function (o) { return o.value === v; })) return true;
          el.value = v;
        }
        el.dispatchEvent(new Event('input', {bubbles: true}));
        el.dispatchEvent(new Event('change', {bubbles: true}));
        return false;
      });
      if (!pending.length || Date.now() > until) done();
    }
    apply();
    if (pending.length && window.MutationObserver) {
      mo = new MutationObserver(function () { if (!t) t = setTimeout(apply, 120); });
      mo.observe(document.documentElement, {childList: true, subtree: true});
      setTimeout(done, 20500);
    } else done();
  }
  if (snap && snap.hash && location.hash !== snap.hash) {
    try { history.replaceState(history.state, '', snap.hash); } catch (e) { /* the address stays as loaded */ }
  }

  /* ---- the notice */
  var CSS_TEXT =
    '#scout-bn{position:fixed;left:16px;right:16px;bottom:16px;z-index:2147483000;margin:0 auto;max-width:480px;box-sizing:border-box;' +
    'display:flex;align-items:center;gap:10px;padding:10px 10px 10px 14px;background:#15181d;color:#f4f6fb;border:1px solid #2c3442;' +
    'border-radius:12px;box-shadow:0 8px 28px rgba(0,0,0,.45);font:500 14px/1.35 system-ui,-apple-system,"Segoe UI",sans-serif}' +
    '#scout-bn[hidden]{display:none}#scout-bn p{margin:0;flex:1;min-width:0}' +
    '#scout-bn button{font:inherit;cursor:pointer;border-radius:8px;min-height:40px}' +
    '#scout-bn .bn-go{padding:0 16px;border:0;background:#3b6cff;color:#fff;font-weight:600}' +
    '#scout-bn .bn-x{width:40px;padding:0;border:1px solid #2c3442;background:transparent;color:#b9c2d0;font-size:18px;line-height:1}' +
    '#scout-bn button:focus-visible{outline:2px solid #9db5ff;outline-offset:2px}#scout-bn .bn-go:hover{background:#2f5cf0}' +
    '@media (prefers-reduced-motion:no-preference){#scout-bn{animation:scout-bn-in .22s ease-out}}' +
    '@keyframes scout-bn-in{from{opacity:0;transform:translateY(8px)}to{opacity:1;transform:none}}' +
    '@media (max-width:520px){#scout-bn{font-size:13px;left:12px;right:12px}}';

  /* the space fixed / sticky bars take at the bottom (phone nav, slip bar): the notice sits above them; a tall sheet or a page-wide
     overlay is not a bar - with a tall sheet open the notice moves under the top bars instead */
  function layerOf(el, vh, fixedOnly) {                              /* the fixed (or sticky) layer el sits in, if not whole-screen */
    for (var n = el; n && n !== document.body && n !== document.documentElement; n = n.parentElement) {
      if (n === box) return null;
      var p = getComputedStyle(n).position;
      if (p !== 'fixed' && (fixedOnly || p !== 'sticky')) continue;
      return n.getBoundingClientRect().height >= vh * 0.9 ? null : n;
    }
    return null;
  }
  function bars() {
    var vh = window.innerHeight, vw = window.innerWidth, bottom = 0, top = 0;
    function scan(y, edge) {
      [8, vw / 2, vw - 8].forEach(function (x) {
        (document.elementsFromPoint ? document.elementsFromPoint(x, y) : []).forEach(function (el) {
          var n = layerOf(el, vh, false), r = n && n.getBoundingClientRect();
          if (!r) return;
          if (edge === 'b' && r.bottom >= vh - 3) bottom = Math.max(bottom, vh - r.top);
          if (edge === 't' && r.top <= 3) top = Math.max(top, r.bottom);
        });
      });
    }
    scan(vh - 3, 'b');
    if (bottom > vh * 0.45) { scan(3, 't'); return {top: Math.ceil(top) + 8}; }
    return {bottom: bottom ? Math.ceil(bottom) + 8 : 0};
  }
  /* in-flow content under the notice (a list's Previous / Next at the very end, with nothing left to scroll): the scroller it sits
     in gets the notice's height as extra bottom room while the notice shows, so the end can be scrolled clear of it. A small fixed
     bar is lifted over above instead; a whole-screen layer (the hub) is looked through to the scroller inside it. */
  var roomed = [];                                                     /* [element, its own inline padding-bottom, priority, base, room] */
  function clearRoom() {
    roomed.forEach(function (o) {
      var n = o[0];
      n.removeAttribute('data-scout-bn-room');
      n.style.removeProperty('padding-bottom');
      if (o[1]) n.style.setProperty('padding-bottom', o[1], o[2]);   /* the page's own inline value, as it was */
    });
    roomed = [];
  }
  function roomOf(n) { for (var i = 0; i < roomed.length; i++) if (roomed[i][0] === n) return roomed[i]; return null; }
  function scrollerOf(el, vh) {
    for (var n = el; n && n !== document.body && n !== document.documentElement; n = n.parentElement) {
      if (n === box) return null;
      var s = getComputedStyle(n);
      if (/(auto|scroll)/.test(s.overflowY) && n.clientHeight >= vh * 0.4) return n;
      if (s.position === 'fixed') return null;                       /* a fixed layer with no scroller of its own: nothing to extend */
    }
    return document.body;
  }
  function makeRoom(r) {
    var vh = window.innerHeight, want = [], seen = [];
    for (var x = r.left + 4; x < r.right; x += 24) {
      [r.top + 4, r.bottom - 4].forEach(function (y) {
        var list = document.elementsFromPoint ? document.elementsFromPoint(x, y) : [], el = null;
        for (var i = 0; i < list.length; i++) if (!box.contains(list[i])) { el = list[i]; break; }   /* the topmost thing under it */
        if (!el || seen.indexOf(el) >= 0) return;
        seen.push(el);
        if (layerOf(el, vh, true)) return;                           /* a bar: place() already sits above it */
        var n = scrollerOf(el, vh);
        if (n && want.indexOf(n) < 0) want.push(n);
      });
    }
    want.forEach(function (n) {
      var bottom = n === document.body ? vh : Math.min(n.getBoundingClientRect().bottom, vh);
      var room = Math.ceil(bottom - r.top + 8), o = roomOf(n);
      if (room <= 0 || (o && room <= o[4])) return;                  /* only ever grows while showing: no scroll jump */
      if (!o) {
        o = [n, n.style.getPropertyValue('padding-bottom'), n.style.getPropertyPriority('padding-bottom'),
             parseFloat(getComputedStyle(n).paddingBottom) || 0, 0];
        n.setAttribute('data-scout-bn-room', '');
        roomed.push(o);
      }
      o[4] = room;
      n.style.setProperty('padding-bottom', (o[3] + room) + 'px', 'important');   /* its own padding + the notice's room */
    });
  }
  var GAP = 8;                                                         /* clear space kept between the notice and a fixed control */
  /* the notice's own box as laid out: while the entrance animation runs it is drawn up to 8 px low (translateY), and a box measured
     then sat flush on the Slip tray instead of GAP clear of it (review 2026-11-30) */
  function boxRect() {
    var r = box.getBoundingClientRect(), dy = 0, t = getComputedStyle(box).transform, m = t && /matrix(3d)?\(([^)]*)\)/.exec(t);
    if (m) dy = parseFloat(m[2].split(',')[m[1] ? 13 : 5]) || 0;
    return {left: r.left, right: r.right, top: r.top - dy, bottom: r.bottom - dy, width: r.width, height: r.height};
  }
  var CONTROLS = 'a[href],button,input,select,textarea,[role=button],[role=tab]';
  function shown(el, tap) {                                         /* drawn (and, for a control, tappable) */
    var s = getComputedStyle(el);
    return s.visibility !== 'hidden' && s.opacity !== '0' && !(tap && s.pointerEvents === 'none');
  }
  function place() {
    if (!box || box.hidden) return;
    var b = bars(), vh = window.innerHeight, bottom = b.bottom;
    if (b.top != null) { box.style.top = b.top + 'px'; box.style.bottom = 'auto'; return; }
    box.style.top = 'auto';
    function put() { box.style.bottom = bottom ? bottom + 'px' : 'calc(16px + env(safe-area-inset-bottom, 0px))'; }
    /* then clear any other fixed layer's controls it would cover (a toast's Undo, the Slip tray, Back to top): every control's box
       against the notice's box plus the GAP under it, so a control of any size anywhere under it is found whatever the notice's
       height (a phone's larger text makes it taller: review 2026-11-30); fixed layers themselves do not move with the notice, so
       the controls are measured once per placement */
    var ctl = [], list = document.querySelectorAll(CONTROLS), layerAt = [];
    for (var i = 0; i < list.length; i++) {
      if (box.contains(list[i])) continue;
      var c = list[i].getBoundingClientRect();
      if (c.width && c.height && c.bottom > 0 && c.top < vh) ctl.push([list[i], c]);
    }
    function layerTop(el) {                                            /* the top of the visible fixed layer el is drawn in, or null */
      for (var j = 0; j < layerAt.length; j++) if (layerAt[j][0] === el) return layerAt[j][1];
      var n = layerOf(el, vh, true), top = null;
      if (n && shown(el, true) && shown(n)) top = n.getBoundingClientRect().top;
      layerAt.push([el, top]);
      return top;
    }
    for (var k = 0; k < 6; k++) {
      put();
      var r = boxRect(), lift = 0, xs = [];
      ctl.forEach(function (o) {
        var c = o[1];
        if (c.left >= r.right || c.right <= r.left || c.top >= r.bottom + GAP || c.bottom <= r.top) return;
        var top = layerTop(o[0]);
        if (top != null) lift = Math.max(lift, r.bottom + GAP - top);
      });
      /* other fixed content that is not a control (a toast's text): point rows across the box and the GAP under it */
      for (var x0 = r.left + 4; x0 < r.right; x0 += 16) xs.push(x0);
      xs.forEach(function (x) {
        [r.top + 4, r.top + r.height / 2, r.bottom - 1, r.bottom + GAP - 1].forEach(function (y) {
          (document.elementsFromPoint ? document.elementsFromPoint(x, y) : []).forEach(function (el) {
            var n = box.contains(el) ? null : layerOf(el, vh, true);
            if (n) lift = Math.max(lift, r.bottom + GAP - n.getBoundingClientRect().top);
          });
        });
      });
      if (lift <= 0) break;
      var next = Math.ceil(vh - r.bottom + lift);
      if (next > vh * 0.6) break;                                      /* no room above: it stays where it was (it can be dismissed) */
      bottom = next;
    }
    put();
    try { makeRoom(boxRect()); } catch (e) { /* the notice still shows; it can be dismissed */ }
  }
  function build() {
    if (box) return box;
    var st = document.createElement('style');
    st.id = 'scout-bn-style';
    st.textContent = CSS_TEXT;
    document.head.appendChild(st);
    box = document.createElement('div');
    box.id = 'scout-bn';
    box.setAttribute('role', 'status');
    box.setAttribute('aria-live', 'polite');
    box.hidden = true;
    box.innerHTML = '<p>The Grader was updated. Refresh to get the latest version.</p>' +
      '<button type="button" class="bn-go">Refresh</button><button type="button" class="bn-x" aria-label="Dismiss">\u00d7</button>';
    box.querySelector('.bn-go').addEventListener('click', refresh);
    box.querySelector('.bn-x').addEventListener('click', function () {
      ls(function (s) { s.setItem(SEEN, latest); });
      box.hidden = true;
      clearRoom();
    });
    document.body.appendChild(box);
    window.addEventListener('resize', place, {passive: true});
    window.addEventListener('hashchange', function () { setTimeout(place, 350); });    /* a new view: its own scroller */
    document.addEventListener('click', function () { setTimeout(place, 350); }, true);   /* a bar or sheet opened by a tap */
    /* a fixed control that only shows once the page is scrolled (the classic page's Back to top, after 600 px) was never there when
       the notice was placed (CI 2026-11-30): placed again shortly after a scroll (any scroller), at most every 150 ms, and always
       once after the last scroll event, so the page's own scroll handlers have shown or hidden their controls first */
    var due = 0, last = 0;
    document.addEventListener('scroll', function () {
      if (due || !box || box.hidden) return;
      due = setTimeout(function () { due = 0; last = Date.now(); place(); }, Math.max(50, 150 - (Date.now() - last)));
    }, {capture: true, passive: true});
    return box;
  }
  function show() {
    if (!document.body) { document.addEventListener('DOMContentLoaded', show); return; }
    if (!latest || ls(function (s) { return s.getItem(SEEN); }) === latest) return;
    build();
    box.setAttribute('data-build', latest);
    if (box.hidden) { box.hidden = false; place(); }
  }
  var asking = false, old = {};
  function found(b) {
    if (!BASE || !b || b === BASE || b === latest || asking || Date.now() - (old[b] || 0) < 60000) return;
    asking = true;
    nativeFetch.call(window, '/scout-ui.css', {method: 'HEAD', cache: 'no-store', credentials: 'same-origin'}).then(function (r) {
      asking = false;
      var now = r.ok && r.headers.get('X-Scout-Build');
      if (!now) return;                                                /* no clear answer: the next read that differs asks again */
      if (now !== b) old[b] = Date.now();
      if (now === BASE || now === latest) return;
      latest = now;
      show();
    }).catch(function () { asking = false; });
  }
  function look(r) {
    try {
      if (r && r.type === 'basic') found(r.headers.get('X-Scout-Build'));
    } catch (e) { /* a header read never breaks the page */ }
  }

  /* ---- watch the answers the page already asks for (the same promise goes back: nothing is read from the body) */
  if (BASE && typeof nativeFetch === 'function') {
    window.fetch = function () {
      var p = nativeFetch.apply(window, arguments);
      try { p.then(look, function () {}); } catch (e) { /* not a promise */ }
      return p;
    };
    window.addEventListener('error', function (e) {
      var t = e.target, u = t && (t.tagName === 'SCRIPT' ? t.src : t.tagName === 'LINK' && /stylesheet/i.test(t.rel || '') ? t.href : '');
      if (!u) return;
      try { if (new URL(u, location.href).origin !== location.origin) return; } catch (x) { return; }
      assetFailed();
      again(t);
    }, true);
    window.addEventListener('load', function () {                       /* a sheet above this script can fail before it listens */
      [].forEach.call(document.querySelectorAll('link[rel="stylesheet"][href^="/"]'), function (l) { if (!l.sheet && l.isConnected) again(l); });
    });
    /* a lazily loaded module (import('/upgrade/hub.js'), import('/upgrade/ev.js')) fires no 'error' event: the pages' own catch calls
       scoutBuild.assetFailed(); one nobody caught is seen here by its message */
    window.addEventListener('unhandledrejection', function (e) {
      var m = e && e.reason && (e.reason.message || String(e.reason));
      if (m && /dynamically imported module|Importing a module script failed|module script/i.test(m)) assetFailed();
    });
  }
  /* qol-1223: the app's own script or style sheet lost once (a tunnel, a lift) left a broken or an old page for the whole visit. It is
     asked for once more under a fresh address; still missing = one line and a Reload button, never a half-drawn page. The iPhone app's
     first frame (#af-first) reloads itself, so there only the second request is made. */
  var APP_FILE = /^\/(?:upgrade\/(?:upgrade|hub|hub-plus)\.(?:js|css)|v3\/member\.(?:js|css))$/;
  function again(el) {
    var js = el.tagName === 'SCRIPT', u = new URL(js ? el.src : el.href, location.href);
    if (!APP_FILE.test(u.pathname) || el.getAttribute('data-again')) return;
    el.setAttribute('data-again', '1');
    if (u.searchParams.get('r')) return lost();
    u.searchParams.set('r', Date.now().toString(36));
    var n = document.createElement(js ? 'script' : 'link'), at = el.attributes;
    for (var i = 0; i < at.length; i++) if (!/^(?:src|href|data-again|defer|async|onload|onerror|media)$/.test(at[i].name)) n.setAttribute(at[i].name, at[i].value);
    n[js ? 'src' : 'href'] = u.pathname + u.search;
    setTimeout(function () { if (el.parentNode) el.parentNode.insertBefore(n, el.nextSibling); }, 700);
  }
  function lost() {
    if (window.scoutClassic || document.getElementById('af-first') || document.getElementById('u-boot-note') || !document.body) return;
    var mode = document.documentElement.getAttribute('data-theme'), light = mode ? mode === 'light' : window.matchMedia('(prefers-color-scheme: light)').matches;
    var b = document.createElement('div');
    b.id = 'u-boot-note';
    b.setAttribute('role', 'status');
    b.style.cssText = 'position:fixed;inset:0;z-index:2147483601;visibility:visible;display:grid;place-content:center;justify-items:center;gap:16px;padding:24px;text-align:center;font:500 16px/1.45 Inter,system-ui,sans-serif;' + (light ? 'background:#f6f7f9;color:#0e1320' : 'background:#0c0e11;color:#f3f5f7');
    b.innerHTML = '<p style="margin:0">The app did not load.</p><button type="button" style="min-height:44px;padding:0 22px;border:0;border-radius:12px;font:600 15px/1 Inter,system-ui,sans-serif;cursor:pointer;' + (light ? 'background:#0e1320;color:#fff' : 'background:#f3f5f7;color:#0c0e11') + '">Reload</button>';
    b.querySelector('button').onclick = refresh;
    document.body.appendChild(b);
    window.addEventListener('online', refresh, {once: true});
  }
  function assetFailed() {                                              /* one check per page, only after a failed asset */
    if (!BASE || probed || typeof window.fetch !== 'function') return;
    probed = true;
    try { window.fetch('/scout-ui.css', {cache: 'no-cache', credentials: 'same-origin'}).catch(function () {}); } catch (e) { /* none */ }
  }

  window.scoutBuild = {
    base: BASE,
    latest: function () { return latest; },
    onBeforeRefresh: function (fn) { if (typeof fn === 'function') hooks.push(fn); },
    takeDraft: takeDraft,
    assetFailed: assetFailed,
    saveDrafts: saveDrafts,
    refresh: refresh
  };
  if (document.readyState === 'loading') document.addEventListener('DOMContentLoaded', restoreFields);
  else restoreFields();
})();
