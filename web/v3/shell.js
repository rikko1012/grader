/* Prop Grader v3 shell (SHARED). First file of every v3 script bundle (web/UI_V3.md); page-group files follow it in the same bundle.
   Runs only on a page the server marked <html data-ui-v3> (SCOUT_UI_V3=1, or the owner's /preview/v3 cookie). Display only: it reads
   no API, changes no grade, and every control it adds presses the page's own existing control (the research hub's buttons), so
   behaviour stays the page's. Without a hub (classic view, public pages) the nav is plain links to the hub's own routes.

   window.ScoutV3 (for page groups):
     ICON{name}                     the one icon set (20px grid, 1.5 stroke, currentColor; from the approved system/shell.py)
     esc(s)                         HTML-escape
     state(el, kind, opts)          kind 'loading' | 'empty' | 'error' | 'boot' -> the approved states into el (opts below)
     art(name) -> Promise<svg text> one original scene from /v3/art/<name>.svg (fixed list ScoutV3.ART), cached; rejects on an unknown name
     mountArt(el, name)             inline that scene into el (CSS needs it inline: .sc-scene__art>svg / .sc-lit__art>svg)
     mapArt(label) -> name | ''     'Dust2' / 'de_dust2' / 'Dust 2' -> 'dust2'; '' when there is no scene for it (never a guess)
     HUE{name}                      per-map hue for .sc-scene's --h
     toast(text, ms)                one dark toast above the bottom bar
     theme() / setTheme('light'|'dark'|null)
     setSport(key)                  html[data-sc-sport] (cs2 | lol | nba | nfl | soccer | tennis): the one accent per surface
     onHub(fn)                      fn(hubElement) once the research hub is in the page (now, or when upgrade-hub.js adds it) */
(function () {
  'use strict';
  var root = document.documentElement;
  if (!root.dataset.uiV3 || window.ScoutV3) return;
  var PAGE = root.dataset.v3Page || '';
  var MEMBER = {cs2: 1, lol: 1, sports: 1, 'sports-results': 1};

  /* iPhone / iPad: Safari zooms the whole page in when a box or menu with text under 16px is pressed, and can stay zoomed with the page cut
     off at the side (every filter, sort and line menu is 13-15px). There maximum-scale=1 stops only that: pinch zoom still works. Android
     would lose pinch zoom, so it is never set there. An iPad says it is a Mac; only an iPad has touch points. */
  if (/iP(hone|ad|od)/.test(navigator.userAgent) || (/Macintosh/.test(navigator.userAgent) && navigator.maxTouchPoints > 1)) {
    var vp = document.querySelector('meta[name="viewport"]');
    if (vp && !/maximum-scale/.test(vp.content)) vp.content += ', maximum-scale=1';
  }

  var ICON = {
    search: '<svg viewBox="0 0 20 20" aria-hidden="true"><circle cx="9" cy="9" r="5.6"/><path d="M13.2 13.2L17 17"/></svg>',
    sun: '<svg viewBox="0 0 20 20" aria-hidden="true"><circle cx="10" cy="10" r="3.4"/><path d="M10 2v1.8M10 16.2V18M2 10h1.8M16.2 10H18M4.3 4.3l1.3 1.3M14.4 14.4l1.3 1.3M4.3 15.7l1.3-1.3M14.4 5.6l1.3-1.3"/></svg>',
    moon: '<svg viewBox="0 0 20 20" aria-hidden="true"><path d="M15.5 12.6A6.3 6.3 0 017.4 4.5a6.3 6.3 0 108.1 8.1z"/></svg>',
    board: '<svg viewBox="0 0 20 20" aria-hidden="true"><path d="M3 5h14M3 10h14M3 15h14"/></svg>',
    slip: '<svg viewBox="0 0 20 20" aria-hidden="true"><path d="M5 2.8h10v14.4l-1.7-1.1-1.6 1.1-1.7-1.1-1.7 1.1-1.6-1.1L5 17.2z"/><path d="M7.6 7h4.8M7.6 10h4.8M7.6 13h2.6"/></svg>',
    picks: '<svg viewBox="0 0 20 20" aria-hidden="true"><path d="M4 10.5l3.5 3.5L16 5.5"/></svg>',
    record: '<svg viewBox="0 0 20 20" aria-hidden="true"><path d="M4 16V9M10 16V4M16 16v-5"/></svg>',
    more: '<svg viewBox="0 0 20 20" aria-hidden="true"><circle cx="5" cy="10" r="1.2"/><circle cx="10" cy="10" r="1.2"/><circle cx="15" cy="10" r="1.2"/></svg>',
    plus: '<svg viewBox="0 0 20 20" aria-hidden="true"><path d="M10 4.5v11M4.5 10h11"/></svg>',
    check: '<svg viewBox="0 0 20 20" aria-hidden="true"><path d="M4.5 10.5l3.5 3.5 7.5-8"/></svg>',
    open: '<svg viewBox="0 0 20 20" aria-hidden="true"><path d="M8 4H4.5v11.5H16V12"/><path d="M11 3.5h5.5V9M16.5 3.5L9 11"/></svg>',
    chev: '<svg viewBox="0 0 20 20" aria-hidden="true"><path d="M8 5l5 5-5 5"/></svg>',
    chat: '<svg viewBox="0 0 20 20" aria-hidden="true"><path d="M3.5 4.5h13v9h-7l-4 3v-3h-2z"/><path d="M6.5 7.8h7M6.5 10.3h4.5"/></svg>',
    ev: '<svg viewBox="0 0 20 20" aria-hidden="true"><path d="M3 15.5l4.5-5 3 3L17 6"/><path d="M12.5 6H17v4.5"/></svg>',
    arb: '<svg viewBox="0 0 20 20" aria-hidden="true"><path d="M3.5 7h12l-3-3M16.5 13h-12l3 3"/></svg>',
    books: '<svg viewBox="0 0 20 20" aria-hidden="true"><rect x="3" y="4" width="14" height="12" rx="2"/><path d="M3 8h14M7 12h2.5"/></svg>',
    moneyline: '<svg viewBox="0 0 20 20" aria-hidden="true"><path d="M3 16.5h14"/><path d="M5.5 13.5V9M10 13.5V5.5M14.5 13.5v-6"/></svg>',
    markets: '<svg viewBox="0 0 20 20" aria-hidden="true"><path d="M5 5v2.5m0 6V17M10 2v2.5m0 6v3M15 7v2.5m0 5V17"/><rect x="3.5" y="7.5" width="3" height="6" rx=".8"/><rect x="8.5" y="4.5" width="3" height="6" rx=".8"/><rect x="13.5" y="9.5" width="3" height="5" rx=".8"/></svg>',
    dfs: '<svg viewBox="0 0 20 20" aria-hidden="true"><circle cx="10" cy="5" r="2.25"/><circle cx="5" cy="14.5" r="2.25"/><circle cx="15" cy="14.5" r="2.25"/><path d="M10 7.25V10M5 12.25V10h10v2.25"/></svg>',
    grader: '<svg viewBox="0 0 20 20" aria-hidden="true"><rect x="3.5" y="3.5" width="13" height="13" rx="2.5"/><path d="M7 12.5l2-5.5 2 5.5M7.7 10.8h2.6M13 8v4M11 10h4"/></svg>',
    classic: '<svg viewBox="0 0 20 20" aria-hidden="true"><rect x="3" y="3.5" width="14" height="13" rx="2"/><path d="M3 8h14M8 8v8.5"/></svg>',
    alerts: '<svg viewBox="0 0 20 20" aria-hidden="true"><path d="M5.5 13.5V9a4.5 4.5 0 019 0v4.5l1.5 1.5H4z"/><path d="M8.5 17h3"/></svg>',
    account: '<svg viewBox="0 0 20 20" aria-hidden="true"><circle cx="10" cy="7.5" r="3.2"/><path d="M4 16.5c1.2-2.9 3.4-4.2 6-4.2s4.8 1.3 6 4.2"/></svg>',
    help: '<svg viewBox="0 0 20 20" aria-hidden="true"><circle cx="10" cy="10" r="7"/><path d="M8 8a2 2 0 113 1.7c-.7.4-1 .9-1 1.6M10 13.8v.1"/></svg>',
    tools: '<svg viewBox="0 0 20 20" aria-hidden="true"><path d="M4 6h12M4 10h12M4 14h12"/><circle cx="7" cy="6" r="1.4"/><circle cx="13" cy="10" r="1.4"/><circle cx="9" cy="14" r="1.4"/></svg>',
    moves: '<svg viewBox="0 0 20 20" aria-hidden="true"><path d="M3.5 14.5l4.5-4.5 3 3 5.5-6"/><path d="M12.5 7h4v4"/></svg>',
    differ: '<svg viewBox="0 0 20 20" aria-hidden="true"><path d="M4 7h12M4 13h7"/><circle cx="14.5" cy="13" r="1.5"/></svg>',
    ext: '<svg viewBox="0 0 20 20" aria-hidden="true"><path d="M8 5h7v7M15 5l-9 9"/></svg>',
    games: '<svg viewBox="0 0 20 20" aria-hidden="true"><rect x="3" y="4" width="14" height="5" rx="1.5"/><rect x="3" y="11" width="14" height="5" rx="1.5"/></svg>',
    alert: '<svg viewBox="0 0 20 20" aria-hidden="true"><circle cx="10" cy="10" r="7"/><path d="M10 6.5v4.2M10 13.4v.1"/></svg>',
    empty: '<svg viewBox="0 0 20 20" aria-hidden="true"><rect x="3.5" y="4" width="13" height="12" rx="2"/><path d="M3.5 11h4l1 1.5h3l1-1.5h4"/></svg>'
  };

  /* Desktop nav (the hub's own NAV order and labels; EV / Arbitrage / Sportsbooks only when the hub has them, i.e. their flag is on).
     key -> [label, hub section id, route]. Routes are the hub's own V2 hashes (upgrade-hub.js route()). */
  var NAV = [['board', 'Board', 'board', '#/board'], ['slips', 'Slips', 'studio', '#/slips'], ['ev', 'EV', 'ev', '#/ev'], ['arb', 'Arbitrage', 'arb', '#/arb'],
    ['books', 'Sportsbooks', 'books', '#/books'], ['picks', 'My picks', 'picks', '#/picks'], ['record', 'Public Record', 'record', '#/record'], ['tools', 'Tools', 'tools', '#/tools']];
  var NO_RECORD = document.documentElement.hasAttribute('data-no-record');      /* the Public Record is gone (owner, Dec 24): no menu entry anywhere */
  function kept(n) { return !(NO_RECORD && n[0] === 'record'); }
  NAV = NAV.filter(kept);
  var OPTIONAL = {ev: 1, arb: 1, books: 1};
  /* Phone bottom bar (org 2026-11-20, owner: "fix the organization"): Board · Slips · Edge · My picks · More. Edge opens the last
     edge tool used (EV first) with the Edge strip on top (EV, Arbitrage, Line moves, Lines differ, Sportsbooks, Moneylines), so EV
     and Arbitrage are one tap away and the rest one more. Record moves to More. Without any edge tool (their flags off) the bar is
     the previous one: Board · Slips · My picks · Record · More. */
  var TABS = [['board', 'Board', 'board'], ['slips', 'Slips', 'slip'], ['edge', 'Edge', 'ev'], ['picks', 'My picks', 'picks'], ['record', 'Public Record', 'record'], ['more', 'More', 'more']].filter(kept);
  /* Edge: the related price tools, one group everywhere (desktop header cluster, phone Edge tab, the Edge strip, the More group).
     key -> [label, icon]. Order is the strip's and the More group's. */
  var EDGE = [['ev', 'EV', 'ev'], ['arb', 'Arbitrage', 'arb'], ['moves', 'Line moves', 'moves'], ['differ', 'Lines differ', 'differ'], ['books', 'Sportsbooks', 'books'],
    ['moneylines', 'Moneylines', 'moneyline']];
  var EDGE_KEY = 'scout-v3-edge';
  /* the More sheet without a hub: plain links to the hub's sections. With a hub the sheet is
     built from the hub's own More list and sidebar instead, so it holds every item the hub has (flags included). */
  var deskLinks = root.hasAttribute('data-tools-new') ? [['markets', 'Market Desk', '/#/tools?v3=markets', 0], ['dfs', 'DFS lineups', '/#/tools?v3=dfs', 0]] : [];
  var MORE_LINKS = [['Edge', [['moneyline', 'Moneylines', '/#/tools?v3=moneylines', 1]]],
    ['Research', deskLinks.concat([['games', 'By game', '#/games', 0], ['tools', 'All tools', '#/tools', 0], ['alerts', 'Alerts', '#/alerts', 0], ['grader', 'Single prop grader', '/#/tools?v3=grader', 1],
      ['board', 'Match research', '/#/tools?v3=matches', 1]])]].concat(document.documentElement.hasAttribute('data-no-classic') ? [] : [['Grader', [['classic', 'Classic board', '/?view=classic', 1]]]]);
  /* legal-1210: Terms / Privacy / Contact at the foot of the More sheet in both builds (hub list and plain links): public pages */
  var LEGAL_LINKS = [['help', 'Terms of Service', '/terms'], ['help', 'Privacy Policy', '/privacy'], ['help', 'Contact', '/contact']]
    .concat(NO_RECORD ? [['chat', 'Member reviews', '/reviews', 1]] : []);       /* their only way in was the Public Record */
  var ART = ['dust2', 'mirage', 'inferno', 'nuke', 'ancient', 'anubis', 'train', 'overpass', 'cache', 'nba', 'nba-home', 'nfl', 'soccer',
    'tennis-hard', 'tennis-clay', 'tennis-grass', 'tennis-indoor', 'rift-blue', 'rift-red'];
  var HUE = {dust2: 30, mirage: 18, inferno: 10, nuke: 212, ancient: 150, anubis: 182, train: 214, overpass: 176, cache: 80};

  function esc(s) {
    return String(s == null ? '' : s).replace(/[&<>"']/g, function (c) { return {'&': '&amp;', '<': '&lt;', '>': '&gt;', '"': '&quot;', "'": '&#39;'}[c]; });
  }
  function base() { return PAGE === 'lol' ? '/lol' : (PAGE === 'sports' || PAGE === 'sports-results') ? '/sports' : '/'; }
  function hub() { var h = document.getElementById('u-hub'); return h && !h.hidden ? h : null; }
  function hubBtn(id) { var h = document.getElementById('u-hub'); return h ? h.querySelector('.h-sidebar [data-hub="section"][data-id="' + id + '"]') : null; }

  /* ---------------------------------------------------------------- theme (same key as the hub's own toggle) */
  function theme() { var t = root.dataset.theme; return t === 'light' || t === 'dark' ? t : (matchMedia('(prefers-color-scheme: light)').matches ? 'light' : 'dark'); }
  function setTheme(t) {
    if (t === 'light' || t === 'dark') root.dataset.theme = t; else delete root.dataset.theme;
    try { if (t) localStorage.setItem('scout-theme', t); else localStorage.removeItem('scout-theme'); } catch (e) { /* storage blocked: this page only */ }
    var b = document.querySelector('.sc-v3-bar [data-v3="theme"]');
    if (b) { b.innerHTML = theme() === 'light' ? ICON.moon : ICON.sun; b.setAttribute('aria-label', theme() === 'light' ? 'Switch to dark theme' : 'Switch to light theme'); }
  }
  function setSport(k) { if (/^(cs2|lol|nba|nfl|soccer|tennis)$/.test(k || '')) root.dataset.scSport = k; }

  /* ---------------------------------------------------------------- states */
  function state(el, kind, o) {
    if (!el) return;
    o = o || {};
    var h = '';
    if (kind === 'loading') {
      var n = Math.max(1, Math.min(12, o.rows || 4)), rows = '';
      for (var i = 0; i < n; i++) rows += '<div class="sc-skrow"><span class="sc-sk c"></span><span><span class="sc-sk" style="width:55%"></span><span class="sc-sk w2" style="margin-top:8px;height:10px"></span></span><span class="sc-sk"></span><span class="sc-sk"></span></div>';
      h = '<div class="sc-skel" role="status" aria-busy="true"><span class="sc-sr">' + esc(o.label || 'Loading') + '</span>' + rows + '</div>';
    } else if (kind === 'empty') {
      h = '<div class="sc-surface sc-empty" role="status"><div class="sc-empty__ic">' + (ICON[o.icon] || ICON.empty) + '</div><b>' + esc(o.title || '') + '</b>' +
        (o.text ? '<p>' + esc(o.text) + '</p>' : '') + (o.action ? '<button type="button" class="sc-btn" data-v3-act>' + esc(o.action) + '</button>' : '') + '</div>';
    } else if (kind === 'error') {
      h = '<div class="sc-errbox" role="alert">' + ICON.alert + '<p>' + esc(o.text || 'This did not load.') + '</p>' +
        (o.retry ? '<button type="button" class="sc-btn" data-v3-act>' + esc(o.action || 'Try again') + '</button>' : '') + '</div>';
    } else if (kind === 'boot') {
      h = '<div class="sc-boot" role="status"><div><span class="sc-brand__mark sc-brand__mark--img" aria-hidden="true"><img src="/favicon-96.png" width="40" height="40" alt=""></span><p>' + esc(o.text || 'Loading') + '</p><i></i></div></div>';
    }
    el.innerHTML = h;
    var act = el.querySelector('[data-v3-act]'), fn = o.retry || o.onAction;
    if (act && typeof fn === 'function') act.addEventListener('click', fn);
  }

  /* ---------------------------------------------------------------- art (inline SVG from a fixed list; one fetch per scene) */
  var artCache = {};
  function art(name) {
    if (ART.indexOf(name) < 0) return Promise.reject(new Error('no scene ' + name));
    if (!artCache[name]) artCache[name] = fetch('/v3/art/' + name + '.svg', {credentials: 'same-origin'}).then(function (r) {
      if (!r.ok) throw new Error('art ' + r.status);
      return r.text();
    }).catch(function (e) { delete artCache[name]; throw e; });
    return artCache[name];
  }
  function mountArt(el, name) {
    return art(name).then(function (svg) { if (el && /^<svg[\s>]/.test(svg)) el.innerHTML = svg; return el; });
  }
  function mapArt(label) {
    var k = String(label || '').toLowerCase().replace(/^de_/, '').replace(/[^a-z0-9]/g, '');
    return HUE.hasOwnProperty(k) ? k : '';
  }
  var toastTimer = null;
  function toast(text, ms) {
    var t = document.querySelector('.sc-toast.sc-v3-toast');
    if (!t) { t = document.createElement('div'); t.className = 'sc-toast sc-v3-toast'; t.setAttribute('role', 'status'); t.innerHTML = '<span></span>'; document.body.appendChild(t); if (window.ScoutV3 && ScoutV3._keepLive) ScoutV3._keepLive(t); }
    t.firstChild.textContent = text; t.hidden = false;
    clearTimeout(toastTimer); toastTimer = setTimeout(function () { t.hidden = true; }, ms || 3200);
  }

  var hubFns = [];
  function onHub(fn) { var h = document.getElementById('u-hub'); if (h) { try { fn(h); } catch (e) { /* page group bug: keep the shell */ } } else hubFns.push(fn); }

  window.ScoutV3 = {ICON: ICON, NAV: NAV, ART: ART, HUE: HUE, esc: esc, state: state, art: art, mountArt: mountArt, mapArt: mapArt, toast: toast,
    theme: theme, setTheme: setTheme, setSport: setSport, onHub: onHub, page: PAGE};

  /* ---------------------------------------------------------------- the one header + bottom bar (member pages only) */
  if (!MEMBER[PAGE]) return;
  var B = base();
  document.body.classList.add('sc-v3', 'sc-v3-shell');
  function modes() { root.classList.toggle('sc-modes', !!document.querySelector('body>.wrap>.modes')); }      /* speed-1222: see shell.css */
  modes();
  document.addEventListener('scout-classic-mount', modes);      /* the classic page may be built later (server.CLASSIC_MOUNT) */
  var nav = NAV.map(function (n) {
    return '<a class="sc-nav__a' + (OPTIONAL[n[0]] ? ' sc-nav__a--edge' : '') + '" href="' + B + n[3] + '" data-v3-nav="' + n[0] + '"' + (OPTIONAL[n[0]] ? ' hidden' : '') + '>' + n[1] +
      (n[0] === 'tools' ? '<span class="sc-nav__n" data-v3-count="alerts"></span>' : '') + '</a>';
  }).join('');
  var bar = document.createElement('div');                  /* not <header>/<nav>: the pages style those tags globally */
  bar.className = 'sc-appbar sc-v3-bar sc-app';
  bar.setAttribute('role', 'banner');
  bar.innerHTML = '<a class="sc-brand" href="' + B + '#/board" data-v3-nav="board" aria-label="Prop Grader home"><span class="sc-brand__mark sc-brand__mark--img" aria-hidden="true"><img src="/favicon-96.png" width="30" height="30" alt=""></span>Prop Grader</a>' +
    '<div class="sc-nav" role="navigation" aria-label="Research hub">' + nav + '</div>' +
    '<div class="sc-appbar__end"><button class="sc-iconbtn" type="button" data-v3="search" aria-label="Search players, teams and games">' + ICON.search + '</button>' +
    '<a class="sc-slip" href="' + B + '#/slips" data-v3-nav="slips">' + ICON.slip + 'Slip <b class="sc-num" data-v3-count="slip">0</b></a>' +
    '<button class="sc-iconbtn" type="button" data-v3="theme" aria-label="Switch theme">' + ICON.sun + '</button>' +
    '<button class="sc-iconbtn" type="button" data-v3="more" aria-expanded="false" aria-label="More: prices, tools">' + ICON.more + '</button></div>';
  var tabs = document.createElement('div');
  tabs.className = 'sc-tabbar sc-v3-tabs sc-app';
  tabs.setAttribute('role', 'navigation');
  tabs.setAttribute('aria-label', 'Sections');
  tabs.innerHTML = TABS.map(function (t) {
    var href = t[0] === 'more' ? '#' : t[0] === 'edge' ? B + '#/ev' : B + NAV.filter(function (n) { return n[0] === t[0]; })[0][3];
    return '<a href="' + href + '" ' + (t[0] === 'more' ? 'data-v3="more" role="button" aria-expanded="false"' : 'data-v3-nav="' + t[0] + '"') + (t[0] === 'edge' ? ' hidden' : '') + '>' + ICON[t[2]] + '<span>' + t[1] +
      (t[0] === 'slips' ? ' <b class="sc-num" data-v3-count="slip">0</b>' : '') + '</span>' + (t[0] === 'more' ? '<span class="sc-nav__n" data-v3-count="alerts-m"></span>' : '') + '</a>';
  }).join('');
  document.body.insertBefore(bar, document.body.firstChild);
  document.body.appendChild(tabs);
  /* The open hub makes every other child of <body> inert (upgrade-hub.js route()); the shell is the hub's own navigation, so it
     stays reachable. Only the inert flag on the shell's own nodes is undone; the classic page under the hub stays inert. */
  var live = new MutationObserver(function (list) { list.forEach(function (m) { if (m.target.inert) m.target.inert = false; }); });
  function keepLive(node) { live.observe(node, {attributes: true, attributeFilter: ['inert']}); if (node.inert) node.inert = false; }
  keepLive(bar); keepLive(tabs);
  window.ScoutV3._keepLive = keepLive;
  setTheme(root.dataset.theme || null);

  /* More (phone tab, desktop header button): one v3 sheet. With the hub in the page its rows are the hub's own More list (#hub-more:
     Sportsbooks, By game, Tools, Alerts, Auto-build, Tracked slips, Moneylines, Single prop grader, Match research, Classic board ...)
     plus the sidebar's EV / Arbitrage (when their flag is on) and the sidebar foot; each row presses that item, so it does exactly
     what it does today. Read fresh on every open (the hub adds items by flag). */
  var sheet = null, scrim = null, moreItems = [];
  /* Every hub destination gets one kind from its own attributes (data-hub / data-id / href / the views' data-v3x-* marks), never
     from its label, so a renamed or newly added hub item still lands in the right group; an item of no known kind lands in the
     Grader group, so nothing the hub adds ever disappears. -> [group, key] */
  var EDGE_IDS = {ev: 1, arb: 1, books: 1};
  function label(el) { return (el.textContent || '').replace(/[↗→]/g, '').replace(/\s+/g, ' ').trim(); }
  function kindOf(el) {
    var act = el.getAttribute('data-hub') || '', id = el.getAttribute('data-id') || '', href = el.getAttribute('href') || '';
    if (el.hasAttribute('data-v3x-more-view')) return ['edge', el.getAttribute('data-v3x-more-view')];
    if (el.hasAttribute('data-v3x-community')) return ['community', 'community'];       /* community-1223: research-community.js adds it */
    if (el.hasAttribute('data-v3x-ml') || /#moneylines$|[?&]v3=moneylines$/.test(href)) return ['edge', 'moneylines'];
    if (act === 'section') {
      if (EDGE_IDS[id]) return ['edge', id];
      if (id === 'tools' || id === 'alerts') return ['research', id];
      if (id === 'record') return ['scout', 'record'];
      return ['nav', id];
    }
    if (act === 'studio-open' || act === 'studio-tab') return ['slips', 'studio-' + id];
    if (act === 'view') return ['research', 'view-' + id];
    var tool = /[?&]v3=(markets|dfs|sheets|compare|grader|slate|matches)(?:&|$)/.exec(href);
    if (tool) return ['research', tool[1]];
    if (/#one$/.test(href)) return ['research', 'grader'];
    if (/#matches$/.test(href)) return ['research', 'matches'];
    if (act === 'close') return ['scout', 'classic'];
    return ['scout', 'x-' + label(el).toLowerCase()];
  }
  /* the hub's destinations, one per key: the sidebar's sections, its More list, its foot (+ what the views add to the More list) */
  function hubItems() {
    var h = document.getElementById('u-hub');
    if (!h) return null;
    var out = [], seen = {};
    function add(el) {
      var t = label(el).replace(/\s*\d+$/, ''), k = kindOf(el);
      if (!t || seen[k[1]]) return;
      seen[k[1]] = 1;
      out.push({el: el, text: t, group: k[0], key: k[1], ext: /↗/.test(el.textContent || '') || (el.tagName === 'A' && /view=classic/.test(el.getAttribute('href') || ''))});
    }
    h.querySelectorAll('#hub-more [data-v3x-more-view], #hub-more [data-v3x-ml]').forEach(add);      /* the views' own entries win their key */
    h.querySelectorAll('.h-sidebar nav [data-hub="section"], #hub-more > button, #hub-more > a, .h-sidebar-foot > button, .h-sidebar-foot > a').forEach(add);
    /* Line moves / Lines differ without the views' entries: the hub's own quick filters on the board (as the views open them) */
    [['moves', 'hub-movedOnly'], ['differ', 'hub-diff']].forEach(function (v) {
      var q = document.getElementById(v[1]);
      if (q && !seen[v[0]]) { seen[v[0]] = 1; out.push({el: q, text: EDGE.filter(function (e) { return e[0] === v[0]; })[0][1], group: 'edge', key: v[0], quick: true}); }
    });
    return out;
  }
  function edgeItems() {
    var all = hubItems() || [];
    return EDGE.map(function (e) {
      var it = all.filter(function (x) { return x.key === e[0]; })[0];
      return it ? {el: it.el, key: e[0], text: e[1], icon: e[2], ext: it.ext, quick: it.quick} : null;
    }).filter(Boolean);
  }
  /* an edge item: a hub section button, a views entry or link (their own handlers), or a quick filter (board first, then filter on) */
  /* an edge item that leaves v3 (a classic page: the hub's ↗ link or any view=classic href) is never remembered, so the Edge tab
     cannot later send the member out of v3 */
  function leavesV3(it) {
    return !!it && (!!it.ext || /(?:^|[?&])view=classic(?:&|#|$)/.test((it.el && it.el.getAttribute && it.el.getAttribute('href')) || ''));
  }
  /* Line moves and Lines differ are the board's own list with one filter: from any other view of it (Form, Community, By game ...) the board
     goes back to Props first. (views.js opens them the same way.) */
  function listLines() {
    var on = document.querySelector('.rx-bar [data-rx="pane"][aria-pressed="true"]'), props = document.querySelector('.rx-bar [data-rx="pane"][data-rid="board"]');
    if (on && props && on.getAttribute('data-rid') !== 'board') props.click();
  }
  window.ScoutV3.listLines = listLines;
  function pressEdge(it) {
    if (!it || !it.el.isConnected) return;
    if (!leavesV3(it)) { try { localStorage.setItem(EDGE_KEY, it.key); } catch (e) { /* storage blocked: EV stays the default */ } }
    var other = {moves: 'hub-diff', differ: 'hub-movedOnly'}[it.key], q = other && document.getElementById(other);
    if (q && q.getAttribute('aria-pressed') === 'true') q.click();   /* one board view at a time, as the strip shows one current tool */
    if (it.quick) {
      var bs = document.getElementById('hub-board-section'), board = hubBtn('board');
      if (bs && bs.hidden && board) board.click();
      listLines();
      if (it.el.getAttribute('aria-pressed') !== 'true') it.el.click();
      return;
    }
    it.el.click();
  }
  /* which edge tool is on screen now ('' = none) */
  function edgeNow() {
    var h = hub();
    if (!h) return '';
    var tools = document.getElementById('hub-tools-section');
    if (/^#\/tools\?(?:.*&)?v3=moneylines(?:&|$)/.test(location.hash) && tools && !tools.hidden) return 'moneylines';
    var cur = h.querySelector('.h-sidebar [data-hub="section"][aria-current="page"]'), id = cur ? cur.getAttribute('data-id') : '';
    if (EDGE_IDS[id]) return id;
    var bs = document.getElementById('hub-board-section');
    if (bs && !bs.hidden && /^(?:board)?$/.test(bs.getAttribute('data-rx-mode') || '')) {
      var mv = document.getElementById('hub-movedOnly'), df = document.getElementById('hub-diff');
      if (mv && mv.getAttribute('aria-pressed') === 'true') return 'moves';
      if (df && df.getAttribute('aria-pressed') === 'true') return 'differ';
    }
    return '';
  }
  /* the More groups: Edge · Slips · Community · Research · Grader. A destination already in this surface's bar is left out (desktop: the header
     nav; phone: the bottom bar), so nothing is listed twice on one screen. */
  var GROUPS = [['edge', 'Edge'], ['slips', 'Slips'], ['community', 'Community'], ['research', 'Research'], ['scout', 'Grader']];
  var MORE_ICON = {ev: 'ev', arb: 'arb', books: 'books', moneylines: 'moneyline', moves: 'moves', differ: 'differ', tools: 'tools', alerts: 'alerts', 'view-games': 'games', sheets: 'tools', compare: 'differ',
    'studio-build': 'slip', 'studio-tracked': 'picks', markets: 'markets', dfs: 'dfs', grader: 'grader', matches: 'board', slate: 'picks', record: 'record', classic: 'classic', community: 'chat'};
  var MORE_TEXT = {tools: 'All tools'};
  function desk() { return matchMedia('(min-width:1024px)').matches; }
  function inBar(key) {
    if (desk()) return !!{board: 1, studio: 1, picks: 1, record: 1, tools: 1, ev: !!hubBtn('ev'), arb: !!hubBtn('arb'), books: !!hubBtn('books')}[key];
    var t = tabs.querySelector('[data-v3-nav="record"]');
    return key === 'board' || key === 'studio' || key === 'picks' || (key === 'record' && !!t && !t.hidden);
  }
  /* journey 2026-11-30 (a11y): the sheet is a modal dialog. It remembers the button that opened it and gives focus back to it when it
     closes in place (Escape, the scrim); Tab and Shift+Tab stay inside it; one Escape closes the sheet only (not a player card or
     pop-over under it); the phone's More tab opens on Space as well as Enter. */
  var moreFrom = null;
  function closeMore(restore) {
    var was = !!sheet && !sheet.hidden;
    if (sheet) { sheet.hidden = true; scrim.hidden = true; }
    document.querySelectorAll('.sc-v3-bar [data-v3="more"], .sc-v3-tabs [data-v3="more"]').forEach(function (b) { b.setAttribute('aria-expanded', 'false'); });
    var from = moreFrom; moreFrom = null;
    if (was && restore === true && from && from.isConnected && from.getClientRects().length) from.focus({preventScroll: true});
  }
  function paintMore() {
    var items = hubItems(), groups;
    moreItems = [];
    if (items) {
      var row = function (it) {
        moreItems.push(it);
        return '<button type="button" class="sc-more__a" data-v3-more="' + (moreItems.length - 1) + '" data-v3-more-key="' + esc(it.key) + '">' + (ICON[MORE_ICON[it.key]] || ICON.chev) +
          '<span>' + esc(it.text) + '</span>' + (it.ext ? ICON.ext : '') + '</button>';
      };
      var edge = edgeItems().filter(function (it) { return !inBar(it.key); });
      groups = GROUPS.map(function (g) {
        var list = g[0] === 'edge' ? edge : items.filter(function (it) {
          return it.group === g[0] && !inBar(it.key);
        }).map(function (it) { return {el: it.el, key: it.key, text: MORE_TEXT[it.key] || it.text, ext: it.ext}; });
        return [g[1], list.map(row).join('')];
      });
    } else {
      var on = root.hasAttribute('data-tools-new');
      groups = MORE_LINKS.map(function (g) {
        return [g[0], g[1].map(function (i) {
          return '<a class="sc-more__a" href="' + (i[2].charAt(0) === '#' ? B + i[2] : on ? i[2] : i[2].replace('/#/tools?v3=', '/?view=classic#').replace('grader', 'one')) + '">' + ICON[i[0]] + '<span>' + i[1] + '</span>' + (i[3] && !on ? ICON.ext : '') + '</a>';
        }).join('')];
      });
    }
    groups.push(['Legal', LEGAL_LINKS.map(function (i) {
      return '<a class="sc-more__a" href="' + i[2] + '"' + (i[3] ? ' target="_blank" rel="noopener"' : '') + '>' + ICON[i[0]] + '<span>' + i[1] + '</span></a>';
    }).join('')]);
    sheet.innerHTML = '<div class="sc-more__grab" aria-hidden="true"></div>' + groups.filter(function (g) { return g[1]; }).map(function (g) {
      return '<div class="sc-more__g" role="group" aria-label="' + g[0] + '"><div class="sc-more__h" aria-hidden="true">' + g[0] + '</div><div class="sc-more__list">' + g[1] + '</div></div>';
    }).join('');
  }
  /* The Edge strip: one row of the edge tools on top of whichever one is on screen (EV, Arbitrage, Sportsbooks, Moneylines, or the
     board in Line moves / Lines differ), phone and desktop. Inside the hub (not inert); each button presses the hub's own control. */
  var strip = null, stripItems = [];
  function revealEdge() {
    if (!strip || strip.hidden) return;
    var list = strip.lastElementChild, cur = strip.querySelector('[aria-current]');
    if (!cur || !list || list.scrollWidth <= list.clientWidth) return;
    var item = cur.getBoundingClientRect(), row = list.getBoundingClientRect();
    if (item.left < row.left || item.right > row.right)
      list.scrollLeft += item.left - row.left - 8;
  }
  function paintStrip() {
    var center = document.getElementById('hub-center');
    if (!center) return;
    if (!strip) {
      strip = document.createElement('div');
      strip.className = 'sc-v3-edge';
      window.addEventListener('resize', function () {
        if (!strip.hidden) window.requestAnimationFrame(revealEdge);
      }, {passive: true});
      strip.setAttribute('role', 'navigation');
      strip.setAttribute('aria-label', 'Edge tools');
      strip.hidden = true;
      strip.addEventListener('click', function (e) {
        var b = e.target.closest('[data-v3-edge]');
        if (!b) return;
        var it = stripItems.filter(function (x) { return x.key === b.getAttribute('data-v3-edge'); })[0];
        if (it) { pressEdge(it); sync(); }
      });
    }
    /* under the page title (the hub's .h-top), above the tool itself: it reads as that page's tabs */
    var top = center.querySelector(':scope > .h-top'), after = top || null;
    if (strip.parentNode !== center || (after ? strip.previousElementSibling !== after : strip !== center.firstElementChild))
      center.insertBefore(strip, after ? after.nextSibling : center.firstChild);
    var now = edgeNow(), items = now ? edgeItems() : [];
    /* Measure the active pill only once the strip is visible on a direct link. */
    var show = !!now && items.length > 1;
    if (strip.hidden === show) strip.hidden = !show;
    var sig = now + '|' + items.map(function (it) { return it.key + (it.ext ? '^' : ''); }).join(',');
    if (strip.getAttribute('data-sig') !== sig) {
      stripItems = items;
      strip.setAttribute('data-sig', sig);
      strip.innerHTML = '<span class="sc-v3-edge__h" aria-hidden="true">Edge</span><div class="sc-v3-edge__list">' + items.map(function (it) {
        return '<button type="button" class="sc-pill" data-v3-edge="' + it.key + '"' + (it.key === now ? ' aria-current="page"' : '') + '>' + ICON[it.icon] + '<span>' + esc(it.text) + '</span>' +
          (it.ext ? ICON.ext : '') + '</button>';
      }).join('') + '</div>';
      revealEdge();
    }
    if (root.classList.contains('sc-v3-edge-on') !== show) root.classList.toggle('sc-v3-edge-on', show);
  }
  function lastEdge(items) {
    var k = null;
    try { k = localStorage.getItem(EDGE_KEY); } catch (e) { /* storage blocked */ }
    var pick = function (key) { return items.filter(function (it) { return it.key === key && !leavesV3(it); })[0]; };   /* a saved key outside v3 is ignored */
    return pick(k) || pick('ev') || pick('arb') || pick('books') || items.filter(function (it) { return !leavesV3(it); })[0] || items[0];   /* a page of its own before a board view */
  }
  function openMore(btn) {
    if (!sheet) {
      scrim = document.createElement('div'); scrim.className = 'sc-scrim sc-v3-scrim'; scrim.hidden = true;
      sheet = document.createElement('div'); sheet.className = 'sc-sheet sc-more sc-v3-more sc-app'; sheet.hidden = true;
      sheet.id = 'sc-v3-more'; sheet.setAttribute('role', 'dialog'); sheet.setAttribute('aria-modal', 'true'); sheet.setAttribute('aria-label', 'More');
      document.body.appendChild(scrim); document.body.appendChild(sheet); keepLive(scrim); keepLive(sheet);
      scrim.addEventListener('click', function () { closeMore(true); });
      sheet.addEventListener('click', function (e) {
        var b = e.target.closest('[data-v3-more]');
        if (b) {
          var it = moreItems[+b.getAttribute('data-v3-more')];
          closeMore();
          if (it && it.el.isConnected) { if (it.icon || it.quick) pressEdge(it); else it.el.click(); }   /* the hub's own control: its own route / dialog / link */
          return;
        }
        if (e.target.closest('a')) closeMore();
      });
    }
    var open = sheet.hidden;
    if (!open) { closeMore(true); return; }
    paintMore();
    moreFrom = btn;
    sheet.hidden = false; scrim.hidden = false;
    btn.setAttribute('aria-expanded', 'true');
    var a = sheet.querySelector('.sc-more__a'); if (a) a.focus();
  }
  /* The hub yields Escape and Tab while More is open, even if its capture listener was registered first. */
  window.addEventListener('keydown', function (e) {
    if (!sheet || sheet.hidden) return;
    if (e.key === 'Escape') { e.preventDefault(); e.stopImmediatePropagation(); closeMore(true); return; }
    if (e.key !== 'Tab') return;
    var f = [].slice.call(sheet.querySelectorAll('a[href],button:not([disabled])')).filter(function (x) { return x.getClientRects().length; });
    if (!f.length) return;
    var a = document.activeElement, first = f[0], last = f[f.length - 1];
    if (!sheet.contains(a) || (e.shiftKey ? a === first : a === last)) { e.preventDefault(); e.stopImmediatePropagation(); (e.shiftKey ? last : first).focus(); }
  }, true);

  function go(key, e) {
    if (key === 'edge') {                                     /* the phone Edge tab: the last edge tool used, EV first */
      var items = hub() ? edgeItems() : [];
      if (items.length) { if (e) e.preventDefault(); pressEdge(lastEdge(items)); sync(); }
      return;
    }
    var n = NAV.filter(function (x) { return x[0] === key; })[0];
    if (!n) return;
    if (key === 'board' && hub()) {
      /* the Board tab over Line moves or Lines differ, an open card included: the plain board again (views.js) */
      if (window.ScoutV3.views && window.ScoutV3.views.plain()) { if (e) e.preventDefault(); sync(); return; }
      var on = document.getElementById('hub-board-section'), list = document.getElementById('hub-center'), shut = document.querySelector('#hub-card:not([hidden]) [data-hub="card-close"]');
      if (shut) {                                             /* over an open card: the card goes, the list stays where it was */
        shut.click();
        if (on && !on.hidden) { if (e) e.preventDefault(); sync(); return; }      /* (a card out of My slip closes onto Slips: the board is still to come) */
      } else if (on && !on.hidden) {                          /* a second tap: Props, from any other view of the board, at the top (the installed app's run up: app-feel.js) */
        listLines();
        if (list && !root.hasAttribute('data-app-feel') && e && e.target.closest('.sc-v3-tabs')) list.scrollTo({top: 0, behavior: window.matchMedia('(prefers-reduced-motion:reduce)').matches ? 'auto' : 'smooth'});
      }
    }
    var b = hub() && hubBtn(n[2]);
    if (b) { if (e) e.preventDefault(); b.click(); paintCurrent(); }
    /* no open hub: the link's own route (the hub's V2 hash) opens it, as any member link does */
  }
  function onClick(e) {
    var a = e.target.closest('[data-v3-nav],[data-v3]');
    if (!a) return;
    var act = a.getAttribute('data-v3');
    if (act === 'theme') { setTheme(theme() === 'light' ? 'dark' : 'light'); return; }
    if (act === 'more') { e.preventDefault(); openMore(a); return; }
    if (act === 'search') {
      var q = document.getElementById('hub-q');
      if (hub() && q) { var bs = document.getElementById('hub-board-section'); if (!bs || bs.hidden) go('board', null);   /* a search on the board stays in its view */ setTimeout(function () { q.focus(); }, 0); } else location.assign(B + '#/board');
      return;
    }
    go(a.getAttribute('data-v3-nav'), e);
  }
  bar.addEventListener('click', onClick);
  tabs.addEventListener('click', onClick);
  /* the installed app closes the card itself when its lit tab is pressed (app-feel.js); one out of My slip closes onto Slips: the Board tab means the board */
  window.addEventListener('click', function (e) {
    if (!root.hasAttribute('data-app-feel') || !e.target.closest || !e.target.closest('.sc-v3-tabs [data-v3-nav="board"]') || !document.querySelector('#hub-card:not([hidden])')) return;
    setTimeout(function () { var on = document.getElementById('hub-board-section'); if (hub() && on && on.hidden) go('board', null); }, 0);
  }, true);
  tabs.addEventListener('keydown', function (e) {               /* the phone More tab is a link styled as a button: Space opens it too */
    var a = e.target.closest && e.target.closest('[data-v3="more"]');
    if (a && (e.key === ' ' || e.key === 'Spacebar')) { e.preventDefault(); openMore(a); }
  });
  document.querySelectorAll('.sc-v3-bar [data-v3="more"], .sc-v3-tabs [data-v3="more"]').forEach(function (b) { b.setAttribute('aria-controls', 'sc-v3-more'); b.setAttribute('aria-haspopup', 'dialog'); });

  /* current section + counts mirror the hub's own (its sidebar's aria-current, slip count, alert counts) */
  function currentKey() {
    var h = document.getElementById('u-hub');
    if (h && !h.hidden) {
      var cur = h.querySelector('.h-sidebar [data-hub="section"][aria-current="page"]');
      if (cur) { var id = cur.getAttribute('data-id'); for (var i = 0; i < NAV.length; i++) if (NAV[i][2] === id) return NAV[i][0]; }
    }
    var m = location.hash.match(/^#\/(\w+)/), k = m ? m[1] : 'board';
    return {slips: 'slips', results: 'record', record: 'record', picks: 'picks', tools: 'tools', alerts: 'tools', ev: 'ev', arb: 'arb', books: 'books'}[k] || 'board';
  }
  function paintCurrent() {
    var k = currentKey(), ek = edgeNow();                     /* header: the hub section on screen; the Edge strip marks the tool */
    bar.querySelectorAll('.sc-nav [data-v3-nav]').forEach(function (a) { if (a.getAttribute('data-v3-nav') === k) a.setAttribute('aria-current', 'page'); else a.removeAttribute('aria-current'); });
    // Keep the indicator on the real set of destinations (Edge and Record can
    // be absent). Count links in this pass, without measuring tabs or scrolling.
    var tk = ek ? 'edge' : k, slot = -1, count = 0;
    tabs.querySelectorAll('[data-v3-nav]').forEach(function (a) {
      var on = !a.hidden && a.getAttribute('data-v3-nav') === tk;
      if (on) slot = count;
      if (!a.hidden) count++;
      if (on !== a.hasAttribute('aria-current')) {
        if (on) a.setAttribute('aria-current', 'page'); else a.removeAttribute('aria-current');
      }
    });
    var more = tabs.querySelector('[data-v3="more"]');
    if (slot < 0) {
      if (!more.hasAttribute('aria-current')) more.setAttribute('aria-current', 'page');
      slot = count;
    } else more.removeAttribute('aria-current');
    if (tabs.style.getPropertyValue('--sc-tab-n') !== String(count + 1)) tabs.style.setProperty('--sc-tab-n', count + 1);
    if (tabs.style.getPropertyValue('--sc-tab-i') !== String(slot)) tabs.style.setProperty('--sc-tab-i', slot);
  }
  function text(id) { var el = document.getElementById(id); return el ? (el.textContent || '').trim() : ''; }
  /* speed-1217: a badge is written only when its number changed (the same text written again restyles the whole page) */
  var FAST = window.scoutFast === true;
  function put(b, t) { if (!FAST || b.textContent !== t) b.textContent = t; }
  function paintCounts() {
    var n = text('hub-tab-slip-n') || text('hub-slip-count') || '0';
    document.querySelectorAll('[data-v3-count="slip"]').forEach(function (b) { put(b, n); });
    var pill = bar.querySelector('.sc-slip');
    pill.classList.toggle('has-items', n !== '0' && n !== '');
    var al = text('hub-alert-count'), alm = text('hub-alert-count-m') || al;
    bar.querySelectorAll('[data-v3-count="alerts"]').forEach(function (b) { put(b, al); });
    tabs.querySelectorAll('[data-v3-count="alerts-m"]').forEach(function (b) { put(b, alm); });
  }
  function paintNav() {
    var h = document.getElementById('u-hub');
    bar.querySelectorAll('.sc-nav [data-v3-nav]').forEach(function (a) {
      var k = a.getAttribute('data-v3-nav');
      if (OPTIONAL[k]) a.hidden = !(h && hubBtn(NAV.filter(function (n) { return n[0] === k; })[0][2]));
    });
    /* phone: Edge takes Record's place once the hub has an edge tool (Record is then in More's Grader group) */
    var edge = !!(h && hubBtn('ev') || h && hubBtn('arb') || h && hubBtn('books')), et = tabs.querySelector('[data-v3-nav="edge"]'), rt = tabs.querySelector('[data-v3-nav="record"]');
    if (et.hidden === edge) et.hidden = !edge;
    if (rt && rt.hidden !== edge) rt.hidden = edge;
  }
  /* Tools (v3 only): with EV / Arbitrage on, the combined price sheet is not repeated in Tools (it is those two pages) and the two
     cards that led to it
     name them: "EV" and "Arbitrage", opening the pages. The hub repaints Tools, so this runs on each sync; the CSS does the hiding. */
  function tidyTools() {
    var body = document.getElementById('hub-tools-body'), h = document.getElementById('u-hub');
    if (!body || !h) return;
    var ev = !!hubBtn('ev'), arb = !!hubBtn('arb');
    root.classList.toggle('sc-v3-has-edge', ev || arb);
    body.querySelectorAll('.h-tool-grid article').forEach(function (art) {
      var to = art.querySelector('[data-hub="section"][data-id="ev"]') ? 'ev' : art.querySelector('[data-hub="mt-jump"]') && arb ? 'arb' : '';
      if (!to || art.getAttribute('data-v3-tool') === to) return;
      art.setAttribute('data-v3-tool', to);
      var eye = art.querySelector('.h-eyebrow'), t = art.querySelector('h2'), p = art.querySelector('p'), links = art.querySelector('.h-tool-links');
      if (eye) eye.textContent = 'EDGE';
      if (t) t.textContent = to === 'ev' ? 'EV' : 'Arbitrage';
      if (to === 'arb' && p) p.textContent = 'Lines where two books let you bet both sides and win either way.';
      if (links) links.innerHTML = '<button data-hub="section" data-id="' + to + '">Open ' + (to === 'ev' ? 'EV' : 'Arbitrage') + '</button>';
    });
  }
  var queued = false;
  function sync() {
    if (queued) return; queued = true;
    (window.requestAnimationFrame || setTimeout)(function () { queued = false; paintNav(); paintStrip(); paintCurrent(); paintCounts(); tidyTools(); });
  }
  var watching = null;
  function watchHub(h) {
    if (watching === h) return;
    watching = h;
    new MutationObserver(sync).observe(h, {subtree: true, childList: true, characterData: true, attributes: true, attributeFilter: ['aria-current', 'hidden', 'aria-expanded', 'aria-pressed']});
    var fns = hubFns; hubFns = [];
    fns.forEach(function (fn) { try { fn(h); } catch (e) { /* page group bug: keep the shell */ } });
    sync();
  }
  if (document.getElementById('u-hub')) watchHub(document.getElementById('u-hub'));
  else {
    var mo = new MutationObserver(function () { var h = document.getElementById('u-hub'); if (h) { mo.disconnect(); watchHub(h); } });
    mo.observe(document.body, {childList: true});
  }
  window.addEventListener('hashchange', sync);
  window.addEventListener('popstate', sync);
  sync();
})();
