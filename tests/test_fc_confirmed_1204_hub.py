"""fc-confirm-1204, hub side: the board's compact forecast carries "rc" (the last forward run that re-made the forecast from the
same inputs) beside "at" (the time it was first made). The member record keeps scout.forecast_at = the made time (picks and
receipts freeze that one) and adds scout.confirmed_at; the card states both times. Every name / number is a TEST FIXTURE."""
import json
import shutil
import subprocess
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
T1, T3 = "2026-10-23T20:00:00Z", "2026-10-23T20:32:00Z"


def _doc(fc):
    return {"events": {"e1": {"home": {"abbr": "BOS"}, "away": {"abbr": "NY"}, "start_utc": "2099-01-01T00:00:00Z"}},
            "fc": fc, "stats": {"points": "Points"}}


M = {"k": "e1|nba:player:espn:1|points|full_game", "e": "e1", "pid": "nba:player:espn:1", "n": "P", "tm": "BOS",
     "st": "points", "q": []}


def _f(**kw):
    return {"m": "sm-1", "mu": 21.0, "po": 0.58, "pu": 0.42, "pp": 0.0, "at": T1, "ro": 1, "rv": None, "ln": 20.5,
            "k": "scout", **kw}


def _rec(fc, q=None):
    import workspace_sports as ws
    return ws.record_of("nba", _doc(fc), M, q or {"p": "prizepicks", "l": 20.5, "v": "standard", "o": [1, 1], "r": "r1",
                                                  "f": "f1"}, {})


def test_record_carries_both_times_and_the_pick_payload_keeps_the_made_time():
    rec, x = _rec({"f1": _f(rc=T3)})
    assert rec["scout"]["forecast_at"] == T1 and rec["scout"]["confirmed_at"] == T3
    assert x["at"] == T1 and "rc" not in x                       # check_leg / tracked picks freeze the made time
    assert rec["scout"]["read_rev"] == _rec({"f1": _f()})[0]["scout"]["read_rev"]   # the re-check time is no new read


def test_never_re_confirmed_or_not_later_shows_no_recheck_time():
    for fc in (_f(), _f(rc=T1), _f(rc="2026-10-23T19:00:00Z")):
        rec, _ = _rec({"f1": fc})
        assert "confirmed_at" not in rec["scout"]


def test_a_line_read_carries_its_source_forecast_times():
    q = {"p": "underdog", "l": 21.5, "v": "balanced", "o": [1, 1], "r": "r2", "lr": {"f": "f1", "po": 0.52, "pu": 0.48,
                                                                                         "pp": 0.0}}
    rec, _ = _rec({"f1": _f(rc=T3)}, q)
    assert rec["scout"]["forecast_at"] == T1 and rec["scout"]["confirmed_at"] == T3


def test_sports_card_forecast_passes_the_recheck_time_only_when_present():
    import workspace_sports as ws
    assert ws._fc({"forecast_at": T1, "confirmed_at": T3})["confirmed_at"] == T3
    assert "confirmed_at" not in ws._fc({"forecast_at": T1})


HARNESS = r"""
const fs = require("fs");
const src = fs.readFileSync(process.argv[1], "utf8").replace(/\r\n/g, "\n");
const cases = JSON.parse(process.argv[2]);
function block(start, end) { const i = src.indexOf(start); if (i < 0) throw new Error("no " + start); const j = src.indexOf(end, i); return src.slice(i, j + end.length); }
const esc = s => String(s ?? "").replace(/[&<>"']/g, c => ({"&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;"}[c]));
const code = block("  function age(iso) {", "\n  }\n") + block("  var STALE_DAYS", ";") + block("  function historyThrough(doc) {", "\n  }\n") + block("  function summaryHtml(r, doc) {", "\n  }\n");
const make = new Function("esc", "sampleInfo", "unitOf", "inputsOf", "series", "SCOPE_NOTE", "ownNone", "statOf3",
                          code + "\nreturn summaryHtml;");
const summaryHtml = make(esc, () => ({model: {n: 12, unit: "games"}}), () => "games", () => null, () => [], {}, () => false, r => r.market.stat_label);
const now = Date.now();
console.log(JSON.stringify(cases.map(c => {
  const iso = m => m == null ? null : new Date(now - m * 60000).toISOString();
  const r = {sport: "nba", market: {stat_label: "Points", period_label: "Full game", period: "full_game"}, history: {},
             scout: {forecast_at: iso(c.made), confirmed_at: iso(c.re)}};
  return summaryHtml(r, {forecast: {logged_at: iso(c.made)}, history: {}});
})));
"""


@pytest.mark.skipif(shutil.which("node") is None, reason="node not installed")
def test_card_summary_states_made_and_rechecked_times():
    cases = [{"made": 28 * 60, "re": 12}, {"made": 28 * 60, "re": None}, {"made": 40, "re": 40}]
    out = subprocess.run(["node", "-e", HARNESS, str(ROOT / "web" / "v3" / "player.js"), json.dumps(cases)],
                         capture_output=True, text=True, encoding="utf-8", check=True).stdout
    both, made_only, same = json.loads(out)
    assert "Forecast made 28 h ago · re-checked 12 min ago with the same inputs" in both
    assert "Forecast made 28 h ago" in made_only and "re-checked" not in made_only
    assert "Forecast made 40 min ago" in same and "re-checked" not in same
    for h in (both, made_only, same):
        assert "Forecast saved" not in h


# ------------------------------------------------------------------------------- review round 2 (2026-12-04)
# classic board (web/sports/table.js): the cf-1 / cf-2 "stale inputs" cap reads the forecast's LAST run (the re-check),
# not its made time; Compare's card reads the same r.scout.rc
TABLE = r"""
const dir = process.argv[1];
global.SportsStats = require(dir + "/stats.js");
global.SportsLabels = require(dir + "/labels.js");
const R = require(dir + "/table.js");
const now = Date.now(), iso = m => m == null ? undefined : new Date(now - m * 60000).toISOString();
const out = JSON.parse(process.argv[2]).map(c => {
  const f = {id: "f1", m: "sm-1", mu: 24, po: 0.62, pu: 0.38, pp: 0, at: iso(c.made), rc: iso(c.re)};
  const x = c.server ? {v: "cf-2", ln: "over", pl: 0.62, e: 6, g: 0, c: 4, cw: [], s: 6, n: 2} : null;
  const q = {r: "offer:prizepicks:a1:r1:ab", p: "prizepicks", l: 20.5, o: [1, 1], t: iso(1), f: "f1", x: x, g: 1};
  const m = {k: "a", pid: "nba:player:espn:a", n: "A", st: "points", e: "g1", ev: {start_utc: "2099-01-01T00:00:00Z", status: "scheduled"},
             kn: [], q: [q], mk: {at: {}}};
  const r = R.propRow(m, q, {fc: {f1: f}, view: {}, now: now});
  return {rc: r.scout.rc || null, score: r.conf.score, stale: r.conf.why.some(w => /stale inputs/.test(w))};
});
console.log(JSON.stringify(out));
"""


@pytest.mark.skipif(shutil.which("node") is None, reason="node not installed")
def test_classic_board_stale_cap_reads_the_last_run():
    cases = [{"made": 28 * 60, "re": 12}, {"made": 28 * 60, "re": None}, {"made": 28 * 60, "re": 28 * 60 + 5},
             {"made": 28 * 60, "re": 12, "server": 1}, {"made": 28 * 60, "re": None, "server": 1},
             {"made": 26 * 60, "re": 25 * 60, "server": 1}]
    out = subprocess.run(["node", "-e", TABLE, str(ROOT / "web" / "sports"), json.dumps(cases)],
                         capture_output=True, text=True, encoding="utf-8", check=True).stdout
    rechecked, made_only, older_rc, srv_re, srv_made, srv_old_re = json.loads(out)
    assert rechecked["rc"] and not rechecked["stale"]                    # re-checked 12 min ago: no stale cap
    assert made_only["rc"] is None and made_only["stale"]                # made 28 h ago, never re-checked: capped
    assert older_rc["rc"] is None and older_rc["stale"]                  # a "re-check" before the made time is ignored
    assert srv_re["score"] == 4 and not srv_re["stale"]                  # cf-2 server score kept
    assert srv_made["score"] == 2 and srv_made["stale"]                  # main's cap, unchanged without a re-check
    assert srv_old_re["score"] == 2 and srv_old_re["stale"]              # last run 25 h ago: still past 24 h


CARDS = """
import {panels} from %s;
const esc = s => String(s ?? '').replace(/[&<>"']/g, c => ({'&': '&amp;', '<': '&lt;', '>': '&gt;', '"': '&quot;', "'": '&#39;'}[c]));
const P = panels({esc, pct: v => (v * 100).toFixed(1) + '%%', when: x => 'W(' + x + ')', sideWord: s => s});
const r = {sport: 'nba', offer: {line: 20.5}, market: {stat_label: 'Points'}, player: {}};
const docs = JSON.parse(process.argv[2]).map(fc => ({sports_card: {forecast: fc, games: []}}));
console.log(JSON.stringify(docs.map(d => P.factors(r, d))));
"""


@pytest.mark.skipif(shutil.which("node") is None, reason="node not installed")
def test_hub_sports_panel_shows_the_recheck_only_when_later(tmp_path):
    js = tmp_path / "cards.mjs"
    js.write_text(CARDS % json.dumps((ROOT / "web" / "upgrade-cards.js").as_uri()), encoding="utf-8")
    fcs = [{"mean": 21.0, "at": T1, "confirmed_at": T3}, {"mean": 21.0, "at": T1},
           {"mean": 21.0, "at": T3, "confirmed_at": T1}]
    out = subprocess.run(["node", str(js), json.dumps(fcs)], capture_output=True, text=True, encoding="utf-8", check=True)
    both, made_only, earlier = json.loads(out.stdout)
    assert f"W({T1})" in both and "Re-checked with the same inputs" in both and f"W({T3})" in both
    for h in (made_only, earlier):
        assert "Forecast made" in h and "Re-checked" not in h


WORKSPACE = r"""
const fs = require("fs");
const src = fs.readFileSync(process.argv[1], "utf8").replace(/\r\n/g, "\n");
const i = src.indexOf("  function secDetails(rec) {"), j = src.indexOf("\n  }\n", i);
const esc = s => String(s ?? "").replace(/[&<>"']/g, c => ({"&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;"}[c]));
const secDetails = new Function("lineOf", "when", "pct", "esc", src.slice(i, j + 5) + "\nreturn secDetails;")(
  rec => ({doc: rec.doc}), x => "W(" + x + ")", p => p, esc);
console.log(JSON.stringify(JSON.parse(process.argv[2]).map(secDetails)));
"""


@pytest.mark.skipif(shutil.which("node") is None, reason="node not installed")
def test_workspace_details_list_the_recheck_only_when_later():
    recs = [{"scout": {"model_version": "sm-1", "forecast_at": T1, "confirmed_at": T3}, "doc": None},
            {"scout": {"model_version": "sm-1", "forecast_at": T1}, "doc": {"forecast": {"logged_at": T1, "confirmed_at": T3}}},
            {"scout": {"model_version": "sm-1", "forecast_at": T1}, "doc": None},
            {"scout": {"model_version": "sm-1", "forecast_at": T3, "confirmed_at": T1}, "doc": None}]
    out = subprocess.run(["node", "-e", WORKSPACE, str(ROOT / "web" / "workspace.js"), json.dumps(recs)],
                         capture_output=True, text=True, encoding="utf-8", check=True).stdout
    rec_re, doc_re, none, earlier = json.loads(out)
    for h in (rec_re, doc_re):
        assert f"<dt>Re-checked with the same inputs</dt><dd>W({T3})</dd>" in h and f"W({T1})" in h
    for h in (none, earlier):
        assert "Re-checked" not in h
