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

ROLES = {"nhl": ("C", "D"), "cbb": ("G", "F"), "cfb": ("QB", "WR"), "nba": ("G", "F"), "nfl": ("QB", "WR")}


@pytest.fixture(autouse=True)
def fresh_meetings(monkeypatch):
    # a process that has watched boards long enough (the restart hold has its own test)
    monkeypatch.setattr(sleeper_links, "_SINCE", {s: T - 86400 for s in sleeper_links.OPAQUE})
    monkeypatch.setattr(sleeper_links, "_BOUND", {})
    sleeper_links._SEEN.clear()
    yield
    sleeper_links._SEEN.clear()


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
    # positions on both feeds; NBA/NFL rows carry the ESPN cross-check instead
    r["player"]["role"], other["player"]["role"] = ROLES[sport]
    x["position"], y["position"] = ROLES[sport]
    if sport in ("nba", "nfl"):
        x["espn_id"], y["espn_id"] = r["player"]["id"].split(":")[-1], "42"
    return [r, other], [x,y]


def run(sport, records, candidates, now=T):
    records, meetings = sleeper_links.watch(sport, ((r,{}) for r in records))
    games = Fixtures(sport, records, now)
    rows = sleeper_links.link(sport, games, candidates, now, meetings)
    return prices._matched(sport, games, rows, now)[0]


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
        rec["event"]["lock_utc"] = "2026-12-21T01:57:00Z"
    linked = run("nhl",recs,[x])
    assert datetime.fromisoformat(linked[0]["offer"]["expires_at"]).timestamp()==T+100
    for rec in recs:                                     # a start seconds away: its price is left out, so it never ends the whole build
        rec["event"]["lock_utc"] = "2026-12-21T01:55:50Z"
    assert not run("nhl",recs,[x])
    for rec in recs:
        rec["event"]["lock_utc"] = "2026-12-21T01:57:00Z"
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


# --- review fixes (release 2) ---

@pytest.mark.parametrize("sport", ["cfb", "nfl", "nba"])
def test_opaque_rematch_with_locked_or_started_first_meeting_never_binds(sport):
    """Meeting 1 locked/started (dropped from the fixture index) + meeting 2 open: Sleeper's one opaque game id is
    meeting 1's - never shown on meeting 2."""
    recs, (x, y) = pair(sport)
    assert len(run(sport, recs, [x, y])) == 2
    later = deepcopy(recs)
    for r in later:
        r["event"].update(id=r["event"]["id"] + "9", start_utc="2026-12-22T04:00:00Z", lock_utc="2026-12-22T04:00:00Z")
    for flag in ({"locked": True}, {"started": True}, {"status": "in_progress"}):
        first = deepcopy(recs)
        for r in first:
            r["event"].update(flag)
        sleeper_links._SEEN.clear()
        assert not run(sport, first + later, [x, y])
    # meeting 1 already off the board (started games leave it): the meeting seen on an earlier board still blocks
    sleeper_links._SEEN.clear()
    both = run(sport, recs + later, [x, y])            # both open: ambiguous anyway, but both meetings are noted
    assert not both
    assert not run(sport, later, [x, y], now=T + 600)
    # once meeting 1 is long past (beyond the late pre-game window) meeting 2 binds again
    now = K + sleeper_links.REMATCH_BACK_S + 60
    refreshed = [dict(q, seen=now - 1, expires=now + 899) for q in (x, y)]
    assert not run(sport, later, refreshed, now=now)  # the same Sleeper ID still belongs to meeting 1
    assert len(run(sport, later, [dict(q, game_id="1389873413210456643") for q in refreshed], now=now)) == 2


@pytest.mark.parametrize("sport", ["cfb", "nfl", "nba"])
def test_opaque_without_meeting_scan_or_with_unreadable_start_fails_closed(sport):
    recs, (x, y) = pair(sport)
    games = Fixtures(sport, ((r, {}) for r in recs), T)
    assert sleeper_links.link(sport, games, [x, y], T) == []          # no meetings -> nothing bound
    odd = deepcopy(recs[0])
    odd["event"].update(id="other", start_utc="not a time", locked=True)
    assert not run(sport, recs + [odd], [x, y])


def test_rematch_runs_through_attach(monkeypatch):
    recs, xs = pair("nba")
    later = deepcopy(recs)
    for r in later:
        r["event"].update(id=r["event"]["id"] + "9", start_utc="2026-12-22T04:00:00Z", lock_utc="2026-12-22T04:00:00Z")
    first = deepcopy(recs)
    for r in first:
        r["event"]["locked"] = True
    source = SimpleNamespace(publication=lambda *_: ("p",), candidates=lambda *_: xs)
    monkeypatch.setitem(sys.modules, "sleeper_extra", source)
    monkeypatch.setattr(prices, "_other", lambda *_: [])
    monkeypatch.setattr(prices, "CACHE", {})
    monkeypatch.setattr(prices, "_STATUS", {})
    monkeypatch.setattr(prices.novig_quotes, "snapshot", lambda *_: None)
    monkeypatch.setattr(sleeper_links, "_SINCE", {"nba": T - 86400})
    for board, expect in ((recs, 2), (first + later, 0)):
        prices.CACHE.clear()
        sleeper_links._SEEN.clear()
        raw = json.dumps({"records": board}).encode()
        out = json.loads(prices.attach("nba", {"at": T}, raw, lambda: T))
        assert len(out.get("comparison_rows", [])) == expect


def test_name_only_identity_needs_agreeing_position():
    """VAN's two Elias Petterssons: the board lists the forward, Sleeper only the defenseman (no ESPN cross-check)."""
    recs, (x, y) = pair("nhl")
    assert len(run("nhl", recs, [x])) == 1
    assert not run("nhl", recs, [dict(x, position="D")])
    assert not run("nhl", recs, [dict(x, position=None)])
    recs[0]["player"]["role"] = ""
    assert not run("nhl", recs, [x])
    recs[0]["player"]["role"] = "LW"                     # same coarse group (forward) as Sleeper's C
    assert len(run("nhl", recs, [x])) == 1
    cbb, (c, _) = pair("cbb")
    assert not run("cbb", cbb, [dict(c, position="C")])
    linked = run("cbb", cbb, [c])
    assert linked and "position" not in json.dumps(linked[0]["offer"])


@pytest.mark.parametrize("sport", ["cfb", "nfl", "nba"])
def test_opaque_binding_waits_after_a_restart(sport, monkeypatch):
    """Started games leave the board: a fresh process cannot know a meeting that already started, so it holds."""
    recs, (x, y) = pair(sport)
    monkeypatch.setattr(sleeper_links, "_SINCE", {})
    assert not run(sport, recs, [x, y])
    now = T + sleeper_links.COLD_HOLD_S
    assert len(run(sport, recs, [dict(q, seen=now - 1, expires=now + 899) for q in (x, y)], now=now)) == 2
    assert len(run("nhl", *pair("nhl"))) == 2                      # dated ids carry their own day: no hold


def test_position_must_agree_on_every_board_row_and_without_espn_id_in_pro_leagues():
    recs, (x, y) = pair("nhl")
    extra = deepcopy(recs[0])
    extra["market"].update(stat="goals", stat_label="goals")
    extra["key"] += "g"
    extra["player"]["role"] = "D"                                  # another platform lists him as a defenseman
    assert not run("nhl", recs + [extra], [x])
    extra["player"]["role"] = ""                                   # an empty role adds nothing
    assert len(run("nhl", recs + [extra], [x])) == 1
    nba, (a, b) = pair("nba")
    a, b = dict(a, espn_id=None), dict(b, espn_id=None)            # no ESPN cross-check: positions decide
    assert len(run("nba", nba, [a, b])) == 2
    assert not run("nba", nba, [dict(a, position="C"), b])
    assert not run("nba", nba, [dict(a, position=None), b])


@pytest.mark.parametrize("sport", ["nba", "cfb", "nfl"])
def test_same_event_id_cannot_hide_ambiguous_clocks(sport):
    recs, quotes = pair(sport)
    bad = deepcopy(recs[0])
    bad["event"].update(locked=True, start_utc="2026-12-22T04:00:00Z")
    assert not run(sport, [bad] + recs, quotes)
    assert not run(sport, recs, quotes)  # conflicting earlier board retained in the meeting window
    sleeper_links._SEEN.clear()
    bad["event"].update(start_utc="broken")
    assert not run(sport, [bad] + recs, quotes)


@pytest.mark.parametrize("sport", ["nba", "cbb"])
def test_all_valid_same_market_positions_checked_before_deduplication(sport):
    recs, (x, y) = pair(sport)
    x.pop("espn_id", None)
    recs[0]["player"]["role"] = "G-F"
    assert not any(q["player"]["name"] == x["player"] for q in run(sport, recs, [x, y]))
    other = deepcopy(recs[0])
    other["player"]["role"] = "SG"
    assert len(run(sport, [other] + recs, [x, y])) == 2
    assert len(run(sport, recs + [other], [x, y])) == 2
    for role in ("F", "F-C", "C", "unknown"):
        recs[0]["player"]["role"] = role
        assert not any(q["player"]["name"] == x["player"] for q in run(sport, recs + [other], [x, y]))
    recs[0]["player"]["role"] = ""
    other["view_only"] = True
    assert not any(q["player"]["name"] == x["player"] for q in run(sport, recs + [other], [x, y]))


def test_exact_defensive_position_only():
    recs, (x, y) = pair("nfl")
    x.pop("espn_id")
    recs[0]["player"]["role"] = "CB"
    assert len(run("nfl", recs, [dict(x, position="CB"), y])) == 2
    assert not run("nfl", recs, [dict(x, position="DB"), y])


def test_first_valid_board_warms_without_waiting_for_player_lookups(monkeypatch):
    recs, quotes = pair("nba")
    raw = json.dumps({"records": recs}).encode()
    state = {"active": False}
    source = SimpleNamespace(leagues=lambda: ("nba",),
                             publication=lambda *_: ("generation",) if state["active"] else (),
                             candidates=lambda _, now: [dict(q, seen=now - 1, expires=now + 899) for q in quotes])
    monkeypatch.setitem(sys.modules, "sleeper_extra", source)
    monkeypatch.setattr(prices, "_other", lambda *_: [{"book": "unusable"}])
    monkeypatch.setattr(prices, "CACHE", {})
    monkeypatch.setattr(prices, "_STATUS", {})
    monkeypatch.setattr(prices.novig_quotes, "snapshot", lambda *_: None)
    monkeypatch.setattr(sleeper_links, "_SINCE", {})
    assert prices.attach("nba", {"at": T}, raw, lambda: T) is raw
    assert sleeper_links._SINCE == {"nba": T}
    state["active"] = True
    now = T + sleeper_links.COLD_HOLD_S - 60
    assert prices.attach("nba", {"at": now}, raw, lambda: now) is raw
    now += 60
    body = prices.attach("nba", {"at": now}, raw, lambda: now)
    assert len(json.loads(body)["comparison_rows"]) == 2
