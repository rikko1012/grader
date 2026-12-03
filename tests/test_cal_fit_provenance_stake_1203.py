"""cf-1 (calibration identity fallback, 2026-12-03) in the workspace record: a compact-board quote Sports showed as Lean
because its cal-mi parameters are the identity prior (q.x.cr = "cf-1", x.gr0 = the letter before) reads exactly as any
other Lean - grade "Lean", the model's own stake 0 (units_model 0, so no Auto-build / slip selection), and under ua-1
(SCOUT_UNITS_ALL, owner 2026-11-30 "Every prop, Leans 0.5U") the Lean display stake, never the letter's stake (an A would
show 1U). The board side is asserted in sports/tests/test_cal_fit_provenance_1203.py; this module may not import sports
(test_sports_isolation). Every name, id, line and chance is a TEST FIXTURE."""
import workspace_sports as ws


def _rec(x, po=0.30, pu=0.70, line=24.5):
    q = {"p": "underdog", "r": "offer:1", "l": line, "o": [1, 1], "v": "balanced", "f": "f1", "x": x,
         "ca": {"po": po, "pu": pu, "pp": 0.0, "raw": [po, pu, 0.0], "v": "cal-mi-1:abc", "mode": "S", "src": "file",
                "f": "f1", "calfb": "identity-fallback:diverged"}}
    m = {"k": "nfl:e1|p1|pass_yds|full_game", "e": "nfl:e1", "pid": "p1", "n": "Fixture Passer", "st": "pass_yds"}
    doc = {"fc": {"f1": {"m": "sm-1", "po": po, "pu": pu, "pp": 0, "mu": 60.6}}}
    return ws.record_of("nfl", doc, m, q, {})[0]["scout"]


MARKED = {"v": "cf-2", "ln": "under", "pl": 0.7, "gr": "Lean", "gr0": "A", "gp": "sports-gp-1", "cr": "cf-1",
          "cfb": "identity-fallback:diverged",
          "mw": "Shown as Lean: this stat's calibration has no fitted parameters, so the chance shown is the model estimate"}


def test_marked_quote_is_a_lean_with_the_lean_stake_and_no_model_stake(monkeypatch):
    monkeypatch.delenv("SCOUT_UNITS_ALL", raising=False)
    s = _rec(MARKED)
    assert s["side"] == "under" and s["p_side"] == 0.7 and s["projection"] == 60.6      # side, chance, projection kept
    assert s["grade"] == "Lean" and s["units_model"] == 0
    assert s["units"] == 0.5                                                            # the Lean stake, not A's 1U
    a = _rec({k: v for k, v in MARKED.items() if k not in ("gr0", "cr", "cfb", "mw")} | {"gr": "A"})
    assert a["grade"] == "A" and a["units"] == 1.0                                      # what the letter would carry


def test_marked_quote_with_units_all_off_has_zero_stake(monkeypatch):
    monkeypatch.setenv("SCOUT_UNITS_ALL", "0")
    s = _rec(MARKED)
    assert s["grade"] == "Lean" and s["units"] == 0 and "units_model" not in s
