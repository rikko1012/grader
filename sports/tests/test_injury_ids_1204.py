"""R1 2026-12-04: the game store's league injury report and the factor engine's teammates-out values.

ESPN's league injury report carries no athlete.id - only the profile link (.../id/<n>/...). The collector stored
str(None) for every row, so the engine's teammate join never matched: the card's Stats tab said "none" / 0.0 while the
Overview listed the real outs, and the NFL self-exclusion never fired. These tests feed the collector a body shaped like
the live one and check what the engine then shows (weight 0: display only, never a grade input)."""
from datetime import datetime, timezone

import pytest

from sports import config
from sports.games import collect, espn_game, factors, store
from sports.tests.conftest import fixture

NBA, NFL = config.league("nba"), config.league("nfl")
CLE, JAX = "5", "30"
AFTER_NBA = datetime(2025, 10, 23, 2, 0, tzinfo=timezone.utc)       # the fixture game (22:00Z Oct 22) has ended
NOW = datetime(2025, 10, 23, 1, 30, tzinfo=timezone.utc)


def _ath(aid, name):
    """An athlete exactly as the live league report has it: no id field, the id only in the profile link."""
    slug = name.lower().replace(" ", "-")
    return {"displayName": name, "links": [{"rel": ["playercard", "desktop", "athlete"],
                                            "href": f"https://www.espn.com/nba/player/_/id/{aid}/{slug}"}]}


def _entry(aid, name, status):
    return {"athlete": _ath(aid, name) if aid else {"displayName": name, "links": []}, "status": status,
            "date": "2025-10-22T18:00Z", "details": {"type": "Knee", "returnDate": "2025-10-30"}}


def _body(team_id, entries):
    return {"injuries": [{"id": team_id, "displayName": "Team", "injuries": entries}]}


@pytest.fixture
def gdb(tmp_path):
    db = store.connect(tmp_path / "games.db")
    yield db
    db.close()


@pytest.fixture
def nba(gdb):
    g = espn_game.parse(fixture("games/espn_summary_nba_401809234.json"), "nba", "basketball",
                        venue={"indoor": True}, now_iso="2026-10-23T22:00:00Z")
    store.save_game(gdb, g)
    collect.derive_game(gdb, NBA, g["game"], g["plays"], g["players"])
    return g["game"]


@pytest.fixture
def nfl(gdb):
    g = espn_game.parse(fixture("games/espn_summary_nfl_401872996.json"), "nfl", "football",
                        core_plays=fixture("games/espn_core_plays_nfl_401872996.json"), venue={"indoor": False})
    store.save_game(gdb, g)
    return g["game"]


def _collect(gdb, monkeypatch, lg, body, now=NOW):
    monkeypatch.setattr(collect.canonical, "_espn_injuries_raw", lambda _lg: body)
    collect._injuries(gdb, lg, now)
    return factors._snapshot(gdb, lg["key"], "league", "injuries", datetime(2030, 1, 1, tzinfo=timezone.utc))[0]


def _out_for_weeks(data, team, aid):
    """The fixture holds one game: make it the out player's last game and give the team 3 later games (box rows of a
    teammate), so he played in none of the team's last 3."""
    rows = data.by_team[team]
    mate = next(r for r in rows if r["athlete_id"] != aid)
    later = [dict(mate, event_id=f"later-{k}", start=f"2099-01-0{k}T00:00Z") for k in (1, 2, 3)]
    data.by_team[team] = rows + later
    assert aid not in {r["athlete_id"] for r in data.by_team[team]
                       if r["event_id"] in factors._recent_team_events(data, team)}


def test_collector_takes_the_id_from_the_profile_link_and_never_stores_none(gdb, monkeypatch):
    rows = _collect(gdb, monkeypatch, NBA, _body(CLE, [_entry("3908809", "Donovan Mitchell", "Out"),
                                                       _entry(None, "No Link Guy", "Out")]))
    assert [(r["athlete_id"], r["player"]) for r in rows] == [("3908809", "Donovan Mitchell")]
    assert not any(r["athlete_id"] in (None, "None", "") for r in rows)


def test_nba_names_every_definite_out_and_vacates_current_season_minutes(gdb, nba, monkeypatch):
    _collect(gdb, monkeypatch, NBA, _body(CLE, [
        _entry("3908809", "Donovan Mitchell", "Out"),          # 36 min in the stored game
        _entry("2580365", "Larry Nance Jr.", "Doubtful"),      # not an out: never listed, nothing vacated
        _entry("4066421", "Lonzo Ball", "Day-To-Day"),
        _entry("9999999", "Rookie Nogames", "Out"),            # out, no games held: named (as on the Overview), 0 min
    ]))
    data = factors.LeagueData(gdb, "nba", AFTER_NBA)
    pay = factors.compute(gdb, data, "4066328", CLE, nba["home_id"], "next", "2025-10-24T23:00:00Z", "rebounds",
                          home=False)
    f = pay["factors"]
    assert f["teammates_out"] == "Donovan Mitchell, Rookie Nogames"
    assert f["vacated_min"] == 36.0 and f["vacated_usage"] > 0
    # a player's minutes from an earlier season only are not vacated this season (contract: current-season minutes)
    for r in data.by_team[CLE]:
        if r["athlete_id"] == "3908809":
            r["season"] = data.season - 1
    f2 = factors.compute(gdb, data, "4066328", CLE, nba["home_id"], "next2", "2025-10-24T23:00:00Z", "rebounds",
                         home=False)["factors"]
    assert "Donovan Mitchell" in f2["teammates_out"] and f2["vacated_min"] == 0.0


def test_nba_out_for_weeks_is_named_but_vacates_nothing(gdb, nba, monkeypatch):
    """A definite out who played in none of the team's last 3 games is still named (as on the Overview), but his minutes
    are not vacated: the player's recent minutes already reflect that absence (review 2026-12-04, Krejci last 11-05)."""
    _collect(gdb, monkeypatch, NBA, _body(CLE, [_entry("3908809", "Donovan Mitchell", "Out")]))
    data = factors.LeagueData(gdb, "nba", AFTER_NBA)
    _out_for_weeks(data, CLE, "3908809")
    pay = factors.compute(gdb, data, "4066328", CLE, nba["home_id"], "next", "2025-10-24T23:00:00Z", "rebounds",
                          home=False)
    f = pay["factors"]
    assert f["teammates_out"] == "Donovan Mitchell"
    assert f["vacated_min"] == 0.0 and f["vacated_usage"] == 0.0
    # the with / without comparison still uses him (his absent games are real): only the vacated sums need recency
    assert pay["missing"].get("with_without_delta") != "no teammate out with games this season"


def test_nba_player_is_never_his_own_teammate_out(gdb, nba, monkeypatch):
    _collect(gdb, monkeypatch, NBA, _body(CLE, [_entry("4066328", "Jarrett Allen", "Out")]))
    data = factors.LeagueData(gdb, "nba", AFTER_NBA)
    f = factors.compute(gdb, data, "4066328", CLE, nba["home_id"], "next", "2025-10-24T23:00:00Z", "rebounds",
                        home=False)["factors"]
    assert f["teammates_out"] == "none" and f["vacated_min"] == 0.0


def test_nfl_self_exclusion_and_vacated_target_share(gdb, nfl, monkeypatch):
    _collect(gdb, monkeypatch, NFL, _body(JAX, [_entry("4360310", "Trevor Lawrence", "Out"),
                                                _entry("4432620", "Receiver Eleven", "Injured Reserve"),
                                                _entry("3916433", "Receiver Ten", "Doubtful")]))
    data = factors.LeagueData(gdb, "nfl", datetime(2026, 10, 20, tzinfo=timezone.utc))
    f = factors.compute(gdb, data, "4360310", JAX, nfl["away_id"], "x", "2026-10-25T17:00:00Z", "pass_yds",
                        home=True)["factors"]
    assert f["teammates_out"] == "Receiver Eleven"            # not himself, not the Doubtful receiver
    assert f["vacated_tgt_share"] == round(11 / 41, 3)


def test_nfl_out_for_weeks_vacates_no_target_share(gdb, nfl, monkeypatch):
    _collect(gdb, monkeypatch, NFL, _body(JAX, [_entry("4432620", "Receiver Eleven", "Injured Reserve")]))
    data = factors.LeagueData(gdb, "nfl", datetime(2026, 10, 20, tzinfo=timezone.utc))
    _out_for_weeks(data, JAX, "4432620")
    f = factors.compute(gdb, data, "4360310", JAX, nfl["away_id"], "x", "2026-10-25T17:00:00Z", "pass_yds",
                        home=True)["factors"]
    assert f["teammates_out"] == "Receiver Eleven" and f["vacated_tgt_share"] == 0.0


def test_a_report_stored_before_the_fix_claims_nothing(gdb, nba, monkeypatch):
    """Rows written before 2026-12-04 hold athlete_id "None": read without error, and neither "none" nor 0.0 is shown
    from them (the next 30-minute injuries pass replaces the snapshot; old rows are never rewritten)."""
    old = [{"team_id": CLE, "team": "Cleveland", "athlete_id": "None", "player": "Donovan Mitchell", "status": "Out"}]
    store.save_snapshot(gdb, "nba", "league", "injuries", "espn", old, now=NOW)
    data = factors.LeagueData(gdb, "nba", AFTER_NBA)
    pay = factors.compute(gdb, data, "4066328", CLE, nba["home_id"], "next", "2025-10-24T23:00:00Z", "rebounds",
                          home=False)
    for k in ("teammates_out", "vacated_min", "vacated_usage"):
        assert k not in pay["factors"], k
    assert "teammates_out" in pay["missing"]
    # no reason claims that nobody is out when the report cannot be read
    assert not [r for r in pay["missing"].values() if "no teammate" in str(r).lower()]
    # an empty report (nobody listed anywhere) is still a definite "none"
    store.save_snapshot(gdb, "nba", "league", "injuries", "espn", [], now=datetime(2025, 10, 23, 1, 45, tzinfo=timezone.utc))
    data = factors.LeagueData(gdb, "nba", AFTER_NBA)
    f = factors.compute(gdb, data, "4066328", CLE, nba["home_id"], "n2", "2025-10-24T23:00:00Z", "rebounds",
                        home=False)["factors"]
    assert f["teammates_out"] == "none" and f["vacated_min"] == 0.0


def test_no_engine_label_or_reason_carries_a_status_hedge():
    import re
    from sports.games import contract
    hedge = re.compile(r"\b(questionable|doubtful|probable|day[-_ ]to[-_ ]day|unconfirmed|uncertain)\b", re.I)
    labels = [s["label"] for lg in contract.REGISTRY.values() for s in lg.values()]
    assert not [x for x in labels if hedge.search(x)]
    assert contract.REGISTRY["nba"]["teammates_out"]["label"] == "Teammates out"
