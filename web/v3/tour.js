/* v3 tour.js - tour-1220 (owner 2026-11-20 "add a tutorial on what everything does to the site", 2026-12-20 "make a walk through for
   the grader"). The last part of the member bundle (ui_v3.BUNDLES), left out entirely when SCOUT_TOUR=0 (ui_v3.tour_on).

   Two things, display only (no request of its own, no grade, chance, side, stake or flag read or changed):
   1. The walkthrough: a spotlight + coach card over the REAL member UI (sport tabs, a board row, its line chips, a player card and its
      research tabs, the slip, the Edge tools, Pick of the Day, My picks, Public Record, More). A step whose element or feature is not on
      this member's page is skipped. Desktop anchors to the header, phone to the bottom bar / More. Next / Back / Skip, a step counter,
      Esc closes, focus stays in the card, each step is announced (aria-live), 44 px targets, reduced motion respected.
      It opens by itself once per device (localStorage KEY, versioned: a later tour takes a new key), only over the plain board: never
      over a deep link that opened a card or another section, an owner token link, a sign-in notice, an open sheet or dialog. The key is
      written when it opens, so Skip, Esc, Finish or a reload never shows it again. From then on: More > Help > Take the tour.
   2. "What everything does": a full guide inside the hub at #/tools?v3=guide (over the hub's Tools section, as Pick of the Day and
      Moneylines do), every feature grouped, sections hidden when the feature is off for this member. Its wording follows the code it
      describes (the hub's own member strings where they exist).

   What this member has comes from what the page already loaded: window.GraderMe() (upgrade-hub.js: the /me features and sports, read
   only) and the hub's own nodes (sidebar sections, quick filters, POTD entry). Nothing is fetched. Overlay nodes outside the hub are kept
   live (ScoutV3._keepLive): the open hub makes every other child of <body> inert.

   tour-update-1221: the features added since 8d2a06431, each gated on what this page loaded (read only, never written):
   - steps "Research views" (the board's .rx-bar, window.ScoutResearch) and "Notifications and help" (the header bell / "?",
     window.scoutBell / scoutPageTours, SCOUT_WB_POLISH); the Research tabs step names each card tab on its own (no generic text);
     the Slip step names Slip check / Explain this slip when distinct.css is in the bundle (cssHas: ui_v3.bundle adds it iff on).
   - guide: "Research views", "Notifications, What's new and Community", card tabs, slip check, My picks additions, Sportsbook slip,
     Price research, exchange and extra app buttons, the "?" button.
   - a shared research view (/?research=...#/board?..., research.js share()) is a deep link: the tour never opens by itself over it.
   bell.js, page-tours.js and distinct.js load after this file: they are read inside has / target / guideSections only. */
(function () {
  'use strict';
  var V = window.ScoutV3;
  if (!V || !{cs2: 1, lol: 1, sports: 1, 'sports-results': 1}[V.page] || window.scoutTour) return;
  var D = document, root = D.documentElement, esc = V.esc;
  var KEY = 'scout-tour-v1';
  var START_HASH = location.hash, START_SEARCH = location.search;
  var GUIDE_HASH = '#/tools?v3=guide';
  var ICON_TOUR = '<svg viewBox="0 0 20 20" aria-hidden="true"><circle cx="10" cy="10" r="7"/><path d="M12.9 7.1l-1.7 4.1-4.1 1.7 1.7-4.1z"/></svg>';
  var ICON_GUIDE = '<svg viewBox="0 0 20 20" aria-hidden="true"><path d="M4 4.5h4.5A1.5 1.5 0 0110 6v10a1.5 1.5 0 00-1.5-1.5H4zM16 4.5h-4.5A1.5 1.5 0 0010 6v10a1.5 1.5 0 011.5-1.5H16z"/></svg>';
  var ICON_X = '<svg viewBox="0 0 20 20" aria-hidden="true"><path d="M5.5 5.5l9 9M14.5 5.5l-9 9"/></svg>';

  function $(id) { return D.getElementById(id); }
  function hub() { var h = $('u-hub'); return h && !h.hidden ? h : null; }
  function hubBtn(id) { return D.querySelector('#u-hub .h-sidebar [data-hub="section"][data-id="' + id + '"]'); }
  function vis(el) {
    if (!el || !el.isConnected || el.hidden || el.closest('[hidden]')) return false;
    var r = el.getBoundingClientRect();
    return r.width > 0 && r.height > 0;
  }
  function first(sels) { for (var i = 0; i < sels.length; i++) { var el = D.querySelector(sels[i]); if (vis(el)) return el; } return null; }
  function reduced() { return matchMedia('(prefers-reduced-motion: reduce)').matches; }
  function txt(el) { return el ? (el.textContent || '').replace(/\s+/g, ' ').trim() : ''; }
  function list(a) { return a.length < 2 ? a.join('') : a.slice(0, -1).join(', ') + ' and ' + a[a.length - 1]; }
  function wait(fn, ms) {
    return new Promise(function (done) {
      var end = Date.now() + (ms || 6000);
      (function tick() {
        var v = null;
        try { v = fn(); } catch (e) { v = null; }
        if (v || Date.now() > end) return done(v || null);
        setTimeout(tick, 80);
      })();
    });
  }
  function me() {
    var m = null;
    try { m = typeof window.GraderMe === 'function' ? window.GraderMe() : null; } catch (e) { m = null; }
    m = m && typeof m === 'object' ? m : {};
    return {features: m.features && typeof m.features === 'object' ? m.features : {}, sports: Array.isArray(m.sports) ? m.sports : [],
      labels: m.labels && typeof m.labels === 'object' ? m.labels : {}, alerts: m.alerts === 'Alerts' ? 'Alerts' : 'Live highlight'};
  }
  function sportNames(m) {
    var news = m.features.new_sports && typeof m.features.new_sports === 'object' ? m.features.new_sports : {};
    return m.sports.map(function (s) { return String(news[s] || m.labels[s] || s.toUpperCase()); });
  }
  /* tour-update-1221: a part this page's /v3/member.css carries (ui_v3.bundle adds distinct.css only while its flags are on); a hit is
     kept, a miss is read again (the sheet may still be loading) */
  var CSS_HIT = {};
  function cssHas(sel) {
    if (CSS_HIT[sel]) return true;
    var hit = false;
    try {
      hit = [].some.call(D.styleSheets, function (s) {
        if (!s.href || s.href.indexOf('/v3/member.css') < 0) return false;
        var r = null;
        try { r = s.cssRules; } catch (e) { r = null; }
        return !!r && [].some.call(r, function (x) { return !!x.selectorText && x.selectorText.indexOf(sel) >= 0; });
      });
    } catch (e) { hit = false; }
    if (hit) CSS_HIT[sel] = true;
    return hit;
  }
  function distinctOn() { return cssHas('.dx-card'); }
  function bellOn() { return !!window.scoutBell; }
  function helpBtn() { var b = D.querySelector('.sc-v3-bar [data-v3-help]'); return vis(b) ? b : null; }
  function researchOn() { return !!(window.ScoutResearch && root.hasAttribute('data-ui-v3')); }
  function seen() { try { return localStorage.getItem(KEY); } catch (e) { return 'blocked'; } }
  function markSeen() { try { localStorage.setItem(KEY, 'seen'); } catch (e) { /* storage blocked: it never opened by itself either */ } }

  /* ------------------------------------------------------------------ what this member's page has (its own nodes, no request) */
  function edgeTools() {
    var out = [], more = D.querySelector('#hub-more'), f = me().features;
    var ev = f.pickem_ev === true ? 'Pick\u2019em legs whose chance from the books beats what the entry needs.' : '';
    if (f.market_tools === true) ev += (ev ? ' ' : '') + 'Sportsbook prices above their fair chance are listed too.';
    if (hubBtn('ev') && ev) out.push(['EV', ev]);
    if (f.market_tools === true && window.ScoutPricing && (hubBtn('ev') || hubBtn('arb'))) {   /* tour-update-1221: pricing.js worksheets (EV: ev; Arbitrage: arb + middles) */
      var pr = [];
      if (hubBtn('ev')) pr.push('In EV, Advanced EV shows the fair price with the bookmaker\u2019s cut taken out and the expected return; its Kelly size is labelled Kelly and is separate from Grader\u2019s stake.');
      if (hubBtn('arb')) pr.push('In Arbitrage, a Stake calculator splits a total across the two sides, and Middles lists two books\u2019 lines far enough apart that both sides can win.');
      out.push(['Price research', pr.join(' ')]);
    }
    if (hubBtn('arb')) out.push(['Arbitrage', 'Lines where two books price the two sides of the same line differently enough to take one side at each.']);
    if ($('hub-movedOnly')) out.push(['Line moves', 'Lines that moved from where they opened; each row shows the line it moved from.']);
    if ($('hub-diff')) out.push(['Lines differ', 'Another book lists a different line for the same player, stat and maps or game. For an Over the lower line is the easier one, for an Under the higher one; payouts can differ.']);
    if (hubBtn('books')) out.push(['Sportsbooks', 'Every book Grader reads, with its open props and when it was last checked, plus NBA and NFL game lines: moneylines, spreads and totals.']);
    if (more && more.querySelector('[data-v3x-ml], a[href$="#moneylines"], a[href*="v3=moneylines"]')) out.push(['Moneylines', 'Series and game winners: compare upcoming games by team, source and time.']);
    return out;
  }
  function potdOn() { return !!(window.scoutPotd || D.querySelector('[data-potd-open], [data-potd-nav]')); }
  function cardLayout3() {
    var v = null;
    try { v = localStorage.getItem('scout-card-layout'); } catch (e) { v = null; }
    return (v || String(window.scoutCardDefault || '1')) === '3';
  }
  var BM_NAME = {top: 'Top picks', corr: 'Correlated', game: 'One game', around: 'Build around a pick', soon: 'Starting soon', watch: 'My watchlist', mixed: 'Mixed sports'};
  var BM_TEXT = {corr: 'Same-game picks that tend to go together.', top: 'Grader\u2019s top-ranked picks for your settings.', game: 'Every pick from one game you choose.',
    around: 'Choose one pick. Every slip includes it.', soon: 'Only games starting in the next few hours.', watch: 'Only players you have starred.',
    mixed: 'Two or more sports on every slip. PrizePicks.'};
  function modes(m) {
    var bm = m.features.build_modes && typeof m.features.build_modes === 'object' ? m.features.build_modes : null;
    if (!bm) return [];                                       /* no mode buttons on Auto-build without build_modes */
    var got = Array.isArray(bm.modes) ? bm.modes : [];
    return ['corr', 'top', 'game', 'around', 'soon', 'watch', 'mixed'].filter(function (k) { return k === 'top' || got.indexOf(k) >= 0; });
  }
  var TAB_TEXT = {
    results: 'Recent results against today\u2019s line, game by game, with L5, L10 and L20.',
    overview: 'Why Grader leans the way it does, recent results and the key numbers.',
    maps: 'The player\u2019s HLTV numbers map by map. Pick two maps to combine them.',
    duo: 'The player next to each player on the other team: when they met and recent individual form.',
    evidence: 'What supports Grader\u2019s side, what works against it, and context, each with its sample.',
    lines: 'Every app and book with this player and stat, line by line.',
    stats: 'The saved stats behind the projection, with their sample sizes.',
    ask: 'The evidence guide for this line.',
    game: 'Splits and setting for this sport: sides, roles, lanes or game parts.',
    /* tour-update-1221: the card's extra tabs (player.js EXTRA_TABS; research-card.js, research-focus.js, line-replay.js,
       research-tape.js, research-calls.js, splits.js panels). Each shows only when the card has data for it; none changes the grade. */
    study: 'Review recent results for this stat. When no results are available, Line guide shows which numbers fall over or under the line.',
    conditions: 'Compare two groups of past results by a stat or game condition. Team form shows recent averages for both teams when available.',
    matchup: 'Tonight\u2019s opponent: team and map form, what this opponent allows and how similar players did against it, plus Series length, Against this team and Role & results where offered. Research only.',
    history: 'Line Replay compares two lines over the same past results, Line movement shows how the line moved on each app, and for CS2 Past calls lists Grader\u2019s earlier calls on this exact line with the line then, Grader\u2019s read then and the result.',
    odds: 'Past results grouped by the team\u2019s pregame win chance, with tonight\u2019s group marked. Context only; the grade is unchanged.',
    role: 'The player\u2019s role, share of the team\u2019s numbers and averages, and the stat as a starter or off the bench and in wins or losses, from recorded results. Context only; the grade is unchanged.',
    lineups: 'Soccer match details: the listed lineups, recent team form, shots and possession where the source has them. Research only.',
    shooting: 'NBA shooting by zone beside what tonight\u2019s opponent allows there, or tracked plays. Research only; the grade is unchanged.',
    court: 'Tennis: the two players side by side (rank, form, head-to-head and surface records) and the stat by opponent rank. Research only; the grade is unchanged.',
    weather: 'Game weather at the venue: temperature, wind and precipitation. Research only; the grade is unchanged.'
  };

  /* ------------------------------------------------------------------ board and card helpers (the hub's own controls) */
  function boardShown() { var b = $('hub-board-section'); return !!(hub() && b && !b.hidden); }
  function rows() { return [].slice.call(D.querySelectorAll('#hub-rows>tr[data-record]')).filter(vis); }
  function cardOpen() { var c = $('hub-card'); return !!(c && !c.hidden && D.querySelector('#hub-detail>.h-card-head')); }
  function ensureBoard() {
    if (boardShown() && rows().length) return Promise.resolve(true);
    var b = hubBtn('board');
    if (!boardShown() && b) b.click();
    return wait(function () { return boardShown() && rows().length; }, 8000);
  }
  function pickRow() {
    var rs = rows().slice(0, 10);
    var key = T.rowKey ? rows().filter(function (x) { return x.getAttribute('data-record') === T.rowKey; })[0] : null;
    if (key) return key;
    var r = rs.filter(function (x) { return /^cs2\|/.test(x.getAttribute('data-record') || '') && x.querySelector('.h-grade'); })[0]
      || rs.filter(function (x) { return x.querySelector('.h-grade'); })[0] || rs[0] || null;
    T.rowKey = r ? r.getAttribute('data-record') : null;
    return r;
  }
  function openCard() {
    if (cardOpen()) return Promise.resolve(true);
    return ensureBoard().then(function () {
      var r = pickRow(), b = r && r.querySelector('.h-player');
      if (!b) return null;
      T.openedCard = true;
      b.click();
      return wait(cardOpen, 10000);
    });
  }
  function closeCard() {
    if (!cardOpen()) return;
    var b = D.querySelector('#hub-detail [data-hub="card-close"]');
    if (b) b.click();
  }
  function cardTabs() {
    var el = first(['#hub-detail>.v3p-tabs3>.v3p-tabs3__in', '#hub-detail>.h-card-tabs']);
    return el && el.getBoundingClientRect().width > 40 ? el : null;          /* layout 3 keeps the hub's own strip at 1 px for screen readers */
  }

  /* ------------------------------------------------------------------ the steps */
  var STEPS = [
    {id: 'sports', title: 'Pick a sport', has: function () { return !!D.querySelector('#hub-sports'); },
      prep: function () { closeCard(); return ensureBoard(); },
      target: function () {
        var tabs = first(['#hub-sports']), menu = first(['.rx-sport-list']);
        return tabs && menu ? [tabs, menu] : tabs || menu;
      },
      body: function () {
        var picker = first(['.rx-sport-list']), all = first(['#hub-sports button[data-hub="sport"][data-id="all"]:not(:disabled)']);
        var lead = picker ? 'Open the <b>sport count</b> to see the full list of sports and esports.' : 'Choose a tab to see lines for that sport.';
        return '<p>' + lead + '</p><p>Tabs appear when a sport has open lines.' +
          (all ? ' Choose <b>All</b> to see them together.' : '') + '</p>';
      }},
    {id: 'row', title: 'Read a board row', has: function () { return !!D.querySelector('#hub-rows>tr[data-record]'); },
      prep: function () { closeCard(); return ensureBoard(); },
      target: function () { return pickRow(); },
      body: function (el) {
        var dir = el && el.querySelector('.h-direction'), g = el && el.querySelector('.h-grade'), st = el && el.querySelector('.sc-stake,.pc-stake'), ln = el && el.querySelector('.h-c-line>b');
        var lines = [], band = el && el.querySelector('.h-model-band b');
        var side = txt(dir && dir.querySelector('b')).replace(/[\u25b2\u25bc\u2197\u2198]/g, '').trim();
        var chance = txt(dir && dir.querySelector('span'));
        if (side && chance) lines.push('<li><b>' + esc(side + ' ' + chance) + '</b> The model\u2019s chance for this side at the listed line.</li>');
        else if (side) lines.push('<li><b>' + esc(side) + '</b> Open the player card to check the evidence for this side.</li>');
        if (band) {
          lines.push('<li><b>Model estimate ' + esc(txt(band)) + '</b> The letter groups similar probabilities. Use it for research only.</li>');
          if (!(window.scoutSize && scoutSize.on())) lines.push('<li><b>Stake 0U</b> This estimate carries no stake and stays out of Auto-build.</li>');
        } else if (g || st) {
          lines.push('<li><b>' + esc(txt(g) || 'Grade') + '</b> Higher letters mean higher estimates. <b>Lean Over</b> and <b>Lean Under</b> show a side without a letter.</li>');
          if (st) lines.push('<li><b>' + esc(txt(st)) + '</b> Units show the suggested stake.' + (window.scoutSize && scoutSize.on() ? '' : ' A grade can still have 0U. The card explains why.') + '</li>');
        } else {
          lines.push('<li><b>Research</b> Open the player card to see what data is available for this line.</li>');
        }
        lines.push('<li><b>' + esc(ln ? (ln.firstChild && ln.firstChild.nodeType === 3 ? ln.firstChild.nodeValue.trim() : txt(ln)) : 'Line') + '</b> The app sets the line. <b>Proj.</b> is the estimate beside it.</li>');
        var h2h = el && el.querySelector('.h-s-h2h'), szn = el && el.querySelector('.h-s-season');
        if (el && el.querySelector('.h-strip')) {
          var windows = ['L5', 'L10', 'L20'];
          if (h2h) windows.push('H2H');
          if (szn) windows.push('SZN');
          lines.push('<li><b>Past results</b> ' + list(windows) + ' use this line and exclude pushes.</li>');
        }
        return '<ul class="sc-tour__ul">' + lines.join('') + '</ul>';
      }},
    {id: 'chips', title: 'Line chips', has: function () { return !!D.querySelector('#hub-rows .h-bump, #hub-rows .h-gap'); },
      prep: function () { closeCard(); return ensureBoard(); },
      target: function () { return [].slice.call(D.querySelectorAll('#hub-rows .h-bump, #hub-rows .h-gap')).filter(vis)[0] || null; },
      body: function () {
        var out = [];
        if (D.querySelector('#hub-rows .h-bump')) out.push('<li><b>\u25b2 / \u25bc Bump</b> The app opened this line at another number and moved it. The chip shows how far and where it opened.</li>');
        if (D.querySelector('#hub-rows .h-gap')) out.push('<li><b>\u2260 Book line</b> Another book lists a different line for the same player and stat. For an Over the lower line is the easier one, for an Under the higher one; payouts can differ.</li>');
        return '<ul class="sc-tour__ul">' + out.join('') + '</ul>';
      }},
    /* tour-update-1221: the board's research bar (research.js, Codex markup, read only); on a phone its Explore button */
    {id: 'research', title: 'Research views', has: researchOn,
      prep: function () { closeCard(); return ensureBoard(); },
      target: function () { return first(['#hub-board-section .rx-bar .rx-explore', '#hub-board-section .rx-bar .rx-tabs']); },
      body: function (el) {
        var bar = el && el.closest('.rx-bar'), names = [];
        [].slice.call(bar ? bar.querySelectorAll('[data-rx="pane"]') : []).forEach(function (b) { var t = txt(b); if (t && names.indexOf(t) < 0) names.push(t); });
        var phone = !!(el && el.classList.contains('rx-explore')), build = !!(bar && bar.querySelector('[data-rx="use-view"]'));
        return '<p>' + (phone ? '<b>Explore</b> switches' : 'These tabs switch') + ' the board between research views' + (names.length ? ': ' + esc(list(names)) : '') + '.</p>' +
          '<p><b>Refine</b> narrows the view' + (build ? ', <b>Build from view</b> runs Auto-build on the lines in it' : '') +
          ' and the link button copies a link that reopens this view on any signed-in device. Research views never change a grade.</p>';
      }},
    {id: 'card', title: 'Open a player card', has: function () { return !!D.querySelector('#hub-rows>tr[data-record] .h-player'); },
      prep: function () { return openCard(); },
      target: function () { return first(['#hub-detail>#hub-decision', '#hub-detail>.h-card-head']); },
      body: function () {
        return '<p>Tap a player to open the card: the match, the line on each app, Grader\u2019s side, chance, letter or Lean, stake and projection.</p>' +
          '<p><b>Add</b> puts that side on your slip. The star adds the player to your watchlist.</p>';
      }},
    {id: 'tabs', title: 'Research tabs', has: function () { return !!D.querySelector('#hub-rows>tr[data-record] .h-player'); },
      prep: function () { return openCard().then(function (ok) { return ok && wait(function () { return D.querySelector('#hub-detail>.v3p-tabs3>.v3p-tabs3__in') || (!cardLayout3() && cardTabs()); }, 8000).then(function (x) { return x || cardTabs(); }); }); },
      target: function () { return cardTabs(); },
      body: function (el) {
        var g = me().features.genie === true, items = [];
        [].slice.call((el || D).querySelectorAll('[data-v3p-tab], [data-hub="card-tab"]')).forEach(function (b) {
          var k = b.getAttribute('data-v3p-tab') || b.getAttribute('data-id') || '', name = txt(b);
          var t = k === 'ask' && g ? 'Ask a question about this line. Answers use its saved Grader data only.' : Object.prototype.hasOwnProperty.call(TAB_TEXT, k) ? TAB_TEXT[k] : '';
          if (name && t && !items.some(function (x) { return x[0] === name; })) items.push([name, t]);   /* tour-update-1221: a tab without its own text is left out */
        });
        return '<ul class="sc-tour__ul">' + items.map(function (x) { return '<li><b>' + esc(x[0]) + '</b> ' + esc(x[1]) + '</li>'; }).join('') + '</ul>';
      }},
    {id: 'slip', title: 'Slip and Auto-build', has: function () { return true; },
      prep: function () { closeCard(); return Promise.resolve(true); },
      target: function () { return first(['.sc-v3-bar .sc-slip', '.sc-v3-tabs [data-v3-nav="slips"]']); },
      body: function () {
        var m = me(), ms = modes(m), link = m.features.book_links === true;
        return '<p>Lines you add land on your slip, one entry per app. <b>Track</b> saves it to My picks at that line and chance; slip legs are rechecked before tracking. <b>Copy</b> copies the picks' +
          (link ? '; <b>Open in PrizePicks</b> or <b>Open in Underdog</b> takes you to that app.' : '.') + '</p>' +
          (distinctOn() ? '<p>With two or more legs, <b>Slip check</b> counts legs that share a match, a team or a player, and <b>Explain this slip</b> shows how they go together and what changed since you added them.</p>' : '') +
          '<p><b>Auto-build</b> makes whole slips from graded picks for the app, sports and size you choose' + (ms.length ? ': ' + esc(list(ms.map(function (k) { return BM_NAME[k]; }))) : '') + '. Review each slip before you use it.</p>';
      }},
    {id: 'edge', title: 'Edge tools', has: function () { return edgeTools().length > 0; },
      prep: function () { closeCard(); return Promise.resolve(true); },
      target: function () {
        var d = [].slice.call(D.querySelectorAll('.sc-v3-bar .sc-nav .sc-nav__a--edge')).filter(vis);
        return d.length ? d : first(['.sc-v3-tabs [data-v3-nav="edge"]', '.sc-v3-tabs [data-v3="more"]', '.sc-v3-bar [data-v3="more"]']);
      },
      body: function () {
        var t = edgeTools(), ph = vis(D.querySelector('.sc-v3-tabs [data-v3-nav="edge"]'));
        return '<ul class="sc-tour__ul">' + t.map(function (x) { return '<li><b>' + esc(x[0]) + '</b> ' + esc(x[1]) + '</li>'; }).join('') + '</ul>' +
          (ph ? '<p>Edge opens the last one you used; the strip on top switches between them.</p>' : '<p>The rest of the Edge tools are in More.</p>');
      }},
    {id: 'potd', title: 'Pick of the Day', has: potdOn,
      prep: function () { return Promise.resolve(true); },
      target: function () { return first(['.sc-v3-bar [data-potd-nav]', '.sc-v3-tabs [data-v3="more"]', '.sc-v3-bar [data-v3="more"]']); },
      body: function () {
        var inBar = vis(D.querySelector('.sc-v3-bar [data-potd-nav]'));
        return '<p>Up to one standard PrizePicks line per sport each day, chosen by a fixed rule from graded lines with a positive stake. It stays fixed once posted and shows the result when the game is final.</p>' +
          (inBar ? '' : '<p>Find it in More.</p>');
      }},
    {id: 'picks', title: 'My picks', has: function () { return true; },
      prep: function () { return Promise.resolve(true); },
      target: function () { return first(['.sc-v3-bar .sc-nav [data-v3-nav="picks"]', '.sc-v3-tabs [data-v3-nav="picks"]']); },
      body: function () { return '<p>Your tracked picks, with the line and chance saved when you tracked. Each settles at that line; pushes are counted apart.</p>'; }},
    {id: 'record', title: 'Public Record', has: function () { return !!hubBtn('record'); },
      prep: function () { return Promise.resolve(true); },
      target: function () { return first(['.sc-v3-bar .sc-nav [data-v3-nav="record"]', '.sc-v3-tabs [data-v3-nav="record"]', '.sc-v3-tabs [data-v3="more"]']); },
      body: function (el) {
        var inMore = el && el.getAttribute('data-v3') === 'more';
        return '<p>Grader\u2019s stated chances beside actual outcomes, sport by sport.' + (inMore ? ' It is in More, under Grader.' : '') + '</p>';
      }},
    /* tour-update-1221: the header bell (bell.js) and the "?" button (page-tours.js), both SCOUT_WB_POLISH; read only */
    {id: 'notify', title: 'Notifications and help', has: bellOn,
      prep: function () { closeCard(); return Promise.resolve(true); },
      target: function () {
        var b = D.querySelector('.sc-v3-bar [data-v3-bell]'), h = helpBtn(), out = [];
        if (vis(b)) out.push(b);
        if (h) out.push(h);
        return out.length ? out : null;
      },
      body: function () {
        return '<p>The <b>bell</b> lists what changed for you, each with Grader\u2019s number: Pick of the Day, your tracked picks as they settle, moved lines on your open picks, saved-view matches and new lines for starred players. <b>What\u2019s new</b> lists new features by date.</p>' +
          (window.scoutNotify && window.scoutNotify.shown() ? '<p>Turn on <b>notifications</b> there to hear when new lines go up, a starred player\u2019s line moves or your pick is settled.</p>' : '') +
          (helpBtn() ? '<p><b>?</b> explains the page on screen: tour it, take this walkthrough again or open the full guide.</p>' : '');
      }},
    {id: 'more', title: 'More', last: true, has: function () { return true; },
      prep: function () { return Promise.resolve(true); },
      target: function () { return first(['.sc-v3-bar [data-v3="more"]', '.sc-v3-tabs [data-v3="more"]']); },
      body: function () {
        var desk = vis(D.querySelector('.sc-v3-bar .sc-nav [data-v3-nav="tools"]'));
        return '<p>More holds everything not in the bar: ' + esc(me().alerts) + ', By game, Tracked slips, the tools and the legal pages. ' +
          (desk ? '<b>Tools</b> in the header' : '<b>All tools</b> in More') + ' holds your account and preferences.</p>' +
          '<p>Under <b>Help</b> in More' + (helpBtn() ? ' or the <b>?</b> button in the header' : '') + ': <b>Take the tour</b> again, or <b>What everything does</b> for the full guide.</p>';
      }}
  ];

  /* launch-1225 4.2 (waiting mark "tour5"): the walkthrough in five steps, one sentence each. A bold word is read from the target itself, so
     the sentence never names what this screen does not show. The rest is in "What everything does". The key stays the same: a member who
     finished the longer tour is not asked again. */
  var FIVE = (' ' + (root.dataset.launch || '') + ' ').indexOf(' tour5 ') >= 0;
  function bold(el) { var t = vis(el) ? txt(el) : ''; return t ? '<b>' + esc(t) + '</b>' : ''; }
  function say(s) { return '<p>' + s + '</p>'; }
  var STEPS5 = [
    {id: 'sports', title: 'Pick a sport', words: '.rx-sport-list', has: STEPS[0].has, prep: STEPS[0].prep, target: STEPS[0].target, body: function () {
      var all = bold(first(['.rx-sport-list']));
      return say('Tap a sport to see its props' + (all ? ', or ' + all + ' for the full list' : '') + '.');
    }},
    {id: 'read', title: 'Read a card', words: '#hub-rows', has: STEPS[1].has, prep: STEPS[1].prep, target: STEPS[1].target, body: function (el) {
      var q = function (s) { return bold(el && el.querySelector(s)); };
      var g = q('.h-grade'), p = q('.h-direction span'), u = q('.pc-stake b') || q('.sc-stake b'), out = [];
      if (/^<b>Lean\b/.test(g)) g = '';                             /* the side in words, not a letter */
      if (g) out.push(g + ' is the grade');
      if (p) out.push(p + (g ? ' the chance' : ' is the chance of Grader\u2019s side'));
      var source = txt(el && el.querySelector('.pc-stake,.sc-stake'));
      var label = /^Guide\b/.test(source) ? 'grade guide' : /^Board\b/.test(source) ? 'board stake' : 'stake';
      if (u && out.length) out.push(u + ' the ' + label + (label === 'stake' ? '' : ' (sport model 0U)'));
      return say(out.length ? list(out) + '.' : 'Each card shows the player, the line and Grader\u2019s side.');
    }},
    {id: 'open', title: 'Open it', low: true, words: '#hub-detail', has: STEPS[1].has, prep: function () {
      /* the card's title is there before its line, chance and stake have their final places (player.js paintLine): they are what is pointed at */
      return openCard().then(function (ok) { return ok && wait(function () { return D.querySelector('#hub-detail>#hub-decision.v3p-line'); }, 1500); });
    }, target: function () { return pickRows() || first(['#hub-detail>.h-card-head']); }, body: function () {
      var info = ['line'], tools = [], tabs = cardTabs(), pick = $('hub-decision');
      var amount = txt(pick && pick.querySelector('.h-dec-stake'));
      if (/\d/.test(txt(pick && pick.querySelector('.h-dec-chance > b')))) info.push('chance');
      if (amount) info.push(/^Grade guide/.test(amount) ? 'grade guide' : /^Board stake/.test(amount) ? 'board stake' : 'stake');
      function offers(k) {
        var tab = tabs && tabs.querySelector('[data-v3p-tab="' + k + '"], [data-hub="card-tab"][data-id="' + k + '"]');
        return vis(tab) && !tab.disabled && tab.getAttribute('aria-disabled') !== 'true';
      }
      if (offers('matchup')) tools.push('explore Matchup');
      var choices = $('hub-card-line');
      if (offers('lines') && choices && choices.options.length > 1) {
        var apps = new Set(Array.from(choices.options, function (o) { return o.value.split('|')[1]; }));
        tools.push(apps.size > 1 ? 'compare apps in Lines' : 'compare Lines');
      }
      if (offers('ask') && me().features.genie === true) tools.push('Ask Genie');
      var more = tools.length ? '<span class="sc-tour__tools">, then ' + list(tools) + '</span>' : '';
      return say('Tap a player for the ' + list(info) + more + '.');
    }},
    {id: 'slip', title: 'Build a slip', has: function () { return true; }, prep: function () { closeCard(); return Promise.resolve(true); },
      target: function () { return first(['.sc-v3-bar .sc-slip', '.sc-v3-tabs [data-v3-nav="slips"]']); }, body: function () {
        var build = $('hub-studio-section') && modes(me()).length;
        return say('Picks you add land in <b>Slip' + (vis(D.querySelector('.sc-v3-bar .sc-slip')) ? '' : 's') + '</b>' +
          (build ? ', where Auto-build can create a whole slip for you' : '') + '.');
      }},
    {id: 'picks', title: 'Find it in My picks', last: true, has: function () { return true; }, prep: function () { return Promise.resolve(true); },
      target: function () { return first(['.sc-v3-bar .sc-nav [data-v3-nav="picks"]', '.sc-v3-tabs [data-v3-nav="picks"]']); }, body: function () {
        return say('The slips you track are in <b>My picks</b>.');
      }}
  ];

  /* ------------------------------------------------------------------ the overlay */
  var T = {on: false, i: -1, list: [], seq: 0, el: null, card: null, spot: null, live: null, from: null, rowKey: null, openedCard: false, raf: 0, auto: false,
    page: null, seen: [], done: false};   /* changelog-bell-1220: page = the page tour's id (null = the walkthrough) */
  function build() {
    if (T.el) return;
    var o = D.createElement('div');
    o.className = 'sc-tour';
    o.hidden = true;
    o.innerHTML = '<div class="sc-tour__block" data-tour-block></div><div class="sc-tour__spot" aria-hidden="true"></div>' +
      '<div class="sc-tour__card" role="dialog" aria-modal="true" aria-labelledby="sc-tour-t" aria-describedby="sc-tour-b">' +
      '<div class="sc-tour__top"><span class="sc-tour__n" id="sc-tour-n"></span><button type="button" class="sc-tour__x" data-tour="skip" aria-label="Close the tour">' + ICON_X + '</button></div>' +
      '<div class="sc-tour__bar" aria-hidden="true"><i></i></div><h2 class="sc-tour__t" id="sc-tour-t" tabindex="-1"></h2><div class="sc-tour__b" id="sc-tour-b"></div>' +
      '<div class="sc-tour__acts"></div></div>';
    D.body.appendChild(o);
    var live = D.createElement('div');
    live.className = 'sc-sr sc-tour__live';
    live.setAttribute('role', 'status');
    live.setAttribute('aria-live', 'polite');
    D.body.appendChild(live);
    if (V._keepLive) { V._keepLive(o); V._keepLive(live); }
    T.el = o; T.card = o.querySelector('.sc-tour__card'); T.spot = o.querySelector('.sc-tour__spot'); T.live = live;
    o.addEventListener('pointerdown', function (e) {        /* a tap on the dimmed page keeps focus in the card */
      if (e.target.closest('[data-tour-block]')) { e.preventDefault(); var g = T.card.querySelector('.sc-tour__go'); if (g) g.focus({preventScroll: true}); }
    });
    o.addEventListener('click', function (e) {
      var b = e.target.closest('[data-tour]');
      if (!b) return;
      var a = b.getAttribute('data-tour');
      if (a === 'next') go(1);
      else if (a === 'back') go(-1);
      else if (a === 'skip' || a === 'finish') { T.done = a === 'finish'; close(); }   /* changelog-bell-1220: T.done */
      else if (a === 'guide') { close(); openGuide(); }
    });
  }
  function acts(step, k, n) {
    var back = k > 0 ? '<button type="button" class="sc-tour__btn" data-tour="back">Back</button>' : '';
    /* --- changelog-bell-1220: a page tour (start({id, steps})) ends on Done, not on the guide --- */
    if (T.page && k === n - 1) return '<button type="button" class="sc-tour__skip" data-tour="skip">Close</button><span class="sc-tour__sp"></span>' + back +
      '<button type="button" class="sc-tour__btn sc-tour__go" data-tour="finish">Done</button>';
    /* --- /changelog-bell-1220 --- */
    if (FIVE && !T.page && k === n - 1) return '<button type="button" class="sc-tour__skip" data-tour="guide">Full guide</button><span class="sc-tour__sp"></span>' + back +
      '<button type="button" class="sc-tour__btn sc-tour__go" data-tour="finish">Done</button>';
    if (step.last || k === n - 1) {
      return '<button type="button" class="sc-tour__skip" data-tour="finish">Finish</button><span class="sc-tour__sp"></span>' + back +
        '<button type="button" class="sc-tour__btn sc-tour__go" data-tour="guide">' + ICON_GUIDE + 'Open the guide</button>';
    }
    return '<button type="button" class="sc-tour__skip" data-tour="skip">Skip tour</button><span class="sc-tour__sp"></span>' + back +
      '<button type="button" class="sc-tour__btn sc-tour__go" data-tour="next">Next</button>';
  }
  function rectOf(t) {
    var els = Array.isArray(t) ? t : [t], r = null;
    els.forEach(function (el) {
      if (!vis(el)) return;
      var b = el.getBoundingClientRect();
      r = r ? {left: Math.min(r.left, b.left), top: Math.min(r.top, b.top), right: Math.max(r.right, b.right), bottom: Math.max(r.bottom, b.bottom)} : {left: b.left, top: b.top, right: b.right, bottom: b.bottom};
    });
    return r;
  }
  function bars() {
    var top = 0, bottom = innerHeight, b = D.querySelector('.sc-v3-bar'), t = D.querySelector('.sc-v3-tabs');
    if (vis(b)) top = Math.max(0, b.getBoundingClientRect().bottom);
    if (vis(t)) bottom = Math.min(innerHeight, t.getBoundingClientRect().top);
    return {top: top, bottom: bottom};
  }
  /* the pick this step points at. On a phone that has no room for all of it beside the tour's card: its rows from the top (line, chance and
     stake stand first), as many as stay in sight, so the card covers nothing of what is lit */
  function pickRows() {
    var d = first(['#hub-detail>#hub-decision']), b = bars(), low = sideways(), room = (low ? innerHeight + 14 : b.bottom) - b.top - (T.card ? T.card.offsetHeight : 0) - 40;
    if (!d || !low && innerWidth >= 640 || d.offsetHeight <= room) return d;
    var rows = [].filter.call(d.children, function (e) { return e.offsetHeight > 8; }).map(function (e) { return {el: e, r: e.getBoundingClientRect()}; })
      .sort(function (x, y) { return x.r.top - y.r.top; });
    var fit = rows.filter(function (x) { return x.r.bottom - rows[0].r.top <= room; }).map(function (x) { return x.el; });
    return fit.length ? fit : d;
  }
  /* a phone turned sideways: the five steps' card is one low strip (tour.css data-low). It stands above or below what is lit, over the bar at the
     top or at the bottom when that is not lit itself, because between the two there is no room for both. Not from 1101 px on: there the board is
     the wide table of a computer, and a low window keeps the card of before */
  function sideways() { return FIVE && !T.page && innerWidth >= 560 && innerWidth <= 1100 && innerWidth > innerHeight && innerHeight <= 480; }
  function inBars(t) {
    var els = Array.isArray(t) ? t : [t];
    return els.some(function (el) { return el && el.closest && el.closest('.sc-v3-bar, .sc-v3-tabs'); });
  }
  function scroller(el) {
    for (var n = el && el.parentElement; n && n !== D.body; n = n.parentElement) {
      var o = getComputedStyle(n).overflowY;
      if ((o === 'auto' || o === 'scroll') && n.scrollHeight > n.clientHeight + 1) return n;
    }
    return D.scrollingElement || root;
  }
  function reveal(t) {
    if (!t || inBars(t)) return;
    var el = Array.isArray(t) ? t[0] : t, r = rectOf(t), b = bars();
    if (!r) return;
    /* unless it already has room above, below (or, wide, beside) it: on a phone the target goes just under the header and the card
       below it; wider, the target goes to the foot of the screen and the card above it (the board's own sticky head sits at the top) */
    var phone = innerWidth < 640 || sideways(), ch = (phone ? Math.min(T.card.offsetHeight || 420, innerHeight * 0.52) : (T.card.offsetHeight || 420)) + 14;
    var cw = Math.min(400, innerWidth - 24) + 30, side = !phone && (innerWidth - r.right >= cw || r.left >= cw);
    if (r.top >= b.top + 8 && r.bottom <= b.bottom - 8 && (b.bottom - r.bottom >= ch || r.top - b.top >= ch || side)) return;
    if (phone || r.bottom - r.top + ch <= b.bottom - b.top - 20) {
      var sc = scroller(el), d = phone ? r.top - (b.top + 12) : r.bottom - (b.bottom - 12), was = sc ? sc.scrollTop : 0;
      if (sc && Math.abs(d) > 2) { sc.scrollTop += d; if (sc.scrollTop !== was) return; }
    }
    if (r.top >= b.top + 8 && r.bottom <= b.bottom - 8) return;
    try { el.scrollIntoView({block: r.bottom - r.top > (b.bottom - b.top) * 0.6 ? 'start' : 'center', inline: 'nearest', behavior: reduced() ? 'auto' : 'smooth'}); }
    catch (e) { el.scrollIntoView(); }
  }
  function place() {
    T.raf = 0;
    if (!T.on) return;
    var step = T.list[T.i], t = step && step.target(), r = t && rectOf(t);
    var vw = innerWidth, vh = innerHeight, pad = 6;
    /* After a resize the same table can become stacked player cards. Keep the *row*
       in the viewport before calculating its spotlight, even when the old rect has
       only a sliver left on screen. A visible row can still leave too little
       space on either side for the explanations and their actions. */
    var isKey = vw >= 640 && step && step.id === 'row' && !!r, keyMin = 238;
    if (isKey) {
      var safe = bars(), room = safe.bottom - safe.top - 24;
      var tight = !sideways() && Math.max(vh - r.bottom, r.top) < keyMin + 32;
      if (r.bottom - r.top <= room && (tight || r.bottom > safe.bottom - 8 || r.top < safe.top + 8)) {
        var pane = scroller(t);
        if (pane) {
          pane.scrollTop += tight ? Math.floor(r.top - (safe.top + 12)) : Math.ceil(r.bottom - (safe.bottom - 12));
          r = rectOf(t);
        }
      }
    }
    if (r) {
      var L = Math.max(4, r.left - pad), Tp = Math.max(4, r.top - pad), R = Math.min(vw - 4, r.right + pad), B = Math.min(vh - 4, r.bottom + pad);
      T.spot.hidden = B <= Tp || R <= L;
      T.spot.style.cssText = 'left:' + L + 'px;top:' + Tp + 'px;width:' + Math.max(0, R - L) + 'px;height:' + Math.max(0, B - Tp) + 'px';
    } else T.spot.hidden = true;
    // This key changes width immediately. Sliding from its previous left or
    // top can put the actions offscreen or over the player during a resize.
    // Move the full-width key and the spotlight together, as on small screens.
    var low = sideways(), c = T.card, cw = low ? Math.min(760, vw - 32) : Math.min(400, vw - 24);
    c.style.transition = T.spot.style.transition = isKey && !low ? 'none' : '';
    var b = bars();
    c.toggleAttribute('data-low', low);
    /* The first row usually spans the whole board. Lay its key across the available width,
       then keep only the explanations scrollable when a short viewport has less room. */
    if (isKey) cw = Math.min(1096, vw - 48);
    c.style.maxHeight = isKey ? Math.max(keyMin, Math.floor(Math.max(vh - r.bottom, r.top) - 32)) + 'px' : '';
    c.style.width = cw + 'px';
    var ch = c.offsetHeight, left, top;
    if (vw < 640 || low) {
      left = (vw - cw) / 2;
      var over = low && !inBars(t), lo = over ? 8 : b.top + 8, hi = (over ? vh : b.bottom) - 8 - ch;
      if (!r) top = hi;
      else if (r.top - 12 - ch >= lo && (r.top + r.bottom) / 2 > vh / 2) top = r.top - 12 - ch;
      else if (r.bottom + 12 <= hi) top = r.bottom + 12;
      else if (r.top - 12 - ch >= lo) top = r.top - 12 - ch;
      else top = !step.low && !low && (r.top + r.bottom) / 2 > vh / 2 ? lo : hi;
      /* a pick taller than the room above the strip: the light ends where the strip begins; line, grade, chance and stake stand in its upper half */
      if (low && r && top > r.top && B > top - 6) T.spot.style.height = Math.max(0, top - 6 - Tp) + 'px';
    } else if (!r) { left = vw - cw - 24; top = vh - ch - 24; }
    else {
      /* below, above, right or left of it; a long step that fits nowhere at 400 px tries a wider, shorter card first */
      var fit = function () {
        var cl = function (x) { return Math.max(16, Math.min(vw - cw - 16, x)); };
        if (r.bottom + 14 + ch <= vh - 16) return [cl(r.left), r.bottom + 14];
        if (r.top - 14 - ch >= 16) return [cl(r.left), r.top - 14 - ch];
        if (r.right + 14 + cw <= vw - 16) return [r.right + 14, Math.max(16, Math.min(vh - ch - 16, r.top))];
        if (r.left - 14 - cw >= 16) return [r.left - 14 - cw, Math.max(16, Math.min(vh - ch - 16, r.top))];
        return null;
      };
      var at = fit(), wide = Math.min(560, vw - 32);
      if (!at && wide > cw) {
        var cw0 = cw, ch0 = ch;
        cw = wide; c.style.width = cw + 'px'; ch = c.offsetHeight;
        at = fit();
        if (!at) { cw = cw0; ch = ch0; c.style.width = cw + 'px'; }
      }
      if (at) { left = isKey ? (vw - cw) / 2 : at[0]; top = at[1]; }
      else {                                                 /* no room beside it: the corner that covers the least of it */
        var best = null, y0 = Math.max(16, b.top + 12);
        [[16, y0], [vw - cw - 16, y0], [16, vh - ch - 16], [vw - cw - 16, vh - ch - 16]].forEach(function (p) {
          var ox = Math.max(0, Math.min(r.right, p[0] + cw) - Math.max(r.left, p[0])), oy = Math.max(0, Math.min(r.bottom, p[1] + ch) - Math.max(r.top, p[1]));
          if (!best || ox * oy < best[2]) best = [p[0], p[1], ox * oy];
        });
        left = best[0]; top = best[1];
      }
    }
    var copy = c.querySelector('.sc-tour__b'), remaining = copy.scrollHeight - copy.clientHeight;
    copy.tabIndex = remaining > 2 ? 0 : -1;
    copy.classList.toggle('sc-tour__continues', remaining - copy.scrollTop > 2);
    c.style.left = Math.round(Math.max(8, left)) + 'px';
    c.style.top = Math.round(Math.max(8, Math.min(vh - ch - 8, top))) + 'px';
  }
  /* Late boards can replace both the sport count and the highlighted row. Re-read the current target. */
  function follow(step) {
    if (T.words) { T.words.disconnect(); T.words = null; }
    if (T.size) { T.size.disconnect(); T.size = null; }
    /* a button that comes into the opened pick later makes it taller: the light and the card take their places again */
    var pick = step.low && first(['#hub-detail>#hub-decision']);
    if (pick && window.ResizeObserver) {
      T.size = new ResizeObserver(function () {
        if (!T.on || T.list[T.i] !== step) { this.disconnect(); return; }
        reveal(step.target());
        soon();
      });
      T.size.observe(pick);
    }
    var el = step.words && first([step.words]);
    if (!el || !window.MutationObserver) return;
    T.words = new MutationObserver(function () {
      if (!T.on || T.list[T.i] !== step) { this.disconnect(); return; }
      // Research tabs can arrive after the decision. Mention only tools
      // that this card has actually rendered, without delaying the tour.
      var body = D.getElementById('sc-tour-b'), text = step.body(step.target());
      if (body.innerHTML === text) return;
      body.innerHTML = text;
      soon();
    });
    T.words.observe(el, {childList: true, subtree: true, characterData: true});
  }
  function soon() { if (T.on && !T.raf) T.raf = requestAnimationFrame(place); }
  function show(k, dir) {
    var step = T.list[k], seq = ++T.seq;
    T.card.setAttribute('aria-busy', 'true');
    return Promise.resolve().then(function () { return step.prep(); }).then(function () {
      if (seq !== T.seq || !T.on) return;
      var t = step.target();
      if (!t || (Array.isArray(t) && !t.length)) {            /* not on this member's page now: skip it, the count follows */
        T.list.splice(k, 1);
        if (!T.list.length) { close(); return; }
        var nk = dir < 0 ? Math.max(0, k - 1) : Math.min(T.list.length - 1, k);
        return show(nk, dir < 0 && k === 0 ? 1 : dir);
      }
      T.i = k;
      if (T.seen.indexOf(step.id) < 0) T.seen.push(step.id);   /* changelog-bell-1220: the steps shown, for scout:tour-end */
      var n = T.list.length;
      D.getElementById('sc-tour-n').textContent = 'Step ' + (k + 1) + ' of ' + n;
      T.card.querySelector('.sc-tour__bar i').style.width = Math.round((k + 1) / n * 100) + '%';
      D.getElementById('sc-tour-t').textContent = step.title;
      D.getElementById('sc-tour-b').innerHTML = step.body(Array.isArray(t) ? t[0] : t);
      follow(step);
      T.card.querySelector('.sc-tour__acts').innerHTML = acts(step, k, n);
      T.card.style.maxHeight = '';
      T.card.style.width = sideways() ? Math.min(760, innerWidth - 32) + 'px' : '';
      T.card.toggleAttribute('data-low', sideways());
      T.card.querySelector('.sc-tour__b').scrollTop = 0;
      reveal(step.target() || t);                            /* after the body is drawn: the card's real height decides the room */
      T.card.setAttribute('data-step', step.id);
      T.card.removeAttribute('aria-busy');
      root.setAttribute('data-tour-step', step.id);
      T.live.textContent = 'Step ' + (k + 1) + ' of ' + n + ': ' + step.title;
      place();
      setTimeout(soon, reduced() ? 0 : 380);                 /* after a smooth scroll settles */
      var go = T.card.querySelector('.sc-tour__go');
      if (go) go.focus({preventScroll: true});
    });
  }
  function go(dir) {
    if (!T.on) return;
    var k = T.i + dir;
    if (k < 0 || k >= T.list.length) return;
    show(k, dir);
  }
  function start(o) {
    o = o || {};
    if (T.on || !hub() || $('u-session')) return false;
    build();
    T.from = o.from || D.activeElement;
    T.auto = !!o.auto; T.rowKey = null; T.openedCard = false;
    var hc = $('hub-center');                                /* the board's place, given back on close (not another section's) */
    T.scroll = boardShown() && !G.on ? [hc ? hc.scrollTop : 0, window.scrollX, window.scrollY] : null;
    /* --- changelog-bell-1220: start({id, steps}) runs a page tour (web/v3/page-tours.js) on this engine; it never writes KEY --- */
    T.page = o.id && Array.isArray(o.steps) ? String(o.id) : null; T.seen = []; T.done = false;
    T.list = (T.page ? o.steps : FIVE ? STEPS5 : STEPS).filter(function (s) { try { return s.has(); } catch (e) { return false; } });
    if (!T.list.length) { T.page = null; T.scroll = null; return false; }
    if (!T.page) markSeen();
    /* --- /changelog-bell-1220 --- */
    T.on = true; T.i = -1;
    T.el.hidden = false;
    root.classList.add('sc-tour-on');
    show(0, 1);
    return true;
  }
  function close() {
    if (!T.on) return;
    T.on = false; T.seq++;
    if (T.words) { T.words.disconnect(); T.words = null; }
    if (T.size) { T.size.disconnect(); T.size = null; }
    T.el.hidden = true;
    root.classList.remove('sc-tour-on');
    root.removeAttribute('data-tour-step');
    if (T.openedCard) closeCard();
    T.openedCard = false;
    var sc = T.scroll; T.scroll = null;                       /* where the member was before the tour scrolled to its targets */
    if (sc) { var hc = $('hub-center'); if (hc) hc.scrollTop = sc[0]; window.scrollTo(sc[1], sc[2]); }
    /* --- changelog-bell-1220: which steps were shown and whether Done was pressed (page-tours.js counts them; no member id) --- */
    var endId = T.page || 'walkthrough', endSeen = T.seen.slice(), endDone = T.done;
    if (!T.page) markSeen();
    T.page = null;
    try { D.dispatchEvent(new CustomEvent('scout:tour-end', {detail: {id: endId, seen: endSeen, done: endDone}})); } catch (e) { /* old browser */ }
    /* --- /changelog-bell-1220 --- */
    T.live.textContent = 'Tour closed.';
    var f = T.from; T.from = null;
    if (f && f.isConnected && f !== D.body && vis(f)) { try { f.focus({preventScroll: true}); } catch (e) { /* not focusable */ } }
  }
  /* keys while the tour is open: Esc closes, Tab stays in the card, arrows step; nothing reaches the hub's own shortcuts underneath */
  window.addEventListener('keydown', function (e) {
    if (!T.on) return;
    if (e.key === 'Escape' || e.key === 'Esc') { e.preventDefault(); e.stopImmediatePropagation(); close(); return; }
    if (e.key === 'Tab') {
      var f = [].slice.call(T.card.querySelectorAll('button:not([disabled]), a[href], .sc-tour__b[tabindex="0"]')).filter(vis);
      if (f.length) {
        var a = D.activeElement, i = f.indexOf(a);
        if (i < 0 || (e.shiftKey && i === 0) || (!e.shiftKey && i === f.length - 1)) { e.preventDefault(); (e.shiftKey ? f[f.length - 1] : f[0]).focus(); }
      }
      e.stopImmediatePropagation();
      return;
    }
    var inCard = T.card.contains(e.target);
    if ((e.key === 'ArrowRight' || e.key === 'ArrowLeft') && !(inCard && /^(INPUT|TEXTAREA|SELECT)$/.test(e.target.tagName))) { e.preventDefault(); go(e.key === 'ArrowRight' ? 1 : -1); }
    if (!inCard && !e.ctrlKey && !e.metaKey && !e.altKey && /^(?:ArrowUp|ArrowDown|ArrowLeft|ArrowRight| |Spacebar|Enter|PageUp|PageDown|Home|End)$/.test(e.key)) e.preventDefault();
    e.stopImmediatePropagation();                            /* the hub's own shortcuts underneath never see it; the browser's keys still work */
  }, true);
  D.addEventListener('focusin', function (e) {
    if (T.on && !T.card.contains(e.target)) { var g = T.card.querySelector('.sc-tour__go') || T.card.querySelector('button'); if (g) g.focus({preventScroll: true}); }
  });
  window.addEventListener('resize', soon, {passive: true});
  D.addEventListener('scroll', soon, {passive: true, capture: true});
  D.addEventListener('scout:session-ended', function () { close(); });
  /* Back, a link or an alert put another page under the open tour: its step points at nothing there, so it closes and leaves that page as it is.
     The tour's own steps move by the hub's buttons and are busy meanwhile; a page tour (page-tours.js) belongs to its own page. */
  window.addEventListener('hashchange', function () {
    if (!T.on || T.page || T.card.getAttribute('aria-busy') === 'true' || boardHash(location.hash)) return;
    T.scroll = null; T.openedCard = false;
    close();
  });

  /* ------------------------------------------------------------------ opens by itself once per device, over the plain board only */
  function boardHash(h) {
    if (/[?&](?:open|tab|v3|research)=/.test(h)) return false;            /* tour-update-1221: a shared research view (research.js route) */
    return h === '' || h === '#' || h === '#all-sports' || /^#board(?:\/(?:all|prizepicks|underdog))?$/.test(h) || /^#\/board(?:\?[^#]*)?$/.test(h);
  }
  function quiet() {
    var sheet = $('sc-v3-more'), a = D.activeElement;
    return boardShown() && !cardOpen() && !$('u-session') && !(sheet && !sheet.hidden) && !D.querySelector('dialog[open]') &&
      D.visibilityState === 'visible' && !(a && /^(INPUT|TEXTAREA|SELECT)$/.test(a.tagName)) && !root.classList.contains('sc-v3-edge-on') &&
      !!D.querySelector('#hub-rows>tr[data-record][data-sc="1"]') && boardHash(location.hash);
  }
  function autoOpen() {
    if (V.page === 'sports-results' || seen() !== null || !boardHash(START_HASH) || /[?&](?:token|view|player|open|slip|p|bv|research)=/.test(START_SEARCH)) return;   /* upgrade-hub.js route(): a shared prop, a slip, classic; research.js share(): a shared view */
    var end = Date.now() + 60000, calm = 0;
    (function tick() {
      if (T.on || seen() !== null || root.hasAttribute('data-pg-setup-complete') || Date.now() > end || !boardHash(location.hash)) return;
      calm = quiet() ? calm + 1 : 0;
      if (calm >= 3) { start({auto: true}); return; }
      setTimeout(tick, 400);
    })();
  }

  /* ------------------------------------------------------------------ "What everything does": #/tools?v3=guide inside the hub */
  var G = {sec: null, on: false, opening: false};
  function onGuideHash() { return /^#\/tools\?(?:.*&)?v3=guide(?:&|$)/.test(location.hash); }
  function toolsSec() { return $('hub-tools-section'); }
  function dl(items) {
    return '<dl class="sc-guide__dl">' + items.filter(Boolean).map(function (x) { return '<div><dt>' + esc(x[0]) + '</dt><dd>' + esc(x[1]) + '</dd></div>'; }).join('') + '</dl>';
  }
  function dlIf(items) { return items.filter(Boolean).length ? dl(items) : ''; }       /* tour-update-1221: no empty list */
  function guideSections() {
    var m = me(), f = m.features, names = sportNames(m), cs2 = m.sports.indexOf('cs2') >= 0, ms = modes(m), edge = edgeTools();
    var par = f.parity && typeof f.parity === 'object' ? f.parity : {}, h2hCols = !!f.board_h2h, quick = !!(f.ui_1209 && f.ui_1209.board), mx = !!f.market_edge;
    var l3 = cardLayout3(), genie = f.genie === true, ev = f.grade_every === true, bg = m.alerts === 'Alerts', links = f.book_links === true, desk = vis(D.querySelector('.sc-v3-bar .sc-nav [data-v3-nav="tools"]'));
    var has = function (k) { return m.sports.indexOf(k) >= 0; }, qol = f.qol === true;   /* qol-1223 */
    /* tour-update-1221: what this page loaded for the features added since 8d2a06431 (read only) */
    var typed = genie && (' ' + (root.dataset.launch || '') + ' ').indexOf(' genieall ') >= 0;     /* genieall: typed requests on the board, in Auto-build and on the slip */
    var rx = researchOn(), dx = distinctOn(), bell = bellOn(), tickets = !!window.ScoutTickets, pageTours = !!window.scoutPageTours;
    var extras = (Array.isArray(f.extra_books) ? f.extra_books : []).filter(function (b) {
      return b && b.label && (!Array.isArray(b.sports) || b.sports.some(function (s) { return has(s); }));
    });
    var tp = extras.some(function (b) { return b.id === 'thunderpick'; }) && cs2;
    var arch = f.archive_1220 && typeof f.archive_1220 === 'object' && f.archive_1220.by_sport && typeof f.archive_1220.by_sport === 'object' ? f.archive_1220.by_sport : {};
    var calls = cs2 && Array.isArray(arch.cs2) && arch.cs2.indexOf('calls') >= 0;
    var viewBuild = Array.isArray(f.view_build) && f.view_build.length > 0;
    var discord = !!D.querySelector('#sc-v3-more [data-v3-bell-group] a[href]');
    /* gen-1 (features.gen_all): the sports whose board grades Auto-build picks from */
    var late = f.gen_all === true && f.new_sports && typeof f.new_sports === 'object' ? Object.keys(f.new_sports).filter(has).map(function (s) { return String(f.new_sports[s]); }) : [];
    var letters = (has('cs2') || has('lol') ? 'CS2 and LoL use A+, A, A-, B+, B and B-. ' : '') + (has('dota') || has('soccer') || has('tennis') ? 'Dota 2, soccer and tennis use A+, A, A-, B+ and B. ' : '') +
      (has('nba') || has('nfl') ? 'NBA and NFL use A, B and C.' : '');
    var S = [];
    S.push({id: 'sports', h: 'Sports covered', show: names.length > 0,
      html: '<p>Your board covers ' + esc(list(names)) + '. A sport appears on the board when it has open lines for the apps you selected.</p>'});
    S.push({id: 'board', h: 'Board', show: true, html: dl([
      ['Sport tabs', 'Choose a sport or select All to see the active boards together.' + (rx ? ' Open the sport count for the full list of sports and esports.' + (window.GraderMySports ? ' Choose my sports in that list puts yours first, in your order.' : '') : '')],
      ['Search', 'Find a player, team or game. The magnifier in the header jumps straight to it.'],
      ['App buttons', 'Show the lines of one app (PP is PrizePicks, UD is Underdog), with how many lines it has on this board.'],
      extras.length ? ['Other apps and books', 'Your board also has ' + list(extras.map(function (b) { return String(b.label); })) + '. Each has its own button with its own lines.' +
        (tp ? ' Thunderpick shows CS2 player kill lines with Thunderpick\u2019s prices.' : '')] : null,
      f.exchange_filters === true ? ['KA \u00b7 PM', 'Kalshi and Polymarket on the NBA and NFL boards: prediction-market contract asks, marked Contract ask and View only. ' + (ev ? 'Some carry a grade; none can go on a slip.' : 'No grade or slip is available for a contract.')] : null,
      ['Filters', 'Narrow the board by stat, league, side, grade and more.'],
      ['Views', 'Save your filters and sort to use again, and set up line ' + (bg ? 'alerts' : 'highlights') + '.'],
      quick ? ['Quick filters', 'A grades, Starts within 1h and Line moved narrow the board in one tap; the number is how many lines match.'] : null,
      ['Sort', 'Order the board by Grader chance, start time, recent results, line or player' + (h2hCols || par.edge ? ', or by Edge' : '') + '.'],
      ['List and By game', 'List shows every line. By game shows the slate match by match; a game opens its own lines.'],
      ['Line', 'The number to beat, the app it is on, and when Grader last checked it.'],
      ['Proj.', 'Grader\u2019s projection for the stat.'],
      ['Grader', 'Grader\u2019s side and its chance, with the grade letter or Lean and the stake.'],
      ['L5 \u00b7 L10 \u00b7 L20' + (h2hCols ? ' \u00b7 H2H \u00b7 SZN' : ''), 'The share of past results at this line that went Grader\u2019s side, pushes left out: the last 5, 10 and 20' + (h2hCols ? ', against this opponent, and this season' : '') + '. Green is 60% or more, grey 40\u201359%, red under 40%.'],
      h2hCols || par.edge ? ['Edge vs break-even', 'Grader\u2019s chance against what one pick needs on that app\u2019s entry. The note above the board says how each line is measured.'] : null,
      mx ? ['Market edge', 'The sportsbooks\u2019 own chance for a side, with the bookmaker\u2019s cut taken out (two or more books with a current price), against what one pick needs to break even.'] : null,
      ['Compare', 'Every app and book with this player and stat, and the best line on each side.'],
      ['+ Add', 'Puts Grader\u2019s side on your slip.'],
      ['Star', 'Adds the player to your watchlist.'],
      qol ? ['An empty board', 'Says which filter or search emptied it and how many lines wait behind it. Each button takes off one of them.'] : null,
      qol && desk ? ['Pages', 'The page buttons are above and below the list. The Left and Right arrow keys turn the page too.'] : null,
      qol && desk ? ['New tab', 'Hold Ctrl (Cmd on a Mac) and click a player, or click with the middle button, to open that prop in a new tab.'] : null,
      ['+ more props', 'Opens the player\u2019s other lines on this board.'],
      quick ? ['\u25b2 / \u25bc Bump', 'The app opened this line at another number and moved it. The chip shows how far it moved and where it opened.'] : null,
      mx ? ['\u2260 Book line', 'Another book lists a different line for the same player and stat. For an Over the lower line is the easier one, for an Under the higher one; payouts can differ.'] : null
    ])});
    /* tour-update-1221: research.js panes (its own summaries), research-defense.js, research-updates.js, research-room.js */
    S.push({id: 'research', h: 'Research views', show: rx, html: '<p>The tabs above the board switch it between research views. On a phone, <b>Explore</b> opens them. Research views never change a grade.</p>' + dl([
      ['Props', 'All open lines, grades and projections.'],
      ['Form', 'Averages, streaks and results at each line.'],
      ['Model vs. market', 'Compare the grade to the fair price and entry cost.'],
      ['Line gaps', 'Find where two apps set different lines.'],
      ['Games', 'Match odds, game props and Auto-build.'],
      ['Players', 'Find and follow a player, even between games.'],
      window.ScoutDefense ? ['Defense', 'Opponent rankings: what each opponent allows for a stat, like-for-like only, from teams with enough completed games. Rank 1 allows the most.'] : null,
      /* community-1223: members' slips, when this account has them */
      ['Community', (f.community_slips === true ? 'Slips members shared, with Grader\u2019s letter and chance as they were then. Add one to your slip, like it, copy its link, or report or hide it. Share to Community stands on your slip, on Auto-build results and on open tracked slips. Others see a made-up name unless you choose your first name. Most tracked lists where tracked picks and the model differ.' : 'See where tracked picks and the model differ.') +
        (f.onetime_room === true && cs2 ? ' When the owner has posted picks in the past 48 hours, the 1Time Room shows them with the numbers saved at posting.' : '')],
      ['Refine', 'Narrows the view with filters and ranges. Results use the exact line on Grader\u2019s side.'],
      viewBuild ? ['Build from view', 'Runs Auto-build on the lines in the view.'] : null,
      ['Copy link', 'The link button copies a link that reopens this view on any signed-in device.'],
      window.ScoutUpdates ? ['Since you last looked', 'Above the board: what changed since your previous visit' + (D.documentElement.hasAttribute('data-app-feel') ? '' : ' in this browser') + '. New A grades, new lines for starred players, grade changes, and moved lines on your tracked picks and watchlist. Open a row for the latest line.'] : null
    ])});
    S.push({id: 'grades', h: 'Grades, chances, units and Lean', show: true, html: dl([
      ['Grader chance', 'The model\u2019s estimate of the chance Grader\u2019s side comes in at this line. It is labelled Model estimate.'],
      ['Grade letter', ('How strong that chance is: the higher the letter, the higher the chance. ' + letters).trim()],
      ev ? ['Every prop is graded at its standard line', 'Goblins, demons and alternate lines show their own chance and name the standard line and its grade, such as Graded at 6.5 \u00b7 C. ' + (f.every_stake ? 'They read Lean Over or Lean Under with a stake, or D when the side is less likely than not.' : 'They carry no letter or stake of their own.') + ' When a side pays less than a standard pick, its letter counts that.'] : null,
      ev ? ['Where a grade comes from', 'A prop the sport\u2019s own model leaves open still gets a grade: from the sportsbook prices on that prop, the player\u2019s own results and what the line pays. The card says which, and shows the stake. ' + (f.every_track === true ? 'You can add them to a slip and track them. ' + (late.length ? 'Auto-build uses them in ' + esc(list(late)) + '; in the other sports they stay out of it.' : 'They stay out of Auto-build.') : 'These lines stay out of Auto-build and tracked slips.')]
        : ['Model grade', 'A letter marked Model estimate describes the estimated chance at this line. ' + (f.every_stake ? 'They' : 'These grades carry 0U and') + ' stay out of Auto-build.'],
      ['Stake', 'The units Grader puts on the pick, such as 0.5U or 1U. ' + (ev ? 'The lower the grade or the longer the payout, the smaller the stake.' : f.every_stake ? 'The lower the grade, the smaller the stake.' : 'A graded pick can show Stake 0U when a stake rule holds it at zero; the card says why.')],
      ev ? ['D', 'The app offers one side of this line only, and that side is less likely than not. The stake is the smallest one, 0.1U.'] : null,
      ['Lean Over / Lean Under', 'Grader\u2019s side and chance on a line that does not earn a letter: the chance is below the letter range or does not clear what the entry needs, or that kind of pick has not earned letters on past results. Its stake shows beside it.'],
      ['Held lines', 'When Grader holds a line, a few words in place of the letter say why, and the card gives the full reason. When Grader withholds the chance itself, no number shows. Rows marked Form only or No grade show recent form, not a graded pick.'],
      ['Over only / Under only', ev ? 'The app offers one side of this line. The grade is for that side.' : 'The app offers one side of this line, so it cannot go on a slip.']
    ])});
    var tabs = l3 ? [['Results', TAB_TEXT.results]].concat(cs2 ? [['Maps (CS2)', TAB_TEXT.maps + ' Picking maps never changes the pick, chance or stake.']] : [], cs2 && V.duos ? [['Head-to-head (CS2)', TAB_TEXT.duo]] : [],
      [['Sport tab', 'Sides & setting (CS2), Champions or Lane & team (LoL), Heroes & lanes (Dota 2), or game-part splits (NBA, NFL), when the card has them.'],
        ['Evidence', TAB_TEXT.evidence], ['Lines', TAB_TEXT.lines], ['Stats', TAB_TEXT.stats]])
      : [['Overview', TAB_TEXT.overview], ['Lines', TAB_TEXT.lines], ['Stats', TAB_TEXT.stats]];
    tabs.push(['Ask', genie ? 'Ask a question about this line. Answers use its saved Grader data only.' : TAB_TEXT.ask]);
    /* tour-update-1221: the card's extra tabs (layout 3 only: player.js tabs3Html), each shown when the card has data for it */
    var more = !l3 || !rx ? [] : [['Matchup', TAB_TEXT.matchup],
      ['Line history', calls ? TAB_TEXT.history : 'Line Replay compares two lines over the same past results, and Line movement shows how the line moved on each app.'],
      ['Odds', TAB_TEXT.odds], ['Role', TAB_TEXT.role]].concat(
      has('soccer') ? [['Lineups, Teams or Shots (soccer)', TAB_TEXT.lineups]] : [], has('nba') ? [['Shooting or Tracking (NBA)', TAB_TEXT.shooting]] : [],
      has('tennis') ? [['Opponent or Profile (tennis)', TAB_TEXT.court]] : [], has('nfl') || has('cfb') ? [['Weather (' + (has('nfl') && has('cfb') ? 'NFL and college football' : has('nfl') ? 'NFL' : 'college football') + ')', TAB_TEXT.weather]] : [],
      [['Splits and Test line', 'On Results, Splits narrows the past results by setting, such as tonight\u2019s. Test line shows the model\u2019s estimate at another number (Test line estimate), or on the results you picked (Sample estimate). The letter and stake stay with the line the app offers.']]);
    if (more.length && V.splits && V.playerStudy && ['nba', 'wnba', 'cbb', 'nfl', 'cfb', 'nhl', 'mlb', 'tennis', 'soccer'].some(has)) {
      more.unshift(['Trends or Line guide', TAB_TEXT.study], ['Compare or Team form', TAB_TEXT.conditions]);
    }
    S.push({id: 'card', h: 'Player card', show: true, html: '<p>Tap a player on the board to open the card: the match and start time, the line on each app, Grader\u2019s side, chance, letter or Lean, stake and projection.</p>' + dl([
      ['Add', 'Puts the side on screen on your slip.'],
      ms.indexOf('around') >= 0 ? ['Build around this', 'Builds slips that all include this pick.'] : null,
      ['Team odds', 'The match banner shows each team\u2019s match price while a current one is available, until the match starts. It never changes a grade.']
    ].concat(tabs)) + (more.length ? '<p>More tabs show when the card has data for them. They are research only and never change the grade, chance or stake.</p>' + dl(more) : '')});
    S.push({id: 'cs2', h: 'Head-to-head and map history (CS2)', show: cs2, html: dl([
      ['H2H', 'A past series counts as head-to-head when at least 3 of tonight\u2019s opponent\u2019s current players were on the other side, whatever the team was called then. Meetings with the same team count too.'],
      ['Two maps combined', (l3 ? 'On the Maps tab' : 'On Overview') + ', pick two maps to see the player\u2019s numbers on that pair. Research only: picking maps does not change the grade, chance or stake.'],
      ['Two-map history', 'When the card shows it, it lists up to the last 10 best-of-3 series that had both picked maps and the player\u2019s total on those two maps only. On a Maps 1-2 line, series where those were maps 1 and 2 show Over, Under or Push at today\u2019s line; other series show as context. Map 1 and Maps 1-3 lines show totals only.']
    ])});
    S.push({id: 'slips', h: 'Slips', show: true, html: dl([
      ['Slip', 'Lines you add, one entry per app. Choose the entry type the app offers. Your slip follows your account across every sport.'],
      ['Recheck', 'Slip legs are rechecked before tracking. Grader rechecks the exact line when you track.'],
      ['Track', 'Saves the slip to My picks with each line and chance as they were when you tracked.'],
      ['Copy', 'Copies the picks to paste into the app.'],
      qol ? ['Open a pick', 'Tap a pick\u2019s name or picture to open its card. Back returns to the slip.'] : null,
      qol ? ['Undo and Swap', 'Undo puts a pick you just removed back in its place. When that app\u2019s entry already has the player, Swap trades the old pick for the new one.'] : null,
      links ? ['Open in PrizePicks / Underdog', 'Takes you to that app from a checked slip.'] : null,
      ['Tracked slips', 'The slips you tracked, in More under Slips.'],
      /* tour-update-1221: distinct.js (slip check, Explain this slip, Genie slip) and research-tickets.js (Sportsbook slip) */
      dx ? ['Slip check', 'With two or more legs on your slip: legs that share a side in one match, a team or a player, and each leg\u2019s Grader read now.'] : null,
      dx ? ['Explain this slip', 'How the legs go together, what changed since you added each leg, and Grader\u2019s strongest leg. From Grader\u2019s saved board data.'] : null,
      dx && genie ? ['Ask the Genie about this slip', (typed ? 'In Explain this slip: type a question or tap one of the ready ones. Answers come' : 'Four set questions answered') + ' from the same saved data. Each answer counts toward your daily Genie questions.'] : null,
      tickets ? ['Sportsbook slip', 'In Games, the star on a moneyline price adds it to the Sportsbook slip. Recheck price, then Track price saves it to My picks. Tracking records a price and never places a bet.'] : null
    ])});
    S.push({id: 'autobuild', h: 'Auto-build', show: true, html: '<p>Auto-build makes whole slips from PrizePicks and Underdog lines for the sports and entry size you choose. Review each slip before you add it.</p>' +
      dl(ms.map(function (k) { return [BM_NAME[k], BM_TEXT[k]]; }).concat(f.gen_all === true
        ? [['Sports', 'Tick any sport on your board, one or several. PrizePicks slips can mix sports; an Underdog slip stays with one.'],
          ['Standard lines', 'Slips Grader builds or suggests use standard lines only: no goblins, demons or alternate lines.'],
          ['Few picks', 'When a sport has too few picks with a B or better, C grades and then Leans can fill the batch, and the result says so.']]
        : [['Line rule', 'Your goblin and demon rule (No goblins unless you change it) applies to every slip Grader builds or suggests.']])) +
      (ms.indexOf('corr') >= 0 ? '<p>Linked picks tend to hit together and miss together.</p>' : '')});
    S.push({id: 'edge', h: 'Edge tools', show: edge.length > 0, html: dl(edge)});
    S.push({id: 'potd', h: 'Pick of the Day', show: potdOn(), html: '<p>Up to one standard PrizePicks line per sport each day, chosen by a fixed rule from graded lines with a positive stake. It stays fixed once posted and shows the result when the game is final.</p>'});
    S.push({id: 'picks', h: 'My picks', show: true, html: '<p>Your tracked picks, with the line and chance saved when you tracked. Each settles at that line; pushes are counted apart.</p>' + dlIf([
      /* tour-update-1221: distinct.js (SCOUT_WB_TRACK_WATCH / MYPICKS / SHARE_CARD, the share card also needs SCOUT_WB_POLISH = the bell) */
      dx ? ['Updates on your tracked picks', 'Changes before lock: the line moved, Grader\u2019s side changed or the app pulled the line.'] : null,
      dx ? ['Line seen vs close', 'How many of your tracked lines were better than the closing line, and a Close chip on each pick.'] : null,
      dx ? ['My tendencies', 'Private counts of the picks you tracked, such as sides and sports. Results stay in your receipts.'] : null,
      dx ? ['Review this slip', 'On a settled slip: each leg\u2019s model estimate when tracked, the line seen against the close, and the final.'] : null,
      dx && bell ? ['Share', 'An image or text card for one pick, built from its saved forecast: player, line, side, Grader\u2019s letter and model estimate, and when it was made. No result or money on it.'] : null,
      qol ? ['Settled since yesterday', 'At the top: the picks that settled today and yesterday, each with its result and final number.'] : null,
      tickets ? ['Sportsbook picks', 'The moneyline prices you tracked from the Sportsbook slip, with the final score once it is verified.'] : null
    ])});
    S.push({id: 'record', h: 'Public Record', show: !!hubBtn('record'), html: '<p>Grader\u2019s stated chances beside actual outcomes. Different sport cohorts stay separate, and each card says its counting rule.</p>' +
      (f.public_record ? '<p>It also has a shareable page.</p>' : '')});
    S.push({id: 'genie', h: 'Genie', show: genie, html: '<p>On a player card, <b>Ask</b> takes a question about that line. Answers use the line\u2019s saved Grader data only. Questions have a daily limit that resets at midnight UTC.</p>' +
      (typed ? dl([
        ['On the board', 'Type what you want to see in the search field, then tap Ask. Genie sets the filters for you, and you can undo it.'],
        ['In Auto-build', 'Tell Genie what to build. It sets the builder and makes the slips.']
      ]) : '')});
    /* notify-1227: a member with the notifications switch (notify.js) reads what it does, and never that nothing is sent */
    var note = !!(window.scoutNotify && window.scoutNotify.shown());
    S.push({id: 'alerts', h: m.alerts, show: true, html: note
      ? '<p>Save a filter and Grader highlights new matching lines and line changes. With notifications on, you also hear about them when Prop Grader is closed.</p>'
      : bg
      ? '<p>Save a filter and Grader highlights new matching lines and line changes. You can also opt in to personal Whop notifications while Grader is closed; they use your Whop account for delivery and the consent expires after 30 days.</p>'
      : '<p>Save a filter and Grader highlights new matching lines and line changes while this screen is open. Nothing is sent when it is closed.</p>'});
    /* tour-update-1221: bell.js (SCOUT_WB_POLISH + SCOUT_WB_ALERTS) and page-tours.js ("?") */
    S.push({id: 'notify', h: 'Notifications, What\u2019s new and Community', show: bell, html: dl([
      ['Bell', 'In the header: one list of what changed for you, each with Grader\u2019s number. Pick of the Day, your tracked picks as they settle, moved lines on your open picks, saved-view matches, new lines for starred players, and new batches of PrizePicks or Underdog lines that include a saved view or a starred player. Never a win, loss or money total.'],
      note ? ['Turn on notifications', 'Open the settings from the bell and switch them on. Then pick what you want to hear about: new lines on the board, your starred players, your tracked picks, saved filters and Pick of the Day. Quiet at night sends nothing from 10 PM to 8 AM, and results wait until the morning. Send a test shows where they arrive.'] : null,
      ['What\u2019s new', 'New features with their date, in the bell\u2019s second tab.'],
      ['Share', 'On a bell item, Share (Copy for Discord) copies the pick\u2019s saved numbers (line, side, letter, model estimate and forecast time) with a link to the prop.'],
      ['Community', 'In More: ' + (f.community_slips === true ? 'Community slips, ' : '') + 'What\u2019s new' + (discord ? ' and the Discord invite' : '') + '.'],
      pageTours ? ['?', 'Beside the bell: Tour this page walks through the page on screen, plus the full tour, What everything does and What\u2019s new.'] : null
    ])});
    S.push({id: 'more', h: 'More, account and help', show: true, html: dl([
      ['More', 'Everything not in the bar: Auto-build, Tracked slips, By game, ' + m.alerts + ' and the legal pages (Terms, Privacy, Contact).'],
      [desk ? 'Tools' : 'All tools', 'Your account (signed in with Whop, Sign out) and preferences, plus every research tool outside the board.'],
      ['Theme', 'The sun or moon button switches between light and dark.'],
      ['Help', 'Take the tour and What everything does, in More' + (pageTours ? ' or the ? button in the header' : '') + ', any time.']
    ])});
    return S.filter(function (s) { return s.show; });
  }
  function guideHtml() {
    var S = guideSections();
    return '<div class="sc-guide__head"><span class="sc-guide__eye">Prop Grader guide</span><h1 class="sc-guide__h" id="sc-guide-t" tabindex="-1">What everything does</h1>' +
      '<p class="sc-guide__lead">Every part of Grader in plain words.</p><div class="sc-guide__acts"><button type="button" class="sc-guide__go" data-tour-start>' + ICON_TOUR + 'Take the tour</button></div></div>' +
      '<div class="sc-guide__toc" role="navigation" aria-label="Guide sections">' + S.map(function (s) { return '<button type="button" data-guide-jump="' + s.id + '">' + esc(s.h) + '</button>'; }).join('') + '</div>' +
      S.map(function (s) { return '<section class="sc-guide__s" id="sc-guide-' + s.id + '" aria-labelledby="sc-guide-h-' + s.id + '"><h2 id="sc-guide-h-' + s.id + '">' + esc(s.h) + '</h2>' + s.html + '</section>'; }).join('');
  }
  function buildGuide(h) {
    var center = h.querySelector('#hub-center');
    if (!center || $('sc-guide')) return;
    var s = D.createElement('section');
    s.id = 'sc-guide'; s.className = 'sc-guide'; s.hidden = true; s.setAttribute('aria-labelledby', 'sc-guide-t');
    center.appendChild(s);
    G.sec = s;
    s.addEventListener('click', function (e) {
      var j = e.target.closest('[data-guide-jump]');
      if (j) { var to = $('sc-guide-' + j.getAttribute('data-guide-jump')); if (to) { to.scrollIntoView({block: 'start', behavior: reduced() ? 'auto' : 'smooth'}); var hh = to.querySelector('h2'); if (hh) { hh.setAttribute('tabindex', '-1'); hh.focus({preventScroll: true}); } } return; }
      if (e.target.closest('[data-tour-start]')) start({from: e.target.closest('[data-tour-start]')});
    });
  }
  function showGuide(on, focus) {
    var h = $('u-hub');
    if (!h || !G.sec) return;
    on = !!on && !!toolsSec() && !toolsSec().hidden;
    var was = G.on;
    G.on = on;
    if (h.classList.contains('sc-guide-on') !== on) h.classList.toggle('sc-guide-on', on);
    if (G.sec.hidden === on) G.sec.hidden = !on;
    if (on && (!was || focus)) {
      G.sec.innerHTML = guideHtml();
      if (focus) { var t = $('sc-guide-t'); if (t) t.focus({preventScroll: true}); var c = $('hub-center'); if (c) c.scrollTop = 0; window.scrollTo(0, 0); }
    }
  }
  function openGuide() {
    var tools = hubBtn('tools');
    if (!tools || !hub()) { location.assign(location.pathname + GUIDE_HASH); return; }
    G.opening = true;
    try { if (toolsSec() && toolsSec().hidden) tools.click(); } finally { G.opening = false; }
    if (!onGuideHash()) { try { history.pushState(null, '', location.pathname + location.search + GUIDE_HASH); } catch (e) { /* history blocked */ } }
    showGuide(true, true);
  }
  function guideRoute() { setTimeout(function () { showGuide(onGuideHash()); }, 0); }
  window.addEventListener('hashchange', guideRoute);
  window.addEventListener('popstate', guideRoute);
  D.addEventListener('click', function (e) {
    if (!G.on || G.opening || !e.target.closest) return;
    var nav = e.target.closest('#u-hub [data-hub="section"], #u-hub [data-hub="view"], #u-hub [data-hub="close"], .sc-v3-bar [data-v3-nav], .sc-v3-tabs [data-v3-nav], .sc-v3-bar [data-v3="search"], #sc-v3-more a, #sc-v3-more button, [data-potd-open], [data-potd-nav]');
    if (nav && !nav.hasAttribute('data-v3-tour')) setTimeout(function () {
      if (!onGuideHash()) showGuide(false);
      else if (nav.getAttribute('data-id') === 'tools' || nav.getAttribute('data-v3-nav') === 'tools') { try { history.replaceState(null, '', location.pathname + location.search + '#/tools'); } catch (x) { /* blocked */ } showGuide(false); }
    }, 0);
  }, true);

  /* ------------------------------------------------------------------ More > Help: "Take the tour" and "What everything does" */
  function helpGroup(tour) {
    return '<div class="sc-more__g" role="group" aria-label="Help" data-v3-tour-group><div class="sc-more__h" aria-hidden="true">Help</div><div class="sc-more__list">' +
      (tour ? '<button type="button" class="sc-more__a" data-v3-tour="tour">' + ICON_TOUR + '<span>Take the tour</span></button>' : '') +
      '<button type="button" class="sc-more__a" data-v3-tour="guide">' + ICON_GUIDE + '<span>What everything does</span></button></div></div>';
  }
  /* classic pages keep the hub hidden, so the tour cannot start there: the group then holds the guide only (its own page has
     "Take the tour", and it opens the hub). Rebuilt, never toggled hidden, whenever that changes (checked each time the sheet opens). */
  function addHelp(sheet) {
    if (!$('u-hub') || !sheet.querySelector('.sc-more__g')) return;
    var tour = !!hub(), had = sheet.querySelector('[data-v3-tour-group]');
    if (had && !!had.querySelector('[data-v3-tour="tour"]') === tour) return;
    var tmp = D.createElement('div');
    tmp.innerHTML = helpGroup(tour);
    if (had) { had.parentNode.replaceChild(tmp.firstChild, had); return; }
    var legal = sheet.querySelector('.sc-more__g[aria-label="Legal"]');
    sheet.insertBefore(tmp.firstChild, legal || null);
  }
  function watchSheet(sheet) {
    if (sheet.__tour) return;
    sheet.__tour = true;
    addHelp(sheet);
    new MutationObserver(function () { addHelp(sheet); }).observe(sheet, {childList: true, attributes: true, attributeFilter: ['hidden']});
    sheet.addEventListener('click', function (e) {
      var b = e.target.closest('[data-v3-tour]');
      if (!b) return;
      var what = b.getAttribute('data-v3-tour'), scrim = D.querySelector('.sc-v3-scrim'), from = D.querySelector('.sc-v3-tabs [data-v3="more"]');
      if (!vis(from)) from = D.querySelector('.sc-v3-bar [data-v3="more"]');
      if (scrim && !sheet.hidden) scrim.click();              /* the shell closes its own sheet (and gives focus back to More) */
      if (what === 'guide') openGuide();
      else if (hub()) setTimeout(function () { start({from: from}); }, 0);
      else openGuide();                                       /* not reachable (the row is left out without the hub): the guide, never nothing */
    });
  }
  function findSheet() { var s = $('sc-v3-more'); if (s) watchSheet(s); return !!s; }
  if (!findSheet()) {
    var mo = new MutationObserver(function () { if (findSheet()) mo.disconnect(); });
    mo.observe(D.body, {childList: true});
  }

  /* ------------------------------------------------------------------ mount with the hub */
  V.onHub(function (h) {
    buildGuide(h);
    new MutationObserver(function (ms) {
      if (!G.sec) buildGuide(h);
      var sw = null;
      ms.forEach(function (m) { if (m.type === 'attributes' && m.target.id === 'hub-tools-section') sw = m.target.hidden ? 'off' : 'on'; });
      if (G.on && (sw === 'off' || !onGuideHash())) showGuide(false);
      else if (sw === 'on' && !G.on && onGuideHash()) showGuide(true);
      if (T.on && $('u-session')) close();
    }).observe(h, {subtree: true, childList: true, attributes: true, attributeFilter: ['hidden']});
    guideRoute();
    autoOpen();
  });
  window.scoutTour = {start: function () { return start({}); }, close: close, guide: openGuide, key: KEY,
    /* changelog-bell-1220: page tours (web/v3/page-tours.js) and the helpers their steps share */
    run: function (o) { return start(o || {}); }, on: function () { return T.on; }, wait: wait, vis: vis, first: first, ensureBoard: ensureBoard,
    openCard: openCard, closeCard: closeCard, cardOpen: cardOpen};
})();
