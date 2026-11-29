"""Underdog lists the Clippers as "LA" (ESPN "LAC"; the Lakers stay "LAL"): with no alias every Underdog line of a
Clippers game had no game and no player (audit 2026-11-28: 665 of the open NBA offers with no event, all Underdog).
The exact alias ships behind its own switch SPORTS_TEAM_ALIAS_LA (default off: lines get letters once released).
Every id here is a TEST FIXTURE."""
from sports import identity
from sports.adapters import Resolver
from sports.tests import helpers as h

TEAMS = h.NBA_TEAMS + [{"id": "12", "abbr": "LAC", "name": "LA Clippers"},
                       {"id": "13", "abbr": "LAL", "name": "Los Angeles Lakers"}]
LAC, GS, LAL = (identity.team_id("nba", x) for x in ("12", "9", "13"))
START = "2026-11-30T01:30:00Z"                           # US date 2026-11-29


def _resolver():
    return Resolver("nba", identity.Teams("nba", TEAMS),
                    [h.event("nba:espn:401", home=GS, away=LAC, start=START),
                     h.event("nba:espn:402", home=LAL, away=GS, start="2026-12-02T03:00:00Z")])


def test_off_la_is_not_mapped(monkeypatch):
    monkeypatch.delenv("SPORTS_TEAM_ALIAS_LA", raising=False)
    eid, why = _resolver().event(identity.us_date(START), "LA", "GS")
    assert eid is None and why == "team abbreviation not mapped: LA"


def test_on_la_is_the_clippers_and_the_lakers_are_untouched(monkeypatch):
    monkeypatch.setenv("SPORTS_TEAM_ALIAS_LA", "1")
    r = _resolver()
    assert r.event(identity.us_date(START), "LA", "GS") == ("nba:espn:401", None)
    assert r.teams.resolve("LA") == LAC and r.teams.resolve("LAL") == LAL
    assert r.event("2026-12-01", "GS", "LA")[0] is None      # LA is never the Lakers' game
    nfl = identity.Teams("nfl", [{"id": "14", "abbr": "LAR", "name": "Los Angeles Rams"}])
    assert nfl.resolve("LA") == identity.team_id("nfl", "14")      # NFL's own LA -> LAR alias (nflverse) unchanged
