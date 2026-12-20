// mr-1: slip copy retries a leg refused 'updating' once and names any leg still refused (never a silent partial slip).
// usage: node ui_slip_copy_retry_test.js <web dir> -> one JSON object on stdout
const fs = require("fs"), path = require("path"), web = path.resolve(process.argv[2]);
function grab(s, name) {
  const i = s.indexOf("function " + name + "(");
  if (i < 0) throw new Error("missing " + name);
  let d = 0;
  for (let k = s.indexOf("{", i); k < s.length; k++) {
    if (s[k] === "{") d++;
    else if (s[k] === "}") { d--; if (!d) return s.slice(s.lastIndexOf("\n", i) + 1, k + 1); }
  }
}
const src = fs.readFileSync(path.join(web, "sports", "slips.js"), "utf8");
const legs = [{platform: "underdog", record_id: "r1", side: "over", forecast_id: "f1", research_grade: "B", p_win: 0.6, p_loss: 0.4, p_push: 0},
              {platform: "underdog", record_id: "r2", side: "under", forecast_id: "f2", research_grade: null, p_win: 0.55, p_loss: 0.45, p_push: 0}];
async function run(plan) {
  let calls = [];
  async function postApi(p, body) {
    calls.push(body.picks.map(x => x.record_id));
    const n = calls.length;
    const res = body.picks.map(x => plan(n, x));
    if (res.some(x => x === "throw")) throw new Error("HTTP 503");          // the whole POST fails (offline / 5xx)
    return {results: res};
  }
  const names = ["trackCopied"].concat(src.indexOf("function copiedItems(") >= 0 ? ["copiedItems"] : []);
  const f = eval("(function(){" + names.map(n => grab(src, n)).join("\n") + "\nreturn trackCopied;})()");
  const text = await f(legs, 0);
  return {text, calls};
}
(async () => {
  const out = {};
  out.recovers = await run((n, x) => (n === 1 && x.record_id === "r1") ? {ok: false, code: "updating", text: "Grader is updating"} : {ok: true});
  out.still = await run((n, x) => x.record_id === "r1" ? {ok: false, code: "updating", text: "Grader is updating"} : {ok: true});
  out.other = await run((n, x) => x.record_id === "r1" ? {ok: false, code: "gone", text: "gone"} : {ok: true});
  // review wf_4ab14450-6cd: the retry POST itself fails after the first pass tracked r2
  out.retry_throws = await run((n, x) => n === 1 ? (x.record_id === "r1" ? {ok: false, code: "updating", text: "u"} : {ok: true}) : "throw");
  // the retry answers r1 with another refusal: still counted and named
  out.retry_other = await run((n, x) => n === 1 ? (x.record_id === "r1" ? {ok: false, code: "updating", text: "u"} : {ok: true})
                                                : {ok: false, code: "stale", text: "s"});
  console.log(JSON.stringify(out));
})().catch(e => { console.error(e); process.exit(1); });
