/* v3 page-tours.js - changelog-bell-1220 (WAVE_B_SPEC S22: "Page tours (extends tour-1220) ... replayable from ?: Board 4, Card 3,
   Games 5, Heat 2, Discrepancies 3, Split 3, EV Advanced 3; each stop explains one ledger number"). Last part of /v3/member.js while
   SCOUT_WB_POLISH=1, after tour.js and bell.js. Runs on the walkthrough's own engine (window.scoutTour.run({id, steps})): the same
   spotlight, coach card, keys, focus trap and phone placement; a page tour never writes the walkthrough's seen key and never opens
   by itself. A step whose element is not on this page is skipped (the engine's rule), so a page shows only what it has.

   The "?" button (header, beside the bell) opens a small menu for the page on screen: Tour this page (N steps), Watch 60 s (a
   site-hosted clip from content/whatsnew.json "videos", only when one is set), the full walkthrough, What everything does, What's new.
   Each page tour that closes sends one POST /api/upgrade/tour-step {tour, seen: [step ids], done} (aggregate counts, no member id;
   /admin/tour_steps.json shows the drop-off). Step ids match bell_feed.TOURS.

   Integration contract (Codex's research UI, codex/research-upgrade-1220): every step first looks for [data-tour-anchor="<tour>-<step>"],
   then the selectors below. Page detection reads .rx-tabs [data-rx="pane"][aria-pressed="true"][data-rid] (games, community, gaps),
   the hub's By game view (#hub-games-body, #/games), Lines differ (#hub-diff pressed), #hub-ev-section / #hub-price-worksheet and the open
   card (#hub-detail>.h-card-head; Splits = .v3s-filter / .v3s-step). */
(function () {
  'use strict';
  var V = window.ScoutV3, T = window.scoutTour;
  if (!V || !T || !T.run || window.scoutPageTours) return;
  var D = document, esc = V.esc;
  var SEEN_KEY = 'scout-page-tours-v1';
  var ICON = {
    help: '<b aria-hidden="true">?</b>',
    tour: '<svg viewBox="0 0 20 20" aria-hidden="true"><circle cx="10" cy="10" r="7"/><path d="M12.9 7.1l-1.7 4.1-4.1 1.7 1.7-4.1z"/></svg>',
    play: '<svg viewBox="0 0 20 20" aria-hidden="true"><circle cx="10" cy="10" r="7"/><path d="M8.5 7.2l4.3 2.8-4.3 2.8z"/></svg>',
    guide: '<svg viewBox="0 0 20 20" aria-hidden="true"><path d="M4 4.5h4.5A1.5 1.5 0 0110 6v10a1.5 1.5 0 00-1.5-1.5H4zM16 4.5h-4.5A1.5 1.5 0 0010 6v10a1.5 1.5 0 011.5-1.5H16z"/></svg>',
    news: '<svg viewBox="0 0 20 20" aria-hidden="true"><path d="M4 4.5h12v11H4z"/><path d="M7 8h6M7 11h6M7 14h3"/></svg>'
  };
  function vis(el) { return T.vis ? T.vis(el) : !!(el && el.getClientRects().length); }
  function anchor(tour, step) { var el = D.querySelector('[data-tour-anchor="' + tour + '-' + step + '"]'); return vis(el) ? el : null; }
  function one(sels) { for (var i = 0; i < sels.length; i++) { var l = D.querySelectorAll(sels[i]); for (var j = 0; j < l.length; j++) if (vis(l[j])) return l[j]; } return null; }
  function pick(tour, step, sels) { return function () { return anchor(tour, step) || one(sels); }; }
  function txt(el) { return el ? (el.textContent || '').replace(/\s+/g, ' ').trim() : ''; }
  function me() { try { return typeof window.GraderMe === 'function' ? window.GraderMe() || {} : {}; } catch (e) { return {}; } }
  function ready() { return Promise.resolve(true); }

  /* ------------------------------------------------------------------ which page is on screen */
  function pane() { var b = D.querySelector('.rx-tabs [data-rx="pane"][aria-pressed="true"]'); return b && vis(b) ? b.getAttribute('data-rid') : null; }
  function slipFeed() { return shown('hub-board-section') && !!one(['.cs-feed']); }        /* research-community.js, on screen */
  function hubOpen() { var h = D.getElementById('u-hub'); return !!(h && !h.hidden); }
  function shown(id) { var el = D.getElementById(id); return !!(el && !el.hidden && vis(el)); }
  function page() {
    if (!hubOpen()) return null;
    if (T.cardOpen && T.cardOpen()) {
      var sp = D.querySelector('[data-v3p-tab="splits"][aria-selected="true"]');
      return sp || anchor('split', 'filters') ? 'split' : 'card';
    }
    var p = pane();
    if (p === 'games' || shown('hub-games-body') || /^#\/games(?:[?&]|$)/.test(location.hash)) return 'games';
    if (p === 'community') return 'heat';
    if (p === 'gaps') return 'discrepancies';
    if (shown('hub-price-worksheet') || shown('hub-ev-section')) return 'ev';
    if (!shown('hub-board-section')) return null;
    var df = D.getElementById('hub-diff');                       /* Lines differ: a board filter, so only while the board is on screen */
    return (df && df.getAttribute('aria-pressed') === 'true') || /[?&]v3=differ(?:&|$)/.test(location.hash) ? 'discrepancies' : 'board';
  }
  var NAME = {board: 'Board', card: 'Player card', games: 'Games', heat: 'Community', discrepancies: 'Lines differ', split: 'Splits', ev: 'EV'};

  /* ------------------------------------------------------------------ the tours (ids = bell_feed.TOURS) */
  function row() {
    var rs = [].slice.call(D.querySelectorAll('#hub-rows>tr[data-record]')).filter(vis).slice(0, 12);
    return rs.filter(function (r) { return r.querySelector('.h-grade') && r.querySelector('[data-hub="add"]'); })[0] || rs[0] || null;
  }
  var TOURS = {
    board: [
      {id: 'filters', title: 'Filters and saved views', has: function () { return true; }, prep: ready,
        target: pick('board', 'filters', ['#hub-filters-toggle', '#hub-views-toggle', '.rx-actions [data-rx="filters"]']),
        body: function () { return '<p>Narrow the board by stat, league, side and minimum grade. Save the set under <b>Views</b>: when new lines match it, the bell lists them with Grader\u2019s number.</p>'; }},
      {id: 'row', title: 'Grader\u2019s number on every line', has: function () { return true; }, prep: function () { return T.ensureBoard ? T.ensureBoard() : ready(); },
        target: function () { return anchor('board', 'row') || row(); },
        body: function (el) {
          var d = el && el.querySelector('.h-direction');
          var s = d ? (txt(d.querySelector('b')) || txt(d)).replace(/[\u25b2\u25bc]/g, '').trim() + ' ' + txt(d.querySelector('span')) : '';
          return '<p>' + (s.trim() ? '<b>' + esc(s.trim()) + '</b> is' : 'Each row ends in') + ' Grader\u2019s side and the model estimate that it comes in at this exact line, on this app.</p>' +
            '<p>Edge, where shown, is that chance against what one pick needs on the app\u2019s entry.</p>';
        }},
      {id: 'grade', title: 'Letter, Lean and stake', has: function () { return true; }, prep: ready,
        target: function () { var a = anchor('board', 'grade'), r = a ? null : row(); return a || (r && r.querySelector('.h-grade')) || null; },
        body: function (el) {
          return '<p>' + (el && el.classList.contains('h-grade') ? '<b>' + esc(txt(el)) + '</b>: the' : 'The') + ' letter ranks the chance. <b>Lean Over</b> or <b>Lean Under</b> is Grader\u2019s side on a line without a letter. The stake is Grader\u2019s units. Goblins, demons and alternate lines name the standard line\u2019s grade.</p>' +
            '<p>Open the player for the evidence behind it.</p>';
        }},
      {id: 'add', title: 'Add, recheck, Auto-build', has: function () { return true; }, prep: ready,
        target: function () { var r = row(); return anchor('board', 'add') || (r && r.querySelector('[data-hub="add"]')); },
        body: function () { return '<p><b>Add</b> puts Grader\u2019s side on your slip. Legs are rechecked before you track, and <b>Auto-build</b> can build slips around one pick or one game.</p>'; }}
    ],
    card: [
      {id: 'stepper', title: 'Test another line', has: function () { return true; }, prep: ready,
        target: pick('card', 'stepper', ['#hub-detail .v3s-step']),
        body: function () { return '<p>Step the line up or down to see Grader\u2019s chance at that number. The letter and stake stay on the line the app offers.</p>'; }},
      {id: 'split', title: 'Splits', has: function () { return true; }, prep: ready,
        target: pick('card', 'split', ['#hub-detail .v3s-filter', '#hub-detail [data-v3p-tab="splits"]']),
        body: function () { return '<p>Filter past games by map, opponent, LAN or online and more. The card shows how many games are left and Grader\u2019s chance on them, apart from the official grade.</p>'; }},
      {id: 'evidence', title: 'Evidence', has: function () { return true; }, prep: ready,
        target: pick('card', 'evidence', ['#hub-detail .v3p-tabs3__in [data-v3p-tab="evidence"]', '#hub-detail [data-hub="card-tab"][data-id="evidence"]', '#hub-detail [data-v3p-tab="evidence"]']),
        body: function () {
          var g = (me().features || {}).genie === true;
          return '<p>What supports Grader\u2019s side, what works against it, and context, each with its sample size.' + (g ? ' <b>Ask</b> takes a question about this line and answers from its saved Grader data.' : '') + '</p>';
        }}
    ],
    games: [
      {id: 'card', title: 'One card per game', has: function () { return true; }, prep: ready,
        target: pick('games', 'card', ['.rx-game', '#hub-games-body .h-game-card']),
        body: function () { return '<p>Start time, the two sides and the apps with props on this game.</p>'; }},
      {id: 'price', title: 'Win chance from the prices', has: function () { return true; }, prep: ready,
        target: pick('games', 'price', ['.rx-game .rx-money', '.rx-game .rx-novig']),
        body: function () { return '<p>Each side\u2019s chance to win from the books\u2019 prices, with the bookmaker\u2019s margin taken out.</p>'; }},
      {id: 'form', title: 'Recent margins', has: function () { return true; }, prep: ready,
        target: pick('games', 'form', ['.rx-game .rx-margins']),
        body: function () { return '<p>Each side\u2019s last results, newest first, by margin.</p>'; }},
      {id: 'props', title: 'Graded props in this game', has: function () { return true; }, prep: ready,
        target: pick('games', 'props', ['.rx-game [data-hub="game-board"]', '#hub-games-body .h-game-card [data-hub]']),
        body: function () { return '<p>Opens every prop in this game with Grader\u2019s side, chance and letter or Lean.</p>'; }},
      {id: 'build', title: 'Build around this game', has: function () { return true; }, prep: ready,
        target: pick('games', 'build', ['.rx-game [data-rx="build"]']),
        body: function () { return '<p><b>Auto-build</b> makes slips from this game\u2019s graded props for the app you choose. Review each slip before you use it.</p>'; }}
    ],
    heat: [
      /* community-1223: the feed of members' slips has its own two texts; Most tracked keeps the older ones */
      {id: 'crowd', get title() { return slipFeed() ? 'Slips members shared' : 'Where members are'; }, has: function () { return true; }, prep: ready,
        target: pick('heat', 'crowd', ['.cs-feed .cs-card:not(.cs-ours)', '.cs-feed .cs-empty', '.cs .cs-tabs', '.rx-rank']),
        body: function () { return slipFeed() ? '<p>Slips other members made. The letters, chances and stakes are Grader\u2019s and stay as they were when a slip was shared; a line that moved since says <b>now</b> and the new number.</p>' : '<p>The share of members\u2019 tracked picks on each side of a line: each person\u2019s latest side counts once, and a line shows only when at least 10 members tracked it.</p>'; }},
      {id: 'grader', get title() { return slipFeed() ? 'Add it, or share yours' : 'Grader next to the crowd'; }, has: function () { return true; }, prep: ready,
        target: pick('heat', 'grader', ['.cs-feed .cs-add', '.rx-bar .rx-share-slip', '.rx-scroll']),
        body: function () { return slipFeed() ? '<p><b>Add to my slip</b> takes the picks that are still open, at the line now. <b>Share</b> puts your own slip here; you see exactly what others will see first.</p>' : '<p>Grader\u2019s side and its chance for the crowd\u2019s side. A note marks a line where the crowd\u2019s side sits below break-even or where Grader takes the other side.</p>'; }}
    ],
    discrepancies: [
      {id: 'pair', title: 'Two apps, two lines', has: function () { return true; }, prep: ready,
        target: pick('discrepancies', 'pair', ['.rx-pair', '#hub-rows>tr[data-record]']),
        body: function () { return '<p>The same player and stat at different lines on two apps.</p>'; }},
      {id: 'chance', title: 'Grader\u2019s chance at each line', has: function () { return true; }, prep: ready,
        target: pick('discrepancies', 'chance', ['.rx-pair .rx-track', '#hub-rows>tr[data-record] .h-direction']),
        body: function () { return '<p>For an Over the lower line is the easier one, for an Under the higher one. Each end shows Grader\u2019s chance at its own line.</p>'; }},
      {id: 'payout', title: 'Gap and payout', has: function () { return true; }, prep: ready,
        target: pick('discrepancies', 'payout', ['.rx-pair .rx-distance', '#hub-rows .h-gap']),
        body: function () { return '<p>How far apart the two lines are. Payouts can differ between apps, so a gap alone is not a better entry.</p>'; }}
    ],
    split: [
      {id: 'filters', title: 'Pick the games', has: function () { return true; }, prep: ready,
        target: pick('split', 'filters', ['#hub-detail .v3s-filter']),
        body: function () { return '<p>Choose maps, opponent rank, LAN or online and more. <b>Tonight</b> sets the filters to this match\u2019s setting.</p>'; }},
      {id: 'sample', title: 'The sample', has: function () { return true; }, prep: ready,
        target: pick('split', 'sample', ['#hub-detail .v3s-readout']),
        body: function () { return '<p>How many past games are left, how many went over and under this line, and the average.</p>'; }},
      {id: 'chance', title: 'Grader\u2019s chance on this sample', has: function () { return true; }, prep: ready,
        target: pick('split', 'chance', ['#hub-detail .v3s-estimate']),
        body: function () { return '<p>Worked out on the filtered games only and kept apart from the official grade. With too few maps it is not shown.</p>'; }}
    ],
    ev: [
      {id: 'fair', title: 'Fair price', has: function () { return true; }, prep: ready,
        target: pick('ev', 'fair', ['#hub-price-worksheet', '#hub-ev-section .h-sec-head', '#hub-ev-section']),
        body: function () { return '<p>The books\u2019 prices with their margin taken out, against what one pick needs on the app\u2019s entry.</p>'; }},
      {id: 'kelly', title: 'Kelly size', has: function () { return true; }, prep: ready,
        target: pick('ev', 'kelly', []),
        body: function () { return '<p>A size from the fair price and your Kelly fraction, labelled Kelly. It is separate from Grader\u2019s own stake.</p>'; }},
      {id: 'grader', title: 'Grader\u2019s chance next to it', has: function () { return true; }, prep: ready,
        target: pick('ev', 'grader', []),
        body: function () { return '<p>Grader\u2019s chance on the same side, so you can see where the model and the market agree.</p>'; }}
    ]
  };

  /* ------------------------------------------------------------------ counts + device memory */
  function seenTours() { try { return JSON.parse(localStorage.getItem(SEEN_KEY) || '{}') || {}; } catch (e) { return {}; } }
  function markTour(id) { var s = seenTours(); s[id] = 1; try { localStorage.setItem(SEEN_KEY, JSON.stringify(s)); } catch (e) { /* blocked */ } }
  D.addEventListener('scout:tour-end', function (e) {
    var d = e.detail || {};
    if (!d.id || !TOURS[d.id]) return;
    markTour(d.id);
    paintHelp();
    var token = new URLSearchParams(location.search).get('token');
    if (token) return;                                          /* the owner's token preview is not a member: nothing is counted */
    try {
      fetch('/api/upgrade/tour-step', {method: 'POST', credentials: 'same-origin', keepalive: true, headers: {'Content-Type': 'application/json'},
        body: JSON.stringify({tour: d.id, seen: (d.seen || []).slice(0, 12), done: d.done === true})}).catch(function () { /* a count, never retried */ });
    } catch (x) { /* old browser */ }
  });
  function steps(id) { return (TOURS[id] || []).filter(function (s) { try { return !!s.target(); } catch (e) { return false; } }); }
  function run(id) {
    var list = TOURS[id];
    if (!list || T.on()) return false;
    closeHelp();
    return T.run({id: id, steps: list, from: btn});
  }

  /* ------------------------------------------------------------------ the "?" button and its menu */
  var btn = null, menu = null, videos = {};
  function mount() {
    var end = D.querySelector('.sc-v3-bar .sc-appbar__end');
    if (!end || end.querySelector('[data-v3-help]')) return !!end;
    btn = D.createElement('button');
    btn.type = 'button'; btn.className = 'sc-iconbtn sc-helpbtn'; btn.setAttribute('data-v3-help', '');
    btn.setAttribute('aria-haspopup', 'menu'); btn.setAttribute('aria-expanded', 'false'); btn.setAttribute('aria-label', 'How this page works');
    btn.innerHTML = ICON.help;
    var bell = end.querySelector('[data-v3-bell]');
    end.insertBefore(btn, bell ? bell.nextSibling : end.firstChild);
    btn.addEventListener('click', function () { if (menu && !menu.hidden) closeHelp(); else openHelp(); });
    return true;
  }
  function paintHelp() {
    if (!btn) return;
    var p = page(), s = seenTours(), fresh = !!(p && TOURS[p] && !s[p] && steps(p).length);
    btn.classList.toggle('is-fresh', fresh && seenMain());   /* a dot until this page's tour ran once, after the walkthrough */
  }
  function seenMain() { try { return localStorage.getItem(T.key) !== null; } catch (e) { return false; } }
  function openHelp() {
    var p = page(), n = p ? steps(p).length : 0;
    if (!menu) {
      menu = D.createElement('div');
      menu.className = 'sc-help'; menu.id = 'sc-help'; menu.setAttribute('role', 'menu'); menu.hidden = true;
      D.body.appendChild(menu);
      if (V._keepLive) V._keepLive(menu);
      menu.addEventListener('click', function (e) {
        var b = e.target.closest('[data-help]');
        if (!b) return;
        var a = b.getAttribute('data-help');
        closeHelp();
        if (a === 'page') run(b.getAttribute('data-id'));
        else if (a === 'video') playVideo(b.getAttribute('data-src'));
        else if (a === 'tour') setTimeout(function () { T.start(); }, 0);
        else if (a === 'guide') T.guide();
        else if (a === 'news' && window.scoutBell) window.scoutBell.open('news');
      });
      menu.addEventListener('keydown', function (e) {
        if (e.key === 'Escape' || e.key === 'Esc') { e.stopPropagation(); closeHelp(); btn.focus(); }
        if (e.key === 'ArrowDown' || e.key === 'ArrowUp') {
          var it = [].slice.call(menu.querySelectorAll('[role="menuitem"]')), i = it.indexOf(D.activeElement);
          e.preventDefault(); it[(i + (e.key === 'ArrowDown' ? 1 : it.length - 1)) % it.length].focus();
        }
      });
    }
    var v = p && videos[p];
    menu.innerHTML = '<div class="sc-help__h">' + esc(p ? NAME[p] : 'Help') + '</div>' +
      (p && n ? '<button type="button" role="menuitem" data-help="page" data-id="' + p + '">' + ICON.tour + '<span>Tour this page</span><small>' + n + ' step' + (n > 1 ? 's' : '') + '</small></button>' : '') +
      (v ? '<button type="button" role="menuitem" data-help="video" data-src="' + esc(v) + '">' + ICON.play + '<span>Watch 60 s</span></button>' : '') +
      '<button type="button" role="menuitem" data-help="tour">' + ICON.tour + '<span>Take the full tour</span></button>' +
      '<button type="button" role="menuitem" data-help="guide">' + ICON.guide + '<span>What everything does</span></button>' +
      (window.scoutBell ? '<button type="button" role="menuitem" data-help="news">' + ICON.news + '<span>What\u2019s new</span></button>' : '');
    menu.hidden = false;
    btn.setAttribute('aria-expanded', 'true');
    var r = btn.getBoundingClientRect(), w = Math.min(320, innerWidth - 24);
    menu.style.left = Math.round(Math.max(12, Math.min(innerWidth - w - 12, r.right - w))) + 'px';
    menu.style.top = Math.round(r.bottom + 8) + 'px';
    var f = menu.querySelector('[role="menuitem"]'); if (f) f.focus({preventScroll: true});
  }
  function closeHelp() { if (menu) menu.hidden = true; if (btn) btn.setAttribute('aria-expanded', 'false'); }
  D.addEventListener('click', function (e) {
    if (menu && !menu.hidden && e.target.closest && !e.target.closest('#sc-help') && !e.target.closest('[data-v3-help]')) closeHelp();
  });
  function playVideo(src) {
    if (!/^\/media\/[a-z0-9-]{1,40}\.(mp4|webm)$/.test(src || '')) return;
    var d = D.createElement('dialog');
    d.className = 'sc-video'; d.setAttribute('aria-label', 'Video guide');
    d.innerHTML = '<video src="' + esc(src) + '" controls playsinline autoplay></video><button type="button" aria-label="Close video">\u00d7</button>';
    D.body.appendChild(d);
    if (V._keepLive) V._keepLive(d);
    d.querySelector('button').addEventListener('click', function () { d.close(); });
    d.addEventListener('close', function () { d.remove(); if (btn) btn.focus(); });
    try { d.showModal(); } catch (e) { d.setAttribute('open', ''); }
  }
  /* the video paths ride on the bell doc (whatsnew.member_doc videos): bell.js says when it has read it; no request of its own */
  D.addEventListener('scout:bell-doc', function (e) {
    var d = e.detail || {};
    videos = d.whatsnew && d.whatsnew.videos && typeof d.whatsnew.videos === 'object' ? d.whatsnew.videos : {};
  });

  mount();
  if (!btn) { var mo = new MutationObserver(function () { if (mount()) { mo.disconnect(); paintHelp(); } }); mo.observe(D.body, {childList: true}); }
  V.onHub(function (h) {
    var t = 0;
    new MutationObserver(function () { clearTimeout(t); t = setTimeout(paintHelp, 400); }).observe(h, {subtree: true, attributes: true, attributeFilter: ['hidden', 'aria-pressed']});
    addEventListener('hashchange', function () { setTimeout(paintHelp, 300); });
    paintHelp();
  });
  window.scoutPageTours = {run: run, page: page, steps: function (id) { return steps(id).map(function (s) { return s.id; }); }, tours: TOURS};
})();
