"""A late recovery cannot supply player yards. Verify only untouched earlier plays or a real interception."""
from copy import deepcopy
import json

import pytest

from history_point import offer_stats
from sports import listed_stats as scores


def snap(seq, period, kind, yards, **roles):
    return dict(seq=seq, play_id=str(seq), period=period, type=kind, yards=yards,
                athletes=json.dumps([dict(id=actor, role=role) for role, actor in roles.items()]))


def rushing(self_fumble=True):
    plays = [snap(1, 1, "Rush", 4, rusher="7"),
             snap(2, 2, "Rush", 12, rusher="7"),
             snap(3, 2, "Fumble Recovery (Own)", 6 if self_fumble else -5, rusher="7",
                  fumbler="7" if self_fumble else "8", recoverer="7"),
             snap(4, 3, "Rush", 2, rusher="7"),
             snap(5, 4, "Rush", 3, rusher="7")]
    total = dict(rush_att=5, rush_yds=27 if self_fumble else 21, rush_td=0, longest_rush=12)
    return plays, total


def passing():
    plays = [snap(1, 1, "Pass Reception", 32, passer="7", receiver="9"),
             snap(2, 2, "Pass Reception", 29, passer="7", receiver="9"),
             snap(3, 3, "Pass Incompletion", 0, passer="7"),
             snap(4, 4, "Pass Reception", 30, passer="7", receiver="9"),
             snap(5, 4, "Fumble Recovery (Own)", 7, passer="7", passDefender="8",
                  fumbler="8", returner="8", recoverer="10")]
    total = dict(pass_att=5, pass_yds=91, pass_cmp=3, pass_td=0, pass_int=1)
    return plays, total


def game(plays, total):
    return scores.football(plays, {"7": total}, with_fantasy=True, parts=True)["7"]


@pytest.mark.parametrize("self_fumble", [False, True])
def test_only_the_recorded_first_run(self_fumble):
    plays, total = rushing(self_fumble)
    original = deepcopy((plays, total))
    record = game(plays, total)
    assert record["full_game"] == {offer_stats.FIRST_RUSH: 4}
    assert not any("rush_yds" in per for per in record.values())
    assert (plays, total) == original


def test_later_return_fumble_confirms_attempt_and_cannot_add_yards():
    plays, total = passing()
    record = game(plays, total)
    assert record["full_game"][offer_stats.PASS_30] == 2
    assert record["full_game"][offer_stats.PASS_20] == 3
    assert record["q4"]["pass_yds"] == 30
    assert not any(k in record["full_game"] for k in
                   ("consecutive_cmp", "first_10_cmp", offer_stats.PP_NFL, offer_stats.UD_POINTS))
    plays[-1]["yards"] = 53
    assert game(plays, total) == record


@pytest.mark.parametrize("source", [rushing, passing])
@pytest.mark.parametrize("change", ["no_definitive_role", "wrong_role", "duplicate", "opponent", "touchdown",
    "penalty", "scoring", "lateral", "receiver", "kicker", "punter", "scorer", "missing_period", "bad_sequence", "duplicate_id", "extra_fumble"])
def test_invalid_recovery_never_supplies_a_split(source, change):
    ps, total = source()
    terminal = ps[2] if source is rushing else ps[-1]
    roles = json.loads(terminal["athletes"])
    if change == "no_definitive_role":
        roles = [r for r in roles if r["role"] != "fumbler"]
    elif change == "wrong_role":
        roles[0]["id"] = "8"
    elif change == "duplicate":
        roles.append(roles[0])
    elif change == "opponent":
        terminal["type"] = "Fumble Recovery (Opponent)"
    elif change == "touchdown":
        terminal["scoring_type"] = "touchdown"
    elif change in ("scoring", "penalty"):
        terminal[change] = 1
    elif change in ("lateral", "receiver", "kicker", "punter", "scorer"):
        roles.append(dict(role=change, id="5"))
    elif change == "missing_period":
        ps[0]["period"] = 2
    elif change == "bad_sequence":
        ps[0]["seq"] = ps[1]["seq"]
    elif change == "duplicate_id":
        ps[0]["play_id"] = ps[1]["play_id"]
    elif change == "extra_fumble":
        ps.append(dict(terminal, seq=6, period=4, play_id="6"))
    terminal["athletes"] = json.dumps(roles)
    data = game(ps, total)["full_game"]
    assert not set(data).intersection({offer_stats.FIRST_RUSH, offer_stats.PASS_20, offer_stats.PASS_30})


@pytest.mark.parametrize("failure", ["first", "initial_flag", "bad_longest", "bad_td", "fractional", "wrong_yards",
                                     "wrong_count", "range", "different_recoverer", "passer", "return"])
def test_first_carry_is_never_inferred(failure):
    ps, total = rushing()
    bad = ps[2]
    if failure == "first":
        ps[0]["type"], bad["type"] = bad["type"], ps[0]["type"]
        ps[0]["athletes"], bad["athletes"] = bad["athletes"], ps[0]["athletes"]
    elif failure == "initial_flag":
        ps[0]["penalty"] = 1
    elif failure == "bad_longest":
        total["longest_rush"] = 11
    elif failure == "bad_td":
        total["rush_td"] = 1
    elif failure == "fractional":
        bad["yards"] = 6.5
    elif failure == "wrong_yards":
        total["rush_yds"] = 26
    elif failure == "wrong_count":
        total["rush_att"] = 6
    elif failure == "range":
        bad["yards"] = 120
    else:
        roles = json.loads(bad["athletes"])
        if failure == "different_recoverer":
            roles[-1]["id"] = "9"
        else:
            roles.append(dict(role="passer" if failure == "passer" else "returner", id="7"))
        bad["athletes"] = json.dumps(roles)
    assert offer_stats.FIRST_RUSH not in game(ps, total)["full_game"]


@pytest.mark.parametrize("failure", ["pass_int", "pass_yds", "pass_cmp", "pass_td", "pass_att", "no_return",
                                      "different_defender", "rushing", "interception", "overtime"])
def test_no_credit_for_unproven_interception(failure):
    ps, total = passing()
    terminal = ps[-1]
    roles = json.loads(terminal["athletes"])
    if failure in total:
        total[failure] += 1
    elif failure == "no_return":
        roles = [r for r in roles if r["role"] != "returner"]
    elif failure == "different_defender":
        roles[1]["id"] = "15"
    elif failure == "rushing":
        roles.append(dict(role="rusher", id="7"))
    elif failure == "interception":
        ps[2]["type"] = "Pass Interception Return"
    elif failure == "overtime":
        ps[3]["yards"] = 29
        ps.append(snap(6, 5, "Pass Reception", 1, passer="7", receiver="9"))
        total.update(pass_att=6, pass_cmp=4)
    terminal["athletes"] = json.dumps(roles)
    assert offer_stats.PASS_30 not in game(ps, total)["full_game"]
