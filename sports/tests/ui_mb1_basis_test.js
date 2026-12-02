// mb-1 served basis (sb-1): the board / card leg, its Track item and the slip row carry the chance the board SHOWED.
// usage: node ui_mb1_basis_test.js <web/sports dir>  -> one JSON object on stdout (asserted by test_mb1_served_basis_1202.py)
const fs = require("fs"), dir = process.argv[2];
function grab(file, name) {
  const s = fs.readFileSync(dir + "/" + file, "utf8"), i = s.indexOf("function " + name + "(");
  if (i < 0) return "function " + name + "(){ throw new Error('missing " + name + "'); }";
  let d = 0;
  for (let k = s.indexOf("{", i); k < s.length; k++) {
    if (s[k] === "{") d++;
    else if (s[k] === "}") { d--; if (!d) return s.slice(i, k + 1); }
  }
}
const code = [grab("picks.js", "offerIdOf"), grab("picks.js", "makeLeg"), grab("picks.js", "gradeOf"), grab("picks.js", "mbChances"),
              grab("picks.js", "trackItem"), grab("tray.js", "addLeg"), grab("slips.js", "legRow"), grab("slips.js", "pct"),
              grab("slips.js", "esc"), grab("slips.js", "sideText"), grab("slips.js", "when"), grab("slips.js", "copiedItem")].join("\n");
const WORD = {prizepicks: {over: "More", under: "Less"}}, RESEARCH_TEXT = "r";
const L = {statOf: (l) => l.stat_label || l.stat, gradeHtml: (g, s) => "[LETTER " + g + " " + s + "]"};
eval(code);
const X = {ln: "over", pl: 0.58, pm: 0.58, pp: 0.02, gr: "B", mb: "mb-1", mo: 0.45, ms: "under", mz: 1, v: "cf-2"};
const q = {p: "prizepicks", r: "offer:prizepicks:123:r1:abcd", f: "fc1", l: 24.5, v: "standard", o: [1, 1], g: 1, x: X};
const F = {po: 0.45, pu: 0.55, pp: 0.0, m: "sm-1"};
function leg(side, f, qq) {
  qq = qq || q;
  return makeLeg({platform: qq.p, record_id: qq.r, forecast_id: f ? qq.f : null, forecast: f, cal: null, side: side,
    grade: gradeOf(qq, side), grade_nv: null, mb: qq.x && qq.x.mb ? qq.x : null, line: qq.l, variant: qq.v, multiplier: null,
    start_utc: null, player_id: "p", player: "X", team: "T", stat: "pts", stat_label: "Points", event_id: "e", event_ref: "vs A"}, "nba");
}
const plain = {p: "prizepicks", r: "offer:prizepicks:9:r1:ef", f: "fc9", l: 20.5, v: "standard", o: [1, 1], g: 1, x: {ln: "over", gr: "C", v: "cf-2"}};
const out = {
  over: leg("over", F), under: leg("under", F), nofc: leg("over", null), model: leg("over", F, plain),
};
out.track_over = trackItem(out.over, "board");
out.track_under = trackItem(out.under, "card");
out.track_nofc = trackItem(out.nofc, "board");
out.track_model = trackItem(out.model, "board");
out.row_board_mb = legRow("prizepicks", addLeg({legs: []}, out.over).draft.legs[0]).replace(/<[^>]+>/g, "");
out.row_model = legRow("prizepicks", addLeg({legs: []}, out.model).draft.legs[0]).replace(/<[^>]+>/g, "");
const poolLeg = {platform: "underdog", record_id: "r", side: "over", forecast_id: "fc", research_grade: "A", p_win: 0.6, p_loss: 0.38,
                 p_push: 0.02, chance_src: "mb-1"};
out.copied_mb = copiedItem(poolLeg);
out.copied_model = copiedItem(Object.assign({}, poolLeg, {chance_src: undefined}));
console.log(JSON.stringify(out));
