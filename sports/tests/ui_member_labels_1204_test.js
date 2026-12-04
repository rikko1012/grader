// node sports/tests/ui_member_labels_1204_test.js web/sports  - ml-1204: no hedge / status labels on member pages (display only).
// The fixed wording is the default (no <html data-ml>); data-ml="0" (SPORTS_MEMBER_LABELS_1204=0) prints the old wording.
// Every name and number here is a TEST FIXTURE.
"use strict";
const assert = require("assert");
const path = require("path");
const fs = require("fs");
const vm = require("vm");
const dir = path.resolve(process.argv[2]);
let ML = null;                                                   // the <html data-ml> attribute the server would set
global.document = {documentElement: {getAttribute: function (k) { return k === "data-ml" ? ML : null; }}};
const S = require(path.join(dir, "stats.js"));
const R = require(path.join(dir, "table.js"));
const L = require(path.join(dir, "labels.js"));
const C = require(path.join(dir, "compare.js"));
const NOW = Date.now();
const iso = function (ago_s) { return new Date(NOW - ago_s * 1000).toISOString(); };

// ------------------------------------------------------------------ the switch
assert.strictEqual(S.oldLabels(), false);
ML = "0"; assert.strictEqual(S.oldLabels(), true); ML = null;

// ------------------------------------------------------------------ classic board: stale pick'em line, no hedge, same row
const T = iso(60);
const fc = {f1: {id: "f1", m: "sm-1", mu: 22.0, po: 0.62, pu: 0.38, pp: 0, at: T, iv: [15, 29]}};
const view = {k1: {lines: {"20.5": [7, 3, 0, 10, 4, 1, 0, 5]}, seasons10: [2027], played: 30}};
const ev = {start_utc: new Date(NOW + 3 * 3600e3).toISOString(), status: "scheduled", matchup: "AAA @ BBB"};
const m = {k: "k1", pid: "nba:player:espn:1", n: "A Player", tm: "NY", st: "points", e: "ev1", ev: ev, mk: null,
           q: [{r: "r1", p: "prizepicks", l: 20.5, o: [1, 1], t: iso(45 * 60), f: "f1"}], kn: []};
const row = R.propRow(m, m.q[0], {fc: fc, view: view, now: NOW});
assert.strictEqual(row.fresh, false);                            // 45 min old: outside the 15-minute rule (unchanged)
const sb = {SportsStats: S, console: console, CSS: {escape: function (s) { return s; }}};
sb.window = sb;
vm.runInNewContext(fs.readFileSync(path.join(dir, "table.js"), "utf8"), sb);
const TB = sb.SportsTable;
const opts = {lg: "nba", B: {fc: fc, view: view, stats: {}}, rows: [m], pref: null, href: function () { return "#x"; },
              bookName: function (b) { return b; }, now: NOW};
const html = function () { return TB.html(opts, {view: "table", sort: "edge", dir: null, open: {}}); };
const fixedHtml = html();
ML = "0"; const oldHtml = html(); ML = null;
assert.ok(!/re-confirmed/.test(fixedHtml), fixedHtml.slice(0, 1500));
assert.ok(/<span class="sw-tb-note">checked 45 min ago<\/span>/.test(fixedHtml), fixedHtml.slice(0, 1500));
assert.ok(/<span class="sw-tb-note warn">not re-confirmed<\/span>/.test(oldHtml));
// nothing else on the row moves: the lean, chances, edge, confidence and stake text are byte-identical
assert.strictEqual(fixedHtml.replace('<span class="sw-tb-note">checked 45 min ago</span>', ""),
                   oldHtml.replace('<span class="sw-tb-note warn">not re-confirmed</span>', ""));
// a fresh line: no note either way
const mf = Object.assign({}, m, {q: [Object.assign({}, m.q[0], {t: iso(120)})]});
const freshOpts = Object.assign({}, opts, {rows: [mf]});
const fFixed = TB.html(freshOpts, {view: "table", sort: "edge", dir: null, open: {}});
ML = "0"; const fOld = TB.html(freshOpts, {view: "table", sort: "edge", dir: null, open: {}}); ML = null;
assert.strictEqual(fFixed, fOld);
assert.ok(!/checked .* ago<\/span>/.test(fFixed));

// ------------------------------------------------------------------ Kalshi ladder rungs: the po-1204 30-minute limit
assert.strictEqual(S.KALSHI_MAX_S, 1800);
assert.strictEqual(S.rungShown({last_seen_at: iso(10 * 60)}, NOW), true);
assert.strictEqual(S.rungShown({last_seen_at: iso(29 * 60)}, NOW), true);
assert.strictEqual(S.rungShown({last_seen_at: iso(31 * 60)}, NOW), false);
assert.strictEqual(S.rungShown({last_seen_at: null}, NOW), false);
ML = "0"; assert.strictEqual(S.rungShown({last_seen_at: iso(3 * 3600)}, NOW), true); ML = null;   // rollback: listed as before
// book prices were already left out per quote at 15 min (unchanged)
assert.strictEqual(S.quoteShown({p: "kalshi", t: iso(20 * 60), k: [0.4, 0.42]}, NOW), false);
assert.strictEqual(S.quoteShown({p: "kalshi", t: iso(5 * 60), k: [0.4, 0.42]}, NOW), true);

// ------------------------------------------------------------------ "older book prices" fallback: shown only inside 30 min
const fbOf = function (age) {
  const mm = Object.assign({}, m, {k: "kf" + age, mk: {l: 20.5, hp: "prizepicks", c: null, bk: [], at: {}, fb: {po: 0.58, pu: 0.42, n: 2, l: 20.5, books: ["a", "b"], age: age}}});
  return R.propRow(mm, mm.q[0], {fc: fc, view: view, now: NOW});
};
assert.ok(fbOf(1500).marketFallback);
assert.ok(fbOf(1800).marketFallback);
assert.strictEqual(fbOf(1801).marketFallback, null);
assert.strictEqual(fbOf(null).marketFallback, null);
["lean", "pLean", "edge", "market", "mLean", "gap", "gapPts", "sortKey", "conf"].forEach(function (k) {
  assert.deepStrictEqual(fbOf(1500)[k], fbOf(7200)[k], k + " must not change with the fallback");
});
ML = "0"; assert.ok(fbOf(7200).marketFallback); ML = null;                                  // rollback: shown as before

// ------------------------------------------------------------------ slip pool reason: a plain age fact
assert.strictEqual(L.slipReason("price not fresh: 31 min"), "Line last checked more than 25 min ago");
ML = "0"; assert.strictEqual(L.slipReason("price not fresh: 31 min"), "Line not re-confirmed in the last 25 min"); ML = null;
assert.strictEqual(L.slipReason("no grade"), "No grade yet");                                       // other reasons unchanged

// ------------------------------------------------------------------ "unknown" states: no label (not a fact), definite states unchanged
assert.strictEqual(L.eventStatus("unknown"), "");
assert.strictEqual(L.eventStatus("in_progress"), "Game in progress");
assert.strictEqual(L.variant("unknown"), "");
assert.strictEqual(L.variant("goblin"), "Goblin");
assert.strictEqual(L.availability("unknown"), "");
assert.strictEqual(L.availability("removed"), "Taken down by the book");
assert.strictEqual(L.participation("unknown"), "");
assert.strictEqual(L.participation("did_not_play"), "Did not play");
assert.strictEqual(L.gateReason("offer unknown"), "");
assert.strictEqual(L.slipReason("game unknown"), "Game status not published");
assert.strictEqual(L.slipReason("game in_progress"), "Game in progress");
assert.strictEqual(L.slipReason("team unknown"), "No team on record (two-team rule can't be checked)");
ML = "0";
assert.strictEqual(L.eventStatus("unknown"), "Status not confirmed");
assert.strictEqual(L.variant("unknown"), "Line type not confirmed");
assert.strictEqual(L.availability("unknown"), "Not confirmed");
assert.strictEqual(L.participation("unknown"), "Not confirmed");
assert.strictEqual(L.slipReason("game unknown"), "Status not confirmed");
assert.strictEqual(L.slipReason("team unknown"), "Team not confirmed (two-team rule can't be checked)");
ML = null;

// ------------------------------------------------------------------ Compare: the plain rule, no hedge, no internal tag
assert.ok(!/Research only|not a return estimate|cmp-1/.test(C.RULE_TEXT), C.RULE_TEXT);
assert.ok(!/Research only|not a return estimate|\(cmp-1\)/.test(C.ruleLine()), C.ruleLine());
assert.ok(/ties go to the higher Grader chance, then the higher confidence\.$/.test(C.ruleLine()));
ML = "0";
assert.ok(/Research only - not a return estimate\. \(cmp-1\)$/.test(C.ruleLine()), C.ruleLine());
ML = null;
console.log("ui_member_labels_1204_test: ok");
