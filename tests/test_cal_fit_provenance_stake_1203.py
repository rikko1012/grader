"""cf-1 (calibration identity fallback, 2026-12-03) in the workspace record: a compact-board quote Sports showed as Lean
because its cal-mi parameters are the identity prior (q.x.cr = "cf-1", x.gr0 = the letter before) keeps its side, chance
and projection as the model estimate, reads "Lean" with NO stake (units 0, a member-readable reason, sorted after staked rows - not the ua-1 Lean stake
and never the letter's), names no calibration in "Behind the grade", and is never a slip leg. Any other quote is unchanged.
The board side is asserted in sports/tests/test_cal_fit_provenance_1203.py; this module may not import sports
(test_sports_isolation). Every name, id, line and chance is a TEST FIXTURE."""
from datetime import datetime, timezone

import slip_quality
import workspace_sports as ws

CA = {"po": 0.30, "pu": 0.70, "pp": 0.0, "raw": [0.30, 0.70, 0.0], "v": "cal-mi-1:abc", "mode": "S", "src": "file",
      "f": "f1"}


def _rec(x, ca=CA, po=0.30, pu=0.70, line=24.5):
    q = {"p": "underdog", "r": "offer:1", "l": line, "o": [1, 1], "v": "balanced", "f": "f1", "x": x, "ca": dict(ca)}
    m = {"k": "nfl:e1|p1|pass_yds|full_game", "e": "nfl:e1", "pid": "p1", "n": "Fixture Passer", "st": "pass_yds",
         "tm": "AAA", "tid": "t1"}
    doc = {"fc": {"f1": {"m": "sm-1", "po": po, "pu": pu, "pp": 0, "mu": 60.6}},
           "events": {"nfl:e1": {"start_utc": "2099-01-01T18:00:00Z", "home": {"team_id": "t1", "abbr": "AAA"},
                                 "away": {"team_id": "t2", "abbr": "BBB"}}}}
    return ws.record_of("nfl", doc, m, q, {})


MARKED = {"v": "cf-2", "ln": "under", "pl": 0.7, "gr": "Lean", "gr0": "A", "gp": "sports-gp-1", "cr": "cf-1",
          "cfb": "identity-fallback:diverged",
          "mw": "Shown as Lean: this stat's calibration has no fitted parameters, so the chance shown is the model estimate"}
FB = dict(CA, calfb="identity-fallback:diverged")
PLAIN_A = {"v": "cf-2", "ln": "under", "pl": 0.7, "gr": "A", "gp": "sports-gp-1"}


def test_marked_quote_is_a_lean_with_no_stake(monkeypatch):
    monkeypatch.setenv("SCOUT_UNITS_ALL","1")  # Legacy floor must never override a hold.
    rec, x = _rec(MARKED, FB)
    s = rec["scout"]
    assert s["side"] == "under" and s["p_side"] == 0.7 and s["projection"] == 60.6      # side, chance, projection kept
    assert s["grade"] == "Lean" and s["units"] == 0 and s["stake_reason"] == ws.CF1_STAKE_TEXT and s["uncalibrated"] is True
    assert s["validation"]["detail"] == "Grader grade. " + ws.CF1_STAKE_TEXT     # qa-boards-1210 boards-6: the row says why
    assert "units_model" not in s
    assert "cal" not in x and x["gp"] == "sports-gp-1"               # no calibration named for an unfitted one
    # an unmarked quote is unchanged: the ua-1 stake of its letter and the calibration it names
    rec, x = _rec(PLAIN_A)
    assert rec["scout"]["grade"] == "A" and rec["scout"]["units"] == 1.0 and rec["scout"]["units_model"] == 0 and "uncalibrated" not in rec["scout"]
    assert x["cal"] == "cal-mi-1:abc"
    rec, _ = _rec({k: v for k, v in MARKED.items() if k not in ("gr0", "cr", "cfb", "mw")}, CA)
    assert rec["scout"]["grade"] == "Lean" and rec["scout"]["units"] == 0.5                # an ordinary Lean: ua-1


def test_marked_quote_with_units_all_off_has_zero_stake(monkeypatch):
    monkeypatch.setenv("SCOUT_UNITS_ALL", "0")
    s = _rec(MARKED, FB)[0]["scout"]
    assert s["grade"] == "Lean" and s["units"] == 0 and "units_model" not in s


def test_marked_quote_is_never_a_slip_leg(monkeypatch):
    monkeypatch.setenv("SCOUT_UNITS_ALL","1")  # Legacy floor must never override a hold.
    now = datetime(2026, 12, 3, 12, 0, tzinfo=timezone.utc)
    marked, _ = _rec(MARKED, FB)
    plain, _ = _rec(PLAIN_A)
    assert slip_quality.exclusion(plain, now, research_ok=True) is None, "fixture must be a leg when lettered"
    assert slip_quality.exclusion(marked, now, research_ok=True) == "grade"


def test_card_gives_no_chance_band_for_a_cf1_lean(monkeypatch):
    """Review 2026-12-03: the card's "Behind the grade" said 'Why this letter: chance below 53.45%' beside a 70% chance
    for a cf-1 Lean (its chance is not why it is a Lean). It now names no band for it; an ordinary Lean keeps its band."""
    import card_grade_inputs as gi
    monkeypatch.setenv("SCOUT_UNITS_ALL","1")  # Legacy floor must never override a hold.
    rec, x = _rec(MARKED, FB)
    assert x["cr"] == "cf-1"
    g = gi.sports(x, rec, {}, "nfl")
    assert g["chance"] == 0.7 and g["lean"] == "Lean Under" and "letter" not in g
    assert "upper" not in g["letter_rule"] and "lower" not in g["letter_rule"]
    assert g["letter_rule"]["label"] == "Lean Under"
    plain_lean = {k: v for k, v in MARKED.items() if k not in ("gr0", "cr", "cfb", "mw")}
    rec2, x2 = _rec(dict(plain_lean, pl=0.52), CA, po=0.48, pu=0.52)
    assert "cr" not in x2
    g2 = gi.sports(x2, rec2, {}, "nfl")
    assert g2["lean"] == "Lean Under" and g2["letter_rule"]["upper"] == 0.5345        # unchanged
    rec3, x3 = _rec(PLAIN_A)                                                           # a letter: unchanged
    assert "cr" not in x3 and gi.sports(x3, rec3, {}, "nfl")["letter"] == "A"
