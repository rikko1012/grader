"""cal-tier-1220 on the NBA board (sports/board_view.calibrated): a passed per-tier map (fitted and tested on the raw sm-1 chance)
shows where the raw chance would otherwise show - a cal-mi market chance always wins (never tested against it). NFL (failed) and
every =0 / unset switch leave the displayed chance byte-identical."""
import json

import pytest

from gradecore import cal_tier as ct
from sports import board_view

FLAGS = ("CAL_TIER_1220", "CAL_TIER_1220_NBA", "CAL_TIER_1220_NFL", "CAL_TIER_1220_OWNER_ON", "SPORTS_CAL_MI", "SPORTS_CHANCE_CAL")
GRID = [(lg, st, po, 1 - po - pp, pp) for lg, st in (("nba", "points"), ("nba", "threes"), ("nba", "pra"), ("nfl", "rec"))
        for po in (0.2, 0.45, 0.55, 0.7, 0.85) for pp in (0.0, 0.04)]


@pytest.fixture(autouse=True)
def _clean(monkeypatch):
    for k in FLAGS:
        monkeypatch.delenv(k, raising=False)
    ct.reset_cache()
    yield
    ct.reset_cache()


def _all():
    return [json.dumps(board_view.calibrated(lg, st, po, pu, pp, "sm-1", None), sort_keys=True) for lg, st, po, pu, pp in GRID]


@pytest.mark.parametrize("cal_mi", ["1", "0"])
def test_rollback_is_byte_identical(monkeypatch, cal_mi):
    monkeypatch.setenv("SPORTS_CAL_MI", cal_mi)
    unset = _all()
    for env in ({"CAL_TIER_1220": "0"}, {"CAL_TIER_1220": "1", "CAL_TIER_1220_NBA": "0"},
                {"CAL_TIER_1220": "1", "CAL_TIER_1220_NBA": "0", "CAL_TIER_1220_OWNER_ON": "nfl"}):    # NFL is never owner-servable
        with pytest.MonkeyPatch.context() as m:
            for k, v in env.items():
                m.setenv(k, v)
            ct.reset_cache()
            assert _all() == unset


def test_a_cal_mi_chance_always_wins(monkeypatch):
    # live NBA has cal-mi ON for all four markets (its fitted weights live in the data dir), so stand one in: whenever cal-mi
    # returns a chance, the board shows exactly that chance with cal-tier on
    from sports.model import cal
    shown = {"po": 0.55, "pu": 0.45, "pp": 0.0, "raw": [0.7, 0.3, 0.0], "v": "cal-mi-1:x", "mode": "M", "src": "file"}
    monkeypatch.setattr(cal, "adjust", lambda *a, **k: dict(shown))
    monkeypatch.setenv("CAL_TIER_1220", "1")
    for lg, st, po, pu, pp in GRID:
        assert board_view.calibrated(lg, st, po, pu, pp, "sm-1", None) == shown


def test_nba_shows_the_tier_chance(monkeypatch):
    monkeypatch.setenv("SPORTS_CAL_MI", "0")                            # cal-mi off -> the raw chance would show
    before = _all()
    monkeypatch.setenv("CAL_TIER_1220", "1")
    after = _all()
    for (lg, st, po, pu, pp), b, a in zip(GRID, before, after):
        ca = json.loads(a)
        if lg == "nba" and st in ("points", "threes"):
            assert ca["mode"] == "T" and ca["v"].startswith("cal-tier-1220:") and ca["raw"] == [round(po, 6), round(pu, 6), round(pp, 6)]
            assert ca["pp"] == pytest.approx(pp) and ca["po"] + ca["pu"] + ca["pp"] == pytest.approx(1.0, abs=1e-5)
            assert (ca["po"] >= ca["pu"]) == (po >= pu)                     # the side never changes
            fav, fav_raw = max(ca["po"], ca["pu"]), max(po, pu)
            if fav_raw / (1 - pp) >= 0.6:
                assert fav < fav_raw                                     # the overconfident top tiers come down
        else:
            assert a == b                                                # pra (never tested) and NFL (failed): unchanged


def test_not_sm1_and_bad_input_unchanged(monkeypatch):
    monkeypatch.setenv("CAL_TIER_1220", "1")
    assert board_view.calibrated("nba", "points", 0.7, 0.3, 0.0, "mi-1", None) is None
    assert board_view.cal_tier_view("nba", "points", None, 0.3, 0.0) is None
    assert board_view.cal_tier_view("nba", "points", float("nan"), 0.3, 0.0) is None


def test_service_turns_it_on_by_default():
    from sports import service
    env = {}
    service.apply_default_flags(env)
    assert env.get("CAL_TIER_1220") == "1"
