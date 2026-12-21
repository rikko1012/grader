/* Prop Grader Sports - Prop board table (board agent). Classes "sw-tb-*" under body.sw (CSS: web/sports/table.css).
   SHARED ROW SEMANTICS (pr-1): SportsRows.propRow(m, q, ctx) is the ONE definition of a board row - lean, Grader chance,
   market chance, edge, gap flag, L10 / L5 hit rate and confidence. Every other sheet (PrizePicks / Underdog /
   consistency sheets) calls it instead of re-implementing it. Rules (sports/UI.md "Prop board table"):
   - Grader chance = the unconditional Over / Under / Push of a Grader-model distribution AT THIS LINE: the offer's own
     forecast (kind scout / informed) or the same saved distribution read at this line (q.lr). Market-only records
     (mc-1, sharp-*, mkt-*) are not Grader's own view: no lean, no edge.
   - Lean = Over when Grader's P(Over) > 50% AND the projected mean is above the line (Under mirrored); otherwise
     "No lean". Never a side the distribution or the projection does not support.
   - N4 (owner re-audit 2026-10-24): when a market chance exists at this line, the lean also needs a POSITIVE edge for
     that side (Grader chance of the side > market chance of the side). Edge <= 0 -> "No lean" (r.noLean names the
     side and edge it would have had); the row then has no edge, no lean confidence and sorts after the leans.
     No market chance at the line -> the distribution rule alone (edge unknown, shown "—").
     n4s-1 (NBA, Codex decision 2026-12-03): the side is KEPT with r.posEdge = false (server x.pe), shown as a Lean at 0U,
     never a slip leg, sorted below every positive-edge row; an NBA whole line reads P(side | no push) (sideChances).
     pb-2 display basis (Codex decision 2026-12-03 A, server x.pbasis): an "excl_push" row (NBA whole line) PRINTS every
     chance excluding pushes - Grader O / U, the lean chance r.pLean, the Market side - labelled "Chance excluding pushes"
     with the push chance beside it (r.pushP); every other row prints the chance as given. The letter reads that basis.
   - Market chance = the market estimate (mc-1 view rule) computed AT THIS LINE for this offer (mk.at[record]) or the
     headline when it is at the same line; never a different line's number.
   - Edge (pts) = 100 x (Grader chance of the lean side - market chance of that side at that line). A probability-point
     gap, not expected value or return. Gap flag "Model vs market gap" when |Grader Over - market Over| >= 10 pts.
   - Hit rate = sports/board_view.py bv-1 (strict Over / Under, pushes separate, last 10 / 5 played games).
   - Confidence cf-1 = confidence(r) below (documented deterministic thresholds; always labelled Research).
   Pure part exported for node (sports/tests/ui_table_test.js); DOM part = window.SportsTable. */
(function (root) {
  "use strict";
  var S = root.SportsStats || (typeof require !== "undefined" ? require("./stats.js") : null);
  var VERSION = "pr-1", CONF_VERSION = "cf-1", GAP_PTS = 10, PICKEM_ORDER = ["prizepicks", "underdog"];

  function nn(x) { return x !== null && x !== undefined && isFinite(x); }
  function lineKey(x) { return S.line(x); }                         // = board_view.line_key

  // Grader chance at this offer's line, or null (market-only records are not Grader's view). cal-mi-1 (REGISTER A8):
  // when the server sent the quote's calibrated chance q.ca, THAT is the Grader chance shown everywhere (raw in .raw)
  function scoutAt(q, fcmap) {
    var sc = scoutRaw(q, fcmap), ca = q && q.ca;
    if (sc && ca && nn(ca.po) && nn(ca.pu)) {
      sc.raw = {po: sc.po, pu: sc.pu, pp: sc.pp};
      sc.po = ca.po; sc.pu = ca.pu; sc.pp = nn(ca.pp) ? ca.pp : sc.pp; sc.cal = ca.v; sc.calMode = ca.mode;
      if (nn(ca.mu) && nn(sc.mu)) {                       // pa-1b: the corrected NFL projection, its range moved with it
        var d = ca.mu - sc.mu;
        sc.mu = ca.mu;
        if (Array.isArray(sc.iv)) sc.iv = sc.iv.map(function (v) { return nn(v) ? Math.round(100 * Math.max(0, v + d)) / 100 : v; });
      }
    }
    return sc;
  }
  // Classic reuses each part separately (including stale replies). Apply the current NBA notice
  // to both sets of quotes on every read. Never change the cached feed or an offer/forecast ID.
  var starterNotices = new Map(), starterCopies = new WeakMap();
  function boardForecast(q, f) {
    var copy = starterCopies.get(q);
    return f && copy && copy.id === f.id ? copy : f;
  }
  function starterMarkets(head, markets, fc, now) {
    if (head.league !== "nba" || head.part !== "primary" || !Number.isFinite(now)) return markets;
    function clock(s) {
      return typeof s === "string" && /^\d{4}-\d\d-\d\dT\d\d:\d\d:\d\dZ$/.test(s) &&
        Number.isFinite(Date.parse(s)) && new Date(s).toISOString() === s.slice(0, -1) + ".000Z";
    }
    function point(n) { return Number.isFinite(n) && n > 0 && n <= 200; }
    // Keep confirmed withdrawals until tip across an out-of-order or incomplete re-read.
    starterNotices.forEach(function (n, key) { if (Date.parse(n.start) <= now) starterNotices.delete(key); });
    var change = head.nba_starter_changes;
    if (change && change.v === 1 && Array.isArray(change.rows) && change.rows.length <= 128) {
      change.rows.forEach(function (n) {
        if (!n || ![n.event, n.player, n.home, n.away].every(function (v) { return typeof v === "string"; }) ||
            !/^nba:espn:[1-9]\d*$/.test(n.event) || !/^nba:player:espn:[1-9]\d*$/.test(n.player) ||
            !/^nba:team:espn:[1-9]\d*$/.test(n.home) || !/^nba:team:espn:[1-9]\d*$/.test(n.away) ||
            n.home === n.away || (n.team !== n.home && n.team !== n.away) ||
            ![n.prior, n.seen, n.start].every(clock) || n.prior >= n.seen || Date.parse(n.seen) > now || Date.parse(n.start) <= now) return;
        var key = [n.event, n.player, n.home, n.away, n.team, n.start, n.prior, n.seen].join("|");
        starterNotices.set(key, Object.assign({}, n));
        if (starterNotices.size > 128) starterNotices.delete(starterNotices.keys().next().value);
      });
    }
    if (!starterNotices.size) return markets;
    var notices = Array.from(starterNotices.values());
    return markets.map(function (m) {
      var ev = m.ev;
      if (!ev || ev.started || ev.locked || ev.status !== "scheduled" || !ev.home || !ev.away || !Array.isArray(m.q) ||
          ["points", "rebounds", "assists", "threes"].indexOf(m.st) < 0) return m;
      var match = notices.filter(function (n) {
        return m.e === n.event && m.pid === n.player && m.tid === n.team && ev.start_utc === n.start &&
          ev.home.team_id === n.home && ev.away.team_id === n.away && Date.parse(n.seen) <= now;
      });
      if (!match.length) return m;
      return Object.assign({}, m, {q: m.q.map(function (q) {
        var sc = scoutAt(q, fc), f = sc && fc[sc.fid], r = f && f.rotation;
        if (!r || q.v === "one_sided" || f.m !== "sm-1" || r.model !== "nmr-1:92b96882d1b7c7a5+nba_starters_v1" ||
            r.role !== "starter" || !clock(r.starter_at) || !clock(r.at) || r.starter_at > r.at ||
            !match.some(function (n) { return r.starter_at <= n.prior && r.at < n.seen; })) return q;
        // same_line_forecasts also shares q.f across books. Unlike a line read,
        // the other book must quote the native forecast's exact line.
        var sourceLine = q.f === sc.fid ? q.l : q.lr && q.lr.ln, ab = f.ab, control = null;
        function sameCalibration(src) { return !src.ca || src.ca.f === undefined || src.ca.f === sc.fid; }
        if (point(r.control) && point(f.mu) && Number.isFinite(f.ln) && f.mu === r.mean && !f.rv && Array.isArray(ab) && ab.length === 3 &&
            ab[0] === "sm-1:5ec8adf73a6dad18" && ab[2] && sourceLine === f.ln && sameCalibration(q) &&
            (q.r === ab[2] ? [q] : m.q).some(function (src) {
              return src.f === sc.fid && src.r === ab[2] && src.l === f.ln && sameCalibration(src) && PICKEM_ORDER.indexOf(src.p) >= 0 &&
                Array.isArray(src.o) && src.o.length === 2 && src.o[0] === 1 && src.o[1] === 1 &&
                (src.v === "standard" || src.v === "balanced");
            })) control = r.control;
        var copy = Object.assign({}, q), shown = propRow(m, q, {fc: fc, now: now});
        var after = leanOf(Object.assign({}, sc, {mu: control}), q.l, "nba");
        // A control can invalidate a published side, never grant a new one, even on an older board.
        if (!shown.heldCode && (control === null || (shown.lean && shown.lean !== after) ||
            (!shown.lean && after && !(q.x && q.x.v === "cf-2")))) {
          copy.x = {b: "starter_change", wh: "cw-1204b", t: "The starting lineup changed. Waiting for a new forecast."};
        }
        starterCopies.set(copy, Object.assign({}, f, {mu: control, rotation: null}));
        return copy;
      })});
    });
  }
  function scoutRaw(q, fcmap) {
    var f = q.f ? boardForecast(q, fcmap[q.f]) : null;
    if (f && S.kindOf(f.m) !== "market" && nn(f.po) && nn(f.pu))
      return withRc({po: f.po, pu: f.pu, pp: f.pp || 0, mu: nn(f.mu) ? f.mu : null, iv: f.iv || null, model: f.m, fid: f.id || q.f,
              at: f.at, via: "forecast", vs: f.vs || null}, f);
    if (q.lr && nn(q.lr.po) && nn(q.lr.pu)) {
      var s = boardForecast(q, fcmap[q.lr.f]) || {};
      return withRc({po: q.lr.po, pu: q.lr.pu, pp: q.lr.pp || 0, mu: nn(s.mu) ? s.mu : null, iv: s.iv || null, model: s.m || "sm-1",
              fid: q.lr.f, at: s.at || null, via: "line_read", vs: s.vs || null, srcLine: q.lr.ln}, s);
    }
    return null;
  }
  // fc-confirm-1204: rc = the last forward run that re-made the forecast from the same inputs (compact board "rc"; only
  // when later than its made time). lastRun = the forecast's freshness: that re-check, else the made time
  function withRc(sc, f) { if (f && f.rc && sc.at && Date.parse(f.rc) > Date.parse(sc.at)) sc.rc = f.rc; return sc; }
  function lastRun(sc) { return sc ? sc.rc || sc.at || null : null; }
  // market chance at THIS line for this offer (never another line's number)
  function marketAt(mk, q) {
    if (!mk) return null;
    var c = null;
    if (mk.at && Object.prototype.hasOwnProperty.call(mk.at, q.r)) c = mk.at[q.r];
    else if (mk.c && nn(mk.l) && mk.l === q.l) c = mk.c;
    return c && c.n > 0 && nn(c.po) && nn(c.pu) ? c : null;
  }
  // Mirrors board_view.family_of for older snapshots without per-quote fallbacks.
  function fallbackFamily(platform) {
    var p = String(platform || "").split(":").pop().toLowerCase();
    return p === "betrivers" || p === "unibet_au" ? "kambi" : p;
  }
  function fallbackAt(mk, q) {
    if (!mk || !mk.fb) return null;
    var fb = mk.fb_at && Object.prototype.hasOwnProperty.call(mk.fb_at, q.r) ? mk.fb_at[q.r] : mk.fb;
    if (!fb || !Array.isArray(fb.books)) return null;
    var own = fallbackFamily(q.p);
    return fb.books.some(function (p) { return fallbackFamily(p) === own; }) ? null : fb;
  }
  // = sports/board_view.PUSH_COND_LEAGUES / side_chances (n4s-1 contract 2026-12-03): an NBA whole line (push chance pp > 0)
  // leans on P(side | no push) = p / (1 - pp); every other league / half line reads po / pu as given
  var PUSH_COND_LEAGUES = ["nba"], N4_SPLIT_LEAGUES = ["nba"];   // = board_view N4_SPLIT_LEAGUES (n4s-1)
  // n4s-1 / pb-1 (sports/board_view N4_STAKE_TEXT / PB_STAKE_TEXT, the hub's stake_reason): the side shows, at 0U
  var NO_STAKE_TEXT = {no_edge: "No stake: the market prices this side at least as high.",
                       push_basis: "No stake: this side's grade holds only when pushes are excluded.",
                       grade_only: "No stake on this grade."};   // ga-1 (server x.ga, = workspace_sports.GA_STAKE_TEXT)
  var CHANCE_EXCL_LABEL = "Chance excluding pushes";             // = sports/board_view.CHANCE_EXCL_LABEL (pb-2)
  function pushCond(lg, sc) { return !!(sc && lg && PUSH_COND_LEAGUES.indexOf(lg) >= 0 && nn(sc.pp) && sc.pp > 0 && sc.pp < 1); }
  function sideChances(sc, lg) { return pushCond(lg, sc) ? {po: sc.po / (1 - sc.pp), pu: sc.pu / (1 - sc.pp)} : {po: sc.po, pu: sc.pu}; }
  function leanOf(sc, line, lg) {                                 // never contradicts the distribution or the mean
    if (!sc) return null;
    var c = sideChances(sc, lg);
    if (c.po > 0.5 && (sc.mu === null || sc.mu > line)) return "over";
    if (c.pu > 0.5 && (sc.mu === null || sc.mu < line)) return "under";
    return null;
  }
  function leagueOf(m) { var e = String((m && m.e) || ""), i = e.indexOf(":"); return i > 0 ? e.slice(0, i) : null; }
  function hitAt(view, key, line) {                               // bv-1 counts -> {l10: {o,u,p,n}, l5: {...}} or null
    var v = view && view[key], a = v && v.lines && v.lines[lineKey(line)];
    if (!a) return null;
    return {l10: {o: a[0], u: a[1], p: a[2], n: a[3]}, l5: {o: a[4], u: a[5], p: a[6], n: a[7]},
            seasons: v.seasons10 || [], from: v.from10, to: v.to10, played: v.played};
  }
  var STALE_FC_S = 24 * 3600, WIDE_REL = 1.5, THIN_N = 10;
  /* cf-1 confidence (1-5, Research until forward validation passes). Deterministic, no weights:
     no Grader chance -> null; no lean -> 1; else 1 + one step for each threshold met:
       P(lean) >= 55%, P(lean) >= 60%, edge >= +3 pts, edge >= +6 pts (edge steps need a market chance);
     then caps (lowest applies): edge < 0 -> 2; thin history (< 10 played games in L10) -> 2; stale inputs (forecast
     last made or re-checked with the same inputs more than 24 h ago, or the line not re-confirmed within 15 min) -> 2; wide distribution (80% range wider than 1.5x
     the line) -> 3; model vs market gap >= 10 pts -> 3. */
  function confidence(r, now) {
    if (!r.scout) return null;
    var why = [];
    if (!r.lean) return {score: 1, why: ["No lean"], version: CONF_VERSION};
    var s = 1;
    if (r.pLean >= 0.55) { s++; why.push("Grader chance >= 55%"); }
    if (r.pLean >= 0.60) { s++; why.push("Grader chance >= 60%"); }
    if (nn(r.edge) && r.edge >= 3) { s++; why.push("edge >= 3 pts"); }
    if (nn(r.edge) && r.edge >= 6) { s++; why.push("edge >= 6 pts"); }
    if (!nn(r.edge)) why.push("no market chance at this line");
    function cap(n, txt) { if (s > n) { s = n; } why.push(txt + " (max " + n + ")"); }
    if (nn(r.edge) && r.edge < 0) cap(2, "market prices the lean side higher");
    if (!r.hit || r.hit.l10.n < THIN_N) cap(2, "thin history");
    var fcAge = lastRun(r.scout) ? S.ageSeconds(lastRun(r.scout), now) : null;   // fc-confirm-1204: last run, not made time
    if ((fcAge !== null && fcAge > STALE_FC_S) || !r.fresh) cap(2, "stale inputs");
    if (r.scout.iv && nn(r.scout.iv[0]) && nn(r.scout.iv[1]) && (r.scout.iv[1] - r.scout.iv[0]) > WIDE_REL * Math.max(Math.abs(r.line), 1)) cap(3, "wide distribution");
    if (r.gap) cap(3, "model vs market gap");
    return {score: s, why: why, version: CONF_VERSION};
  }
  // cf-2 from the server + the time-dependent stale-input cap applied at render time (same rule as cf-1)
  function serverConf(X, r, now) {
    var s = X.c, why = (X.cw || []).slice();
    if (!r.lean) return {score: 1, why: why.length ? why : ["No lean"], version: X.v};
    var fcAge = lastRun(r.scout) ? S.ageSeconds(lastRun(r.scout), now) : null;   // fc-confirm-1204 (= cf-1)
    if ((fcAge !== null && fcAge > STALE_FC_S) || !r.fresh) { s = Math.min(s, 2); why.push("stale inputs (max 2)"); }
    return {score: s, why: why, version: X.v};
  }
  // PP_OPEN_LINK (2026-10-29): an Underdog quote's "ud" = Underdog's link to that line's market screen (server-built,
  // sent only when the switch is on; the page draws only the exact pattern). No pre-fill - the member taps Higher / Lower.
  var UD_LINK_RE = /^https:\/\/underdogfantasy\.onelink\.me\/vgwg\?af_force_deeplink=true&af_dp=underdogfantasy%3A%2F%2Fmarket-details%2F[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}(&af_web_dp=https%3A%2F%2Fapp\.underdogsports\.com%2Fpick-em%2Fhigher-lower%2Fall%2Ffeatured%3Fmatch_id%3D[0-9]{1,12}%26match_type%3DGame)?$/;
  // ONE board row for market m (decoded board row: m.ev set) and its offer q. ctx = {fc, view, now}
  // cw-1204 (sports/board_view.withhold_mark): a HELD quote whose estimate is unsupported carries q.x.wh - no classic page
  // prints its Grader chance (board / sheets / Compare via propRow, the player page via SportsRows.chanceWithheld)
  function chanceWithheld(q) { return !!(q && q.x && q.x.b && q.x.wh); }
  function propRow(m, q, ctx) {
    var now = ctx.now || Date.now(), sc = scoutAt(q, ctx.fc || {}), mkc = marketAt(m.mk, q);
    // server guards (sports/board_view.py vg-1 gate / sg-1 sanity): a held row shows its projection + chances only -
    // no lean, edge, gap flag, confidence or edge rank
    var held = sc ? (q.x && q.x.b ? q.x : (m.nv ? {b: "gate", t: m.nv} : null)) : null;
    var lg = leagueOf(m), lean = held ? null : leanOf(sc, q.l, lg);
    var r = {key: m.k, pid: m.pid, player: m.n, team: m.tm, pos: m.pos, ro: m.ro, stat: m.st, event: m.e,
             start: m.ev && m.ev.start_utc, line: q.l, book: q.p, rid: q.r, offered: q.o, scout: sc, lean: lean,
             pLean: null, market: mkc, mLean: null, edge: null, gapPts: null, gap: false,
             fresh: S.fresh(q.t, now), seenAt: q.t, hit: hitAt(ctx.view, m.k, q.l), version: VERSION,
             held: held ? held.t : null, heldCode: held ? held.b : null};
    // cw-1204 (sports/board_view.withhold_mark): a held quote whose estimate is unsupported carries q.x.wh - its Grader
    // chance is printed nowhere (board, sheets, Compare read r.scout / r.shown); the projection stays
    if (held && chanceWithheld(q) && sc) {
      sc = r.scout = {po: null, pu: null, pp: null, mu: sc.mu, iv: sc.iv, model: sc.model, fid: sc.fid, at: sc.at, via: sc.via,
                      vs: sc.vs, srcLine: sc.srcLine, withheld: q.x.wh};
      r.chanceWithheld = true;
    }
    if (q.p === "underdog" && typeof q.ud === "string" && UD_LINK_RE.test(q.ud)) r.ud = q.ud;
    if (q.v) r.variant = q.v;   // bug #49: the quote's variant, so SportsCompare.rowButton's guard runs on the board table too
    // owner 2026-11-06 (cap-2): a line that lists one side is labelled by it and never graded (the server sends no
    // forecast for it; nothing here reads one either)
    if (q.v === "one_sided") {
      r.oneSided = q.o && q.o[0] ? "Over only" : "Under only";
      r.scout = sc = null; r.lean = lean = null; held = null; r.held = null; r.heldCode = null;
    }
    // SPORTS_MARKET_FALLBACK (snapshot mk.fb, display only): the books' own readings at this exact line when none passed
    // the frozen 15-minute rule. Shown in the Market cell as a stale fallback; never a lean, edge, gap or sort input.
    var fb = fallbackAt(m.mk, q);
    r.marketFallback = !mkc && fb && fb.n > 0 && nn(fb.po) && fb.l === q.l ? fb : null;
    // ml-1204: a fallback whose oldest price is past the po-1204 30-minute limit (or of unknown age) is not shown (display only)
    if (r.marketFallback && !S.oldLabels() && !(nn(fb.age) && fb.age <= S.KALSHI_MAX_S)) r.marketFallback = null;
    if (sc && lean) { var cs0 = sideChances(sc, lg); r.pLean = lean === "over" ? cs0.po : cs0.pu; }   // pb-2: the printed basis
    if (sc && !held && pushCond(lg, sc)) r.pushP = sc.pp;          // pb-2: this row prints chances excluding pushes
    if (sc && mkc && !held) {
      // NBA whole line: model and market both conditional on no push (never a mixed basis); else as given
      var cs = sideChances(sc, lg), pc = r.pushCond = pushCond(lg, sc), ms = mkc.po + mkc.pu,
          mo = pc && ms > 0 ? mkc.po / ms : mkc.po, mu = pc && ms > 0 ? mkc.pu / ms : mkc.pu;
      r.gapPts = 100 * (cs.po - mo);
      r.gap = Math.abs(r.gapPts) >= GAP_PTS - 1e-9;
      if (lean) {
        var mSide = lean === "over" ? mo : mu, e = 100 * ((lean === "over" ? cs.po : cs.pu) - mSide);
        // the Market cell prints the side on the Grader cell's basis (pb-2: both excluding pushes), so Grader - Market = edge
        var mShown = mSide;
        if (e > 1e-9) { r.mLean = mShown; r.edge = e; }
        else if (N4_SPLIT_LEAGUES.indexOf(lg) >= 0) { r.mLean = mShown; r.edge = e; r.posEdge = false; }   // n4s-1: side kept
        else { r.noLean = {side: lean, edge: e, why: "market prices this side higher"}; r.lean = lean = null; r.pLean = null; }
      }
    }
    var X = sc && q.x && !held && q.x.v === "cf-2" ? q.x : null;
    if (X) {                                // server row signal (sports/board_view.py cf-2): the page only renders it
      r.lean = lean = X.ln || null;
      if (lean) r.noLean = null;            // the server kept this side (n4s-1: a side with no positive edge stays a Lean)
      r.pLean = nn(X.pd) ? X.pd : nn(X.pl) ? X.pl : null;      // pb-2: the displayed chance (x.pd on an excl_push row)
      r.posEdge = X.pe === true || X.pe === false ? X.pe : null;   // n4s-1: false = no positive edge (Lean, 0U, no slip leg)
      r.pushBasis = X.pb === true;          // pb-1: side / letter only on the no-push basis (0U, no slip leg)
      r.gradeOnly = typeof X.ga === "string" && X.ga !== "";   // ga-1: an opened letter (0U, no slip leg)
      // pb-2: the row's ONE basis is the server's x.pbasis. "excl_push" (NBA whole line, x.pp the push chance): the Grader
      // cell, the lean chance and the market side all print excluding pushes, so Grader - Market = edge (x.e); a board built
      // before pb-2 (x.pp without x.pbasis) prints as given. Else the market chance as given (main).
      var mks = mkc ? mkc.po + mkc.pu : 0, xpp = nn(X.pp) && X.pp > 0 && X.pp < 1 ? X.pp : null;
      var excl = X.pbasis === "excl_push" && xpp !== null, mpc = !!(mkc && excl && mks > 0);
      r.pushCond = xpp !== null;
      r.pushP = excl ? xpp : null;
      if (!excl && lean && sc) r.pLean = nn(X.pl) ? X.pl : null;
      r.mLean = lean && mkc ? (lean === "over" ? (mpc ? mkc.po / mks : mkc.po) : (mpc ? mkc.pu / mks : mkc.pu)) : null;
      r.edge = nn(X.e) ? X.e : null;
      r.sortKey = nn(X.s) ? X.s : null;
      r.gapPts = nn(X.g) ? X.g : r.gapPts;
      r.gap = nn(r.gapPts) && Math.abs(r.gapPts) >= GAP_PTS - 1e-9;
      // rg-1 research grade: the server's letter for this lean (sports/board_view.quote_x), never computed here
      r.grade = lean && X.gr ? X.gr : null;
      r.gradeWhy = X.mw || null;           // mvlean-1 (default off): why a Lean sits in a letter band (tooltip)
      r.notValidated = X.nv || null;       // failed-gate market (NFL): lean + grade only, no edge / confidence / rank
      if (r.notValidated) { r.edge = null; r.sortKey = null; r.gapPts = null; r.gap = false; r.mLean = null; }
    }
    r.leanOffered = lean ? !!(q.o && q.o[lean === "over" ? 0 : 1]) : null;
    // pb-2: the chances every surface PRINTS for this row (board Grader cell, sheets, Compare): excluding pushes on an
    // excl_push row (r.pushP = the push chance, printed beside them), else the row's chances as given. r.scout keeps the raw.
    r.shown = !r.scout || r.chanceWithheld ? null : nn(r.pushP) ? {po: sc.po / (1 - r.pushP), pu: sc.pu / (1 - r.pushP), pp: r.pushP, basis: "excl_push"}
      : {po: sc.po, pu: sc.pu, pp: sc.pp, basis: "incl_push"};
    r.conf = held || r.notValidated || r.oneSided ? null : X ? serverConf(X, r, now) : confidence(r, now);
    return r;
  }
  // the one lean rule for a Grader chance + market chance pair (surfaces without a board row: slips, sheets)
  function leanWithMarket(sc, line, mkc, lg) {
    var l = leanOf(sc, line, lg);
    if (!l || !mkc || !nn(mkc.po) || !nn(mkc.pu)) return l;
    var cs = sideChances(sc, lg), pc = pushCond(lg, sc), ms = mkc.po + mkc.pu;
    var mo = pc && ms > 0 ? mkc.po / ms : mkc.po, mu = pc && ms > 0 ? mkc.pu / ms : mkc.pu;
    return 100 * ((l === "over" ? cs.po : cs.pu) - (l === "over" ? mo : mu)) > 1e-9 ? l : null;
  }
  function hitRate(r) {                                           // lean side (Over when no lean), over decided games
    if (!r.hit || !r.hit.l10.n) return null;
    var h = r.hit.l10, side = r.lean === "under" ? h.u : h.o;
    return side / h.n;
  }
  // the offer a board row shows: the member's preferred book, else pick'em boards, else the snapshot's order
  function primaryQuote(m, pref, now) {
    var qs = (m.q || []).filter(function (q) { return S.quoteShown(q, now); });
    var ks = (m.kn || []).filter(function (q) { return S.quoteShown(q, now); });
    var all = qs.concat(ks);
    if (!all.length) return null;
    if (pref) { var p = all.filter(function (q) { return q.p === pref; })[0]; if (p) return p; }
    for (var i = 0; i < PICKEM_ORDER.length; i++) {
      var x = qs.filter(function (q) { return q.p === PICKEM_ORDER[i]; })[0]; if (x) return x;
    }
    return qs[0] || ks[0];
  }
  function started(m, now) {                                      // 'fresh' agent's flag when present, else the clock
    var ev = m.ev || {};
    if (ev.started === true || m.started === true) return true;
    if (ev.status && /in_progress|final|post|live/.test(ev.status)) return true;
    return !!(ev.start_utc && Date.parse(ev.start_utc) <= (now || Date.now()));
  }
  var SORTS = {
    // cf-2 sort key when the server sent one (single-source / > 15-pt-gap rows never above multi-source rows)
    edge: {label: "Edge", dir: -1, val: function (r) { return r.held ? null : nn(r.sortKey) ? r.sortKey : nn(r.edge) ? r.edge : null; }},
    scout: {label: "Grader chance", dir: -1, val: function (r) { return nn(r.pLean) ? r.pLean : null; }},
    // no-hitrate-1210: the label says Grader's side, so a row with no lean has no value here and sorts last (cmp: nulls
    // always last); leaned rows keep hitRate's key. hitRate itself (Over when no lean) stays for the sheets' plain L10 column.
    l10: {label: "L10 % on Grader's side", dir: -1, val: function (r) { return r.lean === "over" || r.lean === "under" ? hitRate(r) : null; }},
    start: {label: "Start time", dir: 1, val: function (r) { return r.start ? Date.parse(r.start) : null; }},
    player: {label: "Player", dir: 1, val: function (r) { return (r.player || "").toLowerCase(); }}
  };
  function cmp(key, dir) {                                        // nulls always last; ties by player, stat, line
    var s = SORTS[key] || SORTS.edge, d = dir || s.dir;
    return function (a, b) {
      var x = s.val(a), y = s.val(b);
      if (x === null && y !== null) return 1;
      if (y === null && x !== null) return -1;
      if (x !== null && y !== null && x !== y) return (x < y ? -1 : 1) * d;
      return (a.player < b.player ? -1 : a.player > b.player ? 1 : 0) || (a.stat < b.stat ? -1 : a.stat > b.stat ? 1 : 0) || (a.line - b.line);
    };
  }
  // a board with no edge at all (every market held by its gate) has nothing to rank on: soonest games first. The sort
  // IN EFFECT is what the header arrow / aria-sort and the phone "Sort by" select show (audit P2, 2026-11-04: an Edge
  // arrow over a start-time order was a misleading indicator); the saved preference stays "edge" and resumes when an
  // edge appears.
  function effectiveSort(rows, key) {
    var k = SORTS[key] ? key : "edge";
    return k === "edge" && !rows.some(function (r) { return SORTS.edge.val(r) !== null; }) ? "start" : k;
  }
  function sortRows(rows, key, dir) {
    var useKey = effectiveSort(rows, key);
    return rows.slice().sort(cmp(useKey, useKey === key ? dir : null));
  }
  // group a player's props (same player + game): groups ordered by their best row under the sort, rows inside too
  function groupRows(rows, key, dir) {
    var sorted = sortRows(rows, key, dir), by = {}, order = [];
    sorted.forEach(function (r) {
      var g = r.pid + "|" + r.event;
      if (!by[g]) { by[g] = {id: g, pid: r.pid, player: r.player, team: r.team, event: r.event, start: r.start, rows: []}; order.push(g); }
      by[g].rows.push(r);
    });
    return order.map(function (g) { return by[g]; });
  }
  function edgeText(e) { return nn(e) ? (e > 0 ? "+" : e < 0 ? "−" : "") + Math.abs(e).toFixed(1) : "—"; }
  function hitText(h) { return h && h.n ? "↑" + h.o + " ↓" + h.u + (h.p ? " ·" + h.p + "P" : "") : "—"; }
  function seasonLabel(s, lg) {                                   // NBA 2027 -> "2026-27"; NFL keeps its year
    if (!s) return "";
    return lg === "nba" ? (s - 1) + "-" + String(s).slice(2) : String(s);
  }
  function espnId(id) { var m = /:espn:(\d+)$/.exec(id || ""); return m ? m[1] : null; }
  function headshotUrl(lg, pid) { var id = espnId(pid); return id ? "https://a.espncdn.com/i/headshots/" + lg + "/players/full/" + id + ".png" : null; }
  function logoUrl(lg, abbr) { return abbr && /^[A-Za-z]{2,4}$/.test(abbr) ? "https://a.espncdn.com/i/teamlogos/" + lg + "/500/" + abbr.toLowerCase() + ".png" : null; }

  var api = {VERSION: VERSION, CONF_VERSION: CONF_VERSION, GAP_PTS: GAP_PTS, scoutAt: scoutAt, marketAt: marketAt,
             leanOf: leanOf, sideChances: sideChances, noStakeKind: noStakeKind, NO_STAKE_TEXT: NO_STAKE_TEXT, CHANCE_EXCL_LABEL: CHANCE_EXCL_LABEL, graderChances: graderChances, leanWithMarket: leanWithMarket, chanceWithheld: chanceWithheld, hitAt: hitAt, confidence: confidence, propRow: propRow, hitRate: hitRate,
             primaryQuote: primaryQuote, started: started, SORTS: SORTS, sortRows: sortRows, effectiveSort: effectiveSort, groupRows: groupRows,
             edgeText: edgeText, hitText: hitText, seasonLabel: seasonLabel, headshotUrl: headshotUrl, logoUrl: logoUrl,
             espnId: espnId, boardForecast: boardForecast, starterMarkets: starterMarkets};
  if (typeof module !== "undefined" && module.exports) { module.exports = api; return; }
  root.SportsRows = api;

  // ------------------------------------------------------------------------------------------------- DOM
  var LS = "scout.sports.board.v1";
  function prefs() { try { return JSON.parse(localStorage.getItem(LS) || "{}") || {}; } catch (e) { return {}; } }
  function setPref(k, v) { try { var p = prefs(); p[k] = v; localStorage.setItem(LS, JSON.stringify(p)); } catch (e) {} }
  function esc(s) {
    return String(s === null || s === undefined ? "" : s).replace(/[&<>"']/g, function (c) {
      return {"&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;"}[c];
    });
  }
  function img(url, alt, cls, fallback) {                          // lazy, sized, alt text, initials fallback on error
    var fb = '<span class="' + cls + ' sw-tb-fb" aria-hidden="true">' + esc(fallback) + "</span>";
    if (!url) return fb;
    return '<img class="' + cls + '" src="' + esc(url) + '" alt="' + esc(alt) + '" width="32" height="32" loading="lazy" decoding="async" referrerpolicy="no-referrer" ' +
      'onerror="this.replaceWith(Object.assign(document.createElement(\'span\'),{className:\'' + cls + ' sw-tb-fb\',textContent:\'' + esc(fallback).replace(/'/g, "") + '\'}))">';
  }
  function initials(n) { return (n || "").split(" ").map(function (x) { return x[0] || ""; }).slice(0, 2).join(""); }
  function teamAbbrOf(m, B) {                                      // the player's ESPN team abbreviation via his team id
    var ev = m.ev || {}, t = [ev.home, ev.away].filter(function (x) { return x && x.team_id && x.team_id === m.tid; })[0];
    if (t) return t.abbr;
    var L = root.SportsLabels, want = m.tm && L ? L.teamTag(m.tm, (m.k || "").indexOf("nfl") === 0 ? "nfl" : "nba") : null;
    t = want ? [ev.home, ev.away].filter(function (x) { return x && x.abbr && L.teamTag(x.abbr, (x.team_id || "").slice(0, 3)) === want; })[0] : null;
    return t ? t.abbr : null;                                       // N9: matched by code when the team id is missing
  }
  function teamTagOf(m, lg) {                                      // N9: the one displayed code (UTA, never UTAH)
    var L = root.SportsLabels, ab = teamAbbrOf(m) || m.tm;
    return ab ? (L ? L.teamTag(ab, lg) : ab) : "";
  }

  /* opts: {lg, B (board with markets/fc/view/stats), rows: filtered markets, href(m, q), bookName, now}
     -> html string; bind(container, opts, redraw) wires sorting / expanders. */
  function build(opts) {
    var now = opts.now || Date.now(), B = opts.B, out = [];
    opts.rows.forEach(function (m) {
      var q = primaryQuote(m, opts.pref, now);
      if (!q) return;
      var r = propRow(m, q, {fc: B.fc, view: B.view, now: now});
      r.m = m; r.q = q;
      r.nBooks = (m.q || []).concat(m.kn || []).filter(function (x) { return S.quoteShown(x, now); }).length;
      out.push(r);
    });
    return out;
  }
  function th(key, label, st, extraCls) {
    var on = st.sort === key, dir = on ? (st.dir || SORTS[key].dir) : null;
    return '<th scope="col" class="' + (extraCls || "") + '"' + (on ? ' aria-sort="' + (dir > 0 ? "ascending" : "descending") + '"' : "") +
      '><button type="button" class="sw-tb-sort" data-tsort="' + key + '">' + esc(label) + (on ? ' <span aria-hidden="true">' + (dir > 0 ? "▲" : "▼") + "</span>" : "") + "</button></th>";
  }
  function leanBadge(r) {
    if (r.oneSided) return '<span class="sw-tb-lean none" data-onesided>' + esc(r.oneSided) + "</span>";
    if (!r.scout) return '<span class="sw-tb-lean none">No Grader chance</span>';
    if (r.held) return '<span class="sw-tb-lean none sw-tb-held" data-held="' + esc(r.heldCode) + '">' + esc(r.held) + "</span>";
    if (!r.lean) return '<span class="sw-tb-lean none"' + (r.noLean ? ' data-nolean="' + r.noLean.side + '" title="Grader favours ' + (r.noLean.side === "over" ? "Over" : "Under") + " but the market prices it higher (" + edgeText(r.noLean.edge) + ' pts)"' : "") + ">No lean</span>";
    var Lb = root.SportsLabels;
    // Codex decision 4 (2026-12-03): no letter on a side this book does not offer - the side word and "not offered here" only
    if (r.grade && Lb && r.leanOffered !== false) return '<span class="sw-tb-lean ' + r.lean + '" data-lean="' + r.lean + '">' + Lb.gradeHtml(r.grade, r.lean, r.notValidated, r.gradeWhy) + "</span>" +
      noStakeNote(r);
    return '<span class="sw-tb-lean ' + r.lean + '" data-lean="' + r.lean + '">' + (r.lean === "over" ? "Over" : "Under") + "</span>" +
      (r.leanOffered === false ? '<span class="sw-tb-note">not offered here</span>' : "");
  }
  // pb-2: the Grader cell's O / U on the row's basis - excluding pushes on an excl_push row, labelled, the push chance beside
  function graderChances(r, sc) {
    if (r.chanceWithheld) return '<span class="sw-tb-note" data-withheld="cw-1204" title="Grader shows no chance on this line">—</span>';
    if (!nn(r.pushP) || !r.shown) return '<span class="sw-p over">O ' + S.pct0(sc.po) + '</span> <span class="sw-p under">U ' + S.pct0(sc.pu) + "</span>";
    var t = CHANCE_EXCL_LABEL + " · push " + S.pct0(r.pushP);
    return '<span class="sw-p over" title="' + esc(t) + '" data-basis="excl_push">O ' + S.pct0(r.shown.po) + '</span> <span class="sw-p under" title="' + esc(t) + '" data-basis="excl_push">U ' + S.pct0(r.shown.pu) + "</span>" +
      '<span class="sw-tb-note" data-push="' + r.pushP + '">' + esc(CHANCE_EXCL_LABEL) + " · push " + S.pct0(r.pushP) + "</span>";
  }
  function noStakeKind(r) { return r.gradeOnly ? "grade_only" : r.posEdge === false ? "no_edge" : r.pushBasis ? "push_basis" : null; }
  function noStakeNote(r) {
    var k = noStakeKind(r);
    return k ? '<span class="sw-tb-note" data-nostake="' + k + '" title="' + esc(NO_STAKE_TEXT[k]) + '">No stake</span>' : "";
  }
  // ml-1204 (sports/member_labels.py): a line last observed more than 15 min ago carries its plain age, never a hedge label;
  // the confidence cap that reads r.fresh is unchanged.
  function staleLineNote(r) {
    if (S.oldLabels()) return /* ml-1204 legacy */'<span class="sw-tb-note warn">not re-confirmed</span>'/* /ml-1204 legacy */;
    return r.seenAt ? '<span class="sw-tb-note">checked ' + esc(S.age(r.seenAt)) + "</span>" : "";
  }
  function rowHtml(r, opts, extra) {
    var sc = r.scout, mk = r.market, B = opts.B, lg = opts.lg;
    var stat = (B.stats && B.stats[r.stat]) || r.stat;
    var h = r.hit, seasons = h && h.seasons && h.seasons.length > 1 ? h.seasons.map(function (s) { return seasonLabel(s, lg); }).join(" + ") : "";
    return '<tr class="sw-tb-row' + (extra || "") + '" data-key="' + esc(r.key) + '" data-rid="' + esc(r.rid) + '">' +
      '<td class="sw-tb-stat" data-label="Stat"><a href="' + esc(opts.href(r.m, r.q)) + '">' + esc(stat) + "</a>" + (root.SportsCompare ? root.SportsCompare.rowButton(r) : "") + "</td>" +   // HOOK (compare)
      '<td class="sw-tb-line num" data-label="Line"><b>' + S.line(r.line) + '</b> <span class="sw-tb-book">' + esc(opts.bookName(r.book)) + "</span>" +
        (r.ud ? ' <a class="sw-tb-note sw-udopen" href="' + esc(r.ud) + '" target="_blank" rel="noopener noreferrer">Open in Underdog</a>' : "") +
        (r.nBooks > 1 ? '<span class="sw-tb-note">' + r.nBooks + " books</span>" : "") + (!r.fresh ? staleLineNote(r) : "") + "</td>" +
      '<td class="sw-tb-leanc" data-label="Lean">' + leanBadge(r) + (r.gap ? '<span class="sw-tb-gap" title="Grader and the market differ by ' + Math.abs(r.gapPts).toFixed(1) + ' points at this line' + (r.pushCond ? " excluding pushes" : "") + '">Model vs market gap</span>' : "") + "</td>" +
      '<td class="sw-tb-scout num" data-label="Grader">' + (sc ? '<span class="sw-tb-mu"' + (sc.via === "forecast" ? ' data-fc="' + esc(sc.fid) + '" data-fcside="mean"' : "") + ">" + (sc.mu !== null ? S.num(sc.mu, 1) : "—") + "</span> " +
        graderChances(r, sc) : "—") + "</td>" +
      '<td class="sw-tb-mkt num" data-label="Market">' + (mk ? '<span title="Market estimate, ' + mk.n + (mk.n === 1 ? " book" : " books") + ' at this line' + (nn(r.pushP) && r.lean ? ", excluding pushes" : "") + '">' + (r.lean ? (r.lean === "over" ? "O " : "U ") + S.pct0(r.mLean) : "O " + S.pct0(mk.po)) + "</span>" :
        r.marketFallback ? '<span class="sw-tb-note warn" data-fallback="' + r.marketFallback.n + '" title="Books fallback (display only): ' + r.marketFallback.n + (r.marketFallback.n === 1 ? " book" : " books") + " priced this line but none passed the 15-minute rule" + (nn(r.marketFallback.age) ? ", oldest " + Math.round(r.marketFallback.age / 60) + " min" : "") + '. Not used for lean or edge.">O ' + S.pct0(r.marketFallback.po) + '<span class="sw-tb-note">older book prices</span></span>' : "—") + "</td>" +
      '<td class="sw-tb-edge num' + (nn(r.edge) ? (r.edge > 0 ? " pos" : r.edge < 0 ? " neg" : "") : "") + '" data-label="Edge (pts)"' + (r.pushCond && nn(r.edge) ? ' title="Both chances exclude pushes"' : "") + ' data-edge="' + (nn(r.edge) ? r.edge.toFixed(4) : "") + '">' + edgeText(r.edge) + "</td>" +
      '<td class="sw-tb-hit num" data-label="L10" data-hit="' + (h ? [h.l10.o, h.l10.u, h.l10.p, h.l10.n].join(",") : "") + '"' + (seasons ? ' title="Last 10 span ' + esc(seasons) + '"' : "") + ">" + hitText(h && h.l10) + (seasons ? '<span class="sw-tb-note">' + esc(seasons) + "</span>" : "") + "</td>" +
      '<td class="sw-tb-hit5 num" data-label="L5">' + hitText(h && h.l5) + "</td>" +
      '<td class="sw-tb-conf num" data-label="Confidence">' + (r.conf ? '<span class="sw-tb-confn" title="' + esc(r.conf.why.join("; ")) + '">' + r.conf.score + '<span class="sw-faint">/5</span></span> <span class="sw-tb-research">Research</span>' : "—") + "</td></tr>";
  }
  function html(opts, st) {
    var rows = build(opts), eff = effectiveSort(rows, st.sort), groups = groupRows(rows, st.sort, st.dir), lg = opts.lg;
    st.effective = eff;                                           // read by sortBar() (drawn after the table)
    var hs = {sort: eff, dir: eff === st.sort ? st.dir : null};  // header state = the sort in effect, not the saved key
    if (!groups.length) return "";
    var shown = groups.slice(0, opts.limit || groups.length);
    var body = shown.map(function (g) {
      var first = g.rows[0], m = first.m, ab = teamAbbrOf(m, opts.B), open = !!(st.open && st.open[g.id]), more = g.rows.length - 1;
      var gid = "sw-tbg-" + g.id.replace(/[^A-Za-z0-9]/g, "_");
      var who = '<th scope="rowgroup" class="sw-tb-player" rowspan="' + (open ? g.rows.length : 1) + '"><div class="sw-tb-who">' +
        img(headshotUrl(lg, g.pid), g.player + " headshot", "sw-tb-head", initials(g.player)) +
        '<div><a class="sw-tb-name" href="' + esc(opts.href(m, null)) + '">' + esc(g.player) + "</a>" +
        '<div class="sw-tb-sub">' + (ab ? img(logoUrl(lg, ab), ab + " logo", "sw-tb-logo", "") : "") + esc([teamTagOf(m, lg), m.ro || m.pos].filter(Boolean).join(" · ")) + " · " +
        '<a href="#/game/' + encodeURIComponent(m.e) + '">' + esc(m.matchup || "") + "</a> · " + esc(S.localTime(g.start, {weekday: "short", hour: "numeric", minute: "2-digit"})) + "</div>" +
        (more ? '<button type="button" class="sw-tb-exp" data-tgroup="' + esc(g.id) + '" aria-expanded="' + open + '" aria-controls="' + gid + '">' + (open ? "Hide other stats" : "+" + more + (more === 1 ? " more stat" : " more stats")) + "</button>" : "") +
        "</div></div></th>";
      var first_ = rowHtml(first, opts, " sw-tb-first").replace("<tr", "<tr").replace(/(<tr[^>]*>)/, "$1" + who);
      var rest = g.rows.slice(1).map(function (r) { return rowHtml(r, opts, " sw-tb-sub-row").replace(/(<tr[^>]*)>/, "$1" + (open ? "" : " hidden") + ">"); }).join("");
      return '<tbody class="sw-tb-group" id="' + gid + '" data-group="' + esc(g.id) + '">' + first_ + rest + "</tbody>";
    }).join("");
    return '<div class="sw-tb-wrap">' + (eff !== st.sort ? '<p class="sw-small sw-tb-sortnote" role="status" data-sort-effective="' + eff + '">No edge on this board: sorted by start time, soonest first.</p>' : "") +
      '<table class="sw-tb" aria-label="Prop board"><caption class="sw-sr">Prop board: one row per player, other stats expand. Edge is in probability points, not expected value.</caption><thead><tr>' +
      th("player", "Player", hs, "sw-tb-player-h") + '<th scope="col">Stat</th><th scope="col" class="num">Line · book</th><th scope="col">Lean</th>' +
      th("scout", "Grader", hs, "num") + '<th scope="col" class="num">Market</th>' + th("edge", "Edge (pts)", hs, "num") + th("l10", "L10", hs, "num") +
      '<th scope="col" class="num">L5</th><th scope="col" class="num">Conf.</th></tr></thead>' + body + "</table></div>" +
      (groups.length > shown.length ? '<p style="text-align:center"><button type="button" class="sw-btn" id="sw-tb-more">Show ' + Math.min(opts.page || 60, groups.length - shown.length) + " more players (" + (groups.length - shown.length) + " left)</button></p>" : "");
  }
  function sortBar(st) {                                          // phones: the header is hidden, so sorting is a select
    var cur = st.effective || st.sort;                            // the sort in effect (html() sets st.effective)
    return '<div class="sw-field sw-tb-sortbar"><label for="sw-tb-sortsel">Sort by</label><select id="sw-tb-sortsel">' +
      Object.keys(SORTS).map(function (k) { return '<option value="' + k + '"' + (cur === k ? " selected" : "") + ">" + esc(SORTS[k].label) + "</option>"; }).join("") + "</select>" +
      (st.effective && st.effective !== st.sort ? '<span class="sw-small sw-tb-sortnote">No edge on this board: start time</span>' : "") + "</div>";
  }
  function state() {
    var p = prefs();
    return {view: p.view === "cards" ? "cards" : "table", sort: SORTS[p.sort] ? p.sort : "edge", dir: p.dir === 1 || p.dir === -1 ? p.dir : null, open: {}};
  }
  function bind(el, st, redraw) {
    el.addEventListener("click", function (e) {
      var s = e.target.closest("[data-tsort]"), g = e.target.closest("[data-tgroup]");
      if (s) {
        var k = s.getAttribute("data-tsort");
        if (st.sort === k) st.dir = -((st.dir || SORTS[k].dir)); else { st.sort = k; st.dir = null; }
        setPref("sort", st.sort); setPref("dir", st.dir); redraw(function () { var b = el.querySelector('[data-tsort="' + k + '"]'); if (b) b.focus(); });
      } else if (g) {
        var id = g.getAttribute("data-tgroup"); st.open[id] = !st.open[id];
        redraw(function () { var b = el.querySelector('[data-tgroup="' + CSS.escape(id) + '"]'); if (b) b.focus(); });
      }
    });
    el.addEventListener("change", function (e) {
      if (e.target.id === "sw-tb-sortsel") { st.sort = e.target.value; st.dir = null; setPref("sort", st.sort); setPref("dir", null); redraw(function () { var x = document.getElementById("sw-tb-sortsel"); if (x) x.focus(); }); }
    });
  }
  function viewToggle(st) {
    return '<div class="sw-seg sw-tb-view" role="group" aria-label="Board view"><button type="button" data-tview="table" aria-pressed="' + (st.view === "table") + '">Table</button><button type="button" data-tview="cards" aria-pressed="' + (st.view === "cards") + '">Cards</button></div>';
  }
  function setView(v) { setPref("view", v === "cards" ? "cards" : "table"); }
  root.SportsTable = {html: html, build: build, bind: bind, state: state, sortBar: sortBar, viewToggle: viewToggle, setView: setView, img: img, initials: initials, teamAbbrOf: teamAbbrOf, teamTagOf: teamTagOf};
})(this);
