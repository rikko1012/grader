"""audit-matching-1210: exact player-name aliases (sports/player_aliases.json), one fixture per verified alias.

Each case is the live evidence of 2026-12-10: the book's spelling, listed in ONE game, against ESPN's displayName on
the roster of the player's team in that game (the only roster player with that surname on either team, and the only
ESPN roster player league-wide with either spelling). ESPN athlete ids, event ids and starts are the real ones of that
evidence; team ids are TEST FIXTURE ids; the resolver is built from fixtures only (no network). Ambiguity and wrong-team
cases stay unresolved.
"""
import json
from pathlib import Path

import pytest

from sports import identity, names
from sports.adapters import Resolver
from sports.contracts import Event

T0 = "2026-12-10T18:00:00Z"
ALIASES = json.loads((Path(names.__file__).resolve().parent / "player_aliases.json").read_text(encoding="utf-8"))

# (league, book spelling, book, ESPN displayName, ESPN athlete id, player team (abbr, ESPN id),
#  opponent (abbr, ESPN id), ESPN event id, start)
CASES = [
    ("nba", "Alexandre Sarr", "unibet_au / betrivers / polymarket", "Alex Sarr", "5160992", ("WSH", "27"), ("IND", "11"),
     "401937109", "2026-12-11T00:00:00Z"),
    ("nba", "Nicolas Claxton", "polymarket", "Nic Claxton", "4278067", ("CHI", "4"), ("ORL", "19"),
     "401937108", "2026-12-11T00:00:00Z"),
    ("nba", "Cam Johnson", "fanduel / underdog", "Cameron Johnson", "3138196", ("DEN", "7"), ("GS", "9"),
     "401937114", "2026-12-11T03:00:00Z"),
    ("nba", "Herb Jones", "underdog", "Herbert Jones", "4277813", ("NO", "3"), ("BKN", "17"),
     "401937110", "2026-12-11T00:30:00Z"),
    ("nba", "Ron Holland", "underdog", "Ronald Holland II", "4683771", ("DET", "8"), ("PHI", "20"),
     "401938680", "2026-12-11T00:00:00Z"),
    ("nba", "Robert Williams", "dabble", "Robert Williams III", "4066211", ("POR", "22"), ("DAL", "6"),
     "401938765", "2026-12-11T01:00:00Z"),
    ("nba", "Cam Boozer", "underdog", "Cameron Boozer", "5041935", ("MEM", "29"), ("TOR", "28"),
     "401910180", "2026-12-24T01:00:00Z"),
    ("nba", "Chris Anderson Jr.", "underdog", "Christian Anderson", "5060701", ("CHA", "30"), ("ORL", "19"),
     "401910173", "2026-12-24T00:00:00Z"),
    ("nfl", "Chigoziem Okonkwo", "unibet_au / betrivers / fanduel", "Chig Okonkwo", "4360635", ("WSH", "28"),
     ("HOU", "34"), "401873113", "2026-12-13T18:00:00Z"),
    ("nfl", "Cameron Ward", "unibet_au / betrivers", "Cam Ward", "4688380", ("TEN", "10"), ("DET", "8"),
     "401873117", "2026-12-13T18:00:00Z"),
    ("nfl", "Matthew Hibner", "unibet_au / betrivers / fanduel", "Matt Hibner", "4432260", ("BAL", "33"), ("TB", "27"),
     "401873116", "2026-12-13T18:00:00Z"),
    ("nfl", "Gregory Desrosiers Jr.", "prizepicks", "Greg Desrosiers Jr.", "4691889", ("NYG", "19"), ("SEA", "26"),
     "401873121", "2026-12-13T21:25:00Z"),
]


def _setup(case, extra_roster=()):
    lg, _book_name, _book, espn_name, aid, (ta, tid), (oa, oid), eid, start = case
    teams = identity.Teams(lg, [{"id": tid, "abbr": ta, "name": ta}, {"id": oid, "abbr": oa, "name": oa}])
    home, away = identity.team_id(lg, tid), identity.team_id(lg, oid)
    ev = Event(event_id=f"{lg}:espn:{eid}", league=lg, season=2027, season_type="regular", home_team_id=home,
               away_team_id=away, start_utc=start, start_source="espn", status="scheduled", observed_at=T0, known_at=T0)
    r = identity.Rosters()
    r.add(home, identity.player_id(lg, aid), espn_name)
    r.add(away, identity.player_id(lg, "999999"), "Someone Else")
    for team, pid, nm in extra_roster:
        r.add(team, pid, nm)
    return Resolver(lg, teams, [ev], r), ev, home, away, ta, oa


@pytest.mark.parametrize("case", CASES, ids=[c[1] for c in CASES])
def test_verified_alias_resolves_to_the_one_espn_player(case):
    lg, book_name, _book, espn_name, aid, *_ = case
    assert names.key(book_name) == names.key(espn_name)                  # the group's key is ESPN's spelling
    assert names.key(espn_name) == names._base(espn_name)                 # ESPN's own key did not move
    r, ev, home, away, ta, oa = _setup(case)
    day = identity.us_date(ev.start_utc)
    want = identity.player_id(lg, aid)
    assert r.player(book_name, None, ev.event_id, day) == (want, None)    # no team on the line (books, Polymarket)
    assert r.player(book_name, ta, ev.event_id, day) == (want, None)      # the line's team = his team
    assert r.player(book_name, oa, ev.event_id, day) == (None, "name not on the roster of the event's team(s)")


@pytest.mark.parametrize("case", CASES, ids=[c[1] for c in CASES])
def test_alias_stays_unresolved_when_two_roster_players_share_the_key(case):
    lg, book_name, _book, espn_name, *_ = case
    away = identity.team_id(lg, case[6][1])                             # the opponent: a second roster player, same key
    r, ev, *_ = _setup(case, extra_roster=[(away, identity.player_id(lg, "888888"), book_name)])
    assert r.player(book_name, None, ev.event_id, identity.us_date(ev.start_utc)) == (
        None, "two roster players share this name")


def test_every_new_group_has_evidence_and_puts_espn_first():
    groups = {g[0]: g for g in ALIASES["groups"]}
    ev = ALIASES["evidence"]
    for case in CASES:
        espn_name, book_name = case[3], case[1]
        assert groups[espn_name] == [espn_name, book_name]
        assert case[4] in ev[espn_name] and case[7] in ev[espn_name]          # ESPN athlete id + ESPN game id
    assert set(ev) - {"_rule"} == {c[3] for c in CASES}


def test_no_group_for_unverified_names():
    # Devin Singletary (Underdog, NYG @ SEA 2026-12-13): no player of that surname on either ESPN roster - not an alias case
    assert names.key("Devin Singletary") == "devin singletary"
    keys = {names._base(n) for g in ALIASES["groups"] for n in g}
    assert "devin singletary" not in keys
    # nothing fuzzy: a first-name variant that was not verified stays its own key
    assert names.key("Alexander Sarr") != names.key("Alex Sarr")
