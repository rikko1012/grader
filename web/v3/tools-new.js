(function () {
  'use strict';
  var V = window.ScoutV3, D = document, W = window, N = 'nba-tools', C = 'cs2-tools', FILE = {markets: "market-desk", dfs: "market-desk", sheets: N, compare: N, player: N, grader: C, slate: C, matches: C}, asked = {}, hub, sec, now, card, pop;
  if (!V) return;
  var stamps = D.currentScript?.dataset || {};
  function deskAsset(f) {
    var v = {'market-desk.js': stamps.deskJs, 'market-desk.css': stamps.deskCss, 'dfs-solver.js': stamps.deskWorker}[f];
    return '/v3/' + f + (v ? '?v=' + v : '');
  }
  var T = V.tools = {open, sync, deskAsset, due() { return !!at(location.hash) && !(now && T[now]); }};
  function at(s) { var m = /#\/tools\?(.*)$/.exec(s), q = m && new URLSearchParams(m[1]); return q && FILE[q.get('v3')] ? q : null; }
  function box() { return D.getElementById('hub-tools-section'); }
  function sync() {
    var q = hub && box() && !box().hidden && at(location.hash), k = q && q.get('v3');
    if (!k && !now) return;
    if (!sec) { sec = D.createElement('section'); sec.id = 'v3-tool-section'; D.getElementById('hub-center').appendChild(sec); }
    hub.classList.toggle('v3t-on', !!k);
    sec.hidden = !k;
    if (k && !T[k]) { V.state(sec, 'loading', {rows: 6}); get(FILE[k]); }
    if (T.leaveDesk && !/^(markets|dfs)$/.test(k)) T.leaveDesk();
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
    l.rel = 'stylesheet'; l.href = deskAsset(f + '.css'); s.src = deskAsset(f + '.js');
    s.onload = sync;
    s.onerror = function () { asked[f] = 0; if (now) V.state(sec, 'error', {retry: sync}); };
    D.head.append(l, s);
  }
  function open(href, swap) {
    var step = box().hidden;
    if (step) { card = W.GraderBoard.card(); hub.querySelector('.h-sidebar [data-id="tools"]').click(); }
    var other = hub.matches('.v3x-ml-on,.potd-on');
    history[swap || step ? 'replaceState' : 'pushState'](null, '', href.replace(/^[^#]*/, location.pathname + location.search));
    T.went = 1;
    if (other) W.dispatchEvent(new HashChangeEvent('hashchange'));
    sync();
  }
  function soon() { setTimeout(sync, 0); }
  D.addEventListener('click', function (e) {
    var a = hub && e.target.closest('a[href]'), h = a && a.getAttribute('href');
    if (h && at(h) && !(e.button || e.metaKey || e.ctrlKey || e.shiftKey || e.altKey)) { e.preventDefault(); open(h, a.hasAttribute('data-swap')); } else if (now) soon();
  }, true);
  for (const type of ['hashchange','online']) W.addEventListener(type, soon);
  W.addEventListener('popstate', function () { pop = 1; soon(); });
  V.onHub(function (h) { hub = h; new MutationObserver(soon).observe(box(), {attributes: true, attributeFilter: ['hidden']}); soon(); });
})();
