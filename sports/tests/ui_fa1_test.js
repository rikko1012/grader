// node sports/tests/ui_fa1_test.js web/sports  - fa-1: the board's forecast-age cap reads cnf (last confirmed) || at
"use strict";
const assert = require("assert");
const path = require("path");
const dir = path.resolve(process.argv[2]);
const R = require(path.join(dir, "table.js"));
const NOW = Date.parse("2026-10-23T21:00:00Z");
const T = "2026-10-23T20:59:00Z";                        // line re-read 1 min ago (fresh)
const OLD = "2026-10-22T15:00:00Z";                      // first made 30 h ago
const CF = "2026-10-23T20:40:00Z";                       // re-confirmed 20 min ago

assert.strictEqual(R.AGE_RULE, "fa-1");
assert.strictEqual(R.ageFrom({at: OLD, cnf: CF}), CF);
assert.strictEqual(R.ageFrom({at: OLD, cnf: null}), OLD);
assert.strictEqual(R.ageFrom({at: OLD}), OLD);
assert.strictEqual(R.ageFrom(null), null);

const view = {k1: {lines: {"20.5": [7, 3, 0, 10, 4, 1, 0, 5]}, seasons10: [2027], played: 30}};
const ev = {start_utc: "2026-10-23T23:00:00Z", status: "scheduled"};
function row(fcEntry, q, x) {
  const qq = Object.assign({r: "r-pp", p: "prizepicks", l: 20.5, o: [1, 1], t: T, f: "f1"}, q || {});
  if (x) qq.x = x;
  const m = {k: "k1", pid: "nba:player:espn:1", n: "A Player", tm: "NY", st: "points", e: "ev1", ev, mk: null,
             q: [qq], kn: []};
  return R.propRow(m, qq, {fc: {f1: Object.assign({id: "f1", m: "sm-1", mu: 23.0, po: 0.64, pu: 0.36, pp: 0, iv: [18, 28]}, fcEntry)},
                           view, now: NOW});
}
const stale = (r) => r.conf.why.some((w) => w.indexOf("stale inputs") === 0);

// cf-1 (client confidence): first made 30 h ago, no confirmation -> the 24 h cap applies (unchanged behaviour)
let r = row({at: OLD});
assert.ok(stale(r), r.conf.why);
assert.ok(r.conf.score <= 2);
// re-confirmed 20 min ago -> no age cap; same chances, same lean
let r2 = row({at: OLD, cnf: CF});
assert.ok(!stale(r2), r2.conf.why);
assert.strictEqual(r2.lean, r.lean);
assert.strictEqual(r2.scout.po, r.scout.po);
assert.strictEqual(r2.scout.at, OLD);                    // the first-made time is kept, never overwritten
assert.strictEqual(r2.scout.cnf, CF);
// confirmed but more than 24 h ago -> the cap still applies
assert.ok(stale(row({at: OLD, cnf: "2026-10-22T20:00:00Z"})));
// a line not re-read within 15 min still caps, whatever cnf says (quote time stays separate)
assert.ok(stale(row({at: OLD, cnf: CF}, {t: "2026-10-23T20:30:00Z"})));

// cf-2 (server confidence) render-time cap: same clock
const X = {v: "cf-2", c: 4, cw: ["Grader chance >= 60%"], ln: "over", pl: 0.64};
assert.ok(stale(row({at: OLD}, null, X)));
assert.ok(!stale(row({at: OLD, cnf: CF}, null, X)));
assert.strictEqual(row({at: OLD, cnf: CF}, null, X).conf.score, 4);

// line_read path (a pick'em line read from another line's forecast) uses the source forecast's cnf too
const lr = row({at: OLD, cnf: CF}, {f: null, lr: {f: "f1", ln: 19.5, po: 0.66, pu: 0.34, pp: 0}});
assert.strictEqual(lr.scout.via, "line_read");
assert.strictEqual(lr.scout.cnf, CF);
assert.ok(!stale(lr), lr.conf && lr.conf.why);
console.log("ok");
