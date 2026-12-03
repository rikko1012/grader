"""n4s-1 + NBA push conditioning on the hub / card / Auto-build surfaces (top-level modules: workspace_sports,
card_grade_inputs, slip_quality, units_all - a sports/tests file may not import them, sports/tests/test_sports_isolation).
Moved here from sports/tests/test_n4_split_push_1203.py (review 2026-12-03); the board_view rules stay there.
  - n4s-1: an NBA side with no positive edge is a Lean at 0U, never an Auto-build leg; the card shows no chance band
    for it (finding 1) and the Stake row's reason
  - pb-1: a side / letter only on the no-push basis is 0U, never a leg; the card names the no-push chance (finding 2)"""
import json
import re
import shutil
import subprocess
from datetime import datetime, timezone
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
# The x board_view.quote_x gives for these quotes (this directory never imports sports - sports/tests/test_sports_isolation);
# sports/tests/test_n4_split_push_1203.py::test_hub_fixture_x_are_the_x_quote_x_gives pins the same literals against quote_x.
X_N4 = {"c": 2, "cw": ["Grader chance >= 55%", "Grader chance >= 60%", "market prices the lean side at least as high (max 2)"],
        "e": -2.0, "g": -2.0, "gp": "sports-gp-1", "gr": "Lean", "ln": "over", "n": 3, "n4": "n4s-1", "pe": False,
        "pl": 0.6, "s": -402.0, "v": "cf-2"}         # Over 0.60 vs market 0.62 (half line): n4s-1, no positive edge
X_PB = {"c": 1, "cw": ["no market chance at this line"], "gp": "sports-gp-1", "gr": "C", "ln": "over", "n": 0, "n4": "n4s-1",
        "pb": True, "pl": 0.52, "pp": 0.05, "v": "cf-2"}   # whole line 0.52 / 0.43 / 0.05: C only if no push (0.547)
X_LEAN = {"c": 1, "cw": [], "e": 2.0, "g": 2.0, "gp": "sports-gp-1", "gr": "Lean", "ln": "over", "n": 3, "n4": "n4s-1",
          "pe": True, "pl": 0.52, "s": 2.0, "v": "cf-2"}   # an ordinary Lean with a positive edge


def _const(name):
    """A sports/board_view.py text constant, read as text (no sports import here)."""
    return re.search(name + r' = "([^"]+)"', (ROOT / "sports" / "board_view.py").read_text(encoding="utf-8")).group(1)


N4_STAKE_TEXT, PB_STAKE_TEXT = _const("N4_STAKE_TEXT"), _const("PB_STAKE_TEXT")


def _restored():
    return dict(X_N4), None


def _ws_doc(x):
    fc = {"f1": {"po": 0.60, "pu": 0.40, "pp": 0.0, "mu": 22.0, "m": "sm-1", "at": "2026-12-03T00:00:00Z"}}
    ev = {"ev1": {"start_utc": "2026-12-03T23:00:00Z", "home": {"abbr": "NYK", "team_id": "t1"},
                  "away": {"abbr": "BOS", "team_id": "t2"}}}
    m = {"e": "ev1", "k": "nba:ev1|p1|points|full_game", "st": "points", "pid": "nba:player:espn:1", "n": "A Player",
         "tm": "NYK", "tid": "t1", "mk": {"l": 20.5, "c": {"po": 0.62, "pu": 0.38, "pp": 0.0, "n": 3}, "at": {}}}
    q = {"r": "r1", "p": "prizepicks", "l": 20.5, "o": [1, 1], "t": "2026-12-03T20:00:00Z", "f": "f1", "x": x}
    return {"fc": fc, "events": ev, "stats": {"points": "Points"}}, m, q


def test_hub_record_gives_a_restored_lean_0u_and_auto_build_leaves_it_out(monkeypatch):
    import slip_quality
    import units_all
    import workspace_sports as ws
    monkeypatch.setenv("SCOUT_UNITS_ALL", "1")
    x, _ = _restored()
    doc, m, q = _ws_doc(x)
    rec, _ = ws.record_of("nba", doc, m, q, {})
    s = rec["scout"]
    assert s["side"] == "over" and s["grade"] == "Lean"
    assert s["units"] == 0 and units_all.model_units(s) == 0 and not units_all.staked(s)
    assert s["stake_reason"] == N4_STAKE_TEXT == ws.N4_STAKE_TEXT
    assert slip_quality.exclusion(rec, datetime(2026, 12, 3, 21, tzinfo=timezone.utc), None, True) == "grade"
    # the same row with a positive edge keeps the ua-1 stake of its letter
    xp = dict(x, pe=True, gr="A")
    rec2, _ = ws.record_of("nba", doc, m, dict(q, x=xp), {})
    assert rec2["scout"]["units"] == 1.0


def test_cap_rank_puts_n4s1_and_pb1_with_unlettered_sides():
    import workspace_sports as ws
    # (the cf-2 step wording on the no-push chance: sports/tests/test_n4_split_push_1203.py)
    xr, _ = _restored()
    doc, m, q = _ws_doc(xr)
    assert ws._sided_rank(doc, m, q) == 2                       # n4s-1 side (0U) leaves the cap before stake-carrying Leans
    xl = dict(xr, pe=True)
    assert ws._sided_rank(doc, m, dict(q, x=xl)) == 1
    assert ws._sided_rank(doc, m, dict(q, x=dict(X_PB))) == 2     # pb-1: 0U side


def _ws_whole(x, po, pu, pp, line, mu, mk=None):
    fc = {"f1": {"po": po, "pu": pu, "pp": pp, "mu": mu, "m": "sm-1", "at": "2026-12-03T00:00:00Z"}}
    ev = {"ev1": {"start_utc": "2026-12-03T23:00:00Z", "home": {"abbr": "NYK", "team_id": "t1"},
                  "away": {"abbr": "BOS", "team_id": "t2"}}}
    m = {"e": "ev1", "k": "nba:ev1|p1|points|full_game", "st": "points", "pid": "nba:player:espn:1", "n": "A Player",
         "tm": "NYK", "tid": "t1", "mk": {"l": line, "c": mk, "at": {}} if mk else None}
    q = {"r": "r1", "p": "underdog", "l": line, "o": [1, 1], "t": "2026-12-03T20:00:00Z", "f": "f1", "x": x}
    return {"fc": fc, "events": ev, "stats": {"points": "Points"}}, m, q


def _pb_record(monkeypatch):
    import workspace_sports as ws
    monkeypatch.setenv("SCOUT_UNITS_ALL", "1")
    x = dict(X_PB)
    doc, m, q = _ws_whole(x, 0.52, 0.43, 0.05, 20.0, 20.4)
    return ws.record_of("nba", doc, m, q, {})[0]


def test_pb1_hub_record_is_0u_names_the_no_push_chance_and_auto_build_leaves_it_out(monkeypatch):
    import slip_quality
    import units_all
    import workspace_sports as ws
    rec = _pb_record(monkeypatch)
    s = rec["scout"]
    assert s["side"] == "over" and s["grade"] == "C" and s["p_side"] == 0.52
    assert s["no_stake"] == "push_basis" and s["p_side_no_push"] == round(0.52 / 0.95, 4)
    assert s["units"] == 0 and not units_all.staked(s) and s["stake_reason"] == ws.PB_STAKE_TEXT == PB_STAKE_TEXT
    assert slip_quality.exclusion(rec, datetime(2026, 12, 3, 21, tzinfo=timezone.utc), None, True) == "no_stake"
    # an n4s-1 Lean names its own reason; a staked NBA half-line row carries neither key (main's record)
    xr, _ = _restored()
    rec2, _ = ws.record_of("nba", *_ws_doc(xr), {})
    assert rec2["scout"]["no_stake"] == "no_edge" and "p_side_no_push" not in rec2["scout"]
    rec3, _ = ws.record_of("nba", *_ws_doc(dict(xr, pe=True, gr="A")), {})
    assert "no_stake" not in rec3["scout"] and "p_side_no_push" not in rec3["scout"] and rec3["scout"]["units"] == 1.0


def _card(rec):
    import card_grade_inputs as gi
    return gi.sports({"fid": "f1", "st": "points"}, rec, {}, "nba")


def test_card_n4s1_lean_states_no_chance_band_and_the_stake_reason(monkeypatch):
    """Finding 1: an n4s-1 Lean is not 'chance below 53.45%' - the card shows no band, the Stake row says why."""
    import workspace_sports as ws
    monkeypatch.setenv("SCOUT_UNITS_ALL", "1")
    xr, _ = _restored()                                    # Over 0.60 (an A band) with no positive edge
    rec, _ = ws.record_of("nba", *_ws_doc(xr), {})
    g = _card(rec)
    assert g["chance"] == 0.60 and g["lean"] == "Lean Over" and "letter" not in g
    assert "lower" not in g["letter_rule"] and "upper" not in g["letter_rule"]
    assert g["stake"] == {"units": 0, "rule": N4_STAKE_TEXT}
    assert "chance_rule" not in g
    # an ordinary Lean still states its band (main)
    xl = dict(X_LEAN)
    assert xl["gr"] == "Lean" and xl["pe"] is True
    g2 = _card(ws.record_of("nba", *_ws_doc(xl), {})[0])
    assert g2["lean"] == "Lean Over" and "upper" in g2["letter_rule"] and "basis" not in g2["letter_rule"]


def test_card_pb1_letter_names_the_no_push_chance(monkeypatch):
    """Finding 2: the card prints the shown (unconditional) chance AND the no-push chance its letter band reads."""
    rec = _pb_record(monkeypatch)
    g = _card(rec)
    assert g["chance"] == 0.52 and g["letter"] == "C"
    assert g["chance_rule"] == f"{0.52 / 0.95:.1%} if no push (push 5.0%)" == "54.7% if no push (push 5.0%)"
    lr = g["letter_rule"]
    assert lr["basis"] == "no_push" and lr["lower"] <= 0.52 / 0.95 < lr["upper"]
    assert g["stake"] == {"units": 0, "rule": PB_STAKE_TEXT}


@pytest.mark.skipif(shutil.which("node") is None, reason="node not installed")
def test_card_panel_renders_both_cases(monkeypatch, tmp_path):
    import re
    import workspace_sports as ws
    rec_pb = _pb_record(monkeypatch)
    xr, _ = _restored()
    rec_n4, _ = ws.record_of("nba", *_ws_doc(xr), {})
    pairs = [[rec_pb, {"grade_inputs": _card(rec_pb)}], [rec_n4, {"grade_inputs": _card(rec_n4)}]]
    root = ROOT
    js = tmp_path / "render.mjs"
    js.write_text("""
import {readFileSync} from 'node:fs';
import {panels} from %s;
const esc = s => String(s ?? '').replace(/[&<>"']/g, c => ({'&': '&amp;', '<': '&lt;', '>': '&gt;', '"': '&quot;', "'": '&#39;'}[c]));
const P = panels({esc, pct: v => (v * 100).toFixed(1) + '%%', when: x => x, sideWord: s => s === 'over' ? 'Over' : 'Under'});
console.log(JSON.stringify(JSON.parse(readFileSync(process.argv[2], 'utf8')).map(([r, doc]) => P.grade(r, doc, {}))));
""" % json.dumps((root / "web" / "upgrade-cards.js").as_uri()), encoding="utf-8")
    data = tmp_path / "pairs.json"
    data.write_text(json.dumps(pairs), encoding="utf-8")
    out = subprocess.run(["node", str(js), str(data)], capture_output=True, text=True, encoding="utf-8", timeout=60)
    assert out.returncode == 0, out.stderr
    pb, n4 = json.loads(out.stdout)
    text = lambda h: re.sub(r"<[^>]+>", " ", h).replace("&#39;", "'")
    assert "52.0%" in pb and "54.7% if no push (push 5.0%)" in pb
    assert "Why this letter: chance if no push" in pb and "<b>C</b>" in pb
    assert PB_STAKE_TEXT in text(pb)
    assert "60.0%" in n4 and "Lean Over" in n4 and "Why this letter" not in n4
    assert N4_STAKE_TEXT in text(n4)


def test_no_push_chance_is_keyed_on_the_servers_push(monkeypatch):
    """A board built before n4s-1 (graded whole-line x without pp) never gets an 'if no push' label; nor does an x whose
    push chance is not the record's own."""
    import card_grade_inputs as gi
    import workspace_sports as ws
    monkeypatch.setenv("SCOUT_UNITS_ALL", "1")
    old = {k: v for k, v in X_PB.items() if k not in ("pp", "pb", "n4")}        # main-shaped x on a whole line
    doc, m, q = _ws_whole(old, 0.52, 0.43, 0.05, 20.0, 20.4)
    rec, _ = ws.record_of("nba", doc, m, q, {})
    assert "p_side_no_push" not in rec["scout"] and "no_stake" not in rec["scout"]
    g = gi.sports({"fid": "f1", "st": "points"}, rec, {}, "nba")
    assert "chance_rule" not in g and "basis" not in g["letter_rule"]
    doc, m, q = _ws_whole(dict(X_PB, pp=0.07), 0.52, 0.43, 0.05, 20.0, 20.4)
    assert "p_side_no_push" not in ws.record_of("nba", doc, m, q, {})[0]["scout"]
