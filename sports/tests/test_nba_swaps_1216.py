"""POR-DEN later five and IDs from the Dec 15 pre-tip feed. Earlier raw
lineup, later reversals and simulated archive times are independent fixtures.
"""
from contextlib import closing
from copy import deepcopy
import json

import pytest

import pregame_news as core
from sports import config, nba_lineups as feed, nba_swaps as swaps


TIP = "2026-12-16T04:00:00Z"
FIRST = "2026-12-16T03:37:40Z"
NEXT = "2026-12-16T03:52:09Z"
EVENT = dict(id="401910116", state="pre", completed=False, start=TIP,
             home={"id": "22", "abbr": "POR"}, away={"id": "7", "abbr": "DEN"})
PLAYERS = [
    ("Ja Morant", "4279888", 1629630, "PG"), ("Toumani Camara", "4431736", 1641739, "SF"),
    ("Deni Avdija", "4683021", 1630166, "SG"), ("Jayson Kent", "4703889", 1643257, "PF"),
    ("Donovan Clingan", "5105565", 1642270, "C"), ("Sidy Cissoko", "5081727", 1631321, ""),
]
ROW = dict(event="nba:espn:401910116", player="nba:player:espn:5081727", start=TIP,
           home="nba:team:espn:22", away="nba:team:espn:7", team="nba:team:espn:22", prior=FIRST, seen=NEXT)


def sheet(current=True, minute=45, read="03:50:04", modified="03:48:45"):
    people = []
    for name, _, pid, pos in PLAYERS:
        first, last = name.split()
        people.append(dict(personId=pid, firstName=first, lastName=last, playerName=name, teamId=1610612757,
                           lineupStatus="Confirmed", rosterStatus="Active", position=pos,
                           timestamp=f"2026-12-15T22:{minute}:00"))
    if not current:
        people[3]["position"], people[5]["position"] = "", "PF"
    game = dict(gameId="0022600367", gameStatus=1, gameStatusText="11:00 pm ET",
                homeTeam=dict(teamId=1610612757, teamAbbreviation="POR", players=people),
                awayTeam=dict(teamId=1610612743, teamAbbreviation="DEN", players=[]))
    return dict(day="20261215", games=[game], pairs=[["POR", "DEN"]],
                response_at=f"2026-12-16T{read}Z", scraped_at=f"2026-12-16T{read}Z",
                modified_at=f"2026-12-16T{modified}Z")


def old():
    return sheet(False, 30, "03:37:39", "03:33:00")


@pytest.fixture
def worker(tmp_path, monkeypatch):
    monkeypatch.setenv("PREGAME_NEWS", "1")
    monkeypatch.setenv("PREGAME_NEWS_MAX_MB", "32")
    monkeypatch.setenv("SPORTS_NBA_STARTERS_1215", "1")
    path = config.DATA_DIR / "model/nba-starter-changes.json"
    roster = [("POR", n, e, "22", feed.utc(FIRST).timestamp()) for n, e, _, _ in PLAYERS]
    monkeypatch.setattr(feed.listed_roster, "entries", lambda *a, **kw: roster)
    with closing(core.connect(tmp_path / "news.db")) as con:
        def run(at, data, observer=core.observe):
            monkeypatch.setattr(feed, "now", lambda: feed.utc(at))
            monkeypatch.setattr(feed, "_feed", lambda *a: data)
            result = feed.capture(con, [(feed.utc(TIP), EVENT)], observer, archive=core)
            assert not con.in_transaction
            return result

        yield run, con, path


def test_committed_observed_clocks_only_and_unchanged_read_is_a_noop(worker, monkeypatch):
    run, con, path = worker
    assert run(FIRST, old())["written"] == 1 and not path.exists()
    summary = run(NEXT, sheet())
    assert path.is_file() and json.loads(path.read_bytes()) == {"v": 1, "rows": [ROW]}
    assert summary["active_swaps"] == 1
    assert con.execute("SELECT COUNT(*) FROM news").fetchone()[0] == 2
    monkeypatch.setattr(swaps.os, "replace", lambda *a: pytest.fail("duplicate publication"))
    repeated = run("2026-12-16T03:54:00Z", sheet())
    assert repeated["written"] == 0 and repeated["active_swaps"] == 1


def test_previous_confirmations_remain_with_exact_prior_when_player_returns(worker):
    run, _, path = worker
    at2 = "2026-12-16T03:40:00Z"
    run(FIRST, old())
    run(at2, sheet(False, 35, "03:39:59", "03:39:00"))
    run(NEXT, sheet())
    assert {r["prior"] for r in json.loads(path.read_bytes())["rows"]} == {FIRST, at2}
    back, out = "2026-12-16T03:56:00Z", "2026-12-16T03:59:40Z"
    run(back, sheet(False, 53, "03:55:59", "03:55:00"))
    run(out, sheet(True, 58, "03:59:38", "03:59:08"))
    by_time = {r["prior"]: r for r in json.loads(path.read_bytes())["rows"]}
    assert by_time == {FIRST: ROW, at2: dict(ROW, prior=at2), NEXT: dict(ROW, prior=NEXT, seen=back,
                       player="nba:player:espn:4703889"), back: dict(ROW, prior=back, seen=out)}
    assert run(TIP, sheet())["active_swaps"] == 0
    assert json.loads(path.read_bytes()) == {"v": 1, "rows": []}


@pytest.mark.parametrize("fault", ["unconfirmed", "omission", "wrong_game", "wrong_club", "kept",
                                   "duplicate", "moved_id", "prior_clock", "prior_source", "stale_prior",
                                   "incomplete_prior", "bad_prior_team", "stale_new", "not_committed",
                                   "budget", "wrong_provider", "withdrawal", "old_source", "bad_hash"])
def test_no_retraction_from_absence_or_unproven_archived_pair(worker, monkeypatch, fault):
    run, con, path = worker
    def prior(c, sport, league, kind, scope, items, **kw):
        s = next(iter(items.values()))
        five = s["home"]["starters"]
        if fault == "prior_clock":
            kw["observed_at"] = NEXT
        if fault == "prior_source":
            kw["source"] = "espn summary"
        if fault == "stale_prior":
            five[0]["source_at"] = "2026-12-16T03:10:00Z"
        if fault == "incomplete_prior":
            five.pop()
        if fault == "bad_prior_team":
            s["away"]["id"] = "17"
        if fault == "wrong_provider":
            s["platform"] = "other"
        if fault == "bad_hash":
            with monkeypatch.context() as ctx:
                ctx.setattr(core, "_hash", lambda value: "invalid")
                return core.observe(c, sport, league, kind, scope, items, **kw)
        return core.observe(c, sport, league, kind, scope, items, **kw)

    assert run(FIRST, old(), prior)["written"] == 1
    new = sheet()
    g = new["games"][0]
    players = g["homeTeam"]["players"]
    if fault == "omission":
        players[3]["position"] = ""
    if fault == "unconfirmed":
        players[3]["lineupStatus"] = "Expected"
    if fault == "withdrawal":
        new["games"] = []
    if fault == "wrong_game":
        g["gameId"] = "0022600366"
    if fault == "wrong_club":
        g["awayTeam"]["teamId"] += 1
    if fault == "kept":
        new = sheet(False)
    if fault == "duplicate":
        players.append(deepcopy(players[0]))
    if fault == "moved_id":
        players.pop()
        players[3]["personId"] = 1631321
    if fault == "old_source":
        players[3]["timestamp"] = "2026-12-15T22:30:00"
    if fault == "stale_new":
        players[0]["timestamp"] = "2026-12-15T22:26:00"
    if fault == "budget":
        monkeypatch.setenv("PREGAME_NEWS_MAX_MB", "0")
    observer = core.observe
    if fault == "not_committed":
        observer = lambda *a, **kw: dict(new=0, changed=1, budget_skipped=0)
    result = run(NEXT, new, observer)
    assert not path.exists() and not result.get("swap_errors")
    if fault in ("budget", "not_committed"):
        assert con.execute("SELECT COUNT(*) FROM news").fetchone()[0] == 1


def test_retry_after_failed_atomic_write_uses_stored_clock(worker, monkeypatch):
    run, con, path = worker
    run(FIRST, old())
    with monkeypatch.context() as ctx:
        def failed(*args):
            assert not con.in_transaction
            raise OSError("test failure")

        ctx.setattr(swaps.os, "replace", failed)
        stats = run(NEXT, sheet())
        assert stats["written"] == stats["swap_errors"] == 1
        assert not path.exists() and not list(path.parent.glob("*.tmp"))
    assert run("2026-12-16T03:54:00Z", sheet())["written"] == 0
    assert json.loads(path.read_bytes())["rows"] == [ROW]


def test_capacity_never_truncates_json(worker):
    _, _, path = worker
    rows = [dict(ROW, player=f"nba:player:espn:{n}") for n in range(1, 180)]
    n = swaps.publish(rows, feed.utc(NEXT))
    assert 0 < n <= 128 and path.stat().st_size <= 32768
    assert json.loads(path.read_bytes()) == {"v": 1, "rows": rows[:n]}


ESPN = "2026-12-16T03:37:42Z"


def espn_starter(con, at=ESPN, *, source="espn summary", start=TIP, event=EVENT["id"],
                 player=ROW["player"], team="POR", **flags):
    from sports.pregame_news import parse_summary

    athlete = dict(athlete=dict(id=player.rsplit(":", 1)[1], displayName="Sidy Cissoko"),
                   starter=True, active=True, didNotPlay=False)
    athlete.update(flags)
    body = {"boxscore": {"players": [{"team": {"abbreviation": team},
                                     "statistics": [{"athletes": [athlete]}]}]}}
    _, lineup = parse_summary(body, "nba")
    core.observe(con, "sports", "nba", "lineup", "event:nba:" + event,
                 {(player, event): next(iter(lineup.values()))}, observed_at=at, start_at=start, source=source)


@pytest.mark.parametrize("espn", [None, ESPN])
def test_capture_correction_reaches_explicit_primary_before_a_new_build(worker, monkeypatch, espn):
    """The collector, atomic file and conditional board read agree on one clock."""
    from types import SimpleNamespace
    from sports import api_board, nba_starter_wire

    run, con, path = worker
    run(FIRST, old())
    if espn:
        # run_league archives ESPN after the official capture. A direct ESPN
        # starter takes precedence over the official supplement in nmr-1.
        from sports.model import fwdrec
        espn_starter(con, espn)
        av = fwdrec.read_availability(con, "nba", "2026-12-16T03:43:10Z",
                                      ROW["event"], TIP, ["5081727"], FIRST)
        info = av["players"]["5081727"]
        assert info["lineup"]["starter"] is True and info["lineup_observed_at"] == espn
    board = config.DATA_DIR / "snapshots" / "nba" / "board.json"
    board.parent.mkdir(parents=True, exist_ok=True)
    sealed = b'{"league":"nba","part":"primary","markets":[]}'
    board.write_bytes(sealed)
    monkeypatch.setattr(api_board, "_FILES", {})
    monkeypatch.setattr(nba_starter_wire, "_SOURCE", None)
    monkeypatch.setattr(nba_starter_wire, "_JOINED", None)
    monkeypatch.setattr(nba_starter_wire, "time", lambda: feed.utc(NEXT).timestamp())
    req = SimpleNamespace(query={"league": "nba", "part": "primary"})
    first = api_board.board(req)[1]
    assert first == sealed
    assert run(NEXT, sheet())["active_swaps"] == 1
    changed = api_board.board(req)[1]
    expected = dict(ROW, prior=espn or FIRST)
    assert json.loads(changed)["nba_starter_changes"] == {"v": 1, "rows": [expected]}
    assert api_board.board(req)[1] is changed
    assert api_board.board(SimpleNamespace(query={"league": "nba"}))[1] == sealed
    assert board.read_bytes() == sealed and path.is_file()
    assert run(TIP, sheet())["active_swaps"] == 0
    assert api_board.board(req)[1] == sealed


@pytest.mark.parametrize("invalid", [
    {"source": "other"}, {"event": "401910117"}, {"team": "DEN"}, {"player": "nba:player:espn:4279888"},
    {"start": "2026-12-16T04:10:00Z"}, {"starter": False}, {"starter": 1}, {"active": False},
    {"didNotPlay": True}, {"at": FIRST}, {"at": "2026-12-16T03:45:00Z"}, {"at": NEXT},
])
def test_unrelated_or_conflicting_espn_does_not_extend_the_official_clock(worker, invalid):
    run, con, path = worker
    run(FIRST, old())
    espn_starter(con, **invalid)
    run(NEXT, sheet())
    assert json.loads(path.read_bytes())["rows"] == [ROW]


def test_espn_after_replacement_cannot_extend_an_earlier_starter(worker):
    run, con, path = worker
    run(FIRST, old())
    run(NEXT, sheet())
    espn_starter(con, "2026-12-16T03:52:11Z")
    # A later refresh of the same replacement cannot undo a reconfirmation.
    run("2026-12-16T03:59:40Z", sheet(True, 58, "03:59:38", "03:59:08"))
    assert json.loads(path.read_bytes())["rows"] == [ROW]
