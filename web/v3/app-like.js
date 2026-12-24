/* app-like.js (applike-1223, owner: "make sure the app behaves like a app and not like a site"): what still gave the site away inside the
   installed app. Runs only under html[data-app-feel]; SCOUT_APP_LIKE=0 leaves this file and app-like.css out. It draws nothing.
     1. loaded again where it was: an iPhone takes the page of an app in the background away and loads it again. The page, the board's page,
        the row at the top of the list and the open card are back (sessionStorage "scout-app-spot": this phone, this visit)
     2. no zoom: not by a double tap, not by two fingers, not by a field that is pressed
     3. Terms, Privacy, Contact and the Public Record open as a sheet over the page that is there, without a new page being loaded; any
        other page of ours opens in the app, never in a browser beside it
     5. Props, Form and Community each stand where they were left, and so do the tabs of Slips (app-feel.js)
     4. a page the phone kept as it was (Terms and back) reads its lines again when they are old */
(function () {
  'use strict';
  var W = window, D = document, root = D.documentElement, V = W.ScoutV3;
  if (!V || !root.hasAttribute('data-app-feel')) return;
  function $(id) { return D.getElementById(id); }
  var P = window.AppPlace = V.place = {};          /* the installed app keeps places: upgrade-hub.js (the tab of Slips; it adds page() and go() of the board) and app-feel.js read it */

  /* ---------------------------------------------------------------- 2. no zoom */
  var vp = D.querySelector('meta[name="viewport"]');
  if (vp && !/user-scalable/.test(vp.content)) vp.content = vp.content.replace(/,\s*maximum-scale=[\d.]+/, '') + ', maximum-scale=1, user-scalable=no';
  ['gesturestart', 'gesturechange'].forEach(function (t) { D.addEventListener(t, function (e) { if (e.cancelable) e.preventDefault(); }, {passive: false}); });

  /* ---------------------------------------------------------------- 3. our own pages */
  /* (the reviews are typed into: the keyboard's room is made for fields of this page only, so they stay a page) */
  var OWN = {'/terms': 'Terms of Service', '/privacy': 'Privacy Policy', '/contact': 'Contact', '/record': 'Public Record'}, box = null, came = 0;
  W.addEventListener('click', function (e) {
    var a = e.target.closest && e.target.closest('a[href]');
    if (!a || a.origin !== location.origin || e.ctrlKey || e.metaKey) return;
    if (a.target) a.removeAttribute('target');
    if (!OWN[a.pathname] || !W.HTMLDialogElement || !hub || hub.hidden) return;
    e.preventDefault();
    var to = a.pathname + a.search + a.hash;
    setTimeout(function () { sheet(to); }, 0);                /* after the page's own close of More */
  }, true);
  function sheet(to) {
    if (!box) {
      box = D.createElement('dialog');
      box.className = 'rx-sheet u-dialog al-page';
      box.setAttribute('aria-labelledby', 'al-title');
      box.innerHTML = '<div class="rx-x"><button type="button" data-rx="close" aria-label="Close"><svg width="20" height="20" viewBox="0 0 24 24" aria-hidden="true" fill="none" stroke="currentColor" stroke-width="1.8" stroke-linecap="round" stroke-linejoin="round"><path d="M6 6l12 12M18 6L6 18"/></svg></button></div>' +
        '<div class="al-head"><h2 id="al-title"></h2></div><p class="al-wait" role="status"></p>';
      box.addEventListener('click', function (e) {
        if (e.target === box || e.target.closest('[data-rx="close"]')) box.close();
        else if (e.target.closest('[data-al="again"]')) sheet(box.__to);
      });
      box.addEventListener('close', function () { clearTimeout(came); var f = box.querySelector('iframe'); if (f) f.remove(); });
      D.body.appendChild(box);
    }
    var old = box.querySelector('iframe'), f = D.createElement('iframe'), name = OWN[to.split(/[?#]/)[0]];
    if (old) old.remove();
    box.__to = to;
    f.title = name;
    box.querySelector('h2').textContent = name;
    word('Loading');
    f.addEventListener('load', function () { ready(f); });
    clearTimeout(came);
    came = setTimeout(function () { if (!f.classList.contains('is-in')) lost(); }, 15000);
    f.src = to;
    box.appendChild(f);
    if (!box.open) box.showModal();
  }
  function word(t) { box.querySelector('.al-wait').textContent = t; }
  function lost() { box.querySelector('.al-wait').innerHTML = 'It did not load. <button type="button" data-al="again">Try again</button>'; }
  /* the sheet's own step back in the history first (qol-1223.js): both at once and the phone does only one */
  function away(to) { box.close(); setTimeout(function () { location.assign(to); }, 250); }
  function ready(f) {
    var d = null, w = f.contentWindow;
    try { d = f.contentDocument; } catch (e) { /* not a page of ours */ }
    if (d && w.location.href === 'about:blank') return;
    if (!d || !d.body || !OWN[w.location.pathname]) {
      if (navigator.onLine === false || V.offline) { lost(); return; }
      away(box.__to); return;        /* not allowed in a frame: a page of its own, as before */
    }
    clearTimeout(came);
    box.querySelector('h2').textContent = f.title = OWN[w.location.pathname];
    /* the page's own head (its logo, "Sign in", its name) stands in the sheet's */
    var s = d.createElement('style');
    s.textContent = 'main>header,main>h1,.skip{display:none!important}html,body{overscroll-behavior:contain;-webkit-touch-callout:none;-webkit-tap-highlight-color:transparent}main{padding-top:14px!important}';
    if ((root.dataset.theme || (W.matchMedia('(prefers-color-scheme:light)').matches ? 'light' : 'dark')) === 'light' && w.location.pathname !== '/record')
      s.textContent += ':root{color-scheme:light;background:#fff;color:#101828}p,li{color:#344054}a{color:#1d5fd0}.upd,footer{color:#5b6779}footer{border-color:#dde3ec}.box{background:#f3f6fb;border-color:#d3dcea;border-left-color:#2471ed}';
    d.head.appendChild(s);
    d.addEventListener('click', function (e) {
      var a = e.target.closest && e.target.closest('a[href]');
      if (!a) return;
      if (a.origin !== location.origin) { a.target = '_blank'; return; }      /* opened outside, by the app */
      e.preventDefault();
      /* a step inside the sheet is none of the app's: with one of its own in the history, Back would go a place too far */
      if (a.getAttribute('href').charAt(0) === '#') { var to = d.getElementById(a.hash.slice(1)); if (to) to.scrollIntoView(); return; }
      if (OWN[a.pathname]) { w.location.replace(a.href); return; }
      if (a.pathname === '/') box.close(); else away(a.href);
    }, true);
    word('');
    f.classList.add('is-in');
  }

  /* ---------------------------------------------------------------- 5. the views of the board */
  var views = {}, mode = '';
  function viewOf() { var s = $('hub-board-section'); return s && !s.hidden ? (s.getAttribute('data-rx-mode') || '') + '|' + (/[?&]sport=([a-z0-9]+)/.exec(location.hash) || [])[1] : ''; }
  W.addEventListener('click', function (e) {
    if (list && e.target.closest && e.target.closest('.rx-tabs [data-rid]')) { mode = viewOf(); if (mode) views[mode] = list.scrollTop; }
  }, true);
  function viewed() {
    var now = viewOf(), y = views[now], tries = 0;
    if (!mode || !now || now === mode) return;
    mode = '';
    if (!(y > 1)) return;
    (function put() {
      if (viewOf() !== now || tries && list.scrollTop > 1) return;            /* a finger was first */
      if (list.scrollHeight - list.clientHeight >= y) list.scrollTop = y; else if (tries++ < 20) requestAnimationFrame(put);
    })();
  }

  /* ---------------------------------------------------------------- 1. loaded again where it was */
  var SPOT = 'scout-app-spot', OLD = 6 * 3600000, hub = null, list = null, bringing = false, due = 0;
  function page() { for (var n = list && list.firstElementChild; n; n = n.nextElementSibling) if (/^hub-[a-z]+-section$/.test(n.id) && !n.hidden) return n; return null; }
  function rowAt() {
    var top = list.getBoundingClientRect().top, rows = D.querySelectorAll('#hub-rows>tr[data-record]');
    for (var i = 0; i < rows.length; i++) { var r = rows[i].getBoundingClientRect(); if (r.height && r.bottom > top + 1) return [rows[i].dataset.record, Math.round(r.top - top)]; }
    return null;
  }
  function note() {
    var sec = hub && !hub.hidden && page(), card = $('hub-card'), detail = $('hub-detail');
    if (!sec || bringing) return;
    var q = sec.id === 'hub-board-section' ? null : sec.querySelector('input[type="search"][id]');      /* (the board keeps its own) */
    try {
      sessionStorage.setItem(SPOT, JSON.stringify({hash: location.hash, sec: sec.id, page: P.page && sec.id === 'hub-board-section' ? P.page() : 0, y: Math.max(0, list.scrollTop - sec.offsetTop), row: sec.id === 'hub-board-section' && list.scrollTop > 0 ? rowAt() : null,
        q: q && q.value ? [q.id, q.value] : null, card: card && !card.hidden && detail && detail.dataset.id || '', at: Date.now()}));
    } catch (e) { /* storage blocked: it opens at the top */ }
  }
  D.addEventListener('visibilitychange', function () { if (D.hidden) note(); });
  W.addEventListener('pagehide', note);
  /* and after each move: the phone can take the page away while it is used, and what was closed by then stays closed */
  function soon() { clearTimeout(due); due = setTimeout(note, 700); }
  ['click', 'popstate', 'input'].forEach(function (k) { W.addEventListener(k, soon, true); });
  function spot() {
    var how = performance.getEntriesByType && performance.getEntriesByType('navigation')[0], s = null;
    if (!how || !/^(?:reload|back_forward)$/.test(how.type)) return null;
    try { s = JSON.parse(sessionStorage.getItem(SPOT) || 'null'); } catch (e) { return null; }
    return !s || typeof s !== 'object' || s.hash !== location.hash || !(Date.now() - s.at < OLD) || !(s.y > 0 || s.card || s.page > 0 || s.q) ? null : s;
  }
  /* left on a later page of the board: the board's first page is not drawn ahead of the whole board (upgrade-hub.js plainView) */
  P.later = !!((spot() || {}).page > 0);
  function again() {
    var s = spot();
    if (!s) { P.later = false; return; }
    var seen = null, t = 0, carded = !s.card, placed = !(s.y > 0), paged = !(s.page > 0), asked = '', typed = !s.q, rows = false, stops = ['touchstart', 'pointerdown', 'keydown', 'popstate', 'hashchange'];
    bringing = true;
    function stop() {
      if (!bringing) return;
      bringing = P.later = false; clearTimeout(t); seen.disconnect();
      stops.forEach(function (k) { W.removeEventListener(k, stop, true); });
    }
    /* before the first picture of the rows (a MutationObserver runs before it); a page that still fills takes its place once it is long enough */
    function set() {
      var sec = page(), n;
      if (!bringing || !sec || sec.id !== s.sec || V.tools && V.tools.due && V.tools.due()) return;
      if (sec.id === 'hub-board-section' && !D.querySelector('#hub-rows>tr[data-record]')) return;
      if (sec.id === 'hub-board-section' && !rows && !(P.early && P.early())) { rows = true; clearTimeout(t); t = setTimeout(stop, 5000); }      /* what does not come with the lines does not come later */
      if (!typed) {
        n = $(s.q[0]);
        if (!n) return;
        typed = true;
        if (!n.value) { n.value = s.q[1]; n.dispatchEvent(new Event('input', {bubbles: true})); n = $(s.q[0]); if (n) n.blur(); }
      }
      if (!paged) {                                             /* asked again only when the board has more or fewer lines than the last time */
        n = $('hub-pagination').textContent;
        if (!P.go || n === asked) return;
        asked = n;
        if (!P.go(s.page)) return;
        paged = true;
      }
      if (!placed) {
        n = s.row && D.querySelector('#hub-rows>tr[data-record="' + CSS.escape(String(s.row[0])) + '"]');
        var y = n ? list.scrollTop + n.getBoundingClientRect().top - list.getBoundingClientRect().top - s.row[1] : s.y + sec.offsetTop;
        /* a line that is gone: the list stays at its top, never at a stranger's */
        if ((n || !s.row) && y <= list.scrollHeight - list.clientHeight + 1) { list.scrollTop = y; placed = true; }
      }
      if (!carded) {
        n = D.querySelector('#hub-rows .h-player[data-id="' + CSS.escape(String(s.card)) + '"]');
        carded = !!n;
        if (n) setTimeout(function () { n = D.querySelector('#hub-rows .h-player[data-id="' + CSS.escape(String(s.card)) + '"]'); if (n && $('hub-card').hidden) { root.setAttribute('data-fe-finger', ''); n.click(); } }, 0);
      }
      if (placed && carded) stop();
    }
    seen = new MutationObserver(set);
    seen.observe(list, {childList: true, subtree: true, attributes: true, attributeFilter: ['hidden']});
    stops.forEach(function (k) { W.addEventListener(k, stop, true); });
    t = setTimeout(stop, 12000);
    set();
  }
  V.onHub(function (h) {
    hub = h; list = $('hub-center');
    if (list) { again(); list.addEventListener('scroll', soon, {passive: true}); }
    var sec = $('hub-board-section');
    if (sec && list) new MutationObserver(function () { requestAnimationFrame(viewed); }).observe(sec, {attributes: true, attributeFilter: ['data-rx-mode']});
  });

  /* ---------------------------------------------------------------- 4. kept as it was */
  var left = 0;
  W.addEventListener('pagehide', function () { left = Date.now(); });
  W.addEventListener('pageshow', function (e) {
    var b = hub && !hub.hidden && hub.querySelector('.h-refresh[data-hub="refresh"]');
    if (e.persisted && b && !b.disabled && Date.now() - left > 60000) b.click();
  });
})();
