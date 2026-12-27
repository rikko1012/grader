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
    assert seen["read"] == ["lol", "nba", "nfl", "cs2"]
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
