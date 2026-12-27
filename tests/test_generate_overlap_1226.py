"""Exercise a real mixed top build across a long NFL wait, with no provider reads."""
import time
from datetime import datetime, timezone

import pytest

import gen_sports
import grade_every
import workspace_api as api
import workspace_listings as listing
from tests.test_autobuild_stages import rec
from tests.test_gen_board_letters_1224 import env, get, make, nba, picks, put, rows  # noqa: F401


def publish(cut, *, line=7.5, units=1, **changes):
    # CS2 reuses identical body bytes, replacing its private index on each publication.
    index = {("prizepicks", f"cs{i}"): {"line": line, "units": units} for i in range(2)}
    cut.update(at=time.time(), gen=cut["gen"] + 1, index=index, **changes)


@pytest.fixture
def race(nba, monkeypatch):  # noqa: F811
    put(nba, rows(n=12))
    monkeypatch.setattr(listing, "LIVE", {})
    monkeypatch.setattr(gen_sports, "laid_over", lambda *a: None)
    monkeypatch.setenv("SCOUT_BUILD_MODES", "1")
    cut = dict(gen=0, body=b'{"records":[{"line":7.5}]}', feeds={"prizepicks": {"state": "ok"}},
               hold_rev=1, held_stats=0, ua="same")
    publish(cut)
    monkeypatch.setattr(api, "_SNAP", cut)
    pool, build = api._slip_pool, api.sq.build
    seen = dict(read=[], log=[], search=[], during=lambda: None, wait=lambda: None, native=True)

    def read(srv, sport, table, snaps, stages, sources):
        seen["read"].append(sport)
        if sport == "nba" and not seen["native"]:
            return pool(srv, sport, table, snaps, stages, sources)
        if sport == "nfl":
            seen["wait"]()
        if sport != "cs2":
            return None
        grade = grade_every.mark(sport) if gen_sports.board_on() else "off"
        selection = (grade, api._gen_feeds(cut), api.sq.source_holds_on())
        sources[sport] = dict(cut, _selection=selection)
        snaps[sport] = api._iso(cut["at"])
        if not seen["native"]:
            return [], {}
        now = datetime.now(timezone.utc)
        records = [rec("cs2", book=book, rid=rid, player=rid, event=rid, team=rid,
                       grade="A", stat="kills", period="maps_1_2", now=now, **terms)
                   for (book, rid), terms in cut["index"].items()]
        return [api.sq.make_leg(r, None) for r in records if not api.sq.exclusion(r, now)], {}

    def search(legs, opts):
        result = build(legs, opts)
        seen["search"].append(result)
        seen["during"]()
        return result

    monkeypatch.setattr(api, "_slip_pool", read)
    monkeypatch.setattr(api.sq, "build", search)
    monkeypatch.setattr(api, "_log_generated", lambda *args: seen["log"].append(args[2]))
    return nba, cut, seen


def mixed(app, **q):
    return make(app, mode="top", platform="prizepicks", type="power", sports="cs2,lol,nba,nfl", **q)


@pytest.mark.parametrize(("count", "size"), [(2, 6), (8, 3)])
def test_slow_nfl_does_not_invalidate_cs2_before_search(race, count, size):
    app, cut, seen = race
    seen["native"] = False
    seen["wait"] = lambda: publish(cut, line=8.5, body=b'{"records":[{"line":8.5}]}')
    status, reply = mixed(app, slips=count, picks=size)
    assert status == 200, reply
    assert len(reply["slips"]) == count and all(len(s["legs"]) == size for s in reply["slips"])
    assert seen["read"] == ["nba", "nfl", "lol", "cs2"]
    assert reply["options"]["sports"] == ["cs2", "lol", "nba", "nfl"]
    assert list(reply["pool"]["snapshots"]) == ["cs2", "nba"]
    assert len(seen["log"]) == len(seen["search"]) == 1
    assert mixed(app, slips=count, picks=size) == (200, reply)
    assert len(seen["read"]) == 4 and len(seen["log"]) == len(seen["search"]) == 1
    status, board = get(app, "board?sport=nba")
    assert status == 200
    facts = {(r["offer"]["platform"], r["offer"]["offer_id"]): r["scout"] for r in board["records"]}
    for leg in picks(reply):
        scout = facts[leg["book"], leg["row_id"]]
        assert scout["units"] > 0 and not scout.get("no_stake") and not scout.get("source_hold")
        assert scout.get("ap") and scout.get("ga")  # gen-2 sizes these independently


def test_identical_publication_during_search_needs_no_rebuild_or_repeat_log(race):
    app, cut, seen = race
    seen["during"] = lambda: publish(cut)
    status, reply = mixed(app)
    assert status == 200 and picks(reply), reply
    assert all(l["model_staked"] for l in picks(seen["search"][0]))
    assert mixed(app) == (status, reply)
    assert len(seen["read"]) == 4 and len(seen["log"]) == len(seen["search"]) == 1


def test_board_sizing_alone_does_not_authorize_mid_search_republication(race):
    app, cut, seen = race
    seen["native"] = False
    seen["during"] = lambda: publish(cut)
    status, reply = mixed(app)
    assert status == 503 and "slips" not in reply and not seen["log"]
    assert len(seen["search"]) == 1 and any(not l["model_staked"] for l in picks(seen["search"][0]))


@pytest.mark.parametrize("change", [
    {"body": b'{"records":[]}'}, {"line": 9.5}, {"units": 0}, {"hold_rev": 2}, {"held_stats": 1},
    {"ua": "changed"}, {"feeds": {"prizepicks": {"state": "stale"}}},
])
def test_search_cannot_log_or_replay_after_actual_change(race, change):
    app, cut, seen = race
    seen["during"] = lambda: publish(cut, **change)
    status, reply = mixed(app)
    assert status == 503 and "lines changed" in reply.get("error", "") and "slips" not in reply
    assert not seen["log"] and len(seen["search"]) == 1 and len(seen["read"]) == 4


def empty_lol(monkeypatch):
    """The sport is requested, healthy and empty. No stand-in LoL legs."""
    import workspace_lol as lol
    cut = dict(gen=1, at=time.time(), body=b'{"records":[]}', index={},
               feeds={"prizepicks": {"state": "ok"}})
    monkeypatch.setattr(lol, "_SNAP", cut)
    original = api._slip_pool

    def pool(srv, sport, table, snaps, stages, sources):
        result = original(srv, sport, table, snaps, stages, sources)
        if sport == "lol":
            grade = grade_every.mark(sport) if gen_sports.board_on() else "off"
            sources[sport] = dict(cut, _selection=(grade, api._gen_feeds(cut), api.sq.source_holds_on()))
            snaps[sport] = api._iso(cut["at"])
            return [], {}
        return result

    monkeypatch.setattr(api, "_slip_pool", pool)
    return cut


def test_empty_league_poll_during_slow_football_read_is_taken_before_search(race, monkeypatch):
    app, _, seen = race
    seen["native"] = False
    cut = empty_lol(monkeypatch)
    seen["wait"] = lambda: cut.update(gen=2, at=time.time(), index={}, body=b'{"tick":2,"records":[]}')
    code, reply = mixed(app, slips=4, picks=3)
    assert code == 200 and len(reply["slips"]) == 4
    assert len(picks(reply)) == 12 and all(leg["sport"] == "nba" for leg in picks(reply))
    assert reply["pool"]["snapshots"]["lol"] == api._iso(cut["at"])
    assert list(reply["pool"]["snapshots"]) == ["cs2", "lol", "nba"]
    assert len(seen["read"]) == 4 and len(seen["log"]) == len(seen["search"]) == 1
    assert mixed(app, slips=4, picks=3) == (200, reply)
    assert len(seen["read"]) == 4 and len(seen["log"]) == 1


def test_large_football_slate_cannot_age_a_smaller_slate_while_waiting(race, monkeypatch):
    import workspace_sports as ws
    app, _, seen = race
    # Waiting for NFL spans a fresh NBA publication. The selected NBA
    # source must come from after this wait, never a search on the old cut.
    old = dict(gen=1, at=time.time(), body=b'{"records":[]}', index={}, feeds={})
    large = dict(old, body=b'{"records":[],"other":"large"}')
    monkeypatch.setattr(ws, "_SNAP", dict(ws._SNAP, nba=old, nfl=large))
    seen["wait"] = lambda: ws._SNAP.update(nba=dict(old, gen=2, index={}))
    observed = []
    read = api._slip_pool

    def pool(srv, sport, table, snaps, stages, sources):
        result = read(srv, sport, table, snaps, stages, sources)
        if sport == "nba":
            snap = dict(ws._SNAP[sport])
            observed.append(snap["gen"])
            grade = grade_every.mark(sport) if gen_sports.board_on() else "off"
            sources[sport] = dict(snap, _selection=(grade, api._gen_feeds(snap), api.sq.source_holds_on()))
            return [], {}
        return result

    monkeypatch.setattr(api, "_slip_pool", pool)
    code, reply = mixed(app)
    assert code == 200 and picks(reply) and observed == [2]
    assert seen["read"] == ["nfl", "nba", "lol", "cs2"]
    assert len(seen["log"]) == len(seen["search"]) == 1


def test_league_publication_after_search_still_invalidates_batch(race, monkeypatch):
    app, _, seen = race
    cut = empty_lol(monkeypatch)
    seen["during"] = lambda: cut.update(gen=2, index={("prizepicks", "new"): {}})
    code, reply = mixed(app)
    assert code == 503 and reply.get("code") == "lines_changed"
    assert not seen["log"] and len(seen["search"]) == 1


NINE = ("cs2", "lol", "nba", "nfl", "soccer", "tennis", "cfb", "nhl", "valorant")


def expanded_request(monkeypatch, app, sports):
    # Use the production settings from the nine-sport request. These tests
    # exercise the route through the same per-sport filters as other top builds.
    monkeypatch.setattr(api, "access", lambda *a, **kw: dict.fromkeys(sports, True))
    monkeypatch.setattr(api, "_new_on", lambda: tuple(s for s in api.NEW_SPORTS if s in sports))
    monkeypatch.setattr(gen_sports, "on", lambda: True)
    return make(app, mode="top", platform="prizepicks", type="power",
                sports=",".join(sports), slips=8, picks=3)


@pytest.mark.parametrize("sports", [NINE, NINE[1:], api.SLIP_SPORTS + api.NEW_SPORTS])
def test_wide_search_takes_the_new_league_poll_once_after_heavy_sports(race, monkeypatch, sports):
    app, _, seen = race
    seen["native"] = False
    cut = empty_lol(monkeypatch)
    read = api._slip_pool

    def pool(srv, sport, table, snaps, stages, sources):
        if sport == "cfb":
            cut.update(gen=2, at=time.time(), index={}, body=b'{"tick":2,"records":[]}')
        return read(srv, sport, table, snaps, stages, sources)

    monkeypatch.setattr(api, "_slip_pool", pool)
    status, reply = expanded_request(monkeypatch, app, sports)
    assert status == 200, reply
    assert reply["options"]["sports"] == list(sports)
    assert len(reply["slips"]) == 8 and len(picks(reply)) == 24
    assert all(leg["sport"] == "nba" for leg in picks(reply))
    assert set(seen["read"]) == set(sports) and len(seen["read"]) == len(sports)
    assert seen["read"].index("cfb") < seen["read"].index("lol")
    if "cs2" in sports:
        assert seen["read"][-1] == "cs2"
    assert reply["pool"]["snapshots"]["lol"] == api._iso(cut["at"])
    assert len(seen["log"]) == len(seen["search"]) == 1
    assert expanded_request(monkeypatch, app, sports) == (status, reply)
    assert len(seen["read"]) == len(sports) and len(seen["log"]) == 1


def test_newer_sport_wait_cannot_pin_old_cs2_rows(race, monkeypatch):
    app, cut, seen = race
    seen["native"] = False
    read = api._slip_pool

    def pool(srv, sport, table, snaps, stages, sources):
        if sport == "nhl":
            publish(cut, line=8.5, body=b'{"records":[{"line":8.5}]}')
        return read(srv, sport, table, snaps, stages, sources)

    monkeypatch.setattr(api, "_slip_pool", pool)
    status, reply = expanded_request(monkeypatch, app, NINE)
    assert status == 200 and len(picks(reply)) == 24
    assert reply["pool"]["snapshots"]["cs2"] == api._iso(cut["at"])
    assert len(seen["read"]) == 9 and len(seen["log"]) == len(seen["search"]) == 1


@pytest.mark.parametrize("moment", ["read", "search", "unchanged", "unrelated"])
def test_missing_sport_cannot_stamp_its_first_publication_as_searched(race, monkeypatch, moment):
    """An unavailable pool can coexist with NBA slips, but a new CFB board
    must never be cached as though it were part of that earlier search."""
    import workspace_newsports as newer

    app, _, seen = race
    seen["native"] = False
    monkeypatch.setattr(newer, "_SNAP", {})
    sports = ("nba", "cfb")
    read = api._slip_pool

    def publish_first(sport="cfb"):
        newer._SNAP[sport] = dict(gen=1, at=time.time(), built_at=time.time(),
                                  body=b'{"records":[]}', index={}, feeds={})

    def pool(srv, sport, table, snaps, stages, sources):
        result = read(srv, sport, table, snaps, stages, sources)
        if sport == "cfb":
            assert result is None
            if moment == "read":
                publish_first()
        return result

    monkeypatch.setattr(api, "_slip_pool", pool)
    if moment == "search":
        seen["during"] = publish_first
    if moment == "unrelated":
        seen["during"] = lambda: publish_first("nhl")
    status, reply = expanded_request(monkeypatch, app, sports)
    assert len(seen["read"]) == 2 and len(seen["search"]) == 1
    if moment in ("read", "search"):
        assert status == 503 and reply.get("code") == "lines_changed"
        assert not seen["log"]
        assert api.GEN_STOPS[-1]["sport"] == "cfb"
        assert api.GEN_STOPS[-1]["reason"] == "board"
    else:
        assert status == 200 and reply["pool"]["unavailable"] == ["cfb"]
        assert len(picks(reply)) == 24 and len(seen["log"]) == 1
        assert expanded_request(monkeypatch, app, sports) == (status, reply)
        assert len(seen["read"]) == 2 and len(seen["log"]) == 1


def test_wide_search_never_records_an_invalidated_selection(race, monkeypatch):
    app, _, seen = race
    seen["native"] = False
    cut = empty_lol(monkeypatch)
    seen["during"] = lambda: cut.update(gen=2, index={("prizepicks", "new"): {}})
    status, reply = expanded_request(monkeypatch, app, NINE)
    assert status == 503 and reply.get("code") == "lines_changed"
    assert not seen["log"] and len(seen["search"]) == 1 and len(seen["read"]) == 9
    stop = api.gen_timings()["selection_stops"][-1]
    assert stop == {"at": stop["at"], "reason": "board", "sport": "lol"}
    assert "selection_stops" not in reply


@pytest.mark.parametrize(("field", "reason"), [
    (1, "board"), (2, "board"), (3, "index"), (4, "grades"), (5, "feed"),
    (6, "inventory"), (7, "age"), (8, "price_due")])
def test_diagnostic_keeps_only_the_first_sport_and_gate(monkeypatch, field, reason):
    from collections import deque

    stops = deque(maxlen=api.GEN_STOPS.maxlen)
    monkeypatch.setattr(api, "GEN_STOPS", stops)
    old = ("nba", *range(8))
    new = list(old)
    new[field] = "private-provider-change"
    for i in range(75):
        api._gen_changed([0, True, old], [0, True, tuple(new)])
    assert len(stops) == 32
    assert all(r == {"sport": "nba", "at": r["at"], "reason": reason} for r in stops)
    api._gen_changed([0, True, old], [1, True, old])
    assert stops[-1]["reason"] == "hold_policy" and stops[-1]["sport"] is None
    api._gen_stop("age", "private-provider-value")
    assert stops[-1]["sport"] is None
