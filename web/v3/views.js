/* v3 views.js - the three views v3 still lacked (approved C mocks: design_1119/v3/C/moneylines.html, moves.html, lines-diff.html).
   Runs after shell.js in the member bundle, only on a v3 page (ScoutV3 is defined). Keep everything inside this IIFE: a syntax error
   here would stop the whole bundle (tests/test_ui_v3_gate.py parses every bundle file). Display only: no grade, chance, stake,
   projection or side is worked out here.

   1. Moneylines (#/tools?v3=moneylines): a v3 section inside the hub, so the member never leaves for the classic page. It reads the
      same two GETs the classic Moneylines tab reads (/api/moneylines: CS2 series winners, Thunderpick first, Polymarket / Kalshi as
      attributed comparisons; /api/moneyline-games?league=lol|nba|nfl|soccer|tennis), only while the view is open: 30 s throttle,
      re-read every 60 s while visible (not after a 401), each feed on its own with a deadline (see loadOne). The rules are the classic tab's (web/index.html ML_RENDER block), ported as they are:
      the server-clock anchor (X-Served-At) for Thunderpick quote ages, a Thunderpick price only while current and before the start,
      exchange prices oriented to the card's first team (Kalshi's other YES contract kept apart), only usable, not-started matches,
      a league whose feed answers 404 is hidden, older NBA / NFL odds only on request. Open details and focus survive each repaint.
      Other leagues use only saved /research-games midpoints. Only an explicit league check can read /team-odds.
   2. Line moves (bump = a line moved from its opening) and 3. Lines differ (discrepancy = books list different lines): the board
      with the hub's own quick filter on (#hub-movedOnly, #hub-diff), as the approved mocks build them: a note above the chips, the
      chip named as the button, entries in Views and More, and a #/board?v3=moves|differ link. In Lines differ every row also states
      each book's line for that player, stat and maps / game, from the hub's own board records (the rows the filter keeps). */
(function () {
  'use strict';
  if (!window.ScoutV3) return;
  var V = window.ScoutV3, esc = V.esc, root = document.documentElement;
  var DASH = '—', MINUS = '−', EN = '–';
  function $(id) { return document.getElementById(id); }
  function num(x) { return typeof x === 'number' && isFinite(x); }
  function pct(x) { return x == null || !isFinite(+x) ? DASH : (x * 100).toFixed(1) + '%'; }
  function fold(x) { return String(x == null ? '' : x).normalize('NFD').replace(/[̀-ͯ]/g, '').toLowerCase(); }
  function nrm(x) { return String(x || '').toLowerCase().replace(/[^a-z0-9]/g, ''); }
  function base() { return V.page === 'lol' ? '/lol' : (V.page === 'sports' || V.page === 'sports-results') ? '/sports' : '/'; }
  function hubBtn(id) { return document.querySelector('#u-hub .h-sidebar [data-hub="section"][data-id="' + id + '"]'); }
  function when(s) {
    if (!s) return 'Start not listed';
    var d = new Date(String(s).replace(' ', 'T'));
    if (isNaN(d)) return String(s);
    /* qa-1210 tools-15: the app's own time words (upgrade.js when): "6:00 PM", "Tomorrow 6:00 PM", else "Thu, Dec 11, 6:00 PM" -
       never a leading zero ("06:00 PM") */
    var t = d.toLocaleTimeString([], {hour: 'numeric', minute: '2-digit'}), key = function (x) { return x.getFullYear() + '-' + x.getMonth() + '-' + x.getDate(); };
    var now = new Date(), tmr = new Date(now.getTime() + 86400000);
    return key(d) === key(now) ? t : key(d) === key(tmr) ? 'Tomorrow ' + t : d.toLocaleDateString([], {weekday: 'short', month: 'short', day: 'numeric'}) + ', ' + t;
  }

  /* ================================================================ 1. Moneylines */
  var LEAGUES = ['nba', 'nfl', 'lol', 'soccer', 'tennis'];
  var REFERENCES = ['dota', 'valorant', 'cod', 'nhl', 'wnba', 'mlb', 'cbb', 'cfb'];
  var FIELD = ['nba','nfl','nhl','mlb','wnba','cbb','cfb','soccer','tennis'];
  var ESPORTS = ['cs2','lol','dota','valorant','cod'];
  var ML_SPORTS = FIELD.concat(ESPORTS);
  var NAMES = {cs2: 'CS2', lol: 'LoL', nba: 'NBA', nfl: 'NFL', soccer: 'Soccer', tennis: 'Tennis',
    dota: 'Dota 2', valorant: 'Valorant', cod: 'CoD', nhl: 'NHL', wnba: 'WNBA', mlb: 'MLB', cbb: 'CBB', cfb: 'CFB'};
  var PLAT = {polymarket: 'Polymarket', kalshi: 'Kalshi'};
  /* Loading (2026-11-30, finding B): every feed loads on its own - one hung or failed sport never holds the others. Each request
     has a deadline (DEADLINE_MS, aborted) and at most one retry after a short wait with jitter (401 / 404 never retried),
     and always settles, so the loading state always clears. Refresh restarts a feed still waiting. A 401 shows the sign-in once
     and stops the minute re-read until the next successful answer. A failed refresh keeps the last good prices with their real
     age; each quote still leaves at its own freshness limit (EX_MAX_AGE_S = moneyline.STALE_AFTER for the exchanges, LIMIT_S for
     the leagues), measured on the server's clock (X-Served-At), never in a calculation once expired. */
  var DEADLINE_MS = 12000, RETRY_WAIT_MS = 800, EX_MAX_AGE_S = 180;
  var LIMIT_S = {soccer: 300, tennis: 300, lol: 600, nba: 1800, nfl: 1800};
  /* mlgames-1224: NBA / NFL games are read every 30 min once they start within 36 h and every 6 h before that (sports/games/collect.py
     CONTEXT_NEAR_*, CONTEXT_FAR_*), and a near read lands 5 to 9 min after it is due. The flat 30 min limit hid most games most of the
     time (1 of 16 NFL games on 2026-12-24 10:52Z). Now a near game's price is current for 75 min (team_odds.GAME_NEAR_S), and a game
     whose last price is older is still listed, as an older quote: with its age, never as the best price or the market favorite. */
  var NEAR = {leagues: ['nba', 'nfl'], start: 36 * 3600e3, limit: 75 * 60e3};
  var ML = {data: null, at: 0, served: null, err: null, failedAt: 0}, FEEDS = {}, AUTH = null, INFLIGHT = {};
  var ST = {sport: 'all', q: '', more: {}, loading: false, checked: 0};
  var sec = null, list = null, mlOn = false, opening = false;
  var refs = {}, refExpiry = null, refChoice = '', refNote = '', refIndex = null;
  var refTimer = null, refQueue = [], refJobs = 0, refBlocked = false;
  var REF_MAX_MS = 600000, REF_CHECK_MS = 120000;  /* team_odds.POLY_LIMIT_S and POLY_EVERY_S */

  /* -- the classic tab's rules (web/index.html ML_RENDER block), unchanged */
  function agoMs(ms) {
    var s = Math.max(0, Math.round(ms / 1000));
    return s < 90 ? s + ' s ago' : s < 5400 ? Math.round(s / 60) + ' min ago' : Math.round(s / 3600) + ' h ago';
  }
  function ago(t, now) { var v = Date.parse(t); return isNaN(v) ? '' : agoMs((now == null ? mlNow() : now) - v); }
  /* ' (09:05)': the local clock time a quote was read, next to its age */
  function clock(t) {
    var d = new Date(t);
    return isNaN(d) ? '' : ' (' + d.toLocaleTimeString([], {hour: 'numeric', minute: '2-digit'}) + ')';
  }
  function cents(x) { return x == null ? EN : (x * 100).toFixed(1) + '¢'; }
  function qty(x) { return x == null ? EN : Math.round(x).toLocaleString(); }
  function mlNow() {
    if (!ML.at) return Date.now();
    var b = ML.data && ML.data.at ? Date.parse(ML.data.at) : NaN, anchor = Math.max(ML.served || -Infinity, isNaN(b) ? -Infinity : b);
    return typeof anchor === 'number' && isFinite(anchor) ? anchor + (Date.now() - ML.at) : Date.now();
  }
  function feedNow(doc) { return doc && num(doc._served) ? doc._served + (Date.now() - doc._at) : Date.now(); }
  function tpAge(t) {
    var v = Math.max(Date.parse(t && t.retrieved_at) || 0, Date.parse(t && t.event_last_observed) || 0);
    return v ? Math.max(0, (mlNow() - v) / 1000) : null;
  }
  function mlStarted(m) { return !!(m && (m.started || (m.start && Date.parse(m.start) <= mlNow()))); }
  function tpLive(t, m) {
    if (!t || !(t.eligible != null ? t.eligible : t.usable) || t.started || mlStarted(m)) return false;
    var a = tpAge(t); return a != null && a <= (t.max_age_s || 180);
  }
  /* an exchange source's age now: its age when the shared copy was built + the time since (server clock) */
  function exAge(p) {
    var d = ML.data || {}, s = (d.sources || {})[p], at = Date.parse(d.at);
    return s && num(s.age_s) && !isNaN(at) ? s.age_s + Math.max(0, (mlNow() - at) / 1000) : null;
  }
  /* the match as it stands now: an exchange block whose source passed EX_MAX_AGE_S is no longer usable (nor its baseline) */
  function liveM(m) {
    var P = m.platforms || {}, out = null;
    ['polymarket', 'kalshi'].forEach(function (p) {
      var a = P[p] && P[p].usable ? exAge(p) : null;
      if (a == null || a <= EX_MAX_AGE_S) return;
      out = out || Object.assign({}, m, {platforms: Object.assign({}, P)});
      out.platforms[p] = Object.assign({}, P[p], {usable: false});
      if (m.baseline && m.baseline.platform === p) out.baseline = {};
    });
    return out || m;
  }
  function exUsable(m) { var P = m.platforms || {}; return !!((P.polymarket || {}).usable || (P.kalshi || {}).usable); }
  function mlUsable(m) { return exUsable(m) || tpLive(m.thunderpick, m); }
  function agoSec(s) { return s == null ? EN : s < 90 ? Math.round(s) + ' s ago' : s < 5400 ? Math.round(s / 60) + ' min ago' : Math.round(s / 3600) + ' h ago'; }
  function utcTime(s) { var d = new Date(s); return isNaN(d) ? EN : d.toISOString().slice(11, 19) + ' UTC'; }
  /* each platform block speaks for the card's first team: a block listing the teams the other way round is turned round (Kalshi: its
     other YES contract, never 1 - p) */
  function reversed(k, A, B) { return !!(k.team_a_name && nrm(k.team_a_name) === nrm(B) && nrm(k.team_a_name) !== nrm(A)); }
  function priceA(m, p, A, B) {
    var k = (m.platforms || {})[p]; if (!k || !k.usable) return null;
    return reversed(k, A, B) ? (p === 'kalshi' ? k.prob_b_yes : (k.prob_a == null ? null : 1 - k.prob_a)) : k.prob_a;
  }
  function statusLine(d) {
    var t = d.thunderpick || {}, qc = t.quotes_confirmed_at, qa = qc ? Math.max(0, (mlNow() - Date.parse(qc)) / 1000) : null;
    var out = qa != null && qa <= (t.max_age_s || 4500) ? ['Thunderpick odds checked ' + agoSec(qa)] : [];
    Object.keys(d.sources || {}).forEach(function (k) {
      var v = d.sources[k], a = exAge(k);
      if (v && v.ok && a != null && a <= EX_MAX_AGE_S) out.push((PLAT[k] || k) + ': prices from ' + agoSec(a));
    });
    return out.join(' · ');
  }

  /* -- markup */
  /* table heads: the full name, wrapped (never cut to one word: 'NorthEast United FC' read 'FC'), the full name
     also in the title; the role (Home / Away) under it when the feed names it */
  function head(full, role) {
    var s = String(full || '');
    return '<th scope="col" title="' + esc(s) + '"><span class="v3x-nm" lang="en">' + esc(s) + '</span>' + (role ? '<small>' + esc(role) + '</small>' : '') + '</th>';
  }
  function roles(g, teams) {
    return teams.map(function (t, i) {
      if (g.home && g.away) return t === g.home ? 'Home' : t === g.away ? 'Away' : '';
      return '';
    });
  }
  /* best: per column, the row indexes holding the best current price (empty when none is marked) - see bestCols */
  function table(teams, rows, rl, best) {
    var r = rl || [], b = best || [];
    var marked = b.some(function (x) { return x && x.length > 0; });
    return '<div class="v3x-mlt-wrap"><table class="v3x-mlt v3x-mlt--' + teams.length + '" aria-label="Moneyline prices">' +
      (marked ? '<caption class="sc-sr">Best current price for each side in bold</caption>' : '') + '<colgroup><col class="c-src">' +
      teams.map(function () { return '<col class="c-px">'; }).join('') + '</colgroup><thead><tr><th scope="col">Source</th>' +
      teams.map(function (t, i) { return head(t, r[i]); }).join('') + '</tr></thead><tbody>' +
      rows.map(function (q, ri) {
        return '<tr><th scope="row">' + esc(q.source) + '<small>' + esc(q.type) + (q.age ? ' · ' + esc(q.age) : '') + '</small></th>' +
          q.values.map(function (v, j) { return '<td' + (b[j] && b[j].indexOf(ri) >= 0 ? ' class="is-best"' : '') + '>' + (v == null ? '<span aria-label="Price unavailable">' + DASH + '</span>' : esc(v)) + '</td>'; }).join('') + '</tr>';
      }).join('') + '</tbody></table>' + (marked ? '<p class="v3x-best-note">Bold: the best current price for that side across ' + rows.length + ' books.</p>' : '') + '</div>';
  }
  /* -- prices vs the Grader (display only). American odds compare only with American odds, from current quotes: for each side the
     highest price (the best payout) is the best price, marked when at least two books quote that side and they differ. */
  function bestCols(quotes, n) {
    var out = [];
    for (var j = 0; j < n; j++) {
      var vals = quotes.map(function (q) { var v = (q.prices || [])[j]; return q.kind === 'american' && num(v) ? v : null; });
      var have = vals.filter(function (v) { return v != null; });
      var top = Math.max.apply(null, have);
      if (have.length < 2 || top === Math.min.apply(null, have)) { out.push([]); continue; }
      out.push(vals.reduce(function (a, v, i) { if (v === top) a.push(i); return a; }, []));   /* every book sharing the best price */
    }
    return out;
  }
  function implied(kind, v) { return !num(v) ? null : kind === 'midpoint' ? v : v >= 100 ? 100 / (v + 100) : v <= -100 ? -v / (-v + 100) : null; }
  /* the market favorite: the side every current quote prices highest (no favorite when a quote is level, incomplete or the books
     disagree) -> {team} | {split: true} | null */
  function marketFav(teams, quotes) {
    var idx = quotes.map(function (q) {
      var ps = (q.prices || []).map(function (v) { return implied(q.kind, v); });
      if (ps.length !== teams.length || ps.some(function (x) { return x == null; })) return null;
      var hi = Math.max.apply(null, ps), i = ps.indexOf(hi);
      return ps.lastIndexOf(hi) === i ? i : null;
    });
    if (!idx.length || idx.some(function (i) { return i == null; })) return null;
    return idx.every(function (i) { return i === idx[0]; }) ? {team: teams[idx[0]]} : {split: true};
  }
  /* one line: the market favorite and whether the Grader pick (a direction, never a chance) agrees with it */
  function vsLine(fav, pick) {
    /* a pick made from the market alone is the market favorite by construction: then only the favorite is stated */
    var has = pickOk(pick) && !/^Market (only|tie-break)$/.test(pick.basis || ''), out = '';
    if (fav && fav.team) {
      out = has ? (nrm(fav.team) === nrm(pick.team) ? 'Grader pick agrees with the market favorite, ' + esc(fav.team) + '.'
        : 'Grader pick differs from the market favorite, ' + esc(fav.team) + '.') : 'Market favorite: ' + esc(fav.team) + '.';
    } else if (fav && fav.split) out = 'The sources disagree on the favorite.';
    return out ? '<p class="v3x-ml-vs">' + out + '</p>' : '';
  }
  /* a Grader pick is shown only when at least one factor points somewhere: with no factor at all gradecore.winner names a side by an
     alphabetical tie-break, which is not a pick (2026-11-30, display only - the logged decision is unchanged) */
  function pickOk(pick) { return !!(pick && pick.team && (pick.factors || []).length); }
  function noPick(why) {
    return '<div class="v3x-ml-pick v3x-ml-pick--none"><small>No Grader pick</small><span>' + esc(why) + '</span></div>';
  }
  var NO_FACTOR = 'No current price or matchup factor points to either side.';
  var NO_TEAMS = 'The listing does not name two different teams.';
  function pickHead(pick, older, none) {
    if (!pick || !pick.team) return none ? noPick(none) : '';
    if (!pickOk(pick)) return noPick(NO_FACTOR);
    return '<div class="v3x-ml-pick"><small>' + (older ? 'At last quote' : 'Grader pick') + (pick.basis ? ' · ' + esc(pick.basis) : '') + '</small><b>' + esc(pick.team) + '</b></div>';
  }
  function pickWhy(pick) {
    if (!pickOk(pick)) return '';
    return '<details class="v3x-det" data-k="pick"><summary>Why ' + esc(pick.team) + (pick.basis ? ' · ' + esc(pick.basis) : '') + '</summary>' + factors(pick) + '</details>';
  }
  /* inside an opened calm card nothing is folded a second time but the long quote notes */
  function calmWhy(pick) { return pickOk(pick) ? '<h4>Why ' + esc(pick.team) + (pick.basis ? ' · ' + esc(pick.basis) : '') + '</h4>' + factors(pick) : ''; }
  function calmPick(pick, older, none) { return pickOk(pick) ? '' : (pick && pick.team) || none ? '<p class="v3x-c__none">' + esc(pick && pick.team ? NO_FACTOR : none) + '</p>' : ''; }
  function factors(pick) {
    return '<div class="v3x-factors-wrap"><ul class="v3x-factors">' +
      pick.factors.map(function (f) {
        var w = num(+f.weight) ? Math.max(0, Math.min(1, +f.weight)) : 0;
        return '<li><span>' + esc(f.label) + '</span><span class="w" aria-hidden="true"><i style="width:' + (w * 100).toFixed(0) + '%"></i></span><b>' + (f.team ? esc(f.team) : 'Level') + ' · ' + Math.round(100 * w) + '%</b></li>';
      }).join('') + '</ul><small>Percentages are factor weights. A near-even factor has less influence.</small></div>';
  }
  function split(A, B, pa, src, pickTeam) {
    if (!num(pa)) return '';
    var other = pickTeam && nrm(pickTeam) === nrm(B);
    return '<div class="v3x-split" aria-hidden="true"><div class="v3x-split__bar"><i class="' + (other ? 'b' : 'a') + '" style="width:' + (pa * 100).toFixed(1) + '%"></i><i class="' + (other ? 'a' : 'b') + '" style="flex:1"></i></div>' +
      '<div class="v3x-split__lbl"><span><b>' + pct(pa) + '</b>' + esc(A) + '</span><span>' + esc(B) + '<b class="r">' + pct(1 - pa) + '</b></span></div><small>' + esc(src) + '</small></div>';
  }
  /* the server's own sentences, in the page's spelling */
  function us(t) { return String(t == null ? '' : t).replace(/([Ff])avour/g, '$1avor'); }
  function badge(t) { return '<span class="v3x-badge">' + esc(t) + '</span>'; }

  /* "Context and quote details": every field of the classic card (mlCard), in v3 blocks */
  function ctxThunder(m, A, B) {
    var t = m.thunderpick;
    if (!t || !tpLive(t, m)) return '';                       /* a Thunderpick price that is not current is not shown at all */
    var o = function (x) { return x == null ? EN : (+x).toFixed(2); }, age = tpAge(t);
    var link = t.url && !t.started && !mlStarted(m) ? '<p><a class="v3x-link" href="' + esc(t.url) + '" target="_blank" rel="noopener noreferrer">Open match on Thunderpick ↗</a></p>' : '';
    return '<div class="v3x-ctx" data-tpexp="' + Math.round(cs2Exp(m)) + '"><h4>Thunderpick · Primary source · bookmaker odds</h4>' +
      '<p class="big">' + esc(A) + ' ' + pct(t.p_a) + ' · ' + esc(B) + ' ' + pct(t.p_b) + '</p>' +
      '<p>Market-implied probability (margin removed, proportional)</p>' +
      '<p>Decimal odds: ' + esc(A) + ' ' + o(t.odds_a) + ' · ' + esc(B) + ' ' + o(t.odds_b) + '</p>' +
      '<p>Raw implied (incl. margin): ' + esc(A) + ' ' + pct(t.implied_a_raw) + ' · ' + esc(B) + ' ' + pct(t.implied_b_raw) + ' · Bookmaker margin ' + pct(t.margin) + '</p>' +
      '<p class="f">Scope: series winner (' + esc(t.market || 'Match Winner') + ' market)</p>' +
      (t.retrieved_at ? '<p class="f">Retrieved by us ' + utcTime(t.retrieved_at) + ' (' + agoSec(age) + ') ' + EN + ' the feed publishes no quote time</p>' : '') + link + '</div>';
  }
  /* when this card next changes on its own (page clock, ms): a Thunderpick quote reaching its limit, an exchange source passing
     EX_MAX_AGE_S, or the start */
  function cs2Exp(m) {
    var t = m.thunderpick, st = m && m.start ? Date.parse(m.start) : NaN, left = isNaN(st) ? Infinity : st - mlNow();
    if (tpLive(t, m)) left = Math.min(left, ((t.max_age_s || 180) - tpAge(t)) * 1000 + 1000);
    ['polymarket', 'kalshi'].forEach(function (p) { var a = (m.platforms || {})[p] && m.platforms[p].usable ? exAge(p) : null; if (a != null) left = Math.min(left, (EX_MAX_AGE_S - a) * 1000 + 1000); });
    return Date.now() + Math.max(0, Math.min(left, 864e5));
  }
  function ctxSide(m, tu, quote) {
    var sd = m.side;
    if (!sd || !sd.label || (sd.baseline_source === 'thunderpick' && tu === false)) return '';
    var quoteOnly = quote && sd.kind !== 'market', v = sd.hltv_view, c = sd.hltv_counts || {};
    var b = v === 'agrees' ? 'HLTV agrees' + (c.available ? ' (' + c['for'] + ' of ' + c.available + ')' : '')
      : v === 'disagrees' ? 'HLTV disagrees' + (c.available ? ' (' + c.against + ' of ' + c.available + ' favor the other side)' : '')
      : v === 'mixed' ? 'HLTV mixed' : '';
    var rs = (sd.reasons || []).filter(function (r) { return !/not linked|not resolved|no usable|no market price|unavailable|not confirmed|unconfirmed|\bstale\b|not current/i.test(r); }).slice(0, 6);
    return '<div class="v3x-ctx"><h4>' + (m.research_pick ? 'Original baseline and HLTV notes' : 'Baseline and HLTV notes') + '</h4>' +
      '<p class="big">' + esc(quoteOnly ? 'Market quote shown · analysis uses HLTV context only' : sd.label) + (b ? ' ' + badge(b) : '') + '</p>' +
      (rs.length ? '<ul>' + rs.map(function (r) { return '<li>' + esc(us(r)) + '</li>'; }).join('') + '</ul>' : '') +
      (!quoteOnly && sd.basis ? '<p class="f">' + esc(us(sd.basis)) + '</p>' : '') + '</div>';
  }
  function ctxPlatform(p, blk, A, B, names) {
    if (!blk || !blk.available || !blk.usable) return '';           /* only usable quotes are shown */
    var dep = blk.depth || {}, lt = blk.last_trade, n = names && names[p];
    var listed = n && (n.a !== A || n.b !== B) && (n.a !== B || n.b !== A) ? '<p class="f">Listed as ' + esc(n.a) + ' vs ' + esc(n.b) + '</p>' : '';
    var rev = reversed(blk, A, B), pa = blk.prob_a, other = p === 'kalshi' ? blk.prob_b_yes : null;
    if (rev) { if (p === 'kalshi') { pa = blk.prob_b_yes; other = blk.prob_a; } else pa = blk.prob_a == null ? null : 1 - blk.prob_a; }
    var why = pa == null ? 'no bid/ask pair' : blk.price_only ? 'bid/ask midpoint ' + EN + ' a price, not a win probability (best-of-2: a draw is possible)'
      : rev && p !== 'kalshi' ? 'bid/ask midpoint (the complement of the listed outcome)' : p === 'kalshi' ? 'bid/ask midpoint of its own YES contract' : 'bid/ask midpoint';
    return '<div class="v3x-ctx"><h4>' + PLAT[p] + (blk.url ? ' · <a class="v3x-link" href="' + esc(blk.url) + '" target="_blank" rel="noopener noreferrer">market ↗</a>' : '') + '</h4>' + listed +
      '<p class="big">' + esc(A) + ' ' + (pa == null ? EN : pct(pa)) + ' <span class="why">' + why + '</span></p>' +
      (p === 'kalshi' && other != null ? '<p>' + esc(B) + '’s own YES contract ' + pct(other) + ' <span class="f">' + EN + ' a separate contract, never averaged in</span></p>' : '') +
      '<p>' + (blk.team_a_name ? esc(blk.team_a_name) + (p === 'kalshi' ? ' YES contract' : '') + ': ' : '') + 'bid ' + cents(blk.bid) + ' · ask ' + cents(blk.ask) + ' · spread ' + cents(blk.spread) + '</p>' +
      '<p>Depth at best ' + qty(blk.bid_size) + ' / ' + qty(blk.ask_size) + (dep.bid_5c != null ? ' · within 5¢ ' + qty(dep.bid_5c) + ' / ' + qty(dep.ask_5c) : '') + '</p>' +
      '<p class="f">Quote read ' + esc(ago(blk.received_ts) || EN) + (lt && lt.price != null ? ' · last trade ' + cents(lt.price) + ' (not a quote)' : '') + '</p></div>';
  }
  function context(m, A, B) {
    var P = m.platforms || {}, tu = tpLive(m.thunderpick, m), pu = P.polymarket && P.polymarket.usable, ku = P.kalshi && P.kalshi.usable, gap = m.disagreement_gap;
    var names = (m.teams || {}).names_by_platform, plats = ctxPlatform('polymarket', P.polymarket, A, B, names) + ctxPlatform('kalshi', P.kalshi, A, B, names);
    var blocks = ctxThunder(m, A, B);
    if (m.thunderpick_only) return tu ? blocks : '';
    if (!pu && !ku) return tu ? blocks + ctxSide(m, tu, false) + plats : '';
    var b = m.baseline || {};
    var src = b.prob_a != null ? {pa: b.prob_a, from: PLAT[b.platform] || b.platform, base: true}
      : ['polymarket', 'kalshi'].map(function (p) { return {pa: priceA(m, p, A, B), from: PLAT[p]}; }).filter(function (x) { return x.pa != null; })[0] || null;
    var status = !m.match_id ? '' : m.tie_possible ? badge('Best-of-2 ' + EN + ' a draw is possible')
      : m.disagreement && gap != null ? badge('Exchanges disagree by ' + (gap * 100).toFixed(1) + ' pts')
      : pu && ku ? badge('Exchanges: both') : badge('Exchanges: ' + (pu ? 'Polymarket' : 'Kalshi') + ' only');
    var tA = tu ? +m.thunderpick.p_a : null, notProb = src && !src.base ? ' ' + EN + ' a price, not a win probability' : '';
    if (src && tu) {
      blocks += '<div class="v3x-ctx"><h4>Exchange comparison ' + EN + ' ' + esc(src.from) + ' midpoint</h4><p class="big">' + esc(A) + ' ' + pct(src.pa) + ' · ' + esc(B) + ' ' + pct(1 - src.pa) + '</p>' +
        '<p>' + (tA != null && !isNaN(tA) ? esc(A) + ' ' + (src.pa - tA >= 0 ? '+' : MINUS) + (Math.abs(src.pa - tA) * 100).toFixed(1) + ' pts vs Thunderpick · ' : '') + 'the middle of its bid and ask' + notProb + '</p>' + (status ? '<p>' + status + '</p>' : '') + '</div>';
    } else if (src) {
      blocks += '<div class="v3x-ctx"><h4>' + esc(src.from) + ' price</h4><p class="big">' + esc(A) + ' ' + pct(src.pa) + ' · ' + esc(B) + ' ' + pct(1 - src.pa) + '</p>' +
        '<p>' + esc(src.from) + ' price, the middle of its bid and ask' + notProb + '</p>' + (status ? '<p>' + status + '</p>' : '') + '</div>';
    } else {
      blocks += '<div class="v3x-ctx"><h4>Price</h4><p class="big">No price to show</p>' + (status ? '<p>' + status + '</p>' : '') + '</div>';
    }
    blocks += ctxSide(m, tu, !!src);
    var quality = ['polymarket', 'kalshi'].filter(function (p) { return P[p] && P[p].usable; }).map(function (p) { return badge(PLAT[p]); });
    if (m.tie_possible) quality.push(badge('Best-of-2 ' + EN + ' a draw is possible: prices, not win probabilities'));
    var agree = pu && ku && gap != null ? (m.disagreement ? badge('Exchanges disagree by ' + (gap * 100).toFixed(1) + ' pts') : badge('Exchanges agree within 5 pts (' + (gap * 100).toFixed(1) + ')')) : '';
    if (quality.length || agree) blocks += '<div class="v3x-ctx"><h4>Quote details</h4>' + (quality.length ? '<p>Prices ' + quality.join(' ') + '</p>' : '') + (agree ? '<p>Agreement ' + agree + '</p>' : '') + '</div>';
    return blocks + plats;
  }
  /* ---- calmedge (ui_v3.py LAUNCH): the same facts as the cards above, as the board's own flat card. What decides stands on the card:
     when, who (with the crest the app already has), the best price of each side, the Grader pick, which book and how old. Everything
     else - every book's price, the favorite, the factors, the notes - is one tap below, in the same words and with the same marks. */
  var CALM = (' ' + (root.dataset.launch || '') + ' ').indexOf(' calmedge ') >= 0;
  var CODES = {nba: 'Atlanta Hawks:ATL|Boston Celtics:BOS|Brooklyn Nets:BKN|Charlotte Hornets:CHA|Chicago Bulls:CHI|Cleveland Cavaliers:CLE|Dallas Mavericks:DAL|Denver Nuggets:DEN|Detroit Pistons:DET|Golden State Warriors:GSW|Houston Rockets:HOU|Indiana Pacers:IND|LA Clippers:LAC|Los Angeles Lakers:LAL|Memphis Grizzlies:MEM|Miami Heat:MIA|Milwaukee Bucks:MIL|Minnesota Timberwolves:MIN|New Orleans Pelicans:NOP|New York Knicks:NYK|Oklahoma City Thunder:OKC|Orlando Magic:ORL|Philadelphia 76ers:PHI|Phoenix Suns:PHX|Portland Trail Blazers:POR|Sacramento Kings:SAC|San Antonio Spurs:SAS|Toronto Raptors:TOR|Utah Jazz:UTA|Washington Wizards:WAS',
    nfl: 'Arizona Cardinals:ARI|Atlanta Falcons:ATL|Baltimore Ravens:BAL|Buffalo Bills:BUF|Carolina Panthers:CAR|Chicago Bears:CHI|Cincinnati Bengals:CIN|Cleveland Browns:CLE|Dallas Cowboys:DAL|Denver Broncos:DEN|Detroit Lions:DET|Green Bay Packers:GB|Houston Texans:HOU|Indianapolis Colts:IND|Jacksonville Jaguars:JAX|Kansas City Chiefs:KC|Las Vegas Raiders:LV|Los Angeles Chargers:LAC|Los Angeles Rams:LAR|Miami Dolphins:MIA|Minnesota Vikings:MIN|New England Patriots:NE|New Orleans Saints:NO|New York Giants:NYG|New York Jets:NYJ|Philadelphia Eagles:PHI|Pittsburgh Steelers:PIT|San Francisco 49ers:SF|Seattle Seahawks:SEA|Tampa Bay Buccaneers:TB|Tennessee Titans:TEN|Washington Commanders:WAS'};
  var RAW = {GSW: 'GS', NOP: 'NO', NYK: 'NY', SAS: 'SA', UTA: 'UTAH', WAS: 'WSH'};       /* the feed's own code, when the picture list has that one */
  function codeOf(sport, team) {
    var all = CODES[sport], i = all ? ('|' + all).indexOf('|' + team + ':') : -1;
    return i < 0 ? '' : ('|' + all).slice(i + team.length + 2).split('|')[0];
  }
  /* the pictures come from the list the app already reads: faces.js fills every [data-rx-club] slot it has a crest for, the letters below
     stay where it has none. One that has come is kept, so the minute's repaint does not blink. */
  var CRESTS = {nba: 1, nfl: 1, soccer: 1, cs2: 1}, LOGOS = {};
  function slot(sport, club) {
    var src = LOGOS[sport + '|' + club] || '';
    return '<u data-rx-sport="' + esc(sport) + '" data-rx-club="' + esc(club) + '"' + (src ? ' class="has-picture" data-last="' + esc(src) + '"><img src="' + esc(src) + '" alt="" width="28" height="28" onerror="this.remove()">' : '>') + '</u>';
  }
  function keepLogos(list) {
    list.querySelectorAll('.v3x-crest .has-picture').forEach(function (u) { if (u.firstChild) LOGOS[u.getAttribute('data-rx-sport') + '|' + u.getAttribute('data-rx-club')] = u.getAttribute('data-last') || ''; });
  }
  function crest(sport, team) {
    if (team === 'Draw') return '<i class="v3x-crest is-draw" aria-hidden="true"></i>';       /* the space alone, so the names stay in one column */
    var code = codeOf(sport, team);
    var all = String(team || '').trim().split(/\s+/), own = all.filter(function (x) { return !/^(the|team|esports|gaming)$/i.test(x); }), w = own.length ? own : all;
    var short = code || (w.length > 1 ? w[0].charAt(0) + w[w.length - 1].charAt(0) : (w[0] || '').slice(0, 2)).toUpperCase();
    return '<i class="v3x-crest' + (short.length > 2 ? ' is-3' : '') + '" aria-hidden="true">' + esc(short) + (CRESTS[sport] ? (RAW[code] ? slot(sport, RAW[code]) : '') + slot(sport, code || team) : '') + '</i>';
  }
  /* o: key, exp, older, sport, title, when (html), sub, teams, rows (table()'s rows, each with `at` = how long ago, `sec` = the same in
     seconds, `usd` = American odds), best, pick, none, more (html). The head names the book when both prices are its own; else each side
     names its own, and the age is the older one's: a card never looks newer than a price on it. */
  var CHANCES = CALM ? ' · market chances' : '';          /* where prices are percentages: whose they are */
  function calmCard(o) {
    var lead = o.teams.map(function (t, j) {
      var b = (o.best && o.best[j]) || [], i = b.length ? b.reduce(function (x, y) { return o.rows[y].sec < o.rows[x].sec ? y : x; }) : -1;
      if (i < 0) o.rows.some(function (r, k) { if (r.values[j] == null) return false; i = k; return true; });
      return i < 0 ? null : {i: i, sec: o.rows[i].sec || 0, v: o.rows[i].values[j], by: o.rows[i].source, how: o.rows[i].type === 'Margin removed' ? ', margin removed' : o.rows[i].type === 'Exchange midpoint' ? ' midpoint' : '', at: o.rows[i].at, best: b.length > 0};
    });
    var shown = lead.filter(Boolean), one = shown[0] || {by: '', how: '', at: ''}, many = o.rows.length > 1;
    var split = shown.some(function (x) { return x.best; }), apart = split || shown.some(function (x) { return x.i !== one.i; });
    var at = shown.reduce(function (a, x) { return x.sec > a.sec ? x : a; }, one).at, usd = o.rows.filter(function (r) { return r.usd; }).length;
    var src = (o.older ? 'Older quote · ' : '') + (split ? 'Best of ' + usd + ' books' : apart ? shown.filter(function (x, k) { return shown.findIndex(function (y) { return y.i === x.i; }) === k; }).length + ' books' : one.by + one.how) + (at ? ' · ' + at : '');
    var event = o.sub && !many && !o.pick && !o.none ? o.sub : '';        /* prices only: the competition names what the tap opens */
    var pick = pickOk(o.pick) ? '<span class="v3x-c__pick">' + (o.older ? 'Pick at that quote' : 'Grader pick') + ' <b>' + esc(o.pick.team) + '</b></span>'
      : o.none || o.pick ? '<span class="v3x-c__pick">No Grader pick</span>' : '<span class="v3x-c__pick">' + (many ? 'All ' + o.rows.length + ' prices' : esc(event) || 'Price details') + '</span>';
    return '<article class="v3x-ml v3x-c' + (o.older ? ' is-older' : '') + '" tabindex="-1" data-ml-game="' + esc(o.key) + '" data-exp="' + o.exp + '">' +
      '<h3 class="sc-sr v3x-ml__fix">' + esc(o.title) + '</h3><p class="v3x-c__top"><span>' + o.when + '</span><span>' + esc(src) + '</span></p>' + (o.sub && !event ? '<p class="v3x-c__top v3x-c__sub">' + esc(o.sub) + '</p>' : '') +
      '<ul class="v3x-c__sides">' + o.teams.map(function (t, j) {
        var x = lead[j];
        return '<li>' + crest(o.sport, t) + '<b' + (apart && String(t).length > 18 ? ' class="is-long"' : '') + '>' + esc(t) + '</b>' + (x && apart ? '<small>' + esc(x.by) + '</small>' : '') +
          (x ? '<strong>' + esc(x.v) + '</strong>' : '<strong class="is-none" aria-label="Price unavailable">' + DASH + '</strong>') + '</li>';
      }).join('') + '</ul>' + (o.more ? '<details class="v3x-det v3x-c__more" data-k="more"><summary>' + pick + '<span class="sc-sr">Prices and reasons</span></summary><div>' + o.more + '</div></details>' : '') + '</article>';
  }
  function cs2Card(m) {
    var A = (m.teams || {}).a || 'Team A', B = (m.teams || {}).b || 'Team B', t = m.thunderpick, tu = tpLive(t, m);
    var ctx = context(m, A, B);
    if (!ctx) return '';                                              /* no usable price: not listed (owner 2026-10-16) */
    var rows = [], first = null, probs = [];
    if (tu) {
      rows.push({source: 'Thunderpick', type: 'Margin removed', at: agoSec(tpAge(t)), age: 'checked ' + agoSec(tpAge(t)) + clock(t.retrieved_at), values: [pct(t.p_a), pct(t.p_b)]});
      first = [+t.p_a, 'Thunderpick, margin removed']; probs.push({kind: 'midpoint', prices: [+t.p_a, +t.p_b]});
    }
    ['polymarket', 'kalshi'].forEach(function (p) {
      var pa = priceA(m, p, A, B), k = (m.platforms || {})[p] || {};
      if (pa == null) return;
      rows.push({source: PLAT[p], type: 'Exchange midpoint', at: k.received_ts ? ago(k.received_ts) : '', age: k.received_ts ? 'checked ' + ago(k.received_ts) + clock(k.received_ts) : '', values: [pct(pa), pct(1 - pa)]});
      probs.push({kind: 'midpoint', prices: [pa, 1 - pa]});
      if (!first) first = [pa, PLAT[p] + ' midpoint'];
    });
    var pick = !tu && m.pick_without_book ? m.pick_without_book : m.research_pick;
    var key = JSON.stringify(['cs2', m.match_id || [A, B, m.start, m.event]]);
    if (CALM) return calmCard({key: key, exp: Math.round(cs2Exp(m)), sport: 'cs2', title: A + ' vs ' + B, when: esc(m.start ? when(m.start) : 'Start not listed'),
      sub: [m.event, m.bo ? 'BO' + m.bo : ''].filter(Boolean).join(' · '), teams: [A, B], rows: rows, pick: pick, none: NO_TEAMS,
      more: calmPick(pick, false, NO_TEAMS) + vsLine(marketFav([A, B], probs), pick) + table([A, B], rows) + calmWhy(pick) +
        '<details class="v3x-det" data-k="ctx"><summary>Context and quote details</summary><div class="v3x-ctx-grid">' + ctx + '</div></details>'});
    return '<article class="v3x-ml" tabindex="-1" data-ml-game="' + esc(key) + '" data-exp="' + Math.round(cs2Exp(m)) + '"><div class="v3x-ml__top"><div class="v3x-ml__id"><h3 class="v3x-ml__fix">' + esc(A) + ' vs ' + esc(B) + '</h3>' +
      '<div class="v3x-ml__meta">' + esc(m.start ? when(m.start) : 'Start not listed') + (m.event ? ' · ' + esc(m.event) : '') + (m.bo ? ' · BO' + esc(m.bo) : '') + ' · Series winner</div></div>' +
      pickHead(pick, false, NO_TEAMS) + (first ? split(A, B, first[0], first[1], pickOk(pick) ? pick.team : null) : '') + vsLine(marketFav([A, B], probs), pick) + '</div>' + table([A, B], rows) + pickWhy(pick) +
      '<details class="v3x-det" data-k="ctx"><summary>Context and quote details</summary><div class="v3x-ctx-grid">' + ctx + '</div></details></article>';
  }
  function division(name, small, body, sub) {
    return '<section class="v3x-division" aria-label="' + name + '"><div class="v3x-division__h"><h2>' + name + '<small>' + small + '</small></h2></div>' +
      (sub || '') + body + '</section>';
  }
  function emptyP(t) { return '<p class="v3x-empty">' + esc(t) + '</p>'; }
  /* audit-ev-1210: the hub's one freshness language (prices too old / no qualifying edge right now / no games) for an empty division;
     a page without the hub's helper keeps the plain sentence */
  function freshP(kind, o) {
    var F = window.GraderFresh;
    return F && F.state ? '<p class="v3x-empty" role="status">' + F.state(kind, o) + '</p>' : emptyP(o.detail || '');
  }
  function newestSeen(list, pick) {
    var best = NaN;
    list.forEach(function (x) { var v = pick(x), t = typeof v === 'number' ? v : Date.parse(v); if (Number.isFinite(t) && !(t <= best)) best = t; });
    return best;
  }
  var OUTAGE = 'Prices could not be refreshed: the price source is not answering. The page tries again every minute.';
  function keptNote(name, readAt, now) {
    return '<p class="v3x-kept" role="note">' + esc(name) + ' could not refresh ' + EN + ' showing the prices read ' + esc(ago(readAt, now) || 'earlier') + '.</p>';
  }
  /* edgetrue-1224: a feed that did not load is never told as "no prices". One sentence: which sports, why (no answer in time, or the
     server refused), and a button that is the page's own Refresh, with its guards. Asked again on its own only by the minute timer. */
  function listed(a) { return a.length < 2 ? a.join('') : a.slice(0, -1).join(', ') + ' and ' + a[a.length - 1]; }
  var WHY = {timeout: 'The answer took too long.', error: 'The price service answered with an error.', outage: 'The price service did not answer.'};
  function kindOf(k) { var f = FEEDS[k]; return k === 'cs2' ? ML.err : f && f.error; }
  function failNote(keys, whole) {
    if (!keys.length) return '';
    var kind = kindOf(keys[0]), busy = ST.loading, why = keys.every(function (k) { return kindOf(k) === kind; }) && WHY[kind] || 'The prices could not be read.';
    return '<div class="v3x-fail" role="' + (whole ? 'alert' : 'note') + '"><p><b>' + (whole ? '' : esc(listed(keys.map(function (k) { return NAMES[k]; }))) + ': ') +
      (whole ? 'Prices did not load' : 'prices did not load') + '</b>' + (whole || kind === 'timeout' && why === WHY.timeout ? '<span>' + why + '</span>' : '') + '</p>' +
      '<button type="button" class="sc-btn" data-k="retry" data-v3x="ml-retry"' + (busy ? ' aria-busy="true"' : '') + '>' + (busy ? 'Trying…' : 'Try again') + '</button></div>';
  }
  /* a failed refresh whose kept prices have all passed their limit: nothing is shown as a price */
  function expiredOutage(readAt, now) {
    var a = ago(readAt, now);
    return 'Prices could not be refreshed, and the last prices' + (a ? ' (read ' + a + ')' : '') + ' have expired. The page tries again every minute.';
  }
  var SOCCER_NOTE = 'Match result over 90 minutes plus stoppage time: home win, draw or away win. Extra time and penalties are not included.';
  var TENNIS_NOTE = 'Match winner. Each book settles a retirement or walkover by its own rules.';
  var PRICES_ONLY = ' Prices only: Grader winner picks cover CS2, LoL, NBA and NFL.';
  var SCOPE = {lol: 'Series winner', nba: 'Full game', nfl: 'Full game', soccer: 'Match result (90 min + stoppage)', tennis: 'Match winner (book retirement rules)'};
  /* -> {html, n (current games shown, before "Show more"), all (current games, no search)} */
  function leagueSection(league, term, inventoryOnly) {
    var doc = FEEDS[league], exchange = league === 'lol', expansion = league === 'soccer' || league === 'tennis';
    var limit = LIMIT_S[league] * 1000, now = feedNow(doc);
    var age = function (t) { return now - Date.parse(t); };
    var fresh = function (t, most) { var a = age(t); return a >= -60000 && a <= (most || limit); };
    var keeps = NEAR.leagues.indexOf(league) >= 0;
    var most = function (g) { return keeps && Date.parse(g.start) - now <= NEAR.start ? NEAR.limit : limit; };
    var upcoming = ((doc && doc.games) || []).filter(function (g) {
      return g && Date.parse(g.start) > now && Array.isArray(g.teams) && g.teams.length === (league === 'soccer' ? 3 : 2) &&
        Array.isArray(g.quotes) && !g.started && !g.suspended && !g.closed;
    }).map(function (g) {
      var quotes = g.quotes.filter(function (q) {
        return q && !q.closed && !q.suspended && !q.stale && Array.isArray(q.prices) &&
          q.prices.length === g.teams.length && q.prices.some(num);
      });
      return quotes.length === g.quotes.length ? g : Object.assign({}, g, {quotes: quotes});
    }).filter(function (g) { return g.quotes.length; });
    var qSeen = function (g, q) { return q.seen_at || g.seen_at; };
    /* current = the feed and at least one of the game's quotes within the limit; only those quotes are listed */
    var current = function (g) { return fresh(doc.observed_at) && (g.quotes || []).some(function (q) { return fresh(qSeen(g, q), most(g)); }); };
    var older = function (g) { var a = age(g.seen_at); return keeps && a >= 0 && a <= 86400000; };
    var games = upcoming.filter(function (g) { return current(g) || older(g); });
    if (inventoryOnly) return games.length > 0;
    var hay = function (g) { return [g.label, g.competition].concat(g.teams || [], (g.quotes || []).map(function (x) { return x.source; })); };
    var shown = games.filter(function (g) { return !term || hay(g).some(function (s) { return s && fold(s).indexOf(term) >= 0; }); });
    var shownCur = shown.filter(current).length;
    var empty = !doc ? 'Loading prices…' : doc.error && !doc.games ? OUTAGE : doc.error && !games.length ? expiredOutage(doc.observed_at, now)
      : doc.pending ? 'Waiting for the first prices.' : term && games.length ? 'No matching games.'
      : upcoming.length && !games.length ? 'The last prices have expired. Waiting for fresh quotes.' : 'No current pre-game prices.';
    /* the two quiet states speak the shared freshness words: every upcoming game's prices are past the limit (with the newest
       quote's read time), or no upcoming game at all */
    var emptyHtml = !doc || doc.error || doc.pending || term ? emptyP(empty)
      : upcoming.length && !games.length ? freshP('stale', {at: newestSeen(upcoming, function (g) { return g.seen_at; }), source: NAMES[league] + ' prices',
        detail: 'The last prices for ' + upcoming.length + ' upcoming ' + (upcoming.length === 1 ? 'game have' : 'games have') + ' expired.'})
      : freshP('no_games', {detail: 'No current pre-game prices. No upcoming ' + NAMES[league] + ' game is listed with prices.'});
    var cap = ST.sport === 'all' && !ST.more[league] ? 3 : Infinity;
    var cards = shown.slice(0, cap).map(function (g) {
      var c = current(g), teams = g.teams || [], exp = c ? limit - age(doc.observed_at) + 1 : 86400000 - age(g.seen_at) + 1;
      var qs = (g.quotes || []).filter(function (q) { return !c || fresh(qSeen(g, q), most(g)); });
      var rows = qs.map(function (q) {
        if (c) exp = Math.min(exp, most(g) - age(qSeen(g, q)) + 1);
        return {at: ago(qSeen(g, q), now), sec: age(qSeen(g, q)) / 1000, usd: q.kind === 'american', source: q.source, type: q.description || (q.kind === 'midpoint' ? 'Exchange midpoint' : 'American odds via ESPN'),
          age: (c ? 'Read ' : 'Older quote · read ') + ago(qSeen(g, q), now) + clock(qSeen(g, q)),
          values: (q.prices || []).map(function (v) { return !num(v) ? null : q.kind === 'midpoint' ? (100 * v).toFixed(1) + '%' : (v > 0 ? '+' : '') + v; })};
      });
      /* best price and the market favorite only from current quotes: an older quote is history, never a price to compare */
      var best = c ? bestCols(qs, teams.length) : [], fav = c ? marketFav(teams, qs) : null;
      exp = Math.min(exp, Date.parse(g.start) - now);
      var key = JSON.stringify([league, g.id || [teams, g.start]]);
      if (CALM) return calmCard({key: key, exp: Math.round(Date.now() + Math.max(0, Math.min(exp, 864e5))), older: !c, sport: league,
        title: g.label || teams.join(exchange ? ' vs ' : ' at '), when: '<time datetime="' + esc(g.start) + '">' + esc(when(g.start)) + '</time>', sub: g.competition || '',
        teams: teams, rows: rows, best: best, pick: g.pick, none: expansion ? null : NO_TEAMS,
        more: calmPick(g.pick, !c, expansion ? null : NO_TEAMS) + vsLine(fav, c ? g.pick : null) + table(teams, rows, roles(g, teams), best) + calmWhy(g.pick)});
      return '<article class="v3x-ml' + (c ? '' : ' is-older') + '" tabindex="-1" data-ml-game="' + esc(key) + '" data-exp="' + Math.round(Date.now() + Math.max(0, Math.min(exp, 864e5))) + '"><div class="v3x-ml__top"><div class="v3x-ml__id"><h3 class="v3x-ml__fix">' +
        (g.label ? esc(g.label) : teams.map(esc).join(exchange ? ' vs ' : ' at ')) + '</h3><div class="v3x-ml__meta"><time datetime="' + esc(g.start) + '">' + esc(when(g.start)) + '</time>' +
        (g.competition ? ' · ' + esc(g.competition) : '') + '</div></div>' +
        pickHead(g.pick, !c, expansion ? null : NO_TEAMS) + vsLine(fav, c ? g.pick : null) + '</div>' + table(teams, rows, roles(g, teams), best) + pickWhy(g.pick) + '</article>';
    }).join('');
    var more = shown.length > cap ? '<button type="button" class="sc-btn v3x-more" data-v3x-more="' + league + '">Show ' + (shown.length - cap) + ' more ' + (shown.length - cap === 1 ? 'game' : 'games') + '</button>' : '';
    var kept = doc && doc.error && doc.games && cards ? keptNote(NAMES[league], doc.observed_at, now) : '';
    /* header and count line count every listed game; the header adds how many of them stand at an older price */
    var nOld = shown.length - shownCur;
    var small = SCOPE[league] + (shown.length ? ' · ' + shown.length : '') + (nOld ? ' · ' + nOld + ' older' : '') + (exchange && shown.length ? CHANCES : '');
    var sub = expansion && cards ? '<p class="v3x-sub">' + (league === 'soccer' ? SOCCER_NOTE : TENNIS_NOTE) + PRICES_ONLY + '</p>' : '';
    return {n: shown.length, all: games.length, older: nOld, html: division(NAMES[league], small, kept + (cards ? cards + more : emptyHtml), sub)};
  }
  function cs2Section(term) {
    var d = ML.data;
    if (!d) return {n: 0, all: 0, html: division('CS2', 'Series winner', emptyP(ML.err ? OUTAGE : 'Loading series prices…'))};
    var matches = (d.matches || []).filter(Boolean).map(liveM);
    var found = matches.filter(function (m) { var t = m.teams || {}; return !term || [t.a, t.b, m.event].some(function (x) { return fold(x).indexOf(term) >= 0; }); });
    var byStart = function (a, b) {
      var ta = Number.isFinite(Date.parse(a.start)) ? Date.parse(a.start) : Infinity, tb = Number.isFinite(Date.parse(b.start)) ? Date.parse(b.start) : Infinity;
      return ta - tb;
    };
    var up0 = found.filter(function (m) { return !mlStarted(m); });
    var cards = up0.filter(mlUsable).sort(byStart).map(cs2Card).filter(Boolean), cap = ST.sport === 'all' && !ST.more.cs2 ? 6 : Infinity;
    var all = term ? matches.filter(function (m) { return !mlStarted(m) && mlUsable(m); }).map(cs2Card).filter(Boolean).length : cards.length;
    var more = cards.length > cap ? '<button type="button" class="sc-btn v3x-more" data-v3x-more="cs2">Show ' + (cards.length - cap) + ' more ' + (cards.length - cap === 1 ? 'match' : 'matches') + '</button>' : '';
    var empty = up0.length || !matches.length ? 'No CS2 series-winner prices right now.'
      : term && !found.length ? 'No match for “' + term + '” among the ' + matches.length + ' listed.'
      : term ? 'No upcoming match for “' + term + '” ' + EN + ' only started ones.' : 'No upcoming matches right now ' + EN + ' every listed match has started.';
    var kept = ML.err && cards.length ? keptNote('CS2', d.at, mlNow()) : '';
    if (ML.err && !cards.length) empty = expiredOutage(d.at, mlNow());
    /* shared freshness words: upcoming matches whose Thunderpick prices are past their own limit (tpLive, unchanged), with when the
       newest of those was read - or no upcoming match at all */
    var aged = up0.filter(function (m) { var t = m.thunderpick; return t && (t.eligible != null ? t.eligible : t.usable) && !tpLive(t, m) && tpAge(t) != null; });
    var seen = aged.length ? mlNow() - 1000 * Math.min.apply(null, aged.map(function (m) { return tpAge(m.thunderpick); })) : NaN;
    var emptyHtml = ML.err || term || (up0.length && !aged.length) ? emptyP(empty)
      : up0.length ? freshP('stale', {at: seen, source: 'Thunderpick', detail: empty})
      : freshP('no_games', {detail: empty});
    return {n: cards.length, all: all, html: division('CS2', 'Series winner' + (cards.length ? ' · ' + cards.length + CHANCES : ''), kept +
      (cards.length ? cards.slice(0, cap).join('') + more : emptyHtml) +
      '<details class="v3x-det v3x-which" data-k="which"><summary>Which price is shown</summary><div><p><b>Thunderpick first.</b> Bookmaker odds with the margin removed, shown while they are current (retrieved within the last 75 minutes, before the match starts).</p>' +
      '<p><b>Exchanges.</b> Polymarket and Kalshi: each platform’s bid/ask midpoint for the first team, shown to 0.1%, when the quote is open, current and tight. A last trade is never used as a price.</p>' +
      '<p>Expand the Grader pick to see which factors favor each team. The pick carries no stake or recommendation to wager.</p></div></details>')};
  }
  /* The directory already matched the winner market to a board id. A cached board can supply
     kickoff and veto a changed event. Never infer the start from expiry or join on a team name. */
  function refEvent(sport, id) {
    if (!refIndex) {
      refIndex = new Map();
      var records = V.boardRecs ? V.boardRecs() : {};
      Object.keys(records).forEach(function (key) {
        var r = records[key], e = r.event;
        if (!e || REFERENCES.indexOf(r.sport) < 0) return;
        var k = r.sport + '|' + e.id, prev = refIndex.get(k);
        if (e.status !== 'scheduled' || !Array.isArray(e.teams) || e.teams.length !== 2 ||
            (prev && (prev.start_utc !== e.start_utc || !e.teams.every(function (t) { return prev.teams.includes(t); })))) {
          refIndex.set(k, false);
        } else if (!refIndex.has(k)) refIndex.set(k, e);
      });
    }
    return refIndex.get(sport + '|' + id);
  }
  function references(sport) {
    var doc = refs[sport] && refs[sport].doc, m = window.ScoutMetrics;
    if (!doc || !m || !m.price || AUTH) return [];
    var now = feedNow(doc), out = [], seen = new Set();
    Object.keys(doc.events).forEach(function (id) {
      var q = doc.events[id];
      if (!id || id.length > 256 || id.includes(':combo:') ||
          !((id.startsWith(sport + ':') && id.length > sport.length + 1) || (sport === 'dota' && /^(pp|ud)-.+/.test(id))) ||
          !q || q.source !== 'Polymarket' || q.kind !== 'chance' || q.draw != null ||
          q.suspended || q.started || q.stale || q.closed || q.in_play || q.active === false ||
          !Array.isArray(q.prices) || !Array.isArray(q.teams) ||
          !q.teams.every(function (t) { return typeof t === 'string' && t.length <= 120; }) ||
          typeof q.seen_at !== 'string' || typeof q.expires_at !== 'string' ||
          !(Date.parse(q.seen_at) <= doc._served)) return;
      var p = m.price(q, now);
      if (!p || Date.parse(p.at) > now || Math.abs(p.quotes[0] + p.quotes[1] - 1) > 0.00011) return;
      var e = refEvent(sport, id), start = e ? e.start_utc : q.start;
      if (e === false || (e && !p.teams.every(function (t) { return e.teams.includes(t); })) ||
          ((e || q.start != null) && !(typeof start === 'string' && Date.parse(start) > now)) ||
          (e && q.start != null && Date.parse(q.start) !== Date.parse(start))) {
        delete doc.events[id];  /* a rejected event cannot reappear from this private copy after a board is cleared */
        return;
      }
      var until = Math.min(Date.parse(p.until), Date.parse(p.at) + REF_MAX_MS, start ? Date.parse(start) : Infinity);
      if (!(until > now)) return;
      /* Two prop apps can carry the same quoted sides in different order. Count an identical display once. */
      var sides = p.teams.map(function (t, i) { return [t, p.quotes[i]]; });
      var unique = JSON.stringify([start, sides.slice().sort()]);
      if (seen.has(unique)) return;
      seen.add(unique);
      out.push({id: id, sides: sides, at: p.at, now: now, start: start, until: until});
    });
    return out.sort(function (a, b) { return (Date.parse(a.start) || Infinity) - (Date.parse(b.start) || Infinity); });
  }
  function referenceSection(sport, rows, term) {
    var scope = ['dota', 'valorant', 'cod'].includes(sport) ? 'Series winner' : 'Game winner';
    var shown = rows.filter(function (g) {
      return !term || [NAMES[sport], 'Polymarket', g.sides[0][0], g.sides[1][0]].some(function (t) { return fold(t).includes(term); });
    });
    var cap = ST.sport === 'all' && !ST.more[sport] ? 3 : Infinity;
    var cards = shown.slice(0, cap).map(function (g) {
      if (CALM) return calmCard({key: JSON.stringify([sport, g.id]), exp: Math.round(Date.now() + Math.max(0, Math.min(g.until - g.now, 864e5))), sport: sport,
        title: g.sides[0][0] + ' vs ' + g.sides[1][0], when: g.start ? '<time datetime="' + esc(g.start) + '">' + esc(when(g.start)) + '</time>' : 'Polymarket',
        teams: g.sides.map(function (s) { return s[0]; }), rows: [{source: 'Polymarket', at: ago(g.at, g.now), values: g.sides.map(function (s) { return pct(s[1]); })}]});
      var teams = g.sides.map(function (side) {
        return '<span><bdi>' + esc(side[0]) + '</bdi><strong>' + pct(side[1]) + '</strong></span>';
      }).join('');
      return '<article class="v3x-ml v3x-reference" tabindex="-1" data-ml-game="' + esc(JSON.stringify([sport, g.id])) + '">' +
        '<div class="v3x-ref-info"><b>Polymarket</b>' +
        (g.start ? '<time datetime="' + esc(g.start) + '"><span class="sc-sr">Starts </span>' + esc(when(g.start)) + '</time>' : '') +
        '<span>Read ' + esc(ago(g.at, g.now) + clock(g.at)) + '</span></div>' +
        '<h3 class="v3x-ref-sides">' + teams + '</h3><div class="v3x-split__bar" aria-hidden="true">' +
        '<i class="a" style="width:' + pct(g.sides[0][1]) + '"></i><i class="b" style="flex:1"></i></div></article>';
    }).join('');
    var more = shown.length > cap ? '<button type="button" class="sc-btn v3x-more" data-v3x-more="' + sport + '">Show ' +
      (shown.length - cap) + ' more ' + (shown.length - cap === 1 ? 'game' : 'games') + '</button>' : '';
    var note = '<p class="v3x-sub">Exchange midpoints for reference only. Available trade prices can differ.</p>';
    var html = cards ? division(NAMES[sport], scope + ' · ' + shown.length + CHANCES, '<div class="v3x-ref-grid">' + cards + '</div>' + more, note)
      : ST.sport === sport ? emptyP('No matching games.') : '';
    return {n: shown.length, all: rows.length, html: html};
  }
  function paintReferences(active) {
    var visible = {}, next = Infinity, pick = sec.querySelector('.v3x-choose');
    clearTimeout(refExpiry);
    REFERENCES.forEach(function (sport) {
      var rows = references(sport);
      if (rows.length) visible[sport] = rows;
      rows.forEach(function (g) { next = Math.min(next, g.until - g.now); });
    });
    if (next < Infinity) refExpiry = setTimeout(paintML, next + 1);
    var available = ML_SPORTS.filter(function (s) { return REFERENCES.includes(s) ? visible[s] : active[s]; });
    if (ST.sport !== 'all' && !available.includes(ST.sport)) {
      refNote = NAMES[ST.sport] + ' prices are no longer current. Showing all sports.';
      ST.sport = 'all';
      sec.querySelector('.v3x-pills').scrollLeft = 0;
    }
    var checks = REFERENCES.filter(function (s) { return !visible[s] && refs[s] && refs[s].enabled; });
    pick.hidden = !!AUTH || (!checks.length && !Object.keys(visible).length);
    if (!pick.hidden) {
      var opt = function (s) { return '<option value="' + s + '">' + NAMES[s] + '</option>'; };
      var group = function (label, sports) {
        var html = sports.filter(function (k) { return available.includes(k); }).map(opt).join('');
        return html ? '<optgroup label="' + label + '">' + html + '</optgroup>' : '';
      };
      var options = '<option value="" disabled selected>Leagues</option><option value="all">All</option>' +
        group('Sports', FIELD) + group('Esports', ESPORTS) +
        (checks.length ? '<optgroup label="Check prices">' + checks.map(opt).join('') + '</optgroup>' : '');
      if (pick._choices !== options) { pick.innerHTML = options; pick._choices = options; }
      pick.value = '';
    }
    return visible;
  }
  /* the count line: what the sections below list - the selected sport, the search, current prices only */
  function countLine(term, counts) {
    var keys = Object.keys(counts);
    if (!keys.length) return '';
    var n = 0, all = 0;
    keys.forEach(function (k) { n += counts[k].n; all += counts[k].all; });
    var st = (ST.sport === 'all' || ST.sport === 'cs2') && ML.data && !ML.err ? statusLine(ML.data) : '';
    var srch = term ? 'search: ' + n + ' of ' + all + ' upcoming · ' : '';
    if (ST.sport !== 'all') {
      var c = counts[ST.sport] || {n: 0}, unit = ST.sport === 'cs2' ? 'match' : 'game', pl = unit === 'match' ? 'matches' : 'games';
      return '<b>' + srch + NAMES[ST.sport] + ' · ' + c.n + ' ' + (c.n === 1 ? unit : pl) + ' with prices</b>' + (st ? ' · ' + esc(st) : '');
    }
    var parts = ML_SPORTS.filter(function (k) { return counts[k] && counts[k].n; }).map(function (k) { return NAMES[k] + ' ' + counts[k].n; });
    return '<b>' + srch + n + ' upcoming with prices</b>' + (parts.length ? ' · ' + esc(parts.join(' · ')) : '') + (st ? ' · ' + esc(st) : '');
  }
  /* owner 2026-11-30: a signed-in visitor without access also sees every plan (the server's plans.py list in the 401 answer) */
  function payPage(u) { return typeof u === 'string' && /^\/pay\?plan=[a-z]+$/.test(u) ? u : ''; }       // our own pay page (Whop's form in it), when the server names it
  function planOpts(list) {
    var ps = (Array.isArray(list) ? list : []).filter(function (p) {
      return p && typeof p.checkout === 'string' && /^https:\/\/whop\.com\/[^\s"<>]*$/.test(p.checkout);
    }).slice(0, 12);
    if (!ps.length) return '';
    return '<span class="v3x-plans">' + ps.map(function (p) {
      var terms = p.text ? ': ' + p.text + (p.note && !p.featured ? '. ' + p.note : '') : ' ' + (p.price || '') + (p.per ? ' ' + p.per : '');
      return '<a class="v3x-link" href="' + esc(payPage(p.pay) || p.checkout) + '">' + esc(p.name + terms) + '</a>';
    }).join(' ') + '</span>';
  }
  function authHtml() {
    var up = AUTH && payPage(AUTH.join_pay) || (AUTH && /^https:\/\/whop\.com\/[^\s"<>]*$/.test(AUTH.join || '') ? AUTH.join : '');     // the Monthly checkout, never the app page
    return '<p class="v3x-empty v3x-auth" role="alert">' + (AUTH.signed_in
      ? 'This Whop account does not include the Grader, so prices are not loaded.' + (up ? ' <a class="v3x-link" href="' + esc(up) + '">Join on Whop</a>' : '') +
        (AUTH.plans ? ' ' + planOpts(AUTH.plans) : '')
      : 'Your session has ended. Sign in again to load prices. <a class="v3x-link" href="/auth/login">Sign in with Whop</a>') + '</p>';
  }
  function scroller(el) {
    for (var p = el && el.parentElement; p && p !== document.body; p = p.parentElement) {
      var o = getComputedStyle(p).overflowY;
      if ((o === 'auto' || o === 'scroll') && p.scrollHeight > p.clientHeight) return p;
    }
    return document.scrollingElement || document.documentElement;
  }
  function paintML() {
    if (!sec || !mlOn) return;
    if (FEEDS[ST.sport] && FEEDS[ST.sport].hidden) ST.sport = 'all';
    var active = {};
    LEAGUES.forEach(function (k) {
      active[k] = leagueSection(k, '', true);
    });
    active.cs2 = !!(ML.data && ML.data.matches.some(function (m) {
      if (!m || mlStarted(m)) return false;
      var game = liveM(m);
      return mlUsable(game) && (!game.thunderpick_only || tpLive(game.thunderpick, game));
    }));
    var visible = paintReferences(active);
    sec.querySelectorAll('[data-v3x-sport]').forEach(function (b) {
      var k = b.getAttribute('data-v3x-sport'), hide = REFERENCES.includes(k) ? !visible[k] : k !== 'all' && !active[k];
      if (b.hidden !== hide) b.hidden = hide;
      b.setAttribute('aria-pressed', String(ST.sport === k));
    });
    sportEdges();
    var term = fold(ST.q.trim()), counts = {}, html = '';
    if (AUTH) html = authHtml();
    else {
      var quiet = [], hasCards = false;
      ML_SPORTS.forEach(function (k) {
        if (ST.sport !== 'all' && ST.sport !== k) return;
        var entry;
        if (REFERENCES.includes(k)) {
          if (!visible[k]) return;
          entry = referenceSection(k, visible[k], term);
        } else {
          if (FEEDS[k] && FEEDS[k].hidden) return;
          entry = k === 'cs2' ? cs2Section(term) : leagueSection(k, term);
          if (!active[k]) {
            if (!term) quiet.push(entry.html);
            return;
          }
        }
        counts[k] = entry;
        if (term && ST.sport === 'all' && !entry.n && !entry.older) return;
        html += entry.html;
        hasCards = true;
      });
      var feeds = ['cs2'].concat(LEAGUES).filter(function (k) { return (ST.sport === 'all' || ST.sport === k) && !(FEEDS[k] && FEEDS[k].hidden); });
      var lost = feeds.filter(function (k) { return kindOf(k) && !active[k]; });       /* failed, and nothing of it is on the page */
      var wait = feeds.some(function (k) { return !kindOf(k) && (k === 'cs2' ? !ML.data : !FEEDS[k]); });
      /* "no prices" only of sports that gave a good answer: a search says that nothing matched, a sport without its first prices yet is named */
      var due = feeds.filter(function (k) { return k !== 'cs2' && FEEDS[k] && FEEDS[k].pending && !active[k]; }), rest = feeds.length - lost.length;
      if (!hasCards) html = wait && ST.loading ? emptyP('Loading prices…') : failNote(lost, !rest) + (
        term && Object.keys(counts).length ? emptyP('No matching games.') : !rest ? ''
        : due.length ? emptyP(due.length === rest ? 'Waiting for the first prices.' : 'Waiting for the first ' + listed(due.map(function (k) { return NAMES[k]; })) + ' prices. No current pre-game prices in the other sports.')
        : emptyP(lost.length ? 'No current pre-game prices in the other sports.' : 'No current pre-game prices. Prices refresh automatically.'));
      else if (lost.length) html = failNote(lost, false) + html;
      if (quiet.length) html += '<details data-k="availability" class="v3x-availability"><summary>Price availability</summary>' + quiet.join('') + '</details>';
    }
    var cl = AUTH ? '' : countLine(term, counts), cEl = sec.querySelector('.v3x-ml-count');
    if (!AUTH && refNote) cl = '<span class="v3x-ref-note">' + esc(refNote) + '</span>' + cl;
    if (cEl.innerHTML !== cl) cEl.innerHTML = cl;
    if (CALM) cEl.classList.toggle('is-live', !!(term || refNote));      /* what was searched stands above the games, the plain totals below them */
    if (!ML.at && ST.loading && !Object.keys(FEEDS).length && !AUTH) { V.state(list, 'loading', {rows: 4, label: 'Loading prices'}); list._mlHtml = null; return; }
    if (list._mlHtml === html) return;                    /* nothing changed: leave the page as it is */
    /* keep open details, focus (a summary, a link, Show more) and the reader's place across the repaint */
    var keyOf = function (el) { var g = el.closest('[data-ml-game]'); return JSON.stringify([g ? g.getAttribute('data-ml-game') : '', el.getAttribute('data-k') || '']); };
    var open = {}, focused = null, link = null, moreKey = null, retry = false, fe = document.activeElement;
    list.querySelectorAll('details[open]').forEach(function (d) { open[keyOf(d)] = 1; });
    if (fe && list.contains(fe)) {
      if (fe.tagName === 'SUMMARY') focused = keyOf(fe.parentElement);
      else if (fe.tagName === 'A') link = [keyOf(fe), fe.getAttribute('href')];
      else if (fe.hasAttribute('data-v3x')) retry = true;
      else if (fe.hasAttribute('data-v3x-more')) moreKey = fe.getAttribute('data-v3x-more');
    }
    if (CALM) keepLogos(list);
    var anchor = null, sp = scroller(list);
    var spTop = sp === document.scrollingElement || sp === document.documentElement ? 0 : sp.getBoundingClientRect().top;
    // A league can arrive before the one above it. Never nudge the page
    // past its heading until the reader has actually scrolled into the games.
    var cards = sp.scrollTop > 0 && list.getBoundingClientRect().top <= spTop + 1
      ? list.querySelectorAll('[data-ml-game]') : [];
    for (var i = 0; i < cards.length; i++) { var r = cards[i].getBoundingClientRect(); if (r.bottom > spTop + 1) { anchor = [cards[i].getAttribute('data-ml-game'), r.top]; break; } }
    list.innerHTML = html;
    list._mlHtml = html;
    list.querySelectorAll('details').forEach(function (d) {
      var k = keyOf(d);
      if (open[k]) d.open = true;
      if (focused === k) { var s = d.querySelector(':scope > summary'); if (s) s.focus({preventScroll: true}); }
    });
    var byKey = function (k) { return [].filter.call(list.querySelectorAll('[data-ml-game]'), function (e) { return e.getAttribute('data-ml-game') === k; })[0]; };
    if (anchor) {
      var now = byKey(anchor[0]);
      if (now) { var dy = now.getBoundingClientRect().top - anchor[1]; if (Math.abs(dy) >= 1) sp.scrollTop += dy; }
    }
    if (link) [].some.call(list.querySelectorAll('a[href]'), function (a) { if (a.getAttribute('href') === link[1] && keyOf(a) === link[0]) { a.focus({preventScroll: true}); return true; } return false; });
    if (retry) { var rb = list.querySelector('[data-v3x="ml-retry"]'); if (rb) rb.focus({preventScroll: true}); }
    if (moreKey) { var mb = list.querySelector('[data-v3x-more="' + moreKey + '"]'); if (mb) mb.focus({preventScroll: true}); }
  }
  /* -- loading: one request per feed, a deadline on each, limited retries, always settles */
  function attempt(url, f) {
    var ctl = typeof AbortController === 'function' ? new AbortController() : null, timer = null;
    f.ctl = ctl;
    var dead = new Promise(function (ok, no) { timer = setTimeout(function () { if (ctl) { try { ctl.abort(); } catch (e) { /* done */ } } no(new Error('timeout')); }, DEADLINE_MS); });
    var go = fetch(url, {credentials: 'same-origin', headers: {Accept: 'application/json'}, signal: ctl ? ctl.signal : undefined}).then(function (r) {
      return r.text().then(function (txt) {
        var doc = null, s = NaN;
        try { doc = JSON.parse(txt); } catch (e) { /* not JSON: an outage */ }
        try { s = Date.parse(r.headers.get('X-Served-At') || r.headers.get('Date') || ''); } catch (e) { /* no header */ }
        return {status: r.status, doc: doc, served: isNaN(s) ? null : s};
      });
    });
    return Promise.race([go, dead]).then(function (x) { clearTimeout(timer); return x; }, function (e) { clearTimeout(timer); throw e; });
  }
  /* one refusal alone never tells a member that the session ended: /auth/me is asked, as the board does (web/upgrade.js sessionCheck) */
  var asked = null;
  function member() {                                      /* six feeds refused at once ask once */
    if (!asked) {
      asked = attempt('/auth/me', {}).then(function (x) { return !!(x.status === 200 && x.doc && x.doc.member); }, function () { return false; });
      asked.then(function () { setTimeout(function () { asked = null; }, 1000); });
    }
    return asked;
  }
  /* one retry at most (a network error, a timeout, 502 / 503 / 504, or a 401 while /auth/me still knows the member), after RETRY_WAIT_MS plus up to
     700 ms of jitter, so tabs do not retry in step; 404 / other answers are final. A source outage costs each tab two requests per feed per minute. */
  function fetchFeed(url, f) {
    var n = 0;
    function again() {
      n++;
      var wait = RETRY_WAIT_MS + Math.floor(Math.random() * 700);
      return new Promise(function (ok) { setTimeout(ok, wait); }).then(function () { if (f.cancelled) throw new Error('cancelled'); return run(); });
    }
    function run() {
      return attempt(url, f).then(function (x) {
        if (x.status === 401 && n < 1 && !f.cancelled) return member().then(function (yes) { return yes && !f.cancelled ? again() : x; });
        return (x.status === 502 || x.status === 503 || x.status === 504) && n < 1 && !f.cancelled ? again() : x;
      }, function (e) {
        if (f.cancelled || n >= 1) throw e;
        return again();
      });
    }
    return run();
  }
  function failed(key, kind) {
    if (key === 'cs2') { ML.err = kind; ML.failedAt = Date.now(); return; }
    var prev = FEEDS[key];
    FEEDS[key] = prev && prev.games && !prev.hidden ? Object.assign({}, prev, {error: kind, failedAt: Date.now()}) : {error: kind, failedAt: Date.now()};
  }
  function loadOne(key) {
    var old = INFLIGHT[key];
    if (old) { old.cancelled = true; if (old.ctl) { try { old.ctl.abort(); } catch (e) { /* done */ } } }
    var f = INFLIGHT[key] = {t0: Date.now(), cancelled: false, ctl: null};
    var url = key === 'cs2' ? '/api/moneylines' : '/api/moneyline-games?league=' + key;
    fetchFeed(url, f).then(function (x) {
      if (f.cancelled) return;
      if (x.status === 401) { stopReferences(); AUTH = {signed_in: !!(x.doc && x.doc.signed_in), join: x.doc && x.doc.join, join_pay: x.doc && x.doc.join_pay, plans: x.doc && x.doc.plans}; failed(key, 'auth'); return; }
      if (x.status === 404 && key !== 'cs2') { FEEDS[key] = {hidden: true}; return; }
      var ok = x.status === 200 && x.doc && (key === 'cs2' ? Array.isArray(x.doc.matches) : x.doc.league === key && Array.isArray(x.doc.games));
      if (!ok) { failed(key, 'error'); return; }
      AUTH = null;
      if (key === 'cs2') ML = {data: x.doc, at: Date.now(), served: x.served, err: null, failedAt: 0};
      else { x.doc._at = Date.now(); x.doc._served = x.served; FEEDS[key] = x.doc; }
    }, function (e) { if (!f.cancelled) failed(key, e && e.message === 'timeout' ? 'timeout' : 'outage'); }).then(function () {
      if (INFLIGHT[key] === f) delete INFLIGHT[key];
      if (!f.cancelled) settle();
    }, function () { if (INFLIGHT[key] === f) delete INFLIGHT[key]; settle(); });
  }
  /* No producer reads on page load or on the minute timer. The member directory only
     returns saved prices. One explicit league check at a time, shared with Refresh,
     with the same per-sport cooldown as the server's provider cache, no retry. */
  function selectSport(sport) {
    refChoice = refNote = '';
    ST.sport = sport;
    paintML();
    var b = sec.querySelector('[data-v3x-sport="' + ST.sport + '"]'), strip = sec.querySelector('.v3x-pills');
    if (b && strip.scrollWidth > strip.clientWidth) {
      var rect = b.getBoundingClientRect(), view = strip.getBoundingClientRect();
      if (rect.left < view.left || rect.right > view.right) strip.scrollLeft += rect.left - view.left - (view.width - rect.width) / 2;
    }
  }
  function stopReferences() {
    refBlocked = true; refQueue = []; refs = {}; refChoice = refNote = '';
    clearTimeout(refExpiry); clearTimeout(refTimer);
  }
  function readReference(sport, check) {
    if (AUTH || refBlocked || !mlOn || document.hidden) return;
    var state = refs[sport] || (refs[sport] = {}), now = Date.now();
    if (check) {
      if (!state.enabled) return;
      if (REFERENCES.some(function (s) { return refs[s] && refs[s].check; }) || now < state.retry) {
        refNote = now < state.retry ? 'Recently checked ' + NAMES[sport] + '. Allow two minutes between checks.' :
          'A price check is in progress. Please wait for it to finish.';
        paintML(); return;
      }
      /* A background directory read cannot consume the member's explicit selection.
         Retire its token before aborting, so a late pending response cannot win. */
      if (state.reading) {
        var prev = state;
        state = refs[sport] = Object.assign({}, prev);
        if (prev.ctl) prev.ctl.abort();
      }
      state.retry = now + REF_CHECK_MS;
      refChoice = sport; refNote = 'Checking ' + NAMES[sport] + ' prices…';
      paintML();
    } else if (state.reading || now < state.next) return;
    state.reading = true; state.check = check; state.next = now + 55000;
    return attempt('/api/upgrade/' + (check ? 'team-odds' : 'research-games') + '?sport=' + sport, state)
      .catch(function () { return {}; }).then(function (x) {
        state.reading = state.check = false;
        if (refs[sport] !== state || AUTH) return;
        var d = x.doc, ok = x.status === 200 && num(x.served) && d && d.sport === sport &&
          d.events && typeof d.events === 'object' && !Array.isArray(d.events);
        if (x.status === 401 || x.status === 403) stopReferences();
        else if (x.status === 404) { state.enabled = false; state.doc = null; state.next = Date.now() + 300000; }
        else if (ok) {
          state.enabled = true;
          if (!d.pending) state.doc = {events: d.events, _at: Date.now(), _served: x.served};
        }
        if (check && refChoice === sport && mlOn) {
          refChoice = '';
          if (ok && references(sport).length) { selectSport(sport); return; }
          refNote = ok ? 'No current ' + NAMES[sport] + ' prices.' : 'Could not check ' + NAMES[sport] + ' prices.';
        }
        paintML();
      });
  }
  function drainReferences() {
    while (refJobs < 2 && refQueue.length && !refBlocked && !AUTH && mlOn && !document.hidden) {
      var task = readReference(refQueue.shift(), false);
      if (task) {
        refJobs++;
        task.finally(function () { refJobs--; drainReferences(); });
      }
    }
  }
  function savedReferences() {
    if (!window.ScoutMetrics || !window.ScoutMetrics.price || AUTH || refBlocked || !mlOn || document.hidden) return;
    clearTimeout(refTimer);
    /* Let all six original requests start first. The hub may still be discovering member sports. */
    refTimer = setTimeout(function () {
      var allowed = typeof window.GraderMe === 'function' && window.GraderMe().sports;
      refQueue = REFERENCES.filter(function (s) { return !Array.isArray(allowed) || allowed.includes(s); });
      drainReferences();
    }, 180);
  }
  function busyMark() {
    var b = sec && sec.querySelector('[data-v3x="ml-refresh"]');
    if (!b) return;
    if (ST.loading) b.setAttribute('aria-busy', 'true'); else b.removeAttribute('aria-busy');
  }
  function settle() {
    ST.loading = Object.keys(INFLIGHT).length > 0;
    if (!ST.loading) ST.checked = Date.now();
    busyMark();
    try { paintML(); } catch (e) { setTimeout(function () { throw e; }); }   /* a paint error never leaves the view loading */
  }
  /* mode: 'force' = Refresh (restarts a feed still waiting), 'open' = the view opens (30 s throttle), 'poll' = the minute re-read */
  function loadML(mode) {
    if (mode === 'open' && Date.now() - ST.checked < 30000) { savedReferences(); paintML(); return; }
    if (mode === 'force' && REFERENCES.includes(ST.sport)) readReference(ST.sport, true);
    savedReferences();
    ['cs2'].concat(LEAGUES).forEach(function (k) {
      var f = INFLIGHT[k];
      if (f && (mode !== 'force' || Date.now() - f.t0 < 1500)) return;
      loadOne(k);
    });
    ST.loading = Object.keys(INFLIGHT).length > 0;
    busyMark(); paintML();
  }
  setInterval(function () { if (mlOn && document.visibilityState === 'visible' && !AUTH) loadML('poll'); }, 60000);
  setInterval(function () {                   /* a quote that reaches its limit, or a start, re-draws the view */
    if (mlOn && list && document.visibilityState === 'visible' && [].some.call(list.querySelectorAll('[data-exp],[data-tpexp]'), function (e) { return +(e.getAttribute('data-exp') || e.getAttribute('data-tpexp')) <= Date.now(); })) paintML();
  }, 5000);
  document.addEventListener('visibilitychange', function () {            /* back to the tab: expired quotes leave at once */
    if (!mlOn || document.visibilityState !== 'visible') return;
    paintML();
    if (!AUTH && Date.now() - ST.checked > 60000) loadML('poll');
    else savedReferences();
  });

  function sportEdges() {
    if (!mlOn || !sec) return;
    var strip = sec.querySelector('.v3x-pills');
    strip.classList.toggle('is-left', strip.scrollLeft > 3);
    strip.classList.toggle('is-right', strip.scrollWidth - strip.clientWidth - strip.scrollLeft > 3);
  }
  function buildML(h) {
    var center = h.querySelector('#hub-center');
    if (!center || $('v3-ml-section')) return;
    sec = document.createElement('section');
    sec.id = 'v3-ml-section'; sec.className = 'v3x-ml-sec'; sec.hidden = true; sec.setAttribute('aria-labelledby', 'v3-ml-title');
    var pills = '<button type="button" class="sc-pill" data-v3x-sport="all" aria-pressed="true">All</button>' +
      (window.GraderMySports ? window.GraderMySports.order(ML_SPORTS) : ML_SPORTS).map(function (k) { return '<button type="button" class="sc-pill" data-v3x-sport="' + k + '" aria-pressed="false"' + (REFERENCES.includes(k) ? ' hidden' : '') + '>' + NAMES[k] + '</button>'; }).join('');
    sec.innerHTML = CALM ? '<div class="v3x-c-head"><h1 id="v3-ml-title" tabindex="-1">Moneylines</h1>' +
      '<label class="v3x-search"><span class="sc-sr">Search moneylines</span><input type="search" placeholder="' + (CALM && window.innerWidth <= 360 ? 'Search' : 'Team or event') + '" aria-label="Search moneylines by team or event"></label>' +
      '<button type="button" class="sc-btn v3x-refresh" data-v3x="ml-refresh" aria-label="Refresh"><svg viewBox="0 0 20 20" width="20" height="20" aria-hidden="true"><path d="M16 10a6 6 0 1 1-1.8-4.3M16.2 3v3.4h-3.4" fill="none" stroke="currentColor" stroke-width="1.7" stroke-linecap="round" stroke-linejoin="round"/></svg></button></div>' +
      '<div class="v3x-ml-body"><div class="v3x-sport-row"><div class="v3x-pills" role="group" aria-label="Moneyline sport">' + pills + '</div>' +
      '<select hidden class="v3x-choose" aria-label="Choose a moneyline league or check prices"></select></div>' +
      '<p class="v3x-ml-count" role="status"></p><div class="v3x-ml-list"></div><p class="v3x-c-foot">Compare game and series winners by team, source and start time.</p></div>'
      : '<div class="sc-lit v3x-lit"><div class="sc-lit__in v3x-lit__in"><div><h1 class="sc-lit__title" id="v3-ml-title" tabindex="-1">Moneylines</h1>' +
      '<p class="sc-lit__meta">Compare game and series winners by team, source and start time.</p></div>' +
      '<button type="button" class="sc-btn v3x-refresh" data-v3x="ml-refresh">Refresh</button></div></div>' +
      '<div class="v3x-ml-body"><div class="v3x-sport-row"><div class="v3x-pills" role="group" aria-label="Moneyline sport">' + pills + '</div>' +
      '<select hidden class="v3x-choose" aria-label="Choose a moneyline league or check prices"></select></div>' +
      '<div class="v3x-bar"><label class="v3x-search"><span class="sc-sr">Search moneylines</span><input type="search" placeholder="Search by team or event" aria-label="Search moneylines by team or event"></label></div>' +
      '<p class="v3x-ml-count" role="status"></p><div class="v3x-ml-list"></div></div>';
    center.appendChild(sec);
    list = sec.querySelector('.v3x-ml-list');
    sec.querySelector('.v3x-pills').addEventListener('scroll', sportEdges, {passive: true});
    window.addEventListener('resize', sportEdges);
    sec.querySelector('.v3x-choose').addEventListener('change', function (e) {
      var k = e.target.value;
      if (REFERENCES.includes(k) && !references(k).length) readReference(k, true);
      else if (k === 'all' || ML_SPORTS.includes(k)) selectSport(k);
    });
    sec.addEventListener('click', function (e) {
      var b = e.target.closest('[data-v3x-sport]');
      if (b) { selectSport(b.getAttribute('data-v3x-sport')); return; }
      var m = e.target.closest('[data-v3x-more]');
      if (m) {                                /* Show more: focus moves to the first card it revealed */
        var k = m.getAttribute('data-v3x-more'), dv = m.closest('.v3x-division'), lbl = dv && dv.getAttribute('aria-label');
        var before = dv ? [].map.call(dv.querySelectorAll('[data-ml-game]'), function (a) { return a.getAttribute('data-ml-game'); }) : [];
        ST.more[k] = 1; paintML();
        var nd = lbl && list.querySelector('.v3x-division[aria-label="' + lbl + '"]');
        var first = nd && [].filter.call(nd.querySelectorAll('[data-ml-game]'), function (a) { return before.indexOf(a.getAttribute('data-ml-game')) < 0; })[0];
        if (first) first.focus({preventScroll: true});
        return;
      }
      if (e.target.closest('[data-v3x="ml-refresh"],[data-v3x="ml-retry"]')) loadML('force');
    });
    var input = sec.querySelector('input[type=search]'), t = null;
    input.addEventListener('input', function () { clearTimeout(t); t = setTimeout(function () { ST.q = input.value; paintML(); }, 120); });
  }
  function toolsSec() { return $('hub-tools-section'); }
  function showML(on, focus) {
    var h = $('u-hub');
    if (!h || !sec) return;
    on = !!on && !!toolsSec() && !toolsSec().hidden;
    mlOn = on;
    if (!on) { refChoice = refNote = ''; refQueue = []; clearTimeout(refExpiry); clearTimeout(refTimer); }
    h.classList.toggle('v3x-ml-on', on);
    if (sec.hidden === on) sec.hidden = !on;
    if (on) {
      loadML('open');
      if (focus) { var t = $('v3-ml-title'); if (t) t.focus({preventScroll: true}); var c = $('hub-center'); if (c) c.scrollTop = 0; window.scrollTo(0, 0); }
    }
  }
  function mlHash() { return /^#\/tools\?(?:.*&)?v3=moneylines(?:&|$)/.test(location.hash); }
  function openML() {
    var tools = hubBtn('tools');
    if (!tools) { location.assign(base() + '#/tools?v3=moneylines'); return; }
    opening = true;
    try { if (toolsSec() && toolsSec().hidden) tools.click(); } finally { opening = false; }
    var want = location.pathname + location.search + '#/tools?v3=moneylines';
    if (!mlHash()) { try { if (/^#\/tools$/.test(location.hash)) history.replaceState(null, '', want); else history.pushState(null, '', want); } catch (e) { /* history blocked */ } }
    showML(true, true);
  }

  /* ================================================================ 2 + 3. Line moves and Lines differ (board views) */
  var VIEWS = {
    moves: {btn: 'hub-movedOnly', chip: 'movedOnly', label: 'Line moved', more: 'Line moves',
      note: 'Lines that moved from where they opened; each row shows the line it moved from.'},
    differ: {btn: 'hub-diff', chip: 'onlyDiff', label: 'Lines differ', more: 'Lines differ',
      note: 'Another book lists a different line for the same player, stat and maps or game. For an Over the lower line is the easier one, for an Under the higher one; payouts can differ.'}
  };
  function viewOn(k) { var b = $(VIEWS[k].btn); return !!b && b.getAttribute('aria-pressed') === 'true'; }
  function setView(k, on) {
    var b = $(VIEWS[k].btn);
    if (!b) return false;
    if (viewOn(k) !== on) b.click();          /* the hub's own quick filter: its own paint, chips, page reset and saved views */
    return true;
  }
  function openView(k, again) {
    if (!$(VIEWS[k].btn)) return;
    if (!again && shutCard()) { uncovered(function () { openView(k, true); }); return; }      /* the list opens instead of the card, not under it */
    var board = hubBtn('board'), s = history.state || {};
    if (!onBoard() && board) board.click();
    /* over the board: one step in the history, so Back returns to what stood there (from another page its own step does that) */
    else if (!viewsOn() && !(s.edgeFrom && s.edgeFrom.hash === location.hash)) {
      var from = {hash: location.hash, pane: pane(), page: pageNow(), top: middle() ? middle().scrollTop : 0};
      try { history.replaceState(mark(''), '', location.href); history.pushState({edge: k, edgeFrom: from}, '', location.href); } catch (e) { /* history blocked: Back leaves as before */ }
    }
    only(k);
    paintNote();
    toTop();
  }

  /* edge-1224. Line moves and Lines differ belong to the Edge tab: they end with it. The Board tab, another view of the board (Form,
     Community ...) and another page turn them off; the member's own filters (app, grade ...) stay as they are. What each step of the
     history showed is kept in its own entry ({edge: 'differ' | ''}), so Back and Forward stand where they stood. */
  var leaving = false, over = false, seen = null;
  function onBoard() { var n = $('hub-board-section'); return !!n && !n.hidden; }
  function pane() { var n = $('hub-board-section'); return n && n.getAttribute('data-rx-mode') || 'board'; }
  function middle() { return $('hub-center'); }
  /* the list at its top, also over the first pictures of a page that is put back where it was left (upgrade-hub.js section(), app-feel.js) */
  function toTop() {
    var n = middle(), left = 8, is = viewsOn();
    function stop() { left = 0; }
    if (!n) return;
    n.addEventListener('touchstart', stop, {passive: true, once: true}); n.addEventListener('wheel', stop, {passive: true, once: true});
    window.addEventListener('popstate', stop, {once: true});
    (function set() { if (!left || !onBoard() || viewsOn() !== is) return; left--; if (n.scrollTop) n.scrollTop = 0; requestAnimationFrame(set); })();
  }
  function viewsOn() { return ['moves', 'differ'].filter(viewOn).join(' '); }
  function only(k) { if (k && V.listLines) V.listLines(); var on = k.split(' '); ['moves', 'differ'].forEach(function (x) { setView(x, on.indexOf(x) > -1); }); }
  function mark(v) { return Object.assign({}, history.state, {edge: v}); }
  function elsewhere() { return /^#(?:scout)?\/(?!(?:board|games)\b)/.test(location.hash); }
  /* the entry of an open card or sheet: what is pressed there is written down once the board's own entry is back */
  function covered(s) { return !!s && !!(s.hubCard || s.scV3Card || s.qSheet); }
  /* an open card goes by its own Back. Its step leaves the history a moment later: what is done to the board's own entry waits for that */
  function shutCard() { var b = document.querySelector('#hub-card:not([hidden]) [data-hub="card-close"]'); if (b) b.click(); return !!b; }
  function uncovered(then) { var n = 0; (function look() { if (!covered(history.state) || ++n > 60) then(); else setTimeout(look, 16); })(); }
  var waiting = false;
  function remember() {
    var s = history.state, v = viewsOn();
    seen = s; over = covered(s);
    /* a card that is closed already, its step not gone yet (on a wide window no popstate says when: board.js) */
    if (over && !s.qSheet && !waiting && $('hub-card') && $('hub-card').hidden) { waiting = true; uncovered(function () { waiting = false; if (!covered(history.state)) remember(); }); }
    if (leaving || over || !onBoard() || elsewhere() || (s && s.edge || '') === v) return;
    try { history.replaceState(mark(v), '', location.href); seen = history.state; } catch (e) { /* history blocked */ }
  }
  function pageNow() { var p = window.AppPlace; return p && p.page ? p.page() : 0; }
  /* the Board tab. true = a view was on and the plain board stands there now */
  function plain() {
    if (!onBoard() || !viewsOn() || pane() !== 'board') return false;
    only('');
    toTop();
    shutCard();
    uncovered(function () {
      var s = history.state;
      if (onBoard() && !viewsOn() && s && s.edgeFrom && s.edgeFrom.hash === location.hash && !covered(s)) { leaving = true; history.back(); }      /* no second step for the same board */
    });
    paintNote();
    return true;
  }
  /* back over the step openView made: the board's view, page and place in the list */
  function putBack(from) {
    var b = from.pane !== pane() && document.querySelector('.rx-bar [data-rx="pane"][data-rid="' + from.pane + '"]'), p = window.AppPlace, tries = 0;
    if (b) b.click();
    if (from.page && p && p.go) p.go(from.page);
    (function put() {
      var n = middle();
      if (!n || viewsOn() || !onBoard()) return;
      if (n.scrollHeight - n.clientHeight >= from.top || tries > 20) n.scrollTop = from.top; else { tries++; requestAnimationFrame(put); }
    })();
  }
  window.addEventListener('popstate', function (e) {
    var was = seen, card = over, s = e.state;
    seen = s; over = covered(s);
    if (leaving) { leaving = false; soon(); return; }
    if (card || s && (s.hubCard || s.scV3Card)) { soon(); return; }      /* (a sheet's entry copies the board's: qol-1223.js) */
    if (elsewhere()) { if (viewsOn()) only(''); return; }
    if (s && s.edge) { if (viewsOn() !== s.edge) only(s.edge); return; }
    if (viewsOn() && (!was || was.edge)) only('');
    if (was && was.edgeFrom && was.edgeFrom.hash === location.hash) setTimeout(function () { putBack(was.edgeFrom); }, 0);      /* after the hub's own route() */
  }, true);
  /* before the press does its work: nothing is drawn through the filter first */
  document.addEventListener('click', function (e) {
    var t = e.target.closest && e.target.closest('[data-rx="pane"][data-rid],#u-hub [data-hub="section"],#u-hub [data-hub="view"]');
    if (!t || !onBoard() || !viewsOn() || pane() !== 'board') return;
    var to = t.getAttribute('data-rid') || t.getAttribute('data-id');
    if (to !== 'board' && to !== 'list') only('');
  }, true);
  /* Index the same validated rows as the board. Clear on replacement and only
     rebuild when the member actually opens Lines differ. */
  var PROPS = null;
  function propKey(r) { return [r.sport, r.event.id, r.player.group || r.player.key, r.market.stat, r.market.period].join('|'); }
  function reindex() {
    var recs = V.boardRecs ? V.boardRecs() : {};
    PROPS = Object.create(null);
    Object.keys(recs).forEach(function (k) {
      var r = recs[k], key = propKey(r);
      (PROPS[key] || (PROPS[key] = [])).push(r);
    });
  }
  document.addEventListener('scout-v3-recs', function () {
    PROPS = refIndex = null;
    if (viewOn('differ')) soon();
    if (mlOn) { savedReferences(); if (Object.keys(refs).length) paintML(); }
  });
  document.addEventListener('scout:session-ended', function () {
    stopReferences(); paintML();
  });
  /* "5.5 to 7.5 · 7 books" (seven books under each other tore the row apart); which book has which line: a tap, the card's Lines block.
     The books' standard lines: an app's goblin and demon stand far off for their payout. Only where those agree every line counts. */
  function booksLine(r) {
    var all = (PROPS[propKey(r)] || []).concat([r]);
    function span(rows) {
      var books = {}, nums = [], own = {};
      rows.forEach(function (x) { if (x.offer.line != null && x.offer.line !== '' && isFinite(x.offer.line)) { var p = x.offer.platform; own[p] = own[p] === undefined || own[p] === +x.offer.line ? +x.offer.line : null; } });
      Object.keys(own).forEach(function (p) { if (own[p] !== null) { books[p] = 1; nums.push(own[p]); } });      /* an app with a ladder of lines counts none (the hub's different()) */
      return {n: Object.keys(books).length, lo: Math.min.apply(null, nums), hi: Math.max.apply(null, nums)};
    }
    var s = span(all.filter(function (x) { return !/^(?:goblin|demon|alternate|alt)$/.test(x.market.line_type || ''); }));
    return s.n < 2 ? '' : '<b>' + (s.lo === s.hi ? s.lo : s.lo + ' to ' + s.hi) + '</b> · ' + s.n + ' books';
  }
  function paintRows() {
    var diff = viewOn('differ');
    if (diff && !PROPS) reindex();
    document.querySelectorAll('#hub-rows tr[data-record]').forEach(function (tr) {
      var old = tr.querySelector('.v3x-lines');
      if (!diff) { if (old) old.remove(); return; }
      var card = tr.classList.contains('pg-card');
      var r = V.rowRecord && V.rowRecord(tr), cell = card ? tr.querySelector('.h-c-compare') : tr.querySelector('.h-c-line') || tr.querySelector('td:nth-child(2)');
      if (!r || !cell) { if (old) old.remove(); return; }
      var h = booksLine(r);
      if (!h) { if (old) old.remove(); return; }
      if (old && old.getAttribute('data-h') === h) return;
      if (old) old.remove();
      var s = document.createElement('span');
      s.className = 'v3x-lines'; s.setAttribute('data-h', h);
      s.innerHTML = '<span class="sc-sr">Lines now: </span>' + h;
      s.setAttribute('data-hub', 'books'); s.setAttribute('data-id', tr.getAttribute('data-record'));
      if (card) cell.before(s); else cell.appendChild(s);      /* a line of its own, over the books: the card's head keeps its height */
    });
  }
  function paintNote() {
    remember();
    var bs = $('hub-board-section'), tt = bs && bs.querySelector('.h-table-title');
    if (!tt) return;
    var note = $('v3x-view-note');
    if (!note) { note = document.createElement('p'); note.id = 'v3x-view-note'; note.className = 'v3x-note'; note.hidden = true; tt.parentNode.insertBefore(note, tt); }
    var on = ['moves', 'differ'].filter(viewOn), txt = on.map(function (k) { return VIEWS[k].note; }).join(' ');
    if (note.textContent !== txt) note.textContent = txt;
    if (note.hidden !== !txt) note.hidden = !txt;
    /* the chips say what the buttons say */
    ['moves', 'differ'].forEach(function (k) {
      var c = document.querySelector('#hub-chips [data-hub="filter-remove"][data-id="' + VIEWS[k].chip + '"]');
      if (!c) return;
      var sp = c.querySelector('span');
      if (sp && sp.textContent !== VIEWS[k].label) sp.textContent = VIEWS[k].label;
      var al = 'Remove ' + VIEWS[k].label + ' filter';
      if (c.getAttribute('aria-label') !== al) c.setAttribute('aria-label', al);
    });
    var pop = $('v3x-views-group');
    if (pop) pop.querySelectorAll('[data-v3x-view]').forEach(function (b) {
      var k = b.getAttribute('data-v3x-view'), has = !!$(VIEWS[k].btn), p = String(viewOn(k));
      if (b.hidden !== !has) b.hidden = !has;
      if (b.getAttribute('aria-pressed') !== p) b.setAttribute('aria-pressed', p);
    });
    paintRows();
  }
  var queued = false;
  function soon() {
    if (queued) return; queued = true;
    (window.requestAnimationFrame || setTimeout)(function () { queued = false; paintNote(); });
  }
  function addEntries(h) {
    var pop = $('hub-views-pop');
    if (pop && !$('v3x-views-group')) {
      pop.insertAdjacentHTML('afterbegin', '<div id="v3x-views-group" class="v3x-views" role="group" aria-label="Board views"><span class="v3x-views__h">Board views</span>' +
        '<button type="button" class="sc-pill" data-v3x-view="moves" aria-pressed="false">' + VIEWS.moves.more + '</button>' +
        '<button type="button" class="sc-pill" data-v3x-view="differ" aria-pressed="false">' + VIEWS.differ.more + '</button></div>');
      $('v3x-views-group').addEventListener('click', function (e) {
        var b = e.target.closest('[data-v3x-view]');
        if (b) { setView(b.getAttribute('data-v3x-view'), !viewOn(b.getAttribute('data-v3x-view'))); soon(); }
      });
    }
    var more = $('hub-more');
    if (more && !more.querySelector('[data-v3x-more-view]')) {
      var ml = more.querySelector('a[href$="moneylines"]');
      if (ml) { ml.setAttribute('href', base() + '#/tools?v3=moneylines'); ml.textContent = 'Moneylines'; ml.setAttribute('data-v3x-ml', '1'); }
      var html = ['moves', 'differ'].filter(function (k) { return !!$(VIEWS[k].btn); }).map(function (k) {
        return '<button type="button" data-v3x-more-view="' + k + '">' + VIEWS[k].more + '</button>';
      }).join('');
      if (html) { if (ml) ml.insertAdjacentHTML('beforebegin', html); else more.insertAdjacentHTML('beforeend', html); }
      more.addEventListener('click', function (e) {
        var b = e.target.closest('[data-v3x-more-view]');
        if (b) openView(b.getAttribute('data-v3x-more-view'));
      });
    }
  }
  function viewHash() {
    var m = /^#\/(?:board|games)\?(?:.*&)?v3=(moves|differ)(?:&|$)/.exec(location.hash);
    if (!m) return;
    var k = m[1];
    if (!$(VIEWS[k].btn)) return;
    only(k);
    var clean = location.hash.replace(/([?&])v3=(?:moves|differ)(&|$)/, function (s, a, b) { return b ? a : ''; }).replace(/[?&]$/, '');
    try { history.replaceState(null, '', location.pathname + location.search + clean); } catch (e) { /* history blocked */ }
    soon();
  }

  /* ================================================================ wiring */
  function route() {
    setTimeout(function () {                   /* after the hub's own route() */
      showML(mlHash());
      viewHash();
      soon();
    }, 0);
  }
  V.onHub(function (h) {
    buildML(h);
    addEntries(h);
    /* the hub repaints its rows, chips and quick buttons: re-run the decoration; a section switch closes Moneylines */
    new MutationObserver(function (list) {
      var sw = null;
      list.forEach(function (m) {
        if (m.type === 'attributes' && m.attributeName === 'hidden' && m.target.id === 'hub-tools-section') sw = m.target.hidden ? 'off' : 'on';
      });
      if (sw === 'off' && mlOn) showML(false);
      else if (sw === 'on' && !mlOn && mlHash()) showML(true);
      soon();
    }).observe(h, {subtree: true, childList: true, attributes: true, attributeFilter: ['aria-pressed', 'hidden']});
    if (!$('hub-views-pop') || !$('hub-more')) {           /* the hub adds its toolbar after it boots */
      var mo = new MutationObserver(function () { addEntries(h); if ($('hub-views-pop') && $('hub-more')) mo.disconnect(); });
      mo.observe(h, {subtree: true, childList: true});
    }
    route();
  });
  /* Moneylines links (the hub's More list, its Tools card, the shell's classic list): open the v3 view in place */
  document.addEventListener('click', function (e) {
    var a = e.target.closest && e.target.closest('a[href]');
    if (a && $('u-hub') && !$('u-hub').hidden && /(?:view=classic#moneylines|#\/tools\?v3=moneylines)$/.test(a.getAttribute('href') || '')) {
      if (e.button || e.metaKey || e.ctrlKey || e.shiftKey || e.altKey) return;
      e.preventDefault();
      openML();
      return;
    }
    if (!mlOn || opening) return;
    var nav = e.target.closest && e.target.closest('#u-hub [data-hub="section"], #u-hub [data-hub="view"], #u-hub [data-hub="close"], .sc-v3-bar [data-v3-nav], .sc-v3-tabs [data-v3-nav], .sc-v3-bar [data-v3="search"]');
    if (nav) setTimeout(function () { if (!mlHash()) showML(false); else if (toolsSec() && !toolsSec().hidden && nav.getAttribute('data-id') === 'tools') { try { history.replaceState(null, '', location.pathname + location.search + '#/tools'); } catch (x) { /* blocked */ } showML(false); } }, 0);
  }, true);
  window.addEventListener('hashchange', route);
  window.addEventListener('popstate', route);
  window.ScoutV3.views = {openMoneylines: openML, openView: openView, plain: plain};
})();
