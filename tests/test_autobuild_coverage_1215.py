"""Safety and coverage for event-constrained Auto-build slates."""

import pytest

import slip_quality as sq
from tests.test_slip_quality import build, legs_of, rec


def pile(n=70, **kwargs):
    return [rec(f"p{i}", "same", 0.725 - i / 10000, **kwargs) for i in range(n)]


def test_dense_top_event_does_not_hide_a_complete_prizepicks_entry():
    rows = pile() + [rec(f"away{i}", f"away{i}", 0.65 - i / 1000) for i in range(8)]
    b = build(rows, size=6, count=1)
    assert len(b["slips"]) == 1
    ls = b["slips"][0]["legs"]
    assert {l["player"] for l in ls} == {"p0", *(f"away{i}" for i in range(5))}
    assert not sq.problems(ls, "prizepicks", "power", False)
    assert b["search"]["nodes"] <= sq.NODE_LIMIT + 1


@pytest.mark.parametrize(
    "book,entry,mix", [("prizepicks", "power", "single"), ("underdog", "standard", "any")]
)
def test_single_sport_entries_can_reach_the_other_sport(book, entry, mix):
    rows = pile(book=book) + [
        rec(
            f"n{i}",
            f"alt{i}",
            0.622 - i / 1000,
            book=book,
            sport="nba",
            grade="A",
            stat="points",
            period="full_game",
        )
        for i in range(6)
    ]
    b = build(rows, size=3, count=1, platform=book, entry_type=entry, mix=mix, research_ok=True)
    assert b["slips"]
    legs = b["slips"][0]["legs"]
    assert {l["sport"] for l in legs} == {"nba"} and len({l["event"] for l in legs}) == 3
    assert not sq.problems(legs, book, entry, False)


def test_first_six_events_with_stacked_teammates_cannot_hide_the_best_standard_alternative():
    rows = pile() + [rec(f"alt{i}", f"alt{i}", 0.6 - i / 1000) for i in range(14)]
    a = build(rows, size=3, count=3, no_repeat=True)
    assert len(a["slips"]) == 3
    keys = [l["prop"] for s in a["slips"] for l in s["legs"]]
    assert len(keys) == len(set(keys)) == 9
    assert all(len({l["event"] for l in s["legs"]}) == 3 for s in a["slips"])
    assert [[l["key"] for l in s["legs"]] for s in a["slips"]] == [
        [l["key"] for l in s["legs"]] for s in build(rows[::-1], size=3, count=3, no_repeat=True)["slips"]
    ]


def test_candidate_bound_is_not_an_exhaustive_claim():
    # Every event is different but the same team. A bounded search cannot
    # prove a shortage unless it considered *all* alternatives.
    rows = [rec(f"p{i}", f"event{i}", 0.75 - i / 10000, team="A") for i in range(300)]
    legs, _ = legs_of(rows)
    assert len(sq._search_pool(legs, "any", lambda _: 0)) < len(legs)
    b = build(rows, size=2, count=1)
    assert not b["slips"] and not b["search"]["exact"]
    assert "limit" in b["shortage"]


def test_reserve_keeps_all_line_and_stake_filters():
    rows = pile() + [
        rec("m", "missed", 0.64, units=0),
        rec("n", "bad", 0.64, offered=False),
        rec("h", "held", 0.64, hold={"short": "out"}),
        rec("g", "gob", 0.67, line_type="goblin"),
        rec("d", "good", 0.60),
    ]
    b = build(rows, size=2, count=1, lines="standard")
    assert {l["player"] for l in b["slips"][0]["legs"]} == {"p0", "d"}


@pytest.mark.parametrize("sport,basis", [("nfl", "incl_push"), ("nba", "excl_push")])
@pytest.mark.parametrize("rollback", [False, True])
def test_decided_result_band_and_true_all_win_mass(monkeypatch, sport, basis, rollback):
    # The saved sports Results bands use lean_p = ps/(ps+po_). Both
    # current wire formats have raw Over, Under and Push summing to 1.
    # A literal raw .56 here belongs to the 70% no-push band.
    row = rec(
        "W",
        "event",
        0.56,
        sport=sport,
        stat="points" if sport == "nba" else "rec",
        grade="A",
        period="full_game",
        line=4.0,
        p_push=0.20,
    )
    row["scout"]["chance_basis"] = basis
    if basis == "excl_push":
        row["scout"]["shown"] = {"p_side": 0.7, "p_push": 0.2}
    monkeypatch.setenv("SLIP_RESEARCH_PUSH", "1")
    if rollback:
        monkeypatch.setenv("SCOUT_BATCH_PUSH_BASIS", "0")
    bands = [
        {"lo": 0.55, "hi": 0.60, "name": "55-60%", "observed": 0.52, "n": 100, "printed": 0.57},
        {"lo": 0.65, "hi": 1.0001, "name": "65%+", "observed": 0.62, "n": 100, "printed": 0.72},
    ]
    table = {"k": 100, "sport_bands": {sport: bands}}
    leg = sq.make_leg(row, table)
    assert leg["band"]["band"] == ("55-60%" if rollback else "65%+")
    expected = 0.8 * (0.52 + 0.53) / 2 if rollback else 0.8 * (0.62 + 0.60) / 2
    assert leg["rank_p"] == pytest.approx(expected)
    assert leg["p"] == 0.56
    assert sq.all_hit([leg, dict(leg, event="other")]) == pytest.approx(expected**2)
    assert sq.all_hit([leg, leg]) is None


def test_whole_line_prior_without_a_band_is_applied_to_the_same_outcome_space():
    row = rec(
        "W", "event", 0.56, sport="nba", stat="points", grade="A", period="full_game", line=4.0, p_push=0.20
    )
    row["scout"]["chance_basis"] = "excl_push"
    leg = sq.make_leg(row, None)
    assert leg["rank_p"] == pytest.approx(0.48)
    assert leg["band"] is None


@pytest.mark.parametrize(
    "push,under", [(0.2, 0.3), (0.2, None), (0.6, -0.16), (0.2, float("nan")), (1.0, 0.0)]
)
def test_bad_three_way_distribution_cannot_enter_search(push, under):
    row = rec(
        "W", "event", 0.56, sport="nba", stat="points", grade="A", period="full_game", line=4.0, p_push=push
    )
    row["scout"].update(chance_basis="excl_push", p_under=under)
    legs, why = legs_of([row], research_ok=True)
    assert legs == [] and why == {"chance": 1}


@pytest.mark.parametrize("under,valid", [(0.463, True), (0.4628, True), (0.4631, False), (0.46299, False)])
def test_legacy_three_mass_rounding_never_widens_modern_precision(under, valid):
    row = rec(
        "W", "event", 0.3673, sport="nba", stat="assists", grade="B", period="full_game", line=4.0, p_push=0.1698
    )
    row["scout"].update(chance_basis="excl_push", p_under=under)
    legs, why = legs_of([row], research_ok=True)
    assert bool(legs) == valid, why
    if not valid:
        assert why == {"chance": 1}


def test_every_player_once_across_different_stats_and_periods():
    rows = [
        rec("r", "e", 0.76),
        rec("r", "e", 0.75, stat="hs"),
        rec("a", "aa", 0.7),
        rec("b", "bb", 0.66),
        rec("c", "cc", 0.62),
    ]
    legs, _ = legs_of(rows)
    options = {
        "size": 2,
        "count": 3,
        "platform": "prizepicks",
        "entry_type": "power",
        "no_repeat_players": True,
    }
    batch = sq.build(legs, options)
    assert len(batch["slips"]) == 2
    ll = [l for s in batch["slips"] for l in s["legs"]]
    assert len({l["pkey"] for l in ll}) == 4
    assert all(l in legs and len(l["prop"]) == 5 for l in ll)
    assert next(l for l in ll if l["pkey"] == "r")["stat"] == "kills"
    assert "player" in batch["shortage"].lower()


def test_player_mode_checks_count_and_cache_is_separate():
    import workspace_api as api

    query = {"platform": "prizepicks", "picks": "2", "slips": "3", "sports": "cs2", "repeats": "players"}
    opts, why = api._gen_opts(query, {"cs2": True})
    assert not why and opts["no_repeat_players"] and opts["no_repeat"]
    legs, _ = legs_of([rec("r", "e", 0.72), rec("r", "e", 0.74, stat="hs"), rec("p", "p", 0.65)])
    summary = api._eligible(opts, legs)
    assert summary["players"] == 2 and summary["props"] == 3 and summary["need"]["legs"] == 6
    stale, why = api._gen_opts(dict(query, repeats="none"), {"cs2": True})
    assert not why and not stale.get("no_repeat_players")


def test_solver_cannot_claim_an_event_repetition_is_a_repeated_prop():
    rows = [rec("p1", "e", 0.65), rec("p2", "e", 0.6), rec("p3", "other", 0.63), rec("p4", "other", 0.61)]
    batch = build(rows, size=2, count=2, no_repeat_players=True)
    assert len(batch["slips"]) == 2
    assert all(len({l["event"] for l in s["legs"]}) == 2 for s in batch["slips"])
    assert len({l["pkey"] for s in batch["slips"] for l in s["legs"]}) == 4


@pytest.mark.parametrize("input_mode", ["incomplete", "shared", "soccer", "reused"])
def test_explanation_never_invents_evidence_or_independence(input_mode):
    ordered, _ = legs_of([rec("left", "g1", 0.63), rec("right", "g2", 0.62)])
    if input_mode == "shared":
        ordered[1]["event"] = ordered[0]["event"]
    if input_mode == "soccer":
        ordered[0].update(sport="soccer", research=True, band=None)
    why = sq.why_line(ordered, len(ordered), True, input_mode == "reused", exact=input_mode != "incomplete")
    assert "NBA/NFL" not in why
    if input_mode == "soccer":
        assert "SOCCER" in why
    else:
        assert "Best all-hit" not in why
        assert {"incomplete": "limited search", "shared": "no combined probability", "reused": "penalty"}[
            input_mode
        ] in why
