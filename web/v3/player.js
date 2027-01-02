/* v3 player.js - owned by page group PLAYER (player page).
   Scope: the hub player card (#hub-card / #hub-detail, web/upgrade-cards.js output): Lines / Stats / Ask, maps, 2-map combine.
   Runs after shell.js in the same bundle, only on a v3 page (ScoutV3 is defined). Keep everything inside this IIFE: a syntax
   error here would stop the whole bundle (tests/test_ui_v3_gate.py parses every bundle file). Use the page's existing data and
   controls only (no mock data; the one added read is tm-1's /api/upgrade/player-series below).

   How it works (display only):
   - Data: the line doc the hub itself loaded. The hub's /api/upgrade/line answer is teed (the response is cloned; the hub gets the
     original untouched) and kept by record key. No request of its own: the card makes exactly the requests it makes today.
   - The hub repaints #hub-detail (innerHTML) on every side, tab, line or refresh change. One MutationObserver re-adds the v3 blocks
     next to the hub's own nodes, idempotently. The hub's nodes are never moved, wrapped or removed: #hub-decision, #hub-card-line,
     #hub-card-body, #hub-card-title, the star, the market strip and the tabs stay where the hub puts them. polish1 adds v3 nodes
     inside the decision strip (the line panel: big line, freshness, Projection / Gap / Market chance, L5-L20) and keeps three hub
     nodes for screen readers only (the head line with its time and countdown, the market tag beside the name, the strip's "Proj."
     cell), each shown once elsewhere on the card; a sports hold chip "No grade yet" is not drawn where Lean + Stake 0U stands.
   - The pick summary mirrors the hub's own decision strip (side, chance, letter or Lean, stake): nothing about the pick is worked
     out here, so every strip branch (Lean, hold, one-sided, not offered, view only, research only) reads as the strip does.
   - CS2 stats are HLTV only (owner 2026-11-20: "stop using BO3.gg we have HLTV"): the hero stat grid, the map cards and the 2-map
     combine read /api/upgrade/player-maps (hltv_maps.py: his HLTV per-map RAW TOTALS, last 12 months and 3 months, by the
     projections' exact HLTV id, plus the current map pool). One GET per board row, made only by this file, kept per row. No
     BO3.gg number is shown anywhere in these blocks; a map HLTV has no maps for shows "—".
   - Map cards: only the current pool (the match's HLTV veto pool, else the last 7 days of HLTV vetoes, else hltv_maps.ACTIVE_DUTY),
     with display names; maps outside it sit in a closed "Outside the current pool" group (no combine, no map chance). Each card:
     Kills/map, KPR, HS%, K/D from the totals, deltas vs his all-maps 12-month numbers; "All numbers by map" adds Rating, ADR, KAST,
     rounds and maps won. The combine sums the two maps' totals, then divides (HLTV maths): kills / maps, kills / rounds,
     headshots / kills (maps with a headshot row), kills / deaths, round-weighted rating. Exact on the integers, rounded half-up
     only for display. Picking maps never changes the pick, the chance, the stake or the strip.
   - Two-map BO3 history (tm-1, owner 2026-11-30; SCOUT_TWO_MAP_HISTORY): under the combine, the last 10 completed HLTV BO3s that
     contain both picked maps, the stat of those two maps only (never the third map), each map's value, the total and Over / Under /
     Push at the card's line, then average, median and hit rate (Overs / (Overs + Unders), pushes apart). Data: one more GET per
     player, /api/upgrade/player-series (two_map_history.py), made only when the player-maps answer carries tmh (the flag is on), kept
     per player: the card filters the pair and compares the line itself, so a new pick or line needs no request and an older answer can
     never stand for a newer pick (the block is always drawn from the picks and the record on screen at paint time). A Maps 1-2 line
     compares only rows where the pair was maps 1 and 2; r5b (owner 2026-11-30): a row with the pair at other positions (maps 1 + 3,
     2 + 3) is shown as research context ('—' in the At column, never in the hit rate, Over / Under counts or pushes; its own context
     average / median), and the block says 'K compared with the Maps 1-2 line, J at other map positions'. A Map 1 / Maps 1-3 line
     gets the totals with no Over / Under (every row research context). r5 (owner
     2026-11-30): a forfeited map that is not selected never leaves a series out (the server names it from the veto: "ff"); a forfeited
     or stat-less selected map does, and the card lists the left-out series by reason (left_out). The column reads "Selected-map
     total". tmQualify mirrors two_map_history.qualify. Separate from the hub's L10. Display only: never a grade, chance or stake input. */
(function () {
  'use strict';
  if (!window.ScoutV3) return;
  var V = window.ScoutV3, esc = V.esc;
  /* HLTV only on the CS2 card (hltvOnly below): the hub reads this mark before any doc arrives (loading / failed states too) */
  document.documentElement.setAttribute('data-hltv-only', 'cs2');
  var num = function (v) { return typeof v === 'number' && isFinite(v); };
  var MINUS = '−';
  var SPORT = {cs2: 'CS2', lol: 'LoL', nba: 'NBA', nfl: 'NFL', soccer: 'Soccer', tennis: 'Tennis', dota: 'Dota 2',
    wnba: 'WNBA', cbb: 'CBB', cfb: 'CFB', mlb: 'MLB', nhl: 'NHL', valorant: 'Valorant', cod: 'CoD'};   /* ns-member-1: shown only while the server lists the sport */

  /* cardswitch-1223 (SCOUT_CARD_SWITCH): the open player's card stays the same card from prop to prop (web/upgrade-hub.js patchCard).
     Here: the tab, the sample (L5 / L10), the picked maps and the opened folds go along, every figure comes from the new prop's own
     document, and what is above the tabs may grow or shrink without moving what the member is reading. */
  var SWITCH = document.documentElement.getAttribute('data-pg-switch') === '1';
  /* ---------------------------------------------------------------- the hub's own line docs (teed, never re-fetched) */
  var DOCS = {}, ORDER = [];
  var keyOf = function (r) { return [r.sport, r.offer.platform, r.offer.offer_id].join('|'); };
  function keep(d) {
    if (!d || !d.record || !d.record.offer) return;
    var k = keyOf(d.record);
    if (!DOCS[k]) ORDER.push(k);
    DOCS[k] = d;
    /* ct-1204: hover prefetches add docs while a card is open - the open card's doc is never the one dropped, and a doc for a card
       that is not on screen repaints nothing */
    var box = document.getElementById('hub-detail'), open = box && box.dataset.id;
    while (ORDER.length > 48) {                /* cards-1222: the cards read ahead on a phone, and the last ones opened */
      var i = ORDER[0] === open ? 1 : 0;
      delete DOCS[ORDER.splice(i, 1)[0]];
    }
    if (!open || open === k) schedule();
  }
  /* ---------------------------------------------------------------- HLTV only on the CS2 card (owner 2026-11-20, emphatic: "no BO3.gg
     data anywhere on member-page stats - HLTV only"). The CS2 line doc is rewritten before the hub reads it, so every tab the hub
     paints (Overview / Why, Behind the grade, the Stats tab's factor table and panels, Ask) prints HLTV numbers or Grader's own
     outputs (projection, chance, grade, stake, the model's own inputs) and leaves a BO3.gg-derived row out. The same rules, server
     side, for the Genie's answers on a v3 request: v3_hltv.py (keep the two in step). Display only: no grade, chance, stake or
     projection is read or changed here. The classic card (v3 off) never runs this file.
     - cs2_card: stats (BO3.gg rating / KAST / DPR / ADR / KPR / form windows / recent KPR), per_map, teammates, me, team_kill_share,
       checks (trade / opening kills, sample flags, days since his last map = the min of BO3.gg and HLTV) are removed; the AWP note
       stays only when it is HLTV's weapon stats; a rank band from BO3.gg is removed; the second-source (CS API) and FACEIT panels
       are not HLTV and are removed. cs2_card.hltv_v3 carries the HLTV equivalents from /api/upgrade/player-maps (KPR 3 / 12 mo,
       HS% 3 mo, maps 12 mo, days since his last HLTV map); the grade's own rest stake rule is kept as a yes / no (rest_rule), never
       recomputed from the HLTV days.
     - context.rows: the "Saved with this forecast" grader inputs (BO3.gg / merged) are removed; the HLTV rows stay.
     - grade_inputs: the context-only factors read from those grader inputs, and a BO3.gg (or unknown-source) rank band, are removed.
       The model's live factors (HLTV perf / cm2 inputs) stay.
     - history: the saved L10 tally and recent average come from the grader's merged BO3.gg + HLTV last 10; the hit counts are read
       from HLTV series only: the verified series, else the HLTV series the server adds when they disagree (history.hltv_series). */
  var CTX_GI = {maps_played: 1, rating: 1, kpr: 1, kpr_last5: 1, adr: 1, kast: 1, hs_pct: 1, days_since_last_map: 1, recent_avg: 1, recent_median: 1, recent_n: 1};
  var GI_BO3 = {recent_avg: 1, recent_median: 1, kpr_last5: 1, rating: 1, adr: 1, kast: 1, trade_pr: 1, days_since_last_map: 1};
  var isBo3Band = function (rb) { return !rb || typeof rb !== 'object' || /bo3/i.test(String(rb.source || '')); };
  function tallyOf(list, line) {
    if (!list.length || !num(+line)) return null;
    var t = {n: list.length, over: 0, under: 0, push: 0};
    list.forEach(function (g) { if (g.value > +line) t.over++; else if (g.value < +line) t.under++; else t.push++; });
    return t;
  }
  function hltvV3(hm) {
    var d = hm && hm.state === 'ok' ? hm.doc : null;
    if (!d || !d.windows) return null;
    var t3 = (d.windows['3m'] || {}).overall, t12 = (d.windows['12m'] || {}).overall, out = {};
    if (t3 && t3.rounds) { out.kpr3 = t3.kills / t3.rounds; out.maps3 = t3.maps; }
    if (t3 && t3.hs_kills) out.hs3 = 100 * t3.hs / t3.hs_kills;
    if (t12 && t12.rounds) { out.kpr12 = t12.kills / t12.rounds; out.maps12 = t12.maps; }
    if (d.newest_map) {
      out.newest = d.newest_map;
      if ('newest_hs_map' in d) out.newestHs = d.newest_hs_map;      /* the last map whose headshot count is on file; null = none */
      var a = Date.parse(String(d.as_of || '').slice(0, 10) + 'T00:00:00Z'), b = Date.parse(String(d.newest_map).slice(0, 10) + 'T00:00:00Z');
      if (isFinite(a) && isFinite(b) && a >= b) out.days = Math.round((a - b) / 86400000);
    }
    return Object.keys(out).length ? out : null;
  }
  function hltvOnly(d, hm) {
    if (!d || !d.record || d.record.sport !== 'cs2') return d;
    d.hltv_only = true;
    var c = d.cs2_card;
    var band = c && c.rank_band, bandBo3 = !c || isBo3Band(band);
    if (c) {
      var ck = c.checks || {};
      var rest = num(ck.days_since_last_map) && ck.days_since_last_map >= 30;
      c.hltv_only = true;
      c.stats = {}; c.per_map = []; c.teammates = []; c.me = null; c.team_kill_share = null; c.csapi = null; c.faceit = null;
      c.checks = {roster_confirmed: !!ck.roster_confirmed, standin_for: ck.standin_for || null,
        awp_note: /\(HLTV weapon stats/i.test(String(ck.awp_note || '')) ? ck.awp_note : null, rest_rule: !!rest};
      if (bandBo3) c.rank_band = null;
      var hv = hltvV3(hm);
      if (hv) c.hltv_v3 = hv; else delete c.hltv_v3;
    }
    if (d.context && Array.isArray(d.context.rows)) {
      d.context.rows = d.context.rows.filter(function (f) { return f && !(f.key && CTX_GI[f.key]) && f.group !== 'Saved with this forecast'; });
    }
    var g = d.grade_inputs;
    if (g) {
      if (Array.isArray(g.factors)) g.factors = g.factors.filter(function (f) { return f && !(f.live !== true && GI_BO3[f.id]) && !(f.id === 'rank_band' && bandBo3); });
      if (Array.isArray(g.matchup)) g.matchup = g.matchup.filter(function (m) { return m && !(m.id === 'rank_band' && bandBo3); });
    }
    var h = d.history || (d.history = {}), line = d.record.offer && d.record.offer.line;
    var ser = (Array.isArray(h.series) && h.series.length ? h.series : Array.isArray(h.hltv_series) ? h.hltv_series : []).filter(function (x) { return x && num(x.value); });
    h.series = ser.length ? ser : null;
    delete h.hltv_series;
    var ten = ser.slice(0, 10);
    h.tally = tallyOf(ten, line);
    h.avg = ten.length ? Math.round(ten.reduce(function (a, x) { return a + x.value; }, 0) / ten.length * 10) / 10 : null;
    var rh = d.record.history || (d.record.history = {});
    rh.l5 = tallyOf(ser.slice(0, 5), line); rh.l10 = h.tally; rh.l20 = ser.length > 10 ? tallyOf(ser.slice(0, 20), line) : null; rh.avg = h.avg;
    return d;
  }
  /* the /line URL's board row -> its player-maps URL (main books: known before the doc arrives, so both reads run together) */
  function hmUrlOf(u) {
    var q = String(u).split('?')[1] || '', p = {};
    q.split('&').forEach(function (kv) { var i = kv.indexOf('='); if (i > 0) p[kv.slice(0, i)] = decodeURIComponent(kv.slice(i + 1)); });
    if (p.facts === '1' || (p.sport && p.sport !== 'cs2')) return null;
    return MAIN[p.book] && p.id ? '/api/upgrade/player-maps?sport=cs2&book=' + encodeURIComponent(p.book) + '&id=' + encodeURIComponent(p.id) : null;
  }
  var HM_WAIT = 4000;     /* the card waits at most this long for the HLTV totals; later, they fill the same doc for the next repaint */
  var nativeFetch = window.fetch;
  /* ---------------------------------------------------------------- cards-1222: a card's answers, held before the tap (owner 2026-12-22:
     "everything should be ready soon as it loads"). One entry per address (the card's line, its research, a CS2 card's maps and series),
     filled by upgrade.js cardsAhead (one answer for several cards, or one read) or by the read that leaves beside the card's own.
     Whoever asks for that address next is given the held answer, or waits for the one on its way: every check the asker makes on an
     answer (record, revision, HLTV only, identity) runs on it as on any other. An answer older than KEEP_MS, or whose board row is not
     the same any more (good), is dropped and the address is read as always. Only good answers are held; nothing is sent from here on
     its own, nothing is counted as an open, and the store lives in this page only. */
  var HELD = {}, HELD_ORDER = [], KEEP_MS = 45000, PATIENCE_MS = 400;
  function heldAt(url) {
    var e = HELD[url];
    if (!e) return null;
    var old = e.ans ? Date.now() - e.ans.at : e.bad ? Date.now() - e.bad.at + KEEP_MS - 10000 : 0;      /* a failed answer waits 10 s for its card */
    if (old >= 0 && old < KEEP_MS && (!e.good || e.good())) return e;
    delete HELD[url];
    return null;
  }
  /* p -> {doc, at (this page's clock when it landed), date, served (the server's clocks, ms)} or null. many: one answer for several cards */
  function holdAnswer(url, p, good, many, once) {
    var had = heldAt(url), keep = had && had.ans ? had : null;    /* a renewal: the copy in hand stays until the next one has landed */
    var e = {ans: null, good: good || null, many: !!many, done: null};
    if (!keep) HELD[url] = e;
    if (HELD_ORDER.indexOf(url) < 0) HELD_ORDER.push(url);
    while (HELD_ORDER.length > 200) delete HELD[HELD_ORDER.shift()];
    e.done = Promise.resolve(p).then(function (a) {
      if (a && a.doc) { e.text = JSON.stringify(a.doc); e.ans = a; if (keep && (HELD[url] === keep || !HELD[url])) HELD[url] = e; return a; }
      e.bad = (a && a.bad) || null;
      if (e.bad) e.bad.at = Date.now();
      if (HELD[url] === e && !(once && e.bad)) delete HELD[url];      /* once: the card this read left with is told it failed, and nobody after it */
      return null;
    }, function () { if (HELD[url] === e) delete HELD[url]; return null; });
    return e.done;
  }
  /* the answer as the asker would have had it: its own copy of the document, stamped with the age it has here */
  function reply(e) {
    var a = e.ans, text = e.text, h = {'Content-Type': 'application/json'}, now = Date.now();
    if (a.date) h.Date = new Date(a.date).toUTCString();      /* with scoutAt below: the page sets its clock by when this landed, not by when it is used */
    if (a.served) h['X-Served-At'] = new Date(a.served + now - a.at).toISOString();
    var r = new Response(text, {status: 200, headers: h});
    r.scoutAt = a.at;
    try { Object.defineProperty(r, 'json', {value: function () { return Promise.resolve().then(function () { return JSON.parse(text); }); }}); } catch (x) { /* a plain Response */ }
    return r;
  }
  function failed(bad) { return new Response(bad.text, {status: bad.status, headers: bad.headers}); }
  /* null = nothing held for this address: read it */
  function fromHeld(url, init) {
    if (typeof url !== 'string' || (init && init.method && String(init.method).toUpperCase() !== 'GET')) return null;
    var e = heldAt(url), signal = init && init.signal;
    if (!e) return null;
    if (e.ans) return Promise.resolve(reply(e));
    if (e.bad) { delete HELD[url]; return e.bad.error ? Promise.reject(e.bad.error) : Promise.resolve(failed(e.bad)); }
    return new Promise(function (done, fail) {
      var alone = false, timer = 0;
      function own() {
        if (alone) return;
        alone = true; clearTimeout(timer);
        nativeFetch.call(window, url, init).then(done, function (x) { e.done.then(function (a) { if (a && !(signal && signal.aborted)) done(reply(e)); else fail(x); }); });
      }
      if (signal) signal.addEventListener('abort', function () { clearTimeout(timer); alone = true; fail(new DOMException('Aborted', 'AbortError')); });
      e.done.then(function (a) {
        var same = !e.good || e.good();
        if (!same || (!a && !e.bad)) { own(); return; }
        clearTimeout(timer);
        if (!a && HELD[url] === e) delete HELD[url];
        if (alone) return;
        if (a) done(reply(e));
        else if (e.bad.error) fail(e.bad.error);                /* the one read failed: so does the asker's, never a second request for it */
        else done(failed(e.bad));
      });
      if (e.many) timer = setTimeout(own, PATIENCE_MS);   /* a tap never waits long for an answer that carries other cards too */
    });
  }
  /* this file's own reads, and the research read it hands to splits.js */
  function cardFetch(url, init) { return (cardsOn() && fromHeld(url, init)) || nativeFetch.call(window, url, init); }
  /* one read, kept for whoever asks next: resolves to the HTTP status (0 = no answer) */
  function readAhead(url, good, low) {
    var had = heldAt(url);
    if (had && had.bad) delete HELD[url];                      /* a new tap or pass: asked again */
    else if (had) return had.done.then(function (a) { return a ? 200 : 0; });
    var st = 0, o = {credentials: 'same-origin', cache: 'no-store'}, ctl = typeof AbortController === 'function' ? new AbortController() : null, t = 0;
    if (ctl) { o.signal = ctl.signal; t = setTimeout(function () { ctl.abort(); }, 15000); }
    if (low) o.priority = 'low';
    var over = function () { clearTimeout(t); };
    var p = nativeFetch.call(window, url, o).then(function (res) {
      st = res.status;
      var at = Date.now();
      return res.ok ? res.json().then(function (d) { return {doc: d, at: at, date: Date.parse(res.headers.get('Date') || ''), served: Date.parse(res.headers.get('X-Served-At') || '')}; })
        : res.text().then(function (text) {
          var h = {'Content-Type': 'application/json'};
          ['Retry-After', 'Date'].forEach(function (n) { if (res.headers.get(n)) h[n] = res.headers.get(n); });
          return {bad: {status: st, text: text, headers: h}};
        });
    }).catch(function (x) { return {bad: {error: x}}; });
    p.then(over, over);
    return holdAnswer(url, p, good, false, !low).then(function () { return st; });
  }
  var L_URL = '/api/upgrade/';
  function lineUrl(r) { return L_URL + 'line?' + (r.sport === 'cs2' ? '' : 'sport=' + r.sport + '&') + 'book=' + encodeURIComponent(r.offer.platform) + '&id=' + encodeURIComponent(r.offer.offer_id); }
  /* the same address splits.js asks for, under the same condition (every part of the identity is known) */
  function researchUrl(r) {
    var ids = [r.sport, r.offer.platform, r.offer.offer_id, r.offer.revision, r.market.stat, r.market.period, r.player.key, r.event.id];
    if (!ids.every(function (v) { return v != null && v !== ''; })) return null;
    return L_URL + 'player-research?' + new URLSearchParams({sport: r.sport, book: r.offer.platform, id: r.offer.offer_id, rev: r.offer.revision});
  }
  var CARDS_ON = window.scoutFast === true && typeof nativeFetch === 'function';
  /* the one switch (upgrade.js cardsReady: features.cards_ready, sent false by SCOUT_CARDS_READY=0): off = every card built and read as before */
  function cardsOn() { return CARDS_ON && window.scoutCardsReady !== false; }
  if (CARDS_ON) window.scoutCards = V.cards = {      /* the shared page script knows the card files by this name only */
    /* upgrade.js: several cards' answers on their way -> their addresses. p resolves to the batch document (or null) */
    many: function (list, p) {
      return Promise.all(list.map(function (x) {
        var r = x.rec, main = r.sport === 'cs2' && MAIN[r.offer.platform];
        var part = function (name) { return p.then(function (b) { var d = b && b.doc[name] && b.doc[name][x.item]; return d ? {doc: d, at: b.at, date: b.date, served: b.served} : null; }); };
        var ru = researchUrl(r), all = [holdAnswer(lineUrl(r), part('cards'), x.good, true)];
        if (ru) holdAnswer(ru, part('research'), x.good, true);
        if (main && !HM[hmUrl(r)]) holdAnswer(hmUrl(r), part('maps'), null, true);
        if (main && !TM[tmKey(r)]) holdAnswer(tmUrl(r), part('series'), null, true);
        if (V.bookLinesHeld) part('books').then(function (a) { if (a) V.bookLinesHeld(r, a.doc, a.at); });      /* every book's line for it */
        return all[0];
      }));
    },
    one: function (r, good) {
      var ru = researchUrl(r), line = readAhead(lineUrl(r), good, true);
      return ru ? Promise.all([line, readAhead(ru, good, true)]).then(function (a) { return a[0] !== 200 ? a[0] : a[1] === 429 || a[1] === 503 ? a[1] : 200; }) : line;
    },
    /* the research leaves with the card's own read: the row already names the line and revision it is asked for */
    beside: function (r, good) { var ru = researchUrl(r); if (ru) readAhead(ru, good); },
    /* -> true when there was an early copy of the card to drop */
    drop: function (r) { var u = lineUrl(r), ru = researchUrl(r); if (!HELD[u]) return false; delete HELD[u]; if (ru) delete HELD[ru]; return true; },
    /* before a tap only where the server already holds the prices; the other sports' prices are read from Polymarket, and only for an
       open card (team_odds.py) */
    odds: function (sport) { if (/^(cs2|lol|nba|nfl|soccer|tennis)$/.test(sport)) toLoad(sport); },
    /* CS2: the card's two club marks (faces.js knows them by the board's own list) */
    pictures: function (r) {
      if (r.sport !== 'cs2' || !V.duoPhoto) return;
      [r.player.team, r.player.opponent].forEach(function (team) {
        var f = team && V.duoPhoto('', team), src = f && f.logo;
        if (src && !SEEN_PIC[src]) { SEEN_PIC[src] = new Image(); SEEN_PIC[src].decoding = 'async'; SEEN_PIC[src].src = src; }
      });
    }
  };
  var SEEN_PIC = {};
  if (typeof nativeFetch === 'function') {
    window.fetch = function (input, init) {
      var saved = cardsOn() && fromHeld(input, init), p = saved || nativeFetch.apply(this, arguments);
      try {
        var u = typeof input === 'string' ? input : (input && input.url) || '';
        var m = (init && init.method) || (input && typeof input === 'object' && input.method) || 'GET';
        if (/\/api\/upgrade\/line\?/.test(u) && String(m).toUpperCase() === 'GET') {
          /* A phone validating a batch replays /line for each held row. Its prefetch
             already selected the sports to warm. A real tap can use the held row too. */
          var sport = (/[?&]sport=([a-z0-9]+)/.exec(u) || [0, 'cs2'])[1];
          if (!saved || toOpen() === sport) toLoad(sport);
          var pre = hmUrlOf(u);
          if (pre) hmStart(pre);
          /* the hub reads the rewritten doc: a CS2 doc is HLTV only before any of it is painted (never the original on a failure) */
          return p.then(function (r) {
            if (!r || !r.ok) return r;
            return r.clone().json().then(function (d) {
              if (!d || !d.record || d.record.sport !== 'cs2') { keep(d); return r; }
              var hu = hmUrl(d.record, d), e = hu ? hmStart(hu) : null;
              /* ct-1204 (card speed): for the card that is open, the BO3 list read starts as soon as the HLTV totals say it is on
                 (tmh 1), not after the card paints; never for a prefetch of a card that is not open */
              if (e && e.done) e.done.then(function () {
                try {
                  var bx = document.getElementById('hub-detail');
                  if (e.state === 'ok' && e.doc && e.doc.tmh === 1 && bx && bx.dataset.id === keyOf(d.record)) {
                    var tu = tmUrl(d.record); if (tu && d.record.player) tmStart(tu, tmKey(d.record));
                  }
                } catch (x) { /* never in the way */ }
              });
              var wait = e && e.state === 'loading' ? Promise.race([e.done, new Promise(function (res) { setTimeout(res, HM_WAIT); })]) : Promise.resolve();
              return wait.then(function () {
                hltvOnly(d, e);
                if (e && e.state === 'loading') e.done.then(function () { var hv = hltvV3(e); if (hv && d.cs2_card) d.cs2_card.hltv_v3 = hv; });
                keep(d);
                var out = new Response(JSON.stringify(d), {status: r.status, statusText: r.statusText, headers: r.headers});
                try { Object.defineProperty(out, 'json', {value: function () { return Promise.resolve(d); }}); } catch (x) { /* a plain Response */ }
                if (r.scoutAt) out.scoutAt = r.scoutAt;
                return out;
              });
            }, function () { return r; });
          });
        }
      } catch (e) { /* never in the hub's way */ }
      return p;
    };
  }

  /* ---------------------------------------------------------------- HLTV per-map totals (the only source of the CS2 stats here) */
  var HM = {}, HM_ORDER = [];
  /* the board row the server reads the player from: this line's own, or for an extra book's line (Sleeper, Dabble) the same prop's
     Underdog / PrizePicks row from the doc's own book list; null = none (the card then shows no HLTV blocks, never a guess) */
  var MAIN = {underdog: 1, prizepicks: 1};
  function hmUrl(r, doc) {
    if (r.cs2_research_only) return null;
    var book = r.offer.platform, id = r.offer.offer_id;
    if (!MAIN[book]) {
      var d = doc || DOCS[keyOf(r)], b = ((d && d.books) || []).filter(function (x) { return x && MAIN[x.platform] && x.row_id != null; })[0];
      if (!b) return null;
      book = b.platform; id = b.row_id;
    }
    return '/api/upgrade/player-maps?sport=cs2&book=' + encodeURIComponent(book) + '&id=' + encodeURIComponent(id);
  }
  /* {state: 'loading' | 'ok' | 'none' | 'error', doc} for this row; starts the one read when it is not kept yet */
  function hltvMaps(r) {
    if (!r || r.sport !== 'cs2' || !r.offer || !r.offer.offer_id) return null;
    var u = hmUrl(r);
    if (!u) return {state: 'skip'};
    return hmStart(u);
  }
  /* the player-maps address of the card that is open, when u asks for the same player at the same match */
  function hmOwn(u) {
    var head = document.querySelector('#hub-detail > .h-card-head'), m = head && head.__v3Card, r = m && m.rec, book = /[?&]book=([^&]*)/.exec(u), id = /[?&]id=([^&]*)/.exec(u);
    if (!r || r.sport !== 'cs2' || !book || !id) return null;
    var at = decodeURIComponent(book[1]) + '|' + decodeURIComponent(id[1]);
    var q = (m.markets || []).filter(function (x) { return x.offer.platform + '|' + x.offer.offer_id === at; })[0];
    return q && q.player.key === r.player.key && q.player.team === r.player.team && q.event.id === r.event.id ? hmUrl(r, m.doc) : null;
  }
  /* the one read of a player-maps URL (kept; a failed read is tried again after 15 s); e.done settles when it does */
  function hmStart(u) {
    var e = HM[u];
    if (e && !(e.state === 'error' && Date.now() - e.at > 15000)) return e;
    if (!e && SWITCH) {      /* the server's answer is the player's (name, team, match), not the prop's: his other props share it */
      var own = hmOwn(u);
      if (own && own !== u && HM[own] && HM[own].state !== 'error') { HM_ORDER.push(u); return HM[u] = HM[own]; }
    }
    e = HM[u] = {state: 'loading', at: Date.now(), doc: null};
    HM_ORDER.push(u);
    while (HM_ORDER.length > 40) delete HM[HM_ORDER.shift()];
    var f = typeof nativeFetch === 'function' ? cardFetch : window.fetch;
    e.done = f.call(window, u, {credentials: 'same-origin'}).then(function (res) {
      if (!res.ok) throw new Error(String(res.status));
      return res.json();
    }).then(function (d) {
      e.doc = d; e.state = d && d.state === 'ok' ? 'ok' : d && d.state === 'none' ? 'none' : 'error'; e.at = Date.now(); schedule();
    }, function () { e.state = 'error'; e.at = Date.now(); schedule(); });
    return e;
  }
  /* tm-1: the one read of player-series per player (kept by player, so a line change on the same player reads nothing new; a failed
     read is tried again after 15 s). The answer is the player's whole BO3 list: the picks and the line are applied at paint time. */
  var TM = {}, TM_ORDER = [];
  function tmUrl(r) { var u = hmUrl(r); return u ? u.replace('/api/upgrade/player-maps?', '/api/upgrade/player-series?') : null; }
  var tmKey = function (r) { return ['cs2', (r.player && (r.player.key || r.player.name)) || '', (r.player && r.player.team) || ''].join('|'); };
  function tmStart(u, key) {
    var e = TM[key];
    if (e && !(e.state === 'error' && Date.now() - e.at > 15000)) return e;
    e = TM[key] = {state: 'loading', at: Date.now(), doc: null, url: u};
    TM_ORDER.push(key);
    while (TM_ORDER.length > 40) delete TM[TM_ORDER.shift()];
    var f = typeof nativeFetch === 'function' ? cardFetch : window.fetch;
    e.done = f.call(window, u, {credentials: 'same-origin'}).then(function (res) {
      if (!res.ok) throw new Error(String(res.status));
      return res.json();
    }).then(function (d) {
      e.doc = d; e.state = d && (d.state === 'ok' || d.state === 'none') ? d.state : 'error'; e.at = Date.now(); schedule();
    }, function () { e.state = 'error'; e.at = Date.now(); schedule(); });
    return e;
  }
  /* rates from raw totals (null when the denominator is 0 / missing: shown as "—", never 0) */
  var R = {
    kpm: function (t) { return t && t.maps ? t.kills / t.maps : null; },
    kpr: function (t) { return t && t.rounds ? t.kills / t.rounds : null; },
    hs: function (t) { return t && t.hs_kills ? 100 * t.hs / t.hs_kills : null; },
    hpm: function (t) { return t && t.hs_maps ? t.hs / t.hs_maps : null; },
    kd: function (t) { return t && t.deaths ? t.kills / t.deaths : null; },
    dpr: function (t) { return t && t.rounds ? t.deaths / t.rounds : null; },
    rating: function (t) { return t && t.rating_rounds && num(t.rating_x_rounds) ? t.rating_x_rounds / t.rating_rounds : null; },
    adr: function (t) { return t && t.adr_rounds && num(t.adr_x_rounds) ? t.adr_x_rounds / t.adr_rounds : null; },
    kast: function (t) { return t && t.kast_rounds && num(t.kast_x_rounds) ? t.kast_x_rounds / t.kast_rounds : null; }
  };
  var SUMS = ['maps', 'rounds', 'kills', 'deaths', 'hs', 'hs_kills', 'hs_maps', 'rating_x_rounds', 'rating_rounds', 'adr_x_rounds', 'adr_rounds',
    'kast_x_rounds', 'kast_rounds', 'wins', 'decided'];
  /* HLTV-style combine: every total summed (a missing weighted sum stays missing only when every map lacks it) */
  function sumTotals(list) {
    var out = null;
    list.forEach(function (t) {
      if (!t) return;
      if (!out) { out = {}; SUMS.forEach(function (k) { out[k] = null; }); }
      SUMS.forEach(function (k) { if (num(t[k])) out[k] = (out[k] || 0) + t[k]; });
    });
    if (out) SUMS.forEach(function (k) { if (out[k] == null && !/_x_/.test(k)) out[k] = 0; });
    return out;
  }

  /* ---------------------------------------------------------------- number display */
  /* exact half-up rounding of a fraction n/d (d > 0) to dp places, as text */
  function fracText(n, d, dp) {
    var neg = n < 0, a = Math.abs(n), s = Math.pow(10, dp);
    var q = Math.floor((2 * a * s + d) / (2 * d));          /* half up on the exact ratio, integers only */
    var whole = Math.floor(q / s), part = String(q % s);
    while (part.length < dp) part = '0' + part;
    return {neg: neg && q > 0, zero: q === 0, text: dp ? whole + '.' + part : String(whole)};
  }
  var signed = function (f) { return (f.zero ? '' : f.neg ? MINUS : '+') + f.text; };
  var fx = function (v, dp) { return num(v) ? v.toFixed(dp) : '—'; };
  /* a result as it was recorded: whole numbers whole, a half stays a half (32.5 never reads 33) */
  var raw = function (v) { return num(v) ? String(Math.round(v * 100) / 100) : '—'; };
  /* the line as a number; no line (LoL no-line state) is null, never 0 (+null is 0) */
  var lineNum = function (l) { return l == null || l === '' || !num(+l) ? null : +l; };
  /* A detail can be read again without a revision change. Show the check
     for the board offer behind Add and Lines. Keep both receipts intact. */
  function bookAge(o) {
    if (!o || !o.platform_label) return '';
    var head = document.querySelector('#hub-detail > .h-card-head'), model = head && head.__v3Card;
    var row = model && model.row, detail = model && model.doc && model.doc.record;
    var seen = o.seen_at;
    if (row && detail && o === detail.offer && o.revision && detail.event && detail.player && detail.market &&
        sameQuote(row, detail)) seen = row.offer.seen_at;
    var a = !isFinite(Date.parse(seen || '')) ? '' : model && model.offerAge ?
      wordAge(model.offerAge(seen)).replace(/^Just now$/, 'just now') : age(seen);
    return o.platform_label + (a ? ' · checked ' + a : '');
  }
  function delta(d, dp, unit) {
    if (!num(d)) return '';
    var r = Math.round(Math.abs(d) * Math.pow(10, dp));
    return (r === 0 ? '' : d < 0 ? MINUS : '+') + (r / Math.pow(10, dp)).toFixed(dp) + (unit || '');
  }
  /* good / near / poor against a stated baseline (value colours only on the delta) */
  function tone(d, base, invert, abs) {
    if (!num(d)) return '';
    var lim = abs != null ? abs : Math.abs(base || 1) * 0.02;
    if (Math.abs(d) < lim) return 'near';
    return (d > 0) !== !!invert ? 'good' : 'poor';
  }
  function age(iso) {
    var t = Date.parse(iso || '');
    if (!isFinite(t)) return '';
    var m = Math.max(1, Math.round((Date.now() - t) / 60000));
    return m < 120 ? m + ' min ago' : Math.round(m / 60) + ' h ago';
  }
  function dateText(iso) {
    var d = new Date(iso || '');
    if (isNaN(d)) return '';
    /* one absolute time on the card, with its zone (the match strip carries the countdown) */
    try { return d.toLocaleString([], {weekday: 'short', day: 'numeric', month: 'short', hour: 'numeric', minute: '2-digit', timeZoneName: 'short'}); }
    catch (e) { return d.toLocaleString(); }
  }
  /* maps in the prop's period: "Maps 1-2" -> 2, "Map 1" -> 1, "Maps 1-3" -> 3; null when the label says nothing definite */
  function periodMaps(label) {
    var m = /maps?\s*(\d)\s*(?:[-–]\s*(\d))?/i.exec(String(label || ''));
    if (!m) return null;
    return m[2] ? (+m[2] - +m[1] + 1) : 1;
  }
  var mapKey = function (s) { return String(s || '').toLowerCase().replace(/^de_/, '').replace(/[^a-z0-9]/g, ''); };

  /* ---------------------------------------------------------------- state kept across the hub's repaints */
  var SEL = {};          /* record key -> picked map names (in pick order), the member's own choice */
  var CHOSEN = {};       /* record key -> true once the member changed the picks (the default no longer applies) */
  var last = {id: null, tab: null, top: 0};

  /* ---------------------------------------------------------------- the doc for what is on screen */
  function current() {
    var box = document.getElementById('hub-detail');
    if (!box || !box.dataset.id) return null;
    var head = box.querySelector(':scope > .h-card-head');
    var d = head && head.__v3Card ? head.__v3Card.doc : DOCS[box.dataset.id];
    if (!d) return {box: box, doc: null};
    var sel = document.getElementById('hub-card-line'), opt = sel && sel.options[sel.selectedIndex];
    /* the select's option names the line as a whole token ("Underdog 2.5"): "2.5" must not match "12.5" */
    if (!(SWITCH && keyOf(d.record) === box.dataset.id) && opt && d.record.offer.line != null && (' ' + opt.textContent.replace(/\s+/g, ' ') + ' ').indexOf(' ' + String(d.record.offer.line) + ' ') < 0) return {box: box, doc: null};
    return {box: box, doc: d};
  }
  // An offer can include extra time or a shorter period than its saved games.
  // History stays visible, but these games cannot speak for the offered line.
  // A soccer match without extra time ends with regulation time: the server says so (settles_line), the page never guesses it.
  function samePeriod3(r, doc) {
    var p = r.market && r.market.period;
    var ok = function (h) { return !h || !h.scope || h.scope === p || r.sport === 'soccer' && p === 'full_game' && h.scope === 'regulation' && h.settles_line === true; };
    return ok(doc && doc.history) && ok(r.history);
  }
  function series(doc) { return ((doc && doc.history && doc.history.series) || []).filter(function (g) { return g && num(g.value); }); }
  function ctxVal(doc, label) {
    var rows = (doc && doc.context && doc.context.rows) || [];
    for (var i = 0; i < rows.length; i++) if (rows[i] && rows[i].label === label && rows[i].value != null && rows[i].value !== '') return rows[i].value;
    return null;
  }
  /* what the hub's own decision strip says now (mirrored, never recomputed) */
  function strip() {
    var dec = document.getElementById('hub-decision');
    if (!dec) return null;
    var pressed = dec.querySelector('.h-side-toggle [aria-pressed="true"]');
    var ch = dec.querySelector('.h-dec-chance > b'), pick = dec.querySelector('.h-dec-pick'), stake = dec.querySelector('.h-dec-stake');
    var proj = dec.querySelector('.h-dec-proj b'), below = dec.querySelector('.h-below');
    /* the side's word from the button's own id (its text also carries the v3 line + Grader dot) */
    var sid = pressed ? (pressed.getAttribute('data-id') || '') : '';
    return {side: sid === 'over' ? 'Over' : sid === 'under' ? 'Under' : pressed ? pressed.textContent.trim() : '', chance: ch ? ch.textContent.trim() : '', pick: pick ? pick.innerHTML : '',
      stake: stake ? stake.textContent.trim() : '', proj: proj ? proj.textContent.trim() : '', below: below ? below.outerHTML : ''};
  }

  /* ---------------------------------------------------------------- to-1 (owner 2026-12-16): each team's match odds in the banner.
     One small shared answer per sport ({board event id: prices}, team_odds.py), re-read at most once a minute while a card is open.
     A price shows only while it is current and the match has not started (the server's clock); no price = nothing is said. Display only. */
  var TO = {}, TO_SPORTS = {cs2: 1, lol: 1, nba: 1, nfl: 1, soccer: 1, tennis: 1, dota: 1, valorant: 1, cod: 1, nhl: 1, cbb: 1, cfb: 1, mlb: 1, wnba: 1};
  var toExpiry = 0, toPaused = false, toEnded = false;
  /* A phone can ask for the odds of several sports at once from the visible rows,
     held cards and research. Share one background read. A tapped card can go
     straight through alongside it, picking up any callers already waiting. */
  var toQueue = new Map();
  function toNext() {
    if (toPaused || document.hidden || !toQueue.size) return;
    var open = toOpen();
    while (toQueue.size) {
      var sport = toQueue.has(open) ? open : toQueue.keys().next().value, e = TO[sport];
      /* A board request can still be waiting here after it left the research queue. */
      if (sport === open || !e.wanted || e.wanted()) return toLoad(sport, e.wanted);
      toQueue.get(sport)(null);
      toQueue.delete(sport);
      e.waiting = e.wanted = null;
    }
  }
  function toClear() {
    toPaused = true;
    toQueue.forEach(function (resolve) { resolve(null); });
    toQueue.clear();
    clearTimeout(toExpiry);
    Object.keys(TO).forEach(function (sport) {
      var e = TO[sport];
      clearTimeout(e.timer);
      e.doc = null; e.error = {status: 401};
      delete TO[sport];
    });
    if (V.teamPrices.clear) V.teamPrices.clear();
    schedule();
  }
  function toOpen() {
    var box = document.getElementById('hub-detail');
    return box && box.dataset.id && !document.hidden && box.getClientRects().length ? box.dataset.id.split('|')[0] : '';
  }
  function toRetry(sport, e) {
    clearTimeout(e.timer);
    e.timer = setTimeout(function () {
      if (e.due > Date.now()) return toRetry(sport, e);
      if (document.hidden || !e.error || e.busy) return;
      if (toOpen() === sport) toLoad(sport);
      else if (V.teamPrices.retry) V.teamPrices.retry(sport);
    }, Math.min(2147483600, Math.max(0, e.due - Date.now())));
  }
  function toLoad(sport, wanted) {
    if (toPaused || !TO_SPORTS[sport] || !window.scoutTeamRead) return Promise.resolve(null);
    var e = TO[sport] || (TO[sport] = {at: 0, served: 0, due: 0, misses: 0, doc: null});
    if (e.busy) return e.busy;
    if (Date.now() < e.due || document.hidden) return Promise.resolve(e);
    var running = Object.keys(TO).filter(function (s) { return TO[s].busy; }).length;
    if (running && (running > 1 || toOpen() !== sport)) {
      if (!e.waiting || !wanted) e.wanted = wanted;
      if (!e.waiting) e.waiting = new Promise(function (resolve) { toQueue.set(sport, resolve); });
      return e.waiting;
    }
    clearTimeout(e.timer);
    e.busy = window.scoutTeamRead(sport).then(function (answer) {
      if (TO[sport] !== e) return;
      var d = answer.doc;
      if (!d || d.sport !== sport || !d.events || typeof d.events !== 'object' || Array.isArray(d.events)) throw new Error('Invalid team prices');
      e.doc = d; e.at = answer.at; e.served = answer.served;
      e.error = null; e.misses = e.pendingReads = 0; e.due = Date.now() + 60000;
    }).catch(function (err) {
      if (TO[sport] !== e) return;
      e.error = err; e.due = Date.now() + 60000;
      if (err.status === 401 || err.status === 403 || err.status === 404) {
        e.doc = null; e.due = err.status === 404 ? Date.now() + 300000 : Infinity;
      } else if (err.status === 202 && err.doc && err.doc.sport === sport && err.doc.warming === true) {
        // Give the next league its turn immediately. Only a visible card or
        // board still using this sport can ask again. No failed-price penalty.
        e.pendingReads = (e.pendingReads || 0) + 1;
        e.due = Math.max(err.retryAt || 0, Date.now() + Math.min(15000, 2000 * Math.pow(2, e.pendingReads - 1))) + Math.random() * 400;
        toRetry(sport, e);
      } else if (err.status === 503 || err.status === 429 || err.name === 'AbortError') {
        if (++e.misses <= 3) {
          e.due = Math.max(err.retryAt || 0, Date.now() + 4000 * Math.pow(2, e.misses - 1) + Math.random() * 500);
          toRetry(sport, e);
        } else e.due = Math.max(e.due, err.retryAt || 0);
      }
    }).then(function () {
      if (TO[sport] !== e) return null;
      e.busy = null;
      toNext();
      if (toOpen() === sport) schedule();
      if (V.teamPrices.changed) V.teamPrices.changed(sport, e);
      return e;
    });
    if (e.waiting) {
      toQueue.get(sport)(e.busy);
      toQueue.delete(sport);
      e.waiting = e.wanted = null;
    }
    return e.busy;
  }
  V.teamPrices = {
    read: function (sport, wanted) { return toLoad(sport, wanted).then(function (e) {
      if (!e && wanted) return null;    /* abandoned before dispatch, no failed read or cooldown */
      if (!e || e !== TO[sport] || e.error || !e.doc) throw (e && e.error) || new Error('No team prices');
      return e.doc;
    }); },
    /* A card can join a request already passed on by the research queue.
       Retain the existing promise without starting a duplicate read. */
    retain: function (sport) {
      var e = TO[sport];
      if (e && e.waiting) e.wanted = null;
    },
    stop: function () { toEnded = true; toClear(); },
    paused: function () { return toPaused; },
    get: function (sport) { return TO[sport]; }
  };
  function toText(kind, v) {
    if (!num(v)) return '';
    if (kind === 'chance') {
      if (v > .99 || v < .01) return v > .99 ? '>99%' : '<1%';
      // A half-point midpoint such as 40.5% has a 59.5% complement. Show the
      // half rather than round both up. Independent contracts keep their own prices.
      var tenths = Math.round(v * 1000);
      if (tenths % 10 === 5 && Math.abs(tenths / 1000 - v) < 1e-9) return (tenths / 10) + '%';
      return Math.round(v * 100) + '%';
    }
    var dec = kind === 'decimal' ? v : v > 0 ? 1 + v / 100 : 1 - 100 / v;
    if (dec <= 1) return '';
    if (window.GraderOddsFormat && window.GraderOddsFormat() === 'decimal') return dec.toFixed(2);
    var a = kind === 'american' ? Math.round(v) : dec >= 2 ? Math.round((dec - 1) * 100) : -Math.round(100 / (dec - 1));
    return (a > 0 ? '+' : MINUS) + Math.abs(a);
  }
  /* -> {a: the player's team, b: the opponent, draw, src, age (min)} or null */
  function teamOdds(r) {
    var e = TO[r.sport], o = e && e.doc && e.doc.events && e.doc.events[r.event && r.event.id];
    if (!o || !Array.isArray(o.teams) || o.teams.length !== 2 || !Array.isArray(o.prices) || o.prices.length !== 2) return null;
    if (Array.isArray(r.event.teams) && r.event.teams.length === 2 && !o.teams.every(function (t) { return r.event.teams.indexOf(t) >= 0; })) return null;
    var now = e.served + (Date.now() - e.at), end = Date.parse(o.expires_at);
    if (r.event.start_utc) end = Math.min(end, Date.parse(r.event.start_utc));
    if (r.event.lock_utc) end = Math.min(end, Date.parse(r.event.lock_utc));
    if (!(Date.parse(o.seen_at) <= now + 5000 && now < end) || r.event.status === 'started') return null;
    if (window.ScoutMetrics && !window.ScoutMetrics.price(o, now)) return null;
    var low = function (s) { return String(s || '').trim().toLowerCase(); };
    var team = low(r.player.team || (r.sport === 'tennis' ? r.player.name : '')), i = low(o.teams[0]) === team ? 0 : low(o.teams[1]) === team ? 1 : -1;
    if (i < 0 || low(o.teams[0]) === low(o.teams[1])) return null;
    var a = toText(o.kind, o.prices[i]), b = toText(o.kind, o.prices[1 - i]);
    if (!a || !b) return null;
    clearTimeout(toExpiry);
    toExpiry = setTimeout(schedule, Math.min(2147483600, end - now + 1));
    return {a: a, b: b, draw: o.draw == null ? '' : toText(o.kind, o.draw), chance: o.kind === 'chance', src: o.source,
      age: Math.max(0, Math.round((now - Date.parse(o.seen_at)) / 60000))};
  }
  function toPrice(t, team, chance) {
    return '<span class="v3p-odds" aria-label="' + esc(team + (chance ? ' market win chance ' : ' match odds ') + t) + '"><span class="sc-num">' + esc(t) + '</span></span>';
  }
  function toSrc(o) {
    var ago = o.age < 1 ? 'just now' : o.age < 60 ? o.age + ' min ago' : Math.round(o.age / 60) + ' h ago';
    return '<small class="v3p-odds-src">' + (o.draw ? '<span>Draw ' + esc(o.draw) + '</span> ' : '') + '<span>' + esc(o.src) + '</span> ' + (o.chance ? '<span>win chance</span> ' : '') + '<span>' + ago + '</span></small>';
  }
  function toResume() {
    if (toPaused) return;
    var sport = toOpen();
    if (!TO_SPORTS[sport]) return;
    toLoad(sport); schedule();
  }
  setInterval(toResume, 30000);
  function toForeground() {
    if (document.hidden) return;
    toResume();
    toNext();
    if (V.teamPrices.retry) Object.keys(TO).forEach(function (sport) {
      var e = TO[sport];
      if (e.error && e.misses && !e.busy && e.due <= Date.now()) V.teamPrices.retry(sport);
    });
  }
  document.addEventListener('visibilitychange', toForeground);
  window.addEventListener('online', toForeground);
  document.addEventListener('scout:session-ended', V.teamPrices.stop);
  document.addEventListener('scout:account-changed', V.teamPrices.stop);
  window.addEventListener('pagehide', toClear);
  window.addEventListener('pageshow', function (ev) {
    if (ev.persisted && !toEnded) { toPaused = false; toForeground(); }
  });

  /* ---------------------------------------------------------------- the lead: match strip, meta, stat grid, pick summary */
  function rankHtml(rk) {
    if (!rk || !num(rk.rank)) return '';
    var ch = num(rk.change) && rk.change ? '<i class="v3p-rk ' + (rk.change > 0 ? 'is-up' : 'is-down') + '" title="' + (rk.change > 0 ? 'Up ' : 'Down ') + Math.abs(rk.change) + ' in 4 weeks">' + (rk.change > 0 ? '▲' : '▼') + Math.abs(rk.change) + '</i>' : '';
    return '<span>VRS #<span class="sc-num">' + esc(rk.rank) + '</span>' + ch + '</span>';
  }
  function matchHtml(r, doc) {
    var c = doc && doc.cs2_card, hc = (c && c.context) || {}, bo = r.event.best_of || (c && c.match && c.match.bo);
    var cd = document.querySelector('#hub-detail .h-card-head .h-countdown');
    var cdText = cd ? cd.textContent : '';
    var team = r.player.team || (r.sport === 'tennis' ? r.player.name || '' : ''), opp = oppOf(r);   /* tennis: the player is the side */
    if (!team && !opp) return '';
    var to = teamOdds(r);
    var toWait = !to && window.scoutPolish0101 !== false && TO_SPORTS[r.sport] && window.scoutTeamRead
      && r.event.status !== 'started' && (!TO[r.sport] || TO[r.sport].busy || (!TO[r.sport].doc && !TO[r.sport].error));
    var mark = function (name) {
      if (!L3 || !name) return '';
      var words = String(name).trim().split(/\s+/).slice(0, 2);
      if (part('crest')) {                         /* two letters for every side: "Everton FC" EV, "GSW" GS, "Aston Villa" AV */
        words = String(name).trim().split(/\s+/).filter(function (w, i, all) { return all.length < 2 || !/^(a?fc|cf|sc|ac|as|ssc|fk|sv|cd|ud|rc)$/i.test(w); });
        words = words.length > 1 ? words.slice(0, 2) : Array.from(words[0] || String(name).trim()).slice(0, 2);
      }
      var initials = words.map(function (w) { return Array.from(w)[0] || ''; }).join('').toUpperCase();
      return '<span class="mp-club" aria-hidden="true">' + esc(initials) + '</span>';
    };
    var toHold = toWait ? '<span class="v3p-odds-hold" aria-hidden="true">&nbsp;</span>' : '';
    return '<div class="sc-matchup v3p-match" role="group" aria-label="Match">'
      + '<div class="sc-matchup__team sc-matchup__team--a">' + mark(team) + '<b>' + esc(team || '—') + '</b>' + (r.sport === 'cs2' ? rankHtml(hc.ranking) : '') + (to ? toPrice(to.a, team, to.chance) : toHold) + '</div>'
      + '<div class="sc-matchup__clock">' + (cdText ? '<span class="sc-live-dot"></span>' + (/^in /i.test(cdText) ? 'Starts ' : '') + '<b><span class="h-countdown" data-start="' + esc(r.event.start_utc || '') + '">' + esc(cdText) + '</span></b>' : '') + (bo ? '<small>Best of ' + esc(bo) + '</small>' : '') + (to ? toSrc(to) : toWait ? '<small class="v3p-odds-wait" aria-hidden="true"><span>&nbsp;</span><span>&nbsp;</span></small>' : '') + '</div>'
      + '<div class="sc-matchup__team sc-matchup__team--b">' + mark(opp) + '<b>' + esc(opp || '—') + '</b>' + (r.sport === 'cs2' ? rankHtml(hc.opp_ranking) : '') + (to ? toPrice(to.b, opp, to.chance) : toHold) + '</div></div>';
  }
  /* qa 1120: the feeds' competition codes as members read them. Soccer: the ESPN league slugs the expansion feed stores
     (sports/expansion_offers.PP_SOCCER_LEAGUES + the other leagues it reads); an unknown slug stays as it is. Tennis: 'atp_challenger'
     -> 'ATP Challenger', 'wta125' -> 'WTA 125'. A competition that only repeats the sport chip ('NBA' beside the NBA chip) is not
     printed twice. */
  var LEAGUE = {'eng.1': 'Premier League', 'esp.1': 'La Liga', 'ger.1': 'Bundesliga', 'ita.1': 'Serie A', 'fra.1': 'Ligue 1', 'usa.1': 'MLS',
    'mex.1': 'Liga MX', 'uefa.champions': 'Champions League', 'uefa.europa': 'Europa League', 'ned.1': 'Eredivisie', 'por.1': 'Primeira Liga',
    'sco.1': 'Scottish Premiership', 'aus.1': 'A-League Men', 'bra.1': 'Brasileirão', 'ksa.1': 'Saudi Pro League'};
  function compText(r, comp) {
    comp = String(comp || '').replace(/undefined$/, '').trim();        /* HLTV itself prints "European Pro League Series 10undefined" */
    if (!comp || comp.toLowerCase() === String(r.sport || '').toLowerCase()) return '';   /* qa-boards-1210 (boards-10): a raw sport key ('dota') is no competition name */
    if (r.sport === 'soccer' && LEAGUE[comp.toLowerCase()]) return LEAGUE[comp.toLowerCase()];
    if (/^(atp|wta|itf)/i.test(comp) && /^[a-z0-9_ ]+$/i.test(comp)) {
      return comp.replace(/_/g, ' ').replace(/^(atp|wta|itf)(?:\s*(\d+))?/i, function (a, t, n) { return t.toUpperCase() + (n ? ' ' + n : ''); })
        .replace(/ ([a-z])/g, function (a, c) { return ' ' + c.toUpperCase(); });
    }
    if (/^(ufc|nba|nfl|mls)(?![a-z])/.test(comp)) comp = comp.replace(/^[a-z]+/, function (w) { return w.toUpperCase(); });
    return comp.toLowerCase() === String(SPORT[r.sport] || r.sport).toLowerCase() ? '' : comp;
  }
  /* the opponent: the record's own, else (soccer feeds leave it empty) the other side of the event label, by exact name only */
  function oppOf(r) {
    var opp = String((r.player && r.player.opponent) || '').trim(), team = String((r.player && r.player.team) || '').trim();
    if (opp || !team) return opp;
    var parts = String((r.event && r.event.label) || '').split(/\s+(?:·|vs\.?|v|@)\s+/).map(function (x) { return x.trim(); }).filter(Boolean);
    if (parts.length === 2 && (parts[0] === team) !== (parts[1] === team)) return parts[0] === team ? parts[1] : parts[0];
    return '';
  }
  function metaHtml(r, doc) {
    var c = doc && doc.cs2_card, env = c && c.environment, comp = compText(r, r.event.competition || r.event.competition_label || (c && c.match && c.match.event) || '');
    var tw = env && env.tonight === 'lan' ? 'LAN' : env && env.tonight === 'online' ? 'online' : '';
    var when = dateText(r.event.start_utc);
    return '<p class="v3p-meta"><span class="sc-chip">' + esc(SPORT[r.sport] || r.sport) + '</span>'
      + (comp || tw ? '<span class="sc-muted">' + esc(comp) + (comp && tw ? ', ' : '') + esc(tw) + '</span>' : '')
      + (when ? '<b>' + esc(when) + '</b>' : '') + '</p>';
  }
  /* qa 1120: the delta's arrow follows its sign, its colour follows good / poor for Grader's side (an Under pick's −0.1 is good: green,
     pointing down; it was a green up arrow beside a minus) */
  var dir = function (d) { var c = String(d || '').charAt(0); return c === MINUS ? 'v3p-dn' : c === '+' ? 'v3p-up' : ''; };
  function statRow(label, value, d, t) {
    return '<div class="sc-stat' + (t ? ' is-' + t : '') + '"><dt>' + esc(label) + '</dt><dd><b>' + value + '</b>' + (d ? '<i class="' + dir(d) + '">' + d + '</i>' : '') + '</dd></div>';
  }
  /* a read that is still running or failed is never shown as "—" (that means HLTV has no data): a quiet line, then a retry */
  function hmState(e) {
    if (!e || e.state === 'loading') return '<div class="sc-skel v3p-hm-state" role="status" aria-busy="true" data-v3p-hm="loading"><span class="sc-sr">Loading</span>'
      + '<div class="sc-skrow"><span class="sc-sk" style="width:70%"></span><span class="sc-sk"></span><span class="sc-sk"></span><span class="sc-sk"></span></div>'
      + '<div class="sc-skrow"><span class="sc-sk" style="width:55%"></span><span class="sc-sk"></span><span class="sc-sk"></span><span class="sc-sk"></span></div></div>';
    return '<div class="sc-errbox v3p-hm-state" role="alert" data-v3p-hm="error">' + (V.ICON.alert || '') + '<p>HLTV stats did not load.</p>'
      + '<button type="button" class="sc-btn" data-v3p="hm-retry">Try again</button></div>';
  }
  var isHsProp = function (r) { return r.market.stat === 'hs' || /head/i.test(r.market.stat_label || ''); };
  function cs2Grid(r, doc) {
    var e = hltvMaps(r);
    if (e && e.state === 'skip') return '';
    if (!e || e.state === 'loading' || e.state === 'error') return '<div class="sc-statgrid v3p-grid">' + hmState(e) + '</div>';
    var w = (e.doc && e.doc.windows) || {}, t12 = (w['12m'] || {}).overall, t3 = (w['3m'] || {}).overall;
    var line = r.offer.line, k = periodMaps(r.market.period_label), pace = num(line) && k ? line / k : null;
    var isHs = isHsProp(r), inv = r.scout && r.scout.side === 'under';
    var kpm = R.kpm(t12), hpm = R.hpm(t12), kd = R.kd(t12), rt = R.rating(t12), hs = R.hs(t12), kpr = R.kpr(t12), dpr = R.dpr(t12);
    var hs3 = R.hs(t3), kpr3 = R.kpr(t3);
    var dk = !isHs && pace != null && num(kpm) ? kpm - pace : null, dhp = isHs && pace != null && num(hpm) ? hpm - pace : null;
    var dh = num(hs3) && num(hs) ? hs3 - hs : null, dkp = num(kpr3) && num(kpr) ? kpr3 - kpr : null;
    var left = [statRow('Maps', t12 ? esc(t12.maps) : '—', '', ''),
      statRow('Kills/map', fx(kpm, 1), delta(dk, 2), tone(dk, pace, inv)),
      statRow('K/D', fx(kd, 2), num(kd) ? delta(kd - 1, 2) : '', num(kd) ? tone(kd - 1, 1) : ''),
      statRow('Rating', fx(rt, 2), num(rt) ? delta(rt - 1, 2) : '', num(rt) ? tone(rt - 1, 1) : '')];
    var right = [statRow('HS%', num(hs) ? fx(hs, 1) + '%' : '—', delta(dh, 1, ' pt'), tone(dh, 0, false, 1.5)),
      statRow('HS/map', fx(hpm, 1), delta(dhp, 2), tone(dhp, pace, inv)),
      statRow('KPR', fx(kpr, 2), delta(dkp, 2), tone(dkp, kpr)),
      statRow('Deaths/round', fx(dpr, 2), '', '')];
    var legend = ['HLTV, last 12 months, every map' + (t12 ? '' : ': no maps')];
    if (num(dh) || num(dkp)) legend.push('KPR, HS% change: last 3 mo vs 12 mo');
    if (pace != null && (num(dk) || num(dhp))) legend.push((isHs ? 'HS/map' : 'Kills/map') + ' vs line pace ' + fracText(Math.round(line * 2), 2 * k, 2).text);
    if (num(kd) || num(rt)) legend.push('K/D, rating vs 1.00');
    return '<div class="sc-statgrid v3p-grid" data-v3p-src="hltv"><dl>' + left.join('') + '</dl><dl>' + right.join('') + '</dl>'
      + '<p class="sc-statgrid__legend">' + esc(legend.join(' · ')) + '</p></div>';
  }
  /* ar-1130 (finding D): what a card's history list holds, in the list's own unit. CS2, LoL and Dota list one total per series (the
     line's maps of each series), tennis one value per match, the other sports one per game. */
  function unitOf(r, n) {
    var many = r && /^(cs2|lol|dota|val|valorant|cod)$/.test(r.sport) ? 'series' : r && (r.sport === 'tennis' || r.sport === 'soccer') ? 'matches' : 'games';
    return n === 1 ? {series: 'series', matches: 'match', games: 'game'}[many] : many;
  }
  /* a window label with its real count: "Average L20" over 16 results reads "Average L20 · 16 games" (never a bare L20) */
  function winLabel(r, label, size, n) { return n < size ? label + ' · ' + n + ' ' + unitOf(r, n) : label; }
  /* the printed name of the prop (web/upgrade-cards.js statName): one name per sport, stat and period */
  function statOf3(r) { var ui = window.scoutNames; return String((ui && ui.statName ? ui.statName(r) : r.market.stat_label) || ''); }
  /* counts at 0.5 are mostly 0 and 1, in any sport: with one decimal 0.05 reads 0.1 and its gap to the line does not add up */
  function lowCount(r) { return lineNum(r.offer.line) === 0.5 ? 2 : 1; }
  function genericGrid(r, doc, study) {
    var all = series(doc), dp = lowCount(r), line = samePeriod3(r, doc) ? lineNum(r.offer.line) : null, inv = r.scout && r.scout.side === 'under';
    if (!all.length) return '';
    /* the same games as the Results tab, as many as this card lists */
    if (study && study.comparable && study.researchState === 'ready' && study.rows && study.rows.length >= all.length) all = study.rows.filter(function (g) { return num(g.value); }).slice(0, all.length);
    var avg = function (n) { var w = all.slice(0, n); return w.length ? w.reduce(function (a, g) { return a + g.value; }, 0) / w.length : null; };
    var w10 = all.slice(0, 10).map(function (g) { return g.value; }).sort(function (a, b) { return a - b; }), mid = Math.floor(w10.length / 2);
    var med = w10.length ? (w10.length % 2 ? w10[mid] : (w10[mid - 1] + w10[mid]) / 2) : null;
    var vs = function (v) { return num(v) && num(line) ? v - line : null; };
    var row = function (label, v, size) { var n = Math.min(size, all.length); return n ? statRow(winLabel(r, label, size, n), fx(v, dp), delta(vs(v), dp), tone(vs(v), line, inv)) : ''; };
    var left = [statRow('Recent ' + unitOf(r, 2) + ' shown', esc(all.length), '', ''), row('Average L5', avg(5), 5), row('Average L10', avg(10), 10)];
    var right = [row('Median L10', med, 10), all.length > 10 ? row('Average L20', avg(20), 20) : '', w10.length ? statRow(winLabel(r, 'Range L10', 10, w10.length), raw(w10[0]) + '–' + raw(w10[w10.length - 1]), '', '') : ''];
    /* soccer full-match lines: the history is regulation time (history.scope_label), never labelled with the line's own period */
    var rh = doc.history && doc.history.scope && doc.history.scope !== r.market.period ? doc.history : r.history || {};
    var kept = r.history || {}, scope = samePeriod3(r, doc) && (!rh.scope || rh.scope === r.market.period) ? r.market.period_label
      : rh.scope_label || (kept.scope === rh.scope && kept.scope_label) || String(rh.scope || '').replace(/_/g, ' ');
    return '<div class="sc-statgrid v3p-grid"><dl>' + left.join('') + '</dl><dl>' + right.join('') + '</dl>'
      + '<p class="sc-statgrid__legend">' + esc('Past results' + ([statOf3(r), scope].filter(Boolean).length ? ', ' + [statOf3(r), scope].filter(Boolean).join(' · ') : '') + (num(line) ? '; averages and median vs the line ' + line : '')) + '</p></div>';
  }
  /* ar-1130 (finding D): the card's sample, each count under its own name. Shown = the list on this card (newest first); matching =
     every completed result of this exact stat and period that the card's read holds, counted from the date that read starts
     (server: history.matching); model sample = the forecast's own count, only when that block belongs to this record (the same
     rule as "Behind the grade", web/upgrade-cards.js); latest = the newest result shown. A field the doc does not carry is left
     out, never guessed. */
  var near = function (a, b) { return (a == null && b == null) || (num(a) && num(b) && Math.abs(a - b) < 1e-9); };
  function modelSample(r, doc) {
    var g = doc && doc.grade_inputs, sc = r.scout || {}, side = sc.side === 'over' || sc.side === 'under' ? sc.side : null;
    if (g && g.sample && num(g.sample.n)) {
      return sameBlock(r, g) ? {n: g.sample.n, unit: g.sample.unit || unitOf(r, g.sample.n)} : null;
    }
    var f = doc && doc.forecast;
    if ((r.sport === 'soccer' || r.sport === 'tennis') && f && num(f.sample) && f.side === side && near(lineNum(f.line), lineNum(r.offer.line))) {
      return {n: f.sample, unit: unitOf(r, f.sample)};
    }
    return null;
  }
  var ymd = function (s) { var m = /^(\d{4})-(\d\d)-(\d\d)/.exec(String(s || '')); return m ? m[0] : ''; };
  /* the one way a card writes a day: "Dec 24", with its year only when that is not this year ("Nov 23, 2025") */
  var niceDate = function (s) { var y = ymd(s), d = shortDate(y); return !d ? '' : +y.slice(0, 4) === new Date().getFullYear() ? d : d + ', ' + y.slice(0, 4); };
  /* audit-cards-1210: a card whose newest result is more than 30 days old says how far its history reaches ("History through Sep 1,
     2026"), on every sport's card, so a few old matches never read as a current L10. '' when the history is recent or empty. */
  var STALE_DAYS = 30;
  function historyThrough(doc) {
    var d = '';
    series(doc).forEach(function (g) { var y = ymd(g.date); if (y > d) d = y; });
    var t = d ? Date.parse(d + 'T00:00:00Z') : NaN;
    if (!isFinite(t) || (Date.now() - t) / 86400000 <= STALE_DAYS) return '';
    return 'History through ' + shortDate(d) + ', ' + d.slice(0, 4);
  }
  /* What stands behind that date: the newest map the same card knows (its Rest tile counts from it), never a second opinion. Dec 24,
     2026: a headshot list ended Oct 29 with "No newer result on file" beside "Rest 1d", because HLTV's headshot counts of the maps
     of Dec 23 had not been read yet. */
  function afterThrough(r, doc, rows) {
    var c = (doc && doc.cs2_card) || {}, v = c.hltv_v3 || {}, a = ymd(v.newest), b = ymd(c.hltv && c.hltv.newest_map), n = a > b ? a : b, d = '';
    (rows || series(doc)).forEach(function (g) { var y = ymd(g.date); if (y > d) d = y; });
    if (!n || n <= d) return 'No newer result on file.';
    /* "no headshot count" only when HLTV's maps themselves say so: newestHs is known (the key is there) and older than that same map.
       A single-map match with its count, or a day only the other source knows, is simply not in this list. */
    var noCount = isHsProp(r) && n === a && v.newestHs !== undefined && ymd(v.newestHs) < n;
    return 'Last map played ' + shortDate(n) + ', ' + n.slice(0, 4) + (noCount ? ': no headshot count on file.' : ': not in this list.');
  }
  function sampleInfo(r, doc) {
    var all = series(doc), h = (doc && doc.history) || {}, m = h.matching, out = {shown: all.length};
    if (all.length) { out.latest = ymd(all[0].date); out.first = ymd(all[all.length - 1].date); }
    if (m && num(m.n) && m.n >= all.length && ymd(m.since)) out.matching = {n: m.n, since: ymd(m.since)};
    out.model = modelSample(r, doc);
    return out;
  }
  /* model inputs vs context: the "Behind the grade" factors (card_grade_inputs.py), counted only when that block belongs to this
     record; live = in the forecast, the rest are shown for context at weight 0 */
  function inputsOf(r, doc) {
    var g = doc && doc.grade_inputs;
    if (!g || !Array.isArray(g.factors) || !g.factors.length || !sameBlock(r, g)) return null;
    var used = g.factors.filter(function (f) { return f && f.live === true; }).length;
    return {used: used, context: g.factors.length - used};
  }
  function sameBlock(r, g) {
    var sc = r.scout || {}, side = sc.side === 'over' || sc.side === 'under' ? sc.side : null;
    /* pb-2: an excl_push record's grade inputs state the printed chance (scout.shown), as upgrade-cards.js panels() */
    var d = sc.shown && sc.shown.basis === 'excl_push' && typeof sc.shown.p_side === 'number' ? sc.shown : sc;
    return (g.side || null) === side && near(g.chance, side ? d.p_side : null) && near(g.projection, sc.projection) && near(g.line, lineNum(r.offer.line));
  }
  /* audit-cards-1231: the chance is withheld because the model read none of this player's results. Then no estimate is described
     and no sample of 0 is counted; the reason above says it once. */
  function ownNone(r) {
    var sc = (r && r.scout) || {};
    return !!(sc.chance_withheld || sc.p_side == null && !sc.side) && /used none of this player/i.test([(sc.validation || {}).detail, (sc.hold || {}).reason].join(' '));
  }
  V.researchNote = function (r, note) { return ownNone(r) ? String(note || '').replace(/\s*The estimate uses[^.]*\./g, '').trim() : note; };
  var SCOPE_NOTE = {cs2: 'Each series counts once: the total of the line’s maps.', lol: 'Each series counts once: the total of the line’s games.',
    tennis: 'Retired, walkover, abandoned and defaulted matches are left out.', soccer: 'Matches the player did not play are left out; a substitute who came on counts.',
    nba: 'Games the player did not play are left out.', nfl: 'Games the player did not play are left out.'};
  function summaryHtml(r, doc) {
    if (!doc) return '';
    var s = sampleInfo(r, doc);
    if (ownNone(r)) s.model = null;
    var cells = [], h = doc.history || {}, f = doc.forecast || {};
    var cell = function (k, label, v, sub) { return '<div data-v3p-sum="' + k + '"><dt>' + esc(label) + '</dt><dd><b class="sc-num">' + esc(v) + '</b>' + (sub ? '<small>' + esc(sub) + '</small>' : '') + '</dd></div>'; };
    if (s.shown) {
      var every = s.matching && s.matching.n === s.shown;
      cells.push(cell('shown', 'Recent ' + unitOf(r, 2) + ' shown', s.shown, every ? 'Every result of this stat since ' + niceDate(s.matching.since) : s.first ? 'Since ' + niceDate(s.first) : ''));
      if (s.matching && !every) cells.push(cell('matching', 'Matching ' + unitOf(r, 2), s.matching.n, 'Same stat and period since ' + niceDate(s.matching.since)));
    }
    var fAt = f.logged_at || f.made_at || (r.scout && r.scout.forecast_at);
    /* fc-confirm-1204: the forecast's made time, and the last run that re-made it from the same inputs (when later) */
    var cAt = f.confirmed_at || (r.scout && r.scout.confirmed_at), reAt = cAt && Date.parse(cAt) > Date.parse(fAt || '') ? age(cAt) : '';
    if (s.model) cells.push(cell('model', 'Model sample', s.model.n + ' ' + s.model.unit, fAt && age(fAt) ? 'Forecast made ' + age(fAt) + (reAt ? ' · re-checked ' + reAt + ' with the same inputs' : '') : 'The count the forecast used'));
    var thru = historyThrough(doc);
    if (s.latest) cells.push(cell('latest', 'Latest result', niceDate(s.latest), thru ? afterThrough(r, doc) : ''));
    if (!cells.length) return '';
    /* audit-cards-1210: research history and the model's own sample, one plain line where the two counts differ */
    var rn = s.matching ? s.matching.n : s.shown, vd = String((r.scout && r.scout.validation && r.scout.validation.detail) || '');
    var diff = s.model && rn && s.model.n !== rn ? '<p class="v3p-sum-note" data-v3p-sum-note>' + esc('Research: ' + rn + ' verified ' + unitOf(r, rn) + ' of this stat. Model estimate: '
      + s.model.n + ' ' + s.model.unit + ' at the same stat and period' + (/similar players/i.test(vd) ? ', plus the average of similar players' : '') + '.') + '</p>' : '';
    var inp = inputsOf(r, doc);
    var rh = r.history || {}, scope = [statOf3(r), rh.scope && rh.scope_label && rh.scope !== r.market.period ? rh.scope_label : r.market.period_label].filter(Boolean).join(' · ');
    var how = ['Scope: ' + scope + '.', 'Shown: the newest completed ' + unitOf(r, 2) + ' on this card, newest first.']
      .concat(s.matching && !every ? ['Matching: every completed ' + unitOf(r, 1) + ' of this stat and period in this card’s saved data since ' + niceDate(s.matching.since) + '.'] : [])
      .concat(s.model ? ['Model sample: the count the saved forecast used; it can reach further back than this list.'] : [])
      .concat(inp ? ['Forecast inputs: ' + inp.used + ' used in the forecast' + (inp.context ? ', ' + inp.context + ' shown for context only' : '') + ' (Behind the grade).'] : [])
      .concat([SCOPE_NOTE[r.sport] || '', series(doc).some(function (g) { return g.zero_filled; })
        ? 'A ' + unitOf(r, 1) + ' where the source did not list this stat counts as 0 here and is marked in the results table; other missing results are left out.'
        : 'A missing result is left out, never counted as 0.', 'Pushes are listed apart from hits and misses.',
        'Hit counts use today’s line, not past closing lines. The forecast is shown separately.'])
      .filter(Boolean);
    return '<div class="v3p-sumwrap"><dl class="v3p-sum" aria-label="Sample">' + cells.join('') + '</dl>' + diff
      + '<details class="v3p-sum-how"><summary>How these counts work</summary><p>' + how.map(esc).join(' ') + '</p></details></div>';
  }
  function sparkHtml(r, doc, side) {
    var all = series(doc).slice(0, 10), line = lineNum(r.offer.line);
    if (!all.length || line == null || (side !== 'over' && side !== 'under')) return '';
    var hi = Math.max.apply(null, all.map(function (g) { return g.value; }).concat([line])) || 1;
    var hit = function (v) { return side === 'over' ? v > line : v < line; };
    /* a push is its own state (neither a hit nor a miss): its own bar, out of the denominator (decided results only) */
    var bars = all.slice().reverse().map(function (g) { return '<i' + (g.value === line ? ' class="push"' : hit(g.value) ? ' class="on"' : '') + ' style="height:' + Math.max(3, Math.round(g.value / hi * 22)) + 'px"></i>'; }).join('');
    var n = all.filter(function (g) { return hit(g.value); }).length, push = all.filter(function (g) { return g.value === line; }).length, dec = all.length - push;
    return '<span class="v3p-spark"><span class="sc-spark" aria-hidden="true" style="--ln:' + Math.round((1 - line / hi) * 100) + '%">' + bars + '</span><span class="sc-muted"><b>' + (dec ? n + '/' + dec : '—') + '</b> ' + (side === 'over' ? 'Over' : 'Under') + (push ? ' · ' + push + (push === 1 ? ' push' : ' pushes') : '') + '</span></span>';
  }
  /* a sports line with Grader's side but no published letter ("No grade yet"): the sub-threshold rule of the other sports, Lean Over /
     Lean Under with Stake 0U, in place of the hold chip (the board row reads the same) */
  /* qa 1120: the sports grade "Lean" (sub-threshold, Stake 0U) is drawn by the hub as a bare "Lean" chip; the owner's wording is
     "Lean Over" / "Lean Under", so the side word is added on screen (the letter itself is the record's, unchanged) */
  function bareLean(r) { var s = r && r.scout; return !!(s && (s.side === 'over' || s.side === 'under') && /^\s*Lean\s*$/.test(String(s.grade || ''))); }
  function leanSide(ch, r, side) {
    var g = ch.querySelector(':scope > .h-dec-pick .h-grade, :scope > .h-dec-pick .h-grade-text');
    if (!g || !bareLean(r) || r.scout.side !== side) return;
    if (/^\s*Lean\s*$/.test(g.textContent)) g.textContent = 'Lean ' + (side === 'over' ? 'Over' : 'Under');
  }
  function leanOnly(r) {
    var s = r && r.scout;
    /* Codex decision 4 (2026-12-03): never a Lean on a side the app does not offer (os-3 offer_fact / the offer's own side) */
    if (s && ((s.offer_fact && s.offer_fact.actionable === false) || (r.offer && r.offer[s.side] && r.offer[s.side].offered === false))) return false;
    return !!(s && (s.side === 'over' || s.side === 'under') && !s.grade && s.hold && s.hold.short === 'No grade yet' && !r.extra);
  }
  /* ua-1: a sports side with no letter yet carries its Lean stake when the server sets one (else 0) */
  function leanUnits(r) {
    var u = r && r.scout && r.scout.units;
    return typeof u === 'number' && isFinite(u) ? String(u) : '0';
  }
  function researchRow(r) { return !!r && (r.sport === 'soccer' || r.sport === 'tennis'); }   /* fix-labels-1220: where "Research" replaced "Player research" */
  function pickHtml(r, doc, st) {
    if (!st || !st.side) return '';
    var side = st.side.toLowerCase(), scout = r.scout && !r.scout.reliability && r.scout.side === side;
    if (scout && leanOnly(r)) st = Object.assign({}, st, {pick: '<span class="h-grade-text">Lean ' + (side === 'over' ? 'Over' : 'Under') + '</span>', stake: 'Stake ' + leanUnits(r) + 'U'});
    else if (scout && bareLean(r)) st = Object.assign({}, st, {pick: st.pick.replace(/>\s*Lean\s*</, '>Lean ' + (side === 'over' ? 'Over' : 'Under') + '<')});
    var pct = parseFloat(st.chance), hasChance = isFinite(pct);
    /* polish2: no Grader chance (player research only) = no side headline and no status chip: the prop itself leads */
    var noRead = !hasChance && !(r.scout && r.scout.side);
    /* fix-labels-1220: soccer / tennis history rows now read "Research" (was "Player research"): still no status chip here */
    if (noRead) { scout = false; st = Object.assign({}, st, {pick: /Player research/.test(st.pick || '') || (researchRow(r) && />\s*Research\s*</.test(st.pick || '')) ? '' : st.pick}); }
    var book = esc(bookAge(r.offer));
    return '<div class="sc-pick v3p-pick" aria-label="Pick summary">'
      + '<div class="sc-pick__side">' + (scout ? '<span class="sc-scout-tag">Grader</span>' : '') + '<b>' + esc((!noRead ? st.side : statOf3(r)) + (r.offer.line != null ? ' ' + r.offer.line : '')) + '</b><small>' + esc(statOf3(r) + ' · ' + (r.market.period_label || '')) + '</small></div>'
      + '<div class="sc-pick__chance"><b>' + esc(st.chance || '—') + '</b>' + (hasChance ? '<span class="sc-meter"><i style="width:' + Math.max(0, Math.min(100, pct)) + '%"></i></span><small>Model estimate</small>' : (st.proj && st.proj !== '—' ? '<small>Projection ' + esc(st.proj) + ' · Model estimate</small>' : '')) + '</div>'
      + '<div class="sc-pick__stake">' + (st.pick ? '<span class="v3p-pickchip">' + st.pick + '</span>' : '') + (st.stake ? '<small>' + esc(st.stake.replace(/^Stake\s*/, 'Stake ')).replace(/Stake (\S+)/, 'Stake <b>$1</b>') + '</small>' : '') + (st.below || '') + '</div>'
      + '<div class="sc-pick__foot">' + (sparkHtml(r, doc, side) || '<span></span>') + (book ? '<span class="sc-book">' + book + '</span>' : '') + '</div></div>';
  }
  function leadHtml(r, doc, st) {
    var grid = doc ? (r.sport === 'cs2' ? cs2Grid(r, doc) : genericGrid(r, doc)) : '';
    return matchHtml(r, doc) + metaHtml(r, doc) + grid + pickHtml(r, doc, st) + summaryHtml(r, doc);   /* ar-1130: the pick stays on the first phone screen; the sample right under it */
  }

  /* ---------------------------------------------------------------- CS2 map cards + the 2-map combine (HLTV totals only) */
  function mapPool(r, doc) {
    var e = hltvMaps(r);
    if (!e || e.state === 'loading' || e.state === 'error') return {state: e ? e.state : 'loading'};
    var d = e.doc || {}, w12 = (d.windows || {})['12m'] || {}, per = w12.maps || {}, names = d.names || {};
    var keys = ((d.pool && d.pool.keys) || []).map(mapKey).filter(Boolean);
    var inPool = {};
    keys.forEach(function (k) { inPool[k] = 1; });
    var chance = {}, conf = {};
    ((doc.map_chances && doc.map_chances.maps) || []).forEach(function (m) { if (m && m.name && m.pct != null) chance[mapKey(m.name)] = m.pct; });
    ((doc.veto && doc.veto.confirmed) || []).forEach(function (m) { if (m && m.name) conf[mapKey(m.name)] = m; });
    var inP = periodChance(doc, periodMaps(r.market.period_label));
    var name = function (k) { return names[k] || (d.pool && d.pool.names && d.pool.names[k]) || k; };
    var list = keys.map(function (k) {
      var t = per[k] || null;
      return {key: k, name: name(k), t: t, n: t ? t.maps : 0, chance: chance[k], conf: conf[k], inP: inP ? inP(k) : null, inPer: inPeriod(conf[k], r)};
    });
    /* polish2: ONE measure on every card. With Grader's simulated veto for the prop's maps, every card reads In Maps 1-2 (a map the veto
       cannot put a figure on reads In Maps 1-2 — and ranks after those with one; HLTV's map chance is not mixed into this rank); without
       a veto, every card reads HLTV's Map chance. Order: confirmed for these maps, then the measure, then maps on file. */
    var veto = !!inP;
    list.sort(function (a, b) {
      var ca = a.inPer ? 1 : 0, cb = b.inPer ? 1 : 0;
      if (ca !== cb) return cb - ca;
      var va = veto ? a.inP : a.chance, vb = veto ? b.inP : b.chance;
      va = va != null ? +va : -1; vb = vb != null ? +vb : -1;
      return vb - va || b.n - a.n || a.name.localeCompare(b.name);
    });
    var out = Object.keys(per).filter(function (k) { return !inPool[k]; }).map(function (k) { return {key: k, name: name(k), t: per[k], n: per[k].maps}; })
      .sort(function (a, b) { return b.n - a.n || a.name.localeCompare(b.name); });
    var by = {};
    list.forEach(function (m) { by[m.key] = m; });
    /* a map confirmed for this prop's maps that HLTV has no maps of him on: named, never silently left out of the combine */
    var missing = list.filter(function (m) { return m.inPer && !m.n; }).map(function (m) { return m.name; });
    return {state: 'ok', list: list, out: out, by: by, base: w12.overall || null, missing: missing, doc: d, veto: veto};
  }
  /* is a confirmed veto slot inside the prop's maps? ("Map 1".."Map k"; a BO3 decider is map 3) */
  function inPeriod(c, r) {
    if (!c) return false;
    var k = periodMaps(r.market.period_label), m = /^map\s*(\d)/i.exec(String(c.slot || ''));
    if (!k) return true;
    return m ? +m[1] <= k : /decider/i.test(c.slot || '') ? k >= 3 : false;
  }
  /* "In Maps 1-2": Grader's simulated veto (veto-1, doc.veto), the chance the map is played in one of the prop's map slots = the sum of
     its per-slot chances (a map is played at most once). A confirmed slot counts 100% for its map. Exact only: a map missing from an
     unconfirmed slot's shortlist (that slot has an "other" share) gets no figure. null = no veto for these slots. */
  function periodChance(doc, k) {
    var v = doc && doc.veto;
    if (!v || !k || k > 3) return null;
    var conf = {}, slots = {};
    var gone = {};     /* a map already confirmed in any slot, or banned, is played in no other slot */
    (v.confirmed || []).forEach(function (c) { if (c && c.slot) conf[String(c.slot)] = mapKey(c.name); if (c && c.name) gone[mapKey(c.name)] = 1; });
    (v.bans || []).forEach(function (b) { if (b && b.name) gone[mapKey(b.name)] = 1; });
    (v.slots || []).forEach(function (s) { if (s && s.slot) slots[String(s.slot)] = s; });
    var need = [];
    for (var i = 1; i <= k; i++) {
      var lab = 'Map ' + i, alt = i === 3 ? 'Decider' : null;
      if (conf[lab] != null || (alt && conf[alt] != null)) need.push({conf: conf[lab] != null ? conf[lab] : conf[alt]});
      else if (slots[lab] || (alt && slots[alt])) need.push({slot: slots[lab] || slots[alt]});
      else return null;
    }
    return function (key) {
      var tot = 0;
      for (var j = 0; j < need.length; j++) {
        var n = need[j];
        if (n.conf != null) { if (n.conf === key) tot += 1; continue; }
        if (gone[key]) continue;
        var hit = (n.slot.top || []).filter(function (t) { return t && mapKey(t[1]) === key && num(t[2]); })[0];
        if (hit) tot += hit[2];
        else if (num(n.slot.other) && n.slot.other > 0) return null;
      }
      return Math.round(Math.min(1, tot) * 1000) / 10;
    };
  }
  /* default: the maps confirmed for the prop's maps first, then the highest chance maps not already picked (In Maps 1-2, else
     HLTV's map chance), to 2, among maps he has HLTV maps on. A confirmed map with no HLTV maps leaves the combine empty. */
  function defaultPick(k, pool) {
    if (CHOSEN[k]) return SEL[k] || [];
    if (pool.missing && pool.missing.length) return (SEL[k] = []);
    var has = pool.list.filter(function (m) { return m.n > 0; });
    var conf = has.filter(function (m) { return m.inPer; });
    var rest = has.filter(function (m) { return !m.inPer && (pool.veto ? m.inP != null : m.chance != null); });
    var pick = conf.concat(rest).slice(0, 2);
    SEL[k] = pick.length === 2 ? pick.map(function (m) { return m.key; }) : [];
    return SEL[k];
  }
  function sceneStat(label, value, d, t) {
    return '<div class="sc-scene__stat"><span>' + esc(label) + '</span><b' + (t ? ' class="sc-v-' + t + '"' : '') + '>' + value + '</b>' + (d ? '<i class="' + ((t ? 'sc-v-' + t + ' ' : '') + dir(d)).trim() + '">' + d + '</i>' : '') + '</div>';
  }
  var pctText = function (v) { return num(v) ? fx(v, 1) + '%' : '—'; };
  /* the four card stats of one map's totals, deltas vs his all-maps 12-month numbers (the legend says so) */
  function cardStats(t, base, inv) {
    var v = {kpm: R.kpm(t), kpr: R.kpr(t), hs: R.hs(t), kd: R.kd(t)}, b = {kpm: R.kpm(base), kpr: R.kpr(base), hs: R.hs(base), kd: R.kd(base)};
    var d = function (x) { return num(v[x]) && num(b[x]) ? v[x] - b[x] : null; };
    return [sceneStat('Kills/map', fx(v.kpm, 1), delta(d('kpm'), 1), tone(d('kpm'), b.kpm, inv)),
      sceneStat('KPR', fx(v.kpr, 2), delta(d('kpr'), 2), tone(d('kpr'), b.kpr, inv)),
      sceneStat('HS%', pctText(v.hs), delta(d('hs'), 1, ' pt'), tone(d('hs'), 0, false, 1.5)),
      sceneStat('K/D', fx(v.kd, 2), delta(d('kd'), 2), tone(d('kd'), b.kd))];
  }
  function detailRow(label, t, cls) {
    var td = function (v) { return '<td class="sc-num">' + v + '</td>'; };
    return '<tr' + (cls ? ' class="' + cls + '"' : '') + '><th scope="row">' + esc(label) + '</th>' + td(t ? esc(t.maps) : '0') + td(fx(R.kpm(t), 1)) + td(fx(R.kpr(t), 2))
      + td(pctText(R.hs(t))) + td(fx(R.kd(t), 2)) + td(fx(R.rating(t), 2)) + td(fx(R.adr(t), 1)) + td(num(R.kast(t)) ? fx(R.kast(t), 1) + '%' : '—')
      + td(t && t.decided ? esc(t.wins + '–' + (t.decided - t.wins)) : '—') + '</tr>';
  }
  function detailTable(pool) {
    var head = ['Map', 'Maps', 'Kills/map', 'KPR', 'HS%', 'K/D', 'Rating', 'ADR', 'KAST', 'Won'].map(function (h, i) { return '<th scope="col"' + (i ? ' class="sc-num"' : '') + '>' + h + '</th>'; }).join('');
    var rows = pool.list.map(function (m) { return detailRow(m.name, m.t); }).join('') + detailRow('All maps', pool.base, 'v3p-all');
    return '<details class="v3p-mapdetail"><summary>' + (L2 ? 'More numbers by map (KPR, HS%, K/D, Rating, ADR, KAST)' : 'All numbers by map') + '</summary><div class="v3p-tablewrap"><table class="v3p-maptable"><thead><tr>' + head + '</tr></thead><tbody>' + rows
      + '</tbody></table></div><p class="sc-src">HLTV, last 12 months, every map played. Rating, ADR and KAST weighted by rounds. Won: maps won–lost.</p></details>';
  }
  function outsideHtml(pool, inv) {
    if (!pool.out.length) return '';
    var items = pool.out.map(function (m) {
      return '<li><b>' + esc(m.name) + '</b><small>' + m.n + (m.n === 1 ? ' map' : ' maps') + '</small><span class="v3p-outstats">' + cardStats(m.t, pool.base, inv).join('') + '</span></li>';
    }).join('');
    return '<details class="v3p-outpool"><summary>Outside the current pool · ' + pool.out.length + '</summary><ul>' + items + '</ul></details>';
  }
  function mapsHtml(r, doc, k) {
    var pool = mapPool(r, doc);
    if (pool.state === 'skip') return '';
    if (pool.state !== 'ok') return '<div class="v3p-maps-list"><div class="v3p-maps-head"><h4>Maps</h4></div>' + hmState(hltvMaps(r)) + '</div>';
    var sel = defaultPick(k, pool).filter(function (x) { return pool.by[x] && pool.by[x].n > 0; });
    var inv = r.scout && r.scout.side === 'under', base = pool.base;
    var per = String(r.market.period_label || '').replace(/^(Maps?)\s+/i, function (a, w) { return w.charAt(0).toUpperCase() + w.slice(1).toLowerCase() + ' '; });
    var cards = pool.list.map(function (m) {
      var on = sel.indexOf(m.key), a = V.mapArt(m.key), has = m.n > 0;
      var sub = '';
      if (m.conf) sub = '<small class="v3p-slot">' + esc(m.conf.slot || 'Confirmed') + (m.conf.by ? ' · <span>' + esc(m.conf.by) + ' pick</span>' : '') + '</small>';
      /* polish2: one measure on every card (— when this map has no figure); the same 2 x 2 of HLTV stats on every card */
      var ch = pool.veto ? '<small class="v3p-inp">In ' + esc(per) + ' <b>' + (m.inP != null ? esc(fx(m.inP, 1)) + '%' : '—') + '</b></small>'
        : '<small class="v3p-inp">Map chance <b>' + (m.chance != null ? esc(fx(+m.chance, 1)) + '%' : '—') + '</b></small>';
      var stats = cardStats(m.t, base, inv);
      if (L2) {
        var hsP = isHsProp(r), mv = hsP ? (m.t && m.t.hs_maps ? m.t.hs / m.t.hs_maps : null) : R.kpm(m.t), bv = hsP ? (base && base.hs_maps ? base.hs / base.hs_maps : null) : R.kpm(base);
        var dlt = num(mv) && num(bv) ? mv - bv : null;
        return '<button type="button" class="v3p-map2' + (on >= 0 ? ' is-on' : '') + (has ? '' : ' is-empty') + '" data-v3p-map="' + esc(m.key) + '" aria-pressed="' + (on >= 0) + '"' + (has ? '' : ' disabled') + (a ? ' style="--h:' + (V.HUE[a] || 210) + '"' : '')
          + ' aria-label="' + esc(m.name + (has ? ', ' + fx(mv, 1) + (hsP ? ' headshots' : ' kills') + ' a map over ' + m.n + (m.n === 1 ? ' map' : ' maps') + (on >= 0 ? ', picked to combine' : ', pick to combine') : ', no HLTV maps in the last 12 months')) + '">'
          + (PHOTO[m.key] ? '<span class="v3p-map2__art is-photo" aria-hidden="true"><img src="/v3/photo/map-' + m.key + '-320.webp" srcset="/v3/photo/map-' + m.key + '-320.webp 320w, /v3/photo/map-' + m.key + '-640.webp 640w" sizes="(min-width:1024px) 240px, 46vw" width="320" height="180" alt="" loading="lazy" decoding="async"></span>'
            : '<span class="v3p-map2__art" data-v3p-art="' + esc(a) + '" aria-hidden="true"></span>')
          + '<span class="v3p-map2__top"><b class="v3p-mapname">' + esc(m.name) + '</b><span class="v3p-map2__pick" aria-hidden="true">' + (on >= 0 ? 'Picked ' + (on + 1) : has ? 'Pick' : '') + '</span></span>'
          + '<span class="v3p-map2__val"><b class="sc-num">' + (has ? esc(fx(mv, 1)) : '—') + '</b><small>' + (hsP ? 'headshots' : 'kills') + ' a map</small></span>'
          + '<span class="v3p-map2__meta"><small>' + (has ? m.n + (m.n === 1 ? ' map' : ' maps') : 'No maps on file') + (dlt != null && has ? ' · ' + delta(dlt, 1) + ' vs all maps' : '') + '</small>' + ch + sub + '</span></button>';
      }
      return '<button type="button" class="sc-scene v3p-map' + (on >= 0 ? ' is-on' : '') + (has ? '' : ' is-empty') + '" data-v3p-map="' + esc(m.key) + '" aria-pressed="' + (on >= 0) + '"'
        + (has ? '' : ' disabled') + (a ? ' style="--h:' + (V.HUE[a] || 210) + '"' : '')
        + ' aria-label="' + esc(m.name + (has ? (on >= 0 ? ', picked to combine' : ', pick to combine') : ', no HLTV maps in the last 12 months')) + '">'
        + '<span class="sc-scene__art" data-v3p-art="' + esc(a) + '" aria-hidden="true"></span>'
        + '<span class="sc-scene__id"><b>' + (on >= 0 ? '<span class="sc-badge">' + (on + 1) + '</span>' : '') + '<span class="v3p-mapname">' + esc(m.name) + '</span></b><small>' + m.n + (m.n === 1 ? ' map' : ' maps') + '</small>'
        + ch + sub + '</span>'
        + '<span class="sc-scene__stats" data-n="' + stats.length + '">' + stats.join('') + '</span></button>';
    }).join('');
    var src = ['HLTV, last 12 months, every map played; deltas vs all maps: Kills/map ' + fx(R.kpm(base), 1) + ', KPR ' + fx(R.kpr(base), 2)
      + ', HS% ' + pctText(R.hs(base)) + ', K/D ' + fx(R.kd(base), 2)];
    if (pool.veto) src.push('In ' + per + ': Grader’s simulated veto, the share that puts the map in ' + per
      + (pool.list.some(function (m) { return m.inP == null && !m.inPer; }) ? ' (— = outside the veto’s shortlist for an open slot)' : ''));
    else if (pool.list.some(function (m) { return m.chance != null; })) src.push('map chance: HLTV simulated vetoes');
    var miss = (pool.missing || []).length ? '<p class="v3p-miss">' + esc(pool.missing.join(', ') + (pool.missing.length === 1 ? ' is confirmed for ' : ' are confirmed for ') + per + (pool.missing.length === 1 ? ' and has' : ' and have') + ' no HLTV maps for this player in the last 12 months, so no combined number includes it.') + '</p>' : '';
    return '<div class="v3p-maps-list"><div class="v3p-maps-head"><h4>Maps</h4><span class="sc-muted">' + (L2 ? 'Research only: picking maps does not change the grade, chance or stake. ' : '') + (sel.length === 2 ? '2 maps combined · a third pick replaces the first' : sel.length === 1 ? '1 of 2 picked' : 'Pick 2 to combine') + '</span></div>' + miss + '<div class="v3p-mapcards">' + cards + '</div>'
      + '<p class="sc-src">' + esc(src.join(' · ')) + '</p>' + detailTable(pool) + outsideHtml(pool, inv) + '</div>' + pooledHtml(r, doc, pool, sel);
  }
  /* the combined numbers: the two maps' totals summed, then divided (HLTV maths); exact on the integers, half-up at display */
  function pooled(r, pool, sel) {
    if (!pool || pool.state !== 'ok' || sel.length !== 2) return null;
    var a = pool.by[sel[0]], b = pool.by[sel[1]];
    if (!a || !b || !a.t || !b.t) return null;
    var T = sumTotals([a.t, b.t]), isHs = isHsProp(r);
    var S = isHs ? T.hs : T.kills, N = isHs ? T.hs_maps : T.maps;
    var base = {names: a.name + ' + ' + b.name, n: T.maps, totals: T, stat: isHs ? 'hs' : 'kills',
      kpm: R.kpm(T), kpr: R.kpr(T), hs: R.hs(T), kd: R.kd(T), rating: R.rating(T)};
    if (!N) return Object.assign(base, {value: {text: '—'}, v: null});      /* 2 picked, no headshot rows on either: "—", never "pick 2" */
    var k = periodMaps(r.market.period_label), L2 = num(r.offer.line) ? Math.round(r.offer.line * 2) : null;
    var out = Object.assign(base, {value: fracText(S, N, 2), v: S / N});
    if (k && L2 != null && L2 > 0) {
      /* d = S/N - L2/(2k) = (2kS - N*L2) / (2kN); pct = 100 * d / pace = 100 * (2kS - N*L2) / (N*L2) */
      var dn = 2 * k * S - N * L2;
      out.pace = fracText(L2, 2 * k, 2); out.paceV = L2 / (2 * k);
      out.delta = fracText(dn, 2 * k * N, 2); out.pct = fracText(100 * dn, N * L2, 1); out.dv = dn / (2 * k * N);
    }
    return out;
  }
  function comboText(r, pool, sel) {
    var p = pooled(r, pool, sel), word = isHsProp(r) ? 'headshots' : 'kills';
    if (p) return p.names + ': ' + p.value.text + ' ' + word + ' a map' + (p.delta ? ', ' + signed(p.delta) + ' vs line pace ' + p.pace.text : '');
    if (sel.length === 1 && pool.by[sel[0]]) return pool.by[sel[0]].name + ' picked · pick 1 more map to combine';
    return 'Pick 2 maps to combine them';
  }
  function pooledHtml(r, doc, pool, sel) {
    var p = pooled(r, pool, sel);
    var clear = '<button type="button" class="v3p-clear" data-v3p="clear"' + (sel.length ? '' : ' disabled') + '>Clear maps</button>';
    if (!p) return '<div class="sc-surface v3p-pooled is-empty" aria-live="polite"><p class="v3p-pooled-ask">' + esc(comboText(r, pool, sel)) + '</p><p class="sc-src">The combined numbers add the two maps’ HLTV totals, then divide: kills by maps and by rounds, headshots by kills, kills by deaths.</p>' + clear + '</div>';
    var up = r.scout && r.scout.side === 'under' ? -1 : 1, good = p.dv != null ? (p.dv * up > 0 ? 'sc-v-good' : p.dv * up < 0 ? 'sc-v-poor' : '') : '';
    var lead = p.delta ? '<b class="' + good + '">' + signed(p.delta) + '</b> vs line pace <b>' + p.pace.text + '</b><br><b>' + signed(p.pct) + '%</b> ' + (p.dv > 0 ? 'above' : p.dv < 0 ? 'below' : 'at') + ' pace' : '';
    var max = Math.max(p.v, p.paceV || 0) * 1.7 || 1;
    var bar = p.paceV != null && p.v != null ? '<div class="sc-pace" role="img" aria-label="' + esc(p.value.text + ' against pace ' + p.pace.text) + '"><span class="sc-pace__fill" style="width:' + (p.v / max * 100).toFixed(1) + '%"></span><span class="sc-pace__mark" style="left:' + (p.paceV / max * 100).toFixed(1) + '%"><small>pace ' + p.pace.text + '</small></span></div>' : '';
    var cell = function (label, v) { return '<div><span>' + esc(label) + '</span><b class="sc-num">' + v + '</b></div>'; };
    var row = '<div class="v3p-pooled-stats" data-v3p-pooled-stats>' + cell('Kills/map', fx(p.kpm, 1)) + cell('KPR', fx(p.kpr, 2)) + cell('HS%', pctText(p.hs)) + cell('K/D', fx(p.kd, 2)) + cell('Rating', fx(p.rating, 2)) + '</div>';
    return '<div class="sc-surface v3p-pooled" aria-live="polite"><div class="sc-pooled"><span class="sc-pooled__big sc-num" data-v3p-big>' + p.value.text + '</span><span class="sc-pooled__txt" data-v3p-lead>' + lead + '</span></div>'
      + bar + row + '<p class="sc-src">' + esc(p.names + ' · ' + p.n + ' maps, HLTV last 12 months · ' + (p.stat === 'hs' ? 'headshots' : 'kills') + ' a map') + '</p>' + clear + '</div>';
  }

  /* ---------------------------------------------------------------- tm-1 two-map BO3 history (HLTV, display only) */
  /* the HLTV match date as the H2H table prints it (YYYY-MM-DD; a month name such as "May" would read as a hedge word) */
  function dayText(iso) {
    var m = /^(\d{4})-(\d\d)-(\d\d)/.exec(String(iso || ''));
    return m ? m[0] : '—';
  }
  function scopeOf(r) {
    var p = String((r.market && r.market.period) || '');
    var s = {map1: '1', maps12: '12', maps13: '123', '1': '1', '12': '12', '123': '123'}[p];
    if (s) return s;
    var k = periodMaps(r.market && r.market.period_label);
    return k === 1 ? '1' : k === 2 ? '12' : k === 3 ? '123' : null;
  }
  var isInt = function (v) { return typeof v === 'number' && isFinite(v) && Math.floor(v) === v; };
  /* two_map_history.qualify, the same rule: both maps played with a verified value for the exact market (missing is never 0), each
     series once, newest first, at most 10 rows shown; a forfeited map that is not selected never leaves a series out, a forfeited
     selected map always does. r5b (owner 2026-11-30): for a Maps 1-2 line a row is at the prop's maps (prop_maps) only when the pair
     were maps 1 and 2 (either order), and only those rows get Over / Under / Push and count in the hit rate; a row at other
     positions is research context (map numbers + total, no result). avg / median: the prop_maps rows (Maps 1-2; ctx_* = the context
     rows) or every row (Map 1 / Maps 1-3: all context). left_out: over every series of the answer, a series that held both selected
     maps (any positions) and has no row, by reason (TM_REASONS, the server's order) */
  var TM_REASONS = ['selected_map_forfeited', 'selected_map_missing_stats', 'not_bo3', 'cancelled', 'incomplete', 'forfeit_ambiguous'];
  var own = function (o, k) { return Object.prototype.hasOwnProperty.call(o, k); };
  function tmAvgMed(tot) {
    var n = tot.length;
    if (!n) return [null, null];
    tot = tot.slice().sort(function (x, y) { return x - y; });
    var sum = tot.reduce(function (x, y) { return x + y; }, 0);
    return [fracText(sum, n, 1).text, n % 2 ? fracText(tot[(n - 1) / 2], 1, 1).text : fracText(tot[n / 2 - 1] + tot[n / 2], 2, 1).text];
  }
  function tmQualify(series, a, b, stat, scope, line, cap, excluded) {
    var field = stat === 'hs' ? 'hs' : 'kills', ln = lineNum(line), comparable = scope === '12' && ln != null, rows = [], seen = {}, left = {};
    cap = cap || 10;
    var why = function (k) { left[k] = (left[k] || 0) + 1; };
    var list = (series || []).slice().sort(function (x, y) { var dx = String(x.date || ''), dy = String(y.date || ''); return dx < dy ? 1 : dx > dy ? -1 : (y.id || 0) - (x.id || 0); });
    for (var i = 0; i < list.length; i++) {
      var g = list[i];
      if (!g || seen[g.id] || a === b) continue;
      var pos = {};
      (g.ff || []).forEach(function (f) { if (f && f.key && !own(pos, f.key)) pos[f.key] = {n: f.n, m: null}; });
      (g.maps || []).forEach(function (m) { if (m && m.key && !own(pos, m.key)) pos[m.key] = {n: m.n, m: m}; });
      if (!own(pos, a) || !own(pos, b)) continue;
      seen[g.id] = 1;
      var ma = pos[a].m, mb = pos[b].m;
      if (!ma || !mb) { why('selected_map_forfeited'); continue; }
      if (!isInt(ma[field]) || !isInt(mb[field])) { why('selected_map_missing_stats'); continue; }
      if (rows.length >= cap) continue;
      var total = ma[field] + mb[field];
      var pm = scope === '12' && ((pos[a].n === 1 && pos[b].n === 2) || (pos[a].n === 2 && pos[b].n === 1));
      rows.push({id: g.id, date: g.date, opp: g.opp, result: g.result, won: g.won, lost: g.lost, a: ma[field], an: ma.n, b: mb[field], bn: mb.n, total: total,
        prop_maps: pm, at: comparable && pm ? (total > ln ? 'Over' : total < ln ? 'Under' : 'Push') : null});
    }
    (excluded || []).forEach(function (x) {
      if (!x || a === b || seen[x.id]) return;
      var p = {};
      (x.maps || []).forEach(function (m) { if (m && m.key && !own(p, m.key)) p[m.key] = m.n; });
      if (!own(p, a) || !own(p, b)) return;
      seen[x.id] = 1;
      why(x.why || 'incomplete');
    });
    var lo = {};
    TM_REASONS.forEach(function (k) { if (left[k]) lo[k] = left[k]; });
    var n = rows.length, k = rows.filter(function (x) { return x.prop_maps; }).length;
    var tot = function (f) { return rows.filter(f).map(function (x) { return x.total; }); };
    var main = tmAvgMed(scope === '12' ? tot(function (x) { return x.prop_maps; }) : tot(function () { return true; }));
    var ctx = tmAvgMed(scope === '12' ? tot(function (x) { return !x.prop_maps; }) : []);
    var out = {n: n, rows: rows, comparable: comparable, prop_maps: k, other_positions: n - k, avg: main[0], median: main[1], ctx_avg: ctx[0], ctx_median: ctx[1],
      over: null, under: null, push: null, hit_rate: null, left_out: lo};
    if (comparable) {
      var cnt = function (t) { return rows.filter(function (x) { return x.at === t; }).length; };
      var o = cnt('Over'), u = cnt('Under');
      out.over = o; out.under = u; out.push = cnt('Push'); out.hit_rate = o + u ? fracText(100 * o, o + u, 1).text : null;
    }
    return out;
  }
  /* the left-out reasons in member words (definite: each one is a fact of HLTV's record) */
  var TM_WHY = {
    selected_map_forfeited: function () { return 'a selected map was forfeited'; },
    selected_map_missing_stats: function (w) { return 'a selected map has no verified HLTV ' + w; },
    not_bo3: function () { return 'not a BO3'; },
    cancelled: function () { return 'the series was not completed'; },
    incomplete: function () { return 'a played map is missing from HLTV’s map list'; },
    forfeit_ambiguous: function () { return 'HLTV’s veto does not name the forfeited map'; }
  };
  function tmLeftOut(lo, w) {
    var parts = TM_REASONS.filter(function (k) { return lo && lo[k]; }).map(function (k) { return lo[k] + ' series — ' + TM_WHY[k](w); });
    return parts.length ? 'Left out of the last 12 months: ' + parts.join(' · ') + '.' : '';
  }
  function tmState(e, title) {
    var head = '<div class="v3p-maps-head"><h4>' + esc(title) + '</h4></div>';
    if (!e || e.state === 'loading') return head + '<div class="sc-skel v3p-hm-state" role="status" aria-busy="true" data-v3p-tm="loading"><span class="sc-sr">Loading</span>'
      + '<div class="sc-skrow"><span class="sc-sk" style="width:70%"></span><span class="sc-sk"></span><span class="sc-sk"></span></div></div>';
    return head + '<div class="sc-errbox v3p-hm-state" role="alert" data-v3p-tm="error">' + (V.ICON.alert || '') + '<p>HLTV series did not load.</p>'
      + '<button type="button" class="sc-btn" data-v3p="tm-retry">Try again</button></div>';
  }
  var TM_SCOPE = {
    '12': function (a, b) { return 'Maps 1-2 line: a series is compared when ' + a + ' and ' + b + ' were maps 1 and 2 (either order); a series where they were at other map positions is research context, never compared. A forfeited map that is not selected never leaves a series out; a forfeited selected map always does.'; },
    '1': function () { return 'Map 1 line: the selected-map total is never compared with a one-map line, so every row is research context: no Over / Under and no share over the line.'; },
    '123': function () { return 'Maps 1-3 line: the selected-map total is never compared with a three-map line, so every row is research context: no Over / Under and no share over the line.'; }
  };
  /* r5b: a context row of a Maps 1-2 line, in words for a screen reader ('Maps 1 and 3: not the prop's maps, not compared') */
  function tmCtxText(x) {
    var ns = [x.an, x.bn].filter(isInt).sort(function (p, q) { return p - q; });
    return (ns.length === 2 ? 'Maps ' + ns[0] + ' and ' + ns[1] : 'Other map positions') + ': not the prop’s maps, not compared';
  }
  function tmhHtml(r, doc, k) {
    if (!r || r.sport !== 'cs2' || !doc) return '';
    var hm = hltvMaps(r);
    if (!hm || hm.state !== 'ok' || !hm.doc || hm.doc.tmh !== 1) return '';
    var pool = mapPool(r, doc);
    if (pool.state !== 'ok') return '';
    var sel = (SEL[k] || []).filter(function (x) { return pool.by[x] && pool.by[x].n > 0; });
    if (sel.length !== 2) return '';
    var A = pool.by[sel[0]].name, B = pool.by[sel[1]].name, pair = A + ' + ' + B;
    var u = tmUrl(r), e = u ? tmStart(u, tmKey(r)) : null;
    if (!e || (e.state !== 'ok' && e.state !== 'none')) return '<div class="sc-surface v3p-tmh-in" data-v3p-tm-pair="' + esc(sel[0] + '+' + sel[1]) + '">' + tmState(e, 'BO3s containing ' + pair) + '</div>';
    var isHs = isHsProp(r), stat = isHs ? 'hs' : 'kills', word = isHs ? 'Headshots' : 'Kills', scope = scopeOf(r), line = lineNum(r.offer.line);
    var q = tmQualify(e.state === 'ok' ? e.doc.series : [], sel[0], sel[1], stat, scope, line, 10, e.state === 'ok' ? e.doc.excluded : []);
    var n = q.n;
    var title = n ? 'Last ' + n + (n === 1 ? ' BO3 containing ' : ' BO3s containing ') + pair : 'BO3s containing ' + pair;
    var sub = word + (r.market.period_label ? ' · ' + r.market.period_label + ' line ' : ' · line ') + (line != null ? line : '—');
    var notes = [];
    if (!n) notes.push('0 qualifying series in the last 12 months.');
    else if (n < 10) notes.push('Only ' + n + ' qualifying series in the last 12 months.');
    var split = n && scope === '12' ? q.prop_maps + (q.comparable ? ' compared with the Maps 1-2 line, ' : ' at maps 1 and 2, ') + q.other_positions + ' at other map positions (research context).' : null;
    if (split) notes.push(split);
    var sc = TM_SCOPE[scope];
    notes.push(line == null ? 'No line to compare with.' : sc ? sc(A, B) : 'No line to compare with.');
    var lo = tmLeftOut(q.left_out, word.toLowerCase());
    if (lo) notes.push(lo);
    var html = '<div class="v3p-maps-head"><h4 data-v3p-tm-title>' + esc(title) + '</h4><span class="sc-muted">' + esc(sub) + '</span></div>'
      + notes.map(function (t) { return '<p class="v3p-tmh-note"' + (t === lo ? ' data-v3p-tm-left' : t === split ? ' data-v3p-tm-split' : '') + '>' + esc(t) + '</p>'; }).join('');
    if (n) {
      var cmp = q.comparable;
      var th = ['Series', A, B, 'Selected-map total'].concat(cmp ? ['At ' + line] : []).map(function (h, i) { return '<th scope="col"' + (i ? ' class="sc-num"' : '') + '>' + esc(h) + '</th>'; }).join('');
      var rows = q.rows.map(function (x) {
        var res = (x.result === 'W' ? 'W ' : x.result === 'L' ? 'L ' : '') + (isInt(x.won) && isInt(x.lost) ? x.won + '–' + x.lost : '');
        var cell = function (v, mn) { return '<td class="sc-num">' + esc(v) + '<small>Map ' + esc(mn) + '</small></td>'; };
        var at = !cmp ? '' : x.at ? '<td class="sc-num h-at-' + x.at.toLowerCase() + '">' + x.at + '</td>'
          : '<td class="sc-num h-at-ctx" title="' + esc(tmCtxText(x)) + '">—<span class="sc-sr">' + esc(tmCtxText(x)) + '</span></td>';
        return '<tr data-v3p-tm-row="' + esc(x.id) + '"' + (scope === '12' && !x.prop_maps ? ' data-v3p-tm-ctx' : '') + '><td><b>' + esc(x.opp || '—') + '</b><small>' + esc(dayText(x.date) + (res ? ' · ' + res.trim() : '')) + '</small></td>'
          + cell(x.a, x.an) + cell(x.b, x.bn) + '<td class="sc-num"><b>' + esc(x.total) + '</b></td>' + at + '</tr>';
      }).join('');
      html += '<div class="v3p-tablewrap"><table class="v3p-h2htable v3p-tmhtable"><thead><tr>' + th + '</tr></thead><tbody>' + rows + '</tbody></table></div>';
      var cellS = function (label, v, small) { return '<div><span>' + esc(label) + '</span><b class="sc-num">' + esc(v != null ? v : '—') + '</b>' + (small ? '<small>' + esc(small) + '</small>' : '') + '</div>'; };
      var stats, ctxStats = null;
      if (scope === '12') {
        var k = q.prop_maps, of = 'Selected-map total · ' + k + (cmp ? ' compared series' : ' series at maps 1 and 2');
        stats = [cellS('Average', q.avg, of), cellS('Median', q.median, of)];
        if (cmp) {
          /* layout 3: the count leads ("1 of 1"); a percentage joins it only from five compared series up */
          if (L3) stats.push(cellS('Over ' + line, q.over + ' of ' + (q.over + q.under), 'compared series' + (q.hit_rate != null && q.over + q.under >= 5 ? ' · ' + q.hit_rate + '%' : '')));
          else stats.push(cellS('Over share', q.hit_rate != null ? q.hit_rate + '%' : '—', 'Over ' + q.over + ' of ' + (q.over + q.under) + ' compared'));
          stats.push(cellS('Pushes', String(q.push), q.push ? 'counted apart' : ''));
        }
        if (q.other_positions) {
          var oc = 'Research context · ' + q.other_positions + ' series at other map positions, not compared';
          ctxStats = [cellS('Context average', q.ctx_avg, oc), cellS('Context median', q.ctx_median, oc)];
        }
      } else {
        stats = [cellS('Average', q.avg, 'Selected-map total · ' + n + ' series'), cellS('Median', q.median, 'Selected-map total')];
      }
      html += '<div class="v3p-pooled-stats v3p-tmh-stats" data-v3p-tm-stats data-n="' + stats.length + '">' + stats.join('') + '</div>';
      if (ctxStats) html += '<div class="v3p-pooled-stats v3p-tmh-stats" data-v3p-tm-ctx-stats data-n="2">' + ctxStats.join('') + '</div>';
    }
    html += '<p class="sc-src">' + esc('HLTV, completed BO3s of the last 12 months, newest first, each series once. ' + word + ' on ' + A + ' and ' + B
      + ' only, never the third map; the selected-map total is ' + A + ' plus ' + B + '. A series counts when both maps were played with verified HLTV ' + word.toLowerCase() + ' (a missing value is never read as 0); a forfeited map that is not selected never leaves a series out.' + (q.comparable ? ' Over share: Overs out of Overs and Unders, over the series compared with the line (' + A + ' and ' + B + ' as maps 1 and 2).' : '')) + '</p>'
      + '<p class="sc-src" data-v3p-tm-why>' + esc('Selected-map history against today’s line — not closing-line performance and not a forecast. Informational only — not used in the grade.') + '</p>';
    return '<div class="sc-surface v3p-tmh-in" aria-live="polite" data-v3p-tm-pair="' + esc(sel[0] + '+' + sel[1]) + '">' + html + '</div>';
  }

  /* ---------------------------------------------------------------- the line panel (approved mocks 05 / 10), added inside the hub's
     own decision strip beside its nodes (nothing of the hub's is moved or removed; the hub rewrites the strip and paint() adds these
     again): the market and the big line figure before the line select, the book's freshness and line type after it, Projection /
     Gap to line / Market chance before the Add button, and L5 / L10 / L20 on Grader's side at the end. Every number is the record's. */
  var LINE_TYPE = {standard: 'Standard line', goblin: 'Goblin line', demon: 'Demon line'};
  function lineHeadHtml(r) {
    if (r.offer.line == null) return '';
    return '<small>' + esc(statOf3(r) + (r.market.period_label ? ', ' + r.market.period_label : '')) + '</small><b class="sc-num"' + (L2 && String(r.offer.line).length >= 5 ? ' data-long' : '') + '>' + esc(r.offer.line) + '</b>';
  }
  function lineMetaHtml(r) {
    var book = esc(bookAge(r.offer));
    var lt = LINE_TYPE[String(r.market.line_type || '').toLowerCase()] || '';
    return book || lt ? '<span>' + book + '</span><span>' + esc(lt) + '</span>' : '';
  }
  function marketChance(r, doc, side) {
    var mc = r.market_chance;
    if (mc && (side === 'over' || side === 'under') && num(mc['p_' + side])) return {v: (mc['p_' + side] * 100).toFixed(1) + '%', src: num(mc.sources) && mc.sources > 0 ? 'From ' + mc.sources + (mc.sources === 1 ? ' book' : ' books') : 'From book prices'};
    /* qa 1120: the line doc's own market read (doc.market, the number the Lines tab prints as "Market chance from Underdog prices ...:
       Over 50.0%"): the strip no longer says — while the Lines tab gives a figure (CS2 records carry no market_chance of their own) */
    var dm = doc && doc.market;
    if (dm && dm.available && (side === 'over' || side === 'under') && num(dm['p_' + side])) {
      var n = /^(\d+) market (?:source|price)s?\b/i.exec(String(dm.source || '')), bk = /^(.+?) prices\b/i.exec(String(dm.source || ''));
      return {v: (dm['p_' + side] * 100).toFixed(1) + '%', src: n ? 'From ' + n[1] + (n[1] === '1' ? ' book' : ' books') : bk ? 'From ' + bk[1] + ' prices' : 'From book prices', full: typeof dm.source === 'string' && dm.source.length <= 48 ? cap1(dm.source) : ''};
    }
    var fs = (doc && doc.grade_inputs && doc.grade_inputs.factors) || [];
    for (var i = 0; i < fs.length; i++) if (fs[i] && /market chance/i.test(fs[i].label || '') && fs[i].value != null) return {v: String(fs[i].value), src: fs[i].label};
    return null;
  }
  function factsHtml(r, doc, st) {
    var side = st && st.side ? st.side.toLowerCase() : '', proj = r.scout && r.scout.projection, line = r.offer.line;
    var pair = window.GraderPairForm && window.GraderPairForm.read(r);
    var form = !num(proj) && !(r.scout || {}).chance_withheld && (pair || r.point_estimate);
    if (form) proj = form.projection;
    if (!num(proj) && !num(line)) return '';
    var tile = function (label, v, sub) { return '<div><span>' + esc(label) + '</span><b class="sc-num">' + v + '</b>' + (sub ? '<small>' + esc(sub) + '</small>' : '') + '</div>'; };
    var ln = lineNum(line), decimals = pair || (form && num(proj) && Math.abs(proj)<10) ? 2 : 1;
    var factor = decimals === 2 ? 100 : 10;
    var gap = num(proj) && ln != null ? Math.round((proj - ln) * factor) / factor : null;
    var verified = pair && r.sport === 'nfl' && r.scout && r.scout.ap === 'usual';
    if (verified) gap = null;
    var out = [tile(pair ? (verified ? 'History only' : 'Form total') : form && form.previous_clubs_only ? 'Prior team form' : form ? 'Form projection' : 'Projection', num(proj) ? esc(proj.toFixed(decimals)) : '—', r.market.period_label || '')];
    if (gap == null) out.push(tile('Gap to line', '—', ''));
    else out.push(tile('Gap to line', (gap > 0 ? '+' : gap < 0 ? MINUS : '') + Math.abs(gap).toFixed(decimals), gap > 0 ? 'above the line' : gap < 0 ? 'below the line' : 'at the line'));
    var mc = marketChance(r, doc, side);
    /* polish2: the cell is always there (mock 10); a record with no market chance (CS2 board records carry none) reads — */
    /* cl-2: this figure is the books' two prices at this line with the margin removed (workspace_api._market: Underdog's decimal
       prices, never the pick'em payout modifier). It is a book-implied chance, said so, with its source in the server's own words */
    if (L2) out.push(mc ? tile('Book-implied', esc(mc.v), mc.full || mc.src) : tile('Book-implied', '—', 'No two-sided book price at this line'));
    else out.push(mc ? tile('Market chance', esc(mc.v), mc.src) : tile('Market chance', '—', ''));
    return out.join('');
  }
  /* L5 / L10 / L20 at the line: hits out of DECIDED results (pushes noted beside, never counted as misses), plus the window's real
     count when fewer results exist (the classic board's rule, web/upgrade.js hitCell). The record's own tally first; with none, the
     card's list, labelled with its own count. */
  function hitsHtml(r, doc, st) {
    var side = st && st.side ? st.side.toLowerCase() : (r.scout && r.scout.side) || '', line = r.offer.line;
    if ((side !== 'over' && side !== 'under') || lineNum(line) == null) return '';
    line = lineNum(line);
    var h = r.history || {}, all = series(doc), word = side === 'over' ? 'Over' : 'Under';
    var cell = function (n) {
      var t = h['l' + n], c = null;
      if (t && num(t.n) && t.n > 0 && num(t[side])) c = {hit: t[side], n: t.n, push: num(t.push) ? t.push : 0};
      else if (all.length) {
        var w = all.slice(0, n);
        c = {n: w.length, hit: w.filter(function (g) { return side === 'over' ? g.value > line : g.value < line; }).length, push: w.filter(function (g) { return g.value === line; }).length};
      }
      var dec = c ? c.n - c.push : 0, notes = [];
      if (c && c.n < n) notes.push(c.n + ' ' + unitOf(r, c.n));
      if (c && c.push) notes.push(c.push + (c.push === 1 ? ' push' : ' pushes'));
      return '<div><b class="sc-num">' + (c && dec > 0 ? c.hit + '<em>/' + dec + '</em>' : '—') + '</b><small>' + esc('L' + n + ', ' + word + ' ' + line) + '</small>'
        + (notes.length ? '<small class="v3p-hn">' + esc(notes.join(' · ')) + '</small>' : '') + '</div>';
    };
    return cell(5) + cell(10) + cell(20);
  }
  function addIn(dec, cls, html, ref, before) {
    var n = dec.querySelector(':scope > .' + cls);
    if (!html) { if (n) n.remove(); return; }
    if (!n) { n = el(cls, ''); }
    if (n.__html !== html) { n.innerHTML = html; n.__html = html; }
    if (ref) { if (before ? n.nextElementSibling !== ref : n.previousElementSibling !== ref) { if (before) ref.before(n); else ref.after(n); } }
    else if (n.parentNode !== dec) dec.appendChild(n);
  }
  function mapProjectionHtml(r, doc) {
    var alt = doc && doc.map_projection, base = doc && doc.record, sc = r.scout || {};
    if (!alt || !base || r.sport !== 'cs2' || r.extra || sc.hold || sc.chance_withheld ||
        !num(alt.total) || !num(sc.projection) || !num(r.offer.line) || base.key !== r.key ||
        base.offer.revision !== r.offer.revision || base.offer.offer_id !== r.offer.offer_id ||
        base.scout.forecast_at !== sc.forecast_at || base.scout.projection !== sc.projection) return '';
    var total = alt.total.toFixed(1), direction = +total > r.offer.line ? 'over' : +total < r.offer.line ? 'under' : '';
    var note = direction && direction !== sc.side ? 'Opposite the model lean. ' : '';
    var reference = sc.letter_held ? 'Research only. Base projection ' : 'The grade uses ';
    return '<small>Map-weighted projection · <b class="sc-num">' + total + ' kills</b><br>' +
      note + 'Uses predicted map order. ' + reference + sc.projection.toFixed(1) + ' kills.</small>';
  }
  function paintLine(box, r, doc, st) {
    var dec = box.querySelector(':scope > #hub-decision'), sel = dec && dec.querySelector(':scope > .h-dec-line');
    if (!dec || !sel) return;
    dec.classList.add('v3p-line');
    addIn(dec, 'v3p-lh', lineHeadHtml(r), sel, true);
    addIn(dec, 'v3p-lmeta', lineMetaHtml(r), sel, false);
    if (L3) {
      // The native picker keeps the exact app, line, keyboard control and focus.
      // Decorate only a loaded record whose own option is still selected.
      var select = sel.querySelector('select'), logo = sel.querySelector(':scope > .pg-book-logo');
      var book = r.offer.platform, currentKey = [r.sport, book, r.offer.offer_id].join('|');
      var mark = V.bookLogo && select && select.value === currentKey && currentKey === box.dataset.id ? V.bookLogo(book) : '';
      if (logo && (!mark || logo.dataset.book !== book)) { logo.remove(); logo = null; }
      if (mark && !logo) select.insertAdjacentHTML('beforebegin', mark);
    }
    var act = dec.querySelector(':scope > .h-dec-act');
    addIn(dec, 'v3p-facts', L3 ? '' : factsHtml(r, doc, st), act, !L2);
    addIn(dec, 'v3p-cmp3', L3 ? cmp3Html(r, doc, st) : '', act, false);
    addIn(dec, 'v3p-map-projection', mapProjectionHtml(r, doc), dec.querySelector(':scope > .v3p-cmp3') || act, false);
    addIn(dec, 'v3p-sel3', L3 ? sel3Html(r, st) : '', dec.firstElementChild && !dec.firstElementChild.classList.contains('v3p-sel3') ? dec.firstElementChild : null, true);   /* layout 2: the Add button sits right under chance / grade / stake; projection, gap and the book-implied chance follow it */
    addIn(dec, 'v3p-hits', LX ? '' : hitsHtml(r, doc, st), null);   /* layout 2: the chart's L5 / L10 / L20 and the Overview's tiles carry these once */
    var ch = dec.querySelector(':scope > .h-dec-chance'), side = st && st.side ? st.side.toLowerCase() : '';
    if (ch) {
      var baseline = ch.hasAttribute('data-tennis-base');
      var payoutOnly = r.scout && r.scout.ap === 'payout';
      var lean = leanOnly(r) && r.scout.side === side;
      var hold = ch.querySelector('.h-hold-why');
      if (hold) hold.classList.toggle('v3p-hide', lean || /^Player research$/.test(hold.textContent.trim()) || (researchRow(r) && /^Research$/.test(hold.textContent.trim())));   /* a status label, not drawn */
      addIn(ch, 'v3p-lean', lean ? '<span class="h-grade-text">Lean ' + (side === 'over' ? 'Over' : 'Under') + '</span>' : '', null);
      leanSide(ch, r, side);
      /* polish2 (mocks 05 / 10): three labelled cells, Chance <side> + Model estimate | Grade | Stake. The hub's own nodes keep their
         place and text (its stake text stays for screen readers); the labels and the big stake figure are aria-hidden copies */
      ch.classList.add('v3p-cgs');
      var b = ch.querySelector(':scope > b'), word = side === 'over' ? 'Over' : side === 'under' ? 'Under' : '';
      var hubStake = ch.querySelector(':scope > .h-dec-stake'), sv = hubStake ? (/^(?:Stake|Board stake|Grade guide)\s*(\S+)/.exec(hubStake.textContent) || [])[1] : null;
      if (lean) sv = leanUnits(r) + 'U';
      var lab = function (cls, html, ref, before) {
        var n = ch.querySelector(':scope > .' + cls);
        if (!n) { n = document.createElement('span'); n.className = cls; n.setAttribute('data-v3p-block', ''); n.setAttribute('aria-hidden', 'true'); }
        if (n.__html !== html) { n.innerHTML = html; n.__html = html; }
        if (ref) { if (before) { if (n.nextElementSibling !== ref) ref.before(n); } else if (n.previousElementSibling !== ref) ref.after(n); }
        else if (n.parentNode !== ch) ch.appendChild(n);          /* placed once: grid areas set the order, never re-appended */
      };
      if (b) {
        var fin = isFinite(parseFloat(b.textContent));
        var dotaEst = (r.sport === 'dota' || r.dota_estimate) && !(r.scout && r.scout.side);   /* dota-grades-on-1211: a lettered Dota row reads as graded */
        if (L3 && !dotaEst) {
          lab('v3p-cl', payoutOnly ? 'Payout estimate' : (ch.querySelector('.h-form-band') && r.scout.ap === 'history' || ch.querySelector('.h-offered-band') && r.scout.offered_estimate?.kind === 'binary') ? 'Recent form' : baseline ? 'Tennis baseline' : (r.sport === 'cbb' || r.sport === 'nhl') && r.scout && r.scout.rotation_split ? 'Model chance' : 'Grader estimate', b, true);
          lab('v3p-me', fin ? esc('chance of ' + (word ? word + ' ' : '') + (r.offer.line != null ? r.offer.line : '')) : r.scout && r.scout.chance_withheld ? 'Grader shows no chance on this line.' : '', b, false);
        } else if (L2 && !dotaEst) {   /* the Dota strip keeps its owner-approved "Model estimate" caption */
          lab('v3p-cl', payoutOnly ? 'Payout estimate' : baseline ? 'Tennis baseline' : 'Grader chance (model estimate)', b, true);
          lab('v3p-me', fin ? esc((word ? word + ' ' : '') + (r.offer.line != null ? r.offer.line : '')) : r.scout && r.scout.chance_withheld ? 'Grader shows no chance on this line.' : '', b, false);
        } else {
          lab('v3p-cl', 'Chance' + (word ? ' ' + word : ''), b, true);
          lab('v3p-me', fin ? 'Model estimate' : '', b, false);
          /* qa-boards-1210 (boards-12): the hub's Grade cell on a Dota estimate is the same "Model estimate" words: said once, under
             the chance; the Grade cell reads — (no letter on an estimate) */
          var dup = ch.querySelector(':scope > .h-dec-pick');
          if (dup) dup.classList.toggle('v3p-hide', fin && /^model estimate$/i.test(dup.textContent.trim()));
        }
      }
      lab('v3p-gl', payoutOnly || ch.querySelector('.h-offered-band') && r.scout.offered_estimate?.kind === 'binary' ? 'Grade' : ch.querySelector('.h-form-band b') && r.scout.ap === 'history' ? 'Form grade' : baseline ? 'Grade' : ch.querySelector('.h-model-band b') || (r.scout && r.scout.ga && r.scout.side === side) ? 'Model grade' : 'Grade', null);
      var sizeKind = sv && V.stakeLabel ? V.stakeLabel(r.scout, sv.replace(/U$/, '')) : 'Stake';
      lab('v3p-sk', '<span>' + sizeKind + '</span><b class="sc-num">' + esc(sv || '—') + '</b>', null);
      if (hubStake) hubStake.classList.add('v3p-sr');
      /* The compact held-letter grade includes its own units. On this layout
         the explicit Stake cell already displays them and the hub label remains
         available to assistive technology. Keep unrelated grade tags intact. */
      if (L3) ch.querySelectorAll(':scope > .h-dec-pick .h-grade-tag').forEach(function (tag) {
        var amount = tag.textContent.trim();
        if (/^\d+(?:\.\d+)?U$/.test(amount)) tag.classList.toggle('v3p-hide', !!hubStake && amount === sv);
      });
      if (!ch.querySelector(':scope > .h-dec-pick:not(.v3p-hide), :scope > .v3p-lean')) lab('v3p-nog', '—', null); else { var ng = ch.querySelector(':scope > .v3p-nog'); if (ng) ng.remove(); }
      /* layout 3: a line with no chance to show (no forecast, a held one) gets the hub's own words, not a grid of dashes */
      if (L3) { var cb3 = ch.querySelector(':scope > b'); var no3 = !cb3 || !/\d/.test(cb3.textContent || ''), pk3 = ch.querySelector(':scope > .h-dec-pick, :scope > .v3p-lean'); ch.classList.toggle('is-nochance', no3); var hid3 = pk3 && pk3.querySelector('.v3p-hide'), say3 = pk3 ? pk3.textContent.replace(hid3 ? hid3.textContent : '', '').trim() : ''; var me3 = ch.querySelector(':scope > .v3p-me'); ch.classList.toggle('is-void', no3 && !say3 && !(me3 && me3.textContent.trim())); }
    }
    var tg = dec.querySelector(':scope > .h-side-toggle');
    if (tg) tg.querySelectorAll('button[data-id]').forEach(function (bt) {
      /* os-3: a line with no pick (scout.offer_fact not actionable) tags the model's own side "Model", never "Grader" on the side the app offers */
      var nf = r.scout && r.scout.offer_fact && r.scout.offer_fact.actionable === false ? r.scout.offer_fact : null;
      var gs = nf ? nf.model_side : r.scout && r.scout.side, gw = nf ? 'Model' : 'Grader';
      if (r.scout && (r.scout.alternate_until || r.scout.ap === 'payout')) gs = null;
      if (baseline || (!nf && r.sport === 'cbb' && r.scout && r.scout.rotation_split)) gs = null;
      if (r.scout && r.scout.reliability && r.scout.chance_withheld) gs = null;
      var sd = bt.getAttribute('data-id'), want = (r.offer.line != null ? ' ' + r.offer.line : '') + '|' + (gs === sd ? gw : '');
      if (bt.__v3p === want) return;
      bt.__v3p = want;
      bt.querySelectorAll('[data-v3p-block]').forEach(function (x) { x.remove(); });
      if (r.offer.line != null) { var ln = document.createElement('span'); ln.setAttribute('data-v3p-block', ''); ln.setAttribute('aria-hidden', 'true'); ln.className = 'v3p-sl'; ln.textContent = ' ' + r.offer.line; bt.appendChild(ln); }
      if (gs === sd) { var sc = document.createElement('span'); sc.setAttribute('data-v3p-block', ''); sc.className = 'v3p-scoutdot'; sc.setAttribute('aria-hidden', 'true'); sc.textContent = gw; bt.appendChild(sc); }
    });
  }

  /* ---------------------------------------------------------------- the combined bar (sticky at the foot of the card) */
  /* dock-1222: on a phone the bar is one row - the pick, the slip with its count, one Add. The wider card keeps the longer text; both are
     in the markup and player3.css shows one of them. */
  function dockPick(r, st) {
    var per = String(r.market.period_label || ''), odd = per && !/^(full|regulation|match|maps? ?1\D+\d)/i.test(per);
    return '<span class="v3p-dock-pick" aria-hidden="true">' + (V.bookLogo ? V.bookLogo(r.offer.platform) : '') + '<span><b class="sc-num">' + esc((st && st.side ? st.side + ' ' : '') + (r.offer.line != null ? r.offer.line : '')) + '</b> <i>'
      + esc(statOf3(r).replace(/ on maps 1 ?\+ ?2$/i, '') + (odd ? ' · ' + per : '')) + '</i></span></span>';
  }
  function dockSlip() {
    var el = document.querySelector('.sc-v3-tabs [data-v3-count="slip"]'), n = el ? el.textContent.trim() : '';
    return '<button type="button" class="sc-btn v3p-dock-slip" data-v3p="slip"><span class="v3p-dock-l">Slip</span>' + ((V.ICON || {}).slip || '') + '<b class="sc-num v3p-dock-n" data-v3-count="slip"' + (+n > 0 ? '' : ' hidden') + '>' + esc(n || '0') + '</b></button>';
  }
  function dockHtml(r, doc, st, k) {
    var who = '<span class="v3p-dock-who"><b>' + esc(r.player.name) + '</b> ' + esc((st && st.side ? st.side + ' ' : '') + (r.offer.line != null ? r.offer.line + ' ' : '') + statOf3(r)) + '</span>';
    var sub = '';
    if (r.sport === 'cs2' && doc) { var pool = mapPool(r, doc); if (pool.state === 'ok') sub = comboText(r, pool, (SEL[k] || []).filter(function (x) { return pool.by[x] && pool.by[x].n > 0; })); }
    if (!sub) sub = bookAge(r.offer);
    var slip = '<button type="button" class="sc-btn v3p-dock-slip" data-v3p="slip">Slip</button>';
    if (LX) {
      var hub = document.querySelector('#hub-decision [data-hub="detail-add"]'), note = document.querySelector('#hub-decision .h-dec-act small, #hub-decision > .h-dec-note');
      var on = hub && /\bis-on\b/.test(hub.className);
      var own = hub && !on && hub.hasAttribute('data-own-0u');
      var why = hub && hub.disabled && !on && note && note.textContent.trim() ? note.textContent.trim() : '';
      if (hub) return '<div class="sc-dock__ctx">' + who + '<small' + (why ? ' class="v3p-dock-why"' : '') + '>' + esc(why || bookAge(r.offer)) + '</small>' + dockPick(r, st) + '</div>' + dockSlip()
        + '<button type="button" class="v3p-dock-add' + (on ? ' is-on' : '') + '" data-v3p="add"' + (own ? ' data-own-0u aria-label="' + esc((window.scoutSize && scoutSize.on() ? 'Add ' : 'Add 0U: ') + r.player.name + ' ' + hub.textContent.trim().replace(/^Add | at 0U$/g, '') + ', own slip only') + '"' : '') + (hub.disabled ? ' disabled' : '') + '><span class="v3p-dock-l">' + esc(on ? 'On slip ✓' : own && !(window.scoutSize && scoutSize.on()) ? 'Add 0U' : hub.textContent.trim()) + '</span><span class="v3p-dock-s" aria-hidden="true">' + (on ? '<svg viewBox="0 0 16 16"><path d="m3.5 8.4 3 3 6-6.6"/></svg>On slip' : own ? 'Add 0U' : 'Add') + '</span></button>';
      return '<div class="sc-dock__ctx">' + who + (note && note.textContent.trim() ? '<small class="v3p-dock-why">' + esc(note.textContent.trim()) + '</small>' : '') + '</div>' + slip;
    }
    return '<div class="sc-dock__ctx">' + who + (sub ? '<small data-v3p-combo>' + esc(sub) + '</small>' : '') + '</div>' + slip;
  }

  /* ---------------------------------------------------------------- paint (idempotent; survives the hub's repaints) */
  // Only used for locally rendered, delegated controls. Do not detach the
  // thing a member just pressed. Use fresh nodes for a different choice,
  // a different game or a new player. Charts with their own handlers and
  // measurements are rebuilt by splits.restore outside this helper.
  function updatePanel(node, next) {
    if (node.isEqualNode(next)) return;
    if (node.nodeType === 3 && next.nodeType === 3) { node.data = next.data; return; }
    if (node.nodeType !== 1 || node.nodeName !== next.nodeName || node.classList[0] !== next.classList[0] ||
        node.matches('svg,li') || ['studyAction','studyChange','choice','splitAction','field','v3pMap','v3pN','v3pPn',
          'duo','value','face','kind','fold','lr','ladderSide','ladderId','id'].some(function (key) { return node.dataset[key] !== next.dataset[key]; })) {
      node.replaceWith(next);
      return;
    }
    // Photos load independently. Keep them only for the same person or map.
    if (node.hasAttribute('data-face') && node.querySelector('img')) return;
    if (node.dataset.v3pArt && node.dataset.v3pArt === next.dataset.v3pArt && node.dataset.v3pIn) {
      var tick = node.querySelector('.v3p-t3__ck');
      if (tick) tick.textContent = next.querySelector('.v3p-t3__ck').textContent;
      return;
    }
    var value = next.value;
    Array.from(node.attributes).forEach(function (a) {
      if (!next.hasAttribute(a.name) && a.name !== 'open') node.removeAttribute(a.name);
    });
    Array.from(next.attributes).forEach(function (a) {
      if (node.getAttribute(a.name) !== a.value) node.setAttribute(a.name, a.value);
    });
    var old = Array.from(node.childNodes), fresh = Array.from(next.childNodes);
    fresh.forEach(function (child, i) { if (old[i]) updatePanel(old[i], child); else node.appendChild(child); });
    old.slice(fresh.length).forEach(function (child) { child.remove(); });
    if (node.matches('select,input') && node.value !== value) node.value = value;
  }
  // Match the stable parts of the Results and Maps views by role. The plot,
  // range navigation and sortable log may have been decorated since render.
  // Never reuse those wrappers as another result's controls.
  function patchResults(node, next) {
    var at = node.firstChild;
    Array.from(next.childNodes).forEach(function (part) {
      var kind = part.nodeType === 1 && part.classList[0];
      var keep = part.nodeType === 1 && part.matches('.pgs-quick,.v3p-c2,.v3s-tools,.v3s-row,header,.v3p-parlay-strip,.v3p-m3,.v3p-tiles3');
      var same = keep ? at : null;
      while (same && (same.nodeName !== part.nodeName || same.classList[0] !== kind)) same = same.nextSibling;
      if (same) {
        while (at && at !== same) { var skip = at; at = at.nextSibling; skip.remove(); }
        at = same.nextSibling;
        if (same.matches('.v3p-c2,.v3s-tools,.v3p-m3')) {
          if (same.className === part.className && same.getAttribute('aria-label') === part.getAttribute('aria-label')) patchResults(same, part);
          else same.replaceWith(part);
        } else updatePanel(same, part);
      } else if (at && at.isEqualNode(part)) at = at.nextSibling;
      else node.insertBefore(part, at);
    });
    while (at) { var remove = at; at = at.nextSibling; remove.remove(); }
  }
  function el(cls, html, tag) { var n = document.createElement(tag || 'div'); n.className = cls; n.setAttribute('data-v3p-block', ''); n.innerHTML = html; return n; }
  function put(box, cls, html, after) {
    var n = box.querySelector(':scope > .' + cls.split(' ')[0]);
    if (n && n.__html === html && (!after || n.previousElementSibling === after)) return n;
    if (!n) n = el(cls, '');
    if (n.__html !== html) {
      /* iPhone's fixed Line Lab action is a sibling of the scrolling tablist.
         Replacing a research tab must leave that action and its listener intact. */
      if (cls === 'v3p-tabs3' && n.firstElementChild && n.firstElementChild.classList.contains('v3p-tabs3__in')) {
        var rail = n.firstElementChild, next = el('', html).firstElementChild;
        // A new selection needs two attribute changes. Even when one side
        // has no comparable line history, keep the scroller and shared tabs.
        if (rail.childElementCount === next.childElementCount && [].every.call(rail.children, function (b, i) {
          return b.dataset.v3pTab === next.children[i].dataset.v3pTab && b.textContent === next.children[i].textContent;
        })) {
          var selected = next.querySelector('[aria-selected="true"]');
          if (selected) pickTab3(n.parentNode, selected.dataset.v3pTab);
        } else {
          var wanted = Array.from(next.children), available = new Map();
          Array.from(rail.children).forEach(function (b) {
            var key = b.dataset.v3pTab;
            if (wanted.some(function (t) { return t.dataset.v3pTab === key; })) available.set(key, b);
            else b.remove();
          });
          wanted.forEach(function (t, i) {
            var b = available.get(t.dataset.v3pTab) || t;
            if (rail.children[i] !== b) rail.insertBefore(b, rail.children[i] || null);
            if (b.textContent !== t.textContent) b.textContent = t.textContent;
            if (b.getAttribute('aria-selected') !== t.getAttribute('aria-selected')) b.setAttribute('aria-selected', t.getAttribute('aria-selected'));
          });
          rail.__tabsVersion = (rail.__tabsVersion || 0) + 1;
        }
      } else if (SWITCH) swap(n, html);
      else n.innerHTML = html;
      n.__html = html;
    }
    if (after) { if (n.previousElementSibling !== after) after.after(n); } else if (box.lastElementChild !== n) box.appendChild(n);
    return n;
  }
  /* new figures into a block that is on screen: the folds the member opened stay open, the pressed control keeps the focus, a row scrolled
     sideways stays where it was */
  function swap(n, html) {
    var at = function (d, i) { return d.className + '|' + i; }, rows = '.rx-markets,.v3p-pool__strip';
    var open = [].map.call(n.querySelectorAll('details'), function (d, i) { return [at(d, i), d.open]; }), f = document.activeElement, side = [].map.call(n.querySelectorAll(rows), function (e) { return e.scrollLeft; });
    var id = f && n.contains(f) && f.dataset.id && f.dataset.hub ? [f.dataset.hub, f.dataset.id] : null;
    var parent = n.parentElement, head = parent && parent.querySelector(':scope > .h-card-head');
    if (L3 && n.matches('.v3p-top2,.v3p-maps,.v3p-ladder') && head && head.__v3Card && head.__v3Card.doc &&
        head.__v3Card.doc === last.doc && parent.dataset.id === last.id) {
      if (n.matches('.v3p-ladder') && n.firstElementChild) updatePanel(n.firstElementChild, el('', html).firstElementChild);
      else patchResults(n, el('', html));
    } else n.innerHTML = html;
    if (open.length) { var had = {}; open.forEach(function (o) { had[o[0]] = o[1]; }); [].forEach.call(n.querySelectorAll('details'), function (d, i) { var w = had[at(d, i)]; if (w != null && d.open !== w) d.open = w; }); }
    if (side.length) [].forEach.call(n.querySelectorAll(rows), function (e, i) { if (side[i]) e.scrollLeft = side[i]; });
    if (id) [].some.call(n.querySelectorAll('[data-hub][data-id]'), function (b) { if (b.dataset.hub !== id[0] || b.dataset.id !== id[1]) return false; b.focus({preventScroll: true}); return true; });
  }
  function drop(box, cls) { var n = box.querySelector(':scope > .' + cls); if (n) { n.remove(); if (cls === 'v3p-dock') dockFlag(box); } }
  /* Native overflow picker. Keep the tablist, pointer gestures, hub routing and
     iPhone's separate Line Lab action intact. Never refit by scrolling the page. */
  function fitTabPicker(strip) {
    var picker = strip.parentElement.querySelector(':scope > .v3p-picker3');
    if (!picker || !strip.clientWidth) return;
    // Include space occupied by the picker itself, so it can disappear on resize.
    var at = strip.scrollLeft, wide = strip.scrollWidth, seen = strip.clientWidth;
    var fits = wide <= seen + picker.offsetWidth + 1;
    if (fits === picker.hidden) { afterChart(function () { edges3(strip, at > 1, wide - seen > at + 1); }); return; }
    if (cardsOn() && !fits && !at) {
      afterChart(function () {
        picker.hidden = false;
        edges3(strip, false, true);
        // The first tab still fits. A shortcut near the far end can now
        // sit behind All tabs. Reuse the width-change check on the next
        // frame, after the picker has taken its actual space.
        if (strip.firstElementChild && strip.firstElementChild.getAttribute('aria-selected') !== 'true') refitSoon();
      });
      return;
    }
    if (fits && picker.contains(document.activeElement)) {
      var selected = strip.querySelector('[aria-selected="true"]');
      if (selected) selected.focus({preventScroll: true});
    }
    picker.hidden = fits;
    tabEdges3(strip);
  }
  /* cards-1222: a new card's name, tab row and chart are all measured on one frame before it is drawn. The tab row's marks wait until the
     chart has been measured too: what is written in between would have the whole page worked out once more. */
  var chartQ = null;
  function afterChart(fn) { if (chartQ) chartQ.push(fn); else fn(); }
  function edges3(strip, prev, next) { strip.classList.toggle('v3p-can-prev', prev); strip.classList.toggle('v3p-can-next', next); }
  function tabEdges3(strip) {
    var at = strip.scrollLeft;
    edges3(strip, at > 1, strip.scrollWidth - strip.clientWidth > at + 1);
  }
  function tabPicker3(tabs) {
    var strip = tabs.firstElementChild;
    var picker = tabs.querySelector(':scope > .v3p-picker3');
    if (!picker) {
      picker = document.createElement('label');
      picker.className = 'v3p-picker3';
      picker.hidden = true;
      picker.innerHTML = '<span aria-hidden="true">All tabs<svg viewBox="0 0 16 16" width="14" height="14"><path d="m4 6 4 4 4-4" fill="none" stroke="currentColor" stroke-width="1.8" stroke-linecap="round" stroke-linejoin="round"/></svg></span>'
        + '<select aria-label="All research tabs" title="Go to a research tab"></select>';
      picker.lastElementChild.onchange = function () {
        var next = this.value;
        var button = [].find.call(tabs.firstElementChild.children, function (b) { return b.dataset.v3pTab === next; });
        if (button && button.getAttribute('aria-selected') !== 'true') button.click();
      };
      tabs.appendChild(picker);
    }
    var firstBinding = picker.__strip !== strip;
    if (!firstBinding && picker.__tabsVersion === strip.__tabsVersion) return;
    var select = picker.lastElementChild;
    select.options.length = 0;
    Array.prototype.forEach.call(strip.children, function (b) {
      select.add(new Option(b.textContent, b.dataset.v3pTab, false, b.getAttribute('aria-selected') === 'true'));
    });
    picker.__strip = strip;
    picker.__tabsVersion = strip.__tabsVersion;
    // Clip only the text on a partly visible tab. Its label, focus, swipe area
    // and picker option remain available. No layout reads on a scroll event.
    if (picker.__edges) picker.__edges.disconnect();
    if (window.IntersectionObserver) {
      picker.__edges = new IntersectionObserver(function (changes) {
        changes.forEach(function (entry) {
          var b = entry.target, r = entry.boundingClientRect, area = entry.intersectionRect;
          if (!entry.rootBounds || !entry.isIntersecting || area.width >= r.width * .9 || r.width > entry.rootBounds.width) {
            b.removeAttribute('data-tab-edge');
          } else if (entry.intersectionRatio < 1 / 3) {
            // A clipped chevron can look like a stray letter. Keep the tab
            // in the strip for focus and scrolling until the whole mark fits.
            b.dataset.tabEdge = 'sliver';
          } else {
            b.dataset.tabEdge = r.left < entry.rootBounds.left - 1 ? 'back' : 'more';
          }
        });
      }, {root:strip, threshold:[0, 1 / 3, .9, 1]});
      [].forEach.call(strip.children, function (b) { picker.__edges.observe(b); });
    }
    if (firstBinding) strip.addEventListener('scroll', function () { tabEdges3(strip); }, {passive: true});
    if (!cardsOn()) fitTabPicker(strip);          /* cards-1222: measured with the tab in view, on the next frame (paint3) */
  }
  /* ui-qol-1216: a repaint that rebuilds the tab strip leaves it scrolled back at the start, so a tab past the edge (Stats, Ask on a
     phone) became active out of sight. The rebuilt strip goes back to where it was, then moves just far enough to show the active tab
     (no motion under prefers-reduced-motion). Only the strip scrolls: the card and the page stay put, focus is not touched. */
  function tabSeen3(tabs, was, left) {
    var s = tabs && tabs.firstElementChild;
    if (!s || s === was || s.scrollWidth <= s.clientWidth + 1) return;
    if (left) s.scrollLeft = left;
    var a = s.querySelector('[aria-selected="true"]');
    if (!a) return;
    var sr = s.getBoundingClientRect(), ar = a.getBoundingClientRect(), pad = 24, to = s.scrollLeft;
    if (ar.left < sr.left + pad) to += ar.left - sr.left - pad; else if (ar.right > sr.right - pad) to += ar.right - sr.right + pad; else return;
    to = Math.max(0, Math.min(Math.round(to), s.scrollWidth - s.clientWidth));
    var calm = window.matchMedia && window.matchMedia('(prefers-reduced-motion: reduce)').matches;
    // The board shortcut can land a whole strip away. Its first frame
    // should show the selected Ask tab, even during a slow initial paint.
    if (a.dataset.v3pTab === 'ask' && (ar.left >= sr.right || ar.right <= sr.left)) calm = true;
    if (s.scrollTo && !calm) s.scrollTo({left: to, behavior: 'smooth'}); else s.scrollLeft = to;
  }
  /* hc-1 roster-core H2H (h2h_core.py, owner 2026-11-20 "3 people = a team's core"): the doc's h2h counts every series in which he
     faced 3+ of tonight's opponent's current HLTV players, under any team name, plus the same-team meetings. This block, appended
     inside the hub's own H2H section (nothing of the hub's moved or removed), says for each meeting how it counts: the team name
     then, which of tonight's players he faced, the maps, his number per map vs the line. Then his current core's meetings with
     tonight's core that he did not play (score only; his number is "—"). Display only. */
  var mapName = function (m) { var s = String(m || '').replace(/^de_/, ''); return s ? s.charAt(0).toUpperCase() + s.slice(1) : '—'; };
  function h2hCoreHtml(r, hh) {
    if (!hh || !hh.core || !(hh.core.players || []).length) return '';
    var line = +r.offer.line, stat = isHsProp(r) ? 'Headshots' : 'Kills';
    var at = function (v) { return !num(v) || !num(line) ? '—' : v > line ? 'Over' : v < line ? 'Under' : 'Push'; };
    var rows = (hh.series || []).map(function (g) {
      var who = g.via === 'roster' ? (g.faced || []).join(', ') : 'Same team';
      var vals = '<b>' + esc(g.value) + '</b>' + ((g.values || []).length ? '<small class="v3p-h2hmaps">' + esc(g.values.join(' + ')) + '</small>' : '');
      return '<tr><td>' + esc(g.date || '—') + '</td><td><b>' + esc(g.opponent || '—') + '</b><small class="v3p-h2hmaps">' + esc((g.maps || []).map(mapName).join(', ') || '—')
        + '</small></td><td>' + esc(who) + '</td><td class="sc-num">' + vals + '</td><td class="sc-num h-at-' + at(g.value).toLowerCase() + '">' + at(g.value) + '</td></tr>';
    }).join('');
    var tc = (hh.team_core || []).map(function (m) {
      var sc = num(m.maps_won) && num(m.maps_lost) ? m.maps_won + '–' + m.maps_lost : '—';
      return '<tr><td>' + esc(m.date || '—') + '</td><td><b>' + esc((m.team || '—') + ' vs ' + (m.opponent || '—')) + '</b></td><td>' + esc((m.faced || []).join(', ')) + '</td><td class="sc-num">' + esc(sc) + '</td><td class="sc-num">—</td></tr>';
    }).join('');
    var head = function (cols) { return '<thead><tr>' + cols.map(function (c, i) { return '<th scope="col"' + (i >= cols.length - 2 ? ' class="sc-num"' : '') + '>' + esc(c) + '</th>'; }).join('') + '</tr></thead>'; };
    return '<p class="h-history-note">A meeting counts when the player faced 3 or more of tonight’s ' + esc(hh.opponent) + ' players (' + esc(hh.core.players.join(', ')) + '), under any team name, or the same team.</p>'
      + (rows ? '<div class="v3p-tablewrap"><table class="v3p-h2htable">' + head(['Date', 'Opponent then · maps', 'Faced', stat, 'At ' + r.offer.line]) + '<tbody>' + rows + '</tbody></table></div>' : '')
      + (tc ? '<p class="h-history-note">Current team’s core against tonight’s core, without this player:</p><div class="v3p-tablewrap"><table class="v3p-h2htable">' + head(['Date', 'Teams then', 'Faced', 'Maps won', stat]) + '<tbody>' + tc + '</tbody></table></div>' : '');
  }
  function h2hCore(box, r, doc) {
    var sec = box.querySelector('#hub-card-body .h-h2h') || box.querySelector('.h-h2h');
    if (!sec) return;
    addIn(sec, 'v3p-h2hcore', h2hCoreHtml(r, doc && doc.h2h), null);
  }
  /* HLTV only (owner 2026-11-20): the hub's Stats tab panels that print BO3.gg numbers are hidden on the v3 card (the HLTV ones stay):
     "Stats · Maps 1–2 · BO3.gg" whole, and in "Map pool" the BO3.gg table + its note (the HLTV prop-map table stays). The hub's
     nodes are only hidden (class), never moved or removed; the classic card (v3 off) is untouched. */
  function hideBo3(box) {
    var body = box.querySelector('#hub-card-body');
    if (!body) return;
    var st = body.querySelector('.h-fx[data-fx="cs2-stats"]');
    if (st && !st.classList.contains('v3p-hide')) st.classList.add('v3p-hide');
    var mp = body.querySelector('.h-fx[data-fx="cs2-maps"]'), inner = mp && mp.querySelector('.h-fx-body');
    if (!inner || mp.__v3pBo3 === inner.firstChild) return;
    mp.__v3pBo3 = inner.firstChild;
    var kids = [].slice.call(inner.children), lab = -1;
    kids.forEach(function (k, i) { if (lab < 0 && k.classList.contains('h-fx-lab')) lab = i; });
    var bo3 = kids.some(function (k) { return /BO3\.gg/.test(k.textContent || ''); });
    if (!bo3) return;
    if (lab < 0) { mp.classList.add('v3p-hide'); return; }
    kids.slice(0, lab).forEach(function (k) { k.classList.add('v3p-hide'); });
  }
  function mountArts(box) {
    box.querySelectorAll('[data-v3p-art]:not([data-v3p-in])').forEach(function (s) {
      var a = s.getAttribute('data-v3p-art'); s.setAttribute('data-v3p-in', '1');
      if (a) V.mountArt(s, a).catch(function () { /* no scene: the card stays plain */ });
    });
  }

  /* polish2: the Overview's "Likely maps" line (the hub's, HLTV's map chance, written as "62%") says which measure it is, with one
     decimal, and when Grader's veto covers the prop's maps it leads with the same In Maps 1-2 figures the map cards show, so the
     Overview and the cards agree. Only the wording of that one line changes; the hub's "Average kills a map there" part is kept. */
  function likelyMaps(box, r, doc) {
    var body = box.querySelector('#hub-card-body');
    if (!body || r.sport !== 'cs2' || !doc) return;
    var mc = ((doc.map_chances && doc.map_chances.maps) || []).filter(function (x) { return x && num(Number(x.pct)); }).slice(0, 3);
    if (!mc.length) return;
    var w = document.createTreeWalker(body, NodeFilter.SHOW_TEXT, null), t, host = body.querySelector('[data-v3p-lm]');
    while (!host && (t = w.nextNode())) { if (/^\s*Likely maps: /.test(t.nodeValue) && t.parentNode && t.parentNode.firstChild === t) { host = t.parentNode; break; } }
    if (!host) return;
    /* the hub's own wording is kept on the node, so a later paint (the HLTV map read landing after the first paint) rewrites it again */
    if (host.getAttribute('data-v3p-lm') !== host.innerHTML) host.__v3pOrig = host.innerHTML;
    var tail = host.__v3pOrig || host.innerHTML, i = tail.indexOf('. Average ');
    tail = i >= 0 ? tail.slice(i) : '';
    var hltv = mc.map(function (x) { return esc(x.name) + ' <b>' + esc(Number(x.pct).toFixed(1)) + '%</b>'; }).join(' · ');
    var pool = mapPool(r, doc), per = String(r.market.period_label || 'these maps');
    var lead = '';
    if (pool && pool.veto) {
      var top = pool.list.filter(function (m) { return m.inPer || m.inP != null; }).slice(0, 3)
        .map(function (m) { return esc(m.name) + ' <b>' + esc(fx(m.inPer && m.inP == null ? 100 : m.inP, 1)) + '%</b>'; });
      if (top.length) lead = 'Likely in ' + esc(per) + ' (Grader’s simulated veto): ' + top.join(' · ') + '. ';
    }
    var html = lead + (lead ? 'HLTV map chance for the series: ' : 'Likely maps (HLTV map chance): ') + hltv + tail;
    if (host.getAttribute('data-v3p-lm') === host.innerHTML && host.__v3pHtml === html) return;
    host.__v3pHtml = html;
    host.innerHTML = html;
    host.setAttribute('data-v3p-lm', host.innerHTML);
  }

  /* polish2: the Lines tab speaks the card's wording ("checked N min ago"), shows a PrizePicks line once (the hub lists the same
     PrizePicks line again as a bare "Listed" row with no check time, beside its own Standard row) and names the second table for what it
     compares (book prices per side, while the first table's Best follows the line rule) */
  function wordAge(t) { return String(t).replace(/^Seen\s+/, 'checked ').replace(/(\d+)m ago/, '$1 min ago').replace(/(\d+)h ago/, '$1 h ago'); }
  function linesTab(box, r) {
    var body = box.querySelector('#hub-card-body');
    if (!body) return;
    if (r && V.bookLinesTab) V.bookLinesTab(body, r, toText);
    body.querySelectorAll('.h-odds-seen-m, td.h-odds-seen time').forEach(function (n) {
      var w = wordAge(n.textContent); if (n.textContent !== w) n.textContent = w;
    });
    var tb = body.querySelector('.h-odds-table tbody');
    if (tb) {
      var rows = [].slice.call(tb.rows), base = function (tr) { var th = tr.querySelector('th'); return th && th.firstChild ? String(th.firstChild.nodeValue || '').trim() : ''; };
      var lineOf = function (tr) { var td = tr.querySelector('td'); return td ? td.textContent.trim() : ''; };
      rows.forEach(function (tr) {
        var bare = !tr.querySelector('th small') && /^Listed$/.test((tr.cells[2] || {}).textContent || '') && !tr.classList.contains('is-selected');
        var twin = bare && rows.some(function (o) { return o !== tr && base(o) === base(tr) && lineOf(o) === lineOf(tr) && o.querySelector('th small'); });
        if (twin && !tr.classList.contains('v3p-dup')) tr.classList.add('v3p-dup');
      });
    }
    var h = body.querySelector('.h-best-lines h4');
    /* qa-boards-1210 (boards-16): only when a sportsbook price is in it - a CS2 card with only pick'em apps keeps 'Best line per side' */
    if (h && h.textContent === 'Best line per side' && h.closest('.h-best-lines[data-sportsbook]')) h.textContent = 'Best sportsbook price per side';
    /* A card repaint can cross a minute without rebuilding the hub table.
       Recompute each selectable row from its own original offer timestamp. */
    var compactAge = matchMedia('(max-width: 360px)').matches;
    var head = box.querySelector(':scope > .h-card-head'), card = head && head.__v3Card;
    body.querySelectorAll('.h-line-shop tbody td:last-child').forEach(function (n) {
      if (n.children.length) return;
      var seen = card && card.offerAge && n.title && n.parentNode.querySelector('[data-hub="detail-line"]');
      var w = wordAge(seen ? card.offerAge(n.title) : n.textContent);
      if (compactAge) w = w.replace(/(\d+) min ago$/, '$1m ago');
      if (n.textContent !== w) n.textContent = w;
    });
    body.querySelectorAll('.h-best-lines .h-history-note').forEach(function (n) {
      var f = n.firstChild;
      if (f && f.nodeType === 3 && /^Across 1 books:/.test(f.nodeValue)) f.nodeValue = f.nodeValue.replace(/^Across 1 books:/, 'Across 1 book:');
    });
  }
  /* v3names-1201: the name in the card's header is never cut. A name that fits at the approved 30px keeps it (no inline size); a word
     wider than the header's name column (e.g. 'Antetokounmpo' at 320px) steps the size down until the name fits, to 17px at the least,
     and only then breaks inside the word. Re-checked when the width or the fonts change (one header, a few layout reads). */
  var FIT_MAX = 30, FIT_MIN = 17;
  function fitName(h3) {
    if (!h3) return;
    var s = h3.style;
    if (s.fontSize) s.fontSize = '';
    if (s.overflowWrap) s.overflowWrap = '';
    if (h3.scrollWidth <= h3.clientWidth + 1) return;
    var px = Math.max(FIT_MIN, Math.min(FIT_MAX - 1, Math.floor(FIT_MAX * h3.clientWidth / h3.scrollWidth)));
    s.fontSize = px + 'px';
    while (h3.scrollWidth > h3.clientWidth + 1 && px > FIT_MIN) { px -= 1; s.fontSize = px + 'px'; }
    if (h3.scrollWidth > h3.clientWidth + 1) s.overflowWrap = 'anywhere';
  }
  var fitQ = 0;
  function refit() {
    fitQ = 0;
    fitName(document.querySelector('#hub-detail > .h-card-head > .h-card-id h3'));
    // Restore a selection only on a newly built strip or a real width change.
    // Vertical scroll and a member's own horizontal browsing stay untouched.
    var strip = document.querySelector('#hub-detail > .v3p-tabs3 > .v3p-tabs3__in');
    if (strip) fitTabPicker(strip);
    if (cardsOn() && strip && strip.firstElementChild) {
      /* cards-1222: a new row opens on its first tab, which is in view: nothing to measure or move */
      if (!strip.__fitWidth && strip.firstElementChild.getAttribute('aria-selected') === 'true') { strip.__fitWidth = -1; return; }
      if (strip.__fitWidth === -1) { strip.__fitWidth = strip.clientWidth; return; }
    }
    if (!strip || !strip.clientWidth || strip.__fitWidth === strip.clientWidth) return;
    strip.__fitWidth = strip.clientWidth;
    if (strip.scrollWidth <= strip.clientWidth) return;
    var active = strip.querySelector('button[aria-selected="true"]');
    if (!active) return;
    var a = active.getBoundingClientRect(), b = strip.getBoundingClientRect();
    if (a.left < b.left || a.right > b.right) strip.scrollLeft += (a.left + a.right - b.left - b.right) / 2;
  }
  function refitSoon() { if (!fitQ) fitQ = requestAnimationFrame(refit); }
  window.addEventListener('resize', refitSoon, {passive: true});
  try { if (document.fonts) { document.fonts.addEventListener('loadingdone', refitSoon); document.fonts.ready.then(refitSoon); } } catch (e) { /* no font events: the size set at paint stays */ }
  /* ---------------------------------------------------------------- cl-1 card layout 2 (owner 2026-12-03 card audit; display only)
     "Better organization, not more boxes." Off by default: ?card=2 turns it on for this browser (localStorage 'scout-card-layout'),
     ?card=1 turns it off. Nothing about the pick is worked out here and no request is added. With it on, the card reads top to bottom:
       1 identity + match (the head and the match strip, compact)
       2 the selected prop: the hub's own decision strip (line, book, side, chance, letter, stake, projection, Add) — the ONE summary;
         the v3 pick summary that mirrored it is not drawn
       3 the results chart: his recent results against the line on screen, L5 / L10 / L20, each bar a result (tap = date, opponent,
         per-map numbers). Past results at today's line: the caption says a past hit rate is not a predicted chance
       4 three facts with fixed definitions (never chosen for strength): Grader's number against the line, the last-10 split on both
         sides, and the maps / recent-form context. Each is tagged Supports / Against / Context for the side on screen
       5 the hub's tabs; under them the research the lead used to carry: CS2 maps + combine + two-map history on Overview, the stat
         grid and the sample counts on Stats
     A withheld chance (scout.chance_withheld, cw-1204) prints "Grader shows no chance on this line." and never a number. */
  var LAY = (function () {
    var DEF = /^[123]$/.test(String(window.scoutCardDefault || '')) ? String(window.scoutCardDefault) : '1';   /* the server's default (ui_v3.head, SCOUT_CARD_LAYOUT); ?card=N still picks per browser */
    try {
      var q = /[?&]card=([123])\b/.exec(location.search);
      if (q) localStorage.setItem('scout-card-layout', q[1]);
      return localStorage.getItem('scout-card-layout') || DEF;
    } catch (e) { return DEF; }
  })();
  /* cl-7 (owner 2026-12-03, "structural redesign"): layout 3 = selection rail + one research view at a time. It shares layout 2's data
     helpers (LX) and none of its styles (class v3p-l3, web/v3/player3.css). Off by default: ?card=3. */
  var L2 = LAY === '2', L3 = LAY === '3', LX = L2 || L3;
  var CHN = {}, CHSEL = {};
  /* A failed map photo can use the matching illustration. Only change
     the media layer, never the member's selection or its checkmark. */
  var PHOTO = {dust2: 1, mirage: 1, inferno: 1, nuke: 1, ancient: 1, anubis: 1, train: 1, overpass: 1, cache: 1, vertigo: 1};
  document.addEventListener('error', function (e) {
    var t = e.target;
    if (!t || t.tagName !== 'IMG' || !t.closest || !t.closest('.v3p-map2__art,.v3p-art')) return;
    var scene = t.closest('.v3p-t3__scene');
    t.remove();
    if (scene && scene.dataset.v3pArt) {
      V.mountArt(scene, scene.dataset.v3pArt).catch(function () { /* tile keeps its map name */ });
    }
  }, true);
  /* cl-6: official champion (LoL) / hero (Dota 2) art beside what he PLAYED. A name with no picture on file shows its initials; a
     picture is never guessed. Everything here is past games: nothing says what will be drafted tonight. */
  var POOLSEL = {};
  function artHtml(kind, name, cls) {
    var src = window.ScoutArt && name ? window.ScoutArt.src(kind, name) : null, w = kind === 'hero' ? 64 : 48, h = kind === 'hero' ? 36 : 48;
    var ini = String(name || '?').replace(/[^A-Za-z0-9 ]/g, '').split(/\s+/).map(function (x) { return x.charAt(0); }).join('').slice(0, 2).toUpperCase() || '?';
    return '<span class="v3p-art v3p-art--' + kind + (cls ? ' ' + cls : '') + '" aria-hidden="true"><em>' + esc(ini) + '</em>' + (src ? '<img src="' + src + '" width="' + w + '" height="' + h + '" alt="" loading="lazy" decoding="async">' : '') + '</span>';
  }
  /* {kind, unit, games: [{name, value, k, d, a}], span} of the games the pool strip counts: LoL = the games of the series the chart shows;
     Dota = the newest per-game rows the card already lists */
  function poolOf(r, doc, id) {
    if (!doc) return null;
    if (r.sport === 'lol') {
      var all = series(doc), list = all.slice(0, chartN(id, all).n), games = [];
      list.forEach(function (g, si) { (g.champs || []).forEach(function (c, i) { if (c) games.push({name: c, value: g.values ? g.values[i] : null, si: si}); }); });
      return games.length ? {kind: 'champ', word: 'Champions', games: games, span: 'last ' + list.length + ' ' + unitOf(r, list.length), stat: r.market.stat_label || ''} : null;
    }
    if (r.sport === 'dota') {
      var pd = doc.player_data, rows = pd && Array.isArray(pd.games) ? pd.games.slice(0, 20) : [];
      var gs = rows.filter(function (g) { return g && g.hero; }).map(function (g) { return {name: g.hero, k: g.kills, d: g.deaths, a: g.assists}; });
      return gs.length ? {kind: 'hero', word: 'Heroes', games: gs, span: 'last ' + gs.length + ' ' + (gs.length === 1 ? 'map' : 'maps')} : null;
    }
    return null;
  }
  function poolHtml(r, doc, id) {
    var p = poolOf(r, doc, id);
    if (!p) return '';
    var by = {}, order = [];
    var seen = {};   /* two spellings of one character are one chip (the first spelling seen names it) */
    p.games.forEach(function (g) { var k = window.ScoutArt ? window.ScoutArt.key(p.kind, g.name) : g.name; if (!seen[k]) { seen[k] = g.name; by[g.name] = []; order.push(g.name); } by[seen[k]].push(g); });
    order.sort(function (a, b) { return by[b].length - by[a].length; });
    var sel = POOLSEL[id] && by[POOLSEL[id]] ? POOLSEL[id] : null;
    var cnt = function (n) { return n + (p.kind === 'hero' ? (n === 1 ? ' map' : ' maps') : (n === 1 ? ' game' : ' games')); };
    var mean = function (xs) { xs = xs.filter(num); return xs.length ? xs.reduce(function (a, b) { return a + b; }, 0) / xs.length : null; };
    var chips = order.map(function (nm) {
      var n = by[nm].length;
      return '<button type="button" class="v3p-pool__chip" data-v3p-pool="' + esc(nm) + '" aria-pressed="' + (nm === sel) + '" aria-label="' + esc(nm + ', ' + cnt(n)) + '">'
        + artHtml(p.kind, nm) + '<span><b>' + esc(nm) + '</b><small class="sc-num">' + cnt(n) + '</small></span></button>';
    }).join('');
    var note;
    if (sel) {
      var gs = by[sel], n = gs.length, bits = [cnt(n) + ' in the ' + p.span];
      if (p.kind === 'champ') { var m = mean(gs.map(function (g) { return g.value; })); if (m != null) bits.push('average ' + fx(m, 1) + ' ' + p.stat + ' a game'); }
      else { var k = mean(gs.map(function (g) { return g.k; })), d = mean(gs.map(function (g) { return g.d; })), a = mean(gs.map(function (g) { return g.a; })); if (k != null && d != null && a != null) bits.push('average K/D/A ' + fx(k, 1) + ' / ' + fx(d, 1) + ' / ' + fx(a, 1)); }
      note = '<p class="v3p-pool__note" aria-live="polite"><b>' + esc(sel) + '</b> ' + esc(bits.join(', ')) + '.' + (p.kind === 'champ' ? ' The chart marks those series.' : '') + '</p>';
    } else note = '<p class="v3p-pool__note" aria-live="polite">Tap one to see the player’s numbers on it.</p>';
    return '<section class="v3p-pool" aria-label="' + esc(p.word + ' played') + '"><header><h4>' + esc(p.word) + ' played</h4><p>' + esc(cap1(p.span)) + '. Past games only: the draft is set when the game starts.</p></header>'
      + '<div class="v3p-pool__strip">' + chips + '</div>' + note + '</section>';
  }

  function sideOf(r, st) {
    var s = st && st.side ? String(st.side).toLowerCase() : '';
    if (s !== 'over' && s !== 'under') s = r.scout && r.scout.side;
    return s === 'over' || s === 'under' ? s : null;
  }
  var cap1 = function (s) { return s ? s.charAt(0).toUpperCase() + s.slice(1) : ''; };
  var shortDate = function (s) { var m = /^(\d{4})-(\d\d)-(\d\d)/.exec(String(s || '')); return m ? ['Jan', 'Feb', 'Mar', 'Apr', 'May', 'Jun', 'Jul', 'Aug', 'Sep', 'Oct', 'Nov', 'Dec'][+m[2] - 1] + ' ' + (+m[3]) : ''; };
  function split(list, line) {
    var o = 0, u = 0, p = 0;
    list.forEach(function (g) { if (g.value > line) o++; else if (g.value < line) u++; else p++; });
    return {n: list.length, over: o, under: u, push: p, dec: o + u};
  }
  function median(xs) { var s = xs.slice().sort(function (a, b) { return a - b; }), m = Math.floor(s.length / 2); return s.length ? (s.length % 2 ? s[m] : (s[m - 1] + s[m]) / 2) : null; }
  function niceTop(v) {
    if (!(v > 0)) return 1;
    var p = Math.pow(10, Math.floor(Math.log(v) / Math.LN10)), m = v / p, c = [1, 1.5, 2, 2.5, 3, 4, 5, 6, 8, 10];
    for (var i = 0; i < c.length; i++) if (m <= c[i] + 1e-9) return c[i] * p;
    return 10 * p;
  }
  /* the window on screen: the member's pick, else the hub's own History window (Overview), else 10; never more than the results on file */
  function chartN(id, all) {
    var sizes = L3 && V.splits ? [5, 10, 15, 20, 'all'] : [5, 10, 20].filter(function (n, i, a) { return i === 0 || all.length > a[i - 1]; });
    var want = CHN[id];
    if (!want) { var hb = document.querySelector('#hub-card-body [data-hub="history-window"][aria-pressed="true"]'); want = hb ? +hb.getAttribute('data-id') : 10; }
    var chosen = sizes.indexOf(want) >= 0 ? want : sizes[sizes.length - 1];
    return {sizes: sizes, chosen: chosen, n: chosen === 'all' ? all.length : Math.min(chosen, all.length)};
  }
  var STATE_WORD = {'is-hit': 'Hit', 'is-miss': 'Miss', 'is-push': 'Push', 'is-over': 'Over', 'is-under': 'Under'};
  /* The Underdog NFL line and actual components have different units. Never
     put the offered line across a chart of yards, catches or tackles. */
  /* A two-player line is one contract. Only the worker can certify that two
     results were from the same game. Never zip the two most recent lists. */
  function pairGames(r, doc) {
    var d = doc && doc.pair_history, o = r && r.offer, m = r && r.market, raw = doc && doc.record;
    var cfb = r && r.sport === 'cfb', nfl = r && r.sport === 'nfl';
    var split = nfl && d && d.stat === 'field_goals' && m && ['first_half','second_half','q1'].includes(m.period);
    var plays = nfl && d && (split || ['fg_yards','fg_short'].includes(d.stat));
    if (!d || !o || !m || !raw || !raw.offer || !raw.market || !raw.player || !r.player || (!cfb && !nfl && r.sport !== 'nba')
        || raw.sport !== r.sport || raw.player.id !== r.player.id || !o.offer_id || o.offer_id !== raw.offer.offer_id
        || o.revision !== raw.offer.revision || raw.offer.line !== o.line || raw.offer.platform !== o.platform
        || m.stat !== raw.market.stat || m.period !== raw.market.period ||
          (cfb ? m.stat !== 'combo_' + d.stat : !/^pp_combo_[0-9a-f]{16}$/.test(m.stat))
        || (!split && m.period !== 'full_game') || d.period !== m.period || o.platform !== 'prizepicks' || d.platform !== o.platform
        || !num(o.line) || d.line !== o.line || d.source !== (plays ? 'ESPN final boxes and plays' : 'ESPN final box scores') || doc.kept
        || !Array.isArray(d.players) || d.players.length !== 2 || !Array.isArray(d.common) || d.common.length > 10) return '';
    if (nfl && (d.offer_id !== o.offer_id || d.revision !== o.revision || d.market !== m.stat ||
        (m.period === 'q1' && m.stat !== 'pp_combo_36db7a16e2cbb328') ||
        !r.event || d.event !== r.event.id || !raw.event || d.event !== raw.event.id ||
        !num(d.valid_until) || d.valid_until <= Date.now()/1000 ||
        ((m.period === 'q1' || ['fg_long','fg_short'].includes(d.stat)) && d.common.length))) return '';
    var labels = nfl ? {pass_yds:'Pass Yards (Combo)', rush_yds:'Rush Yards (Combo)', rec_yds:'Receiving Yards (Combo)',
      field_goals:'FG Made (Combo)', kicking_points:'Kicking Points (Combo)', punts:'Punts (Combo)',
      punt_touchbacks:'Punt Touchbacks (Combo)', fg_long:'Longest FG Made Yds (Combo)',
      fg_short:'Shortest FG Made Yds (Combo)', fg_yards:'Field Goal Yards (Combo)'} :
      cfb ? {pass_yds:'Pass Yards (Combo)', rush_yds:'Rush Yards (Combo)', rec_yds:'Receiving Yards (Combo)'} :
      {points:'Points', assists:'Assists', rebounds:'Rebounds', threes:'3PTM'};
    if (!Object.prototype.hasOwnProperty.call(labels, d.stat) || labels[d.stat] !== m.stat_label) return '';
    function before(x) {
      return typeof x === 'string' && /^\d{4}-\d\d-\d\d$/.test(x) && !!r.event && x < String(r.event.start_utc).slice(0,10)
        && !isNaN(Date.parse(x)) && new Date(x).toISOString().slice(0,10) === x;
    }
    function value(x) {
      if (!Number.isInteger(x)) return false;
      if (!nfl) return cfb ? Math.abs(x) <= 1500 : x >= 0 && x < 200;
      if (['pass_yds','rush_yds','rec_yds'].includes(d.stat)) return Math.abs(x) <= 1500;
      if (['fg_long','fg_short'].includes(d.stat)) return x >= 10 && x <= 85;
      return d.stat === 'fg_yards' ? x >= 10 && x <= 1500 : x >= 0 && x <= 100;
    }
    function date(x) {
      return '<time datetime="'+esc(x)+'">'+esc(new Date(x).toLocaleDateString('en-US',{month:'short',day:'numeric',timeZone:'UTC'}))+'</time>';
    }
    var ps = d.players, same = d.common;
    if (!ps.every(function(p) {
      return p && (nfl ? /^nfl:player:espn:\d+$/ : cfb ? /^cfb:espn:\d+$/ : /^nba:player:espn:\d+$/).test(p.id) && typeof p.name === 'string' && p.name.trim()
        && typeof p.team === 'string' && p.team && Array.isArray(p.games) && p.games.length > 0 && p.games.length <= 5
        && p.games.every(function(g,i) {return g && before(g.date) && (!i || g.date < p.games[i-1].date)
          && typeof g.opponent === 'string' && g.opponent && value(g.value);});
    }) || ps[0].id === ps[1].id || ps.map(function(p){return p.name;}).join(' + ') !== r.player.name) return '';
    if (cfb && (!Array.isArray(r.pair_verified) || r.pair_verified.length !== 2 ||
        ps.some(function(p,i) {return r.pair_verified[i] !== p.id;}))) return '';
    if (!same.every(function(g,i) {
      return g && before(g.date) && (!i || g.date < same[i-1].date) && Array.isArray(g.parts)
        && g.parts.length === 2 && g.parts.every(value) && g.parts[0] + g.parts[1] === g.value;
    })) return '';
    var ceiling = Math.max(1, o.line, ...same.map(function(g){return g.value;}));
    var floor = Math.min(0, o.line, ...same.map(function(g){return g.value;}));
    var numbers = ps.flatMap(function(p){return p.games.map(function(g){return g.value;});});
    var top = Math.max(1, ...numbers), low = Math.min(0, ...numbers);
    var signed = low < 0;
    function position(v) {return ((v - floor)/(ceiling - floor)*100).toFixed(3)+'%';}
    function plate(p, index) {
      var n = p.games.length;
      var avg = p.games.reduce(function(a,g){return a+g.value;},0)/n;
      var bars = p.games.slice().reverse().map(function(g){
        var label = g.date+' vs '+g.opponent+' · '+g.value;
        var height = Math.round(Math.abs(g.value)/(top-low)*32);
        var mark = '<i style="--stat:'+height+'px"></i>';
        if (signed) mark = '<span class="v3p-pair__signed'+(g.value < 0 ? ' negative':'')+'" style="--origin:'+Math.round(top/(top-low)*32)+'px">'+mark+'</span>';
        return '<span title="'+esc(label)+'"><b>'+esc(g.value)+'</b>'+mark+'<small>'+esc(g.opponent)+'</small></span>';
      }).join('');
      return '<div class="v3p-pair__side is-'+index+'"><strong>'+esc(p.name)+'</strong><div class="v3p-pair__team"><span>'+esc(p.team)+'</span><b>'+avg.toFixed(1)+' <small>avg</small></b></div>'
        +'<div class="v3p-pair__form" aria-hidden="true">'+bars+'</div></div>';
    }
    function meeting(g) {
      var bars = g.parts.map(function(v,i){return '<i class="is-'+i+'" style="width:'+(v/ceiling*100).toFixed(3)+'%"></i>';}).join('');
      // With a yardage loss, draw the net total from zero instead of
      // inventing a positive segment. Keep both exact contributions above.
      if (floor < 0 || g.parts.some(function(v){return v < 0;})) {
        bars = '<i style="position:absolute;height:100%;left:'+position(Math.min(0,g.value))+';right:calc(100% - '+position(Math.max(g.value,0))+')"></i>';
      }
      return '<div class="v3p-pair__meeting"><div>'+date(g.date)+'<span><b class="is-0">'+g.parts[0]+'</b>'+(g.parts[1] < 0 ? ' − ' : ' + ')+'<b class="is-1">'+Math.abs(g.parts[1])+'</b></span><strong>'+g.value+' <small>'
        +(g.value === o.line ? 'At line' : g.value > o.line ? 'Over' : 'Under')+'</small></strong></div><div class="v3p-pair__range" aria-hidden="true">'
        +bars+'<span style="left:'+position(o.line)+'"></span></div></div>';
    }
    var single = ps.every(function(p) {return p.games.length === 1;});
    var sample = single ? '1 game each' : ps[0].games.length === ps[1].games.length ? 'Last '+ps[0].games.length+' each' : 'Recent games';
    var both = same.length ? '<div class="v3p-pair__past"><div><strong>Played in the same game</strong><span>Line '+esc(o.line)+'</span></div>'
      +same.map(meeting).join('')+'<small>'+same.length+(same.length===1?' game':' games')+' on file at today’s line</small></div>' : '';
    var period = split ? ({q1:'First quarter',first_half:'First half',second_half:'Second half'})[m.period] : 'Full game';
    if (nfl && m.period === 'q1') period += ' · Quarters with a recorded kick';
    if (nfl && ['fg_long','fg_short','fg_yards'].includes(d.stat)) period += ' · Games with a made FG';
    return '<section class="v3p-c2 v3p-pair" aria-label="Two-player results"><header><div><h4>Two-player form</h4>'
      +'<p>'+esc(labels[d.stat])+' · '+period+'</p></div><span>'+sample+'</span></header>'
      +'<div class="v3p-pair__both">'+ps.map(plate).join('')+'</div>'
      +(single ? '' : '<div class="v3p-pair__caption">Each player’s games, latest on the right</div>')+both
      +'<details><summary>Game log <span>ESPN</span></summary><div class="v3p-pair__both">'+ps.map(function(p,i){
        return '<div class="is-'+i+'"><strong>'+esc(p.name)+'</strong>'+p.games.map(function(g){
          return '<div class="v3p-pair__match">'+date(g.date)+' <span>'+esc(g.opponent)+'</span> <b>'+g.value+'</b></div>';
        }).join('')+'</div>';
      }).join('')+'</div></details></section>';
  }
  function componentGames(r, doc) {
    var d = doc && doc.related_boxes, gs = d && d.games, labels = d && d.labels;
    if (!r || !r.inventory_only || r.sport !== 'nfl' || !Array.isArray(gs) || !gs.length ||
        !Array.isArray(labels) || labels.length < 5 || labels.length > 6 ||
        !gs.every(function (g) {return Array.isArray(g) && Array.isArray(g[2]) && g[2].length === labels.length;})) return '';
    var defense = d.kind === 'defense', opp = r.player.opponent;
    var first = d.kind === 'runner' ? [0,1,4] : d.kind === 'passer' ? [1,2,4] : [0,1,2];
    var other = labels.map(function (_,i) {return i;}).filter(function (i) {return first.indexOf(i)<0;});
    function table(cols) {
      function stat(g, i) { return num(g[2][i]) ? esc(g[2][i]) : '<span aria-label="Not reported">—</span>'; }
      return '<table aria-label="Final box scores"><thead><tr><th scope="col">Game</th>' +
        cols.map(function (i) {return '<th scope="col">' + esc(labels[i]) + '</th>';}).join('') +
        '</tr></thead><tbody>' + gs.map(function (g) {
          return '<tr'+(g[1]===opp?' class="same-opp"':'')+'><th scope="row"><time datetime="'+esc(g[0])+'">' +
            esc(g[0].slice(5).replace('-', '/'))+'</time> '+esc(g[1])+'</th>'+
            cols.map(function (i) {return '<td>'+stat(g,i)+'</td>';}).join('')+'</tr>';
        }).join('')+'</tbody></table>';
    }
    var same = gs.filter(function(g) {return g[1]===opp;}).length;
    return '<section class="v3p-c2 v3p-source-log" aria-label="Player game log"><header><div><h4>'+
      (defense?'Defensive production':'Offensive production')+'</h4><p class="v3p-c2__ctx">ESPN · '+gs.length+
      (gs.length===1?' final box score':' final box scores')+(same?' · '+same+' vs '+esc(opp):'')+'</p></div></header>'+
      table(first)+'<details><summary>'+other.map(function(i){return esc(labels[i]);}).join(' · ')+'</summary>'+
      table(other)+'</details><p class="v3p-c2__ctx">'+esc(r.scout.validation.detail)+'</p></section>';
  }

  /* Both windows use this card's existing, newest-first series for this exact stat and
     period. No extra reads or picks. A tie at today's line is shown apart, never a loss.
     We require two full windows and never substitute a component or a partial series. */
  function formCompare3(r, all, line, side, n, stat, per) {
    if (!L3 || !Array.isArray(all) || all.length < 10) return '';
    var width = n >= 20 ? 10 : 5;
    var a = all.slice(0, width), b = all.slice(width, width * 2);
    if (b.length !== width || a.concat(b).some(function (g) { return !Number.isFinite(g.value); })) return '';
    var stats = function (games) {
      var v = games.map(function (g) { return g.value; });
      var totals = line == null ? null : split(games, line);
      return {avg:v.reduce(function (s, x) { return s + x; }, 0) / v.length, mid:median(v),
        hi:Math.max.apply(null, v), lo:Math.min.apply(null, v), totals:totals};
    };
    var now = stats(a), prev = stats(b);
    var max = Math.max(now.hi, prev.hi, line || 0);
    var row = function (label, x, y, left, right, top) {
      /* Use one zero-based scale across both windows. Negative or missing values
         are printed directly instead of drawing a misleading magnitude. */
      var bars = x != null && y != null && x >= 0 && y >= 0 && top > 0;
      var leg = function (cls, val, txt) {
        return '<div class="mp-side mp-' + cls + '"><b>' + esc(txt) + '</b>' +
          (bars ? '<i aria-hidden="true"><i style="width:' + Math.min(100, 100 * val / top).toFixed(2) + '%"></i></i>' : '') + '</div>';
      };
      return '<div class="mp-compare">' + leg('a', x, left) + '<span>' + esc(label) + '</span>' + leg('b', y, right) + '</div>';
    };
    var rows = row('Average', now.avg, prev.avg, fx(now.avg, lowCount(r)), fx(prev.avg, lowCount(r)), max)
      + row('Median', now.mid, prev.mid, raw(now.mid), raw(prev.mid), max);
    if (line != null) {
      var count = function (s, key) { return s.dec ? s[key] + '/' + s.dec : '—'; };
      var rate = function (s, key) { return s.dec ? s[key] / s.dec : null; };
      var l = now.totals, p = prev.totals;
      (side === 'over' || side === 'under' ? [side] : ['over', 'under']).forEach(function (k) {
        rows += row(cap1(k) + ' ' + line, rate(l, k), rate(p, k), count(l, k), count(p, k), 1);
      });
      if (l.push || p.push) rows += row('Pushes', l.push, p.push, String(l.push), String(p.push), width);
    }
    var caption = [stat, per].filter(Boolean).join(' · ');
    var pushNote = now.totals && (now.totals.push || prev.totals.push) ? ' Pushes are excluded from the hit counts.' : '';
    return '<section class="mp-form" aria-label="Recent form comparison"><header><h4>Form comparison</h4>' +
      '<small>' + esc(caption) + '</small></header><div class="mp-windows"><strong>Last ' + width + '</strong>' +
      '<span>' + esc(unitOf(r, width)) + '</span><strong>Previous ' + width + '</strong></div>' + rows +
      '<p>Based on the last ' + (width * 2) + ' ' + esc(unitOf(r, width)) + ' on file.' + pushNote + '</p></section>';
  }
  /* Grader's own projection as a dashed bar right of the games: only beside results of the offer's own period at the offer's own line, and
     never where the chance is held back or the player is out, changed role or stands on an old price. A side line ("Graded at 30.5") is the
     same player on the same day and keeps it. Form numbers are no projection and get no bar. */
  var NO_PROJ = /ruled out|injured|suspend|not in the lineup|role change|price/i;
  function chartProj(r, study) {
    var s = r.scout || {}, h = s.hold || {}, scope = (r.history || {}).scope;
    var signed = (r.sport === 'nhl' && r.market.stat === 'plus_minus') || /fantasy/i.test(r.market.stat_label || '');
    if (!L3 || s.ap === 'payout' || !num(s.projection) || (!signed && s.projection <= 0) || s.chance_withheld || (s.offer_fact || {}).chance_withheld || r.forecast_pending) return null;
    if (!s.std && NO_PROJ.test(h.short || h.label || '')) return null;
    if (study ? study.changed || !study.comparable : scope && r.market.period && !samePeriod3(r, null)) return null;
    return s.projection;
  }
  /* Provider-specific scoring. Never carry a profile across a player, period,
     offer, lineup or custom history filter. The bars above choose the game. */
  /* Compare available thresholds on the same game log. Research never mutates
     the selected wager or a player's choice of maps, split, app or side. */
  var ladderChoice = null, ladderExpiry = null;
  function ladderTime() { return window.scoutNow ? window.scoutNow() : Date.now(); }
  function lineEnd(r, now) {
    var o = r && r.offer, e = r && r.event;
    if (!o || !e || !r.market || !r.player || !r.player.id || !r.player.key || !e.id || !r.market.stat || !r.market.period ||
        !num(o.line) || !o.offer_id || !o.revision || r.stale || r.withdrawn || r.suspended || r.closed || r.locked ||
        o.stale || o.withdrawn || o.suspended || o.closed || o.locked || o.open === false ||
        /^(?:suspended|expired|withdrawn|inactive|closed|locked|cancelled|canceled|paused)$/i.test(o.status || '') ||
        e.started || e.locked || (e.status && !['scheduled','pregame','upcoming'].includes(e.status)) ||
        !['fresh','ok','ready','live'].includes((r.state || {}).kind) || !(Date.parse(o.seen_at) <= now) ||
        !(o.over && o.over.offered === true || o.under && o.under.offered === true)) return 0;
    var end = Math.min(Date.parse(e.start_utc), Date.parse(e.lock_utc || e.start_utc));
    if (o.expires_at != null) end = Math.min(end, Date.parse(o.expires_at));
    if (r.inventory_only || r.inventory_until != null) end = Math.min(end, num(r.inventory_until) ? r.inventory_until * 1000 : 0);
    if (r.price_ladder_only && (r.slip_ok !== false || !r.view_only || !r.research_only ||
        (!o.expires_at && !num(r.inventory_until)))) return 0;
    return now < end ? end : 0;
  }
  function samePlayer(a,b) {
    return a.sport === b.sport && a.event.id === b.event.id && a.player.id === b.player.id && a.player.key === b.player.key &&
      Date.parse(a.event.start_utc) === Date.parse(b.event.start_utc);
  }
  // A PP standard may have a provider ID while its other market uses an
  // official ID. This reciprocal proof is exclusively for More PrizePicks lines.
  function pairedCard(a,b,now) {
    var x = a && a.pp_card_pair, y = b && b.pp_card_pair;
    if (!Array.isArray(x) || !Array.isArray(y) || x.length !== 3 || y.length !== 3 ||
        !/^[a-f0-9]{32}$/.test(x[0]) || x[0] !== y[0] || !num(x[2]) || !num(y[2]) ||
        !(now < Math.min(x[2],y[2])) || !lineEnd(a,now) || !lineEnd(b,now)) return false;
    var std = a.price_ladder_only ? b : a, alt = std === a ? b : a;
    return a.sport === 'cfb' && b.sport === a.sport && a.offer.platform === 'prizepicks' &&
      b.offer.platform === a.offer.platform && a.offer.seen_at === b.offer.seen_at &&
      a.player.key === a.player.id && b.player.key === b.player.id && x[1] === b.player.id && y[1] === a.player.id &&
      a.event.id === b.event.id && a.event.start_utc === b.event.start_utc && a.player.team === b.player.team &&
      a.player.opponent === b.player.opponent && a.player.name === b.player.name &&
      !std.price_ladder_only && alt.price_ladder_only === true && std.market.line_type === 'standard' &&
      /^(goblin|demon)$/.test(alt.market.line_type) && /^cfb:prizepicks:[1-9]\d*$/.test(std.player.id) &&
      /^cfb:espn:[1-9]\d*$/.test(alt.player.id) && /^cfb:espn:[1-9]\d*$/.test(a.event.id);
  }
  function sameQuote(a,b) {
    return samePlayer(a,b) && keyOf(a) === keyOf(b) && a.offer.revision === b.offer.revision && a.offer.line === b.offer.line &&
      a.market.stat === b.market.stat && a.market.period === b.market.period && a.market.line_type === b.market.line_type &&
      ['over','under'].every(function (side) {
        var x = a.offer[side] || {}, y = b.offer[side] || {};
        return x.offered === y.offered && x.price === y.price && x.payout === y.payout;
      });
  }
  var levels = {goblin:'Goblin · Easier', demon:'Demon · Harder'};
  function lineTypes(entries) {
    return ['goblin','demon'].filter(function (kind) { return entries.some(function (v) { return v.line_type === kind; }); })
      .map(function (kind) { return levels[kind]; }).join('  /  ');
  }
  /* Some props have only a Goblin or Demon on the board. List those exact
     quotes on this player's card, separately from the selected stat's log. */
  var moreExpiry = null;
  function moreLines(box, header, r, doc, id, after) {
    clearTimeout(moreExpiry);
    var now = ladderTime(), end = lineEnd(r, now), seen = new Set(), groups = new Set(), rows = [];
    function hide() { drop(box, 'v3p-more-lines'); return after; }
    if (!end || !header || !Array.isArray(header.markets) || header.doc !== doc || keyOf(r) !== id ||
        !lineEnd(header.row, now) || !sameQuote(r,header.row) || r.cs2_research_only) return hide();
    var group = function (q) { return JSON.stringify([q.market.stat,q.market.period]); };
    header.markets.concat(header.ppCardPeers || []).forEach(function (q) {
      var until = lineEnd(q, now);
      if (!until || q.offer.platform !== 'prizepicks' || !(samePlayer(q,r) || pairedCard(q,r,now)) || seen.has(keyOf(q)) ||
          !/^(goblin|demon|standard)$/.test(q.market.line_type) || !/^[A-Za-z0-9._:\-]{1,128}$/.test(q.offer.offer_id)) return;
      if (!samePlayer(q,r)) {
        // When the alternate is for another stat, keep the exact standard
        // reachable on the same card in both directions.
        end = Math.min(end,q.pp_card_pair[2],r.pp_card_pair[2]);
        groups.add(group(q));
        groups.add(group(r));
      }
      seen.add(keyOf(q));
      rows.push(q);
      if (q.market.line_type !== 'standard') groups.add(group(q));
    });
    if (!groups.size) return hide();
    rows = rows.filter(function (q) { return groups.has(group(q)); });
    var was = box.querySelector(':scope > .v3p-more-lines details[open]');
    if (!was && rows.every(function (q) { return keyOf(q) === id; })) return hide();
    rows.sort(function (a,b) { return group(a).localeCompare(group(b)) || a.offer.line - b.offer.line || keyOf(a).localeCompare(keyOf(b)); });
    var buttons = rows.map(function (q) {
      var m = q.market, o = q.offer, side = o.over && o.over.offered ? 'over' : 'under', current = keyOf(q) === id;
      var level = levels[m.line_type] || 'Standard', title = statOf3(q) || m.stat, period = m.period_label || m.period;
      var cut = (o.over && o.over.offered && o.under && o.under.offered ? 'Over / Under ' : cap1(side) + ' ') + raw(o.line);
      end = Math.min(end, lineEnd(q, now));
      return '<button type="button" data-id="' + esc(keyOf(q)) + '" data-cut="' + esc(String(o.line)) +
        '" data-prop-stat="' + esc(m.stat) + '" data-prop-period="' + esc(m.period) + '" data-line-type="' + esc(m.line_type) +
        '" data-quote-rev="' + esc(String(o.revision)) + '" aria-label="' + esc([current ? 'Current PrizePicks' : 'PrizePicks', title, period, level, cut].join(', ')) +
        '" ' + (current ? 'aria-current="true" aria-disabled="true"' : 'data-hub="card-line" data-ladder-open="' + side + '"') +
        '><span><b>' + esc(title) + '</b><small>' + esc(period) + '</small></span><span><b>' + esc(cut) +
        '</b><small>' + esc(level) + '</small></span></button>';
    }).join('');
    var hint = lineTypes(rows.map(function (q) { return q.market; }));
    var html = '<details data-prop-owner="' + esc(id) + '" data-prop-until="' + end + '"><summary>' +
      (V.bookLogo ? V.bookLogo('prizepicks') : '') + '<span><b>More PrizePicks lines</b><small>' + esc(hint) +
      '</small></span><svg viewBox="0 0 20 20" fill="none" stroke="currentColor" stroke-width="1.8" aria-hidden="true"><path d="m5 8 5 5 5-5"/></svg></summary>' +
      '<div class="v3p-more-lines__rows" role="group" aria-label="PrizePicks lines for this player">' + buttons + '</div></details>';
    var node = put(box, 'v3p-more-lines', html, after);
    var owner = JSON.stringify([r.sport, r.event && r.event.id, r.player && r.player.id]);
    if (node.__heldFold && node.__lineOwner === owner) {
      var fold = node.querySelector('details'), rail = node.querySelector('.v3p-more-lines__rows');
      if (fold && rail) { fold.open = true; rail.scrollTop = node.__heldFold.top; }
    }
    node.__heldFold = null;
    node.__lineOwner = owner;
    moreExpiry = setTimeout(function expire() {
      if (!node.isConnected || id !== box.dataset.id) return;
      if (ladderTime() < end) { moreExpiry = setTimeout(expire, Math.min(2147483600,end-ladderTime()+10)); return; }
      schedule();
    }, Math.min(2147483600, end-now+10));
    return node;
  }
  /* A different market on this exact card. No offer IDs, actions or history. */
  var cfbPriceExpiry = null;
  function cfbPriceClock(active, r, seen, now) {
    // sameQuote already requires the identical offer, revision, market and both sides.
    // A freshly checked card can arrive before that publication reaches the board.
    if (active.offer.seen_at === r.offer.seen_at) return true;
    var before = Date.parse(active.offer.seen_at), until = Date.parse(active.offer.expires_at);
    return active.offer.revision_kind === 'exact' && r.offer.revision_kind === 'exact' &&
      active.offer.platform === r.offer.platform && active.offer.offer_id === r.offer.offer_id &&
      active.player.name === r.player.name && active.player.team === r.player.team &&
      active.player.opponent === r.player.opponent && active.event.lock_utc === r.event.lock_utc &&
      before < seen && seen <= now && now < until && until <= before + 300000;
  }
  function cfbPricePanel(box, header, doc, id, after) {
    clearTimeout(cfbPriceExpiry);
    function empty() { drop(box, 'v3p-cfb-prices'); return after; }
    var p = doc && doc.cfb_fantasy_prices, r = doc && doc.record, active = header && header.row;
    if (!p || !active || !r || header.doc !== doc || header.wait) return empty();
    try {
      var now = ladderTime(), seen = Date.parse(p.seen_at), end = Date.parse(p.expires_at);
      if (r.sport !== 'cfb' || p.platform !== 'prizepicks' || r.offer.platform !== p.platform ||
          r.market.line_type !== 'standard' || r.market.period !== 'full_game' || r.price_ladder_only ||
          p.label !== 'Fantasy Score' || p.scope !== 'full_game' || r.market.stat_label === p.label ||
          id !== keyOf(r) || !sameQuote(r, active) || p.row_id !== r.offer.offer_id || p.revision !== r.offer.revision ||
          p.player_id !== r.player.id || p.event_id !== r.event.id || p.seen_at !== r.offer.seen_at ||
          !cfbPriceClock(active, r, seen, now) || !(seen <= now && now < end && end <= seen + 300000) ||
          !Array.isArray(p.prices) || !p.prices.length || p.prices.length > 3 || p.prices[0].line_type !== 'standard') return empty();
      end = Math.min(end, lineEnd(r, now), lineEnd(active, now));
      if (!(now < end)) return empty();
      var labels = {standard:'Standard', goblin:'Goblin', demon:'Demon'}, used = new Set(), rows = '';
      for (var q of p.prices) {
        var k = q.line_type;
        if (!['standard','goblin','demon'].includes(k) || used.has(k) || !num(q.line) || q.line <= 0 || q.line > 1000000 ||
            !(q.direction === 'over' || k === 'standard' && q.direction === null) ||
            k === 'goblin' && q.line >= p.prices[0].line || k === 'demon' && q.line <= p.prices[0].line) return empty();
        used.add(k);
        rows += '<div><dt>' + labels[k] + '</dt><dd>' + (q.direction === 'over' ? '<small>Over </small>' : '') + q.line + '</dd></div>';
      }
      var html = '<aside aria-label="PrizePicks Fantasy Score prices"><p>Other market · PrizePicks · Full game</p>' +
        '<strong>Fantasy Score</strong><small>View only</small><dl>' + rows + '</dl></aside>';
      var node = put(box, 'v3p-cfb-prices', html, after);
      cfbPriceExpiry = setTimeout(function expire() {
        if (!node.isConnected || box.dataset.id !== id) return;
        if (ladderTime() < end) { cfbPriceExpiry = setTimeout(expire, end-ladderTime()+1); return; }
        node.remove();
      }, end-now+1);
      return node;
    } catch (ignore) { return empty(); }
  }
  function ladderHtml(r, doc, id, side, cur) {
    if (!doc || !Array.isArray(doc.price_ladder) || doc.price_ladder.length > 96 || !doc.record ||
        !doc.record.offer || !r.offer || !r.event || !r.market || !r.player || !doc.record.player ||
        !doc.record.event || !doc.record.market || keyOf(doc.record) !== id || keyOf(r) !== id ||
        r.offer.line !== doc.record.offer.line || r.offer.revision !== doc.record.offer.revision ||
        r.event.id !== doc.record.event.id || r.player.id !== doc.record.player.id ||
        r.market.stat !== doc.record.market.stat || r.market.period !== doc.record.market.period) return '';
    var o = r.offer, app = o.platform, tick = ladderTime();
    var end = lineEnd(r,tick);
    if (!Number.isFinite(end) || tick >= end || ['prizepicks','underdog'].indexOf(app) < 0) return '';
    var entries = [], used = new Set(), types = {goblin:'Goblin', demon:'Demon', alternate:'Alternate', standard:'Standard'};
    var words = app === 'prizepicks' ? 'PrizePicks' : 'Underdog';
    var hasId = function (key) { return typeof key === 'string' && /^[A-Za-z0-9._:\-]{1,128}$/.test(key); };
    doc.price_ladder.forEach(function (v) {
      if (!v || v.platform !== app || !num(v.line) || Math.abs(v.line) > 1000000 ||
          (v.line_type !== 'goblin' && v.line_type !== 'demon' && v.line_type !== 'alternate') ||
          typeof v.over !== 'boolean' || typeof v.under !== 'boolean' || (!v.over && !v.under) ||
          typeof v.seen_at !== 'string' || typeof v.expires_at !== 'string' ||
          !(Date.parse(v.seen_at) <= tick && tick < Date.parse(v.expires_at))) return;
      var k = v.line_type + '|' + v.line;
      if (used.has(k)) return;
      used.add(k); end = Math.min(end, Date.parse(v.expires_at));
      entries.push(v);
    });
    if (!entries.length) return '';
    var standard = !r.price_ladder_only && (r.market.line_type === 'standard' || !r.market.line_type);
    if (standard || hasId(doc.primary_offer_id) && num(doc.primary_line) && (doc.primary_over === true || doc.primary_under === true)) {
      entries.push({line_type:'standard', platform:app, line:standard ? o.line : doc.primary_line,
        offer_id:standard ? o.offer_id : doc.primary_offer_id,
        over:standard ? !!(o.over && o.over.offered) : doc.primary_over === true, under:standard ? !!(o.under && o.under.offered) : doc.primary_under === true});
    }
    entries.sort(function (a,b) {return a.line-b.line || a.line_type.localeCompare(b.line_type);});
    var choice = ladderChoice && ladderChoice.id === id ? ladderChoice : null;
    var picked = entries.find(function (v) { return v.offer_id === o.offer_id; });
    var which = choice && choice.side || (side === 'under' ? 'under' : 'over');
    // The standard pick can be Under while every alternate is Over only.
    // Start the comparison on the side with options. Keep the member's
    // explicit tab choice, the card's pick and the actual side prices intact.
    var other = which === 'over' ? 'under' : 'over';
    if (!entries.some(function(v) { return v[which]; }) ||
        (!choice && standard && app === 'prizepicks' &&
         !entries.some(function(v) { return v.line_type !== 'standard' && v[which]; }) &&
         entries.some(function(v) { return v.line_type !== 'standard' && v[other]; }))) which = other;
    var rows = entries.filter(function(v) { return v[which]; });
    var history = doc.history || {}, source = history.scope || (r.history || {}).scope;
    var games = source && !samePeriod3(r, doc) ? [] : series(doc).slice(0,10);
    var name = which === 'over' ? 'Over' : 'Under';
    var button = function (value) {
      var n = entries.filter(function(v) { return v[value]; }).length;
      return '<button type="button" data-ladder-side="' + value + '" aria-pressed="' + (value === which) +
        '"' + (n ? '' : ' disabled') + '>' + cap1(value) + '<small>(' + n + ')</small></button>';
    };
    function control(v) {
      var current = picked === v, log = split(games,v.line), hits = log[which], pushes = log.push;
      var multiplier = app === 'underdog' && v[which + '_multiplier'];
      var factor = num(multiplier) && multiplier > 0 ? raw(multiplier) + '×' : '';
      var reference = v.line_type === 'standard';
      var dots = games.slice().reverse().map(function (g) {
        var state = g.value === v.line ? 'push' : (g.value > v.line) === (which === 'over') ? 'hit' : 'miss';
        return '<i class="' + state + '"></i>';
      }).join('');
      var level = levels[v.line_type] || types[v.line_type];
      var text = (current ? 'Current ' : '') + level + ' ' + name + ' ' + raw(v.line)
        + (factor ? ', ' + factor : '') + (log.n ? ', ' + hits + ' of ' + log.dec + ' decided, ' + pushes + ' pushes' : '');
      var live = !current && hasId(v.offer_id);
      var tag = live ? 'button' : 'div';
      return '<' + tag + ' class="v3p-ladder__rung' + (current ? ' is-current' : '') + (reference ? ' is-standard' : '') +
        '" aria-label="' + esc(text) + '"' + (current ? ' aria-current="true"' : '') +
        (live ? ' type="button" data-hub="card-line" data-ladder-open="' + which + '" data-line-type="' + v.line_type + '" data-cut="' + esc(String(v.line)) + '" data-id="' + esc([r.sport,app,v.offer_id].join('|')) + '"' : '') + '>' +
        '<span><b>' + esc(raw(v.line)) + '</b><small>' + level + '</small></span>' +
        '<span class="v3p-ladder__dots" aria-hidden="true">' + dots + '</span>' +
        '<span><b>' + (log.n ? log.dec ? hits + '<small>/' + log.dec + '</small>' : 'Push' : '') + '</b>' +
        (pushes ? '<small>' + pushes + (pushes === 1 ? ' push' : ' pushes') + '</small>' : '') + '</span>' +
        '<span class="v3p-ladder__move">' + (factor ? '<small>' + esc(factor) + '</small>' : '') +
        (live ? '<svg viewBox="0 0 20 20" fill="none" stroke="currentColor" stroke-width="1.8" aria-hidden="true"><path d="m7 4 6 6-6 6"/></svg>' :
        current ? '<span>Here</span>' : '') + '</span></' + tag + '>';
    }
    var sub = (games.length ? 'Last ' + games.length + ' ' + unitOf(r,games.length) + ' · ' + name : 'Available lines · ' + name);
    var note = games.length ? 'Green shows hits. Ties stay out of the count. ' : '';
    var expiry = Math.floor(end), hint = app === 'prizepicks' && lineTypes(entries);
    return '<details data-ladder-until="' + expiry + '" data-ladder-id="' + esc(id) + '"' +
      (cur === 'lines' || r.price_ladder_only || (choice && choice.open) ? ' open' : '') + '>' +
      '<summary>' + (V.bookLogo ? V.bookLogo(app) : '') + '<span><b>Compare lines</b><small>' +
      esc(words + ' · ' + entries.length + (entries.length === 1 ? ' option' : ' options')) + '</small>' +
      (hint ? '<small class="v3p-ladder__hint">' + esc(hint) + '</small>' : '') + '</span><b>' +
      esc(raw(entries[0].line)) + (entries.length > 1 ? '<i aria-label=" through "></i>' + esc(raw(entries[entries.length-1].line)) : '') +
      '</b><svg viewBox="0 0 20 20" fill="none" stroke="currentColor" stroke-width="1.8" aria-hidden="true"><path d="m5 8 5 5 5-5"/></svg></summary>' +
      '<div class="v3p-ladder__body"><div class="v3p-ladder__head"><strong>' + esc(sub) + '</strong>' +
      '<div role="group" aria-label="Compare offered sides">' + button('over') + button('under') + '</div></div>' +
      '<div class="v3p-ladder__rows" aria-live="polite">' + rows.map(control).join('') + '</div>' +
      '<p>' + esc(note + (app === 'prizepicks' ? 'Check the full entry payout in PrizePicks.' : 'Check the full entry payout in Underdog.')) +
      '</p></div></details>';
  }

  function ladderPanel(box, r, doc, id, side, cur, after) {
    var html = '';
    clearTimeout(ladderExpiry);
    if (cur === 'results' || cur === 'lines') {
      try { html = ladderHtml(r, doc, id, side, cur); } catch (ignore) { html = ''; }
    }
    if (!html) { drop(box, 'v3p-ladder'); return after; }
    var node = put(box, 'v3p-ladder', html, after);
    node.__periodQuote = periodQuote(r, id);
    node.__periodEnd = Number(r.history_until) * 1000;
    var until = Number(node.firstElementChild.dataset.ladderUntil);
    ladderExpiry = setTimeout(function expire() {
      if (!node.isConnected || id !== box.dataset.id) return;
      if (ladderTime() < until) { ladderExpiry = setTimeout(expire, until-ladderTime()+20); return; }
      drop(box,'v3p-ladder');
    }, Math.max(10, until-ladderTime()+20));
    return node;
  }
  document.addEventListener('click', function (evt) {
    var target = evt.target.closest && evt.target.closest('#hub-detail .v3p-ladder [data-ladder-side], #hub-detail .v3p-ladder [data-ladder-open]');
    if (!target) return;
    var parent = target.closest('details'), box = target.closest('#hub-detail');
    if (!parent || !box || parent.dataset.ladderId !== box.dataset.id ||
        !(ladderTime() < Number(parent.dataset.ladderUntil))) {
      evt.preventDefault(); evt.stopImmediatePropagation();
      if (box) drop(box, 'v3p-ladder');
      return;
    }
    if (!target.hasAttribute('data-ladder-side')) return;
    if (target.getAttribute('aria-pressed') === 'true') return;
    var requested = target.dataset.ladderSide;
    ladderChoice = {id:box.dataset.id, side:requested, open:true};
    var y = target.getBoundingClientRect().top;
    paintNow();
    var active = box.querySelector('.v3p-ladder [data-ladder-side="' + requested + '"]');
    if (active) { active.focus({preventScroll:true}); box.scrollTop += active.getBoundingClientRect().top-y; }
  }, true);

  function scoringContract(fs) {
    if (fs.sport === 'nba' || fs.sport === 'nfl') return true;
    if (fs.book !== 'prizepicks' || fs.scope !== 'full_game') return false;
    if (fs.sport === 'nhl') return fs.role === 'skater' && fs.stat === 'pp_skater_fantasy';
    if (fs.sport === 'wnba' || fs.sport === 'cbb') return fs.role === 'player' && fs.stat === 'pp_fantasy';
    if (fs.sport === 'mlb') return (fs.role === 'pitcher' && fs.stat === 'pp_pitcher_fantasy') ||
      (fs.role === 'hitter' && fs.stat === 'pp_hitter_fantasy');
    return false;
  }
  function fantasyParts(r, doc, list, sel) {
    var fs = doc && doc.history && doc.history.fantasy, m = r.market, o = r.offer;
    if (!L3 || !fs || !m || !o || !r.event || !r.player || !doc.record || !doc.record.offer ||
        !o.offer_id || !o.revision || o.offer_id !== doc.record.offer.offer_id || o.revision !== doc.record.offer.revision ||
        fs.event_id !== r.event.id || fs.player_id !== r.player.id || !fs.event_id || !fs.player_id ||
        fs.book !== o.platform || fs.sport !== r.sport || fs.scope !== m.period || fs.stat !== m.stat ||
        ['prizepicks','underdog'].indexOf(fs.book) < 0 ||
        !scoringContract(fs) ||
        !Array.isArray(fs.components) || !fs.components.length || fs.components.length > 25) return '';
    var games = doc.history.series, parts = fs.components, seen = new Set();
    if (!Array.isArray(games) || games.length !== fs.n || !games.length || games.length > 20 || !list.length) return '';
    if (!parts.every(function (a) {
      if (!a || typeof a.stat !== 'string' || !a.stat || seen.has(a.stat) ||
          !num(a.weight) || a.weight === 0 || typeof a.label !== 'string' || !a.label) return false;
      seen.add(a.stat); return true;
    })) return '';
    var byId = new Map();
    if (!games.every(function (g) {
      if (!g || !g.event_id || byId.has(g.event_id) || g.event_id === fs.event_id ||
          !num(g.value) || !Array.isArray(g.parts) || g.parts.length !== parts.length || !g.parts.every(num)) return false;
      byId.set(g.event_id, g);
      return Math.abs(g.parts.reduce(function (sum,v,i) { return sum + parts[i].weight * v; }, 0) - g.value) < .00501;
    })) return '';
    if (!list.every(function (g) { var item = byId.get(g.event_id); return item && item.value === g.value && item.date === g.date; })) return '';
    var pick = sel >= 0 && list[sel] ? byId.get(list[sel].event_id) : null;
    var show = pick ? [pick] : list.map(function (g) { return byId.get(g.event_id); });
    var value = function (x) { return raw(Math.round(x * 100) / 100); };
    var total = show.reduce(function (n, x) { return n + x.value; }, 0) / show.length;
    var rows = parts.map(function (a, i) {
      var v = show.reduce(function (s, g) { return s + g.parts[i]; }, 0) / show.length;
      return {label:a.label, weight:a.weight, count:v, points:a.weight * v};
    });
    var peak = Math.max.apply(null, rows.map(function (v) {return Math.abs(v.points);}).concat([1]));
    var app = fs.book === 'prizepicks' ? 'PrizePicks' : 'Underdog';
    var title = function (g) {
      return [niceDate(g.date), g.opponent ? 'vs ' + g.opponent : ''].filter(Boolean).join(' ');
    };
    var game = function (i, label) {
      return '<option value="' + i + '"' + (i === sel ? ' selected' : '') + '>' + esc(label) + '</option>';
    };
    var menu = '<div class="v3p-fantasy__picker"><select data-fantasy-game aria-label="Fantasy score by game">'
      + game(-1, list.length === 1 ? 'Last game' : 'Last ' + list.length + ' games')
      + list.map(function (g, i) { return game(i, title(g)); }).join('') + '</select>'
      + '<svg viewBox="0 0 20 20" fill="none" stroke="currentColor" stroke-width="1.8" aria-hidden="true"><path d="m5 8 5 5 5-5"/></svg></div>';
    var rule = fs.sport === 'nfl' && fs.role !== 'K' ? (fs.book === 'prizepicks' ? '1 point per catch' : '0.5 points per catch') : '';
    if (fs.sport === 'nhl') rule = 'Includes overtime. Shootouts excluded.';
    // One verified appearance is a result, not a choice of several games.
    if (list.length === 1) menu = '<p class="v3p-fantasy__single">' + esc(title(list[0])) + '</p>';
    var summary = pick || list.length === 1 ? 'Game score' : 'Average';
    var profile = !pick && fs.model === 'history-p1' && num(fs.projection) && fs.n >= 3 &&
      rows.every(function (_,i) {return num(parts[i].mean) && num(parts[i].points) && Math.abs(parts[i].mean*parts[i].weight-parts[i].points) <= .01;}) &&
      Math.abs(parts.reduce(function (v, it) {return v + it.points;},0) - fs.projection) <= .025;
    var render = function (x) {
        return '<li' + (x.points < 0 ? ' class="deduct"' : '') + '><span>' + esc(x.label) + '</span><small>'
          + esc(value(x.count)) + ' × ' + esc(value(x.weight)) + '</small><b class="sc-num">'
          + (x.points > 0 ? '+' : '') + esc(value(x.points)) + '</b>'
          + '<i aria-hidden="true"><i style="width:' + (Math.abs(x.points)/peak*100).toFixed(2) + '%"></i></i></li>';
    };
    var zero = fs.sport === 'nfl' || fs.sport === 'mlb' ? rows.filter(function (x) {return x.points === 0;}) : [];
    var active = zero.length ? rows.filter(function (x) {return x.points !== 0;}) : rows;
    if (!active.length) { active = rows; zero = []; }
    return '<section class="v3p-fantasy" aria-label="Fantasy breakdown"><div class="v3p-fantasy__head"><div>'
      + '<span>' + (V.bookLogo ? V.bookLogo(fs.book) : '') + esc(app) + '</span><h5>Fantasy breakdown</h5></div>'
      + '<div aria-live="polite" aria-atomic="true"><span>' + summary + '</span><b class="sc-num">' + esc(value(total)) + '</b></div></div>'
      + menu
      + '<ul>' + active.map(render).join('') + '</ul>'
      + (zero.length ? '<details><summary>Other scoring categories (' + zero.length + ')</summary><ul>' + zero.map(render).join('') + '</ul></details>' : '')
      + (profile ? '<p><b>' + esc(raw(fs.projection)) + '</b> weighted average over ' + fs.n + ' games. Recent games count more.</p>' : '')
      + '<small>' + esc([fs.source, rule].filter(Boolean).join(' · ')) + '</small></section>';
  }
  function dotaThreeMapScoring(r, doc) {
    var m = r.market, pd = doc.player_data, sc = pd && pd.scope;
    if (r.sport !== 'dota' || r.offer.platform !== 'underdog' || m.stat !== 'MAPS 1-3 Fantasy Points'
        || m.period !== 'Maps 1-3' || !sc || !sc.stat_supported || sc.stat !== 'fantasy_points'
        || !Array.isArray(sc.maps) || sc.maps.join(',') !== '1,2,3') return '';
    return '<details class="v3p-c2__tbl v3p-dota-fp3"><summary>How Underdog scores Maps 1-3</summary>'
      + '<p>Each result adds the first three maps of one series. All three need complete stats.</p>'
      + '<table aria-label="Underdog fantasy points per action"><thead><tr><th>Action</th><th class="r">Points</th></tr></thead><tbody>'
      + '<tr><td>Kill</td><td class="r sc-num">+3</td></tr><tr><td>Assist</td><td class="r sc-num">+2</td></tr>'
      + '<tr><td>Death</td><td class="r sc-num">−1</td></tr><tr><td>Last hit</td><td class="r sc-num">+0.02</td></tr></tbody></table></details>';
  }
  function chart2Html(r, doc, st, id, study, selection) {
    var title = '<h4>Recent results</h4>';
    if (!doc) return '<section class="v3p-c2 is-loading" aria-busy="true" aria-label="Recent results">' + title + '<div class="v3p-c2__skel"></div></section>';
    var all = study ? study.filtered : series(doc), line = lineNum(r.offer.line), side = sideOf(r, st), stat = L3 ? stat3(r) : statOf3(r), per = L3 ? per3(r) : r.market.period_label || '';
    /* A soccer full-match line can have regulation-only history. Keep the offer's
       period on the selection while labelling every result with its actual scope. */
    var rh = r.history || {}, history = doc.history || {}, scope = history.scope || rh.scope;
    var comparable = samePeriod3(r, doc) && (!study || study.comparable);
    if (!comparable) {
      per = (study && study.scope) || history.scope_label || rh.scope_label || String(scope || '').replace(/_/g, ' ');
      line = null; // Keep the game log, but never score it against another period's offer.
    } else {
      if (study) line = study.line;
      if (scope && scope !== r.market.period) per = (study && study.scope) || history.scope_label || rh.scope_label || per;
    }
    var sub = '<p class="v3p-c2__ctx">' + esc([stat, per].filter(Boolean).join(', ')) + '</p>';
    var dotaFormula = dotaThreeMapScoring(r, doc);
    if (study && !all.length && study.rows.length) {
      return '<section class="v3p-c2 is-empty" aria-label="Recent results"><header><div>' + title + sub + '</div></header>'
        + V.splits.controls(study, []) + '<p class="v3p-c2__none">No results match these filters. Widen a range or clear the split.</p></section>';
    }
    if (!all.length) {
      var joint = pairGames(r, doc);
      if (joint) return joint;
      var paired = window.GraderPairForm && window.GraderPairForm.detail(doc.record);
      if (paired) return '<div class="v3p-c2">' + paired + '</div>';
      var related = componentGames(r, doc);
      if (related) return related;
      var why = doc.history && typeof doc.history.unavailable === 'string' ? doc.history.unavailable : 'No completed ' + unitOf(r, 2) + ' of ' + (stat || 'this stat') + (per ? ', ' + per : '') + ' on file.';
      if (dotaFormula && !(doc.history && doc.history.unavailable)) {
        var span = doc.player_data.window && doc.player_data.window.span;
        why = 'No series with complete fantasy stats for Maps 1-3' + (span ? ' in the last ' + span : '') + '.';
      }
      return '<section class="v3p-c2 is-empty" aria-label="Recent results"><header><div>' + title + sub + '</div></header><p class="v3p-c2__none">' + esc(why) + '</p>' + dotaFormula + '</section>';
    }
    var w = chartN(id, all), n = w.n, sizes = w.sizes;
    var list = all.slice(0, n);
    var sel = CHSEL[id] != null && CHSEL[id] < n ? CHSEL[id] : -1;   /* no bar picked until the member taps one */
    var state = function (v) { return line == null ? '' : v === line ? 'is-push' : L3 ? (v > line ? 'is-over' : 'is-under') : side ? ((side === 'over' ? v > line : v < line) ? 'is-hit' : 'is-miss') : v > line ? 'is-over' : 'is-under'; };
    var word = function (v) { return line == null ? '' : v === line ? 'Push at ' + line : (v > line ? 'Over ' : 'Under ') + line + ' by ' + raw(Math.abs(v - line)); };
    var detail;
    if (sel < 0) detail = '<div class="v3p-c2__detail is-hint" aria-live="polite"><p>Tap a bar to see that ' + esc(unitOf(r, 1)) + '.</p></div>';
    else {
      var g = list[sel], sc = state(g.value);
      var maps = (g.maps || []).map(function (m, i) { return g.values && g.values[i] != null ? mapName(m) + ' ' + raw(g.values[i]) : mapName(m); }).filter(Boolean);
      detail = '<div class="v3p-c2__detail" aria-live="polite"><p class="v3p-c2__who"><b>' + esc(niceDate(g.date) || String(g.date || '')) + '</b>' + (g.opponent ? ' vs ' + esc(g.opponent) : '') + (study && V.splits.flags(g) ? ' · ' + esc(V.splits.flags(g)) : '') + '</p>'
        + '<p class="v3p-c2__res"><b class="sc-num">' + esc(raw(g.value)) + '</b> ' + esc(stat) + (word(g.value) ? ' <span class="v3p-c2__st ' + sc + '">' + esc(word(g.value)) + '</span>' : '') + '</p>'
        + (g.champs && g.champs.some(Boolean)
          ? '<p class="v3p-c2__more">' + esc(per) + '</p><ul class="v3p-c2__games">' + (g.maps || []).map(function (m, i) { var c = g.champs[i]; return '<li>' + (c ? artHtml('champ', c, 'is-sm') : '') + '<span><small>' + esc(mapName(m)) + '</small><b>' + esc(c || '—') + '</b></span>' + (g.values && g.values[i] != null ? '<i class="sc-num">' + esc(raw(g.values[i])) + '</i>' : '') + '</li>'; }).join('') + '</ul></div>'
          : '<p class="v3p-c2__more">' + esc([per].concat(maps).filter(Boolean).join(' · ')) + '</p></div>');
    }
    var parts = function () { return study && study.changed ? '' : fantasyParts(r, doc, list, sel); };
    var inspect = function () { return (L3 && V.inspectLine && !(study && study.changed) ? V.inspectLine({r: r, doc: doc, line: line, side: side, list: list, sel: sel, stat: stat, period: per,
          grade: !r.extra && doc.grade_inputs && doc.grade_inputs.sport === r.sport && sameBlock(r, doc.grade_inputs) ? doc.grade_inputs : null}) : ''); };
    // A finger can pass ten bars before the next frame. Render just the selected
    // observation while dragging. The settled view still uses the full renderer.
    if (selection) return detail + parts() + (selection === 'change' ? inspect() : '');
    var vals = list.map(function (g) { return g.value; });
    var thru = historyThrough(study ? {history: {series: study.rows}} : doc);
    if (thru) sub += '<p class="v3p-c2__ctx v3p-thru" data-v3p-thru>' + esc(thru + '. ' + afterThrough(r, doc, study ? study.rows : null)) + '</p>';
    var proj = comparable ? chartProj(r, study) : null;
    var extent = vals.concat(line != null ? [line] : [], proj != null ? [proj] : []);
    var signed = L3 && (extent.some(function (v) { return v < 0; }) || (r.sport === 'nhl' && r.market.stat === 'plus_minus'));
    var hi = niceTop(signed ? Math.max.apply(null, extent.map(Math.abs)) * 1.35 : Math.max.apply(null, extent) * 1.08);
    var pos = function (v) { return signed ? (1 + v / hi) / 2 : v / hi; };
    var barStyle = function (v) {
      if (!signed) return '--h:' + Math.max(3, Math.min(100, pos(v) * 100)).toFixed(1) + '%';
      return '--magnitude:' + (Math.abs(v) / hi / 2).toFixed(6) + ';--base:' + Math.min(.5, pos(v)).toFixed(6);
    };
    var pick = r.sport === 'lol' && POOLSEL[id] && window.ScoutArt ? window.ScoutArt.key('champ', POOLSEL[id]) : null;
    var hasPick = function (g) { return (g.champs || []).some(function (c) { return c && window.ScoutArt.key('champ', c) === pick; }); };
    if (pick && !list.some(hasPick)) pick = null;
    var stacked = false, marked = false;
    var long = vals.some(function (v) { return raw(v).length > 2; });      /* 251 or 12.5: wider than a bar where many stand side by side */
    /* a bar of another year than the newest one says which: "Nov 23" beside "Nov 1" read as out of order (an NFL card in December) */
    var nowY = ymd((list[0] || {}).date).slice(0, 4), years = false;
    var axisDay = function (g) {
      var y = ymd(g.date).slice(0, 4), old = y && nowY && y !== nowY;
      if (old) years = true;
      return esc(shortDate(g.date)) + (old ? '<u>' + y + '</u>' : '');
    };
    var bars = list.map(function (g, i) {
      var parts = study && r.sport === 'cs2' && V.splits.segments(g);
      var flag = study && V.splits.flags(g);
      if (flag) marked = true;
      if (parts) stacked = true;
      return '<button type="button" class="v3p-c2__bar ' + state(g.value) + (pick ? (hasPick(g) ? ' is-pool' : ' is-off') : '') + (signed && g.value < 0 ? ' is-negative' : '') + '" data-v3p-bar="' + i + '" aria-pressed="' + (i === sel) + '" style="' + barStyle(g.value) + '"'
        + ' aria-label="' + esc([niceDate(g.date), g.opponent ? 'vs ' + g.opponent : '', raw(g.value) + ' ' + stat, word(g.value), parts && parts.label, flag].filter(Boolean).join(', ')) + '"><b class="sc-num">' + esc(raw(g.value)) + '</b><i>' + (parts ? parts.html : '') + (flag ? '<span class="v3s-flag" title="' + esc(flag) + '" aria-hidden="true"></span>' : '') + '</i><small>' + axisDay(g) + '</small></button>';
    }).reverse().join('');
    var t = line != null ? split(list, line) : null, avg = vals.reduce(function (a, b) { return a + b; }, 0) / vals.length, med = median(vals);
    var dp = vals.some(function (v) { return Math.abs(v * 10 - Math.round(v * 10)) > 1e-9; }) ? 2 : lowCount(r);
    var kpi = function (label, v) { return '<div><small>' + esc(label) + '</small><b class="sc-num">' + v + '</b></div>'; };
    var sum = [];
    if (t) {
      if (side && !study) sum.push(kpi(cap1(side) + ' ' + line, t.dec ? (side === 'over' ? t.over : t.under) + ' of ' + t.dec : '—'));
      else if (!side) sum.push(kpi('Over ' + line, String(t.over)), kpi('Under ' + line, String(t.under)));
      if (t.push) sum.push(kpi(t.push === 1 ? 'Push, not counted' : 'Pushes, not counted', String(t.push)));
    }
    sum.push(kpi('Average', esc(fx(avg, dp))), kpi('Median', esc(raw(med))));
    /* repair-1222: the strip, the bar and the tiles below print facts only, never a verdict. Past-result counts leave pushes
       out exactly as split() and the readout above do ("Under 4 · 37.5% (3/8)"); no side is assumed when none is selected. */
    var parlayStrip = '', factBar = '';
    if (L3 && side && line != null && all.length >= 3) {
      var hitOf = function (arr) {
        var sp = split(arr, line);
        if (!sp.dec) return null;
        var hits = side === 'under' ? sp.under : sp.over;
        var rate = hits / sp.dec * 100, pct = Math.round(rate);
        var a = arr.reduce(function (s, g) { return s + g.value; }, 0) / arr.length;
        var tone = pct >= 60 ? 'is-good' : pct < 40 ? 'is-bad' : 'is-mid';
        return {pct: rate, txt: rate.toFixed(1) + '%', hits: hits, dec: sp.dec, avg: a, tone: tone};
      };
      var pCell = function (lbl, val, subTxt, tone, btnN, fillPct) {
        var bar = fillPct != null ? '<i class="v3p-ps-bar" aria-hidden="true"><u style="width:' + Math.max(4, Math.min(100, fillPct)).toFixed(1) + '%"></u></i>' : '';
        if (btnN && sizes.indexOf(btnN) >= 0) {
          var active = w.chosen === btnN;
          return '<button type="button" class="v3p-ps-cell ' + (tone || '') + (active ? ' is-active' : '') + '" data-v3p-pn="' + btnN + '" aria-pressed="' + active + '"><small>' + esc(lbl) + '</small><b class="sc-num">' + val + '</b><span>' + subTxt + '</span>' + bar + '</button>';
        }
        return '<div class="v3p-ps-cell ' + (tone || '') + '"><small>' + esc(lbl) + '</small><b class="sc-num">' + val + '</b><span>' + subTxt + '</span>' + bar + '</div>';
      };
      var pCells = [];
      var n5 = Math.min(5, all.length), h5 = hitOf(all.slice(0, n5));
      if (h5) pCells.push(pCell('L' + n5, h5.txt, h5.hits + '/' + h5.dec + ' · Avg ' + esc(fx(h5.avg, dp)), h5.tone, n5 === 5 ? 5 : null, h5.pct));
      var n10 = Math.min(10, all.length), h10 = all.length >= 6 ? hitOf(all.slice(0, n10)) : null;
      if (h10) pCells.push(pCell('L' + n10, h10.txt, h10.hits + '/' + h10.dec + ' · Avg ' + esc(fx(h10.avg, dp)), h10.tone, n10 === 10 ? 10 : null, h10.pct));
      if (all.length > 10) {
        var n20 = Math.min(20, all.length), h20 = hitOf(all.slice(0, n20));
        if (h20) pCells.push(pCell('L' + n20, h20.txt, h20.hits + '/' + h20.dec + ' · Avg ' + esc(fx(h20.avg, dp)), h20.tone, n20 === 20 ? 20 : null, h20.pct));
      } else {
        var mn = Math.min.apply(null, vals), mx = Math.max.apply(null, vals);
        pCells.push(pCell('Range', esc(raw(mn)) + (mn < 0 ? ' to ' : '–') + esc(raw(mx)), 'Med ' + esc(raw(med)), '', null, null));
      }
      /* Streak on Over / Under from most recent non-push game */
      var strkSide = null, strkN = 0;
      for (var si = 0; si < all.length; si++) {
        var sv = all[si].value;
        if (sv === line) continue;
        var sDir = sv > line ? 'over' : 'under';
        if (!strkSide) strkSide = sDir;
        if (sDir === strkSide) strkN++;
        else break;
      }
      var strkTone = strkSide ? (strkSide === side ? 'is-good' : 'is-bad') : '';
      /* H2H at the offered line only (the server counted it there); pushes are left out of the count, as everywhere else */
      var h2hObj = !(study && study.changed) && r.history && r.history.h2h && num(r.history.h2h.n) && num(r.history.h2h.over) && num(r.history.h2h.under) ? r.history.h2h : null;
      var h2hDec = h2hObj ? h2hObj.over + h2hObj.under : 0;
      var h2hSub = h2hDec ? 'H2H ' + (side === 'under' ? h2hObj.under : h2hObj.over) + '/' + h2hDec : (strkSide ? (strkSide === 'over' ? 'Over' : 'Under') + ' streak' : 'No streak');
      pCells.push(pCell('Streak', strkN ? (strkSide === 'over' ? 'O' : 'U') + ' ×' + strkN : '—', esc(h2hSub), strkTone, null, null));
      /* Cushion (Avg vs Line) */
      var diff = avg - line;
      var diffPct = line > 0 ? Math.round(Math.abs(diff) / line * 100) : null;
      var diffGood = side === 'under' ? diff < -1e-9 : diff > 1e-9;
      var diffBad = side === 'under' ? diff > 1e-9 : diff < -1e-9;
      var diffSign = diff > 1e-9 ? '+' : diff < -1e-9 ? MINUS : '';
      pCells.push(pCell('Avg diff', diffSign + esc(fx(Math.abs(diff), dp)), (diffPct != null ? (diff > 1e-9 ? '+' : diff < -1e-9 ? MINUS : '') + diffPct + '% vs ' : 'vs ') + esc(line), diffGood ? 'is-good' : diffBad ? 'is-bad' : 'is-mid', null, null));
      parlayStrip = '<div class="v3p-parlay-strip" aria-label="Recent results, streak and cushion vs line">' + pCells.join('') + '</div>';

      /* Model vs Form (Gemini, owner 2026-12-22; put back after repair-1222 had cut it down to a grey bar). The chance is the one the
         card's own headline prints (strip() mirrors it, never recomputed here, so the two can never differ) and the past results
         leave pushes out like the readout. Not drawn when the two would not be about the same thing: a moved Test line or a filter,
         a side the headline prints no chance for, a withheld line, or a headline that is not a Grader estimate. */
      var stSide = st && st.side ? String(st.side).toLowerCase() : '';
      var printed = st && typeof st.chance === 'string' && /^\d{1,3}\.\d%$/.test(st.chance) ? st.chance : '';
      var scObj = r.scout || {}, form = h10 || h5;
      var estRow = (r.sport === 'dota' || r.dota_estimate) && !scObj.side;
      if (form && printed && stSide === side && !(study && study.changed) && lineNum(r.offer.line) === line
          && !estRow && !scObj.rotation_split && !scObj.chance_withheld) {
        var mPct = parseFloat(printed), refHit = form.pct, sigCls = 'is-mid', sigTag = 'Model vs Form';
        if (mPct >= 55 && refHit >= 60) { sigCls = 'is-good'; sigTag = 'Model + Form Agree'; }
        else if (mPct >= 55 && refHit < 50) { sigCls = 'is-blue'; sigTag = 'Model Leads Form'; }
        else if (mPct < 53 && refHit >= 65) { sigCls = 'is-warn'; sigTag = 'Hot Form · Model Cautious'; }
        var projGap = num(scObj.projection) ? (side === 'under' ? line - scObj.projection : scObj.projection - line) : null;
        factBar = '<div class="v3p-parlay-sig ' + sigCls + '" aria-label="Grader estimate and recent results at this line"><b>' + esc(sigTag) + '</b><span>'
          + esc('Grader ' + printed + ' vs L' + (h10 ? n10 : n5) + ' ' + form.txt
            + (projGap != null && Math.abs(projGap) >= 0.05 ? ' · ' + (projGap > 0 ? '+' : MINUS) + fx(Math.abs(projGap), 1) + ' proj cushion' : '')) + '</span></div>';
        /* "why": the reason stands at the top of the card, and this chart shows its two numbers itself (the count over it, the projection's bar) */
        if (part('why') && whyText(r, doc, side)) factBar = '';
      }
    }
    /* Sport-specific supporting context (only verified real fields on file). Every tile covers the window on screen and says so. */
    var supportStrip = '';
    if (L3 && list.length >= 2) {
      var sup = [], winTag = 'L' + list.length;
      var sCell = function (lbl, val, note) {
        sup.push('<div><small>' + esc(lbl) + '</small><b class="sc-num">' + esc(val) + '</b>' + (note ? '<span>' + esc(note) + '</span>' : '') + '</div>');
      };
      var avgField = function (keys) {
        var vs = [];
        for (var fi = 0; fi < list.length; fi++) {
          for (var ki = 0; ki < keys.length; ki++) {
            var fv = list[fi][keys[ki]];
            if (num(fv)) { vs.push(fv); break; }
          }
        }
        return vs.length >= 2 ? {v: vs.reduce(function (a, b) { return a + b; }, 0) / vs.length, n: vs.length} : null;
      };
      var mins = avgField(['minutes', 'min', 'toi']);
      if (mins) sCell(r.sport === 'nhl' ? 'Avg TOI' : 'Avg Minutes', fx(mins.v, 1), 'L' + mins.n + ' games');
      var tgts = avgField(['targets', 'attempts', 'rush_att', 'pass_att', 'shots', 'fga']);
      if (tgts) sCell(r.sport === 'nfl' || r.sport === 'cfb' ? 'Avg Volume' : 'Avg Attempts', fx(tgts.v, 1), 'L' + tgts.n + ' games');
      /* a CS2 row is one series and its rounds are the whole series', so the note says that */
      var rnds = avgField(['rounds']);
      if (rnds) sCell('Avg Rounds', fx(rnds.v, 1), r.sport === 'cs2' ? 'Whole series · L' + rnds.n : 'L' + rnds.n + ' games');
      var hv = doc.cs2_card && doc.cs2_card.hltv_v3;
      if (hv) {
        if (num(hv.kpr3)) sCell('KPR (3m)', fx(hv.kpr3, 2), num(hv.maps3) ? hv.maps3 + ' maps' : 'HLTV');
        if (num(hv.hs3)) sCell('HS% (3m)', fx(hv.hs3, 1) + '%', 'HLTV');
        if (num(hv.days)) sCell('Rest', hv.days === 0 ? 'Today' : hv.days + 'd', 'Since last map');
      }
      /* Home vs Away split when present, over the window on screen (the note names it) */
      var hmG = list.filter(function (g) { return g.home === true; }), awG = list.filter(function (g) { return g.home === false; });
      if (hmG.length >= 2 && awG.length >= 2) {
        var hAvg = hmG.reduce(function (a, g) { return a + g.value; }, 0) / hmG.length;
        var aAvg = awG.reduce(function (a, g) { return a + g.value; }, 0) / awG.length;
        sCell('Home / Away', fx(hAvg, 1) + ' / ' + fx(aAvg, 1), winTag + ' · ' + hmG.length + 'H · ' + awG.length + 'A');
      }
      /* Win vs Loss split when present, same window */
      var winG = list.filter(function (g) { return g.won === true || g.result === 'W'; });
      var losG = list.filter(function (g) { return g.won === false || g.result === 'L'; });
      if (winG.length >= 2 && losG.length >= 2) {
        var wAvg = winG.reduce(function (a, g) { return a + g.value; }, 0) / winG.length;
        var lAvg = losG.reduce(function (a, g) { return a + g.value; }, 0) / losG.length;
        sCell('Wins / Losses', fx(wAvg, 1) + ' / ' + fx(lAvg, 1), winTag + ' · ' + winG.length + 'W · ' + losG.length + 'L');
      }
      /* Floor / Ceiling & spread of the same window */
      var fMin = Math.min.apply(null, vals), fMax = Math.max.apply(null, vals);
      if (sup.length < 4) sCell('Floor / Ceiling', raw(fMin) + ' – ' + raw(fMax), winTag + ' spread');
      if (sup.length < 4) {
        var std = Math.sqrt(vals.reduce(function (s, v) { return s + (v - avg) * (v - avg); }, 0) / vals.length);
        sCell('Volatility', '±' + fx(std, 1), side && t && t.dec ? (side === 'under' ? t.under : t.over) + '/' + t.dec + ' cleared' : winTag + ' ' + unitOf(r, vals.length));
      }
      if (sup.length >= 2) {
        var shownTiles = sup.slice(0, 4);
        supportStrip = '<div class="v3p-support-strip" data-n="' + shownTiles.length + '" aria-label="Supporting context stats">' + shownTiles.join('') + '</div>';
      }
    }
    var short = study ? (n === all.length ? (study.changed ? ', all matching results' : ', all available results') : '') : [5, 10, 20].indexOf(n) < 0 ? ', every result on file' : '';
    var seg = sizes.length > 1 ? '<div class="v3p-c2__seg" role="group" aria-label="Results shown">' + sizes.map(function (s) { return '<button type="button" data-v3p-n="' + s + '" aria-pressed="' + (s === w.chosen) + '">' + (s === 'all' ? 'All' : 'L' + s) + '</button>'; }).join('') + '</div>' : '';
    var leg = function (c, label) { return '<span><i class="' + c + '"></i>' + esc(label) + '</span>'; };
    var legend = line == null ? '' : L3 ? leg('is-over', 'Over ' + line) + leg('is-under', 'Under ' + line) + (t && t.push ? leg('is-push', 'Push') : '') : (side ? leg('is-hit', cap1(side) + ' ' + line) + leg('is-miss', (side === 'over' ? 'Under ' : 'Over ') + line) : leg('is-over', 'Over ' + line) + leg('is-under', 'Under ' + line)) + (t && t.push ? leg('is-push', 'Push') : '');
    var axis = '<div class="v3p-c2__axis" aria-hidden="true"><span style="--y:100%">' + esc(raw(hi)) + '</span><span style="--y:50%">' + (signed ? '0' : esc(raw(hi / 2))) + '</span><span style="--y:0%">' + (signed ? esc(raw(-hi)) : '0') + '</span></div>';
    var projBar = proj != null && hi > 0
      ? '<span class="v3p-c2__proj' + (signed && proj < 0 ? ' is-negative' : '') + '" role="img" style="' + barStyle(proj) + '" aria-label="Projection ' + proj.toFixed(1) + (stat ? ' ' + esc(stat) : '') + '"><b class="sc-num">' + proj.toFixed(1) + '</b><i></i><small>Proj</small></span>'
      : '';
    return '<section class="v3p-c2" aria-label="Recent results' + (line != null ? ' against the line' : '') + '">'
      + '<header><div>' + title + sub + '</div>' + seg + '</header>'
      + (doc.history && typeof doc.history.research_note === 'string' && (r.sport === 'soccer'
        || (r.sport === 'tennis' && r.market.period === 'set1' && doc.history.competition === 'atp_challenger'))
        ? '<p class="v3p-c2__ctx">' + esc(V.researchNote(r, doc.history.research_note)) + '</p>' : '')
      + (study ? V.splits.controls(study, list) : '')
      + '<div class="v3p-c2__sum' + (parlayStrip && !(t && t.push) ? ' is-compact' : '') + '" aria-label="Last ' + n + ' ' + esc(unitOf(r, n)) + esc(short) + '">' + sum.join('') + '</div>'
      + factBar
      + (study && n > 20 ? '<div class="v3s-scroll" tabindex="0" role="region" aria-label="All results, scroll to view older games">' : '')
      + '<div class="v3p-c2__plot' + (signed ? ' is-signed' : '') + (years ? ' has-years' : '') + (projBar ? ' has-proj' : '') + '"' + (line != null || n > 20 ? ' style="' + (line != null ? '--ln:' + (pos(line) * 100).toFixed(1) + '%;--line-height:' + pos(line).toFixed(6) + ';' : '') + (n > 20 ? 'min-width:' + (n * 28 + 60) + 'px' : '') + '"' : '') + '>' + axis + (line != null ? '<span class="v3p-c2__line" aria-hidden="true"><em class="sc-num">' + esc(line) + '</em></span>' : '') + '<div class="v3p-c2__bars' + (n > 12 ? ' is-many' + (long ? ' is-long' : '') : n > 6 ? ' is-some' : '') + '" data-n="' + n + '">' + bars + '</div>' + projBar + '</div>'
      + (study && n > 20 ? '</div>' : '')
      + '<p class="v3p-c2__cap">Last ' + n + ' ' + esc(unitOf(r, n)) + esc(short) + ', oldest to newest' + (line != null ? ' · dashed line = ' + esc(line) : '') + (stacked ? ' · Maps stack from the bottom.' : '') + (marked ? ' · ● Long map or blowout' : '') + '</p>'
      + detail
      + parlayStrip
      + supportStrip
      + parts()
      + dotaFormula
      + inspect()
      + (study ? V.splits.log(study, list, stat) : L3 ? '<details class="v3p-c2__tbl"><summary>View as a table</summary><div class="v3p-c2__scroll"><table><thead><tr><th>Date</th><th>Opponent</th><th>' + esc(per || 'Period') + '</th><th class="r">' + esc(stat) + '</th><th class="r">Result</th></tr></thead><tbody>'
        + list.map(function (g) { return '<tr><td>' + esc(niceDate(g.date) || '') + '</td><td>' + esc(g.opponent || '—') + '</td><td>' + esc((g.maps || []).map(mapName).join(', ') || '—') + '</td><td class="r sc-num">' + esc(raw(g.value)) + '</td><td class="r">' + esc(line == null ? '—' : g.value === line ? 'Push' : g.value > line ? 'Over' : 'Under') + '</td></tr>'; }).join('') + '</tbody></table></div></details>' : '')
      + '<p class="v3p-c2__foot"><span class="v3p-c2__legend">' + legend + '</span><span>' + (study && study.changed ? 'Historical results only. Your selected offer and forecast are unchanged.' : line == null ? 'Historical results only.' : 'Results use today’s line. The forecast is shown separately.') + '</span></p></section>'
      /* Form comparison belongs to the original card. Keep its approved sample
         and its regulation-time label even when extra split rows are available. */
      + (study && study.changed ? '' : formCompare3(r, study ? study.source : all, line, side, n, stat, per));
  }
  /* audit-cards-1231: a rising or falling average speaks for a side only when the last five also sit on that side of the line.
     Up but still under it (or down but still over it) is context: d = 0 for both sides alike. */
  function formSide(a5, b5, line, up) {
    var move = a5 - b5, at = a5 - line;
    return Math.abs(move) < 1e-9 || Math.abs(at) < 1e-9 || (move > 0) !== (at > 0) ? 0 : move * up;
  }
  /* cl-2: what the results say. One finding that supports the side, one that works against it, one thing that is context or could
     change the read. Each says its sample. The projection, the chance and the letter are in the line panel once and are not repeated
     here; nothing here is a model input unless the Overview's own "Why" list marks it so. */
  function key2Html(r, doc, st, id) {
    if (!doc) return '';
    var all = samePeriod3(r, doc) ? series(doc) : [], line = lineNum(r.offer.line), side = sideOf(r, st), sc = r.scout || {}, up = side === 'under' ? -1 : 1;
    var S = cap1(side || ''), unit = function (n) { return unitOf(r, n); }, cand = [], out = [];
    var item = function (cls, tag, html, smp) { out.push('<li class="' + cls + '"><span class="v3p-k2__tag">' + esc(tag) + '</span><p>' + html + '</p>' + (smp ? '<small>' + esc(smp) + '</small>' : '') + '</li>'); };
    if (all.length && line != null) {
      var n = chartN(id, all).n, win = all.slice(0, n), t = split(win, line);
      cand.push({d: side ? (side === 'under' ? t.under - t.over : t.over - t.under) : 0,
        html: 'Over in <b class="sc-num">' + t.over + '</b>, Under in <b class="sc-num">' + t.under + '</b>' + (t.push ? ', push in <b class="sc-num">' + t.push + '</b>' : '') + ' at ' + esc(line) + '.', smp: 'Last ' + t.n + ' ' + unit(t.n)});
      var avg = win.reduce(function (a, g) { return a + g.value; }, 0) / win.length, gap = avg - line;
      cand.push({d: Math.abs(gap) < 1e-9 ? 0 : gap * up, html: 'Average <b class="sc-num">' + esc(fx(avg, lowCount(r))) + '</b>, <b class="sc-num">' + esc(fx(Math.abs(gap), lowCount(r))) + '</b> ' + (gap > 0 ? 'above' : gap < 0 ? 'below' : 'at') + ' the ' + esc(line) + ' line.', smp: 'Last ' + win.length + ' ' + unit(win.length)});
      if (all.length >= 10) {
        var a5 = all.slice(0, 5).reduce(function (a, g) { return a + g.value; }, 0) / 5, b5 = all.slice(5, 10).reduce(function (a, g) { return a + g.value; }, 0) / 5;
        cand.push({d: formSide(a5, b5, line, up), html: 'Last 5 average <b class="sc-num">' + esc(fx(a5, lowCount(r))) + '</b>, the 5 before <b class="sc-num">' + esc(fx(b5, lowCount(r))) + '</b>.', smp: 'Last 10 ' + unit(10)});
      }
      var hh = doc.h2h;
      if (hh && hh.opponent && num(hh.n) && hh.n > 0 && num(hh.over) && num(hh.under) && hh.over + hh.under > 0)
        cand.push({d: side ? (side === 'under' ? hh.under - hh.over : hh.over - hh.under) : 0, html: 'Against ' + esc(hh.opponent) + ': Over in <b class="sc-num">' + hh.over + '</b>, Under in <b class="sc-num">' + hh.under + '</b> at ' + esc(line) + '.', smp: hh.n + ' head-to-head ' + unit(hh.n)});
    }
    if (sc.chance_withheld) item('is-ctx', 'Held', 'Grader shows no chance on this line.' + (sc.hold && sc.hold.short ? ' ' + esc(sc.hold.short) + '.' : ''), '');
    if (side) {
      var f = cand.filter(function (c) { return c.d > 0; })[0], a = cand.filter(function (c) { return c.d < 0; })[0];
      if (f) item('is-for', 'Supports ' + S, f.html, f.smp);
      if (a) item('is-against', 'Works against ' + S, a.html, a.smp);
      if (!f && !a && cand[0]) item('is-ctx', 'Even', cand[0].html, cand[0].smp);
    } else cand.slice(0, 2).forEach(function (c) { item('is-ctx', 'Past results', c.html, c.smp); });
    /* context / what could change: CS2 = the two maps picked below (research only); else a line that moved; else how old the price is */
    var done = out.length >= 3;
    if (!done && r.sport === 'cs2') {
      var pool = mapPool(r, doc), sel = pool.state === 'ok' ? defaultPick(id, pool).filter(function (x) { return pool.by[x] && pool.by[x].n > 0; }) : [], p = pool.state === 'ok' ? pooled(r, pool, sel) : null;
      if (p && p.delta) { item('is-ctx', 'Map research', esc(p.names) + ': <b class="sc-num">' + p.value.text + '</b> ' + (p.stat === 'hs' ? 'headshots' : 'kills') + ' a map, <b class="sc-num">' + signed(p.delta) + '</b> against the line’s pace of ' + p.pace.text + '.', p.n + ' HLTV maps, last 12 months · research only, not part of the grade'); done = true; }
    }
    if (!done && r.offer.moved_from != null && line != null) { item('is-ctx', 'Line moved', 'This line opened at <b class="sc-num">' + esc(r.offer.moved_from) + '</b> and is now <b class="sc-num">' + esc(line) + '</b>.', bookAge(r.offer)); done = true; }
    return out.length ? '<section class="v3p-k2" aria-label="What the results say"><h4>What the results say</h4><ul>' + out.join('') + '</ul></section>' : '';
  }
  /* ================================================================ cl-7: layout 3 */
  var T3 = {}, SAID = {}, FOLD3 = false;
  /* the head of the selection: the side and line the member is looking at, the stat and period, and how old the price is. The hub's own
     select, side toggle, chance, grade, stake and action follow it unchanged (their text and disabled states are the hub's). */
  /* a feed that names the period inside the stat ("MAPS 1-2 Kills" + "MAPS 1-2", live Dota 2026-12-04): the period is said once, in sentence case */
  function per3(r) { return String(r.market.period_label || '').replace(/^MAPS?\b/, function (m) { return m.charAt(0) + m.slice(1).toLowerCase(); }); }
  function stat3(r) {
    var st = statOf3(r), p = String(r.market.period_label || ''), i = p ? st.toLowerCase().indexOf(p.toLowerCase()) : -1;
    return i < 0 ? st : (st.slice(0, i) + st.slice(i + p.length)).replace(/^[\s·,\-]+|[\s·,\-]+$/g, '') || st;
  }
  function sel3Html(r, st) {
    var side = st && st.side ? st.side : '', line = r.offer.line;
    var stat = stat3(r), period = per3(r);
    // Some esports sources send "Kills on Maps 1+2" for a Maps 1-2 offer.
    // Only shorten an exact contiguous sequence. Keep other map numbers intact.
    var pair = /^(.*\S)\s+on maps\s+([1-9])\s*\+\s*([1-9])$/i.exec(stat);
    if (pair && +pair[3] === +pair[2] + 1 &&
        period.toLowerCase().replace(/\s+/g, '').replace('–', '-') === 'maps' + pair[2] + '-' + pair[3]) stat = pair[1];
    return '<p class="v3p-sel3__eb">Selected line</p><h4 class="sc-num">' + esc(side ? side + ' ' : '') + (line != null ? '<span class="v3p-sel3__n">' + esc(line) + '</span>' : '') + '</h4>'
      + '<p class="v3p-sel3__mk"><span>' + esc(stat) + '</span>' + (period ? '<span>' + esc(period) + '</span>' : '') + '</p>';
  }

  // A long player market list should open on the selected market. Move its
  // own scroller once, never the card, and leave later manual browsing alone.
  function locateMarket(box) {
    var rail = box.querySelector(':scope > .h-player-markets');
    if (!rail || rail.__placed) return;
    var active = rail.querySelector('button[aria-pressed=true]');
    if (!active) return;
    rail.__placed = true;
    requestAnimationFrame(function () {
      if (!rail.isConnected || !active.isConnected || !rail.clientWidth) return;
      var outer = rail.getBoundingClientRect(), item = active.getBoundingClientRect();
      /* dock-1222: on a phone the selected market leads the row (centred, it cut the chip before it mid-word) */
      if (item.left < outer.left || item.right > outer.right) {
        rail.scrollLeft += item.left - outer.left - (window.matchMedia('(max-width:1023px)').matches ? 16 : Math.max(0, (outer.width - item.width) / 2));
      }
    });
  }
  /* projection against the line on one labelled scale, then the book-implied chance, fenced off: a market price, not the estimate */
  function cmp3Html(r, doc, st) {
    var side = st && st.side ? st.side.toLowerCase() : '', proj = r.scout && r.scout.projection, ln = lineNum(r.offer.line), out = '';
    var payout = r.scout && r.scout.ap === 'payout';
    if (payout) proj = null; // A number implied by price is not a second independent projection.
    if (num(proj) && ln != null) {
      var gap = Math.round((proj - ln) * 10) / 10, span = Math.max(Math.abs(gap) * 2.4, ln * 0.12, 1), lo = Math.min(proj, ln) - span / 2, hi = Math.max(proj, ln) + span / 2;
      var x = function (v) { return ((v - lo) / (hi - lo) * 100).toFixed(1); };
      out += '<p class="v3p-cmp3__t"><b class="sc-num">' + esc(proj.toFixed(1)) + '</b> projected · ' + (gap === 0 ? 'at the ' + esc(ln) + ' line' : '<b class="sc-num">' + esc(Math.abs(gap).toFixed(1)) + '</b> ' + (gap > 0 ? 'above' : 'below') + ' the ' + esc(ln) + ' line') + '</p>'
        + '<div class="v3p-scale3" role="img" aria-label="' + esc('Line ' + ln + ', projection ' + proj.toFixed(1)) + '"><span class="v3p-scale3__ax"></span><span class="v3p-scale3__gap" style="left:' + x(Math.min(proj, ln)) + '%;width:' + (Math.abs(proj - ln) / (hi - lo) * 100).toFixed(1) + '%"></span>'
        + '<span class="v3p-scale3__m is-line" style="left:' + x(ln) + '%">Line ' + esc(ln) + '</span><span class="v3p-scale3__m is-proj" style="left:' + x(proj) + '%">Projection ' + esc(proj.toFixed(1)) + '</span></div>';
    }
    var mc = marketChance(r, doc, side);
    if (mc) out += '<div class="v3p-mkt3"><b class="sc-num">' + esc(mc.v) + '</b><span>Book-implied chance' + (side ? ' of ' + esc(cap1(side)) : '') + '</span><small>' + esc((mc.full || mc.src) + ' · a market price, not the Grader’s estimate') + '</small></div>';
    var say = payout || part('why') ? whyText(r, doc, side) : '';
    // A held first issue can have an independent, time-limited log.
    // Keep its weighted mean out of the chance, selected side and model gap.
    var hist = r.point_estimate, sc = r.scout || {}, recent = '';
    if (!num(proj) && !sc.side && !sc.grade && sc.units === 0 && r.research_only && r.slip_ok === false &&
        (r.sport === 'soccer' && r.soccer_form && sc.source_hold && sc.ap === 'usual' ||
         r.sport === 'nfl' && r.price_ladder_only && r.market.stat === 'field_goals' && r.market.period === 'first_half') &&
        hist && hist.model === 'history-p1' && num(hist.projection) && Number.isInteger(hist.n) && hist.n >= 3 && hist.n <= 20 &&
        num(sc.alternate_until) && num(r.history_until) && ladderTime() < 1000 * Math.min(sc.alternate_until, r.history_until)) {
      recent = '<p class="v3p-cmp3__t v3p-cmp3__why" data-form-mean>Recent form <b class="sc-num">' +
        esc(hist.projection.toFixed(Math.abs(hist.projection) < 10 ? 2 : 1)) + '</b> from ' + hist.n +
        (r.sport === 'soccer' ? ' matches' : ' first halves') + '</p>';
    }
    if (!out && recent) return recent + (say ? '<p class="v3p-cmp3__t v3p-cmp3__why">' + esc(say) + '</p>' : '');
    var size = st && /^(?:Stake|Board stake|Grade guide)\s*([\d.]+)U$/.exec(st.stake || '');
    var sizeKind = size && V.stakeLabel && V.stakeLabel(sc, size[1]);
    var note = sizeKind === 'Guide' || sizeKind === 'Board' && !/sport model assigned 0U/i.test(sc.stake_reason || '')      /* the hub's own sentence says it already */
      ? '<p class="v3p-cmp3__t v3p-cmp3__why" data-size-source>' + (sizeKind === 'Board' ? 'Board stake' : 'Grade guide') +
        ' ' + esc(size[1]) + 'U · Sport model 0U</p>' : '';
    if (!out) return note + (say ? '<p class="v3p-cmp3__t v3p-cmp3__why">' + esc(say) + '</p>' : '');      /* no figures to fold: the last games alone */
    var sumr = [num(proj) ? '<b class="sc-num">' + esc(proj.toFixed(1)) + '</b> projected' : '', mc ? 'book-implied <b class="sc-num">' + esc(mc.v) + '</b>' : ''].filter(Boolean).join(' · ');
    if (num(proj) && ln != null && !mc) {
      sumr += ' · ' + (gap === 0 ? 'at the line' : esc(Math.abs(gap).toFixed(1)) + (gap > 0 ? ' above' : ' below'));
    }
    /* a wide window has no summary row (the figures stand open): there the last games take the first line's place, over the bar with the projection and the line */
    var wide = say && whyText(r, doc, side, num(proj) && ln != null);
    if (say) sumr = esc(say);
    if (wide) out = '<p class="v3p-cmp3__t v3p-cmp3__why">' + esc(wide) + '</p>' + out;
    return note + recent + '<details class="v3p-fold3' + (say ? ' is-why' : '') + '"' + (FOLD3 || !window.matchMedia || !window.matchMedia('(max-width:899px)').matches ? ' open' : '') + '><summary data-v3p-fold><span>' + sumr + '</span></summary>' + out + '</details>';
  }

  /* cl-8: the per-game layer of layout 3. Every sport gets research made of that game's own measures: a profile strip (CS2 sides and
     setting, LoL lane and team, Dota role / kill share / lane, NBA minutes, NFL workload, soccer role and minutes, tennis surface and
     format), a research tab named for the game (the hub's own panels for that game, shown in place, never recomputed), and for
     NBA / NFL the stat against the opportunity it came from, game by game. Only fields the card's doc carries; a missing value is
     left out, never 0; status words never show. Display only. */
  var HEDGE3 = /questionable|day[- _]to[- _]day|unconfirmed|uncertain|probable|doubtful|not validated/i;
  var LANE = {top: 'Top lane', jungle: 'Jungle', jng: 'Jungle', mid: 'Mid lane', middle: 'Mid lane', bot: 'Bot lane', bottom: 'Bot lane', adc: 'Bot lane', support: 'Support', sup: 'Support'};
  var GTITLE = {cs2: 'Sides and setting', lol: 'Lane and team', dota: 'Role and share of the fights', nba: 'Role and minutes', nfl: 'Role and workload', soccer: 'Role and minutes', tennis: 'Surface and format'};
  var PART1 = {min: 'minute', targets: 'target', rush_att: 'carry', pass_att: 'pass attempt'};
  var RES3 = 'Research · not in the grade';
  function ctxRows(doc, rx) {
    return ((doc && doc.context && doc.context.rows) || []).filter(function (f) {
      return f && f.label && f.value != null && f.value !== '' && rx.test(String(f.group || '') + '|' + f.label) && !(typeof f.value === 'string' && HEDGE3.test(f.value));
    });
  }
  function partGames(doc) {
    var S = doc && doc.sports_card;
    return S && Array.isArray(S.games) ? S.games.filter(function (g) { return g && g.pl && num(g.p); }) : [];
  }
  /* The map read is shared across a player's offers. Only use the finished-map sample
     for this exact player, fixture and UTC day. Never mix the two rating windows. */
  function sideFacts(r, doc) {
    var out = [], url = r.offer && hmUrl(r, doc), entry = url && HM[url], maps = entry && entry.state === 'ok' && entry.doc;
    var s = maps && maps.sides, pid = r.player && r.player.id, event = r.event || {};
    function add(label, rating, n, windowLabel) {
      if (num(rating) && rating >= 0 && Number.isSafeInteger(n) && n > 0) {
        out.push({k: label + ' side rating', v: rating.toFixed(2), n: 'HLTV · ' + windowLabel + ' · ' + n + (n === 1 ? ' map' : ' maps')});
      }
    }
    if (s && maps.source === 'HLTV' && maps.state === 'ok' && (typeof pid === 'string' || num(pid)) && /^[1-9]\d{0,8}$/.test(pid)
        && (typeof maps.hltv_id === 'string' || num(maps.hltv_id)) && String(maps.hltv_id) === String(pid)
        && /^hltv:[1-9]\d{0,8}$/.test(event.id) && s.event === event.id && s.days === 365
        && s.as_of === maps.as_of && s.as_of === new Date(ladderTime()).toISOString().slice(0, 10)
        && s.since === new Date(Date.parse(s.as_of) - 364 * 86400000).toISOString().slice(0, 10)
        && (!event.start_utc || Date.parse(event.start_utc) >= Date.parse(s.as_of))) {
      var overall = ((maps.windows || {})['12m'] || {}).overall;
      if (overall && Number.isSafeInteger(overall.maps)) {
        var limit = Math.min(400, overall.maps);
        if (s.ct_maps <= limit) add('CT', s.ct_rating, s.ct_maps, 'last 365 days');
        if (s.t_maps <= limit) add('T', s.t_rating, s.t_maps, 'last 365 days');
      }
    }
    var hl = (doc.cs2_card || {}).hltv || {};
    if (!out.length && typeof hl.window === 'string' && /^(3|6|12)\s*(m|months?)$/i.test(hl.window)) {
      add('CT', hl.ct_rating, hl.maps, 'last ' + hl.window);
      add('T', hl.t_rating, hl.maps, 'last ' + hl.window);
    }
    return out;
  }
  function gameOf(r, doc) {
    if (!doc || !r) return null;
    var s = r.sport, S = doc.sports_card, pd = doc.player_data;
    if (s === 'cs2') return doc.cs2_card ? {label: sideFacts(r, doc).length ? 'Sides & setting' : 'Setting', hub: 'stats'} : null;
    if (s === 'lol') { var ch = series(doc).some(function (g) { return (g.champs || []).some(Boolean); }); return ch || doc.lol_card ? {label: ch ? 'Champions' : 'Lane & team', hub: 'stats'} : null; }
    if (s === 'dota') return pd && typeof pd === 'object' && ((pd.games || []).length || pd.shares || pd.lanes) ? {label: 'Heroes & lanes', hub: 'overview'} : null;
    if (s === 'nba' || s === 'nfl') return S ? {label: S.part_label && partGames(doc).length ? S.part_label : 'Splits', hub: 'stats'} : null;
    return null;
  }
  /* a source's own field name ("Xg", "Full Match Keeper Conceded") in the words the rest of the card uses */
  function named3(k) { var ui = window.scoutNames; return ui && ui.measureName ? ui.measureName(k) : k; }
  function factsOf(r, doc) {
    var s = r.sport, out = [], add = function (k, v, n) { if (v != null && v !== '' && !HEDGE3.test(String(v))) out.push({k: named3(k), v: String(v), n: n || ''}); };
    var role = String((r.player && r.player.role) || '').trim();
    if (s === 'cs2') {
      var env = (doc.cs2_card || {}).environment || {};
      out = sideFacts(r, doc);
      if (env.tonight === 'lan' || env.tonight === 'online') add('Tonight', env.tonight === 'lan' ? 'LAN' : 'Online', env.event || '');
    } else if (s === 'lol') {
      var L = doc.lol_card || {}, tw = L.team_win || {}, mk = tw.market || {};
      if (role) add('Role', LANE[role.toLowerCase()] || role, '');
      ctxRows(doc, /\|Series length$/).forEach(function (f) { add('Series', f.value, ''); });
      if (L.scope_games) add('Games counted', cap1(String(L.scope_games)), 'The way this line settles');
      if (num(tw.elo)) add('Team win chance, model', (tw.elo * 100).toFixed(1) + '%', 'In the projection');
      if (mk.found && num(mk.p)) add('Team win chance, market', (mk.p * 100).toFixed(1) + '%', 'A market price · not in the grade');
    } else if (s === 'dota') {
      var pd = doc.player_data || {}, sh = pd.shares || {}, ln = pd.lanes || {};
      if (role) add('Role', role, '');
      var sn = num(sh.maps) && sh.maps > 0 ? 'Newest ' + sh.maps + (sh.maps === 1 ? ' game' : ' games') + ' with a full scoreboard' : '';
      if (sn && num(sh.kill_share)) add('Kill share', (sh.kill_share * 100).toFixed(1) + '%', sn + ' · of the team’s kills');
      if (sn && num(sh.assist_share)) add('Assist participation', (sh.assist_share * 100).toFixed(1) + '%', sn + ' · assists per teammate kill');
      var lg = ln.status === 'ok' && Array.isArray(ln.games) ? ln.games.filter(function (g) { return g && DLANE[g.lane]; }) : [];
      if (lg.length) {
        var cnt = {}, top = null; lg.forEach(function (g) { cnt[g.lane] = (cnt[g.lane] || 0) + 1; if (!top || cnt[g.lane] > cnt[top]) top = g.lane; });
        add('Lane played', DLANE[top], cnt[top] + ' of ' + lg.length + (lg.length === 1 ? ' map' : ' maps') + ' with lane data');
      }
    } else if (s === 'nba' || s === 'nfl') {
      /* audit-cards-1210: the opportunity leads - NBA minutes and the minutes change, NFL the prop's own workload (targets / carries /
         pass attempts) with snap share and the matching target or carry share - each only when the card's doc carries it */
      var S = doc.sports_card || {}, pg = partGames(doc), w = pg.slice(0, 10), ENG = (S.engine && S.engine.rows) || [];
      var eng = function (k) { for (var i = 0; i < ENG.length; i++) { var x = ENG[i]; if (x && x.key === k && num(x.value) && x.status !== 'proxy' && !HEDGE3.test(String(x.label || ''))) return x; } return null; };
      var pc = function (v) { return (v * 100).toFixed(1) + '%'; };
      if (w.length && S.part_label) add(S.part_label + ' a game', (w.reduce(function (a, g) { return a + g.p; }, 0) / w.length).toFixed(1), 'Last ' + w.length + (w.length === 1 ? ' game' : ' games') + ' played');
      if (s === 'nba') {
        var rc = eng('role_change'), sr = eng('starter_rate_l10');
        if (rc) add('Minutes change', (rc.value > 0 ? '+' : rc.value < 0 ? MINUS : '') + Math.abs(rc.value).toFixed(1) + ' min', 'Last 3 games against last 10 · ' + RES3.toLowerCase());
        if (sr) add('Started', pc(sr.value), 'Share of the last 10 games');
      } else {
        var share = S.part === 'targets' ? ['tgt_share_l3', 'Target share'] : S.part === 'rush_att' ? ['carry_share_l3', 'Carry share'] : null;
        if (S.part === 'targets') ENG.forEach(function (x) { if (x && /route/i.test(String(x.key || '')) && num(x.value) && x.status !== 'proxy' && !HEDGE3.test(String(x.label || ''))) add(String(x.label), x.value > 0 && x.value <= 1 && /share|rate/i.test(String(x.label)) ? pc(x.value) : fx(x.value, 1), RES3); });
        var sh = share && eng(share[0]), sn = eng('snap_share_l3');
        if (sh) add(share[1], pc(sh.value), 'Last 3 games · ' + RES3.toLowerCase());
        if (sn) add('Snap share', pc(sn.value), 'Last 3 games');
      }
      if (role) add('Position', role, '');
      if (S.next_opp && S.next_opp === r.player.opponent && typeof S.next_home === 'boolean') add('This game', S.next_home ? 'Home' : 'Away', (S.next_home ? 'vs ' : 'at ') + S.next_opp);
      var rg = pg.filter(function (g) { return num(g.v) && g.p > 0; }).slice(0, 10), tp = rg.reduce(function (a, g) { return a + g.p; }, 0);
      if (rg.length >= 3 && tp > 0 && PART1[S.part]) add((statOf3(r) || 'Stat') + ' per ' + PART1[S.part], (rg.reduce(function (a, g) { return a + g.v; }, 0) / tp).toFixed(2), 'Last ' + rg.length + ' games played · ' + RES3.toLowerCase());
    } else if (s === 'soccer') {
      /* audit-cards-1210: role-aware - the prop's own stat first, then the measures of the player's job (keepers saves and shots on
         target faced, attackers shots, pass props passes), then minutes. Only averages the doc carries; exact names only. */
      ctxRows(doc, /^Match\|Starting lineup$/).forEach(function (f) { add(f.label, f.value, 'This match'); });
      if (role) add('Role', role, '');
      var st = String(r.market.stat || ''), rl = role.toLowerCase();
      var keep = /keeper|^gk$/.test(rl) || /^(saves|fantasy_goalie|goals_conceded|goalie)/.test(st);
      var set = /^pass/.test(st) ? ['Passes Attempted', 'Passes Completed', 'Touches']
        : keep ? ['Saves', 'Goals Conceded']
        : /attack|forward|striker|winger/.test(rl) ? ['Shots', 'Shots On Target', 'Goals']
        : /defend|back/.test(rl) ? ['Clearances', 'Tackles', 'Interceptions']
        : /mid/.test(rl) ? ['Passes Attempted', 'Shots', 'Tackles'] : [];
      var avs = avgPick(doc, [titleKey(st)].concat(set));
      avs.slice(0, 3).forEach(function (f) { add(f.label, f.value, f.group); });
      if (keep && r.player.team) {
        ctxRows(doc, /^Team form/).forEach(function (f) {
          var m = /^(.*) · Shots on target for \/ against · last (\d+)$/.exec(String(f.label)), v = String(f.value).split(' / ');
          if (m && m[1] === r.player.team && m[2] === '5' && v.length === 2) add('Team shots on target faced · last 5', v[1], f.group);
        });
      }
      avgPick(doc, ['Minutes']).slice(0, 1).forEach(function (f) { add(f.label, f.value, f.group); });
      if (!avs.length && !set.length) ctxRows(doc, /averages\|/i).filter(function (f) { return String(f.label).split(' · ')[0] !== 'Minutes'; }).slice(0, 3).forEach(function (f) { add(f.label, f.value, f.group); });
    } else if (s === 'tennis') {
      /* audit-cards-1210: tonight's surface and best-of format only when the data states them for this match (never read off past
         matches); the prop's own stat average leads the averages */
      var seen = {};
      ctxRows(doc, /^(Match|Used in forecast)\|(Surface|Match format)$/).forEach(function (f) { if (seen[f.label]) return; seen[f.label] = 1; add(f.label, f.value, f.group === 'Used in forecast' ? 'Used in the forecast' : 'This match'); });
      if (!seen['Match format'] && num(r.event.best_of)) add('Match format', 'Best of ' + r.event.best_of + ' sets', 'This match');
      var tav = avgPick(doc, [titleKey(r.market.stat)]);
      tav.concat(ctxRows(doc, /averages\|/i).filter(function (f) { return tav.indexOf(f) < 0; })).slice(0, 3).forEach(function (f) { add(f.label, f.value, f.group); });
    }
    return out;
  }
  var DLANE = {safe: 'Safe lane', mid: 'Mid lane', off: 'Off lane'};
  /* the server's average label is the stat key title-cased ('passes_attempted' -> 'Passes Attempted') then ' · last N'; matched exactly
     on the part before ' · ', so 'Shots' never picks 'Shots On Target' */
  var titleKey = function (k) { return String(k || '').split('_').map(function (w) { return w ? w.charAt(0).toUpperCase() + w.slice(1).toLowerCase() : w; }).join(' '); };
  function avgPick(doc, names) {
    var rows = ctxRows(doc, /averages\|/i), out = [];
    names.forEach(function (k) { rows.forEach(function (f) { if (String(f.label).split(' · ')[0] === k && out.indexOf(f) < 0) out.push(f); }); });
    return out;
  }
  function prof3Html(r, doc) {
    if (!doc) return '';
    var fs = factsOf(r, doc);
    if (!fs.length) return '';
    var title = GTITLE[r.sport] || 'Player profile';
    if (r.sport === 'cs2' && !fs.some(function (f) { return / side rating$/.test(f.k); })) title = 'Setting';
    if (r.sport === 'tennis') {
      var hasSurface = fs.some(function (f) { return /surface/i.test(f.k); });
      var hasFormat = fs.some(function (f) { return /format|best of/i.test(f.k); });
      title = hasSurface && hasFormat ? 'Surface and format' : hasSurface ? 'Surface and player context' : hasFormat ? 'Format and player context' : 'Player context';
    }
    return '<section class="v3p-g3" aria-label="' + esc(title) + '"><h4>' + esc(title) + '</h4><dl class="v3p-g3__facts">'
      + fs.map(function (f) { return '<div><dt>' + esc(f.k) + '</dt><dd><b class="sc-num">' + esc(f.v) + '</b>' + (f.n ? '<small>' + esc(f.n) + '</small>' : '') + '</dd></div>'; }).join('') + '</dl></section>';
  }
  /* NBA / NFL: the stat and the opportunity it came from in the same game (minutes, targets, carries, pass attempts), oldest left.
     A game he did not play, or one with no opportunity number saved, is left out: nothing is drawn as 0 that was not 0. */
  function opp3Html(r, doc) {
    var S = doc && doc.sports_card, line = lineNum(r.offer.line);
    if (!S || !S.part_label || (r.sport !== 'nba' && r.sport !== 'nfl')) return '';
    var gs = partGames(doc).filter(function (g) { return num(g.v); }).slice(0, 10).reverse();
    if (gs.length < 3) return '';
    var stat = statOf3(r) || 'Result', part = S.part_label, vmax = Math.max.apply(null, gs.map(function (g) { return g.v; }).concat(num(line) ? [line] : [])) || 1, pmax = Math.max.apply(null, gs.map(function (g) { return g.p; })) || 1;
    var cls = function (g) { return !num(line) ? '' : g.v > line ? ' is-over' : g.v < line ? ' is-under' : ' is-push'; };
    var word = function (g) { return !num(line) ? '' : g.v > line ? 'Over' : g.v < line ? 'Under' : 'Push'; };
    var cols = gs.map(function (g) {
      return '<div class="v3p-o3__col"><span class="v3p-o3__n sc-num">' + esc(raw(g.v)) + '</span><span class="v3p-o3__up"><i class="v3p-o3__bar' + cls(g) + '" style="height:' + Math.max(3, Math.round(g.v / vmax * 100)) + '%"></i></span>'
        + '<span class="v3p-o3__dn"><i style="height:' + Math.max(3, Math.round(g.p / pmax * 100)) + '%"></i></span><span class="v3p-o3__n sc-num">' + esc(raw(g.p)) + '</span><small>' + esc(g.o || '—') + '</small></div>';
    }).join('');
    var rows = gs.slice().reverse().map(function (g) { return '<tr><td>' + esc(niceDate(g.d) || '—') + '</td><td>' + esc((g.h === true ? 'vs ' : g.h === false ? 'at ' : '') + (g.o || '—')) + '</td><td class="sc-num">' + esc(raw(g.v)) + '</td><td>' + esc(word(g)) + '</td><td class="sc-num">' + esc(raw(g.p)) + '</td></tr>'; }).join('');
    return '<section class="v3p-o3"><header><div><h4>' + esc(stat + ' and ' + part.toLowerCase() + ', game by game') + '</h4><p>' + esc('Last ' + gs.length + ' games played, oldest on the left' + (num(line) ? '. Compared with today’s line of ' + line : '') + '.') + '</p></div></header>'
      + '<div class="v3p-o3__plot" role="img" aria-label="' + esc(stat + ' above, ' + part.toLowerCase() + ' below, for the last ' + gs.length + ' games played. The table below lists every game.') + '">'
      + '<span class="v3p-o3__lab is-a">' + esc(stat) + '</span><span class="v3p-o3__lab is-b">' + esc(part) + '</span>'
      + (num(line) ? '<span class="v3p-o3__line" style="bottom:calc(var(--o3-dn) + ' + Math.round(line / vmax * 100) + ' * var(--o3-up) / 100)"><em class="sc-num">Line ' + esc(line) + '</em></span>' : '')
      + '<div class="v3p-o3__cols">' + cols + '</div></div>'
      + (num(line) ? '<p class="v3p-o3__key"><span class="is-over">Over</span><span class="is-under">Under</span><span class="is-part">' + esc(part) + '</span></p>' : '')
      + '<details class="v3p-c2__tbl"><summary>View as a table</summary><div class="v3p-scroll3"><table><thead><tr><th>Date</th><th>Game</th><th>' + esc(stat) + '</th><th>' + (num(line) ? 'At ' + esc(line) : '') + '</th><th>' + esc(part) + '</th></tr></thead><tbody>' + rows + '</tbody></table></div></details>'
      + '<p class="v3p-o3__note">' + esc((r.scout && r.scout.ap ? '' : RES3 + '. ') + 'Past games only.') + '</p></section>';
  }
  var EXTRA_TABS = [['study', 'Trends'], ['conditions', 'Compare'], ['matchup', 'Matchup'], ['shooting', 'Shooting'], ['weather', 'Weather'], ['court', 'Opponent'],
    ['lineups', 'Lineups'], ['odds', 'Odds'], ['role', 'Role'], ['history', 'Line history']];
  function isExtraTab(key) { return EXTRA_TABS.some(function (tab) { return tab[0] === key; }); }
  /* audit-cards-1231: right after Results stands what decides a pick in this sport, only when it has something to say. Matchup leads when
     it holds this player's own rows (matchRows3), not when it is the match price or a link alone. Other sports keep the order below. */
  var LEAD_TABS = {nfl: ['game', 'matchup'], nhl: ['matchup', 'role'], soccer: ['matchup', 'lineups'], tennis: ['court']};
  function leadTabs(r, list, panels) {
    var want = (LEAD_TABS[r.sport] || []).filter(function (k) { return k !== 'matchup' || panels.matchupLead; });
    var lead = want.map(function (k) { return list.filter(function (t) { return t[0] === k; })[0]; }).filter(Boolean);
    return list.slice(0, 1).concat(lead, list.slice(1).filter(function (t) { return lead.indexOf(t) < 0; }));
  }
  /* football and hockey draw Matchup for what the opponent allows alone; any other single row waits for company */
  function matchPanel(r, facts, rest) {
    if (rest) return facts + rest;
    var enough = /^(nfl|nhl)$/.test(r.sport) && / allows?( to [^<]*)?<\/dt>/.test(facts) ? 1 : 2;
    return (facts.match(/<dt>/g) || []).length >= enough ? facts : rest;
  }
  function tabs3Html(box, r, cur, g, panels) {
    var hubTabs = [].slice.call(box.querySelectorAll(':scope > .h-card-tabs [data-hub="card-tab"]')).map(function (b) { return [b.getAttribute('data-id'), b.textContent.trim()]; }).filter(function (t) { return t[0] && t[0] !== 'overview'; });
    var more = EXTRA_TABS.filter(function (tab) { return panels[tab[0]]; }).map(function (tab) {
      return [tab[0], panels[tab[0] + 'Label'] || tab[1]];
    });
    var first = more.filter(function (t) { return t[0] === 'study' || t[0] === 'conditions'; });
    var list = [['results', 'Results']].concat(first, r.sport === 'cs2' ? [['maps', 'Maps']] : [], r.sport === 'cs2' && V.duos ? [['duo', 'Head-to-head']] : [], g ? [['game', g.label]] : [], more.slice(first.length), [['evidence', 'Evidence']], hubTabs);
    list = leadTabs(r, list, panels);
    if (r.cs2_research_only) list = list.slice(0, 1);
    return '<div class="v3p-tabs3__in" role="tablist" aria-label="Research">' + list.map(function (t) { return '<button type="button" role="tab" data-v3p-tab="' + esc(t[0]) + '" aria-selected="' + (t[0] === cur) + '">' + esc(t[1]) + '</button>'; }).join('') + '</div>';
  }
  /* evidence: what supports the side, what works against it, and context. Every item says its sample and whether it moved the grade. */
  /* Keep an estimated chance separate from scored results. Show only the
     exact offer's recorded price basis. No conversion of a slip into odds. */
  function gradePrice(r, side, ref) {
    if (!ref) return '';
    var o = r.offer || {}, s = r.scout || {}, now = (window.scoutNow ? window.scoutNow() : Date.now()) / 1000;
    if (ref.side !== side || side !== s.side || ref.p_side !== s.p_side ||
        ref.platform !== o.platform || ref.revision !== o.revision || ref.offer_id !== o.offer_id ||
        ref.line !== o.line || !o[side] || o[side].offered !== true ||
        (ref.until != null && !(num(ref.until) && now < ref.until)) ||
        !(num(ref.decided) && ref.decided >= 0 && ref.decided <= 1 && num(ref.be) && ref.be > 0 && ref.be < 1)) return '';
    var margin = (ref.decided - ref.be) * 100;
    var label = Math.abs(margin) < .05 ? 'At break-even' :
      (margin > 0 ? '+' : '−') + Math.abs(margin).toFixed(1) + ' pts';
    var note = ref.reference ? 'Assumes two independent picks with equal chances. Check the final payout.' :
      'Break-even uses the listed odds for this side.';
    if (ref.push) note += ' Pushes are excluded.';
    var tone = margin < -.05 ? ' is-short' : margin > .05 && s.units > 0 ? ' is-clear' : '';
    return '<div class="v3p-price-test' + tone + '"><div><b>' + esc(ref.basis) + '</b><b class="sc-num">' + label +
      '</b></div><dl><div><dt>Estimate</dt><dd>' + (ref.decided * 100).toFixed(2) +
      '%</dd></div><div><dt>Break-even</dt><dd>' + (ref.be * 100).toFixed(2) +
      '%</dd></div></dl><small>' + note + '</small></div>';
  }
  /* The server keeps its own sentence: Auto-build reads it word for word. Here a soccer or tennis line only says that it has no stake. */
  function zeroWords(r,text){if(window.scoutSize&&scoutSize.on())return scoutSize.words(String(text)).trim();const name={soccer:'soccer',tennis:'tennis'}[r&&r.sport];return name?String(text).replace('The model allocated 0U to this line.','This '+name+' line is shown without a stake.'):text;}
  function gradeRead(r, side, ref) {
    var sc = r.scout || {}, o = r.offer || {}, v = sc.validation || {}, z = sc.sizing || {};
    // Native CS2 can publish a grade or Lean without an allocation. Those
    // records have no entry-sizing explanation and no app-derived read.
    var research = r.sport === 'cs2' && !r.extra && !sc.ap && sc.no_stake === 'model_zero' &&
      sc.units === 0 && sc.units_model === 0 && num(sc.p_side) && sc.p_side > 0 && sc.p_side < 1 &&
      !sc.offer_fact && r.state && r.state.kind === 'ok';
    if (!side || side !== sc.side || (!sc.grade && !research) || sc.hold || sc.std || sc.letter_held ||
        sc.chance_withheld || sc.unavailable || sc.side_unavailable || !o[side] || o[side].offered !== true) return '';
    var named = {'form':'Recent results','books':'Market prices','model+books':'Model and prices',
      'model':'Sport model','payout':'Payout reference','usual':'Historical baseline','share':'History and payout'};
    var source = Object.prototype.hasOwnProperty.call(named, sc.ap) ? named[sc.ap] : 'Sport model';
    var sized = z.version === 'value-1' && z.side === side && num(sc.units) && sc.units === 0;
    var message = sc.ap && typeof v.detail === 'string' ? v.detail : '';
    if (research && !sized) message = (/^[A-D][+-]?$/.test(sc.grade) ? 'The grade describes the model’s estimate.' :
      'The lean shows which side the model favors.') + ' No stake is recommended on this line.';
    var price = gradePrice(r, side, ref);
    if (!sized && !message && !price) return '';
    var basis = sized && num(z.be) && z.be>0 && z.be<1 && z.basis && z.reason !== 'entry_price'
      ? '<span>' + esc(z.basis) + ' · ' + esc((z.be * 100).toFixed(1)) + '% break-even</span>' : '';
    var priceExplained = price && z.reason === 'entry_price' && ref.decided <= ref.be + .0000005;
    var status = sized || research ? '0U' : '';
    if (price && sc.units === 0) status = '0U';
    if (window.scoutSize && scoutSize.on()) { status = ''; message = scoutSize.words(message).trim(); }
    return '<div class="v3p-basis"><div><b>' + esc(price ? 'Price check' : source) + '</b>' +
      (status ? '<b class="sc-num">' + status + '</b>' : '') + '</div>' + (message ? '<p>' + esc(message) + '</p>' : '') +
      (sized && sc.stake_reason && !priceExplained ? '<p>' + esc(zeroWords(r, sc.stake_reason).replace(/\s*Stake 0U\.$/, '')) + '</p>' : '') +
      (price || basis) + '</div>';
  }
  function ev3Html(r, doc, st, id, brief) {
    if (!doc) return '';
    var all = samePeriod3(r, doc) ? series(doc) : [], line = lineNum(r.offer.line), side = sideOf(r, st), sc = r.scout || {}, up = side === 'under' ? -1 : 1;
    var thru = historyThrough(doc), unit = function (n) { return unitOf(r, n) + (thru ? ' · ' + thru.charAt(0).toLowerCase() + thru.slice(1) : ''); }, cand = [], ctx = [], RES = sc.ap ? '' : RES3;   /* ap-1: that grade can be made from these very results */
    if (all.length && line != null) {
      var n = chartN(id, all).n, win = all.slice(0, n), t = split(win, line);
      if (t.dec) cand.push({d: side ? (side === 'under' ? t.under - t.over : t.over - t.under) : 0, html: 'Over ' + esc(line) + ' in <b class="sc-num">' + t.over + ' of ' + t.dec + '</b>' + (t.push ? ' (' + t.push + (t.push === 1 ? ' push' : ' pushes') + ' not counted)' : '') + '.', smp: 'Last ' + t.n + ' ' + unit(t.n), tag: RES});
      var avg = win.reduce(function (a, g) { return a + g.value; }, 0) / win.length, gap = avg - line;
      cand.push({d: Math.abs(gap) < 1e-9 ? 0 : gap * up, html: 'Average <b class="sc-num">' + esc(fx(avg, lowCount(r))) + '</b>, ' + esc(fx(Math.abs(gap), lowCount(r))) + ' ' + (gap > 0 ? 'above' : gap < 0 ? 'below' : 'at') + ' the ' + esc(line) + ' line.', smp: 'Last ' + win.length + ' ' + unit(win.length), tag: RES});
      if (all.length >= 10) {
        var a5 = all.slice(0, 5).reduce(function (a, g) { return a + g.value; }, 0) / 5, b5 = all.slice(5, 10).reduce(function (a, g) { return a + g.value; }, 0) / 5;
        if (Math.abs(a5 - b5) >= 0.05) cand.push({d: formSide(a5, b5, line, up), html: 'Last 5 average <b class="sc-num">' + esc(fx(a5, lowCount(r))) + '</b>, the 5 before that <b class="sc-num">' + esc(fx(b5, lowCount(r))) + '</b>.', smp: 'Last 10 ' + unit(10), tag: RES});
      }
      var hh = doc.h2h;
      if (hh && hh.opponent && num(hh.n) && hh.n > 0 && num(hh.over) && num(hh.under) && hh.over + hh.under > 0)
        cand.push({d: side ? (side === 'under' ? hh.under - hh.over : hh.over - hh.under) : 0, html: 'Against ' + esc(hh.opponent) + ': Over in <b class="sc-num">' + hh.over + '</b>, Under in <b class="sc-num">' + hh.under + '</b> at ' + esc(line) + '.', smp: hh.n + ' head-to-head ' + unitOf(r, hh.n), tag: RES});
    }
    if (r.sport === 'cs2') {
      var pool = mapPool(r, doc), sel = pool.state === 'ok' ? defaultPick(id, pool).filter(function (x) { return pool.by[x] && pool.by[x].n > 0; }) : [], p = pool.state === 'ok' ? pooled(r, pool, sel) : null;
      if (p && p.dv != null) cand.push({d: Math.abs(p.dv) < 1e-9 ? 0 : p.dv * up, html: 'On ' + esc(p.names) + ' the player averages <b class="sc-num">' + esc(fx(p.v, 1)) + '</b> ' + (p.stat === 'hs' ? 'headshots' : 'kills') + ' a map, ' + esc(fx(Math.abs(p.dv), 1)) + ' ' + (p.dv > 0 ? 'above' : 'below') + ' the line’s pace of ' + esc(p.pace.text) + '.', smp: p.n + ' HLTV maps, last 12 months', tag: RES});
    }
    if (!samePeriod3(r, doc) && series(doc).length) {
      ctx.push({html:'The ' + unitOf(r, 1) + ' log covers a different period from this line. View the recorded results in Trends.', smp:'', tag:''});
    }
    if (sc.chance_withheld) ctx.push({html: 'Grader shows no chance on this line.' + (sc.hold && sc.hold.short ? ' ' + esc(sc.hold.short) + '.' : ''), smp: '', tag: ''});
    if (r.offer.moved_from != null && line != null) ctx.push({html: 'This line opened at <b class="sc-num">' + esc(r.offer.moved_from) + '</b> and is now <b class="sc-num">' + esc(line) + '</b>.', smp: bookAge(r.offer), tag: ''});
    var sup = side ? cand.filter(function (c) { return c.d > 0; }) : [], ag = side ? cand.filter(function (c) { return c.d < 0; }) : [];
    ctx = (side ? cand.filter(function (c) { return c.d === 0; }) : cand).concat(ctx);
    sup.sort(function (a, b) { return 0; });
    var S = cap1(side || '');
    var grp = function (cls, title, items) {
      if (!items.length) return '';
      if (brief) items = items.slice(0, 1);
      return '<div class="v3p-ev3__g ' + cls + '"><h5><i aria-hidden="true"></i>' + esc(title) + '</h5><ul>' + items.map(function (e) { return '<li><p>' + e.html + '</p>' + (e.smp || e.tag ? '<small>' + (e.smp ? '<span>' + esc(e.smp) + '</span>' : '') + (e.tag ? '<span class="v3p-tag3">' + esc(e.tag) + '</span>' : '') + '</small>' : '') + '</li>'; }).join('') + '</ul></div>';
    };
    var body = grp('is-for', 'Supports ' + S, sup) + grp('is-against', 'Works against ' + S, ag) + grp('is-ctx', 'Context', ctx);
    var used = sc.ap !== 'payout' && num(sc.projection) && line != null && !sc.chance_withheld && (r.sport !== 'dota' || sc.side) ? sc.ap ? '<p class="v3p-ev3__used">Projection ' + esc(sc.projection.toFixed(1)) + ' against the ' + esc(line) + ' line.</p>' : '<p class="v3p-ev3__used"><span class="v3p-tag3 is-g">' + (sc.workload_games ? 'Workload model' : sc.rotation ? 'Minutes model' : 'Used in the grade') + '</span> Projection ' + esc(sc.projection.toFixed(1)) + ' against the ' + esc(line) + ' line.' + (body ? ' The items ' + (!brief && part('evline') ? 'below' : 'above') + ' are past results and research.' : '') + '</p>' : '';
    if (!body && (brief || !part('evidence'))) return '';
    if (!body && !used) body = '<p class="v3p-ev3__used">No past results for this prop yet.</p>';
    if (!brief && part('evline')) { body = used + body; used = ''; }
    if (!brief) body = gradeRead(r,side,doc.grade_reference) + body;
    return '<section class="v3p-ev3" aria-label="Evidence"><header><h4>Evidence</h4><p>' + (side && (sc.side || sc.offer_fact) ? 'What the numbers say about ' + esc(S + ' ' + line) + '.' : 'What the numbers say at this line.') + '</p></header>' + body + used
      + (brief ? '<button type="button" class="v3p-more3" data-v3p-tab="evidence">All evidence and model inputs</button>' : publicRecord(r)) + '</section>';
  }
  /* splits.prepare has verified this research against the offer. Keep the two teams'
     past veto records separate from the current veto, its estimate and member picks. */
  function pastVetoes(r, doc, study, key) {
    var data = study && study.doc === doc && study.researchState === 'ready' && study.research;
    var rows = data && data.source === 'HLTV' && data.matchup && data.matchup.maps;
    var player = r.player || {}, teams = [player.team, player.opponent], result = {html: '', label: ''};
    if (!Array.isArray(rows) || teams[0] === teams[1]) return result;
    teams.forEach(function (team) {
      if (typeof team !== 'string' || !team.trim()) return;
      var matches = rows.filter(function (m) { return m && m.team === team && typeof m.name === 'string' && mapKey(m.name) === key; });
      if (matches.length !== 1) return;
      var row = matches[0], n = row.vetoes, p = row.picked, b = row.banned;
      if (![n, p, b].every(Number.isSafeInteger) || n < 1 || n > 30 || p < 0 || b < 0 || p + b > n) return;
      var picked = Math.round(100 * p / n) + '%', banned = Math.round(100 * b / n) + '%';
      result.label += ', ' + team + ' picked ' + p + ' and banned ' + b + ' in ' + n + (n === 1 ? ' past veto' : ' past vetoes');
      result.html += '<span class="v3p-t3__past"><span><b>' + esc(team) + '</b> · ' + n + (n === 1 ? ' veto' : ' vetoes') + '</span>'
        + '<span>Picked <b>' + picked + '</b></span><span>Banned <b>' + banned + '</b></span></span>';
    });
    return result;
  }
  function maps3Html(r, doc, k, study) {
    var pool = mapPool(r, doc);
    if (pool.state === 'skip') return '';
    var head = '<header><div><h4>Maps</h4><p>Pick up to two maps to study. HLTV, last 12 months.</p></div><span class="v3p-tag3">Research only</span></header>';
    if (pool.state !== 'ok') return '<section class="v3p-m3">' + head + hmState(hltvMaps(r)) + '</section>';
    var sel = defaultPick(k, pool).filter(function (x) { return pool.by[x] && pool.by[x].n > 0; });
    var inv = r.scout && r.scout.side === 'under', base = pool.base, hsP = isHsProp(r), word = hsP ? 'headshots' : 'kills';
    var per = String(r.market.period_label || '').replace(/^(Maps?)\s+/i, function (a, w) { return w.charAt(0).toUpperCase() + w.slice(1).toLowerCase() + ' '; });
    var hasPast = false;
    var tiles = pool.list.map(function (m) {
      var on = sel.indexOf(m.key), has = m.n > 0, mv = hsP ? (m.t && m.t.hs_maps ? m.t.hs / m.t.hs_maps : null) : R.kpm(m.t), a = V.mapArt(m.key);
      var past = pastVetoes(r, doc, study, m.key);
      if (past.html) hasPast = true;
      var veto = pool.veto ? (m.inP != null ? 'Veto estimate · ' + fx(m.inP, 1) + '% in ' + per : '') : (m.chance != null ? 'HLTV map chance · ' + fx(+m.chance, 1) + '%' : '');
      var conf = m.conf ? 'Confirmed: ' + (m.conf.slot || 'in this series') + (m.conf.by ? ' · ' + m.conf.by + ' pick' : '') : '';
      return '<button type="button" class="v3p-t3' + (has ? '' : ' is-empty') + '" data-v3p-map="' + esc(m.key) + '" aria-pressed="' + (on >= 0) + '"' + (has ? '' : ' disabled')
        + ' aria-label="' + esc(m.name + (has ? ', ' + fx(mv, 1) + ' ' + word + ' a map over ' + m.n + (m.n === 1 ? ' map' : ' maps') + (on >= 0 ? ', Pick ' + (on + 1) + ', press to remove' : ', press to pick') : ', no maps here in the last 12 months') + past.label) + '">'
        + '<span class="v3p-t3__img v3p-map2__art" aria-hidden="true" data-map-name="' + esc(m.name) + '">'
        + '<span class="v3p-t3__scene" data-v3p-art="' + esc(a) + '"' + (PHOTO[m.key] ? ' data-v3p-in="1"' : '') + '>'
        + (PHOTO[m.key] ? '<img src="/v3/photo/map-' + m.key + '-320.webp" srcset="/v3/photo/map-' + m.key + '-320.webp 320w, /v3/photo/map-' + m.key + '-640.webp 640w" sizes="(min-width:1024px) 220px, 46vw" width="320" height="180" alt="" loading="lazy" decoding="async">' : '')
        + '</span><i class="v3p-t3__ck">' + (on >= 0 ? '✓' : '') + '</i></span>'
        + '<span class="v3p-t3__nm"><b class="v3p-mapname">' + esc(m.name) + '</b>' + (on >= 0 ? '<em>Pick ' + (on + 1) + '</em>' : '') + '</span>'
        + '<span class="v3p-t3__st">' + (has ? '<b class="sc-num">' + esc(fx(mv, 1)) + '</b> ' + word + ' a map · ' + m.n + (m.n === 1 ? ' map' : ' maps') : 'No maps here in 12 months') + '</span>'
        + (veto ? '<span class="v3p-t3__vt">' + esc(veto) + '</span>' : '') + (conf ? '<span class="v3p-t3__vt">' + esc(conf) + '</span>' : '') + past.html + '</button>';
    }).join('');
    if (hasPast) head += '<p class="v3p-note3">Past picks and bans cover up to 30 series per team in the last 120 days.</p>';
    var said = SAID[k] || (sel.length === 2 ? 'Two maps picked. Picking a third replaces Pick 1.' : sel.length === 1 ? 'One map picked. Pick one more to combine them.' : 'Pick two maps to combine them.');
    var miss = (pool.missing || []).length ? '<p class="v3p-miss">' + esc(pool.missing.join(', ') + (pool.missing.length === 1 ? ' is confirmed for ' : ' are confirmed for ') + per + (pool.missing.length === 1 ? ' and has' : ' and have') + ' no HLTV maps for this player in the last 12 months, so no combined number includes it.') + '</p>' : '';
    var pair = '', p = pooled(r, pool, sel);
    if (p && p.v != null) {
      var proj = r.scout && r.scout.projection;
      pair = '<div class="v3p-pair3"><h5>' + esc(p.names) + ' <span>— selected-map research</span></h5><p class="v3p-note3">Research context from HLTV, last 12 months. It does not change the Grader’s estimate, grade or stake.</p>';
      if (p.paceV != null) {
        var lo = Math.min(p.v, p.paceV), hi = Math.max(p.v, p.paceV), pad = Math.max((hi - lo) * 1.2, 2), a0 = Math.floor(lo - pad), a1 = Math.ceil(hi + pad), X = function (v) { return ((v - a0) / (a1 - a0) * 100).toFixed(1); };
        var ticks = [a0, Math.round((a0 + a1) / 2), a1];
        pair += '<div class="v3p-ps3" role="img" aria-label="' + esc('Average ' + fx(p.v, 1) + ' ' + word + ' a map against a line pace of ' + p.pace.text) + '"><span class="v3p-ps3__ax"></span>' + ticks.map(function (t) { return '<span class="v3p-ps3__tk sc-num" style="left:' + X(t) + '%">' + t + '</span>'; }).join('')
          + '<span class="v3p-ps3__d" style="left:' + X(lo) + '%;width:' + ((hi - lo) / (a1 - a0) * 100).toFixed(1) + '%"></span><span class="v3p-ps3__m is-avg" style="left:' + X(p.v) + '%"><b class="sc-num">' + esc(fx(p.v, 1)) + '</b>average</span><span class="v3p-ps3__m is-pace" style="left:' + X(p.paceV) + '%">line pace ' + esc(p.pace.text) + '</span></div>';
      }
      pair += '<div class="v3p-q3"><div><small>Average on these maps</small><b class="sc-num">' + esc(fx(p.v, 1)) + ' a map</b><p>Pooled over ' + p.n + ' individual maps (exact ' + esc(p.value.text) + ').</p></div>'
        + (p.paceV != null ? '<div><small>Line pace</small><b class="sc-num">' + esc(p.pace.text) + ' a map</b><p>What a ' + esc(r.offer.line) + ' ' + esc(per) + ' line needs. The average is ' + esc(fx(Math.abs(p.dv), 1)) + ' ' + (p.dv > 0 ? 'above' : p.dv < 0 ? 'below' : 'at') + ' it.</p></div>' : '')
        + (num(proj) ? '<div><small>Grader projection, ' + esc(per) + '</small><b class="sc-num">' + esc(proj.toFixed(1)) + '</b><p>The model’s own number for this match. It is not built from the map averages shown here.</p></div>' : '') + '</div>'
        + '<dl class="v3p-kv3"><div><dt>Kills per round</dt><dd class="sc-num">' + fx(p.kpr, 2) + '</dd></div><div><dt>Headshot %</dt><dd class="sc-num">' + pctText(p.hs) + '</dd></div><div><dt>K/D</dt><dd class="sc-num">' + fx(p.kd, 2) + '</dd></div><div><dt>Rating</dt><dd class="sc-num">' + fx(p.rating, 2) + '</dd></div></dl></div>';
    }
    return '<section class="v3p-m3" aria-label="Maps">' + head + miss + '<div class="v3p-tiles3">' + tiles + '</div><p class="v3p-live3" aria-live="polite">' + esc(said) + '</p>'
      + '<button type="button" class="v3p-clear" data-v3p="clear"' + (sel.length ? '' : ' disabled') + '>Clear maps</button>' + pair
      + detailTable(pool) + outsideHtml(pool, inv) + '</section>';
  }
  function cur3doc() { var c = current(); return c ? c.doc : null; }
  /* the game tab shows the hub's own panels for that game; the folded ones open once per hub render (a member's later close stays) */
  var GFX = ['cs2-hltv', 'cs2-env', 'cs2-rank-band', 'cs2-mates', 'lol-model', 'sp-usage', 'sp-splits', 'sp-matchup'];
  function openFx(box) {
    [].forEach.call(box.querySelectorAll('#hub-card-body details.h-fx'), function (d) {
      if (d.__v3pFx || GFX.indexOf(d.getAttribute('data-fx')) < 0) return;
      d.__v3pFx = true; d.open = true;
    });
  }
  /* Historical samples for this offer only. No grade, stake or implied direction. */
  function rolePanel(r, doc) {
    var c = doc && doc.role_context;
    var text = function (s) { return typeof s === 'string' ? s.trim() : ''; };
    var count = function (n) { return Number.isSafeInteger(n) && n > 0; };
    if (!c || !r || !text(c.unit)) return '';
    var personal = num(c.player_avg) && count(c.games);
    var peers = num(c.peer_avg) && count(c.peers) && text(c.label);
    var trend = personal && num(c.recent_avg) && num(c.previous_avg) && count(c.recent_games) && count(c.previous_games);
    var note = text(c.role_change);
    if (!peers && !trend && !(personal && note)) return '';
    var title = c.kind === 'format' ? 'Format' : c.kind === 'usage' ? 'Usage' : 'Role';
    title += peers ? (personal ? ' comparison' : ' average') : ' history';
    var peak = peers && personal && c.player_avg >= 0 && c.peer_avg >= 0 ? Math.max(c.player_avg, c.peer_avg) : 0;
    var average = function (v) { return v.toFixed(2).replace(/(\.\d)0$/, '$1'); };
    var column = function (name, n, value) {
      var bar = peak > 0 ? '<i aria-hidden="true"><i style="width:' + (value / peak * 100).toFixed(1) + '%"></i></i>' : '';
      return '<div><span>' + esc(name) + '</span><b>' + average(value) + '</b><small>' + esc(n) + '</small>' + bar + '</div>';
    };
    var html = '<section class="v3p-role" aria-label="' + title + '"><div class="v3p-role__head"><strong>' + title +
      '</strong><span>Avg ' + esc(c.unit) + '</span></div><div class="v3p-role__pair">';
    var unit = /^(cs2|lol|dota|val|valorant|cod)$/.test(r.sport) ? 'series' : unitOf(r, c.games);
    var name = text((r.player || {}).name);
    if (personal) html += column(name || 'Player', c.games + ' ' + unit, c.player_avg);
    if (peers) html += column(c.label, c.peers + (c.peers === 1 ? ' player' : ' players'), c.peer_avg);
    html += '</div>';
    if (trend) html += '<div class="v3p-role__trend"><span>Last ' + c.recent_games +
      ' <b>' + average(c.recent_avg) + '</b></span><span>Previous ' + c.previous_games +
      ' <b>' + average(c.previous_avg) + '</b></span></div>';
    if (note) html += '<p>' + esc(note) + '</p>';
    var group = peers ? 'All tracked players in this group' : '';
    var basis = [group, text(c.basis)].filter(Boolean).join(' · ');
    if (basis) html += '<small>' + esc(basis) + '</small>';
    return html + '</section>';
  }
  function matchupPanel(doc) {
    if (!doc) return '';
    var maps = doc.map_mix || [], hh = doc.h2h, html = '';
    var r = doc.record || {}, form = r.point_estimate;
    /* the head's projection is this same recent-form estimate after its correction: two numbers for one thing are not printed */
    var said = form && !/^(first_goal_scorer|first_td_scorer)$/.test((r.market || {}).stat || '') && (r.scout || {}).ap === 'form' && num(r.scout.projection) && !form.previous_clubs_only && !(r.sport === 'cfb' && form.model === 'cfb-usage-form-1');
    if (form && num(form.projection) && !said && !(r.scout || {}).chance_withheld) {
      var qbWork = r.sport === 'cfb' && form.model === 'cfb-usage-form-1';
      var combinedYards = (r.market || {}).stat === 'pass_rush_yds';
      var firstScorer = /^(first_goal_scorer|first_td_scorer)$/.test((r.market || {}).stat || '');
      html += '<div class="sc-match-head"><strong>' + (qbWork ? (combinedYards ? 'Combined QB workload projection' : 'QB workload projection') : form.previous_clubs_only ? 'Prior team form' : 'Recent form projection') + '</strong><b>' + esc(form.projection.toFixed(2)) +
        '</b></div><small>' + (qbWork ?
        (combinedYards ? 'Estimated directly from ' + esc(form.n) + ' full games with passing and rushing stats. ' :
          'Based on ' + esc(form.n) + ' full games with passing stats. ') + 'Uses pass volume, completions and recent workload.' :
        form.previous_clubs_only ? 'All ' + esc(form.n) + ' results for this period came before the team change. The new role may differ.' :
        'Based on ' + esc(form.n) + ' results for this stat and period. Recent ' + unitOf(r, 2) + ' carry more weight.') + ((r.scout || {}).ga ? '' : ' No grade or stake.') + '</small>';
      if (firstScorer) {
        var recent = ((doc.history || {}).series || []).slice(0, form.n);
        if (form.n > 0 && recent.length === form.n && recent.every(function (g) { return g.value === 0 || g.value === 1; })) {
          var first = recent.filter(function (g) {return g.value === 1;}).length;
          html += '<p>Scored first in <b>' + first + ' of ' + recent.length +
            '</b> games. The projection weights recent games more heavily. A first score counts as 1, all other results as 0.</p>';
        }
      }
    }
    if (maps.length) {
      html += '<div class="sc-match-head"><strong>Map outlook</strong><span>If played</span></div>';
      maps.forEach(function (m) {
        var choices = m.choices || [];
        if (!choices.length) return;
        if (m.confirmed) {
          html += '<div class="sc-map-slot"><strong>Map ' + esc(m.position) + ' &middot; ' + esc(choices[0].name) +
            '</strong><small>' + esc(choices[0].mode) + ' &middot; Veto</small></div>';
          return;
        }
        html += '<div class="sc-map-slot"><strong>Map ' + esc(m.position) + ' &middot; ' + esc(choices[0].mode) +
          '</strong><small>' + esc(m.samples.join(' / ')) + ' team samples</small></div>';
        html += choices.slice(0,3).map(function (c) {
          var pct = Math.max(0, Math.min(100, 100*c.weight));
          return '<div class="sc-map-choice"><span>' + esc(c.name) + '</span><meter min="0" max="100" value="' +
            pct + '" aria-label="' + esc(c.name) + ' historical share"></meter><b>' + pct.toFixed(1) + '%</b></div>';
        }).join('');
      });
      if (maps.some(function (m) {return !m.confirmed;})) html += '<small>Top maps by historical share at each position, weighted equally across available teams. Vetoes can change the order.</small>';
      if (doc.map_estimate != null) html += '<p>Map-weighted average <b>' + esc(doc.map_estimate) + '</b></p>';
    }
    if (hh && hh.n) {
      html += '<div class="sc-match-head"><strong>vs ' + esc(hh.opponent) + '</strong><span>' + esc(hh.n) +
        (hh.n === 1 ? ' meeting' : ' meetings') + '</span></div><p>' + esc(hh.over) + ' over &middot; ' +
        esc(hh.under) + ' under' + (hh.push ? ' &middot; ' + esc(hh.push) + ' push' : '') + ' &middot; Avg <b>' + esc(hh.avg) + '</b></p>';
      var prior = r.sport === 'cs2' && V.splits && typeof V.splits.priorTeams === 'function' && V.splits.priorTeams(hh);
      if (prior) html += '<small>' + esc(prior) + '</small>';
      if (doc.matchup_estimate != null) html += '<p>Opponent-adjusted comparison <b>' + esc(doc.matchup_estimate) +
        '</b></p><small>Each past meeting counts once. The ' + (form ? 'form projection' : 'original projection') + ' counts ten times. This comparison does not change the grade.</small>';
    }
    return html ? '<section class="sc-meetings">' + html + '</section>' : '';
  }
  function paint3(box, r, doc, st, id, head) {
    drop(box, 'v3p-res2');
    var lead = put(box, 'v3p-lead', matchHtml(r, doc) + metaHtml(r, doc), head);
    var dec = box.querySelector(':scope > #hub-decision'), hubTabs = box.querySelector(':scope > .h-card-tabs');
    if (!T3[id] && last.id && T3[last.id] && last.id !== id && head.__v3Card && (head.__v3Card.offers || []).some(function (o) { return keyOf(o) === last.id; })) {
      T3[id] = T3[last.id];
    }
    var moved = SWITCH && last.id && last.id !== id && head.__v3Card && last.card === head.__v3Card.card;
    if (moved) {
      var from = last.id, bar = CHSEL[from], g0 = bar >= 0 && series(last.doc)[bar], g1 = bar >= 0 && series(doc)[bar];
      if (T3[from]) T3[id] = T3[from];
      if (CHN[from]) CHN[id] = CHN[from]; else delete CHN[id];
      if (CHOSEN[from]) { CHOSEN[id] = true; SEL[id] = (SEL[from] || []).slice(); }
      delete SAID[id];
      if (g0 && g1 && g0.date === g1.date) CHSEL[id] = bar; else delete CHSEL[id];
    }
    var cur = T3[id] || 'results', g = gameOf(r, doc);
    var study = null, panels = {}, quick = '', side = sideOf(r, st);
    if (head.__v3Card) last.card = head.__v3Card.card;
    var focusedTab = box.contains(document.activeElement) && document.activeElement.getAttribute('data-v3p-tab');
    var waits = false;                       /* this paint waits for research that is already in hand */
    /* Only enhance the accepted header doc. Prefetches and a previous offer must never
       supply a player's comparisons. A failed extension cannot remove the base card. */
    if (!r.cs2_research_only && head.__v3Card && doc && doc === head.__v3Card.doc && keyOf(r) === id) {
      if (V.splits) {
        try {
          study = V.splits.prepare({box: box, head: head, card: head.__v3Card.card, r: r, doc: doc, id: id, side: side, line: lineNum(r.offer.line),
            source: series(doc), stat: stat3(r), period: per3(r), unit: unitOf(r, 2), fetch: cardsOn() ? cardFetch : nativeFetch,
            teamOdds: TO[r.sport], priceText: toText, selectedIndex: CHSEL[id],
            redraw: function (reset, showAll, selected) {
              if (reset) delete CHSEL[id];
              if (selected >= 0) CHSEL[id] = selected;
              if (showAll) CHN[id] = 'all';
              if (box.__late) { box.__late.more = true; return; }      /* right after the rest of the card is in, not together with it */
              schedule();
            }});
          /* cards-1222: the research is already here (read ahead of the tap): it is in hand before this turn ends, so the card is built
             once with it, not once without and once with. Once per card head; a late answer never holds the card (60 ms). */
          /* the card refused this research, or could not have it: its Retry reads a new one, never the held one again */
          if (study && study.researchState === 'error') { var refused = researchUrl(r); if (refused) delete HELD[refused]; }
          var early = cardsOn() && !box.querySelector(':scope > .v3p-tabs3') && study && study.researchState === 'loading' && !(performance.now() - head.__v3pHeld > 55) && researchUrl(r), ready = early && heldAt(early);
          if (ready && ready.ans) { if (!head.__v3pHeld) { head.__v3pHeld = performance.now(); setTimeout(function () { if (head.isConnected && !box.querySelector(':scope > .v3p-tabs3')) schedule(); }, 60); } waits = true; }
          else panels = V.splits.panels(study);
        } catch (e) { study = null; }
      }
      if (waits) return null;
      if (study && V.playerStudy) {
        try {
          var tools = V.playerStudy(study, cur);
          if (tools) { Object.assign(panels, tools.panels); quick = tools.brief; }
        } catch (e) { /* optional research never blocks the selected offer */ }
      }
      if (V.playerExtras) {
        try {
          var extra = V.playerExtras({r: r, doc: doc, id: id, side: side, head: head,
            sample: study ? {rows: study.rows, comparable: study.comparable, shown: function () { return study.shown || []; }} : null,
            research: study && study.context, researchState: study ? study.researchState : 'empty'}) || {};
          var facts3 = matchRows3(r, doc, study, side);
          panels.matchupLead = !!facts3;
          panels.matchup = matchPanel(r, facts3, extra.matchup);
          panels.history = extra.history;
          /* the match price stands once: in Matchup when that tab has it, else with the lineups */
          if (panels.lineupsBare != null && /<h3>Match price</.test(extra.matchup || '')) { panels.lineups = panels.lineupsBare; panels.lineupsLabel = panels.lineupsBareLabel; }
          panels.markets = extra.markets;
          if (cur === 'role' && panels.role && panels.matchup && V.matchFocus && V.matchFocus.hasRole && V.matchFocus.hasRole(doc)) {
            panels.role = '<button type="button" class="v3p-rolejump3" data-v3p-role>View role &amp; results in Matchup'
              + '<svg aria-hidden="true" viewBox="0 0 18 18" width="18" height="18"><path d="M3 9h12m-5-5 5 5-5 5" fill="none" stroke="currentColor" stroke-width="1.7" stroke-linecap="round" stroke-linejoin="round"/></svg></button>' + panels.role;
          }
        } catch (e) { /* the core research tabs remain accessible */ }
      }
    } else if (V.splits) V.splits.release();
    /* the deeper research of the new prop is still on its way: its tabs stay in the row and the open one keeps its height, empty */
    if (SWITCH && study && head.__v3Card && last.tabs && last.card === head.__v3Card.card) {
      if (study.researchState === 'loading') EXTRA_TABS.forEach(function (t) {
        if (panels[t[0]] || !last.tabs[t[0]]) return;
        var was = t[0] === cur && box.querySelector(':scope > .v3p-extra');
        panels[t[0]] = '<div class="v3p-hold3" aria-busy="true" style="height:' + (was ? Math.round(was.offsetHeight) : t[0] === cur ? box.clientHeight : 0) + 'px"></div>'; panels[t[0] + 'Label'] = last.tabs[t[0]];
      });
    }
    if (isExtraTab(cur) && !panels[cur]) cur = 'results';
    if (cur === 'maps' && r.sport !== 'cs2') cur = 'results';
    if (cur === 'duo' && (r.sport !== 'cs2' || !V.duos)) cur = 'results';
    if (cur === 'game' && !g) cur = 'results';
    /* the hub moved to one of its own tabs (a deep link, a keyboard shortcut): follow it. The game tab sits on one of the hub's tabs
       (g.hub) and keeps its place while the hub is on that one. */
    var ht = box.dataset.tab || 'overview';
    if (cur === 'game') { if (g.hub !== ht) cur = ht === 'overview' ? 'results' : ht; }
    else if (ht !== 'overview') cur = ht;
    else if (cur !== 'results' && cur !== 'maps' && cur !== 'evidence' && cur !== 'duo' && !isExtraTab(cur)) cur = 'results';
    if (r.cs2_research_only) cur = 'results';
    T3[id] = cur; box.dataset.v3tab = cur; box.dataset.v3sport = r.sport || '';
    box.dataset.v3side = sideOf(r, st) || '';        /* chart colours: green = went the side on screen, red = missed it (owner 2026-12-04) */
    /* read before the first change below (smooth-1231): in between, it laid the half-built card out */
    var on = cardsOn(), fresh = on && !box.querySelector(':scope > .v3p-top2 .v3s-scroll');       /* a new card: no chart, table or focus of an earlier paint to keep */
    var snapshot = study && (fresh ? {chartLeft: null, focus: null} : V.splits.capture(study));
    var strip0 = box.querySelector(':scope > .v3p-tabs3 > .v3p-tabs3__in'), left0 = strip0 ? strip0.scrollLeft : 0;
    var priorTab = strip0 && strip0.querySelector('[aria-selected="true"]');
    var priorVersion = strip0 && strip0.__tabsVersion;
    var aboveTabs = dec || lead;
    /* bl-1222 (book-lines.js): every book's line, right under the selected line */
    var books = !r.cs2_research_only && V.bookLines && head.__v3Card ? V.bookLines(r, head.__v3Card, side, toText, schedule) : '';
    var lines0 = box.querySelector(':scope > .v3p-lines'), tall = moved && lines0 ? lines0.offsetHeight : 0;
    var polish = window.scoutPolish0101 !== false;
    var linesWasBusy = polish && !moved && lines0 && !!lines0.querySelector('[aria-busy="true"]');
    var linesOldH = linesWasBusy ? lines0.offsetHeight : 0;
    var linesAbove = linesWasBusy && box.scrollTop > 0 && lines0.getBoundingClientRect().bottom <= box.getBoundingClientRect().top + 20;
    if (books) aboveTabs = put(box, 'v3p-lines', books, aboveTabs); else drop(box, 'v3p-lines');
    /* the new prop's books are being read: their place keeps its height until they are in */
    if (SWITCH && books && /^<section[^>]* aria-busy="true"/.test(books)) { if (tall) aboveTabs.style.minHeight = tall + 'px'; }
    else if (books && aboveTabs.style.minHeight) aboveTabs.style.minHeight = '';
    if (linesAbove && books && !/^<section[^>]* aria-busy="true"/.test(books)) {
      var linesDelta = aboveTabs.offsetHeight - linesOldH;
      if (Math.abs(linesDelta) > 0.5) box.scrollTop += linesDelta;
    }
    if (panels.markets) aboveTabs = put(box, 'v3p-market-links', panels.markets, aboveTabs);
    else drop(box, 'v3p-market-links');
    aboveTabs = moreLines(box, head.__v3Card, r, doc, id, aboveTabs);
    aboveTabs = cfbPricePanel(box, head.__v3Card, doc, id, aboveTabs);
    var tabs = put(box, 'v3p-tabs3', tabs3Html(box, r, cur, g, panels), aboveTabs);
    last.chart = function (selection) { return chart2Html(r, doc, st, id, study, selection); };
    if (!study || study.researchState !== 'loading') { last.tabs = {}; EXTRA_TABS.forEach(function (t) { if (panels[t[0]]) last.tabs[t[0]] = panels[t[0] + 'Label'] || t[1]; }); }
    tabPicker3(tabs);
    var changedTabs = strip0 !== tabs.firstElementChild || priorVersion !== strip0.__tabsVersion;
    if (cardsOn() && changedTabs) {
      /* cards-1222: the tab row is measured once, on the next frame before it is drawn, not in the middle of building the card */
      requestAnimationFrame(function () { if (!tabs.isConnected || !tabs.firstElementChild) return; 
        var now = tabs.firstElementChild;            /* its picker is fitted with the name (refit) */
        if (left0 || now.firstElementChild.getAttribute('aria-selected') !== 'true') tabSeen3(tabs, null, left0);
      });
    } else if (changedTabs || (priorTab && priorTab.dataset.v3pTab !== cur)) tabSeen3(tabs, null, left0);
    else tabSeen3(tabs, strip0, left0);
    if (focusedTab && changedTabs) {
      var found = tabs.querySelector('[data-v3p-tab="' + focusedTab + '"]') || tabs.querySelector('[aria-selected="true"]');
      if (found && found !== document.activeElement) found.focus({preventScroll: true});
    }
    var afterTabs = ladderPanel(box, r, doc, id, side, cur, tabs);
    if (cur === 'duo') {
      afterTabs = put(box, 'v3p-duo', '', tabs);
      var duoUrl = hmUrl(r, doc), one = SWITCH && head.__v3Card && head.__v3Card.card;
      if (one) { if (last.duo && last.duo[0] === one) duoUrl = last.duo[1]; else last.duo = [one, duoUrl]; }   /* the match's one comparison, whatever prop is open */
      V.duos.mount(afterTabs, r, duoUrl, nativeFetch);
    } else drop(box, 'v3p-duo');
    if (isExtraTab(cur) && panels[cur]) {
      afterTabs = put(box, 'v3p-extra', panels[cur], afterTabs);
      afterTabs.dataset.panel = cur;
      afterTabs.setAttribute('role', 'tabpanel');
      afterTabs.setAttribute('aria-label', tabs.querySelector('[data-v3p-tab="' + cur + '"]').textContent);
    } else drop(box, 'v3p-extra');
    var anchor = sliding === id && box.querySelector(':scope > .v3p-top2 .v3p-c2__plot') ? box.querySelector(':scope > .v3p-top2') : put(box, 'v3p-top2', quick + chart2Html(r, doc, st, id, study) + rolePanel(r, doc) + ev3Html(r, doc, st, id, true) + matchupPanel(doc), afterTabs);
    if (study && !on) V.splits.restore(study, snapshot);
    var gh = prof3Html(r, doc) + opp3Html(r, doc);
    if (gh) { anchor = put(box, 'v3p-game3', gh, anchor); anchor.classList.toggle('is-inline', !g); } else drop(box, 'v3p-game3');
    if (cur === 'game') openFx(box);
    var ph = r.cs2_research_only ? '' : poolHtml(r, doc, id);
    if (ph) anchor = put(box, 'v3p-pool2', ph, anchor); else drop(box, 'v3p-pool2');
    var ev = r.cs2_research_only ? '' : ev3Html(r, doc, st, id, false);
    if (ev) anchor = put(box, 'v3p-evfull3', ev, anchor); else drop(box, 'v3p-evfull3');
    var grid = doc && !r.cs2_research_only ? (r.sport === 'cs2' ? cs2Grid(r, doc) : genericGrid(r, doc, study)) : '';
    anchor = put(box, 'v3p-res3', grid + summaryHtml(r, doc), anchor);
    if (r.sport === 'cs2' && !r.cs2_research_only) {
      var mh = maps3Html(r, doc, id, study);
      if (mh) {
        anchor = put(box, 'v3p-maps', mh, anchor);
        mountArts(anchor);
        // Only promote the first visible row, never photos on hidden tabs.
        if (cur === 'maps') anchor.querySelectorAll('.v3p-t3:nth-child(-n+2) .v3p-t3__scene img[loading="lazy"]')
          .forEach(function (img) { img.loading = 'eager'; });
      } else drop(box, 'v3p-maps');
      var th = mh ? tmhHtml(r, doc, id) : '';
      if (th) put(box, 'v3p-tmh', th, anchor); else drop(box, 'v3p-tmh');
    } else { drop(box, 'v3p-maps'); drop(box, 'v3p-tmh'); }
    /* cards-1222: the chart is measured after every block is in (paint), so the page is laid out once for it, not once more for the rest.
       A new card's chart is measured last on the next frame, before it is drawn, with the name and the tab row. */
    return function () {
      if (!study || !on) return;
      if (!fresh) V.splits.restore(study, snapshot);
      else {
        if (!chartQ) chartQ = [];
        requestAnimationFrame(function () {
          var q = chartQ || []; chartQ = null;
          if (box.isConnected && head.isConnected && box.dataset.id === id) try { V.splits.restore(study, snapshot); } catch (e) { /* the chart keeps its own width */ }
          q.forEach(function (fn) { fn(); });
          if (observer) observer.takeRecords();
        });
      }
    };
  }
  function paint2(box, r, doc, st, id, head) {
    drop(box, 'v3p-tmh');
    var lead = put(box, 'v3p-lead', matchHtml(r, doc) + metaHtml(r, doc), head);
    var dec = box.querySelector(':scope > #hub-decision'), tabs = box.querySelector(':scope > .h-card-tabs');
    put(box, 'v3p-top2', chart2Html(r, doc, st, id) + rolePanel(r, doc) + key2Html(r, doc, st, id) + matchupPanel(doc), dec || lead);
    var ph = poolHtml(r, doc, id);
    if (ph) put(box, 'v3p-pool2', ph, box.querySelector(':scope > .v3p-top2')); else drop(box, 'v3p-pool2');
    var anchor = tabs || box.lastElementChild;
    var grid = doc ? (r.sport === 'cs2' ? cs2Grid(r, doc) : genericGrid(r, doc)) : '';
    anchor = put(box, 'v3p-res2', grid + summaryHtml(r, doc), anchor);
    if (r.sport === 'cs2') {
      var mh = mapsHtml(r, doc, id);
      if (mh) { anchor = put(box, 'v3p-maps', mh, anchor); mountArts(anchor); } else drop(box, 'v3p-maps');
      var th = mh ? tmhHtml(r, doc, id) : '';
      if (th) put(box, 'v3p-tmh', th, anchor); else drop(box, 'v3p-tmh');
    } else { drop(box, 'v3p-maps'); drop(box, 'v3p-tmh'); }
  }
  var STEP_MS = 150, tapAt = 0;        /* when the member last tapped (cards-1222) */
  if (CARDS_ON) window.addEventListener('click', function () { tapAt = performance.now(); }, true);
  /* where the member is, taken before the hub writes a new prop into the card. What he looks at stays under his eye: the row of props he
     tapped, the tabs once he tapped one, else the first of the two rows on screen, else the tabs; above those the scroll itself */
  var held = null, tapped = null;
  function spot(box, q) {
    if (q === 'tabs') return tabsTop(box);
    var e = box.querySelector(':scope > ' + q);
    return e && e.getClientRects().length ? e.getBoundingClientRect().top - box.getBoundingClientRect().top + box.scrollTop : Infinity;
  }
  // An expired first-period history loses its official player/event link.
  // Preserve the reading position only for the identical, still-open price.
  function periodQuote(r, id) {
    var o = r.offer, m = r.market;
    return r.sport === 'nhl' && r.price_ladder_only && o.platform === 'prizepicks' &&
      m.period === 'first_period' && o.revision && JSON.stringify([id, o.offer_id, o.revision, m.stat, m.line_type, o.line, o.seen_at]);
  }
  function periodCuts(strip) {
    // Compare the exact ordered line labels, excluding the result counts which just expired.
    return [].map.call(strip.children, function (row) { return row.firstElementChild.textContent; }).join('|');
  }
  function holdPeriod(box, bounds, cover) {
    var pane = box.querySelector(':scope > .v3p-ladder');
    if (!pane || !pane.__periodQuote || !(pane.__periodEnd > 0)) return;
    var details = pane.firstElementChild, label = details.querySelector('summary'), rect = label.getBoundingClientRect();
    var strip = details.open && details.querySelector('.v3p-ladder__rows');
    if (rect.top >= bounds.bottom || (rect.bottom <= cover && !(strip && strip.getBoundingClientRect().bottom > cover))) return;
    var active = document.activeElement;
    return {quote: pane.__periodQuote, end: pane.__periodEnd, y: rect.top - bounds.top, open: details.open,
      inner: strip && strip.scrollTop > 0 && {top: strip.scrollTop, cuts: periodCuts(strip)},
      focus: active === label ? 'summary' : pane.contains(active) && active.dataset.ladderSide};
  }
  function settlePeriod(box) {
    var pin = box.__periodPin;
    if (!pin) return false;
    box.__periodPin = null;
    var pane = box.querySelector(':scope > .v3p-ladder');
    if (!pane || pane.__periodQuote !== pin.quote || pane.__periodEnd > 0 || ladderTime() < pin.end ||
        pin.view !== box.dataset.v3tab || performance.now() - pin.at > 1500) return false;
    var details = pane.firstElementChild, label = details.querySelector('summary');
    details.open = pin.open;
    var button = pin.focus === 'summary' ? label : pin.focus && details.querySelector('[data-ladder-side="' + pin.focus + '"]');
    if (button && !button.disabled && (document.activeElement === document.body || box.contains(document.activeElement))) {
      button.focus({preventScroll: true});
    }
    if (pin.inner) {
      var strip = details.querySelector('.v3p-ladder__rows');
      if (strip && periodCuts(strip) === pin.inner.cuts) strip.scrollTop = pin.inner.top;
    }
    var top = box.scrollTop + label.getBoundingClientRect().top - box.getBoundingClientRect().top - pin.y;
    var missing = Math.ceil(top + box.clientHeight - box.scrollHeight), tail = box.querySelector(':scope > .v3p-top2');
    if (missing > 0 && tail) {
      // Let a tall screen keep its position after the chart contracts.
      var before = tail.style.minHeight;
      tail.style.minHeight = (tail.offsetHeight + missing) + 'px';
      box.__periodTail = function () {
        if (!tail.isConnected || !pane.isConnected || pane.__periodQuote !== pin.quote || pane.__periodEnd > 0 ||
            box.scrollTop + box.clientHeight <= box.scrollHeight - missing) {
          tail.style.minHeight = before;
          box.__periodTail = null;
        }
      };
    }
    box.scrollTop = top;
    return true;
  }
  function hold(box) {
    if (!SWITCH || !L3 || !box.querySelector(':scope > .v3p-tabs3')) return null;
    var h = {top: box.scrollTop, view: box.dataset.v3tab, wait: box.hasAttribute('data-v3wait'), at: null, y: 0}, b = box.getBoundingClientRect(), head = box.querySelector(':scope > .h-card-head');
    var cover = head && getComputedStyle(head).position === 'sticky' ? head.getBoundingClientRect().bottom : b.top, rows = ['.h-player-markets', '.v3p-market-links'];
    /* at the very top nothing above is out of sight: what grows there pushes the rest down and the card stays, unless he just tapped a row */
    var tap = tapped && Date.now() - tapped.t < 20000 && tapped.q;
    // The explanation above the side buttons can grow or shrink by a row.
    // Pin the actual control instead of a tab or market further down.
    if (tap === '#hub-decision > .h-side-toggle' && tapped.id === box.dataset.id) {
      var side = box.querySelector(':scope > ' + tap), pos = side && side.getBoundingClientRect();
      if (pos && pos.bottom > cover && pos.top < b.bottom) {
        h.at = tap; h.y = spot(box,tap); return h;
      }
    }
    if (last.doc && last.doc.record && last.doc.record.sport === 'nhl') {
      var pin = holdPeriod(box, b, cover);
      if (pin) { pin.view = h.view; pin.at = performance.now(); box.__periodPin = pin; }
    }
    // A shorter loading view can bring the tabs into sight below the picker.
    // Keep the current scroll until the user picks a tab or scrolls past the picker.
    if (tap === 'line') {
      var picker = box.querySelector('#hub-card-line'), rect = picker && picker.value === tapped.id && picker.getBoundingClientRect();
      if (rect && rect.bottom > cover && rect.top < b.bottom) return h;
    }
    if (h.top <= 1 && (!tap || tap === 'tabs')) return h;
    if (tap === rows[1]) rows.reverse();
    if (tap !== 'tabs') rows.some(function (q) {
      var e = box.querySelector(':scope > ' + q), r = e && e.getClientRects().length && e.getBoundingClientRect();
      if (!r || r.bottom < cover + 8 || r.top > b.bottom - 8) return false;
      h.at = q; h.y = spot(box, q); return true;
    });
    if (!h.at && h.top > 1) { var y = tabsTop(box); if (y < h.top + box.clientHeight) { h.at = 'tabs'; h.y = y; } }
    return h;
  }
  function settle(box, h) {
    if (!h || (h.view !== box.dataset.v3tab && !h.wait)) return false;      /* a tab chosen during the read (pickTab3) opens with the results */
    var now = h.at ? spot(box, h.at) : Infinity, to = isFinite(now) ? h.top + now - h.y : h.top;
    if (Math.abs(box.scrollTop - to) > 0.5) box.scrollTop = to;
    return true;
  }
  /* the new prop's results are not in yet: its own line, chance, grade and stake are on screen (the board knows them), everything that
     comes from its document is out of sight at its old height (player3.css, data-v3wait), so no old figure stands under the new name */
  function paintWait(box, head, m) {
    var r = m.rec, st = strip(), h = held || hold(box);
    held = null;
    if (V.splits) V.splits.release();
    box.setAttribute('data-v3wait', '');
    drop(box, 'v3p-cfb-prices');
    drop(box, 'v3p-ladder');
    // While this card switches markets, leave a blank spacer in the rail's
    // original position. Strip every old quote and action before next paint.
    // moreLines() rebuilds only from the new verified document or drops it.
    clearTimeout(moreExpiry);
    var panel = box.querySelector(':scope > .v3p-more-lines');
    if (panel && panel.querySelector('details')) {
      var rail = panel.querySelector('details[open] .v3p-more-lines__rows');
      panel.__heldFold = rail ? {top:rail.scrollTop} : null;
      var space = document.createElement('div');
      space.setAttribute('aria-hidden','true');
      space.style.height = panel.getBoundingClientRect().height + 'px';
      panel.replaceChildren(space);
      panel.__html = null;
    }
    paintLine(box, r, null, st);
    box.querySelectorAll(':scope > .v3p-market-links [data-hub="player-market"]').forEach(function (b) { b.setAttribute('aria-pressed', String(b.dataset.id === box.dataset.id)); });
    if (V.bookLines && box.querySelector(':scope > .v3p-lines')) {
      var books = V.bookLines(r, m, sideOf(r, st), toText, schedule);
      if (books) put(box, 'v3p-lines', books, box.querySelector(':scope > #hub-decision')); else drop(box, 'v3p-lines');
    }
    put(box, 'v3p-dock sc-dock', dockHtml(r, null, st, box.dataset.id), null);
    var add = box.querySelector(':scope > .v3p-dock [data-v3p="add"]'); if (add) add.inert = true;
    pickTab3(box, T3[last.id]);
    settle(box, h);
  }
  /* a tab tapped while the new prop is read: it lights up now, and paint3 opens it with the results (they take the last prop's tab) */
  function pickTab3(box, tab) {
    var tabs = box.querySelector(':scope > .v3p-tabs3'), b = tabs && [].slice.call(tabs.querySelectorAll('[data-v3p-tab]'));
    if (!b || !b.some(function (x) { return x.dataset.v3pTab === tab && x.getAttribute('aria-selected') !== 'true'; })) return;
    b.forEach(function (x) {
      var selected = String(x.dataset.v3pTab === tab);
      if (x.getAttribute('aria-selected') !== selected) x.setAttribute('aria-selected', selected);
    });
    tabs.__html = null;                  /* the row on screen is no longer the one that was written: write it again with the results */
    var all = tabs.querySelector(':scope > .v3p-picker3 select'); if (all) all.value = tab;
  }
  /* the card's head: face, name, "Role, Team" */
  function paintHead(head, r, doc) {
    /* sports with no headshot get the approved initial avatar beside the hub's own name (added beside, nothing replaced) */
    if (!head.querySelector(':scope > .u-face, :scope > .v3p-avatar')) {
      var idn = head.querySelector(':scope > .h-card-id');
      if (idn) { var av = el('v3p-avatar', esc(String(r.player.name || '?').trim().charAt(0).toUpperCase()), 'span'); av.setAttribute('aria-hidden', 'true'); idn.before(av); }
    }
    /* under the name: "Role, Team" (as the approved mocks), plus the line move the hub's own head line carries. The hub's head line
       (team vs opponent, event, time, countdown) stays in the page for screen readers; on screen the match strip and the meta row
       below carry those once each (see .v3p-head in player.css). */
    var hid = head.querySelector(':scope > .h-card-id'), h3 = hid && hid.querySelector('h3');
    if (h3) {
      /* tennis feeds send role "Player" and the player's own name as his team: neither is said under his name */
      var nm = String(r.player.name || '').trim(), rl = String(window.scoutCardPosition?.(r) ?? r.player.role ?? '').trim(), tm = String(r.player.team || '').trim();
      var who = [/^player$/i.test(rl) ? '' : rl, tm === nm ? '' : tm].filter(Boolean).join(', ');
      var mv = r.offer.moved_from != null ? 'Line moved from ' + r.offer.moved_from : '';
      var wh = esc(who) + (who && mv ? ' · ' : '') + esc(mv), wn = hid.querySelector(':scope > .v3p-who');
      if (wh) {
        if (!wn) { wn = el('v3p-who', '', 'p'); h3.after(wn); }
        if (wn.__html !== wh) { wn.innerHTML = wh; wn.__html = wh; }
      } else if (wn) wn.remove();
      if (matchHtml(r, doc)) head.classList.add('v3p-head'); else head.classList.remove('v3p-head');
      refitSoon();          /* ct-1204c: fitted on the next frame (before it is drawn), after the card is built: one layout, not two */
    }
  }
  /* The card opens in its finished layout: head, game banner and selected line are drawn from the board's own row, which already has the
     side, line, chance, grade and stake. The detail fills in what is missing; nothing changes its look or its place. */
  function firstLook(box, head, id) {
    try { return drawFirst(box, head, id); } catch (e) { return false; /* the hub's own card stands until the detail is here */ }
  }
  function drawFirst(box, head, id) {
    var r = L3 && head.__v3Card && head.__v3Card.row;
    if (!r || !r.event || !r.player || !r.market || !r.offer || !r.scout || keyOf(r) !== id) return false;
    try { V.setSport(r.sport); } catch (e) { /* accent only */ }
    toLoad(r.sport);
    paintHead(head, r, null);
    put(box, 'v3p-lead', matchHtml(r, null) + metaHtml(r, null), head);
    var st = strip();
    box.dataset.v3sport = r.sport || ''; box.dataset.v3side = sideOf(r, st) || '';
    locateMarket(box);
    paintLine(box, r, null, st);
    return true;
  }
  function paint() {
    var cur = current();
    if (cur && cur.box.__appClosing) return;
    var hw = cur && cur.box.querySelector(':scope > .h-card-head'), mw = hw && hw.__v3Card;
    if (mw && mw.wait && L3 && !cur.doc && cur.box.querySelector(':scope > .v3p-tabs3')) { paintWait(cur.box, hw, mw); return; }
    var stay = cur && cur.doc && mw && last.card === mw.card ? held || hold(cur.box) : null;
    held = null;
    if (cur) cur.box.removeAttribute('data-v3wait');
    if (!cur) { if (V.splits) V.splits.release(); return; }
    var box = cur.box, doc = cur.doc, head = box.querySelector(':scope > .h-card-head');
    dockFlag(box);
    if (box.__late) box.__late();
    if (!head || !doc) {
      if (V.splits) V.splits.release();
      drop(box, 'v3p-more-lines'); drop(box, 'v3p-ladder'); drop(box, 'v3p-cfb-prices');
      drop(box, 'v3p-market-links'); drop(box, 'v3p-extra');
    }
    if (!head) { box.__periodPin = null; if (box.__periodTail) box.__periodTail(); last.card = last.tabs = last.duo = last.whole = null; return; }      /* closed: the next card starts fresh */
    // WebKit clamps scrollTop while the chart is briefly detached during a
    // same-card repaint. Read the actual position before any layout work.
    var keepTop = L3 && doc && box.__v3pPainted === box.firstElementChild ? box.scrollTop : null;
    var keepView = box.dataset.v3tab;
    if (L3 && doc) locateMarket(box);
    var id = box.dataset.id, r = doc ? doc.record : null;
    if (!r || r.sport !== 'cs2' || !L3) drop(box, 'v3p-duo');
    /* a record missing a part (no event / player / market block) still gets the v3 blocks, with dashes, never a thrown paint */
    if (r && !(r.event && r.player && r.market && r.offer)) r = Object.assign({}, r, {event: r.event || {}, player: r.player || {}, market: r.market || {}, offer: r.offer || {}});
    if (!r && LX && box.querySelector('#hub-card-body .h-detail-loading') && !box.querySelector('#hub-card-body .h-warning')) {
      /* loading: the chart's place is held by a skeleton of the same height, so nothing jumps when the results arrive */
      box.classList.add(L3 ? 'v3p-l3' : 'v3p-l2');
      if (L3) { box.dataset.v3tab = 'results'; drop(box, 'v3p-game3'); }   /* the skeleton sits where the Results view will be */
      put(box, 'v3p-top2', chart2Html(null, null, null, id), box.querySelector(':scope > #hub-decision') || head);
      if (!firstLook(box, head, id)) drop(box, 'v3p-lead');
      drop(box, 'v3p-res2'); drop(box, 'v3p-maps'); drop(box, 'v3p-tmh'); drop(box, 'v3p-game3'); drop(box, 'v3p-dock'); return;
    }
    if (!r && L3) { box.classList.add('v3p-l3'); box.dataset.v3tab = 'error'; drop(box, 'v3p-tabs3'); drop(box, 'v3p-evfull3'); drop(box, 'v3p-res3'); drop(box, 'v3p-pool2'); }   /* no doc (research unavailable): the hub's own warning and Retry show */
    if (!r) { if (!firstLook(box, head, id)) drop(box, 'v3p-lead'); drop(box, 'v3p-top2'); drop(box, 'v3p-res2'); drop(box, 'v3p-maps'); drop(box, 'v3p-tmh'); drop(box, 'v3p-game3'); drop(box, 'v3p-dock'); return; }
    /* An already prepared card opens without a network read or a loading frame. */
    if ((last.id !== id || !TO[r.sport] || TO[r.sport].waiting) && toOpen() === r.sport) toLoad(r.sport);
    try { V.setSport(r.sport); } catch (e) { /* accent only */ }
    paintHead(head, r, doc);
    var st = strip();
    box.classList.toggle('v3p-l2', L2); box.classList.toggle('v3p-l3', L3);
    if (L3) box.dataset.v3sport = r.sport || '';            /* before the first step below: the crests' place is kept by the sport's own style */
    /* cards-1222: a phone that has already spent STEP_MS on this tap shows the player, the line and the pick now, with the chart's place
       held as while loading, and builds the rest right after. A quicker one goes straight to the finished card. Measured on an NBA card,
       all answers in hand: 4x-slowed Chromium, first picture 5.0 s in one go, 2.4 s in two, finished at 5.0 / 5.1 s; WebKit at full
       speed, finished at 659 ms in one go and 793 ms in two - so a quick phone does not take the extra step. */
    if (L3 && cardsOn() && !head.__v3pStep && !box.querySelector(':scope > .v3p-tabs3')) {
      head.__v3pStep = 1;
      if (tapAt && performance.now() - tapAt > STEP_MS && performance.now() - tapAt < 8000) {
        head.__v3pStep = 2; box.dataset.v3tab = 'results';
        var lead1 = put(box, 'v3p-lead', matchHtml(r, doc) + metaHtml(r, doc), head);
        put(box, 'v3p-top2', chart2Html(null, null, null, id), box.querySelector(':scope > #hub-decision') || lead1);
        requestAnimationFrame(function () { setTimeout(function () { if (head.__v3pStep === 2) { head.__v3pStep = 3; schedule(); } }, 0); });
      }
      tapAt = 0;
    }
    if (head.__v3pStep === 2) {
      /* smooth-1231: the pick is drawn whole in the first of the two steps. It stood half done until the second, and all under it jumped
         when the rest came. This also keeps the source note in step with the live stake when a deadline falls between the two. */
      try { paintLine(box, r, doc, st); } catch (e) { /* the hub's own strip stays as it is */ }
      return;
    }
    /* smooth-1231: a phone's new card, or its next prop, is built whole, but what stands far below the screen (the chart and all under
       it) is laid out one frame after the player, the line and the pick are drawn: in one go the two were the longest stop of the tap */
    var late = L3 && cardsOn() && PHONE3 && PHONE3.matches && box.__v3pWhy !== id && !revealShortcut && (box.dataset.tab || 'overview') === 'overview' &&
      (box.querySelector(':scope > .v3p-tabs3') ? !!mw && last.card === mw.card && last.id !== id && box.__below > 150 && !(document.activeElement && document.activeElement.closest(LATER))
        : LOW.matches && !last.whole && !stay && keepTop === null);      /* only a card opened from the board: the open card drawn anew (a price ran out) keeps its length, or the member would lose the place */
    var chart3 = null;
    if (L3) { chart3 = paint3(box, r, doc, st, id, head); if (!chart3) return; }     /* null: painted in full once its research is read (this same turn) */
    else if (L2) paint2(box, r, doc, st, id, head);
    else {
      var lead = put(box, 'v3p-lead', leadHtml(r, doc, st) + rolePanel(r, doc), head);
      var anchor = lead;
      if (r.sport === 'cs2') {
        var mh = mapsHtml(r, doc, id);
        if (mh) { anchor = put(box, 'v3p-maps', mh, lead); mountArts(anchor); } else drop(box, 'v3p-maps');
        var th = mh ? tmhHtml(r, doc, id) : '';
        if (th) anchor = put(box, 'v3p-tmh', th, anchor); else drop(box, 'v3p-tmh');
      } else { drop(box, 'v3p-maps'); drop(box, 'v3p-tmh'); }
    }
    try { paintLine(box, r, doc, st); } catch (e) { /* the hub's own strip stays as it is */ }
    if (r.sport === 'cs2') { try { hideBo3(box); } catch (e) { /* the hub's panels stay as they are */ } }
    if (r.sport === 'cs2') { try { h2hCore(box, r, doc); } catch (e) { /* the hub's own H2H section stays as it is */ } }
    try { likelyMaps(box, r, doc); } catch (e) { /* the hub's own line stays */ }
    try { linesTab(box, r); } catch (e) { /* the hub's own table stays */ }
    put(box, 'v3p-dock sc-dock', dockHtml(r, doc, st, id), null);
    var dockAdd = box.querySelector(':scope > .v3p-dock [data-v3p="add"]'), hubAdd = box.querySelector('#hub-decision [data-hub="detail-add"]');
    if (dockAdd && hubAdd) dockAdd.inert = !!hubAdd.inert;
    /* nothing to add here (a view-only line, or the reason is already printed in the card): a phone shows no bar at all */
    box.querySelector(':scope > .v3p-dock').classList.toggle('is-view', LX && (!dockAdd || (dockAdd.disabled && !!box.querySelector(':scope > .v3p-dock .v3p-dock-why'))));
    dockFlag(box);
    watchAdd(box);
    if (late) laterPart(box, chart3); else if (chart3) chart3();
    if (box.__periodTail) box.__periodTail();
    /* the hub repainted the whole card: keep the member where they were (a tab change keeps the tabs in view) */
    var tab = box.dataset.tab;
    if (settlePeriod(box) || (stay && settle(box, stay))) {
      last.top = box.scrollTop;
    } else if (keepTop !== null && keepView === box.dataset.v3tab && Math.abs(box.scrollTop - keepTop) > 0.5) {
      box.scrollTop = keepTop;
    } else if (last.id === id && box.__v3pPainted !== box.firstElementChild) {
      var want = last.tab === tab ? last.top : Math.min(last.top, tabsTop(box));
      if (Math.abs(box.scrollTop - want) > 2) box.scrollTop = want;
    }
    box.__v3pPainted = box.firstElementChild;
    last.id = id; last.tab = tab; last.doc = doc; last.whole = true;
    if (head.__v3Card && head.__v3Card.restoreLine) head.__v3Card.restoreLine();
    if (L3) letters(box, id);
    if (L3 && !late && part('slide')) setTimeout(function () { chartFit(box); }, 60);
    if (L3 && part('folding')) foldRow(box, head);
    if (revealShortcut) revealShortcut();
  }
  /* the rest of a new card (player3.css, data-v3late), two frames after its top; the next paint of the card, if sooner, brings it at once */
  var LATER = '#hub-detail>:is(.v3p-top2,.v3p-game3,.v3p-pool2,.v3p-evfull3,.v3p-res3,.v3p-maps,.v3p-tmh)';
  function laterPart(box, chart) {
    var show = box.__late = function (now) {
      if (box.__late !== show) return;
      box.__late = null; box.removeAttribute('data-v3late');
      var rest = function () {
        chart();
        if (part('slide')) setTimeout(function () { chartFit(box); }, 60);
      };
      if (now !== true) { rest(); return; }
      frame(function () { rest(); if (show.more) frame(schedule); });
    };
    box.setAttribute('data-v3late', '');
    frame(function () { show(true); });
  }
  function frame(fn) { requestAnimationFrame(function () { setTimeout(fn, 0); }); }      /* once the page as it is now has been drawn */
  /* where the card's tab row sits in the scrolled card. Layout 3 hides the hub's own row (its offsetTop reads 0, which threw a phone back
     to the top of the card on every tab press) and its own row is sticky, so it is measured unstuck. */
  function tabsTop(box) {
    var t = box.querySelector(':scope > .v3p-tabs3') || box.querySelector(':scope > .h-card-tabs');
    if (!t || !t.getClientRects().length) return Infinity;
    var pos = t.style.position; t.style.position = 'static';
    var y = t.getBoundingClientRect().top - box.getBoundingClientRect().top - box.clientTop + box.scrollTop;
    t.style.position = pos;
    if (L3 && part('folding') && PHONE3 && PHONE3.matches) y -= FOLD_H;       /* the tabs stop under the folded row */
    return Math.max(0, Math.round(y));
  }
  /* the phone shows the combined bar only once the card's own Add button (the decision strip) has scrolled out of view: on first view
     the strip itself is the action, and the bar never sits over the pick summary (player.css, max-width 1023px) */
  var dockQ = 0;
  /* smooth-1231: "the bar is up" is said on the bar itself, and on the page only for what stands on it (a message, the session bar):
     as a class of the whole page it styled every element of the card again each time the bar came or went */
  function dockFlag(box) {
    var R = document.documentElement, dock = box.querySelector(':scope > .v3p-dock'), on = R.classList.contains('v3p-dock-on');
    if (dock && dock.classList.contains('is-up') !== on) dock.classList.toggle('is-up', on);
    var up = on && !!dock && !dock.classList.contains('is-view') && !!box.closest('#u-hub.h-card-open');
    if (R.classList.contains('v3p-dock-up') !== up) R.classList.toggle('v3p-dock-up', up);
  }
  function dockCheck() {
    dockQ = 0;
    var box = document.getElementById('hub-detail'), R = document.documentElement;
    if (!box) return;
    var add = box.querySelector('#hub-decision [data-hub="detail-add"]') || box.querySelector('#hub-decision');
    /* above the v3 header's foot (56px) = scrolled away; below the viewport (not reached yet) = not */
    var on = !add || add.getBoundingClientRect().bottom < 64;
    if (R.classList.contains('v3p-dock-on') !== on) R.classList.toggle('v3p-dock-on', on);
    dockFlag(box);
  }
  function watchAdd(box) {
    if (!box.__v3pDock) {
      box.__v3pDock = true;
      box.addEventListener('scroll', function () { if (!dockQ) dockQ = requestAnimationFrame(dockCheck); }, {passive: true});
      window.addEventListener('scroll', function () { if (!dockQ) dockQ = requestAnimationFrame(dockCheck); }, {passive: true});
    }
    /* ct-1204c (card speed): on the next frame, not inside the paint - reading the button's position mid-paint forced a full layout
       of the page on every card paint */
    if (!dockQ) dockQ = requestAnimationFrame(dockCheck);
  }
  var queued = false;
  // A synchronous control may also activate a hidden hub control. Consume
  // the scheduled pass and mutations it generated in the same render.
  function paintNow() {
    queued = false;
    paint();
    if (observer) observer.takeRecords();
  }
  function schedule() {
    if (queued) return;
    queued = true;
    Promise.resolve().then(function () { if (!queued) return; queued = false; try { paint(); if (cardsOn() && observer) observer.takeRecords(); } catch (e) { /* the hub's card stays as it is */ } });
  }

  /* ---------------------------------------------------------------- events: map picks, clear, slip */
  function onClick(e) {
    var t = e.target.closest && e.target.closest('[data-v3p-map],[data-v3p],[data-v3p-n],[data-v3p-pn],[data-v3p-bar],[data-v3p-pool],[data-v3p-tab],[data-v3p-fold],[data-v3p-role]');
    /* the hub's own History window buttons: the chart above follows them */
    var hwb = e.target.closest && e.target.closest('#hub-detail [data-hub="history-window"]');
    if (hwb && LX) { var hid2 = document.getElementById('hub-detail').dataset.id; if (hid2) { CHN[hid2] = +hwb.getAttribute('data-id'); CHSEL[hid2] = 0; } }
    if (!t || !t.closest('#hub-detail')) return;
    var box = document.getElementById('hub-detail'), id = box && box.dataset.id;
    if (!id) return;
    if (t.hasAttribute('data-v3p-n') || t.hasAttribute('data-v3p-pn')) {
      if (t.getAttribute('aria-pressed') === 'true') return;
      var rawN = t.hasAttribute('data-v3p-n') ? t.getAttribute('data-v3p-n') : t.getAttribute('data-v3p-pn');
      CHN[id] = rawN === 'all' ? 'all' : +rawN; CHSEL[id] = 0;
      // The current chart owns its sample. Clicking a second, hidden History
      // button here would rebuild the legacy body and draw its charts too.
      var hw = !L3 && box.querySelector('#hub-card-body [data-hub="history-window"][data-id="' + CHN[id] + '"]');
      if (hw && hw.getAttribute('aria-pressed') !== 'true') hw.click();
      paintNow();
      var nn = box.querySelector((t.hasAttribute('data-v3p-pn') ? '[data-v3p-pn="' : '[data-v3p-n="') + CHN[id] + '"]'); if (nn) nn.focus({preventScroll: true});
      return;
    }
    if (t.hasAttribute('data-v3p-fold')) { e.preventDefault(); FOLD3 = !t.parentNode.open; paint(); return; }
    if (t.hasAttribute('data-v3p-role')) {
      var matchup = box.querySelector(':scope > .v3p-tabs3 [data-v3p-tab="matchup"]');
      if (matchup && V.matchFocus && V.matchFocus.selectRole && V.matchFocus.selectRole(cur3doc())) matchup.click();
      return;
    }
    if (t.hasAttribute('data-v3p-tab')) {
      if (t.getAttribute('aria-selected') === 'true' && t.dataset.v3pTab === box.dataset.v3tab && !box.hasAttribute('data-v3wait')) return;
      var tb = t.getAttribute('data-v3p-tab'), wait = box.hasAttribute('data-v3wait') && last.doc, tdoc = wait || cur3doc(), own = tb === 'results' || tb === 'maps' || tb === 'duo' || tb === 'evidence' || isExtraTab(tb), cg = tb === 'game' && tdoc ? gameOf(tdoc.record, tdoc) : null, hubTab = own ? 'overview' : cg ? cg.hub : tb;
      var wasTop = box.scrollTop;
      T3[wait ? last.id : id] = tb;
      var hb = box.querySelector(':scope > .h-card-tabs [data-hub="card-tab"][data-id="' + hubTab + '"]');
      if (hb && box.dataset.tab !== hubTab) hb.click();
      paintNow();
      var nt = box.querySelector('[data-v3p-tab="' + tb + '"]'); if (nt) nt.focus({preventScroll: true});
      /* a new view starts at the tab row: never above it (the row was off the screen), never mid-way down the new view */
      // On phones an explicit Ask opens the conversation under the tabs.
      // Repaints and switching the selected offer retain their own anchors.
      var topOfTab = tabsTop(box);
      var keep = PHONE3 && PHONE3.matches && tb === 'ask' && part('ask') && isFinite(topOfTab) && box.querySelector('#hub-ask')
        ? topOfTab : Math.min(wasTop, topOfTab);
      if (Math.abs(box.scrollTop - keep) > 2) box.scrollTop = keep;
      last.top = box.scrollTop;
      return;
    }
    if (t.hasAttribute('data-v3p-pool')) {
      var pk = t.getAttribute('data-v3p-pool'); POOLSEL[id] = POOLSEL[id] === pk ? null : pk; paint();
      var np = box.querySelector('[data-v3p-pool="' + (window.CSS && CSS.escape ? CSS.escape(pk) : pk) + '"]'); if (np) np.focus({preventScroll: true});
      return;
    }
    if (t.hasAttribute('data-v3p-bar')) {
      var bi = +t.getAttribute('data-v3p-bar'), barY = t.getBoundingClientRect().top;
      var targetIndex = CHSEL[id] === bi && box.querySelector('.v3p-top2 .v3p-fantasy') ? -1 : bi;
      if (L3 && id === last.id && last.chart && t.closest('.v3p-top2') && box.querySelector('.v3p-top2 .v3p-c2__detail')) {
        pickBar(box, targetIndex, true);
      } else {
        if (targetIndex < 0) delete CHSEL[id]; else CHSEL[id] = bi;
        paint();
      }
      var nb = box.querySelector('[data-v3p-bar="' + bi + '"]');
      if (nb) {
        var dy = nb.getBoundingClientRect().top - barY;
        if (Math.abs(dy) > 0.5) box.scrollTop += dy;
        last.top = box.scrollTop;
        nb.focus({preventScroll: true});
      }
      return;
    }
    if (t.hasAttribute('data-v3p-map')) {
      var k = t.getAttribute('data-v3p-map'), sel = (SEL[id] || []).slice(), i = sel.indexOf(k);
      var mnm = function (x) { var b = box.querySelector('[data-v3p-map="' + (window.CSS && CSS.escape ? CSS.escape(x) : x) + '"] .v3p-mapname'); return b ? b.textContent : x; };
      if (i >= 0) { SAID[id] = mnm(k) + ' removed.'; sel.splice(i, 1); }
      else { sel.push(k); var gone = sel.length > 2 ? sel.shift() : null; SAID[id] = mnm(k) + ' added as Pick ' + sel.length + '.' + (gone ? ' ' + mnm(gone) + ' was removed; ' + mnm(sel[0]) + ' is now Pick 1.' : ''); }
      SEL[id] = sel; CHOSEN[id] = true;
      paintNow();
      var again = box.querySelector('[data-v3p-map="' + (window.CSS && CSS.escape ? CSS.escape(k) : k) + '"]');
      if (again) again.focus({preventScroll: true});
    } else if (t.getAttribute('data-v3p') === 'hm-retry') {
      var cur = current(), rr = cur && cur.doc && cur.doc.record;
      var hu = rr && hmUrl(rr);
      if (hu) { var e = HM[hu]; if (e) e.at = 0; hltvMaps(rr); paint(); }
    } else if (t.getAttribute('data-v3p') === 'tm-retry') {
      var cu = current(), rt = cu && cu.doc && cu.doc.record, tu = rt && tmUrl(rt);
      if (tu) { var te = TM[tmKey(rt)]; if (te) te.at = 0; tmStart(tu, tmKey(rt)); paint(); }
    } else if (t.getAttribute('data-v3p') === 'clear') {
      SEL[id] = []; CHOSEN[id] = true; paintNow();
    } else if (t.getAttribute('data-v3p') === 'add') {
      var hb2 = box.querySelector('#hub-decision [data-hub="detail-add"]');
      if (hb2 && !hb2.disabled) hb2.click();
    } else if (t.getAttribute('data-v3p') === 'slip') {
      var go = [].slice.call(document.querySelectorAll('[data-v3-nav="slips"]')).filter(function (a) { return a.offsetParent !== null; })[0];
      if (go) go.click();
    }
  }
  var observer = typeof MutationObserver === 'function' ? new MutationObserver(function (changes) {
    /* cards-1222: a picture that has loaded (faces.js) changes nothing this file builds */
    if (cardsOn()) changes = changes.filter(function (m) {
      return m.removedNodes.length || ![].every.call(m.addedNodes, function (n) { return n.nodeName === 'IMG' && /(^|\s)v3f-/.test(n.className); });
    });
    /* A draft range or an in-place game log sort does not change the chart.
       Replacing a sorted table here can reset the reader's scroll position. */
    if (changes.some(function (m) { return !m.target.closest || !m.target.closest('.v3s-modal,.v3s-log,.v3p-extra > .pgs,.v3p-duo,[data-line-replay]'); })) schedule();
  }) : null;
  V.onHub(function () {
    var box = document.getElementById('hub-detail');
    if (!box || box.__v3p) return;
    /* the hub's two calls: before it writes into the card, and after */
    if (SWITCH) { box.__hold = function () { if (!held) held = hold(box); }; box.__paint = schedule; }
    if (SWITCH) box.addEventListener('change', function (e) {
      if (e.target.id === 'hub-card-line') tapped = {q: 'line', id: e.target.value, t: Date.now()};
    }, true);
    if (SWITCH) box.addEventListener('click', function (e) {
      if (e.target.closest && e.target.closest('#hub-decision > .h-side-toggle button')) {
        tapped = {q: '#hub-decision > .h-side-toggle', id:box.dataset.id, t:Date.now()};
        return;
      }
      var row = e.target.closest && e.target.closest('.h-player-markets,.v3p-market-links,[data-v3p-tab]');
      if (row) tapped = {q: row.hasAttribute('data-v3p-tab') ? 'tabs' : row.classList.contains('v3p-market-links') ? '.v3p-market-links' : '.h-player-markets', t: Date.now()};
    }, true);
    box.__v3p = true;
    document.documentElement.classList.add('v3p-on');
    if (observer) observer.observe(box, {childList: true, subtree: true});
    box.addEventListener('click', onClick);
    /* dock-1222: the hub moves focus by script (the title when a card opens, the pressed tab), and a browser may draw that as keyboard
       focus after a tap. Remember what was used last; player3.css draws no ring after a touch. */
    document.addEventListener('pointerdown', function (e) { box.toggleAttribute('data-touch', e.pointerType === 'touch' || e.pointerType === 'pen'); }, {capture: true, passive: true});
    document.addEventListener('keydown', function () { box.removeAttribute('data-touch'); }, true);
    box.setAttribute('data-touch', '');      /* a card opened by a link: no finger and no key yet, so no ring either. The first key brings it */
    box.addEventListener('scroll', function () {
      if (box.dataset.id === last.id) last.top = box.scrollTop;
      if (box.__periodTail) box.__periodTail();
    }, {passive: true});
    schedule();
  });
  /* The two board shortcuts point at controls lower in the card. Reveal one on the finished paint only,
     then leave the scroll to the reader and the usual same-card line and tab handling. */
  var byShortcut = '', revealShortcut = null;
  document.addEventListener('click', function (e) {
    var t = e.target.closest && e.target.closest('#hub-rows [data-hub]');
    if (!t) return;
    if (byShortcut && last.id === byShortcut) last.top = 0;   /* the same card opened by its name starts at the top */
    byShortcut = '';
    var action = t.getAttribute('data-hub'), id = t.getAttribute('data-id'), box = document.getElementById('hub-detail');
    if (!id || !box || (action !== 'books' && action !== 'ask-card')) return;
    byShortcut = id;
    var tab = action === 'books' ? 'lines' : 'ask', own = ['touchstart', 'pointerdown', 'wheel', 'keydown', 'popstate', 'click', 'change'];
    var timer = setTimeout(stop, 20000), waitingAt = null;
    function moved() { if (box.scrollTop !== waitingAt) stop(); }
    function stop() {
      clearTimeout(timer); revealShortcut = null;
      own.forEach(function (k) { window.removeEventListener(k, stop, true); });
      box.removeEventListener('scroll', moved);
    }
    own.forEach(function (k) { window.addEventListener(k, stop, {capture: true, passive: true}); });
    revealShortcut = function () {
      if (box.dataset.id !== id || box.dataset.tab !== tab || (L3 && box.dataset.v3tab !== tab) || box.__appClosing || !box.getClientRects().length) return stop();
      var lines = tab === 'lines' && box.querySelector(':scope > .v3p-lines');
      if (lines && lines.querySelector('.bl[aria-busy="true"]')) {
        /* The first paint can itself move the selected row. Ignore its queued scroll,
           but give any later scroll priority over the books arriving. */
        waitingAt = box.scrollTop;
        box.addEventListener('scroll', moved, {passive: true});
        return;
      }
      stop();
      var target = lines && lines.querySelector('button.bl-row') || box.querySelector(tab === 'ask' ? '#hub-ask-q' : '#hub-card-body .h-line-shop [data-hub="detail-line"]');
      if (!target || !target.getClientRects().length) return;
      if (PHONE3 && PHONE3.matches && tab === 'ask' && L3 && part('ask')) {
        var askStart = tabsTop(box);
        if (isFinite(askStart)) { box.scrollTop = askStart; last.top = box.scrollTop; return; }
      }
      var pane = target.closest('.v3p-lines,.h-line-shop,#hub-ask'), bounds = box.getBoundingClientRect(), item = target.getBoundingClientRect();
      var head = box.querySelector(':scope > .h-card-head'), over = head && getComputedStyle(head).position === 'sticky' ? head.offsetHeight : 0;
      var dock = box.querySelector(':scope > .v3p-dock'), bottom = dock && dock.offsetHeight ? Math.min(bounds.bottom, dock.getBoundingClientRect().top) : bounds.bottom;
      if (item.top >= bounds.top + over && item.bottom <= bottom) return;
      if (PHONE3 && PHONE3.matches && box.parentElement.querySelector(':scope > .v3p-foldbar')) over = Math.max(over, FOLD_H);
      var tabs = box.querySelector(':scope > .v3p-tabs3');
      if (pane !== lines && tabs && getComputedStyle(tabs).position === 'sticky') over += tabs.offsetHeight;
      var shift = Math.max(pane.getBoundingClientRect().top - bounds.top - over - 8, item.bottom - bottom + 8);
      box.scrollTop += Math.round(shift);
      last.top = box.scrollTop;
    };
  }, true);

  /* test hook: the pooled maths the page shows, for the browser tests' all-pairs check (no data of its own) */
  V.player = {fracText: fracText, pooled: function (sel) {
    var cur = current(); if (!cur || !cur.doc) return null;
    var pool = mapPool(cur.doc.record, cur.doc); return pool.state === 'ok' ? pooled(cur.doc.record, pool, sel) : null;
  }, sumTotals: sumTotals, rates: R, mapKey: mapKey, tmQualify: tmQualify, tmLeftOut: tmLeftOut};
  /* ar-1130: the sample the card prints for the doc on screen (the browser tests compare it with the doc) */
  V.player.sample = function () { var cur = current(); return cur && cur.doc ? sampleInfo(cur.doc.record, cur.doc) : null; };
  V.player.updatePanel = updatePanel;
  V.player.lines = {end:lineEnd, samePlayer:samePlayer, pairedCard:pairedCard, sameQuote:sameQuote};
  if (window.scoutCardUI) window.scoutCardUI.lines = V.player.lines;

  /* ================================================================ launch-1224: ui_v3.py LAUNCH names the parts that are on */
  function part(name) { return (' ' + (document.documentElement.dataset.launch || '') + ' ').indexOf(' ' + name + ' ') >= 0; }

  /* "evidence": the letter (or Lean Over / Lean Under) of the open card is the question "why this letter", so it opens the card's own
     Evidence tab at the projection. Its Public Record page stays a link at the foot of that tab. Taken on the window before anyone else
     sees the click: a letter with a Public Record page is a link to a new tab (upgrade-hub.js gradeChip). */
  function letterAt(t) {
    return L3 && part('evidence') && t && t.closest ? t.closest('#hub-detail > #hub-decision > .h-dec-chance :is(.h-grade,.h-grade-text,.h-model-band)') : null;
  }
  function publicRecord(r) {
    var a = part('evidence') && document.querySelector('#hub-detail > #hub-decision a.rx-grade-link');
    return a ? '<a class="v3p-evrec" href="' + esc(a.getAttribute('href')) + '" target="_blank" rel="noopener noreferrer">' + esc((SPORT[r.sport] || r.sport) + ' Public Record') + '</a>' : '';
  }
  function letters(box, id) {
    if (!part('evidence')) return;
    box.querySelectorAll(':scope > #hub-decision > .h-dec-chance :is(.h-grade,.h-grade-text,.h-model-band)').forEach(function (n) {
      if (n.tagName !== 'A') { n.setAttribute('role', 'button'); n.tabIndex = 0; }
      n.setAttribute('aria-label', n.textContent.trim() + '. Show the evidence');
      n.removeAttribute('title');
    });
    if (box.__v3pWhy === id && box.querySelector(':scope > .v3p-tabs3')) toEvidence(box, id);
  }
  function toEvidence(box, id) {
    box.__v3pWhy = '';
    var go = function () {
      if (box.dataset.id !== id || box.dataset.v3tab !== 'evidence') return;
      var used = box.querySelector(':scope > .v3p-evfull3 .is-proj, :scope > .v3p-evfull3 .v3p-ev3__used'), to = tabsTop(box);
      if (used && used.getClientRects().length) to = Math.max(to, Math.round(used.getBoundingClientRect().top - box.getBoundingClientRect().top + box.scrollTop - box.clientHeight * 0.45));
      box.scrollTop = to; last.top = box.scrollTop;
      if (used && used.getBoundingClientRect().bottom > window.innerHeight) used.scrollIntoView({block: 'center'});       /* a wide window scrolls another box */
    };
    go(); requestAnimationFrame(go);
    var tab = box.querySelector(':scope > .v3p-tabs3 [data-v3p-tab="evidence"]'); if (tab) tab.focus({preventScroll: true});
  }
  function whyLetter(e) {
    if (e.type === 'keydown' ? e.key !== 'Enter' && e.key !== ' ' : e.button || e.metaKey || e.ctrlKey) return;
    var n = letterAt(e.target), box = n && document.getElementById('hub-detail'), id = box && box.dataset.id;
    if (!id) return;
    e.preventDefault(); e.stopImmediatePropagation();
    var wait = box.hasAttribute('data-v3wait') && last.id;
    T3[wait || id] = 'evidence'; box.__v3pWhy = id;           /* the results are still being read: the card opens on the tab when they are in */
    if (wait) { pickTab3(box, 'evidence'); return; }
    if (!box.querySelector(':scope > .v3p-tabs3')) return;
    var hb = box.querySelector(':scope > .h-card-tabs [data-hub="card-tab"][data-id="overview"]');
    if (hb && box.dataset.tab !== 'overview') hb.click();
    paint();
  }
  window.addEventListener('click', whyLetter, true);
  window.addEventListener('keydown', whyLetter, true);

  /* "matchup": what the board card says about tonight's opponent (ScoutV3.matchFacts, the same numbers), the last meetings at this line,
     the player's place among the players listed in the match, and his results without a teammate who is listed out. Plain rows above the
     match price. A row nothing is known for is not there. */
  /* what an opponent allows is counted per player and game (the list averages over every player who met that team), so the row says so */
  function matchRows3(r, doc, study, side) {
    if (!part('matchup') || !/^(nba|nfl|nhl|soccer)$/.test(r.sport)) return '';
    var rows = [], line = lineNum(r.offer.line), stat = stat3(r), f = null, opp = oppOf(r);
    var nth = function (n) { return n + (n % 100 > 10 && n % 100 < 14 ? 'th' : ['th', 'st', 'nd', 'rd'][n % 10] || 'th'); };
    var add = function (label, big, small) { rows.push('<div><dt>' + esc(label) + '</dt><dd><b class="sc-num">' + esc(big) + '</b><small>' + esc(small) + '</small></dd></div>'); };
    var at = function (over, under) { return side === 'under' ? 'Under ' + line + ' in ' + under + ' of ' + (over + under) : 'Over ' + line + ' in ' + over + ' of ' + (over + under); };
    try { f = V.matchFacts ? V.matchFacts(r) : null; } catch (e) { f = null; }
    /* audit-cards-1231: football counts what an opponent allows to a position in a game (the card's own matchup rows, rank 1 = fewest);
       an average over every player who met that team mixes passers with receivers and is never printed. These are
       whole games: a quarter or half line has no such row */
    var S = doc.sports_card, inp = r.sport === 'nfl' && r.market.period === 'full_game' && opp && S && (!S.next_opp || S.next_opp === opp) && S.engine && S.engine.rows || [];
    var dvp = function (k) { return inp.filter(function (x) { return x && x.key === k && num(x.value) && x.pos && x.status !== 'proxy'; })[0]; }, pos = dvp('dvp_allowed_pg'), rk = dvp('dvp_rank');
    var allows = function (to) { return opp + (/s$/i.test(opp) && opp.length > 4 || opp.length <= 4 ? ' allow' : ' allows') + (to ? ' to ' + to : ''); };
    if (pos) {
      var tn = rk && rk.pos === pos.pos && num(rk.teams) && rk.value >= 1 && rk.value <= rk.teams ? rk.teams : 0, high = rk && rk.value > tn / 2, k = tn ? high ? tn - rk.value + 1 : rk.value : 0;
      add(allows(pos.pos), pos.value.toFixed(1) + ' per game', (k ? (k === 1 ? '' : nth(k) + ' ') + (high ? 'most' : 'fewest') + ' of ' + tn + ' teams' : '') + (num(pos.n) ? (k ? ', ' : '') + 'over ' + pos.n + (pos.n === 1 ? ' game' : ' games') : ''));
    }
    var a = f && r.sport !== 'nfl' && f.allowed, m = f && f.match, hh = samePeriod3(r, doc) && (!study || study.comparable) && doc.h2h;
    if (a && opp && num(a.rate) && num(a.mean) && num(a.rank) && num(a.total)) {
      var most = a.rank <= a.total / 2, n = most ? a.rank : a.total - a.rank + 1;
      var dp = (r.sport === 'nhl' || r.sport === 'soccer') && a.mean < 2 ? 2 : 1;      /* 0.16 goals and 0.24 goals are not both 0.2 */
      add(allows(a.role), a.rate.toFixed(dp) + ' per player a ' + a.unit,
        (n === 1 ? '' : nth(n) + ' ') + (most ? 'most' : 'fewest') + ' of ' + a.total + ' teams, average ' + a.mean.toFixed(dp) + ' per player');
    }
    if (hh && hh.opponent && line != null && num(hh.over) && num(hh.under) && hh.over + hh.under > 0)
      add('Last ' + (hh.n === 1 ? 'meeting' : hh.n + ' meetings') + ' with ' + hh.opponent, at(hh.over, hh.under), (num(hh.avg) ? 'average ' + fx(hh.avg, lowCount(r)) : '') + (hh.push ? (num(hh.avg) ? ', ' : '') + hh.push + (hh.push === 1 ? ' push' : ' pushes') + ' not counted' : ''));
    if (m && num(m.rank) && m.total > 3)
      add('Place in this match', '#' + m.rank + ' of ' + m.total, 'players listed for ' + stat + ', by ' + (m.basis === 'L10 avg' ? 'average of the last 10' : m.basis));
    var out = (doc.context && doc.context.rows || []).filter(function (x) { return x && x.label === 'Teammates out' && Array.isArray(x.names); })[0];
    if (out && study && study.comparable && line != null) out.names.some(function (name) {
      var gs = study.rows.filter(function (g) { return (g.without_teammates || []).indexOf(name) >= 0 && num(g.value); }), t = gs.length >= 3 ? split(gs, line) : null;
      if (!t || !t.dec) return false;
      add('Without ' + name, at(t.over, t.under), gs.length + ' games, average ' + fx(gs.reduce(function (s, g) { return s + g.value; }, 0) / gs.length, 1));
      return true;
    });
    return rows.length ? '<section class="v3p-mr3" aria-label="' + esc(stat + ' in this matchup') + '"><h4>' + esc(stat) + ' in this matchup</h4><dl>' + rows.join('') + '</dl></section>' : '';
  }

  /* "why" (waits for the owner's yes): the reason in one sentence, from numbers the card prints anyway - its projection and line, and the
     last 10 (and 20) at this line as the tiles under the chart count them. A number that is missing drops its half. */
  function whyText(r, doc, side, bare) {                    // bare: without the projection, where the bar under it shows both numbers
    var p = r.scout && r.scout.projection, line = lineNum(r.offer.line), all = doc && samePeriod3(r, doc) ? series(doc) : [], o = side === 'under' ? 'over' : 'under';
    if (line == null || (side !== 'over' && side !== 'under')) return '';
    if (r.scout && r.scout.ap === 'payout') return 'This estimate uses the payout alone. No player forecast for this line.';
    var proj = num(p) && !bare ? 'Projected ' + p.toFixed(1) + ', line ' + line : '', n = Math.min(all.length > 5 ? 10 : 5, all.length), t = n > 2 ? split(all.slice(0, n), line) : null;
    if (!t || !t.dec) return proj ? proj + '.' : '';
    var say = function (s, x, k) { return cap1(s) + ' in ' + x[s] + ' of the last ' + k + (x.push ? ' (' + x.push + (x.push === 1 ? ' push)' : ' pushes)') : ''); };
    /* "but" joins two facts that disagree: the projection against the results, never two that point the same way */
    var way = !proj || p === line ? 0 : (side === 'over' ? p > line : p < line) ? 1 : -1;
    if (t[side] * 2 >= t.dec) return (proj ? proj + (way < 0 && t[side] * 2 > t.dec ? ', but ' : '. ') : '') + say(side, t, n) + '.';
    var n2 = Math.min(20, all.length), t2 = n2 > 10 ? split(all.slice(0, n2), line) : null;
    if (t2 && t2[side] * 2 > t2.dec) return say(o, t, n) + ', but ' + say(side, t2, n2) + '.' + (proj ? ' Projected ' + p.toFixed(1) + '.' : '');
    return (proj ? proj + (way > 0 ? ', but ' : '. ') : '') + say(o, t, n) + '.';
  }

  /* "slide": a finger drawn sideways along the bars picks one after the other and the last one stays; up and down is the page's own
     scroll. While it moves only the pressed bar and the line under the chart change: the finger stays on the bar it started on, and the
     chart is drawn once, when it is lifted (a repaint in between, for a clock or a price, leaves the chart alone: `sliding` is that card's id). A chart wider than the card keeps its own sideways swipe: there the finger rests on a bar
     for a moment first, as on any phone chart, and at its edge the older or newer games come in;
     if it then goes up or down first, it moves the page and the pick from the rest is taken back. */
  var HOLD_MS = 240, sliding = '';
  function chartFit(box) {
    var c = box.querySelector('.v3p-top2 .v3s-scroll');
    if (!c) return;
    c.classList.toggle('is-fit', c.scrollWidth <= c.clientWidth + 1);
    /* there before the finger is: Safari decides at the touch whether a move may be taken from the scroll */
    if (!c.__v3pSlide) { c.__v3pSlide = true; c.addEventListener('touchmove', function (e) { if (sliding && e.cancelable) e.preventDefault(); }, {passive: false}); }
  }
  document.addEventListener('change', function (e) {
    var el = e.target;
    if (!el.matches || !el.matches('#hub-detail .v3p-top2 select[data-fantasy-game]')) return;
    var box = el.closest('#hub-detail'), i = Number(el.value);
    if (!box || !last.chart || box.dataset.id !== last.id || !Number.isInteger(i) || i < -1 || i >= el.options.length-1) return;
    var y = el.getBoundingClientRect().top;
    pickBar(box, i, true);
    var fresh = box.querySelector('.v3p-top2 select[data-fantasy-game]');
    if (!fresh) return;
    fresh.focus({preventScroll:true});
    var delta = fresh.getBoundingClientRect().top-y;
    if (Math.abs(delta) > .5) box.scrollTop += delta;
    last.top = box.scrollTop;
  });
  function pickBar(box, i, change) {
    if (i >= 0) CHSEL[box.dataset.id] = i; else delete CHSEL[box.dataset.id];
    var bars = [].slice.call(box.querySelectorAll('.v3p-top2 [data-v3p-bar]'));
    bars.forEach(function (b) {
      var pressed = String(+b.dataset.v3pBar === i);
      if (b.getAttribute('aria-pressed') !== pressed) b.setAttribute('aria-pressed', pressed);
    });
    if (V.splits && V.splits.picked) V.splits.picked(box, i, bars);
    var now = box.querySelector('.v3p-top2 .v3p-c2__detail'), t = document.createElement('template');
    t.innerHTML = last.chart ? last.chart(change ? 'change' : 'drag') : '';
    var next = t.content.querySelector('.v3p-c2__detail');
    if (now && next) {
      now.className = next.className;
      now.innerHTML = next.innerHTML;
      // Discard the old HTML fingerprint. A subsequent filter or window change
      // can render the original string with a newly unselected chart.
      now.closest('.v3p-top2').__html = null;
    }
    var oldScore = box.querySelector('.v3p-top2 .v3p-fantasy'), nextScore = t.content.querySelector('.v3p-fantasy');
    if (oldScore && nextScore) oldScore.replaceWith(nextScore);
    if (change) {
      var oldStudy = box.querySelector('.v3p-top2 .li-study'), nextStudy = t.content.querySelector('.li-study');
      if (oldStudy && nextStudy) { nextStudy.open = oldStudy.open; oldStudy.replaceWith(nextStudy); }
    }
    if (observer) observer.takeRecords();
  }
  function slide(e) {
    var n = e.target, plot = L3 && part('slide') && e.touches.length === 1 && n.closest && n.closest('#hub-detail .v3p-top2 .v3p-c2__plot');
    if (!plot) return;
    var box = document.getElementById('hub-detail'), id = box.dataset.id, x0 = e.touches[0].clientX, y0 = e.touches[0].clientY, on = false, at = -1;
    var was = CHSEL[id], top0 = box.scrollTop, sure = false, page = false;
    var chart = plot.closest('.v3s-scroll'), wide = !!chart && chart.scrollWidth > chart.clientWidth + 1, rest = 0;
    var bars = [].map.call(plot.querySelectorAll('[data-v3p-bar]'), function (b) { var q = b.getBoundingClientRect(); return [q.left + q.width / 2, +b.getAttribute('data-v3p-bar')]; });
    if (bars.length < 2) return;
    var s0 = wide ? chart.scrollLeft : 0, side = wide && chart.getBoundingClientRect(), last0 = x0, turn = 0, way = 0;
    var pick = function (x) {
      last0 = x;
      var i = bars.reduce(function (a, b) { return Math.abs(b[0] - at0(x)) < Math.abs(a[0] - at0(x)) ? b : a; })[1];
      if (i !== at) { at = i; pickBar(box, i); }
    };
    var at0 = function (x) { return wide ? x + chart.scrollLeft - s0 : x; };
    /* a finger that rests at the edge of a wide chart goes on to the games beyond it, one after the other */
    var edge = function (x) {
      var to = !wide ? 0 : x > side.right - 22 ? 1 : x < side.left + 48 ? -1 : 0;
      if (to === way) return;
      clearInterval(turn); way = to;
      if (to) turn = setInterval(function () { chart.scrollLeft += way * Math.abs(bars[1][0] - bars[0][0]); pick(last0); }, 160);
    };
    var off = function () { clearTimeout(rest); clearInterval(turn); sliding = ''; n.removeEventListener('touchmove', move); n.removeEventListener('touchend', end); n.removeEventListener('touchcancel', end); };
    var move = function (m) {
      if (m.touches.length !== 1 || box.dataset.id !== id) return end();
      var x = m.touches[0].clientX, y = m.touches[0].clientY, dx = Math.abs(x - x0), dy = Math.abs(y - y0);
      if (!on) {
        if (Math.max(dx, dy) < 8) return;
        if (dy >= dx || wide) return off();
        on = sure = true; sliding = id; pick(x0);
      }
      if (m.cancelable) m.preventDefault();
      if (!sure && Math.max(dx, dy) >= 8) { sure = true; page = dy > dx; if (page) { clearInterval(turn); pickBar(box, was); } }
      if (page) { box.scrollTop = top0 + y0 - y; return; }          /* by hand: Safari gives no scroll back once a move was taken */
      pick(x); edge(x);
    };
    var end = function () {
      off();
      if (!on) return;
      if (page || box.dataset.id !== id) { schedule(); return; }
      var chartTop = function () { var c = box.querySelector('.v3p-top2 .v3p-c2__plot'); return c ? c.getBoundingClientRect().top : null; };
      var y = chartTop();                                  /* the chart in the page, not the one the finger started on */
      paint();
      var now = chartTop(), d = y != null && now != null ? now - y : 0;
      if (Math.abs(d) > 0.5) box.scrollTop += d;
      last.top = box.scrollTop;
    };
    if (wide) rest = setTimeout(function () { if (box.dataset.id === id) { on = true; sliding = id; pick(x0); } }, HOLD_MS);
    n.addEventListener('touchmove', move, {passive: false}); n.addEventListener('touchend', end); n.addEventListener('touchcancel', end);
  }
  document.addEventListener('touchstart', slide, {capture: true, passive: true});

  /* "folding" (waits for the owner's yes): once the big chance has left the screen, Back, link and star stay on top in one row with the
     player, the line, the letter and the chance that the card prints. The row lies over the card (a sibling of it), so it takes no room
     at the top and moves nothing. Phones only: a wide window keeps the whole column in sight. */
  var FOLD_H = 52, PHONE3 = window.matchMedia ? window.matchMedia('(max-width:1023px)') : null, LOW = window.matchMedia ? window.matchMedia('(max-width:600px) and (max-height:1079px)') : {};      /* LOW: a phone's width, where the screen ends above the chart of the card */
  function foldRow(box, head) {
    var bar = box.parentElement.querySelector(':scope > .v3p-foldbar'), dec = box.querySelector(':scope > #hub-decision');
    var btn = function (c) { var b = head.querySelector(':scope > ' + c); return b ? b.outerHTML : ''; }, h3 = head.querySelector('h3');
    var line = dec && dec.querySelector('.v3p-sel3 h4'), g = dec && dec.querySelector('.h-dec-chance :is(.h-grade,.h-grade-text,.h-model-band)'), n = dec && dec.querySelector('.h-dec-chance:not(.is-nochance) > b');
    if (!line || !h3) { if (bar) bar.remove(); return; }
    var said = line.textContent.replace(/\s+/g, ' ').trim(), letter = g ? g.textContent.trim() : '', lean = /^Lean /.test(letter);
    if (!lean && !/^[A-F][+-]?$/.test(letter)) letter = '';
    if (!bar) { bar = el('v3p-foldbar', ''); bar.setAttribute('role', 'group'); bar.setAttribute('aria-label', 'This card'); box.after(bar); }
    var html = btn('.h-back') + '<p><b>' + esc(h3.firstChild.data.trim()) + '</b> <span><i>' + esc(lean ? 'Lean ' + said.replace(/^Lean /, '') : said) + '</i>'
      + (letter && !lean ? ' <i class="is-' + esc(letter.charAt(0).toLowerCase()) + '">' + esc(letter) + '</i>' : '')
      + (n && /\d/.test(n.textContent) ? ' <i class="sc-num">' + esc(n.textContent.trim()) + '</i>' : '') + '</span></p>' + btn('.h-share') + btn('.h-star');
    if (bar.__html !== html) { bar.innerHTML = html; bar.__html = html; }
    if (!box.__v3pFold) { box.__v3pFold = true; box.addEventListener('scroll', function () { folded(box); }, {passive: true}); window.addEventListener('resize', function () { folded(box); }); }
    folded(box);
  }
  function folded(box) {
    var bar = box.nextElementSibling, n = box.querySelector(':scope > #hub-decision > .h-dec-chance');
    var tabs = box.querySelector(':scope > .v3p-tabs3');
    box.__below = tabs ? tabs.getBoundingClientRect().top - box.getBoundingClientRect().bottom : 0;      /* how far under the screen the tabs and all after them start (paint, late) */
    if (!bar || !bar.classList.contains('v3p-foldbar')) return;
    var on = !!n && !!PHONE3 && PHONE3.matches && n.getClientRects().length > 0 && n.getBoundingClientRect().bottom < box.getBoundingClientRect().top + 8;
    if (on) { bar.style.top = box.offsetTop + 'px'; bar.style.left = box.offsetLeft + 'px'; bar.style.width = box.clientWidth + 'px'; }
    if (on === bar.classList.contains('is-on')) return;
    var cs = getComputedStyle(box);
    ['--c-bg', '--c-text', '--c-muted', '--c-line', '--c-blue', '--c-over', '--c-under', '--c-body', '--c-gut'].forEach(function (k) { bar.style.setProperty(k, cs.getPropertyValue(k)); });
    bar.classList.toggle('is-on', on); bar.inert = !on; box.classList.toggle('is-folded', on);
  }
  window.addEventListener('resize', function () { var box = part('slide') && document.getElementById('hub-detail'); if (box) setTimeout(function () { chartFit(box); }, 120); });
})();
