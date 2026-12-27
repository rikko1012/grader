"""Detect sustained regressions on live publication aggregates without exposing a player or an offer."""
from copy import deepcopy
import json

import pytest

import member_coverage as audit
import site_watch as sw
from tests.test_member_watch_1226 import NOW, sample, summary


def offers(n=20):
    return [sample(rid=f"private-offer-{i}") for i in range(n)]


def read(rows, memory, dt=0):
    return audit.assess("nba", summary(*rows, at=NOW + dt), memory, NOW + dt, 3600)


def remove(rows, field, n):
    for r in rows[:n]:
        if field == "history":
            r.pop("history")
        elif field == "no_games":
            r["history"] = {"l10": {"n": 0, "over": 0, "under": 0}}
        else:
            r["scout"].pop("projection")


@pytest.mark.parametrize("field", ["history", "no_games", "projection"])
def test_order_independent_partial_market_regression_reaches_one_existing_incident(field):
    rows, state = offers(), sw.fresh_state()

    def step(dt):
        data = summary(*rows, at=NOW+dt)
        seen = sw._coverage({"coverage": {"nba": data}}, state["mem"], 3600, NOW+dt)["coverage_nba"]
        return seen, sw.update(state, {"coverage_nba": seen}, NOW+dt)

    assert step(0)[0].level == "good"
    remove(rows, field, 5)
    rows.reverse()
    seen, events = step(300)
    assert seen.level == "wrong" and seen.still and not events
    assert "5" in seen.note and "lost" in seen.note.lower()
    state = sw._loaded(json.loads(json.dumps(state)), NOW+300)
    assert "private-offer-" not in json.dumps(state) and "private-id" not in json.dumps(state)
    assert step(600)[1] == [("wrong", "coverage_nba")]
    assert step(900)[0].level == "wrong" and not step(1200)[1]
    rows = offers()
    assert step(1500)[0].level == "good"
    assert step(2100)[1] == [("over", "coverage_nba")]


@pytest.mark.parametrize("n", [1, 4, 5])
def test_even_one_small_verified_regression_is_visible_below_the_severity_threshold(n):
    rows, memory = offers(24), {}
    read(rows, memory)
    remove(rows, "history", n)
    for dt in (60, 660):
        level, note, _ = read(rows, memory, dt)
        assert level == "look" and f"lost history {n}" in note.lower()


def test_one_rotating_offer_preserves_review_of_ninety_percent_drop_without_claiming_identity():
    rows, memory = offers(), {}
    read(rows, memory)
    rows[-1] = sample(rid="new-player")
    remove(rows, "history", 18)
    for dt in (60, 660):
        level, note, _ = read(rows, memory, dt)
        assert level == "look" and "changed offers" in note.lower() and "18" in note
    assert read(offers(), memory, 700)[0] == "good"


def test_cold_rookies_empty_slate_and_research_projection_with_no_allocation_never_page():
    rows, memory = offers(), {}
    remove(rows, "no_games", len(rows))
    for r in rows:
        r.update(research_only=True, slip_ok=False)
        r["scout"].update(ap="books", units_model=0, units=.5)
    for dt in (0, 300, 900):
        assert read(rows, memory, dt)[0] == "look"
    assert read([], memory, 1200)[0] == "unknown"
    assert read([], memory, 1500)[0] == "off"


def test_replacing_an_entire_slate_with_unseen_players_cannot_prove_lost_history():
    memory = {}
    assert read(offers(), memory)[0] == "good"
    rookies = [sample(rid=f"rookie-{i}") for i in range(20)]
    for r in rookies:
        r["event"].update(id="other-game", start_utc=NOW + 36000)
    remove(rookies, "no_games", 20)
    assert read(rookies, memory, 60)[0] == "look"
    assert read(rookies, memory, 600)[0] == "look"


def test_lower_offer_counts_alone_do_not_invent_a_loss_of_existing_history():
    memory = {}
    assert read(offers(), memory)[0] == "good"
    level, note, pending = read(offers(8), memory, 60)
    assert level != "wrong" and "lost history" not in note.lower() and not pending


def test_a_previous_complete_outage_does_not_transfer_to_the_next_game():
    memory = {}
    old = offers()
    read(old, memory)
    remove(old, "history", len(old))
    assert read(old, memory, 60)[0] == "wrong"
    fresh = offers()
    for row in fresh:
        row["event"].update(id="next-game", start_utc=NOW + 3 * 86400)
    remove(fresh, "no_games", len(fresh))
    assert read(fresh, memory, 360)[0] == "look"


@pytest.mark.parametrize("case", ["missing_both", "real_model", "slip"])
def test_positive_unsupported_stakes_are_reported_without_marking_projected_research(case):
    r = sample()
    r["history"] = {"l5": None, "l10": None, "l20": None, "recent": [], "avg": None}
    r.update(research_only=True, slip_ok=False)
    r["scout"].update(units=.5, units_model=0, ap="usual", ga="ga-1")
    if case == "missing_both":
        r["scout"].pop("projection")
    elif case == "real_model":
        r.update(research_only=False)
        r["scout"]["units_model"] = .5
    else:
        r["slip_ok"] = True
    level, note, pending = read([r], {})
    assert level == "wrong" and "unsupported stakes 1" in note and pending
    r["scout"].update(units=0, units_model=0)
    r.update(research_only=True, slip_ok=False, manual_track=True)
    assert read([r], {})[0] == "look"


@pytest.mark.parametrize("case", ["prior", "pair", "missing_sport_forecast"])
def test_an_average_cannot_cover_an_event_mismatch_or_missing_joint_allocation(case):
    r = sample()
    r["scout"].update(units=.5, units_model=0)
    r.update(slip_ok=False, research_only=True)
    if case == "prior":
        r["history"]["prior_only"] = True
    elif case == "missing_sport_forecast":
        r["scout"]["read_rev"] = "no-forecast"
    else:
        r.update(inventory_only=True)
        r["market"]["stat"] = "pp_combo_points"
    level, note, pending = read([r], {})
    assert level == "wrong" and "unsupported stakes 1" in note and pending
    r["scout"]["units"] = 0
    assert read([r], {})[0] != "wrong"
    if case == "missing_sport_forecast":
        assert "No matched sport forecast 1" in read([r], {})[1]
    r["slip_ok"] = True
    assert "slip without evidence 1" in read([r], {})[1]


def test_single_transient_read_recovers_before_public_announcement():
    rows, state = offers(), sw.fresh_state()
    clean = deepcopy(rows)
    for dt in (0, 300, 600):
        if dt == 300:
            remove(rows, "projection", 8)
        if dt == 600:
            rows = clean
        data = summary(*rows, at=NOW+dt)
        x = sw._coverage({"coverage": {"nba": data}}, state["mem"], 3600, NOW+dt)["coverage_nba"]
        assert x.level == ("wrong" if dt == 300 else "good")
        assert not sw.update(state, {"coverage_nba": x}, NOW+dt)
    assert not state["open"]


@pytest.mark.parametrize("n", [2, 5])
def test_continued_missing_form_names_at_most_three_markets_and_recovers(n):
    memory = {}
    stats = ["pass_att", "pass_int", "pass_cmp", "pass_yds", "rush_att"][:n]
    rows = [sample("nfl", rid=f"private-offer-{i}") for i in range(n)]
    for stat, row in zip(stats, rows):
        row.update(inventory_only=True, research_only=True, slip_ok=False)
        row["market"].update(stat=stat, period="q1")
    keys = sorted(f"prizepicks|{stat}|q1" for stat in stats)

    def check(batch, dt):
        board = summary(*batch, sport="nfl", at=NOW + dt)
        return audit.assess("nfl", board, memory, NOW + dt, 3600)

    clean = deepcopy(rows)
    check(clean, 0)
    remove(rows, "history", n)
    assert check(rows, 300)[0] == "wrong"
    level, note, pending = check(rows, 600)
    assert level == "wrong" and pending
    assert f"Missing recent form for {n} previous markets ({', '.join(keys[:3])})" in note
    assert all(k not in note for k in keys[3:])
    assert "private-offer" not in note and "private-id" not in note
    assert check(clean, 900)[0] != "wrong"
