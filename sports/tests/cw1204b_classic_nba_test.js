// cw-1204b classic SPORTS_UI pages on NBA (round 2, 2026-12-04): every held NBA quote carries q.x.wh = "cw-1204b" - also an
// hs-1 held side (x.hs) on a WHOLE line (push mass, excl-push basis) and an rg-1203 role hold - and the board table, sheets
// and Compare print no Grader chance for it; an unheld NBA quote keeps its chances.
// node sports/tests/cw1204b_classic_nba_test.js <abs web/sports>. Every name / number here is a TEST FIXTURE.
const dir = process.argv[2];
global.SportsStats = require(dir + "/stats.js");
global.SportsLabels = require(dir + "/labels.js");
const T = require(dir + "/table.js");
global.SportsRows = T;
const SH = require(dir + "/sheets.js");
const C = require(dir + "/compare.js");
function ok(c, m) { if (!c) { console.error("FAIL " + m); process.exit(1); } }

const now = Date.now(), t = new Date(now).toISOString();
const fc = {f1: {id: "f1", m: "sm-1", po: 0.10, pu: 0.84, pp: 0.06, mu: 14.2, at: t}};
const m = {k: "e1|p1|points|full_game", e: "e1", pid: "p1", n: "Bench Guard", st: "points", ev: {start_utc: "2099-01-01T00:00:00Z"}};
const CAP = "Held: priced far from even", ROLE = "Held: the line is more than double the projection";
const held = [
  {r: "r1", p: "betrivers", l: 24, v: "standard", o: [1, 1], t: t, g: 0, f: "f1", x: {b: "cap", t: CAP, v: "cap-3", hs: "under", wh: "cw-1204b"}},
  {r: "r2", p: "prizepicks", l: 24.5, v: "standard", o: [1, 1], t: t, g: 0, f: "f1", x: {b: "role_low", t: ROLE, v: "rg-1203", hs: "under", wh: "cw-1204b"}},
  {r: "r3", p: "underdog", l: 23.5, v: "standard", o: [1, 1], t: t, g: 0, f: "f1", x: {b: "l10_contra", t: "Held: last-10 results contradict the lean", v: "sg-2", wh: "cw-1204b"}}];
const free = {r: "r4", p: "fanduel", l: 13.5, v: "standard", o: [1, 1], t: t, g: 0, f: "f1", x: {v: "cf-2", ln: "under", pl: 0.84, e: 0, s: 0, gr: null, c: 1}};

held.forEach(function (q) {
  ok(T.chanceWithheld(q) === true, "predicate " + q.r);
  const r = T.propRow(m, q, {fc: fc, view: {}, now: now});
  ok(r.chanceWithheld === true && r.held === q.x.t && r.heldCode === q.x.b, "held row keeps the hold " + JSON.stringify(r));
  ok(r.scout.po === null && r.scout.pu === null && r.scout.pp === null && r.scout.mu === 14.2, "chances cleared " + JSON.stringify(r.scout));
  ok(r.shown === null && !r.lean && r.pLean === null, "no basis / side " + JSON.stringify(r));
  const html = T.graderChances(r, r.scout);
  ok(html.indexOf("%") < 0 && html.indexOf("NaN") < 0 && html.indexOf("null") < 0, "board cell " + q.r + ": " + html);
  const p = C.printed(r);
  ok(p && p.po === null && p.pu === null, "Compare printed " + q.r + " " + JSON.stringify(p));
  const s = C.sideBySide([r])[0];
  ok(s.po === null && s.pu === null, "Compare side-by-side " + q.r + " " + JSON.stringify(s));
});
const D = {league: "nba", events: {e1: {s: "2099-01-01T00:00:00Z", a: "BOS", h: "NYK"}}, fc: fc, view: {},
           markets: [{k: m.k, e: "e1", pid: "p1", n: "Bench Guard", st: "points", sl: "Points", q: held.concat([free])}]};
const rows = SH.buildRows(D, now);
ok(rows.length === 4, "four sheet rows " + rows.length);
rows.forEach(function (row) {
  const isFree = row.rid === "r4" || (row.book === "fanduel");
  ["over", "under"].forEach(function (s) {
    const c = SH.chanceCell(row, s);
    if (isFree) ok(c.p !== null && c.txt.indexOf("%") > 0, "unheld sheet " + s + " keeps its chance " + JSON.stringify(c));
    else ok(c.p === null && c.txt === "—", "held sheet " + s + " prints no chance " + JSON.stringify(c));
  });
});
const rf = T.propRow(m, free, {fc: fc, view: {}, now: now});
ok(!rf.chanceWithheld && rf.scout.pu === 0.84, "unheld NBA quote keeps its chances " + JSON.stringify(rf.scout));
const bl = C.bookLines({k: m.k, e: "e1", pid: "p1", n: "Bench Guard", st: "points", ev: m.ev, q: held.concat([free])}, {fc: fc, view: {}, now: now});
const lines = (bl.lines || bl).filter ? (bl.lines || bl) : [];
lines.forEach(function (x) {
  if (x.rid === "r4") ok(x.pu === 0.84, "book lines: unheld keeps " + JSON.stringify(x));
  else ok(x.po === null && x.pu === null, "book lines: held " + x.rid + " has no chance " + JSON.stringify(x));
});
ok(lines.some(function (x) { return x.rid !== "r4"; }), "a held book line is listed " + JSON.stringify(lines.map(function (x) { return x.rid; })));
// review 2026-12-04: an av-1 (ruled out) player's alternate with no forecast of its own - the sheet gives it a line read (lr)
// from the market's distribution; guard_row now marks its av-1 hold, so the classic board / sheet print no chance for it
const avq = {r: "r5", p: "prizepicks", l: 20.5, v: "goblin", o: [1, 0], t: t, g: 0,
             lr: {f: "f1", ln: 14.5, po: 0.12, pu: 0.88, pp: 0, via: "pmf"}, x: {b: "av_out", t: "Ruled out", v: "av-1", wh: "cw-1204b"}};
ok(T.chanceWithheld(avq) === true, "av-1 predicate");
const ra = T.propRow(m, avq, {fc: fc, view: {}, now: now});
ok(ra.chanceWithheld === true && ra.held === "Ruled out", "av-1 row keeps its hold " + JSON.stringify(ra));
ok(ra.scout === null || (ra.scout.po === null && ra.scout.pu === null), "av-1 chances cleared " + JSON.stringify(ra.scout));
const ah = T.graderChances(ra, ra.scout);
ok(String(ah).indexOf("%") < 0 && String(ah).indexOf("NaN") < 0, "av-1 board cell " + ah);
const DA = {league: "nba", events: D.events, fc: fc, view: {},
            markets: [{k: m.k, e: "e1", pid: "p1", n: "Bench Guard", st: "points", sl: "Points", q: [avq]}]};
const ar = SH.buildRows(DA, now);
ok(ar.length === 1, "one av-1 sheet row " + ar.length);
ar.forEach(function (row) {
  ["over", "under"].forEach(function (s) {
    const c = SH.chanceCell(row, s);
    ok(c.p === null && c.txt === "—", "av-1 sheet " + s + " prints no chance " + JSON.stringify(c));
  });
});
// the same quote WITHOUT the mark (round 2 before the review fix) printed the line read's chance - the gap this closes
const unmarked = JSON.parse(JSON.stringify(avq)); delete unmarked.x.wh;
const ru = T.propRow(m, unmarked, {fc: fc, view: {}, now: now});
ok(!ru.chanceWithheld && ru.scout && ru.scout.pu === 0.88, "unmarked av-1 alternate would print " + JSON.stringify(ru.scout));
const cu = SH.chanceCell(SH.buildRows({league: "nba", events: D.events, fc: fc, view: {}, markets: [{k: m.k, e: "e1", pid: "p1", n: "Bench Guard", st: "points", sl: "Points", q: [unmarked]}]}, now)[0], "under");
ok(cu.p !== null, "unmarked av-1 sheet cell would print " + JSON.stringify(cu));
console.log("ok cw1204b classic nba");
