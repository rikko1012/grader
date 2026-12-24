/* app-like.js (applike-1223, owner: "make sure the app behaves like a app and not like a site"): what still gave the site away inside the
   installed app. Runs only under html[data-app-feel]; SCOUT_APP_LIKE=0 leaves this file and app-like.css out. It draws nothing.
     1. loaded again where it was: an iPhone takes the page of an app in the background away and loads it again. The page, the row at the
        top of the list and the open card are back (sessionStorage "scout-app-spot": this phone, this visit)
     2. no zoom: not by a double tap, not by two fingers, not by a field that is pressed
     3. our own pages open in the app, never in a browser beside it
     4. a page the phone kept as it was (Terms and back) reads its lines again when they are old */
(function () {
  'use strict';
  var W = window, D = document, root = D.documentElement, V = W.ScoutV3;
  if (!V || !root.hasAttribute('data-app-feel')) return;
  function $(id) { return D.getElementById(id); }

  /* ---------------------------------------------------------------- 2. no zoom */
  var vp = D.querySelector('meta[name="viewport"]');
  if (vp && !/user-scalable/.test(vp.content)) vp.content = vp.content.replace(/,\s*maximum-scale=[\d.]+/, '') + ', maximum-scale=1, user-scalable=no';
  ['gesturestart', 'gesturechange'].forEach(function (t) { D.addEventListener(t, function (e) { if (e.cancelable) e.preventDefault(); }, {passive: false}); });

  /* ---------------------------------------------------------------- 3. our own pages */
  W.addEventListener('click', function (e) {
    var a = e.target.closest && e.target.closest('a[target]');
    if (a && a.origin === location.origin) a.removeAttribute('target');
  }, true);

  /* ---------------------------------------------------------------- 1. loaded again where it was */
  var SPOT = 'scout-app-spot', OLD = 6 * 3600000, hub = null, list = null, bringing = false;
  function page() { for (var n = list && list.firstElementChild; n; n = n.nextElementSibling) if (/^hub-[a-z]+-section$/.test(n.id) && !n.hidden) return n; return null; }
  function rowAt() {
    var top = list.getBoundingClientRect().top, rows = D.querySelectorAll('#hub-rows>tr[data-record]');
    for (var i = 0; i < rows.length; i++) { var r = rows[i].getBoundingClientRect(); if (r.height && r.bottom > top + 1) return [rows[i].dataset.record, Math.round(r.top - top)]; }
    return null;
  }
  function note() {
    var sec = hub && !hub.hidden && page(), card = $('hub-card'), detail = $('hub-detail');
    if (!sec || bringing) return;
    try {
      sessionStorage.setItem(SPOT, JSON.stringify({hash: location.hash, sec: sec.id, y: Math.max(0, list.scrollTop - sec.offsetTop), row: sec.id === 'hub-board-section' && list.scrollTop > 0 ? rowAt() : null,
        card: card && !card.hidden && detail && detail.dataset.id || '', at: Date.now()}));
    } catch (e) { /* storage blocked: it opens at the top */ }
  }
  D.addEventListener('visibilitychange', function () { if (D.hidden) note(); });
  W.addEventListener('pagehide', note);
  function again() {
    var how = performance.getEntriesByType && performance.getEntriesByType('navigation')[0], s = null;
    if (!how || !/^(?:reload|back_forward)$/.test(how.type)) return;
    try { s = JSON.parse(sessionStorage.getItem(SPOT) || 'null'); } catch (e) { return; }
    if (!s || typeof s !== 'object' || s.hash !== location.hash || !(Date.now() - s.at < OLD) || !(s.y > 0 || s.card)) return;
    var seen = null, t = 0, carded = !s.card, placed = !(s.y > 0), stops = ['touchstart', 'pointerdown', 'keydown', 'popstate', 'hashchange'];
    bringing = true;
    function stop() {
      if (!bringing) return;
      bringing = false; clearTimeout(t); seen.disconnect();
      stops.forEach(function (k) { W.removeEventListener(k, stop, true); });
    }
    /* before the first picture of the rows (a MutationObserver runs before it); a page that still fills takes its place once it is long enough */
    function set() {
      var sec = page(), n;
      if (!bringing || !sec || sec.id !== s.sec) return;
      if (sec.id === 'hub-board-section' && !D.querySelector('#hub-rows>tr[data-record]')) return;
      if (!placed) {
        n = s.row && D.querySelector('#hub-rows>tr[data-record="' + CSS.escape(String(s.row[0])) + '"]');
        var y = n ? list.scrollTop + n.getBoundingClientRect().top - list.getBoundingClientRect().top - s.row[1] : s.y + sec.offsetTop;
        if (y > list.scrollHeight - list.clientHeight + 1) return;
        list.scrollTop = y; placed = true;
      }
      if (!carded) {
        n = D.querySelector('#hub-rows .h-player[data-id="' + CSS.escape(String(s.card)) + '"]');
        carded = true;
        if (n) setTimeout(function () { n = D.querySelector('#hub-rows .h-player[data-id="' + CSS.escape(String(s.card)) + '"]'); if (n && $('hub-card').hidden) n.click(); }, 0);
      }
      stop();
    }
    seen = new MutationObserver(set);
    seen.observe(list, {childList: true, subtree: true, attributes: true, attributeFilter: ['hidden']});
    stops.forEach(function (k) { W.addEventListener(k, stop, true); });
    t = setTimeout(stop, 12000);
    set();
  }
  V.onHub(function (h) { hub = h; list = $('hub-center'); if (list) again(); });

  /* ---------------------------------------------------------------- 4. kept as it was */
  var left = 0;
  W.addEventListener('pagehide', function () { left = Date.now(); });
  W.addEventListener('pageshow', function (e) {
    var b = hub && !hub.hidden && hub.querySelector('.h-refresh[data-hub="refresh"]');
    if (e.persisted && b && !b.disabled && Date.now() - left > 60000) b.click();
  });
})();
