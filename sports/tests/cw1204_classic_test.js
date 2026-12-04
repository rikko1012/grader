// cw-1204 classic SPORTS_UI pages (review 2026-12-04): a held quote whose estimate is unsupported carries q.x.wh - the
// board table, sheets and Compare print no Grader chance for it (the projection stays); a held quote WITHOUT the mark
// (cap-3 "Priced far from even") still prints both chances, as before.
// node sports/tests/cw1204_classic_test.js <abs web/sports>. Every name / number here is a TEST FIXTURE.
const dir = process.argv[2];
global.SportsStats = require(dir + "/stats.js");
global.SportsLabels = require(dir + "/labels.js");
const T = require(dir + "/table.js");
global.SportsRows = T;
const SH = require(dir + "/sheets.js");
const C = require(dir + "/compare.js");
function ok(c, m) { if (!c) { console.error("FAIL " + m); process.exit(1); } }

const now = Date.now(), t = new Date(now).toISOString();
const fc = {f1: {id: "f1", m: "sm-1", po: 0.08, pu: 0.92, pp: 0, mu: 115.9, at: t}};
const m = {k: "e1|p1|pass_yds|full_game", e: "e1", pid: "p1", n: "Backup Qb", st: "pass_yds", ev: {start_utc: "2099-01-01T00:00:00Z"}};
const UE = "Held: the model rates this player outside the range it was tested on";
const wh = {r: "r1", p: "prizepicks", l: 202.5, v: "standard", o: [1, 1], t: t, g: 0, f: "f1",
            x: {b: "unsupported", t: UE, v: "ue-1204", wh: "cw-1204"}};
const cap = {r: "r2", p: "underdog", l: 200.5, v: "standard", o: [1, 1], t: t, g: 0, f: "f1",
             x: {b: "cap", t: "Held: priced far from even", v: "cap-3"}};
// a quote marked wh but NOT held never withholds (the mark is only stamped on held quotes; defensive)
const unheld = {r: "r3", p: "underdog", l: 170.5, v: "standard", o: [1, 1], t: t, g: 0, f: "f1",
                x: {v: "cf-2", ln: "under", pl: 0.92, e: 0, s: 0, gr: null, c: 1, wh: "cw-1204"}};

// the one predicate (the player page app.js delegates to it): held AND marked
ok(T.chanceWithheld(wh) === true && T.chanceWithheld(cap) === false && T.chanceWithheld(unheld) === false &&
   T.chanceWithheld({x: {wh: "cw-1204"}}) === false && T.chanceWithheld(null) === false, "chanceWithheld predicate");
let r = T.propRow(m, wh, {fc: fc, view: {}, now: now});
ok(r.chanceWithheld === true && r.held === UE && r.heldCode === "unsupported", "withheld row keeps the hold text " + JSON.stringify(r));
ok(r.scout && r.scout.po === null && r.scout.pu === null && r.scout.mu === 115.9, "chances cleared, projection kept " + JSON.stringify(r.scout));
ok(r.shown === null && !r.lean && !r.grade && r.pLean === null, "no printed basis, side or letter " + JSON.stringify(r));
let html = T.graderChances(r, r.scout);
ok(html.indexOf("%") < 0 && html.indexOf("null") < 0 && html.indexOf("NaN") < 0 && html.indexOf('data-withheld="cw-1204"') > 0,
   "board Grader cell prints no chance: " + html);

const rc = T.propRow(m, cap, {fc: fc, view: {}, now: now});
ok(!rc.chanceWithheld && rc.scout.pu === 0.92, "cap-3 held row (no mark) keeps its chances " + JSON.stringify(rc.scout));
ok(T.graderChances(rc, rc.scout).indexOf("92.0%") > 0, "cap-3 held row still prints its chance");

const ru = T.propRow(m, unheld, {fc: fc, view: {}, now: now});
ok(!ru.chanceWithheld && ru.scout.pu === 0.92, "an unheld quote never withholds " + JSON.stringify(ru.scout));

// sheets: the withheld row's Over / Under cells print no chance; the sort keys are null (missing values sort last)
const D = {league: "nfl", events: {e1: {s: "2099-01-01T00:00:00Z", a: "NYG", h: "DAL"}}, fc: fc, view: {},
           markets: [{k: m.k, e: "e1", pid: "p1", n: "Backup Qb", st: "pass_yds", sl: "Pass Yards", q: [wh]}]};
const rows = SH.buildRows(D, now);
ok(rows.length === 1, "one sheet row " + rows.length);
["over", "under"].forEach(function (s) {
  const c = SH.chanceCell(rows[0], s);
  ok(c.p === null && c.txt === "—", "sheet " + s + " cell prints no chance " + JSON.stringify(c));
  ok(SH.keys[s](rows[0]) === null, "sheet " + s + " sort key is null");
});
ok(SH.hasValue === undefined || (!SH.hasValue("over", rows[0]) && !SH.hasValue("under", rows[0])), "sheet chance columns empty for the row");
ok(SH.noChanceText(rows[0]) === UE, "sheet lean cell names the hold " + SH.noChanceText(rows[0]));

// Compare: printed / sideBySide / bookLines carry no chance for the withheld quote
const p = C.printed(r);
ok(p && p.po === null && p.pu === null, "Compare printed() has no chance " + JSON.stringify(p));
const sbs = C.sideBySide([r])[0];
ok(sbs.po === null && sbs.pu === null && sbs.mu === 115.9, "Compare side-by-side has no chance " + JSON.stringify(sbs));
ok(/Held/.test(C.noPickReason(r)), "Compare names the hold " + C.noPickReason(r));
const bl = C.bookLines({k: m.k, e: "e1", pid: "p1", n: "Backup Qb", st: "pass_yds", ev: m.ev, q: [wh, cap]}, {fc: fc, view: {}, now: now});
const lines = (bl.lines || bl).filter ? (bl.lines || bl) : [];
const w = lines.filter(function (x) { return x.rid === "r1"; })[0], c2 = lines.filter(function (x) { return x.rid === "r2"; })[0];
ok(w && w.po === null && w.pu === null, "Compare book lines: withheld line has no chance " + JSON.stringify(w));
ok(c2 && c2.pu === 0.92, "Compare book lines: the cap-3 line keeps its chance " + JSON.stringify(c2));
console.log("ok cw1204 classic");
