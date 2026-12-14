"""dg-1214 on the hub / Auto-build / POTD surfaces (top-level modules; this directory never imports sports). The sports
service marks x.dg only under SPORTS_DISAGREE_NOLETTER=1 (default off): the hub record is then a Lean at 0U with the stake
reason in words, never an Auto-build leg, never approved for POTD. Without the mark the record is exactly as before.
sports/tests/test_disagree_dg1214.py::test_hub_fixture_x_is_the_x_quote_x_gives pins X_DG against quote_x."""
import re
from datetime import datetime, timezone
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
X_DG = {"ln": "under", "v": "cf-2", "n": 3, "n4": "n4s-1", "pbasis": "incl_push", "g": -16.0, "pe": True, "pl": 0.62, "c": 2,
        "cw": ["Grader chance >= 55%", "Grader chance >= 60%", "edge >= 3 pts", "edge >= 6 pts", "model vs market gap (max 3)",
               "model vs market gap over 15 pts (max 2)"], "e": 16.0, "s": -184.0, "gr": "Lean", "gp": "sports-gp-1",
        "dg": "dg-1214", "dgm": 0.46, "gr0": "A",
        "mw": "Shown as Lean: the books price the other side as more likely"}   # Under 0.62 vs books' Under 0.46
X_OFF = {k: v for k, v in X_DG.items() if k not in ("dg", "dgm", "gr0", "mw")} | {"gr": "A"}     # the same quote, flag off
DG_STAKE_TEXT = re.search(r'DG_STAKE_TEXT = "([^"]+)"', (ROOT / "sports" / "board_view.py").read_text(encoding="utf-8")).group(1)
NOW = datetime(2026, 12, 3, 21, tzinfo=timezone.utc)


def _doc(x):
    fc = {"f1": {"po": 0.38, "pu": 0.62, "pp": 0.0, "mu": 18.0, "m": "sm-1", "at": "2026-12-03T00:00:00Z"}}
    ev = {"ev1": {"start_utc": "2026-12-03T23:00:00Z", "home": {"abbr": "NYK", "team_id": "t1"},
                  "away": {"abbr": "BOS", "team_id": "t2"}}}
    m = {"e": "ev1", "k": "nba:ev1|p1|points|full_game", "st": "points", "pid": "nba:player:espn:1", "n": "A Player",
         "tm": "NYK", "tid": "t1", "mk": {"l": 20.5, "c": {"po": 0.54, "pu": 0.46, "pp": 0.0, "n": 3}, "at": {}}}
    q = {"r": "r1", "p": "prizepicks", "l": 20.5, "o": [1, 1], "t": "2026-12-03T20:00:00Z", "f": "f1", "x": x}
    return {"fc": fc, "events": ev, "stats": {"points": "Points"}}, m, q


def test_marked_record_is_a_0u_lean_never_an_auto_build_leg_or_potd(monkeypatch):
    import slip_quality
    import units_all
    import workspace_sports as ws
    monkeypatch.setenv("SCOUT_UNITS_ALL", "1")
    doc, m, q = _doc(dict(X_DG))
    rec, _ = ws.record_of("nba", doc, m, q, {})
    s = rec["scout"]
    assert s["side"] == "under" and s["grade"] == "Lean" and s["p_side"] == 0.62       # side + chance kept, no letter
    assert s["no_stake"] == "books_disagree"
    assert s["units"] == 0 and units_all.model_units(s) == 0 and not units_all.staked(s)
    assert s["stake_reason"] == DG_STAKE_TEXT == ws.DG_STAKE_TEXT == ws.NO_STAKE_TEXT["books_disagree"]
    assert not units_all.approved(s)                                                    # POTD / every staked surface
    assert slip_quality.exclusion(rec, NOW, None, True) is not None                     # never an Auto-build leg
    assert slip_quality.exclusion(dict(rec, scout=dict(s, grade="A")), NOW, None, True) == "no_stake"   # the mark alone refuses


def test_unmarked_record_is_unchanged(monkeypatch):
    """Flag off on the sports service = no x.dg: the record carries no no_stake key and keeps its letter and stake."""
    import slip_quality
    import workspace_sports as ws
    monkeypatch.setenv("SCOUT_UNITS_ALL", "1")
    doc, m, q = _doc(dict(X_OFF))
    rec, _ = ws.record_of("nba", doc, m, q, {})
    s = rec["scout"]
    assert s["grade"] == "A" and "no_stake" not in s and s["units"] == 1.0
    assert slip_quality.exclusion(rec, NOW, None, True) is None


def test_cap_rank_puts_a_marked_side_with_unlettered_sides():
    import workspace_sports as ws
    doc, m, q = _doc(dict(X_DG))
    assert ws._sided_rank(doc, m, q) == 2
    assert ws._sided_rank(doc, m, dict(q, x=dict(X_OFF))) == 0
