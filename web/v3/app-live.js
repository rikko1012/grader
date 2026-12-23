/* app-live.js (app-native-1223): what the installed app remembers and how it stays current. Runs only under html[data-app-feel]
   (ui_v3.APP_MARK: the iPhone app, or a page opened from the home screen). It reads what the page shows and presses the page's own
   controls; it makes no request of its own and changes no number.
     1. the last sport, app and tab are kept on this phone (app-open.js brings them back)
   The first frame (app-first.html, only in the iPhone app's own page) goes when this file, the last of the bundle, has run. */
(function () {
  'use strict';
  var W = window, D = document, root = D.documentElement, V = W.ScoutV3;
  if (!V || !root.hasAttribute('data-app-feel')) return;
  function $(id) { return D.getElementById(id); }

  /* ---------------------------------------------------------------- 1. the last place */
  var PLACE = 'scout-app-place', kept = null, due = 0;
  function pressed(q, a) { var n = D.querySelector(q); return n ? n.getAttribute(a) || '' : ''; }
  function place() {
    var hub = $('u-hub'), tab = pressed('.sc-v3-tabs [data-v3-nav][aria-current="page"]', 'data-v3-nav');
    if (!hub || hub.hidden || !/^(?:board|slips|edge|picks)$/.test(tab)) return null;       /* a page out of More is a visit, not a place to open on */
    var p = {at: tab}, m = /[?&]sport=([a-z0-9]+)/.exec(location.hash);
    if (tab === 'edge') p.at = pressed('.sc-v3-edge [data-v3-edge][aria-current]', 'data-v3-edge') || (/^#\/(ev|arb|books)\b/.exec(location.hash) || [])[1] || 'ev';
    if (tab === 'slips') p.sub = pressed('#hub-studio-section .h-studio-tabs [aria-selected="true"]', 'data-id');
    var on = D.querySelector('#hub-sports [data-id][aria-pressed="true"]');
    p.sport = on ? on.getAttribute('data-id') : m && m[1] || kept && kept.sport || '';
    p.name = on && on.firstChild ? (on.firstChild.nodeValue || '').trim() : kept && kept.sport === p.sport && kept.name || '';
    p.tint = (root.dataset.theme || (W.matchMedia('(prefers-color-scheme:light)').matches ? 'light' : 'dark')) + getComputedStyle(root).getPropertyValue('--sc-accent').trim();
    p.form = !!D.querySelector('#hub-board-section[data-rx-mode="form"]');
    try {
      for (var i = 0; i < sessionStorage.length; i++) {
        var k = sessionStorage.key(i);
        if (/^scout-board-state:/.test(k)) { p.key = k; p.book = (JSON.parse(sessionStorage.getItem(k)) || {}).book || 'all'; }
      }
    } catch (e) { /* storage blocked: the app opens on the board */ }
    return p;
  }
  function keep() {
    clearTimeout(due); due = 0;
    var p = place(), s = p && JSON.stringify(p);
    if (!p || kept && s === JSON.stringify(kept)) return;
    kept = p;
    try { localStorage.setItem(PLACE, s); } catch (e) { /* storage blocked */ }
  }
  function soon() { if (!due) due = setTimeout(keep, 350); }
  V.onHub(function (hub) {
    hub.addEventListener('click', soon);
    [].forEach.call(D.querySelectorAll('.sc-v3-bar,.sc-v3-tabs'), function (n) { n.addEventListener('click', soon); });
    W.addEventListener('hashchange', soon);
    W.addEventListener('popstate', soon);
    W.addEventListener('pagehide', keep);
    D.addEventListener('visibilitychange', function () { if (D.hidden) keep(); });
    back();
  });
  /* what the address cannot say: the Form view is one more press on the board. (A sport that is out of season or an app that lists nothing
     today is the hub's own business: it opens on All.) */
  function back() {
    var p = W.scoutAppPlace;
    W.scoutAppPlace = null;
    if (!p || p.form !== true || p.at !== 'board') return;
    var t = 0, mine = setInterval(look, 60);
    function stop() { clearInterval(mine); ['pointerdown', 'keydown'].forEach(function (k) { W.removeEventListener(k, stop, true); }); }
    function look() {
      var b = D.querySelector('#hub-board-section .rx-tabs [data-rid="form"]');
      if (b) b.click();
      if (b || ++t > 200) stop();
    }
    ['pointerdown', 'keydown'].forEach(function (k) { W.addEventListener(k, stop, true); });      /* the member is choosing: nothing else moves */
    look();
  }

  if (W.scoutFirstLook) W.scoutFirstLook();
})();
