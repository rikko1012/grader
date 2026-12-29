"""NBA/NFL portraits must follow the finished board even during a league refresh."""
import json
import threading
import time
from copy import deepcopy
from types import SimpleNamespace

import pytest

import board_first
import img_cache as ic
import img_index as ix
import major_portraits as mp
import workspace_listings as wl
import workspace_ready as wr
import workspace_sports as ws
from history_point import ladders
from sports import board_images
from tests.test_img_cache import cache, png  # noqa: F401


@pytest.fixture
def setup(cache, monkeypatch):
    monkeypatch.setattr(wr, "_READY", {})
    monkeypatch.setattr(ws, "_SNAP", {})
    monkeypatch.setattr(wl, "LIVE", {})
    monkeypatch.setattr(wr, "_sources", lambda *a: ("same", set(), ()))
    monkeypatch.setenv("SCOUT_BOARD_READY", "1")
    monkeypatch.setenv("SCOUT_PERIOD_PORTRAITS", "1")
    monkeypatch.setenv("SCOUT_IMG_INDEX_BEHIND", "1")
    notes = []
    monkeypatch.setattr(board_first, "note", lambda *a: notes.append(a[3]))
    return SimpleNamespace(_board_stale=lambda _: 60, notes=notes, compress_br=lambda *a: ("etag", None))


def example(sport, *, gen=1, who="20", ladder=False):
    at = int(time.time())
    first, team, other, role, stat = (("Guard One", "BOS", "MIA", "G", "points") if sport == "nba"
                                     else ("Runner One", "BUF", "MIA", "RB", "rush_yds"))
    full = ["111", at+900, "432", "10", first, team, other, role, stat, "Stat", "full_game", 10.5, True, True, 0]
    split = ["222", *full[1:3], who, *full[4:10], "q1", 1.5, True, True, 0]
    inv = board_images.Inventory("prizepicks")
    art = "https://static.prizepicks.com/images/teams/nfl/team/4.webp"
    for part, row in (("", full), ("1Q", split)):
        inv.accept(dict(id=row[3], attributes=dict(league=sport.upper()+part, name=first, display_name=first,
                   ppid=sport.upper()+"_player_"+"a"*24, team=team, position=role, combo=False, image_url=art)))
    owners = inv.period_owners(sport, [full, split])
    assert owners == {who:"10"}
    start = wl._iso(full[1])
    event = dict(id=sport + ":espn:1", status="scheduled", teams=full[5:7], start_utc=start, lock_utc=start)
    actor = dict(id=sport + ":player:espn:77", name=first, team=team, team_abbr=team, role=role)
    primary = dict(player=actor, event=event, sport=sport)
    x = dict(e=event["id"], start=start, rec=wl._dump(primary), pid=actor["id"], portrait=mp.row(primary),
             l=full[11], scope=full[10], st=full[8], o=[True, True], name=first)
    snap = dict(gen=gen, at=at, body=wl._dump({"records":[primary]}),
                index={("prizepicks", wl._base_id("prizepicks", full[0])):x})
    book = dict(league=sport, v=1, at=at, book="prizepicks", rows=[full, split], portrait_owners=owners)
    if ladder:
        book["rows"] = [full]
        book["ladders"] = ladders.pack([("demon", split)], [full])
    return snap, book


def merge(sport, snap, book):
    return wl.build(sport, snap, {"books":[book]}, time.time())


def publish(srv, sport, snap, view):
    ws._SNAP[sport], wl.LIVE[sport] = snap, view
    answer = wr.keep(srv, sport, view["body"], snap, view, wr._sources(sport, time.time()))
    assert answer["body"] == view["body"] and b"portrait" not in answer["body"]
    return answer["portraits"]


def listed(srv, sport, wait=True):
    return json.loads(ix.index(srv, sport, wait=wait))["p"]


@pytest.mark.parametrize("sport", ["nba", "nfl"])
@pytest.mark.parametrize("outcome", ["ready", "empty", "withdrawn", "replaced"])
def test_only_an_active_empty_first_build_invites_a_member_retry(setup, sport, outcome, monkeypatch):
    import server
    import workspace_api

    queued = []
    monkeypatch.setenv("SCOUT_IMG_INDEX_BG", "1")
    monkeypatch.setattr(threading, "Thread", lambda target, **kw: SimpleNamespace(start=lambda: queued.append(target)))
    monkeypatch.setattr(ws, "snapshot", lambda *a: pytest.fail("another primary read"))
    monkeypatch.setattr(workspace_api, "access", lambda *a: {sport: True})
    monkeypatch.setattr(server, "_board_stale", setup._board_stale)
    key = "p", sport, "77"
    if outcome != "empty":
        assert ic._write(key, png())
        ic.reset()  # first process read has to find the local file on disk
    snap, book = example(sport)
    pub = publish(setup, sport, snap, merge(sport, snap, book))
    assert pub["preview"] == ix.EMPTY
    route = SimpleNamespace(path=f"/img/index/{sport}.json")
    replies = []
    h = SimpleNamespace(_v3_on=lambda: True, allowed=lambda: True, _upgrade_on=lambda q: True,
                        send=lambda code, data, headers: replies.append((code, data, headers)),
                        send_shared=lambda *a, **kw: pytest.fail("cached a pending response"))
    try:
        for _ in range(2):
            assert server.Handler._img_route(h, route, {})
        assert replies == [(200, ix.WARMING, {"Cache-Control":"private, no-store"})] * 2
        assert len(queued) == 1
        assert ix.index(setup, sport) == ix.EMPTY and ix.index(setup, sport, wait=True) == ix.EMPTY
        if outcome == "withdrawn":
            wr._READY.clear()
            wl.LIVE.clear()
            assert ix.member_index(setup, sport) is ix.EMPTY
        elif outcome == "replaced":
            ic.ready(key)
            snap, book = example(sport, gen=2, who="30")
            publish(setup, sport, snap, merge(sport, snap, book))
            preview = json.loads(ix.member_index(setup, sport))
            assert "warming" not in preview and preview["p"][sport + ":prizepicks:30"][0]
            assert sport + ":prizepicks:20" not in preview["p"]
    finally:
        for run in queued:
            run()
    if outcome in ("withdrawn", "replaced"):
        assert sport not in ix._MEMO
        return
    body = ix.member_index(setup, sport)
    assert "warming" not in json.loads(body) and len(queued) == 1
    if outcome == "empty":
        assert body is ix.EMPTY
    else:
        assert json.loads(body)["p"][sport + ":prizepicks:20"][0]


@pytest.mark.parametrize("sport", ["nba", "nfl"])
@pytest.mark.parametrize("started", [True, False])
def test_a_fast_finish_or_failed_start_never_leaves_a_warming_marker(setup, sport, started, monkeypatch):
    monkeypatch.setenv("SCOUT_IMG_INDEX_BG", "1")
    assert ic._write(("p", sport, "77"), png())
    ic.reset()
    snap, book = example(sport)
    publish(setup, sport, snap, merge(sport, snap, book))

    def worker(target, **kw):
        if not started:
            raise RuntimeError("no worker available")
        return SimpleNamespace(start=target)

    monkeypatch.setattr(threading, "Thread", worker)
    body = ix.member_index(setup, sport)
    assert not ix._SPORT_LOCKS[sport].locked()
    if started:
        assert json.loads(body)["p"][sport + ":prizepicks:20"][0]
    else:
        assert body is ix.EMPTY


@pytest.mark.parametrize("sport", ["nba", "nfl"])
@pytest.mark.parametrize("ladder", [False, True])
def test_public_actors_survive_primary_generation_change_without_a_fetch(setup, monkeypatch, sport, ladder):
    snap, book = example(sport, ladder=ladder)
    view = merge(sport, snap, book)
    without = merge(sport, snap, dict(book, portrait_owners={}))
    assert view["body"] == without["body"] and view["cards"] == without["cards"]
    key, target = ("p", sport, "77"), sport + ":prizepicks:20"
    ic._write(key, png())
    # No disk, network or image registration as part of board publication.
    with monkeypatch.context() as m:
        for name in ("ready", "register", "enqueue", "start_warmer"):
            m.setattr(ic, name, lambda *a: pytest.fail("a public board queued or read a file"))
        source = publish(setup, sport, snap, view)
    assert len(source["portrait_rows"]) == 2
    first = json.loads(view["body"])["records"][0]
    assert first["player"]["id"] == target and not first["slip_ok"]
    # A newer primary is present while members still receive the completed board.
    ws._SNAP[sport] = dict(snap, gen=2)
    wl.LIVE[sport] = None
    monkeypatch.setattr(ws, "snapshot", lambda *a: pytest.fail("picture lookup fetched another generation"))
    expected = ic.url_path(key, ic.ready(key)[0])
    assert ix.first(setup, sport, [first], setup.notes[-1])["p"][target][0] == expected
    assert listed(setup, sport)[target][0] == expected
    assert [k for k in ic._SRC if k[0] == "p"] == [key]
    assert ix.first(setup, sport, [first], setup.notes[-1])["p"][target][0] == expected
    assert "portrait_owners" not in json.loads(view["body"])


@pytest.mark.parametrize("sport", ["nba", "nfl"])
def test_new_roster_beats_hot_memo_even_while_builder_is_busy(setup, sport):
    ic._write(("p", sport, "77"), png())
    snap, book = example(sport)
    publish(setup, sport, snap, merge(sport, snap, book))
    old = sport + ":prizepicks:20"
    assert listed(setup, sport)[old][0]
    snap, book = example(sport, gen=2, who="30")
    view = merge(sport, snap, book)
    publish(setup, sport, snap, view)
    target = sport + ":prizepicks:30"
    with ix._SPORT_LOCKS[sport]:
        now = listed(setup, sport, wait=False)
        assert old not in now and now[target][0]
    assert listed(setup, sport) == now
    # Same public bytes, revoked private proof. No stale fallback by reused ID.
    view = dict(view, period_portraits={})
    publish(setup, sport, snap, view)
    first = json.loads(view["body"])["records"][0]
    assert not ix.first(setup, sport, [first], setup.notes[-1]).get("p", {}).get(target, [""])[0]
    assert not listed(setup, sport).get(target, [""])[0]


@pytest.mark.parametrize("conflict", ["app", "event", "team", "role", "start", "opponent", "player", "id", "odds",
                                      "started", "dual", "disabled", "closed", "self", "combo"])
def test_period_receipt_requires_exact_current_offer_and_vetoes_conflicts(setup, monkeypatch, conflict):
    sport = "nfl"
    snap, book = example(sport)
    x, = snap["index"].values()
    split = book["rows"][1]
    if conflict == "app":
        book["book"] = "underdog"
    elif conflict == "self":
        book["portrait_owners"] = {"20":"20"}
    elif conflict == "disabled":
        monkeypatch.setenv("SCOUT_PERIOD_PORTRAITS", "0")
    elif conflict == "closed":
        book["at"] -= wl.keep_s()+1
    elif conflict == "dual":
        full = deepcopy(book["rows"][0])
        full[0] = "135"
        book["rows"].append(full)
        snap["index"]["prizepicks",wl._base_id("prizepicks",full[0])] = dict(x,pid="nfl:player:espn:88")
    elif conflict == "started":
        x["started"] = True
    elif conflict == "odds":
        x["l"] += 1
    else:
        field = dict(event=2, team=5, role=7, start=1, opponent=6, player=4, id=3, combo=14)[conflict]
        split[field] = split[field]+1 if isinstance(split[field],int) else "wrong"
    view = merge(sport, snap, book)
    if view:
        assert not any(view["period_portraits"].values())
