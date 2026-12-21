"""Offline integration for the provider's TWO distinct game identity formats."""
from copy import deepcopy
from datetime import datetime
import json
import sys
from types import SimpleNamespace

import pytest

import sleeper_links
import supplemental_quotes as prices
from quote_identity import Fixtures
from tests.test_comparison_prices_1221 import seed, T, K


def pair(sport="nhl"):
    _, _, r = seed(sport)
    p, e, m = r["player"], r["event"], r["market"]
    a, b = p["team"], p["opponent"]
    raw = {"nhl": "shots_on_goal", "cbb": "pa", "cfb": "pass_yds",
           "nba": "pra", "nfl": "targets"}[sport]
    m.update(stat=raw, stat_label=raw)
    # 04:00 UTC on Dec 21 is still Dec 20 on the US East Coast.
    gid = "20261220_" + b + "_" + a if sport in ("cbb","nhl") else "1389873413210456642"
    x = dict(sport=sport, book="sleeper", kind="multiplier", line=6.5,
             game_id=gid, source_id="spx:one", subject_id="7714", season="2026", team=a, teams=[a,b],
             player=p["name"], stat=raw, period="full_game", over=1.81, under=1.66,
             seen=T - 1, expires=T + 899)
    other = deepcopy(r)
    oid = sport + (":player:espn:" if sport in ("nba","nfl") else ":espn:" if sport != "nhl" else ":nhl:") + "42"
    other["player"].update(name="Other Skater", id=oid, key=oid.replace(":", "") if sport in ("nba","nfl") else oid,
                           team=b, opponent=a, team_abbr=b)
    y = dict(x, subject_id="823", source_id="spx:two", player="Other Skater", team=b)
    return [r, other], [x,y]


def run(sport, records, candidates):
    games = Fixtures(sport, ((r,{}) for r in records), T)
    rows = sleeper_links.link(sport, games, candidates, T)
    return prices._matched(sport, games, rows, T)[0]


@pytest.mark.parametrize("sport", ["nhl", "cbb", "cfb", "nba", "nfl"])
def test_matches_both_teams_without_grading_or_modifying(sport):
    recs, candidates = pair(sport)
    saved = deepcopy((recs, candidates))
    linked = run(sport, recs, candidates)
    assert len(linked) == 2 and saved == (recs,candidates)
    first = linked[0]
    assert first["player"]["id"] == recs[0]["player"]["id"]
    assert first["comparison_only"] and first["exchange_only"] and not first["slip_ok"]
    assert first["offer"]["over"]["payout"] == 1.81 and first["offer"]["under"]["payout"] == 1.66
    assert first["offer"]["over"]["price"] is None
    assert first["scout"]["units"] is None and first["scout"]["grade"] is None
    assert first["offer"]["platform"] == "sleeper"
    assert "subject_id" not in json.dumps(first) and "game_id" not in json.dumps(first)


@pytest.mark.parametrize("sport", ["nhl","cbb"])
def test_calendar_key_requires_both_clubs_and_exact_eastern_date(sport):
    recs, (x, _) = pair(sport)
    assert len(run(sport,recs,[dict(x, teams=[x["team"]])])) == 1
    for bad in ("20261221"+x["game_id"][8:], "20261220_BOGUS_"+x["team"],
                "20261220_", "20269999_TOR_WSH", "13922178197332"):
        assert not run(sport,recs,[dict(x,game_id=bad)])
    assert not run(sport,recs,[dict(x,teams=["BAD",x["team"]])])


@pytest.mark.parametrize("sport", ["cfb","nfl","nba"])
def test_opaque_id_needs_two_players_on_opposing_teams_and_unique_pair(sport):
    recs, (x,y) = pair(sport)
    assert not run(sport,recs,[x])
    assert not run(sport,recs,[x,dict(y, player="Unrecognized")])
    assert not run(sport,recs,[x,dict(y, team=x["team"])])
    assert not run(sport,recs,[x,dict(y, espn_id="999999")])
    assert not run(sport,recs,[x,dict(y, subject_id=x["subject_id"])])
    assert not run(sport,recs,[x,dict(y, game_id="1212453451236346")])
    assert not run(sport,recs,[x,y,dict(y, game_id="1212453451236346")])
    assert not run(sport,recs,[x,y,dict(x, subject_id="3220", source_id="spx:duplicate")])
    other = deepcopy(recs[0])
    other["event"]["id"] += "8"
    assert not run(sport,recs+[other],[x,y])


@pytest.mark.parametrize("bad", [
    {"season":"2025"}, {"kind":"ask"}, {"book":"dabble"}, {"sport":"mlb"}, {"line":float("nan")},
    {"team":"ZZZ"}, {"subject_id":"?"}, {"player":"Another Person"}, {"period":"q1"},
    {"stat":"shots_attempted"}, {"over":None,"under":None}, {"over":1.0}, {"seen":T+1},
    {"expires":T}, {"expires":T+901}, {"teams":None}, {"season":{}}, {"suspended":True},
])
def test_malformed_clocks_conflicts_and_ineligible_terms_fail_closed(bad):
    recs, (x,_) = pair()
    assert not run("nhl",recs,[dict(x, **bad)])


def test_moved_fixture_has_a_new_deadline_and_cannot_borrow_another_source():
    recs, (x,_) = pair()
    assert run("nhl",recs,[x])
    for rec in recs:
        rec["event"]["lock_utc"] = "2026-12-21T01:56:10Z"
    linked = run("nhl",recs,[x])
    assert datetime.fromisoformat(linked[0]["offer"]["expires_at"]).timestamp()==T+50
    recs[0]["player"]["id"] = "nhl:underdog:7"
    assert not run("nhl",recs,[x])


def test_member_cache_immediately_drops_withdrawn_quotes(monkeypatch):
    recs, xs = pair()
    raw = json.dumps({"records":recs}).encode()
    state = {"q":xs}
    source = SimpleNamespace(publication=lambda *_: tuple(id(x) for x in state["q"]),
                             candidates=lambda *_: state["q"])
    monkeypatch.setitem(sys.modules, "sleeper_extra", source)
    monkeypatch.setattr(prices, "_other", lambda *_: [])
    monkeypatch.setattr(prices, "CACHE", {})
    monkeypatch.setattr(prices, "_STATUS", {})
    monkeypatch.setattr(prices.novig_quotes, "snapshot", lambda *_: None)
    def read():
        return prices.attach("nhl", {"at":T}, raw, lambda:T)
    body = read()
    assert read() is body and json.loads(body)["records"] == recs
    assert len(json.loads(body)["comparison_rows"]) == 2
    state["q"] = []
    assert read() is raw
    state["q"] = [dict(xs[0],over=1.85)]
    assert json.loads(read())["comparison_rows"][0]["offer"]["over"]["payout"] == 1.85
    source.candidates = lambda *_: 1/0
    state["q"] = [dict(xs[0],over=1.7)]
    assert read() is raw
