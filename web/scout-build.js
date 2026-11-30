/* New-version notice for open tabs (owner point 6, 2026-11-30). server.build_stamp puts this script inline in the <head> of every
   member page, after <meta name="scout-build" content="<deployed commit>">; it is never served on its own and it adds no request.

   - Every same-origin fetch answer carries X-Scout-Build (server.Handler._write_response, 304s included). An answer whose build
     differs from the page's shows one small notice: "The Grader was updated. Refresh to get the latest version." + Refresh.
     No new request and no timer: the page's own reads carry the header. A missing header (another origin, a proxy error) says nothing.
   - Never reloads by itself, never moves focus, never opens a dialog. Dismissed once per build (localStorage, per browser).
   - Refresh first writes a one-shot draft copy to sessionStorage: changed form fields (search boxes, filters, studio / stake inputs,
     My Picks forms) plus whatever the pages hand in through scoutBuild.onBeforeRefresh(save => save(key, value)). The reload keeps
     the address and its #route; after it the fields are put back once they render (only into fields still at their default) and
     the pages read their own part with scoutBuild.takeDraft(key). Slips the pages already keep in localStorage are left alone.
   - A same-origin script or stylesheet that fails to load triggers one small check (/scout-ui.css); a new build there shows the
     same notice instead of leaving a broken screen unexplained. */
(function () {
  'use strict';
  if (window.scoutBuild) return;
  var SNAP = 'scout.build.drafts', SEEN = 'scout.build.dismissed', MAX_AGE = 10 * 60 * 1000;
  var meta = document.querySelector('meta[name="scout-build"]');
  var BASE = (meta && meta.getAttribute('content')) || '';
  var hooks = [], snap = null, latest = '', box = null, probed = false;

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
    return '';
  }
  function isDefault(el) {
    if (el.type === 'checkbox' || el.type === 'radio') return el.checked === el.defaultChecked;
    if (el.tagName === 'SELECT') {
      var o = el.options, def = el.multiple ? -1 : 0, i;
      for (i = 0; i < o.length; i++) if (o[i].defaultSelected) { def = i; if (!el.multiple) break; }
      if (!el.multiple) return el.selectedIndex === def;
      for (i = 0; i < o.length; i++) if (o[i].selected !== o[i].defaultSelected) return false;
      return true;
    }
    return el.value === el.defaultValue;
  }
  function collect() {
    var out = [], list = document.querySelectorAll('input,textarea,select');
    for (var i = 0; i < list.length && out.length < 200; i++) {
      var el = list[i];
      if (SKIP.test(el.type || '') || el.multiple || el.disabled || el.readOnly || el.closest('[data-no-draft]') || isDefault(el)) continue;
      if (/one-time-code|cc-/.test(el.getAttribute('autocomplete') || '')) continue;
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

  function refresh() {
    saveDrafts();
    location.reload();
  }

  /* ---- put the changed fields back as they render (at most 20 s; each field once, only while it is still at its default) */
  function restoreFields() {
    if (!snap || !snap.fields || !snap.fields.length) return;
    var pending = snap.fields.slice(), until = Date.now() + 20000, mo = null, t = 0;
    function apply() {
      t = 0;
      pending = pending.filter(function (f) {
        var el = null;
        try { el = document.querySelector(f[0]); } catch (e) { return false; }
        if (!el) return true;
        if (el === document.activeElement || !isDefault(el)) return false;   /* the member (or the page) already set it */
        if (typeof f[1] === 'boolean') el.checked = f[1]; else el.value = f[1];
        el.dispatchEvent(new Event('input', {bubbles: true}));
        el.dispatchEvent(new Event('change', {bubbles: true}));
        return false;
      });
      if ((!pending.length || Date.now() > until) && mo) { mo.disconnect(); mo = null; }
    }
    apply();
    if (pending.length && window.MutationObserver) {
      mo = new MutationObserver(function () { if (!t) t = setTimeout(apply, 120); });
      mo.observe(document.documentElement, {childList: true, subtree: true});
      setTimeout(function () { if (mo) { mo.disconnect(); mo = null; } }, 20500);
    }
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
  function bars() {
    var vh = window.innerHeight, vw = window.innerWidth, bottom = 0, top = 0, seen = [];
    function scan(y, edge) {
      [8, vw / 2, vw - 8].forEach(function (x) {
        var hit = document.elementsFromPoint ? document.elementsFromPoint(x, y) : [];
        hit.forEach(function (el) {
          for (var n = el; n && n !== document.body && n !== document.documentElement; n = n.parentElement) {
            if (n === box || seen.indexOf(n) >= 0) return;
            var p = getComputedStyle(n).position;
            if (p !== 'fixed' && p !== 'sticky') continue;
            seen.push(n);
            var r = n.getBoundingClientRect();
            if (r.height >= vh * 0.9) return;                              /* a whole-screen layer, not a bar */
            if (edge === 'b' && r.bottom >= vh - 3) bottom = Math.max(bottom, vh - r.top);
            if (edge === 't' && r.top <= 3) top = Math.max(top, r.bottom);
            return;
          }
        });
      });
    }
    scan(vh - 3, 'b');
    if (bottom > vh * 0.45) { scan(3, 't'); return {top: Math.ceil(top) + 8}; }
    return {bottom: Math.ceil(bottom) + (bottom ? 8 : 16)};
  }
  function place() {
    if (!box || box.hidden) return;
    var b = bars();
    box.style.top = b.top != null ? b.top + 'px' : 'auto';
    box.style.bottom = b.bottom != null ? 'calc(' + b.bottom + 'px + env(safe-area-inset-bottom, 0px))' : 'auto';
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
    });
    document.body.appendChild(box);
    window.addEventListener('resize', place, {passive: true});
    document.addEventListener('click', function () { setTimeout(place, 350); }, true);   /* a bar or sheet opened by a tap */
    return box;
  }
  function show() {
    if (!document.body) { document.addEventListener('DOMContentLoaded', show); return; }
    if (!latest || ls(function (s) { return s.getItem(SEEN); }) === latest) return;
    build();
    box.setAttribute('data-build', latest);
    if (box.hidden) { box.hidden = false; place(); }
  }
  function found(b) {
    if (!BASE || !b || b === BASE || b === latest) return;
    latest = b;
    show();
  }
  function look(r) {
    try {
      if (r && r.type === 'basic') found(r.headers.get('X-Scout-Build'));
    } catch (e) { /* a header read never breaks the page */ }
  }

  /* ---- watch the answers the page already asks for (the same promise goes back: nothing is read from the body) */
  var nativeFetch = window.fetch;
  if (BASE && typeof nativeFetch === 'function') {
    window.fetch = function () {
      var p = nativeFetch.apply(window, arguments);
      try { p.then(look, function () {}); } catch (e) { /* not a promise */ }
      return p;
    };
    window.addEventListener('error', function (e) {
      var t = e.target, u = t && (t.tagName === 'SCRIPT' ? t.src : t.tagName === 'LINK' && /stylesheet/i.test(t.rel || '') ? t.href : '');
      if (!u || probed) return;
      try { if (new URL(u, location.href).origin !== location.origin) return; } catch (x) { return; }
      probed = true;                                                    /* one check per page, only after a failed asset */
      window.fetch('/scout-ui.css', {cache: 'no-cache', credentials: 'same-origin'}).catch(function () {});
    }, true);
  }

  window.scoutBuild = {
    base: BASE,
    latest: function () { return latest; },
    onBeforeRefresh: function (fn) { if (typeof fn === 'function') hooks.push(fn); },
    takeDraft: takeDraft,
    saveDrafts: saveDrafts,
    refresh: refresh
  };
  if (document.readyState === 'loading') document.addEventListener('DOMContentLoaded', restoreFields);
  else restoreFields();
})();
