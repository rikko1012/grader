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
const code = block("  function age(iso) {", "\n  }\n") + block("  function summaryHtml(r, doc) {", "\n  }\n");
const make = new Function("esc", "sampleInfo", "unitOf", "inputsOf", "series", "SCOPE_NOTE",
                          code + "\nreturn summaryHtml;");
const summaryHtml = make(esc, () => ({model: {n: 12, unit: "games"}}), () => "games", () => null, () => [], {});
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
