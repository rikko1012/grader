// sb-1 (review wf_0250fece-354): the surfaces that hold Track show the chance + letter Track records on an mb-1 row.
// usage: node ui_mb1_basis_cards_test.js <web dir>  -> one JSON object on stdout (asserted by test_mb1_served_basis_1202.py)
const fs = require("fs"), path = require("path"), web = path.resolve(process.argv[2]), dir = path.join(web, "sports");
function grab(file, name) {
  const s = fs.readFileSync(path.join(dir, file), "utf8"), i = s.indexOf("function " + name + "(");
  if (i < 0) throw new Error("missing " + name + " in " + file);
  let d = 0;
  for (let k = s.indexOf("{", i); k < s.length; k++) {
    if (s[k] === "{") d++;
    else if (s[k] === "}") { d--; if (!d) return s.slice(i, k + 1); }
  }
}
const text = (h) => String(h).replace(/<[^>]+>/g, " ").replace(/\s+/g, " ").trim();
const S = require(path.join(dir, "stats.js")), R = require(path.join(dir, "table.js")), L = require(path.join(dir, "labels.js"));
const out = {};

// ---------------------------------------------------------------- Compare card (compare.js) + its Track (picks.js)
(function () {
  let captured = null;
  const root = {SportsLabels: L, SportsTable: null};
  function app() { return {state: {lg: "nba"}}; }
  function bookName(p) { return p; }
  function actions(legs) { captured = legs; return "[ACTIONS]"; }
  function oneSidedHtml() { return ""; }
  eval(["offerIdOf", "mbChances", "makeLeg", "gradeOf", "renderActions", "trackItem"].map(n => grab("picks.js", n)).join("\n"));
  root.SportsPicks = {renderActions: renderActions};
  eval(["nn", "side", "esc", "statName", "propTitle", "teamTag", "hit", "field", "mbP", "leanHtml", "noPickReason", "card", "sideBySide", "sideHtml"]
    .map(n => grab("compare.js", n)).join("\n"));
  const now = Date.parse("2026-12-02T12:00:00Z");
  function mk(x, withFc) {
    const q = {p: "prizepicks", r: "offer:prizepicks:123:r1:abcd", f: withFc ? "fc1" : null, l: 20.5, v: "standard", o: [1, 1], g: 1,
               t: "2026-12-02T11:59:00Z", x: x};
    const m = {k: "k1", pid: "p1", n: "Player One", tm: "AAA", st: "pts", e: "ev1", ev: {start_utc: "2026-12-02T20:00:00Z"},
               matchup: "AAA @ BBB", q: [q]};
    const B = {fc: withFc ? {fc1: {id: "fc1", po: 0.45, pu: 0.55, pp: 0, mu: 19.6, m: "sm-1", at: "2026-12-02T11:00:00Z"}} : {},
               view: {}, stats: {pts: "Points"}, markets: [m]};
    const r = R.propRow(m, q, {fc: B.fc, view: B.view, now: now});
    r.q = q; r.m = m; r.item = {p: q.p}; r.why = noPickReason(r);
    captured = null;
    const t = text(card(B, r, "nba", false, now));
    return {text: t, side: text(sideHtml(B, [r])), why: r.why, track: captured && captured[x.ln] ? trackItem(captured[x.ln], "board") : null};
  }
  const X = {ln: "over", pl: 0.58, pm: 0.58, pp: 0.02, gr: "B", mb: "mb-1", mo: 0.45, mn: 2, mz: 1, v: "cf-2"};
  out.cmp_mb_fc = mk(X, true);
  out.cmp_mb_nofc = mk(X, false);
  out.cmp_model = mk({ln: "under", pl: 0.55, gr: "C", v: "cf-2", e: 0.02, s: 0.02}, true);
})();

// ---------------------------------------------------------------- match card scout block (app.js)
(function () {
  function esc(s) { return String(s == null ? "" : s); }
  function bookName(p) { return p; }
  function techDetails() { return ""; } function settledText() { return ""; } function settledOf() { return 0; }
  function runLine() { return ""; } function fcSource() { return ""; }
  eval(["threeChances", "mbNote", "gradeLine", "scoutBlock"].map(n => grab("app.js", n)).join("\n"));
  const X = {ln: "over", pl: 0.58, v: "cf-2", gr: "B", mb: "mb-1", pm: 0.58, pp: 0.0, mn: 3, mo: null, mz: 1};
  const B = {stats: {points: "Points"}, fc: {}};
  const q = {r: "offer:prizepicks:a1:r1:ab", p: "prizepicks", l: 20.5, o: [1, 1], g: 1, v: "standard", x: X, nf: "This line appeared after the last forecast run"};
  out.match_nf_mb = text(scoutBlock({st: "points"}, q, null, B));
  out.match_mb_nonf = text(scoutBlock({st: "points"}, Object.assign({}, q, {nf: null}), null, B));
  out.match_nf_model = text(scoutBlock({st: "points"}, Object.assign({}, q, {x: {ln: "over", gr: "C", v: "cf-2"}}), null, B));
})();

// ---------------------------------------------------------------- player card, no-forecast branch (app.js forecastPanel)
(function () {
  function esc(s) { return String(s == null ? "" : s); }
  function bookName(p) { return p; }
  function modelWords() { return "Grader"; }
  function fcSource() { return ""; }
  function slipButtons() { return "[BUTTONS]"; }
  const P = {forecasts: {}}, man = {};
  eval(["mbNote", "gradeLine", "forecastPanel"].map(n => grab("app.js", n)).join("\n"));
  const X = {ln: "under", pl: 0.61, v: "cf-2", gr: "A", mb: "mb-1", pm: 0.61, pp: 0.0, mn: 3, mo: 0.52, mz: 1};
  const q = {record_id: "offer:prizepicks:b1:r1:cd", platform: "prizepicks", line: 7.5, sides: [{side: "over", offered: true}, {side: "under", offered: true}],
             x: X, no_fc: "This line appeared after the last forecast run", gradable: true};
  out.player_nofc_mb = text(forecastPanel(null, null, q, {capability: "supported"}));
  out.player_nofc_model = text(forecastPanel(null, null, Object.assign({}, q, {x: null}), {capability: "supported"}));
})();

// ---------------------------------------------------------------- hub record cards (upgrade.js / workspace.js)
(function () {
  for (const f of ["upgrade.js", "workspace.js"]) {
    const s = fs.readFileSync(path.join(web, f), "utf8");
    const line = s.split("\n").find(l => l.indexOf("const chanceWord") >= 0);
    if (!line) { out["chance_word_" + f] = null; continue; }
    const chanceWord = eval(line.replace(/^\s*const chanceWord\s*=\s*/, "(").replace(/;\s*(\/\*.*\*\/)?\s*$/, ")"));
    out["chance_word_" + f] = {mb: chanceWord({scout: {basis: {rule: "mb-1"}}}), model: chanceWord({scout: {}})};
    out["chance_word_uses_" + f] = (s.match(/Forecast chance, \$\{cap\(side\)\}|Forecast chance of \$\{cap\(side\)\}/g) || []).length;
  }
})();
console.log(JSON.stringify(out));
