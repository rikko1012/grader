"""An exact NBA/NFL stat and side use the same independent prior at zero push."""
from copy import deepcopy

import pytest

import offer_sizing
import slip_quality as sq
from tests.test_autobuild_stat_side_1215 import cohort, load, record


@pytest.fixture(autouse=True)
def pricing(monkeypatch):
    monkeypatch.setenv("SCOUT_PRICE_GUARD", "0")
    monkeypatch.setenv("SCOUT_SELECTION_PRICE", "1")
    monkeypatch.setenv("SCOUT_GRADE_VALUE", "1")
    monkeypatch.setenv("SCOUT_BATCH_PUSH_BASIS", "1")
    monkeypatch.setenv("AUTOBUILD_MATCHED_1215", "1")
    monkeypatch.setenv("SLIP_QUALITY_V2", "1")
    monkeypatch.setenv("SLIP_RANK_C1", "1")


def evidence(sport, side, observed, basis="incl_push"):
    table = load([cohort(side=side, shown_basis=basis)], sport=sport)
    table["sport_bands"] = {sport: [dict(lo=.60, hi=.65, name="60-65%", n=500, observed=observed, printed=.62)]}
    return table


def priced(**kwargs):
    r = record(**kwargs)
    s = r["scout"]
    s["p_side"] = s["p_" + s["side"]]
    return offer_sizing.for_selection(r)


@pytest.mark.parametrize("sport,basis", [("nba", "incl_push"), ("nba", "excl_push"), ("nfl", "incl_push")])
@pytest.mark.parametrize("side", ["over", "under"])
def test_half_line_keeps_exact_prior_and_separate_league_floor(sport, basis, side):
    r = priced(sport=sport, side=side, p=.62, p_push=0., line=20.5)
    r["scout"]["chance_basis"] = basis
    saved = deepcopy(r)
    for observed in (.40, .58, .68):
        t = evidence(sport, side, observed, basis)
        leg = sq.make_leg(r, t)
        baseline = sq.make_leg(r, dict(t, matched={}))
        assert leg["selection_score"] == pytest.approx((150 * .56 + 20 * .30) / 170)
        assert {k: leg[k] for k in baseline} == baseline
        assert sq.all_hit([leg]) == sq.all_hit([baseline])
        assert sq._supported_rank(r, leg) is (observed > .5)
        assert not sq._supported_rank(r, leg, reserve=True)
        assert r == saved


@pytest.mark.parametrize("side,other", [("under", "over"), ("over", "under")])
def test_changing_only_an_unrelated_league_band_cannot_replace_stronger_picks(side, other):
    rows = [priced(sport="nba", side=side, p=.62),
            priced(sport="nfl", side=other, stat="rush_yds", p=.68, rid="r2", event="e2", player="p2", team="T2"),
            priced(sport="nfl", side=other, stat="rec_yds", p=.80, rid="r3", event="e3", player="p3", team="T3")]
    opts = dict(platform="prizepicks", size=2, entry_type="power", count=1)
    for observed in (.58, .68):
        for recs in (rows, rows[::-1]):
            pool, why = sq.pool(recs, research_ok=True, table=evidence("nba", side, observed))
            assert len(pool) == 3 and not why
            got = sq.build(pool, opts)["slips"][0]["legs"]
            assert [(leg["row_id"], leg["side"]) for leg in got] == [("r3", other), ("r2", other)]


def test_selection_pricing_rollback_restores_original_order(monkeypatch):
    monkeypatch.setenv("SCOUT_SELECTION_PRICE", "0")
    leg = sq.make_leg(record(), evidence("nba", "under", .68))
    assert leg["selection_score"] == pytest.approx((150 * leg["rank_p"] + 20 * .30) / 170)
