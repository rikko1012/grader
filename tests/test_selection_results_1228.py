from copy import deepcopy

import pytest

import potd
import slip_quality as sq
from gradecore import selection_results as audit
from tests.test_autobuild_stat_side_1215 import load, record
from tests.test_potd_selection_1215 import DAY, NOW, board_of, maker


def table(p=.62, hits=1):
    return sq.calibration_table(sq.units_from_p1({"rows": [
        dict(scope="1", prop="kills", p=p, over=int(i < hits), match=str(i)) for i in range(100)
    ]}))


def test_missing_cs2_side_does_not_inherit_opposite_side_or_period():
    rec = maker(.64, p_raw=.62, push=.10)
    for t in (table(.38, 0), table(.38, 100), {"cells": table()["cells"], "k": 150}):
        q, band = potd._rank_details(rec, t)
        assert band is None and q == pytest.approx(.64 * .90)
        assert sq.make_leg(rec, t)["rank_p"] == pytest.approx(q)


def test_exact_side_ranking_ignores_pooled_slope_and_counts_push_once():
    rec = maker(.63, p_raw=.62, push=.10)
    t = table(.62, 70)
    for a in (0, 1):
        t["cs2_periods"]["map1"]["lines"]["cs2|kills"] = dict(a=a, b=0)
        q, band = potd._rank_details(rec, t)
        assert q == pytest.approx((150 * .63 + 70) / 250 * .90)
        assert band["n"] == 100 and band["side"] == "over"
        assert sq.make_leg(rec, t)["rank_p"] == pytest.approx(q)


def test_daily_candidate_can_fail_even_when_only_one_left(monkeypatch):
    monkeypatch.setenv("SCOUT_SELECTION_PRICE", "1")
    monkeypatch.setenv("SCOUT_POTD_EVIDENCE", "1")
    monkeypatch.setenv("SCOUT_GRADE_EVERY", "1")
    monkeypatch.setenv("SCOUT_PRICE_GUARD", "0")
    items = board_of(maker(.62, push=.10))
    saved = deepcopy(items)
    assert potd.exclusion("cs2", items[0][1], NOW, DAY) is None
    assert potd.ranked("cs2", items, NOW, DAY, table(.62, 62)) == items
    # 55.2% beats 50% but misses the platform reference.
    assert potd.ranked("cs2", items, NOW, DAY, table(.62, 45)) == []
    assert items == saved
    items[0][1]["offer"]["under"]["offered"] = False
    assert potd.ranked("cs2", items, NOW, DAY, table(.62, 80)) == []


@pytest.mark.parametrize("sport", ["nba", "nfl"])
def test_matching_cell_orders_independently_from_league_results(monkeypatch, sport):
    monkeypatch.setenv("SCOUT_SELECTION_PRICE", "1")
    monkeypatch.setenv("SCOUT_BATCH_PUSH_BASIS", "1")
    r = record(sport=sport, p=.558, p_push=.1, line=21)
    t = load(sport=sport)
    for observed in (.51, .78):
        t["sport_bands"] = {sport: [dict(lo=.60, hi=.65, name="60-65%", n=500, observed=observed, printed=.62)]}
        leg = sq.make_leg(r, t)
        assert leg["selection_score"] == pytest.approx((150*.56 + 20*.30)/170 * .90)
        assert leg["p"] == .558


def leg(i=0, **kwargs):
    row = dict(id=i, at="2026-11-02T12:00:00Z", start="2026-11-02T13:00:00Z", event="e", nick=str(i),
               sport="nba", prop="points", scope="full", side="More", line=19.5,
               line_type="standard", model="m", grade="A", p=.61, rank_p=.55, result="hit")
    return dict(row, **kwargs)


def test_first_forecast_and_real_settlements_only():
    rows = [leg(0, p=.71, result=None), leg(0, at="2026-11-02T12:01:00Z"), leg(1, result="push"),
            leg(2, result="void"), leg(3, result=None), leg(4, at=leg()["start"]),
            leg(5), leg(5, result="miss"), leg(6, at="2026-11-02T12:01:00")]
    doc = audit.summarize(map(audit.generated, rows))
    assert doc["groups"]["printed/65+"]["wins"] == 1
    assert doc["groups"]["all"] == dict(n=1, wins=1, losses=0, pushes=1, voids=1, unresolved=1, events=1, hit_pct=100)
    assert doc["excluded"] == dict(unverified_timing=2, repeat=2, conflicting_identity=1)


def test_avoid_settled_survivor_and_tie_bias():
    rows = [leg(0, p=.72), leg(1, result="miss"), leg(2), leg(3, side="Less"), leg(4, model="old")]
    out = audit.separation(rows, "p")
    assert out["groups"]["all"]["first"] == 100 and out["groups"]["all"]["others"] == 50
    assert "all" not in audit.separation(rows, "rank_p")["groups"]
    rows[0]["result"] = None
    assert "all" not in audit.separation(rows, "p")["groups"]


def test_unique_combinations_only_and_no_partial_win():
    slip = dict(book="prizepicks", entry="power", at=leg()["at"], n=2, legs=[0, 1])
    doc = audit.slips(dict(legs=[leg(), leg(1), leg(2, result="push")], slips=[
        slip, dict(slip, legs=[1, 0]), dict(slip, legs=[0, 2]), dict(slip, at=leg()["start"])]))
    assert doc["prizepicks/power/2"] == dict(decided=1, all_hit=1, repeat=1, not_fully_decided=1, invalid=1)
