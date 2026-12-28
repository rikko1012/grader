"""Contract checks with controlled synthetic pregame histories, never performance evidence."""
from copy import deepcopy
from datetime import datetime, timedelta, timezone

import pytest

from sports.model import prop_unlock, universal_projector as projector


# Two legal observations per stat. Lines are deliberately separate from the history.
VALUES = {
    "nba": {
        "points": (16, 26), "rebounds": (5, 11), "assists": (4, 8), "threes": (1, 4),
        "steals": (0, 2), "blocks": (0, 1), "turnovers": (1, 3),
    },
    "nfl": {
        "pass_yds": (180, 271), "pass_att": (23, 27), "pass_cmp": (15, 19), "pass_td": (1, 3),
        "pass_int": (0, 1), "rush_yds": (25, 68), "rush_att": (8, 15), "rec": (2, 6),
        "rec_yds": (17, 44), "targets": (3, 9), "longest_reception": (10, 24),
        "longest_rush": (8, 17), "longest_completion": (32, 45), "kicking_points": (4, 8),
        "extra_points": (1, 2), "field_goals": (1, 2), "passer_rating": (77.4, 119.3),
        "completion_pct": (65.22, 70.37), "sacks_taken": (1, 3), "punts": (2, 5),
        "punts_inside_20": (1, 2), "tackles": (3, 8), "solo_tackles": (2, 5),
        "defensive_assists": (1, 3), "defensive_ints": (0, 1), "sacks": (0.5, 1.5),
        "fumbles_lost": (0, 1), "yards_per_carry": (3.12, 4.53), "first_reception_yds": (5, 11),
        "first_5_rush": (9, 22), "first_10_cmp": (5, 8), "consecutive_cmp": (3, 6),
        "q25_pass": (2, 4), "q5_rush": (1, 3), "q1_reception": (1, 3),
        "h25_rush": (0, 2), "h25_rec": (0, 1), "h100_pass": (1, 2),
    },
    "soccer": {
        "shots": (1, 3), "shots_on_target": (0, 2), "goals": (0, 1), "assists": (0, 1),
        "tackles": (2, 4), "passes_attempted": (28, 51), "saves": (2, 5), "crosses": (1, 4),
        "clearances": (0, 3), "fouls": (1, 2), "fouls_suffered": (2, 3),
        "attempted_dribbles": (1, 4), "shots_assisted": (0, 2),
    },
    "tennis": {
        "aces": (3, 8), "double_faults": (1, 4), "games_won": (7, 17),
        "games_played": (19, 32), "breakpoints_won": (1, 4), "sets_won": (0, 2),
        "sets_played": (2, 3), "tie_breakers_played": (0, 1),
    },
    "nhl": {
        "shots_on_goal": (1, 4), "points": (0, 2), "goals": (0, 1), "assists": (0, 1),
        "saves": (22, 34), "blocked_shots": (1, 3), "hits": (0, 3), "plus_minus": (-3, 1),
        "minutes": (18.25, 22.75), "faceoffs_won": (4, 9), "power_play_points": (0, 1),
        "goals_allowed": (1, 4), "penalty_minutes": (0, 2),
    },
}
PARTS = {
    ("nba", "pr"): ("points", "rebounds"), ("nba", "pa"): ("points", "assists"),
    ("nba", "ra"): ("rebounds", "assists"), ("nba", "pra"): ("points", "rebounds", "assists"),
    ("nba", "stocks"): ("blocks", "steals"), ("nfl", "rush_rec_yds"): ("rush_yds", "rec_yds"),
    ("nfl", "pass_rush_yds"): ("pass_yds", "rush_yds"), ("soccer", "goals_assists"): ("goals", "assists"),
}
KEYS = sorted(set(PARTS) | {(sp, st) for sp, stats in VALUES.items() for st in stats})
NOW = datetime(2026, 12, 27, 12, tzinfo=timezone.utc)
GOALIES = {"saves", "goals_allowed"}


def at(minutes):
    return (NOW + timedelta(minutes=minutes)).isoformat()


def role_for(sp, st):
    if sp == "nhl":
        return "G" if st in GOALIES else "C" if st == "faceoffs_won" else "D"
    if sp == "soccer":
        return "Goalkeeper" if st == "saves" else "Midfielder"
    if sp == "nfl":
        if st in ("tackles", "solo_tackles", "defensive_assists", "defensive_ints", "sacks"):
            return "LB"
        if st in ("kicking_points", "extra_points", "field_goals"):
            return "K"
        if st in ("punts", "punts_inside_20"):
            return "P"
        if st in ("rec", "rec_yds", "first_reception_yds", "longest_reception", "targets", "q1_reception", "h25_rec"):
            return "WR"
        if st in ("rush_yds", "rush_att", "rush_rec_yds", "longest_rush", "first_5_rush", "q5_rush",
                  "h25_rush", "yards_per_carry", "fumbles_lost"):
            return "FB"
        return "QB"
    return "PG" if sp == "nba" else "singles"


def evidence(sp, st, high=False):
    parts = PARTS.get((sp, st), (st,))
    totals = [sum(VALUES[sp][key][i] for key in parts) for i in (0, 1)]
    line = int(sum(totals) / 2) + 0.5
    source = "nhl" if sp == "nhl" else "espn"
    role = role_for(sp, st)
    target = dict(sport=sp, stat=st, period="full_game", line=line, start_utc=at(90), lock_utc=at(85),
                  expires_at=at(2), observed_at=at(-1), status="scheduled", availability="open", role=role,
                  platform="underdog", event_id=f"{sp}:{source}:9000", player_id=f"{sp}:player:{source}:501")
    if sp == "nhl":
        target["player_id"] = "nhl:nhl:501"
    if sp != "tennis":
        target["team_id"] = f"{sp}:team:{source}:52"
    games, scores = [], []
    for i in range(12):
        index = 1 if high else i % 2
        scores.append(totals[index])
        stats = {key: VALUES[sp][key][index] for key in parts}
        if st in ("passer_rating", "completion_pct"):
            stats.update(pass_att=VALUES[sp]["pass_att"][index], pass_cmp=VALUES[sp]["pass_cmp"][index])
        if st == "yards_per_carry":
            stats.update(rush_att=VALUES[sp]["rush_att"][index], rush_yds=VALUES[sp]["rush_yds"][index])
        ctx = {"role": role}
        if sp == "nhl":
            ctx = dict(position=role, role="goalie" if role == "G" else "skater")
            if role == "G":
                ctx.update(goalie_started=True, goalie_started_source="NHL goalie/summary.gamesStarted")
                stats.update(minutes=59.5)
            else:
                stats.setdefault("minutes", VALUES["nhl"]["minutes"][index])
        actor = dict(player_id=target["player_id"], played=True, stats=stats, context=ctx)
        if sp != "tennis":
            actor["team_id"] = target["team_id"]
        when = -(i+1) * 1440 * (7 if sp in ("nfl", "soccer") else 2)
        games.append(dict(sport=sp, event_id=f"{sp}:{source}:{8000-i}", source=source, status="final",
                          start_utc=at(when), final_at=at(when+200), observed_at=at(when+210),
                          period="full_game", players=[actor]))
    w = [2**(-i/8) for i in range(len(scores))]
    expected = round(sum(y*weight for y, weight in zip(scores, w)) / sum(w), 2)
    return dict(target=target, observations=games, as_of=at(0)), expected


def project(ctx):
    t = ctx["target"]
    out = projector.project_prop(t["sport"], t["stat"], t["line"], context=ctx)
    assert not any(out[k] for k in ("autobuild_eligible", "display_gradable", "stake_allowed"))
    assert all(out[k] is None for k in ("p_over", "p_under", "p_push", "best_side", "recommended_tier"))
    return out


@pytest.fixture(autouse=True)
def flags(monkeypatch):
    for name in ("UNIVERSAL_PROJECTOR", "UNLOCK_ALL_PROPS", "GAMEDAY_DISPERSION", "CORRELATION_ENGINE"):
        monkeypatch.setenv("SPORTS_" + name, "1")


def test_each_full_game_key_has_an_independent_fixture():
    actual = {(lg, stat) for lg, stats in prop_unlock.all_canonical_props().items() for stat in stats}
    assert actual == set(KEYS) and len(actual) == 87


@pytest.mark.parametrize("sport,stat", KEYS)
def test_each_key_requires_pregame_results_and_ignores_line_for_mean(sport, stat, monkeypatch):
    ctx, expected = evidence(sport, stat)
    original = deepcopy(ctx)
    out = project(ctx)
    assert out["projected"] and out["projection_mean"] == expected, out["reason"]
    assert out["point"]["n"] == 12 and ctx == original
    ctx["target"]["line"] += 1.0
    assert project(ctx)["point"] == out["point"]
    higher, other = evidence(sport, stat, high=True)
    assert project(higher)["projection_mean"] == other > expected
    monkeypatch.setenv("SPORTS_UNIVERSAL_PROJECTOR", "0")
    disabled = project(ctx)
    assert not disabled["projected"] and disabled["projection_mean"] is None
    assert disabled["reason"] == "projector_disabled"


@pytest.mark.parametrize("sport,stat", KEYS)
def test_every_key_abstains_on_missing_malformed_or_mismatched_data(sport, stat):
    ctx, _ = evidence(sport, stat)
    game = ctx["observations"][0]
    actor = game["players"][0]
    key = PARTS.get((sport, stat), (stat,))[0]
    original = actor["stats"].pop(key)
    assert not project(ctx)["projected"]
    for value in (False, None, float("nan"), "1"):
        actor["stats"][key] = value
        assert not project(ctx)["projected"]
    if key not in {"minutes", "passer_rating", "completion_pct", "yards_per_carry"}:
        actor["stats"][key] = 1.25
        assert not project(ctx)["projected"]
    actor["stats"][key] = original
    actor["player_id"] += "3"
    assert not project(ctx)["projected"]
    actor["player_id"] = ctx["target"]["player_id"]
    game["scope"] = "first_half"
    assert not project(ctx)["projected"]
    game.pop("scope")
    game["known_at"] = at(1)
    assert not project(ctx)["projected"]
    game.pop("known_at")
    ctx["target"]["hold"] = "source_hold"
    assert not project(ctx)["projected"]


@pytest.mark.parametrize("stat,limit", [
    ("first_10_cmp", 10), ("q25_pass", 4), ("q5_rush", 4), ("q1_reception", 4),
    ("h25_rush", 2), ("h25_rec", 2), ("h100_pass", 2),
])
def test_nfl_bounded_event_count(stat, limit):
    ctx, _ = evidence("nfl", stat)
    stats = ctx["observations"][0]["players"][0]["stats"]
    stats[stat] = limit
    assert project(ctx)["projected"]
    stats[stat] += 1
    assert not project(ctx)["projected"]


@pytest.mark.parametrize("stat", [
    "first_5_rush", "longest_completion", "longest_rush", "longest_reception", "first_reception_yds",
    "rush_yds", "rec_yds", "pass_yds", "yards_per_carry", "plus_minus",
])
def test_losses_of_yardage_and_signed_hockey_observations_are_real(stat):
    ctx, _ = evidence("nhl" if stat == "plus_minus" else "nfl", stat)
    for g in ctx["observations"]:
        stats = g["players"][0]["stats"]
        if stat == "yards_per_carry":
            stats.update(rush_yds=-2, rush_att=3, yards_per_carry=-0.67)
        else:
            stats[stat] = -2
    ctx["target"]["line"] = -0.5
    out = project(ctx)
    assert out["projection_mean"] == (-0.67 if stat == "yards_per_carry" else -2)
    assert not out.get("scenario")


@pytest.mark.parametrize("stat,invalid", [
    ("sacks", {"sacks": 0.6}), ("sacks", {"sacks": -0.5}),
    ("completion_pct", {"completion_pct": 0.6522}), ("completion_pct", {"pass_cmp": 16}),
    ("completion_pct", {"pass_att": 0}), ("completion_pct", {"pass_cmp": 24}),
    ("passer_rating", {"pass_att": 0}), ("passer_rating", {"passer_rating": 200}),
    ("yards_per_carry", {"rush_att": 0}), ("yards_per_carry", {"rush_yds": 26}),
    ("yards_per_carry", {"yards_per_carry": 312}),
])
def test_nfl_native_units_and_opportunity_counts(stat, invalid):
    ctx, _ = evidence("nfl", stat)
    assert not project(ctx).get("scenario")
    ctx["observations"][0]["players"][0]["stats"].update(invalid)
    assert not project(ctx)["projected"]


@pytest.mark.parametrize("stat", ["minutes", "blocked_shots", "power_play_points", "plus_minus"])
def test_defense_position_cannot_be_inferred_as_a_goalie_or_guessed(stat):
    ctx, _ = evidence("nhl", stat)
    t = ctx["target"]
    assert t["role"] == "D" and project(ctx)["projected"]
    p = ctx["observations"][0]["players"][0]
    p["position"] = "G"
    assert not project(ctx)["projected"]
    del p["position"]
    t["role"] = None
    assert not project(ctx)["projected"]
    t["role"] = "D"
    p["stats"]["minutes"] = 0
    assert not project(ctx)["projected"]


def test_goalie_time_and_skater_time_are_not_exchangeable():
    ctx, _ = evidence("nhl", "minutes")
    ctx["target"]["role"] = "G"
    for g in ctx["observations"]:
        p = g["players"][0]
        p["context"].update(role="goalie", position="G", goalie_started=True,
                            goalie_started_source="NHL boxscore.starter")
        p["stats"]["minutes"] = 59.75
    assert project(ctx)["projection_mean"] == 59.75
    ctx["observations"][0]["players"][0]["context"].update(role="skater", position="D")
    assert not project(ctx)["projected"]


@pytest.mark.parametrize("stat", ["saves", "goals_allowed"])
def test_hockey_goalie_only_uses_played_confirmed_starts(stat):
    ctx, _ = evidence("nhl", stat)
    assert project(ctx)["projected"]
    p = ctx["observations"][0]["players"][0]
    for value in (False, None, 1, "true"):
        p["context"]["goalie_started"] = value
        assert not project(ctx)["projected"]
    del p["context"]["goalie_started"]
    assert not project(ctx)["projected"]
    p["context"]["goalie_started"] = True
    del p["stats"]["minutes"]
    assert not project(ctx)["projected"]
    p["stats"]["minutes"] = 0
    assert not project(ctx)["projected"]
    p["stats"]["minutes"] = 59
    ctx["target"]["goalie_started"] = False
    assert not project(ctx)["projected"]


@pytest.mark.parametrize("stat", ["saves", "goals_allowed"])
def test_hockey_role_conflicts_cannot_supply_a_goalie_projection(stat):
    ctx, _ = evidence("nhl", stat)
    ctx["observations"][0]["players"][0]["context"]["position"] = "D"
    assert not project(ctx)["projected"]
    ctx["observations"][0]["players"][0]["context"]["position"] = "G"
    ctx["target"]["role"] = "D"
    assert not project(ctx)["projected"]


def test_soccer_goalie_proof_and_summed_box_have_distinct_rules():
    ctx, _ = evidence("soccer", "saves")
    ctx["target"]["role"] = "Goalie"
    assert project(ctx)["projected"]
    ctx["observations"][0]["players"][0]["context"]["role"] = "Forward"
    assert not project(ctx)["projected"]
    ctx, _ = evidence("soccer", "goals_assists")
    ctx["observations"][0]["players"][0]["stats"]["goals_assists"] = 7
    assert not project(ctx)["projected"]


@pytest.mark.parametrize("stat", ["saves", "goals_allowed"])
@pytest.mark.parametrize("source", ["NHL boxscore.starter", "NHL goalie/summary.gamesStarted"])
def test_goalie_requires_a_known_native_start_source_and_stays_conditional(stat, source):
    ctx, _ = evidence("nhl", stat)
    actor = ctx["observations"][0]["players"][0]
    actor["context"]["goalie_started_source"] = source
    out = project(ctx)
    assert out["projected"] and out["conditional_on_start"] is True
    for value in ("predicted starter", "", None):
        actor["context"]["goalie_started_source"] = value
        assert not project(ctx)["projected"]
    actor["context"]["goalie_started_source"] = source
    actor["goalie_started"] = False
    assert not project(ctx)["projected"]
    del actor["goalie_started"]
    ctx["target"]["context"] = {"is_starter": False}
    assert not project(ctx)["projected"]


@pytest.mark.parametrize("field,value", [
    ("sport", "nfl"), ("event_id", "nhl:nhl:100"), ("period", "first_period"), ("scope", "first_period"),
])
def test_actor_must_not_contradict_the_game(field, value):
    ctx, _ = evidence("nhl", "blocked_shots")
    game = ctx["observations"][0]
    actor = game["players"][0]
    actor.update(sport="nhl", event_id=game["event_id"], period="full_game", scope="full_game")
    assert project(ctx)["projected"]
    actor[field] = value
    assert not project(ctx)["projected"]


@pytest.mark.parametrize("field", ["player_id", "team_id", "event_id", "historical_event"])
def test_foreign_namespace_is_not_a_matching_id(field):
    ctx, _ = evidence("nfl", "rush_att")
    if field == "historical_event":
        ctx["observations"][0]["event_id"] = "nba:espn:8000"
    else:
        foreign = ctx["target"][field].replace("nfl:", "nba:")
        ctx["target"][field] = foreign
        if field != "event_id":
            for g in ctx["observations"]:
                g["players"][0][field] = foreign
    assert not project(ctx)["projected"]


@pytest.mark.parametrize("field,value", [
    ("x", {"b": True}), ("x", {"wh": "review"}), ("chance_withheld", True),
    ("withheld", True), ("listed_start_utc", at(-1)), ("expires_at", at(0)),
    ("closed", True), ("started", True),
])
def test_no_raw_target_bypass_of_hold_or_expiry(field, value):
    ctx, _ = evidence("tennis", "aces")
    ctx["target"][field] = value
    assert not project(ctx)["projected"]


@pytest.mark.parametrize("prefix", ["Valorant", "NFL", "Dota2", "vAl", "cFb"])
def test_explicit_other_namespace_rejected_even_in_mixed_case(prefix):
    ctx, _ = evidence("nba", "assists")
    ctx["target"]["event_id"] = prefix + ":event:8000"
    assert not project(ctx)["projected"]


@pytest.mark.parametrize("flag", [False, 0, 1, "false", "True", "0"])
@pytest.mark.parametrize("where", ["target", "context", "player", "history"])
def test_non_boolean_and_conflicting_starter_flags_are_not_accepted(flag, where):
    ctx, _ = evidence("nhl", "saves")
    assert project(ctx)["projected"]
    player = ctx["observations"][0]["players"][0]
    obj = {"target": ctx["target"], "context": ctx["target"].setdefault("context", {}),
           "player": player, "history": player["context"]}[where]
    obj["is_starter"] = flag
    assert not project(ctx)["projected"]
