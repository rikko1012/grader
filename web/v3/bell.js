/* v3 bell.js - changelog-bell-1220 (WAVE_B_SPEC S22, owner feature-gap PDF: notifications, What's new, Discord).
   Part of /v3/member.js after tour.js, only while SCOUT_WB_POLISH=1 (ui_v3.POLISH_PARTS; Render "0" = the earlier bundle bytes).

   1. The bell (header, beside Search): one list of what changed for this member, every item ending in Grader's number
      (letter or Lean, the model estimate at that line, and the points against the app's break-even where the board knows it):
        - Pick of the Day posted (GET /api/upgrade/potd, the shared frozen pick)
        - a tracked pick settled, at the line the member tracked (GET /api/upgrade/mine, the member's own page cached by rev)
        - a saved view matched a new or changed line (the hub's own Live highlight notices, window.GraderBell)
        - a starred player got a new line (the hub's watchlist against its own rows)
        - PrizePicks / Underdog put up a batch of new lines (GET /api/upgrade/bell drops; counted as new only when a saved view or a
          starred player is in it - filtered here, on this page's own rows, never per member on the server)
        - a tracked pick still open whose line moved under the same offer (the member's /mine receipts against this page's rows):
          the new line with Grader's number there, opening the row with its recheck
      Never a win, loss or money total. Unread = item ids not seen on this device (localStorage; the first visit is a baseline).
      Seen alert ids are kept 14 days and never pruned while still listed; What's new ids are kept apart, pruned only to the list.
   2. What's new: the dated changelog (content/whatsnew.json via the bell doc), the same text the owner exports for X and win-back mail.
   3. Share to Discord (K7): "Copy for Discord" text from the saved numbers (line, side, letter, model estimate, forecast time) + the
      hub's own prop link (no member id). Any element with data-share-discord + window.scoutShare (the hook for the card and presets).
   4. More > Community: the Discord invite and What's new.
   Requests: bell + potd at most every 5 min, mine at most every 10 min, only while the page is visible; all three are shared or
   rev-cached bodies on the server. */
(function () {
  'use strict';
  var V = window.ScoutV3;
  if (!V || !{cs2: 1, lol: 1, sports: 1, 'sports-results': 1}[V.page] || window.scoutBell) return;
  var D = document, esc = V.esc;
  var KEY = 'scout-bell-v1:', SEEN_MAX = 1500, SEEN_KEEP = 14 * 864e5, ITEMS_MAX = 50, FOLLOW_MAX = 100, FOLLOW_KEYS = 300, GONE_KEEP = 6 * 36e5;
  var LETTERS = {'A+': 1, 'A': 1, 'A-': 1, 'B+': 1, 'B': 1, 'B-': 1, 'C': 1};
  var SPORT = {cs2: 'CS2', lol: 'LoL', dota: 'Dota 2', nba: 'NBA', nfl: 'NFL', soccer: 'Soccer', tennis: 'Tennis'};
  var ICON = {
    bell: '<svg viewBox="0 0 20 20" aria-hidden="true"><path d="M10 3.2a4.6 4.6 0 00-4.6 4.6v2.7L4 13.4h12l-1.4-2.9V7.8A4.6 4.6 0 0010 3.2z"/><path d="M8.2 15.6a1.9 1.9 0 003.6 0"/></svg>',
    x: '<svg viewBox="0 0 20 20" aria-hidden="true"><path d="M5.5 5.5l9 9M14.5 5.5l-9 9"/></svg>',
    potd: '<svg viewBox="0 0 20 20" aria-hidden="true"><path d="M10 2.8l2.1 4.3 4.7.7-3.4 3.3.8 4.7L10 13.6l-4.2 2.2.8-4.7-3.4-3.3 4.7-.7z"/></svg>',
    settled: '<svg viewBox="0 0 20 20" aria-hidden="true"><circle cx="10" cy="10" r="7"/><path d="M6.8 10.2l2.2 2.2 4.2-4.6"/></svg>',
    view: '<svg viewBox="0 0 20 20" aria-hidden="true"><path d="M3.5 5.5h13M6 10h8M8.5 14.5h3"/></svg>',
    follow: '<svg viewBox="0 0 20 20" aria-hidden="true"><path d="M10 3l2 4.2 4.6.6-3.3 3.2.8 4.6L10 13.4l-4.1 2.2.8-4.6L3.4 7.8 8 7.2z"/></svg>',
    drop: '<svg viewBox="0 0 20 20" aria-hidden="true"><path d="M4 4.5h12v11H4z"/><path d="M4 8h12M8 11.5h4"/></svg>',
    news: '<svg viewBox="0 0 20 20" aria-hidden="true"><path d="M4 4.5h12v11H4z"/><path d="M7 8h6M7 11h6M7 14h3"/></svg>',
    share: '<svg viewBox="0 0 20 20" aria-hidden="true"><path d="M7 10.5l6-3.5M7 9.5l6 3.5"/><circle cx="5.5" cy="10" r="2"/><circle cx="14.5" cy="6" r="2"/><circle cx="14.5" cy="14" r="2"/></svg>',
    moved: '<svg viewBox="0 0 20 20" aria-hidden="true"><path d="M4 14l4-4 3 3 5-6"/><path d="M12.5 7H16v3.5"/></svg>',
    chat: '<svg viewBox="0 0 20 20" aria-hidden="true"><path d="M4 5.5A1.5 1.5 0 015.5 4h9A1.5 1.5 0 0116 5.5v6a1.5 1.5 0 01-1.5 1.5H9l-3.5 3v-3h0A1.5 1.5 0 014 11.5z"/><path d="M7 8.5h6"/></svg>'
  };

  /* ------------------------------------------------------------------ storage (this member on this device only)
     An old, unscoped cache has no provable owner. Leave it unread. */
  function load(member) {
    var s = null;
    try { if (member) s = JSON.parse(localStorage.getItem(KEY + member) || 'null'); } catch (e) { s = null; }
    if (!s || typeof s !== 'object' || Array.isArray(s)) s = {};
    /* What's new ids are kept apart so alert traffic can never push them out. */
    s.seen = s.seen && typeof s.seen === 'object' && !Array.isArray(s.seen) ? s.seen : {};
    s.news = Array.isArray(s.news) ? s.news : [];
    s.items = Array.isArray(s.items) ? s.items.slice(0, ITEMS_MAX) : [];
    s.follow = s.follow && typeof s.follow === 'object' ? s.follow : {};
    Object.keys(s.follow).forEach(function (pk) { var f = s.follow[pk]; if (!f || typeof f !== 'object' || Array.isArray(f)) delete s.follow[pk]; });
    s.base = s.base && typeof s.base === 'object' ? s.base : {};   /* sources already read once (their first read is a baseline) */
    s.mute = s.mute && typeof s.mute === 'object' && !Array.isArray(s.mute) ? s.mute : {};
    return s;
  }
  var S = load(null);
  function listedIds() {                                      /* every alert id the bell can list now (before the ITEMS_MAX cut) */
    var o = {};
    try { candidates().forEach(function (x) { o[x.id] = 1; }); } catch (e) { /* a source not read yet */ }
    return o;
  }
  function pruneSeen() {
    var now = Date.now(), ks = Object.keys(S.seen), old = ks.filter(function (k) { return now - S.seen[k] > SEEN_KEEP; });
    if (!old.length && ks.length <= SEEN_MAX) return;
    var cur = listedIds();
    old.forEach(function (k) { if (!cur[k]) delete S.seen[k]; });
    ks = Object.keys(S.seen);
    if (ks.length > SEEN_MAX) ks.filter(function (k) { return !cur[k]; }).sort(function (a, b) { return S.seen[a] - S.seen[b]; })
      .slice(0, ks.length - SEEN_MAX).forEach(function (k) { delete S.seen[k]; });
  }
  function save() {
    if (!R.member) return;
    S.items = S.items.slice(0, ITEMS_MAX);
    pruneSeen();
    var nw = R.doc ? newsItems() : [];
    if (nw.length) {                                          /* What's new: only once the list itself is known */
      var cur = {}; nw.forEach(function (x) { cur[x.id] = 1; });
      S.news = S.news.filter(function (id) { return cur[id]; });
    }
    var fk = Object.keys(S.follow);
    if (fk.length > FOLLOW_MAX) fk.slice(0, fk.length - FOLLOW_MAX).forEach(function (k) { delete S.follow[k]; });
    try { localStorage.setItem(KEY + R.member, JSON.stringify(S)); } catch (e) { /* storage full or blocked: the bell still works this visit */ }
  }
  function isNews(id) { return /^new:/.test(id); }
  function seen(id) { return isNews(id) ? S.news.indexOf(id) >= 0 : Object.prototype.hasOwnProperty.call(S.seen, id); }
  function markSeen(ids) {
    var now = Date.now();
    ids.forEach(function (id) { if (seen(id)) return; if (isNews(id)) S.news.push(id); else S.seen[id] = now; });
    save();
  }

  /* ------------------------------------------------------------------ numbers (the board's own rules) */
  function num(x) { return typeof x === 'number' && isFinite(x); }
  function pct(p) { return num(p) && p > 0 && p < 1 ? (p * 100).toFixed(1) + '%' : ''; }
  function sideWord(s) { return s === 'over' ? 'Over' : s === 'under' ? 'Under' : ''; }
  function fmtLine(x) { return num(x) ? String(Math.round(x * 100) / 100) : String(x == null ? '' : x); }
  function chanceOf(r) {                                     /* potd.printed_p: the chance the board prints on Grader's side */
    var sc = r && r.scout || {};
    if (sc.chance_withheld || sc.hold) return null;
    var sh = sc.shown;
    if (sh && sh.basis === 'excl_push' && num(sh.p_side)) return sh.p_side;
    var p = sc.side === 'over' ? sc.p_over : sc.side === 'under' ? sc.p_under : null;
    p = num(p) ? p : num(sc.p_side) ? sc.p_side : null;
    return p != null && p > 0 && p < 1 ? p : null;
  }
  function gradeOf(r) {
    var sc = r && r.scout || {};
    if (LETTERS[sc.grade] && !sc.hold) return sc.grade;
    return sc.side === 'over' || sc.side === 'under' ? 'Lean ' + sideWord(sc.side) : null;
  }
  function hub() { try { return typeof window.GraderBell === 'function' ? window.GraderBell() : null; } catch (e) { return null; } }
  /* the graded number of one board row: {side, line, stat, app, grade, p, pts, ev, entry} (missing values stay missing, never 0).
     pts / ev are the board's own Edge cell (upgrade-hub.js edgeValue through GraderBell.edge): none on a side the app does not
     offer, EV % where the board shows EV, else points against that row's break-even. */
  function numbers(r, H) {
    if (!r) return null;
    var sc = r.scout || {}, p = chanceOf(r), e = null;
    var sold = sc.offer_fact && sc.offer_fact.actionable === false && sc.grade === 'D';     /* os-l1: a letter for reading, never one of Grader's picks */
    if (sold) p = null;
    try { e = H && H.edge ? H.edge(r) : null; } catch (err) { e = null; }
    var ok = e && num(e.v);
    return {side: !sold && sc.side || null, line: r.offer && r.offer.line, stat: r.market && (r.market.stat_label || r.market.stat), app: r.offer && (r.offer.platform_label || r.offer.platform),
      grade: sold ? null : gradeOf(r), p: p, pts: ok && e.kind !== 'ev' ? e.v : null, ev: ok && e.kind === 'ev' ? e.v : null, entry: e && e.entry || '',
      player: r.player && r.player.name, sport: r.sport, key: H && H.key ? H.key(r) : null, forecast_at: sc.forecast_at || null, share: shareLink(r)};
  }
  function tone(n) {
    var d = n && num(n.pts) ? n.pts : n && num(n.ev) ? n.ev : null;
    if (d != null) return d > 0 ? 'good' : d > -2 ? 'near' : 'poor';
    return n && n.grade && LETTERS[n.grade] ? 'good' : 'near';
  }
  function sgn(d) { return (d > 0 ? '+' : d < 0 ? '\u2212' : '\u00b1') + Math.abs(d).toFixed(1); }
  function gradedHtml(n) {
    if (!n || (!n.grade && n.p == null && !n.note)) return '';
    var g = (n.note ? '<span class="sc-bi__sd">' + esc(n.note) + '</span>' : '') +
      (n.grade ? '<b class="sc-bi__l' + (LETTERS[n.grade] ? '' : ' is-lean') + '">' + esc(n.grade) + '</b>' : '');
    var p = n.p != null ? '<span class="sc-bi__p is-' + tone(n) + '">' + pct(n.p) + '</span><small>model estimate</small>' : '';
    var e = num(n.pts) ? '<span class="sc-bi__e is-' + tone(n) + '" title="' + esc('Grader chance against the ' + (n.entry || 'entry') + ' break-even') + '">' +
      sgn(n.pts) + ' pts vs break-even</span>' :
      num(n.ev) ? '<span class="sc-bi__e is-' + tone(n) + '" title="' + esc('Average return a pick against the ' + (n.entry || 'entry') + ' break-even') + '">' +
      sgn(n.ev) + '% EV</span>' : '';
    return '<div class="sc-bi__g">' + g + p + e + '</div>';
  }

  /* ------------------------------------------------------------------ Share to Discord (K7) */
  function shareLink(r) {                                     /* the hub's own shared-prop link (upgrade-hub.js openShared); no member id */
    if (!r || !r.player || !r.market) return location.origin + '/#/board';
    var q = new URLSearchParams({sport: r.sport, player: r.player.key || '', stat: r.market.stat || '', period: r.market.period || '', book: r.offer && r.offer.platform || '', line: r.offer ? String(r.offer.line) : ''});
    return location.origin + '/?' + q.toString();
  }
  function when(iso) {
    var t = Date.parse(iso || '');
    if (!isFinite(t)) return '';
    try { return new Date(t).toLocaleString([], {month: 'short', day: 'numeric', hour: 'numeric', minute: '2-digit'}); } catch (e) { return ''; }
  }
  /* text for a pick: {player, side, line, stat, scope, app, grade, p, forecast_at, link} -> Discord markdown, no claim beyond the numbers */
  function pickText(x) {
    var head = '**' + [x.player, sideWord(x.side), fmtLine(x.line), x.stat].filter(Boolean).join(' ') + '**' + (x.scope ? ' (' + x.scope + ')' : '') + (x.app ? ' \u00b7 ' + x.app : '');
    var g = [x.grade ? 'Grader: **' + x.grade + '**' : 'Grader', x.p != null ? pct(x.p) + ' model estimate' : '', x.forecast_at ? 'forecast ' + when(x.forecast_at) : ''].filter(Boolean).join(' \u00b7 ');
    return head + '\n' + g + (x.link ? '\n<' + x.link + '>' : '');
  }
  function presetText(x) {
    return '**Prop Grader view: ' + String(x.name || 'Saved view').slice(0, 80) + '**' + (x.summary ? '\n' + String(x.summary).slice(0, 300) : '') +
      (x.link ? '\n<' + x.link + '>' : '') + '\nEvery line on it shows Grader\u2019s side, chance and letter or Lean.';
  }
  function copy(text, label) {
    function done() { V.toast((label || 'Copied') + ' for Discord. Paste it in any channel.'); }
    function fallback() {
      var ta = D.createElement('textarea');
      ta.value = text; ta.setAttribute('readonly', ''); ta.style.cssText = 'position:fixed;top:-1000px;opacity:0';
      D.body.appendChild(ta); ta.select();
      var ok = false;
      try { ok = D.execCommand('copy'); } catch (e) { ok = false; }
      ta.remove();
      if (ok) done(); else V.toast('Copy did not work' + (document.documentElement.hasAttribute('data-app-feel') ? '' : ' in this browser') + '. Long-press the text to copy it.');
    }
    if (navigator.clipboard && navigator.clipboard.writeText) navigator.clipboard.writeText(text).then(done, fallback);
    else fallback();
  }
  var SHARES = {};                                            /* id -> pick or preset object, for buttons this file draws */
  function share(o) {
    if (!o) return false;
    if (o.kind === 'preset') copy(presetText(o), 'View copied');
    else copy(pickText(o), 'Pick copied');
    return true;
  }
  /* the hook for other surfaces (card, presets): a button with data-share-discord and either data-share-id (this file's own) or
     data-share-key (a board row key: its numbers are read from the page's own rows) or data-share-url + data-share-name (a preset) */
  D.addEventListener('click', function (e) {
    var b = e.target.closest && e.target.closest('[data-share-discord]');
    if (!b) return;
    e.preventDefault();
    var id = b.getAttribute('data-share-id'), k = b.getAttribute('data-share-key'), url = b.getAttribute('data-share-url');
    if (id && SHARES[id]) { share(SHARES[id]); return; }
    if (k) {
      var H = hub(), r = H && (H.records || []).filter(function (x) { return H.key(x) === k; })[0];
      if (r) { var n = numbers(r, H); share({player: n.player, side: n.side, line: n.line, stat: n.stat, scope: r.market.period_label || '', app: n.app, grade: n.grade, p: n.p, forecast_at: n.forecast_at, link: n.share}); }
      else V.toast('This line is no longer on the board.');
      return;
    }
    if (url && /^https?:\/\//.test(url)) share({kind: 'preset', name: b.getAttribute('data-share-name') || '', summary: b.getAttribute('data-share-summary') || '', link: url});
  });

  /* ------------------------------------------------------------------ data */
  var R = {member: null};
  function get(H, path, cb) {
    if (R.busy[path]) return;
    var request = R;
    R.busy[path] = true;
    H.read(path).then(function (d) {
        if (request !== R) return;
        if (!d || (path === 'mine' && (d.member !== R.member || !Array.isArray(d.receipts)))) return failed();
        R.busy[path] = false; R.at[path] = Date.now(); cb(d);
        if (!S.base[path]) {                                  /* the first read of a source on this device: what is there is not "new" */
          S.base[path] = 1;
          markSeen((path === 'bell' ? dropItems().concat(newsItems()) : path === 'potd' ? potdItems() : settledItems().concat(movedItems())).map(function (x) { return x.id; }));
        }
        if (B.open) readTab();                                  /* arrived while the panel is open: shown as New, counted as read */
        paint();
      }, failed);
    function failed() {
      if (request !== R) return;
      R.busy[path] = false; R.at[path] = Date.now();
      if (path === 'mine') { R.mine = null; paint(); }
    }
  }
  function due(path, ms) { return !R.at[path] || Date.now() - R.at[path] >= ms; }
  function refresh(soon) {                                    /* soon: the panel just opened - anything older than a minute is read again */
    if (D.visibilityState !== 'visible' && !soon) return;
    var H = hub();
    if (!H || !H.member || typeof H.read !== 'function') return;
    if (R.member !== H.member) {
      R = {member: H.member, doc: null, potd: null, mine: null, at: {}, busy: {}};
      S = load(H.member); B.fresh = {}; SHARES = {};
    }
    if (due('bell', soon ? 60000 : 300000)) get(H, 'bell', function (d) {
      R.doc = d; addDiscord();
      try { D.dispatchEvent(new CustomEvent('scout:bell-doc', {detail: d})); } catch (e) { /* old browser */ }   /* page-tours.js: video paths */
    });
    if (D.querySelector('script[src="/upgrade/potd.js"],script[src^="/upgrade/potd.js?v="]') && due('potd', soon ? 60000 : 300000)) get(H, 'potd', function (d) { R.potd = d; });
    if (due('mine', soon ? 120000 : 600000)) get(H, 'mine', function (d) { R.mine = d; });
    collect();
    paint();
  }

  /* ------------------------------------------------------------------ the items */
  function potdItems() {
    var out = [];
    ((R.potd && R.potd.sports) || []).forEach(function (s) {
      var c = s.today;
      if (!c || !c.player) return;
      var n = {grade: c.grade || null, p: num(c.p) ? c.p : null, pts: null};
      var res = c.result ? (num(c.actual) ? 'Final ' + fmtLine(c.actual) + ' \u00b7 ' : '') + c.result : '';
      var id = 'potd:' + s.sport + ':' + c.day;
      SHARES[id] = {player: c.player, side: c.side, line: c.line, stat: c.stat_words || c.stat_label, scope: c.period_label || '', app: 'PrizePicks', grade: c.grade, p: n.p,
        link: location.origin + '/?' + new URLSearchParams({sport: s.sport, player: c.player_key || '', stat: c.stat || '', period: c.period || '', book: 'prizepicks', line: String(c.line)}).toString()};
      out.push({id: id, kind: 'potd', at: Date.parse(c.start_utc || '') || 0, head: 'Pick of the Day \u00b7 ' + (s.label || SPORT[s.sport] || s.sport),
        title: [c.player, sideWord(c.side), fmtLine(c.line), c.stat_words || c.stat_label].filter(Boolean).join(' '),
        sub: [c.matchup || '', c.start_ct || '', res].filter(Boolean).join(' \u00b7 '), n: n, go: {hash: '#/tools?v3=potd'}, share: id});
    });
    return out;
  }
  /* Grader's letter and chance only on the side Grader graded; a pick on the other side names Grader's side, no letter */
  function settledNumbers(r) {
    var own = r.on_side !== false && (!r.scout_side || r.scout_side === r.side);
    if (own) return {grade: LETTERS[r.grade] ? r.grade : null, p: num(r.displayed_p) ? r.displayed_p : null, pts: null};
    return {grade: null, p: null, pts: null, note: r.scout_side === 'over' || r.scout_side === 'under' ? 'Grader: ' + sideWord(r.scout_side) : ''};
  }
  /* a tracked pick still open whose offer now shows another line (same offer id, the hub's genRec rule): the recheck prompt */
  function movedItems() {
    var H = hub(), out = [];
    if (!H || !R.mine) return out;
    var byKey = {};
    (H.records || []).forEach(function (r) { byKey[H.key(r)] = r; });
    (R.mine.receipts || []).forEach(function (r) {
      if (r.status !== 'pending' || !r.row_id) return;
      var row = byKey[[r.sport, r.platform, r.row_id].join('|')];
      if (!row || !row.offer || H.unavailable(row) || Number(row.offer.line) === Number(r.line) || !num(Number(row.offer.line))) return;
      var x = numbers(row, H), sd = sideWord(r.side);
      if (x.side && x.side !== r.side) x = {grade: null, p: null, pts: null, key: x.key,
        note: 'Grader at ' + fmtLine(row.offer.line) + ': ' + sideWord(x.side) + (LETTERS[x.grade] ? ' ' + x.grade : '') + (x.p != null ? ' ' + pct(x.p) + ' model estimate' : '')};
      out.push({id: 'moved:' + r.id + ':' + fmtLine(row.offer.line), kind: 'moved', at: Date.parse(row.offer.seen_at || '') || Date.parse(r.tracked_at || '') || 0,
        head: 'Your pick \u00b7 line moved, recheck', title: [r.player || r.nick, sd, fmtLine(r.line), r.stat_label].filter(Boolean).join(' ') + ' \u00b7 line now ' + fmtLine(row.offer.line),
        sub: (r.platform_label || (row.offer && row.offer.platform_label) || '') + ' \u00b7 tracked at ' + fmtLine(r.line), n: x, go: {key: H.key(row)}});
    });
    return out.slice(0, 15);
  }
  function settledItems() {
    var out = [], now = Date.now();
    ((R.mine && R.mine.receipts) || []).forEach(function (r) {
      if (['hit', 'miss', 'push'].indexOf(r.status) < 0) return;
      var t = (r.timeline || []).filter(function (x) { return x.kind === 'settled'; })[0], at = t ? Date.parse(t.at) : NaN;
      if (!isFinite(at) || now - at > 7 * 86400000) return;
      var sd = sideWord(r.side), other = r.side === 'over' ? 'Under' : 'Over';
      var went = r.status === 'push' ? 'pushed at ' + fmtLine(r.line) : 'went ' + (r.status === 'hit' ? sd : other);
      out.push({id: 'settled:' + r.id + ':' + r.status, kind: 'settled', at: at, head: 'Settled \u00b7 ' + (SPORT[r.sport] || r.sport || ''),
        title: [r.player, sd, fmtLine(r.line), r.stat_label].filter(Boolean).join(' ') + ' ' + went + (num(r.final) ? ' (' + fmtLine(r.final) + ')' : ''),
        sub: 'Tracked at ' + fmtLine(r.line) + (r.platform_label ? ' on ' + r.platform_label : ''),
        n: settledNumbers(r), go: {hash: '#/picks'}});
    });
    return out.slice(0, 15);
  }
  /* client items: saved-view matches (the hub's Live highlight notices) and new lines for starred players, kept on this device */
  function keep(item) {                                       /* one item per line: a starred player's line that also matches a view shows once */
    var k = item.go && item.go.key;
    if (S.items.some(function (x) { return x.id === item.id || (k && x.go && x.go.key === k && Math.abs((x.at || 0) - (item.at || 0)) < 216e5); })) return;
    S.items.unshift(item);
  }
  function collect() {
    var H = hub();
    if (!H) return;
    var byKey = {};
    (H.records || []).forEach(function (r) { byKey[H.key(r)] = r; });
    // Drop a previously saved local alert if its current row is now research only.
    if (H.ga) S.items = S.items.filter(function (x) {
      var current = x.go && byKey[x.go.key];
      return !current || !H.ga(current);
    });
    (H.notices || []).forEach(function (n) {
      var r = byKey[n.id];
      if (!r || H.unavailable(r) || (H.ga && H.ga(r))) return;
      var x = numbers(r, H);
      keep({id: 'view:' + n.id + ':' + (r.offer.revision || ''), kind: 'view', at: n.at || Date.now(), head: 'Your view \u00b7 ' + (n.view || 'Saved view'),
        title: [x.player, x.side ? sideWord(x.side) : '', fmtLine(x.line), x.stat].filter(Boolean).join(' '), sub: x.app || '', n: x, go: {key: n.id}});
    });
    var watch = H.watch || [], recs = H.records || [];
    if (watch.length && recs.length) {
      /* per starred player: every row key on the board now (time = now) plus keys gone less than GONE_KEEP; a key is announced
         only when it was never known on this device. Capped by dropping keys no longer listed, oldest first - never a live one. */
      var now = Date.now(), cur = {}, first = {};
      recs.forEach(function (r) {
        var pk = H.playerKey(r);
        if (watch.indexOf(pk) < 0) return;
        (cur[pk] = cur[pk] || []).push(r);
      });
      Object.keys(cur).forEach(function (pk) {
        var st = S.follow[pk];
        if (!st) { st = S.follow[pk] = {}; first[pk] = 1; }       /* first sight on this device: every line now is a baseline */
        cur[pk].forEach(function (r) {
          var k = H.key(r), known = Object.prototype.hasOwnProperty.call(st, k);
          st[k] = now;
          if (known || first[pk] || H.unavailable(r) || (H.ga && H.ga(r))) return;      /* a held or started line is known, never announced; ga-guards-1221: nor a ga row */
          var x = numbers(r, H);
          keep({id: 'follow:' + k, kind: 'follow', at: now, head: 'Starred player \u00b7 new line',
            title: [x.player, x.side ? sideWord(x.side) : '', fmtLine(x.line), x.stat].filter(Boolean).join(' '), sub: x.app || '', n: x, go: {key: k}});
        });
        var ks = Object.keys(st);
        ks.forEach(function (k) { if (now - st[k] > GONE_KEEP) delete st[k]; });
        ks = Object.keys(st);
        if (ks.length > FOLLOW_KEYS) ks.filter(function (k) { return st[k] < now; }).sort(function (a, b) { return st[a] - st[b]; })
          .slice(0, ks.length - FOLLOW_KEYS).forEach(function (k) { delete st[k]; });
      });
      Object.keys(S.follow).forEach(function (pk) { if (watch.indexOf(pk) < 0) delete S.follow[pk]; });   /* unstarred: a later star starts fresh */
    }
    save();
  }
  function dropItems() {
    var out = [], H = hub(), byKey = {};
    if (H) (H.records || []).forEach(function (r) { byKey[H.key(r)] = r; });
    ((R.doc && R.doc.drops) || []).forEach(function (d) {
      var rows = (d.keys || []).map(function (k) { return byKey[k]; }).filter(function (r) { return r && !H.unavailable(r) && !(H.ga && H.ga(r)); });   /* ga-guards-1221: a ga row never makes a drop match a saved view / starred player, nor its best line */
      var views = [], best = null;
      ((H && H.alerts) || []).forEach(function (a) {
        if (!a || !a.filters) return;
        var m = rows.filter(function (r) { try { return H.matches(r, a.filters); } catch (e) { return false; } });
        if (m.length) views.push([a.name || 'Saved view', m]);
      });
      var starred = rows.filter(function (r) { return (H && H.watch || []).indexOf(H.playerKey(r)) >= 0; });
      var pool = views.length ? [].concat.apply([], views.map(function (v) { return v[1]; })) : starred.length ? starred : rows;
      pool.forEach(function (r) { var x = numbers(r, H); if (x.p != null && LETTERS[x.grade] && (!best || x.p > best.p)) best = x; });
      var b = d.best && d.best[0], liveBest = b && byKey[b.key];
      if (!best && b && !(liveBest && H && H.ga && H.ga(liveBest))) { best = {player: b.player, side: b.side, line: b.line, stat: b.stat, grade: b.grade, p: b.p, pts: null, key: b.key}; }
      var match = views.map(function (v) { return v[1].length + ' match ' + v[0]; }).concat(starred.length ? [starred.length + ' starred player' + (starred.length > 1 ? 's' : '')] : []);
      out.push({id: 'drop:' + d.id, kind: 'drop', quiet: !views.length && !starred.length, at: Date.parse(d.at) || 0,
        head: 'New lines \u00b7 ' + d.book_label + ' \u00b7 ' + d.sport_label,
        title: d.n + ' new ' + d.sport_label + ' line' + (d.n === 1 ? '' : 's') + (d.bplus ? ' \u00b7 ' + d.bplus + ' graded B+ or better' : d.graded ? ' \u00b7 ' + d.graded + ' with a letter' : ''),
        sub: match.length ? match.join(' \u00b7 ') : (d.stats || []).slice(0, 3).map(function (s) { return s.stat + ' ' + s.n; }).join(' \u00b7 '),
        best: best ? [best.player, sideWord(best.side), fmtLine(best.line), best.stat].filter(Boolean).join(' ') : '', n: best,
        go: best && best.key && byKey[best.key] ? {key: best.key} : {hash: '#/board?sport=' + encodeURIComponent(d.sport)}});
    });
    return out;
  }
  function newsItems() {
    var w = R.doc && R.doc.whatsnew || {};
    /* whoever reads this inside the iPhone app has it already */
    var inApp = document.documentElement.hasAttribute('data-pg-iphone');
    var canNotify = !!(window.scoutNotify && window.scoutNotify.shown());       /* only for somebody who has the switch */
    return (w.entries || []).filter(function (e) { return !(inApp && e.id === 'iphone-app') && !(e.id === 'notifications-1227' && !canNotify); }).map(function (e) {
      return {id: 'new:' + e.id, kind: 'news', at: Date.parse(e.date) || 0, head: e.date, title: e.title, sub: e.text, go: {href: e.link}};
    });
  }
  var ALERT_KINDS = [
    ['follow', 'Starred player new line', 'When a player you starred gets a new open line'],
    ['moved', 'Tracked pick line moved', 'When the line moves on one of your open tracked picks'],
    ['view', 'Saved view match', 'When a saved filter view matches a new or updated offer'],
    ['settled', 'Tracked pick settled', 'When a pick you tracked finishes and settles'],
    ['potd', 'Pick of the Day', 'When the day’s pick is posted'],
    ['drop', 'New board drops', 'When PrizePicks or Underdog posts a fresh batch of lines']
  ];
  function candidates() { return potdItems().concat(settledItems(), movedItems(), dropItems(), S.items); }
  function alertItems() {
    var all = candidates().filter(function (x) { return !(S.mute && S.mute[x.kind]); });
    all.sort(function (a, b) { return (b.at || 0) - (a.at || 0); });
    return all.slice(0, ITEMS_MAX);
  }
  function unread(list) { return list.filter(function (x) { return !x.quiet && !seen(x.id); }); }

  /* ------------------------------------------------------------------ the button, the panel */
  var B = {btn: null, panel: null, tab: 'alerts', open: false, fresh: {}};
  function mountButton() {
    var end = D.querySelector('.sc-v3-bar .sc-appbar__end');
    if (!end || end.querySelector('[data-v3-bell]')) return !!end;
    var b = D.createElement('button');
    b.type = 'button'; b.className = 'sc-iconbtn sc-bellbtn'; b.setAttribute('data-v3-bell', '');
    b.setAttribute('aria-haspopup', 'dialog'); b.setAttribute('aria-expanded', 'false'); b.setAttribute('aria-controls', 'sc-bell');
    b.innerHTML = ICON.bell + '<b class="sc-bellbtn__n" hidden></b>';
    end.insertBefore(b, end.firstChild);
    b.addEventListener('click', function () { toggle(!B.open); });
    B.btn = b;
    return true;
  }
  function buildPanel() {
    if (B.panel) return;
    var p = D.createElement('div');
    p.id = 'sc-bell'; p.className = 'sc-bell'; p.hidden = true;
    p.setAttribute('role', 'dialog'); p.setAttribute('aria-modal', 'false'); p.setAttribute('aria-labelledby', 'sc-bell-t');
    p.innerHTML = '<div class="sc-bell__scrim" data-bell="close"></div><div class="sc-bell__box">' +
      '<div class="sc-bell__head"><h2 id="sc-bell-t" tabindex="-1">Notifications</h2><button type="button" class="sc-bell__txt" data-bell="read">Mark all read</button>' +
      '<button type="button" class="sc-bell__x" data-bell="close" aria-label="Close notifications">' + ICON.x + '</button></div>' +
      '<div class="sc-bell__seg" role="tablist" aria-label="Notifications"><button type="button" role="tab" data-bell-tab="alerts">For you<b></b></button>' +
      '<button type="button" role="tab" data-bell-tab="news">What\u2019s new<b></b></button></div>' +
      '<div class="sc-bell__list" role="tabpanel" aria-live="polite"></div><div class="sc-bell__foot"></div></div>';
    D.body.appendChild(p);
    if (V._keepLive) V._keepLive(p);
    B.panel = p;
    p.addEventListener('click', function (e) {
      var t = e.target.closest('[data-bell],[data-bell-tab],[data-bell-go]');
      if (!t) return;
      if (t.hasAttribute('data-bell-tab')) { B.tab = t.getAttribute('data-bell-tab'); readTab(); paint(); return; }
      if (t.hasAttribute('data-bell-go')) { go(t.getAttribute('data-bell-go')); return; }
      var a = t.getAttribute('data-bell');
      if (a === 'close') toggle(false);
      else if (a === 'read') { markSeen(alertItems().concat(newsItems()).map(function (x) { return x.id; })); paint(); }
    });
    p.addEventListener('keydown', function (e) { if (e.key === 'Escape' || e.key === 'Esc') { e.stopPropagation(); toggle(false); } });
  }
  var GO = {};
  function go(id) {
    var g = GO[id];
    if (!g) return;
    toggle(false);
    var H = hub();
    if (g.key && H) { H.open(g.key); return; }
    if (g.hash) { location.hash = g.hash; return; }
    if (g.href && /^\/[^/]/.test(g.href)) location.assign(g.href);
  }
  function readTab() {
    var list = B.tab === 'news' ? newsItems() : alertItems();
    var ids = list.map(function (x) { return x.id; });
    ids.forEach(function (id) { if (!seen(id)) B.fresh[id] = true; });
    markSeen(ids);
  }
  function toggle(on) {
    if (!mountButton()) return;
    buildPanel();
    B.open = on;
    B.panel.hidden = !on;
    B.btn.setAttribute('aria-expanded', String(on));
    D.documentElement.classList.toggle('sc-bell-on', on);
    if (on) {
      if (!alertItems().length && unread(newsItems()).length) B.tab = 'news';      /* nothing for this member yet: open on What's new */
      refresh(true); readTab(); paint(); place();
      var t = D.getElementById('sc-bell-t'); if (t) t.focus({preventScroll: true});
    } else { B.fresh = {}; paint(); try { B.btn.focus({preventScroll: true}); } catch (e) { /* gone */ } }
  }
  function place() {
    if (!B.open || !B.btn) return;
    var box = B.panel.querySelector('.sc-bell__box');
    if (innerWidth < 640) { box.style.left = ''; box.style.top = ''; return; }
    var r = B.btn.getBoundingClientRect(), w = Math.min(420, innerWidth - 24);
    box.style.left = Math.round(Math.max(12, Math.min(innerWidth - w - 12, r.right - w))) + 'px';
    box.style.top = Math.round(r.bottom + 8) + 'px';
  }
  function itemHtml(x, i) {
    var gid = 'g' + i; GO[gid] = x.go;
    var shareBtn = '';
    if (x.share) shareBtn = '<button type="button" class="sc-bi__btn" data-share-discord data-share-id="' + esc(x.share) + '" aria-label="Copy for Discord">' + ICON.share + '<span>Share</span></button>';
    else if (x.n && x.n.key && x.kind !== 'news') shareBtn = '<button type="button" class="sc-bi__btn" data-share-discord data-share-key="' + esc(x.n.key) + '" aria-label="Copy for Discord">' + ICON.share + '<span>Share</span></button>';
    var isNew = B.fresh[x.id] || (!seen(x.id) && !x.quiet);
    return '<article class="sc-bi sc-bi--' + x.kind + (isNew ? ' is-new' : '') + '"><span class="sc-bi__ic" aria-hidden="true">' + (ICON[x.kind] || ICON.view) + '</span>' +
      '<div class="sc-bi__b"><div class="sc-bi__k">' + esc(x.head || '') + (isNew ? '<i class="sc-bi__dot">New</i>' : '') + '</div>' +
      '<button type="button" class="sc-bi__t" data-bell-go="' + gid + '">' + esc(x.title || '') + '</button>' +
      (x.best ? '<div class="sc-bi__s">Top: ' + esc(x.best) + '</div>' : '') +
      gradedHtml(x.n) + (x.sub ? '<div class="sc-bi__s">' + esc(x.sub) + '</div>' : '') + '</div>' +
      (shareBtn ? '<div class="sc-bi__a">' + shareBtn + '</div>' : '') + '</article>';
  }
  /* Bell, picks and the daily pick finish separately. Keep an unchanged alert
     attached through those replies, including when another alert moves above it.
     The action table is always rebuilt from the *current* items in paint(). */
  function updateRows(root, list, markup) {
    var keys = list.map(function (x) { return x.kind + '|' + x.id; });
    var last = root._bellRows;
    root._bellRows = {keys: keys, member: R.member, tab: B.tab};
    if (!last || last.member !== R.member || last.tab !== B.tab || !keys.length || !last.keys.length ||
        last.keys.length !== root.children.length || new Set(keys).size !== keys.length ||
        new Set(last.keys).size !== last.keys.length) {
      root.innerHTML = markup;
      if (last && (last.member !== R.member || last.tab !== B.tab)) root.scrollTop = 0;
      return;
    }
    var old = new Map(), probe = D.createElement('div');
    probe.innerHTML = markup;
    if (probe.children.length !== keys.length) { root.innerHTML = markup; return; }
    last.keys.forEach(function (key, i) { old.set(key, root.children[i]); });
    var nodes = Array.from(probe.children), active = D.activeElement;
    var anchor = null, offset;
    if (root.scrollTop > 0) {
      var top = root.getBoundingClientRect().top;
      anchor = Array.from(root.children).find(function (el) { return el.getBoundingClientRect().bottom > top; });
      if (anchor) offset = anchor.getBoundingClientRect().top;
    }
    old.forEach(function (el, key) { if (keys.indexOf(key) < 0) el.remove(); });
    nodes.forEach(function (fresh, i) {
      var el = old.get(keys[i]);
      if (el) {
        var go = el.querySelector('[data-bell-go]');
        if (go && go.getAttribute('data-bell-go') !== 'g' + i) go.setAttribute('data-bell-go', 'g' + i);
        if (!el.isEqualNode(fresh)) {
          el.className = fresh.className;
          el.replaceChildren.apply(el, Array.from(fresh.childNodes));
        }
      } else el = fresh;
      if (root.children[i] !== el) root.insertBefore(el, root.children[i] || null);
    });
    if (active && root.contains(active) && active !== D.activeElement) active.focus({preventScroll: true});
    if (anchor && root.contains(anchor)) root.scrollTop += anchor.getBoundingClientRect().top - offset;
  }
  function paint() {
    var a = alertItems(), nw = newsItems();
    var ua = unread(a).length, un = unread(nw).length, n = ua + un;
    if (B.btn) {
      var c = B.btn.querySelector('.sc-bellbtn__n');
      c.hidden = !n; c.textContent = n > 9 ? '9+' : String(n);
      B.btn.setAttribute('aria-label', n ? 'Notifications, ' + n + ' new' : 'Notifications');
    }
    if (!B.panel || !B.open) return;
    GO = {};
    B.panel.querySelectorAll('[data-bell-tab]').forEach(function (t) {
      var on = t.getAttribute('data-bell-tab') === B.tab, k = t.getAttribute('data-bell-tab') === 'news' ? un : ua;
      t.setAttribute('aria-selected', String(on)); t.tabIndex = on ? 0 : -1;
      t.querySelector('b').textContent = k ? String(k) : '';
    });
    var list = B.tab === 'news' ? nw : a, L = B.panel.querySelector('.sc-bell__list');
    var markup = list.length ? list.map(itemHtml).join('') : '<div class="sc-bell__empty"><b>' + (B.tab === 'news' ? 'Nothing new yet' : 'All caught up') + '</b><p>' +
      (B.tab === 'news' ? 'New features land here with their date.' : 'Pick of the Day, settled picks, line moves on your open picks, saved-view matches, starred players and new boards show here with Grader\u2019s number.') + '</p></div>';
    updateRows(L, list, markup);
    var w = R.doc && R.doc.whatsnew || {}, H = hub();
    var footer = B.panel.querySelector('.sc-bell__foot'), links = (B.tab === 'alerts' ? '<a href="#/tools" data-bell="close">' + (H && H.alerts && H.alerts.length ? 'Manage saved views' : 'Save a view to get matches here') + '</a>' : '<span>Updates also post in the Discord.</span>') +
      (w.discord ? '<a class="sc-bell__dc" href="' + esc(w.discord) + '" target="_blank" rel="noopener">' + ICON.chat + 'Discord</a>' : '');
    if (footer._links !== links) { footer.innerHTML = links; footer._links = links; }
  }
  addEventListener('resize', function () { if (B.open) place(); }, {passive: true});
  D.addEventListener('click', function (e) {                     /* a click outside the open panel (desktop) closes it */
    if (!B.open || !e.target.closest || innerWidth < 640) return;
    if (!e.target.closest('#sc-bell .sc-bell__box') && !e.target.closest('[data-v3-bell]')) toggle(false);
  });

  /* ------------------------------------------------------------------ More > Community: Discord + What's new */
  function addDiscord() {
    var sheet = D.getElementById('sc-v3-more'), w = R.doc && R.doc.whatsnew || {};
    if (!sheet || sheet.querySelector('[data-v3-bell-group]') || !sheet.querySelector('.sc-more__g')) return;
    var legal = sheet.querySelector('.sc-more__g[aria-label="Legal"]'), tmp = D.createElement('div');
    var rows = '<button type="button" class="sc-more__a" data-v3-bell-news>' + ICON.news + '<span>What\u2019s new</span></button>' +
      (w.discord ? '<a class="sc-more__a" href="' + esc(w.discord) + '" target="_blank" rel="noopener">' + ICON.chat + '<span>Discord</span></a>' : '');
    var has = sheet.querySelector('.sc-more__g[aria-label="Community"]');        /* community-1223: one Community group, with members' slips first */
    if (has) { has.setAttribute('data-v3-bell-group', ''); has.querySelector('.sc-more__list').insertAdjacentHTML('beforeend', rows); return; }
    tmp.innerHTML = '<div class="sc-more__g" role="group" aria-label="Community" data-v3-bell-group><div class="sc-more__h" aria-hidden="true">Community</div><div class="sc-more__list">' + rows + '</div></div>';
    sheet.insertBefore(tmp.firstChild, legal || null);
  }
  function watchSheet() {
    var s = D.getElementById('sc-v3-more');
    if (!s || s.__bell) return !!s;
    s.__bell = true;
    addDiscord();
    new MutationObserver(addDiscord).observe(s, {childList: true});
    s.addEventListener('click', function (e) {
      if (!e.target.closest('[data-v3-bell-news]')) return;
      var scrim = D.querySelector('.sc-v3-scrim');
      if (scrim && !s.hidden) scrim.click();
      B.tab = 'news';
      setTimeout(function () { toggle(true); }, 0);
    });
    return true;
  }
  if (!watchSheet()) { var mo = new MutationObserver(function () { if (watchSheet()) mo.disconnect(); }); mo.observe(D.body, {childList: true}); }

  /* ------------------------------------------------------------------ Alerts page 1-tap switches (sports.md #10) */
  function paintAlertSwitches() {
    var host = D.getElementById('hub-alerts-body');
    if (!host) return;
    var box = host.querySelector('.sc-alert-sw');
    if (!box) {
      box = D.createElement('section');
      box.className = 'sc-alert-sw';
      box.setAttribute('aria-label', 'Show in the bell');
      box.addEventListener('click', function (e) {
        var sw = e.target.closest('button[data-alert-kind]');
        if (!sw) return;
        var k = sw.getAttribute('data-alert-kind');
        if (!k) return;
        S.mute = S.mute || {};
        if (S.mute[k]) delete S.mute[k]; else S.mute[k] = 1;
        save();
        sw.setAttribute('aria-checked', String(!S.mute[k]));
        paint();
      });
      host.insertBefore(box, host.firstChild);
    }
    var html = '<h3>Show in the bell</h3><p>On this device. Your picks, stars and saved views stay as they are.</p><div class="sc-alert-sw-list">' +
      ALERT_KINDS.map(function (row) {
        var on = !(S.mute && S.mute[row[0]]);
        return '<div class="sc-alert-sw-row"><div><b>' + esc(row[1]) + '</b><small>' + esc(row[2]) + '</small></div>' +
          '<button type="button" class="sc-sw" role="switch" aria-checked="' + on + '" data-alert-kind="' + esc(row[0]) + '" aria-label="' + esc(row[1]) + '"><i></i></button></div>';
      }).join('') + '</div>';
    if (box.dataset.html !== html) { box.innerHTML = html; box.dataset.html = html; }
  }
  /* ------------------------------------------------------------------ start */
  mountButton();
  V.onHub(function () {
    setTimeout(function () { refresh(false); }, 2500);
    setInterval(function () { refresh(false); }, 60000);        /* client items each minute; requests only when due (5 / 10 min) */
    var ab = D.getElementById('hub-alerts-body');
    if (ab && !ab.__swObs) {
      ab.__swObs = true;
      paintAlertSwitches();
      new MutationObserver(paintAlertSwitches).observe(ab, {childList: true});
    }
  });
  D.addEventListener('visibilitychange', function () { if (D.visibilityState === 'visible') refresh(false); });
  window.scoutBell = {open: function (tab) { if (tab) B.tab = tab; toggle(true); }, close: function () { toggle(false); }, refresh: function () { refresh(true); }};
  window.scoutShare = {discord: share, pickText: pickText, presetText: presetText};
})();
