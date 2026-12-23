"""SLIP_QUALITY_V2 & production calibration defaults (2026-12-22):
- Drops negative-EV C grades from NBA/NFL Auto-build when SLIP_QUALITY_V2=1
- Excludes the 6 settled ~50% zero-signal markets while keeping sharp markets
- Applies sharp-book agreement/disagreement gating & bounded ranking boost
- Promotes monotone slip_rank_c1 ranking for research sports
- Verifies server.DEFAULT_ON includes NBA_ASSISTS_CAL2, SOCCER_GA_PRIOR, TENNIS_POP_SHRINK, TENNIS_THIN_LEAN_CAP, SLIP_QUALITY_V2
"""
from datetime import datetime, timedelta, timezone

import pytest

import server
import slip_quality as sq


def _rec(sport="nba", stat="points", period="full_game", grade="B", side="over", p=0.61,
         book="prizepicks", oid="1", market_edge=None):
    now = datetime.now(timezone.utc)
    r = {
        "sport": sport,
        "state": {"kind": "ok"},
        "event": {"id": f"e-{oid}", "label": "A vs B", "status": "scheduled",
                  "start_utc": (now + timedelta(hours=2)).isoformat()},
        "player": {"key": f"p-{oid}", "name": f"Player {oid}", "team": "TM"},
        "market": {"stat": stat, "period": period, "line_type": "standard"},
        "offer": {"platform": book, "offer_id": oid, "line": 18.5,
                  "over": {"offered": True}, "under": {"offered": True}},
        "scout": {
            "side": side,
            "grade": grade,
            "p_over": p if side == "over" else 1 - p,
            "p_under": 1 - p if side == "over" else p,
            "p_push": 0.0,
            "projection": 21.0,
            "validation": {"kind": "live"} if sport == "cs2" else {"kind": "research"},
            "units": 0.5 if sport == "cs2" else 0,
        },
        "slip_ok": True,
    }
    if market_edge is not None:
        r["_market_edge"] = market_edge
    return r


def test_v2_drops_c_grades_and_keeps_ab_on_nba_nfl(monkeypatch):
    now = datetime.now(timezone.utc)
    rec_c = _rec(sport="nba", stat="points", grade="C", p=0.54)
    rec_b = _rec(sport="nba", stat="points", grade="B", p=0.61)

    monkeypatch.delenv("SLIP_QUALITY_V2", raising=False)
    assert sq.exclusion(rec_c, now, research_ok=True) is None

    monkeypatch.setenv("SLIP_QUALITY_V2", "1")
    assert sq.exclusion(rec_c, now, research_ok=True) == "grade"
    assert sq.exclusion(rec_b, now, research_ok=True) is None


def test_v2_blocks_six_zero_signal_markets_and_keeps_sharp_markets(monkeypatch):
    now = datetime.now(timezone.utc)
    monkeypatch.setenv("SLIP_QUALITY_V2", "1")
    zero_cases = [
        ("nfl", "pass_yds", "full_game"),
        ("cs2", "kills", "map1"),
        ("cs2", "kills", "1"),
        ("soccer", "passes_attempted", "full_game"),
        ("tennis", "games_played", "full_game"),
        ("tennis", "sets_played", "full_game"),
        ("tennis", "games_won", "set1"),
    ]
    for sp, st, pr in zero_cases:
        assert sq.exclusion(_rec(sport=sp, stat=st, period=pr, grade="A"), now, research_ok=True) == "zero_signal"

    sharp_cases = [
        ("nfl", "rec_yds", "full_game"),
        ("cs2", "hs", "maps12"),
        ("soccer", "shots_on_target", "full_game"),
        ("tennis", "games_played", "set1"),
    ]
    for sp, st, pr in sharp_cases:
        assert sq.exclusion(_rec(sport=sp, stat=st, period=pr, grade="A"), now, research_ok=True) is None


def test_v2_sharp_book_disagreement_excludes_and_agreement_boosts(monkeypatch):
    now = datetime.now(timezone.utc)
    monkeypatch.setenv("SLIP_QUALITY_V2", "1")

    disagree = _rec(sport="nba", stat="threes", grade="B", p=0.60, market_edge={"edge": -4.5, "fair_p": 0.45})
    assert sq.exclusion(disagree, now, research_ok=True) == "sharp_disagree"

    neutral = _rec(sport="nba", stat="threes", grade="B", p=0.60, oid="2")
    agree = _rec(sport="nba", stat="threes", grade="B", p=0.60, oid="3", market_edge={"edge": 6.0, "fair_p": 0.64})
    assert sq.exclusion(agree, now, research_ok=True) is None

    leg_neutral = sq.make_leg(neutral, table=None)
    leg_agree = sq.make_leg(agree, table=None)
    assert leg_agree["rank_p"] > leg_neutral["rank_p"]
    assert leg_agree["rank_p"] - leg_neutral["rank_p"] == pytest.approx(0.015, abs=1e-6)


def test_v2_monotone_ranking_for_research_sports(monkeypatch):
    monkeypatch.setenv("SLIP_QUALITY_V2", "1")
    # Non-monotone band table where 65%+ won less than 60-65% (historical NBA dip)
    table = {
        "k": 150,
        "sport_bands": {
            "nba": [
                {"lo": 0.50, "hi": 0.55, "name": "50-55%", "n": 400, "observed": 0.51, "printed": 0.525},
                {"lo": 0.55, "hi": 0.60, "name": "55-60%", "n": 400, "observed": 0.56, "printed": 0.575},
                {"lo": 0.60, "hi": 0.65, "name": "60-65%", "n": 400, "observed": 0.62, "printed": 0.625},
                {"lo": 0.65, "hi": 1.0001, "name": "65%+", "n": 400, "observed": 0.58, "printed": 0.70},
            ]
        },
    }
    leg_lo = sq.make_leg(_rec(sport="nba", stat="points", grade="B", p=0.649, oid="10"), table=table)
    leg_hi = sq.make_leg(_rec(sport="nba", stat="points", grade="A", p=0.651, oid="11"), table=table)
    assert leg_hi["rank_p"] >= leg_lo["rank_p"]


def test_default_on_includes_validated_calibrations_and_v2():
    for flag in ("NBA_ASSISTS_CAL2", "SOCCER_GA_PRIOR", "TENNIS_POP_SHRINK", "TENNIS_THIN_LEAN_CAP", "SLIP_QUALITY_V2"):
        assert flag in server.DEFAULT_ON
    env = {"SLIP_QUALITY_V2": "0"}
    server.apply_default_flags(env)
    assert env["SLIP_QUALITY_V2"] == "0"
    assert env["NBA_ASSISTS_CAL2"] == "1"
    assert env["SOCCER_GA_PRIOR"] == "1"
