"""The complete entry must clear the requested price, including flex partial tiers."""
from copy import deepcopy
from itertools import product
import math
import time

import pytest

import autobuild_entry as entry
from gradecore import payouts
import slip_modes
import slip_quality as sq
import workspace_price_slips as prices
from tests.test_autobuild_evidence_floor_1228 import generate, production, row  # noqa: F401
from tests.test_slip_quality import legs_of, rec


TABLES = [(book, kind, n) for book, kinds in sq.ENTRY_TYPES.items() for kind in kinds
          for n in range(3 if kind == "flex" else 2, 7)]


def pool(ps, book="prizepicks"):
    return legs_of([rec(f"p{i}", f"e{i}", p, book=book) for i, p in enumerate(ps)])[0]


def opts(n=2, kind="power", book="prizepicks", **kwargs):
    return dict(size=n, entry_type=kind, platform=book, count=1, **kwargs)


@pytest.mark.parametrize("book,kind,n", TABLES)
def test_exact_threshold_each_app_type_and_size(book, kind, n):
    be = payouts.entry_break_even(book, kind, n)
    for p, good in ((be - .0001, False), (be, False), (be + .0001, True)):
        out = sq.build(pool([p] * n, book), opts(n, kind, book))
        assert bool(out["slips"]) is good
        if not good:
            assert "payout" in out["shortage"]
        elif book == "underdog" and kind == "flex" and n == 4:
            assert out["slips"][0]["payout"] is None and "differ" in out["slips"][0]["why"]


@pytest.mark.parametrize("book,kind,n", TABLES)
def test_mixed_chances_and_push_mass_against_independent_enumeration(book, kind, n):
    masses = [(.52 + .02*i, .91 + .01*i) for i in range(n)]
    tier = payouts.tiers(book, kind, n)
    total = 0.
    for hits in product([0, 1], repeat=n):
        weight = math.prod(w if hit else d - w for hit, (w, d) in zip(hits, masses))
        total += weight * tier.get(sum(hits), 0.)
    assert entry.decided_return(masses, entry.tiers(book, kind, n)) == pytest.approx(total)


def test_real_generator_high_letters_still_need_entry_support(monkeypatch):
    rows = [row(str(i), .62, grade="A") for i in range(3)]  # ranked at .56 in the absence of results
    original = deepcopy(rows)
    assert not generate(monkeypatch, rows)["slips"]          # 3 x .56² = .9408
    assert generate(monkeypatch, rows, size=3)["slips"]    # 6 x .56³ = 1.053696
    assert not generate(monkeypatch, rows, size=3, entry_type="flex")["slips"]
    assert rows == original
    monkeypatch.setenv("SCOUT_SELECTION_PRICE", "0")
    assert generate(monkeypatch, rows)["slips"]


@pytest.mark.parametrize("book,mult", [("underdog", None), ("underdog", 1.01), ("prizepicks", .99),
                                        ("prizepicks", True), ("underdog", float("nan"))])
def test_unknown_or_modified_offer_cannot_win_on_rank(book, mult):
    legs = pool([.77, .67, .65], book)
    legs[0]["multiplier"] = mult
    b = sq.build(legs, opts(book=book, kind=sq.ENTRY_TYPES[book][0]))
    assert b["slips"][0]["legs"] == legs[1:]


def test_price_check_finds_alternative_and_keeps_reuse_penalties_out_of_chance():
    legs = pool([.65, .62, .60])
    legs[0]["selection_score"] = .51
    legs[1]["last"] = 20.
    legs[2]["worth"] = .4
    expected = deepcopy(legs)
    got = sq.build(legs, opts())["slips"][0]
    assert got["legs"] == legs[1:] and got["all_hit"] == pytest.approx(.62 * .60)
    assert legs == expected
    # The anchor cannot make a weak combination pass. Neither can packing.
    assert not slip_modes.build_around(legs, opts(), legs[0])["slips"]
    packed = sq.build(legs, {**opts(), "count": 2, "no_repeat_players": True})["slips"]
    assert len(packed) == 1 and packed[0]["legs"] == legs[1:]


def test_one_leg_below_equal_chance_threshold_can_pair_with_a_stronger_leg():
    assert sq.build(pool([.65, .54]), opts())["slips"]
    assert not sq.build(pool([.61, .54]), opts())["slips"]


def test_explicit_stack_is_research_only_and_never_prices_shared_event():
    legs = pool([.64, .63], "underdog")
    legs[1]["event"] = legs[0]["event"]
    b = sq.build(legs, opts(kind="standard", book="underdog", same_match=True))
    s = b["slips"][0]
    assert s["payout"] is s["all_hit"] is None and "Research only" in s["why"]


def test_market_copy_is_decided_but_model_rank_already_excludes_pushes():
    legs = pool([.65, .62])
    legs[0].update(line=22, p_push=.2, rank_p=.55)
    slip = sq.build(legs, opts())["slips"][0]
    assert slip["payout"] is None and slip["all_hit"] == pytest.approx(.55*.62)
    legs[0].update(market_decided=True, rank_p=.65)
    assert not sq.build(legs, opts())["slips"]  # .65 * .80 * .62 * 3 < 1


def test_dense_nonpositive_pool_prunes_before_leaf_enumeration():
    out = sq.build(pool([.51] * 180), opts(6, "flex"))
    assert not out["slips"] and out["search"]["nodes"] < 10
    assert out["search"]["exact"] and "No combination" in out["shortage"]


def test_removing_unpriced_candidates_before_search_cap_and_identical_offer_guard():
    legs = pool([.77] * 70 + [.65, .60])
    for l in legs[:70]:
        l["unpriced"] = True
    assert sq.build(legs, opts())["slips"][0]["legs"] == legs[-2:]
    legs[-1]["row_id"] = legs[-2]["row_id"]
    assert not sq.build(legs, opts())["slips"]


def test_shortage_explains_partial_fills_and_retains_structural_reasons():
    legs = pool([.61, .60, .51])
    assert "No other combination" in sq.build(legs, {**opts(), "count": 3})["shortage"]
    for l in legs:
        l["event"] = "same"
    assert "different matches" in sq.build(legs, opts())["shortage"]
    assert "other game" in slip_modes.build_around(legs, opts(), legs[0])["shortage"]
    assert "one sport" in sq.build(pool([.53, .52]), opts(mix="mixed"))["shortage"]


def test_no_repeat_search_and_enumeration_only_admit_supported_pairings():
    legs = pool([.64, .64, .53, .53])
    screen = entry.screen("prizepicks", "power", 2, legs)
    listed, complete = sq._enum_slips(legs, 2, "prizepicks", "power", False, "any", None, screen=screen)
    assert complete and len(listed) == 5
    assert all(sq.all_hit(pair) * 3 > 1 for _, pair in listed)
    out = sq.build(legs, {**opts(), "count": 2, "no_repeat_players": True})
    assert len(out["slips"]) == 2
    assert len({l["pkey"] for s in out["slips"] for l in s["legs"]}) == 4
    assert all(s["all_hit"] == pytest.approx(.64 * .53) for s in out["slips"])


@pytest.mark.parametrize("flag", ["0", "1"])
def test_zero_model_veto_survives_positive_price_and_research_fill(monkeypatch, flag):
    monkeypatch.setenv("SCOUT_UNITS_ALL", flag)
    held = row("held", .80)
    held["scout"].update(units=0, units_model=0, no_stake="model_zero")
    clear = row("other", .72)
    assert generate(monkeypatch, [row("good", .80), clear])["slips"]
    assert not generate(monkeypatch, [held, clear])["slips"]


def test_fresh_quotes_preserve_approved_table_without_inventing_joint_chance():
    legs = pool([.71, .69])
    for l in legs:
        l.update(revision="rev1", line=12.5)
    rows = [dict(key="|".join((l["sport"], l["book"], l["row_id"])), side=l["side"],
                 line=12.5, revision="rev1", basis="market", p_market=.61, ev=.05,
                 sources=[dict(kind="sportsbook", age_s=2)]) for l in legs]
    doc = dict(as_of=time.time(), rows=[*rows, dict(rows[0])])
    copy = prices.positive_pool(legs, doc)
    assert len(copy) == 2 and all(l.get("market_decided") for l in copy)
    slip = sq.build(copy, opts())["slips"][0]
    assert slip["all_hit"] is None and slip["payout"]["multiple"] == 3
    assert "ev" not in slip and all("market_decided" not in l for l in legs)
    for conflict in (dict(rows[0], p_market=.65), dict(rows[0], revision="rev2")):
        doc["rows"] = [conflict, *rows]
        assert not sq.build(prices.positive_pool(legs, doc), opts())["slips"]
        doc["rows"].reverse()
        assert not sq.build(prices.positive_pool(legs, doc), opts())["slips"]


def test_legacy_rollbacks_and_existing_approved_price(monkeypatch):
    legs = pool([.56, .56])
    for flag, guard in (("1", "0"), ("0", "1"), ("1", "1"), ("0", "0")):
        monkeypatch.setenv("SCOUT_SELECTION_PRICE", flag)
        monkeypatch.setenv("SCOUT_PRICE_GUARD", guard)
        assert bool(sq.build(legs, opts())["slips"]) is (flag == guard == "0")
    legs[0]["p_push"] = .02
    assert sq.build(legs, opts())["slips"][0]["payout"]["multiple"] == 3


def test_missing_or_conflicting_tables_do_not_generate(monkeypatch):
    assert entry.tiers("prizepicks", "flex", 2) is None
    monkeypatch.setattr(payouts, "tiers", lambda *args: {2: 99.})
    out = sq.build(pool([.80, .80]), opts())
    assert not out["slips"] and "unavailable" in out["shortage"]


def test_live_generator_rejects_positive_rank_when_the_same_entry_misses_on_published_chances(monkeypatch):
    # A favorable band can lift all three ranks above 55.39%. The underlying
    # .54 predictions meet the 2-pick reference and miss this exact Flex entry.
    table = {"sport_bands": {"nba": [dict(lo=.52, hi=.55, n=400, observed=.58,
                                        printed=.54, name="52-55%")]}}
    rows = [row(str(i), .54, book="underdog", grade="B") for i in range(3)]
    def request():
        return generate(monkeypatch, rows, table=table, platform="underdog", entry_type="flex", size=3)
    monkeypatch.setenv("SCOUT_SELECTION_PRICE", "0")
    old, = request()["slips"]
    rates = entry.tiers("underdog", "flex", 3)
    assert entry.decided_return([(l["rank_p"], 1.) for l in old["legs"]], rates) > 1
    assert entry.decided_return([(l["p"], 1.) for l in old["legs"]], rates) == pytest.approx(.95038272)
    for flag in ("SCOUT_SELECTION_PRICE", "SCOUT_PRICE_GUARD"):
        monkeypatch.setenv(flag, "1")
        out = request()
        assert not out["slips"] and "base payout" in out["shortage"]
        monkeypatch.setenv(flag, "0")


def test_two_complete_scenarios_do_not_invent_a_per_leg_minimum():
    legs = pool([.68,.54])
    legs[0]["rank_p"], legs[1]["rank_p"] = .54,.68
    # Both .68 * .54 * 3 > 1. An artificial third case .54 * .54 fails.
    assert sq.build(legs, opts())["slips"]
    legs[0]["p"] = .60
    assert not sq.build(legs, opts())["slips"]
    assert not slip_modes.build_around(legs, opts(), legs[1])["slips"]


def test_model_bound_remains_fast_for_dense_below_base_slate():
    legs = pool([.62] * 180)
    for leg in legs:
        leg["p"] = .54
    out = sq.build(legs, opts(3, "flex"))
    assert not out["slips"] and out["search"]["exact"] and out["search"]["nodes"] < 10


def test_exact_book_scenario_is_not_replaced_with_a_model():
    legs = pool([.55,.55])
    for leg in legs:
        leg.update(rank_p=.62, market_decided=True)
    assert sq.build(legs, opts())["slips"]
    del legs[0]["market_decided"]
    assert not sq.build(legs, opts())["slips"]


@pytest.mark.parametrize("sport,extra,conditional", [
    ("nba", {"price_basis": "sports-decided-rank-1"}, False),
    ("nfl", {"price_basis": "sports-decided-rank-1", "board": True}, False),
    ("cs2", {"price_basis": "cs2-decided-rank-1"}, True),
    ("dota", {}, True), ("nhl", {}, True), ("tennis", {}, True),
    ("cs2", {}, False)
])
def test_original_push_mass_is_applied_exactly_once(sport,extra,conditional):
    legs = pool([.62,.60])
    legs[0].update(sport=sport, p_push=.2, line=22, rank_p=.60, **extra)
    # .62*.60 clears. .62*.80*.60 does not.
    assert bool(sq.build(legs, opts())["slips"]) is not conditional


@pytest.mark.parametrize("bad", [None, True, float("nan"), .5, 1.0])
def test_missing_or_invalid_forecast_cannot_win_on_a_rank(bad):
    legs = pool([.72,.69,.64])
    legs[0]["p"] = bad
    assert sq.build(legs, opts())["slips"][0]["legs"] == legs[1:]
