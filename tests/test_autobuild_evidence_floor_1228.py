"""Site selection on frozen probabilities. Never use a side quota or change a receipt."""
from copy import deepcopy
from datetime import UTC, datetime

import pytest

import offer_sizing
import slip_quality as sq
import workspace_api as api
from tests.test_audit1128_autobuild import _nba_snap, rec
from tests.test_autobuild_stages import _gen, _opts
from tests.test_autobuild_stat_side_1215 import cohort, load, record


@pytest.fixture(autouse=True)
def production(monkeypatch):
    monkeypatch.setenv("SCOUT_SELECTION_PRICE", "1")
    monkeypatch.setenv("SCOUT_PRICE_GUARD", "0")
    monkeypatch.setenv("SLIP_QUALITY_V2", "1")
    monkeypatch.setenv("SLIP_BOOK_CHECK", "1")
    monkeypatch.setenv("SCOUT_GEN_ALL_SPORTS", "1")
    monkeypatch.setenv("SCOUT_BATCH_PUSH_BASIS", "1")
    monkeypatch.setenv("SLIP_RANK_C1", "1")


def row(i, p, **kwargs):
    r = rec(rid=i, team=i, player=i, event=i, p=p, now=datetime.now(UTC), **kwargs)
    r["scout"].update(p_side=p, chance_basis="incl_push")
    return r


def generate(monkeypatch, rows, table=None, **opts):
    snap = _nba_snap([(r, "f-" + r["offer"]["offer_id"], True) for r in rows])
    monkeypatch.setenv("SCOUT_GRADE_EVERY", "0")
    monkeypatch.setattr(api, "_sport_snap", lambda srv, sport: snap)
    monkeypatch.setattr(api, "_slip_table", lambda srv: table)
    monkeypatch.setattr(api, "_SLIP_POOL", {})
    monkeypatch.setattr(api, "_SLIP_RESERVE", {})
    return _gen(_opts(count=1, **opts))


def test_generator_does_not_fill_from_marginal_underdog_reserves(monkeypatch):
    # Archived source-9727. The priced Over and Under clear the displayed
    # 53.45% reference but rank at 52.36% and 52.66% with no results table.
    rows = [row("threes", .633767, book="underdog", stat="threes"),
            row("other", .547299, book="underdog", side="over", grade="C", stat="threes"),
            row("boards", .553292, book="underdog", grade="C", stat="rebounds")]
    original = deepcopy(rows)
    assert all(not offer_sizing.for_selection(r)["scout"].get("no_stake") for r in rows)
    doc = generate(monkeypatch, rows, platform="underdog", entry_type="standard")
    assert not doc["slips"] and doc["shortage"]
    assert doc["pool"]["legs"] == 1 and rows == original
    assert doc["pool"]["excluded"]["weak_signal"] == 2
    assert doc["pool"]["stages"][-1]["kept"] == 1


@pytest.mark.parametrize("side", ["over", "under"])
def test_exact_market_disagreement_never_fills_a_short_batch(monkeypatch, side):
    other = "over" if side == "under" else "under"
    leg = row("against", .72, side=side)
    leg["market_chance"] = {"p_" + side: .42, "p_" + other: .38, "sources": 2}
    doc = generate(monkeypatch, [leg, row("clear", .66)])
    assert not doc["slips"] and doc["pool"]["excluded"]["sharp_disagree"] == 1
    # A true 49/51 after taking pushes out fails even outside NBA PP.
    leg["sport"] = "nfl"
    assert not sq.book_disagrees(leg)
    leg["market_chance"].update({"p_" + side: .392, "p_" + other: .408})
    assert sq.book_disagrees(leg) and sq.book_disagrees(leg, relaxed=True)
    assert sq.page_rules()["book_floor"] == .50
    monkeypatch.setenv("SCOUT_SELECTION_PRICE", "0")
    assert not sq.book_disagrees(leg)
    assert sq.page_rules()["book_floor"] == .47


def test_rank_guard_respects_push_mass_and_exact_reserve_reference():
    # 62.5% on decided results ranks at 56.25%. 45% all-hit is valid.
    for book, ok in (("underdog", True), ("prizepicks", False)):
        r = row(book, .50, book=book, p_push=.20, line=21, grade="C")
        spare = []
        legs, _ = sq.pool([offer_sizing.for_selection(r)], research_ok=True, reserve=spare)
        assert not legs and bool(spare) is ok
        if ok:
            assert spare[0]["rank_p"] == pytest.approx(.45)
            assert spare[0]["p"] == .50 and spare[0]["p_push"] == .20
    r["scout"]["grade"] = "A"
    assert sq.pool([offer_sizing.for_selection(r)], research_ok=True)[0]


def test_new_sport_reserve_uses_chance_before_sort_penalty():
    rows = [dict(row(str(p), p, sport="nhl", grade="Lean"), pick_ok=True, result_ok=True)
            for p in (.60, .68)]
    for r in rows:
        r["scout"]["units"] = .5
    spare = []
    sq.pool([offer_sizing.for_selection(r) for r in rows], reserve=spare)
    assert [l["p"] for l in spare] == [.68]
    assert spare[0]["worth"] < .5 < spare[0]["rank_p"]


def test_adverse_matched_results_cannot_hide_behind_a_high_published_chance():
    r = record()
    table = load([cohort(matches=100, n=100, wins=30, losses=70)])
    leg = sq.make_leg(r, table)
    assert leg["selection_score"] < .5 < leg["rank_p"]
    spare, counts = [], {}
    assert sq.pool([r], table=table, research_ok=True, reserve=spare, by_book=counts) == ([], {"weak_signal": 1})
    assert not spare and counts == {"prizepicks": {"weak_signal": 1}}


@pytest.mark.parametrize("side", ["over", "under"])
def test_flat_calibration_uses_the_stronger_published_side_before_offer_ids(monkeypatch, side):
    rows = [row("a", .59, side="over" if side == "under" else "under"),
            row("y", .66, side=side), row("z", .69, side=side)]
    band = {"lo": .55, "hi": 1., "n": 1000, "observed": .60, "name": "all", "printed": .64}
    table = {"sport_bands": {"nba": [band]}}
    for order in (rows, rows[::-1]):
        doc = generate(monkeypatch, order, table)
        assert [l["row_id"] for l in doc["slips"][0]["legs"]] == ["z", "y"]
        assert {l["side"] for l in doc["slips"][0]["legs"]} == {side}
    band["observed"] = .40
    doc = generate(monkeypatch, rows, table)
    assert not doc["slips"] and doc["pool"]["excluded"] == {"weak_signal": 3}
