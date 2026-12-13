"""Standard, exact, single-player research. No live model, slips or outcome mutations."""

import pytest
from sports import listed, listed_research as research, listed_stats as scores, nba_observed
from sports.tests.test_nba_box_observations_1213 import box, replay, offer
from sports.tests.test_period_inventory_1213 import play

FP = "pp_3667b89283deb190"
DUNK = "pp_20c1d8da86b0b36a"
ORB = "pp_d8d652b6f9fbf9f4"
DRB = "pp_62cc355829ccd5ae"
OBSERVED = {FP: "Fantasy Score", DUNK: "Dunks", ORB: "Offensive Rebounds", DRB: "Defensive Rebounds"}


@pytest.mark.parametrize("key,label", OBSERVED.items())
def test_observed_contract_isolated_from_other_sources_and_periods(key, label):
    assert listed.stat_key("nba", label, label, True) == key
    good = offer(key, label)
    assert nba_observed.admissible("nba", good)
    assert not nba_observed.admissible("nfl", good)
    assert not nba_observed.admissible("nba", offer(key, label + "s"))
    assert not nba_observed.admissible("nba", offer(key, label, combo=True))
    assert not nba_observed.admissible("nba", offer(key.replace("pp_", "ud_"), label))
    assert not nba_observed.admissible("nba", offer(key, label, "q1"))
    assert nba_observed.admissible("nba", offer(key, label, "first_half")) == (key == FP)


def test_exact_full_game_output_and_no_derived_chances(tmp_path):
    rows = [offer(k, name) for k, name in OBSERVED.items() if k != DUNK]
    facts = box()
    out = replay(tmp_path, rows, facts)
    for r, val in zip(rows, (35.7, facts["offensiveRebounds"], facts["defensiveRebounds"])):
        pid, series, point = out[research.binding("nba", r)]
        assert pid == "77" and [x[2] for x in series] == [val] * 3
        assert point["projection"] == pytest.approx(val)
        assert not {"p_side", "grade", "units", "stake"} & point.keys()


@pytest.mark.parametrize("field", ["offensiveRebounds", "defensiveRebounds", "rebounds", "assists", "blocks", "steals", "turnovers"])
def test_missing_is_never_zero(field):
    facts = box()
    facts[field] = None
    out = nba_observed.observed(facts)
    assert FP not in out
    if "rebound" in field.lower():
        assert ORB not in out and DRB not in out
    else:
        assert out[ORB] + out[DRB] == facts["rebounds"]


def stats():
    return dict(points=5, minutes=25, fieldGoalsMade=2, fieldGoalsAttempted=3, threePointFieldGoalsMade=1,
                threePointFieldGoalsAttempted=1, freeThrowsMade=0, freeThrowsAttempted=0, fouls=2,
                rebounds=1, offensiveRebounds=0, defensiveRebounds=1, assists=1, turnovers=1, blocks=1, steals=1)


def events():
    p = [("9", "")]
    both = [("5", ""), ("9", "")]
    return [
        play(1, 1, "Driving Dunk Shot", p, scoring=1, shooting=1, score_value=2, text="X makes driving dunk"),
        play(2, 1, "Defensive Rebound", p),
        play(3, 1, "Jump Shot", both, scoring=1, shooting=1, score_value=2, text="A makes jumper (X assists)"),
        play(4, 2, "Jump Shot", both, scoring=0, shooting=1, score_value=0, text="X blocks A's 15-foot shot"),
        play(5, 2, "Bad Pass\nTurnover", both, text="A turnover (X steals)"),
        play(6, 2, "Traveling", p, text="X traveling turnover"),
        play(7, 3, "Dunk Shot", p, scoring=0, shooting=1, score_value=0, text="X misses dunk"),
        play(8, 4, "Jump Shot", p, scoring=1, shooting=1, score_value=3, text="X makes three"),
    ]


def period(plays, facts):
    box = scores.box("nba", facts)
    box.update(nba_observed.observed(facts))
    assert scores.valid_plays(plays, len(plays))
    return scores.basketball(plays, {"9": box}, set())["9"]


def test_exact_half_and_made_dunk():
    parts = period(events(), stats())
    assert parts["first_half"][FP] == 9.7
    assert parts["full_game"][DUNK] == 1
    assert FP not in parts["q1"] and FP not in parts["second_half"]
    assert DUNK not in parts["first_half"]
    assert nba_observed.observed(stats())[FP] == 12.7


@pytest.mark.parametrize("k", ["turnovers", "steals", "blocks", "assists"])
def test_conflicting_event_or_box_total_excludes_only_affected_market(k):
    facts = stats()
    facts[k] += 1
    parts = period(events(), facts)
    assert FP not in parts["first_half"]
    assert parts["first_half"]["points"] == 2
    assert parts["full_game"][DUNK] == 1


def test_incomplete_team_plays_and_ambiguous_attempts():
    logs = events()
    logs[4]["athletes"] = "[]"
    assert FP not in period(logs, stats())["first_half"]
    logs = events()
    logs[0]["type"] = "Jump Shot"
    assert DUNK not in period(logs, stats()).get("full_game", {})


def test_zero_dunks_and_negative_half_are_possible():
    log = events()
    log[0].update(type="Layup Shot", text="X makes layup")
    assert period(log, stats())["full_game"][DUNK] == 0
    log = [play(1, 1, "Traveling", [("9", "")], text="X traveling turnover")]
    log += [play(q, q, "Timeout") for q in (2, 3, 4)]
    facts = dict.fromkeys(stats(), 0)
    facts.update(minutes=1, turnovers=1)
    assert period(log, facts)["first_half"][FP] == -1


def test_independent_switch_keeps_old_underdog_calculations(monkeypatch):
    monkeypatch.setenv("SPORTS_NBA_EXTRA_RESULTS_1213", "0")
    assert not nba_observed.admissible("nba", offer(FP, OBSERVED[FP]))
    out = nba_observed.observed(stats())
    assert not OBSERVED.keys() & out.keys()
    assert out[nba_observed.UD_FANTASY] == 12.7


@pytest.mark.parametrize("key", ["type", "text"])
def test_corrupt_dunk_event_cannot_cost_an_independent_period(key):
    log = events()
    log[0][key] = 35
    parts = period(log, stats())
    assert DUNK not in parts.get("full_game", {})
    assert parts["first_half"]["points"] == 2


def test_all_six_totals_include_overtime_but_the_half_cannot_include_it():
    log = events() + [play(9, 5, "Jump Shot", [("9", "")], scoring=1, shooting=1,
                           score_value=3, text="X makes three")]
    assert FP not in period(log, stats())["first_half"]
    facts = stats()
    facts.update(points=8, fieldGoalsMade=3, fieldGoalsAttempted=4,
                 threePointFieldGoalsMade=2, threePointFieldGoalsAttempted=2)
    parts = period(log, facts)
    assert parts["first_half"][FP] == 9.7
    assert parts["full_game"][DUNK] == 1
