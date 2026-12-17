"""The member hub may be one refresh ahead of the sports producer."""
import copy

import pytest

import workspace_sports as ws


def _read(lg="nfl", code="ratio_low", mu0=1.9447, mu=13.7378, ca_version="pa-1b:2026-12-14"):
    old = "Held: projection is under 25% of the line" if code == "ratio_low" else "Existing reason"
    q = {"p": "underdog", "r": "offer:underdog:9", "l": 15.5, "o": [1, 1], "f": "f1",
         "x": {"b": code, "t": old, "v": "sg-2", "wh": 1},
         "ca": {"mu0": mu0, "mu": mu, "po": .43, "pu": .57, "pp": 0., "v": ca_version}}
    m = {"k": "event|player|rush_att|full_game", "e": "event", "pid": "player", "n": "Player",
         "st": "rush_att", "mk": None}
    doc = {"fc": {"f1": {"m": "sm-1", "po": 0., "pu": 1., "pp": 0., "mu": 1.944663}}}
    copy_before = copy.deepcopy(q)
    s = ws.record_of(lg, doc, m, q, {})[0]["scout"]
    assert q == copy_before
    return s, old


def test_older_snapshot_describes_original_hold_without_changing_the_decision():
    s, old = _read()
    h = s["hold"]
    assert "original" in h["reason"].lower() and "below" in h["reason"] and "%" not in h["reason"]
    assert h["short"] != ws.HOLD_SHORT["ratio_low"] and h["reason"] == s["validation"]["detail"]
    assert s["projection"] == 13.7378
    assert not any(s.get(k) for k in ("grade", "side", "units", "p_side"))


@pytest.mark.parametrize("args", [{"lg": "nba"}, {"mu0": None}, {"mu0": True}, {"mu0": 13.7378},
                                  {"mu0": 30.}, {"ca_version": "another-model"}, {"code": "av_out"},
                                  {"code": "unsupported"}, {"code": "thin"}])
def test_other_reasons_and_unadjusted_means_unchanged(args):
    s, old = _read(**args)
    assert s["hold"]["reason"] == old
