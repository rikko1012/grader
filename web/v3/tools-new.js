/* tools-new.js (SCOUT_TOOLS_NEW): the door to Sheets, Compare, the player page and the CS2 prop grader, slate and match research (#/tools?v3=...); their files load when one is opened. */
(function () {
  'use strict';
  var V = window.ScoutV3, D = document, W = window, FILE = {sheets: 'nba-tools', compare: 'nba-tools', player: 'nba-tools', grader: 'cs2-tools', slate: 'cs2-tools', matches: 'cs2-tools'}, asked = {}, hub, sec, now, card, pop;
  if (!V) return;
  var T = V.tools = {open: open, sync: sync, due: function () { var q = at(location.hash); return !!q && !(now && T[now]); }};   /* due: a tool is asked for and not in the page yet (app-like.js waits for it) */
  function at(s) { var m = /#\/tools\?(.*)$/.exec(s), q = m && new URLSearchParams(m[1]); return q && FILE[q.get('v3')] ? q : null; }
  function box() { return D.getElementById('hub-tools-section'); }
  function sync() {
    var q = hub && box() && !box().hidden && at(location.hash), k = q && q.get('v3');
    if (!k && !now) return;
    if (!sec) { sec = D.createElement('section'); sec.id = 'v3-tool-section'; D.getElementById('hub-center').appendChild(sec); }
    hub.classList.toggle('v3t-on', !!k);
    sec.hidden = !k;
    if (k && !T[k]) { V.state(sec, 'loading', {rows: 6}); get(FILE[k]); }
    if (T.leave && (!k || k !== now)) T.leave(now);
    now = k;
    if (!k && card && pop && !D.getElementById('hub-board-section').hidden) W.GraderBoard.open(card, 'stats');
    if (!k) card = 0;
    pop = 0;
    if (k && T[k]) T[k](sec, q);
  }
  function get(f) {
    if (asked[f]) return;
    asked[f] = 1;
    var l = D.createElement('link'), s = D.createElement('script');
    l.rel = 'stylesheet'; l.href = '/v3/' + f + '.css'; s.src = '/v3/' + f + '.js';
    s.onload = sync;
    s.onerror = function () { asked[f] = 0; if (now) V.state(sec, 'error', {text: 'This page did not load. Check your connection.', retry: sync}); };
    D.head.append(l, s);
  }
  function open(href, swap) {
    var step = box().hidden;                                  /* the tools page opened on the way is no step of its own */
    if (step) { card = W.GraderBoard.card(); hub.querySelector('.h-sidebar [data-id="tools"]').click(); }
    var other = hub.matches('.v3x-ml-on,.potd-on');
    history[swap || step ? 'replaceState' : 'pushState'](null, '', href.replace(/^[^#]*/, location.pathname + location.search));
    T.went = 1;
    if (other) W.dispatchEvent(new HashChangeEvent('hashchange'));
    sync();
  }
  function soon() { setTimeout(sync, 0); }
  D.addEventListener('click', function (e) {
    var a = e.target.closest && e.target.closest('a[href]'), h = a && a.getAttribute('href');
    if (hub && h && at(h) && !(e.button || e.metaKey || e.ctrlKey || e.shiftKey || e.altKey)) { e.preventDefault(); open(h, a.hasAttribute('data-swap')); } else if (now) soon();
  }, true);
  W.addEventListener('hashchange', soon);
  W.addEventListener('popstate', function () { pop = 1; soon(); });            /* Back opens the card the member came from */
  V.onHub(function (h) { hub = h; new MutationObserver(soon).observe(box(), {attributes: true, attributeFilter: ['hidden']}); soon(); });
})();
