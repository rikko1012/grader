"""board-instant 2026-12-22, server part: /me does not wait for a sport it can already list (SCOUT_ME_NOWAIT), the first page of a board
as a small answer of its own (board_first.py, SCOUT_BOARD_FIRST), the page head that asks for both before any style sheet
(SCOUT_HEAD_FIRST) and the boards made once after a start (SCOUT_BOARD_WARM_BOOT). Contract: ops logs board_instant_1222/CONTRACT.md."""
import gzip
import hashlib
import json
import math
import os
import re
import socket
import threading
import time
from concurrent.futures import ThreadPoolExecutor
from email.utils import formatdate
from pathlib import Path

import pytest

import board_first as bf
import book_providers as bp
import img_cache
import img_index
import prizepicks
import server
import underdog
import whop_auth
import workspace_api
import workspace_market_edge as wme
import workspace_newsports as wn
import workspace_ready
from tests.test_speed_pages_1217 import CHROME, get
from tests.test_workspace_all_sports import env  # noqa: F401

brotli = pytest.importorskip("brotli")
API = "/api/upgrade/"
BOARD_PAYLOAD, UD_BOARD, PP_BOARD = server.board_payload, underdog.board, prizepicks.board      # before any fixture replaces them


# ---------------------------------------------------------------------------------------------------------------- S1: /me does not wait

@pytest.fixture
def stuck(monkeypatch):
    """Every new-sport read hangs. Three sports have a copy older than SNAP_TTL that may still be shown."""
    gate, calls = threading.Event(), []

    def snapshot(srv, sport):
        calls.append(sport)
        assert gate.wait(20)
        return wn._SNAP.get(sport)
    now = time.time()
    keep = {s: {"at": now - wn.SNAP_TTL - 20, "built_at": now - 60, "rows": 5, "open_until": now + 600} for s in ("nhl", "cfb", "cbb")}
    monkeypatch.setattr(wn, "_SNAP", keep)
    monkeypatch.setattr(wn, "_INVENTORY", {})
    monkeypatch.setattr(wn, "enabled", lambda env=None: ("nhl", "cfb", "cbb"))
    monkeypatch.setattr(wn, "snapshot", snapshot)
    monkeypatch.delenv("SCOUT_ME_NOWAIT", raising=False)
    yield keep, calls, gate
    gate.set()
    t0 = time.time()
    while not all(f.done() for f in wn._INVENTORY.values()) and time.time() - t0 < 5:
        time.sleep(.01)


def test_me_lists_a_kept_sport_at_once_and_reads_it_again_behind(stuck):
    keep, calls, gate = stuck
    for _ in range(50):
        t0 = time.perf_counter()
        assert wn.inventory(None, ["nhl", "cfb", "cbb"]) == ({"nhl", "cfb", "cbb"}, False)      # False: no phone asks /me again
        assert time.perf_counter() - t0 < .05
    t0 = time.time()
    # Discovery keeps one of three build slots for actual member requests.
    # With the first two reads blocked the third must be queued exactly once.
    while len(calls) < 2 and time.time() - t0 < 5:
        time.sleep(.01)
    assert set(wn._INVENTORY) == {"nhl", "cfb", "cbb"}
    assert len(set(wn._INVENTORY.values())) == 3
    assert len(set(calls)) == len(calls) == 2
    assert sum(f.running() for f in wn._INVENTORY.values()) == 2
    gate.set()
    assert all(type(f.result(timeout=5)) is bool for f in wn._INVENTORY.values())
    assert sorted(calls) == ["cbb", "cfb", "nhl"]


@pytest.mark.parametrize("why", ["empty", "expired", "old", "built long ago", "switched off", "never read"])
def test_a_copy_that_may_not_be_shown_is_waited_for_and_not_listed(stuck, monkeypatch, why):
    keep, calls, gate = stuck
    now = time.time()
    if why == "never read":
        keep.pop("nhl")
    elif why == "switched off":
        monkeypatch.setattr(wn, "enabled", lambda env=None: ("cfb", "cbb"))
    else:
        keep["nhl"].update({"empty": {"rows": 0}, "expired": {"open_until": now - 1}, "old": {"at": now - wn.SHOW_MAX_AGE_S - 1},
                            "built long ago": {"built_at": now - wn.SNAPSHOT_MAX_AGE_S - 1}}[why])
    listed, retry = wn.inventory(None, ["nhl", "cfb", "cbb"], .1)
    assert listed == {"cfb", "cbb"} and retry is (why != "switched off")


def test_me_waits_as_before_with_the_switch_off(stuck, monkeypatch):
    monkeypatch.setenv("SCOUT_ME_NOWAIT", "0")
    t0 = time.perf_counter()
    assert wn.inventory(None, ["nhl", "cfb", "cbb"], .2) == ({"nhl", "cfb", "cbb"}, True)
    assert time.perf_counter() - t0 >= .2


# ---------------------------------------------------------------------------------------------------------------- S2 / S3: the pack

def stamp(t):
    return time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime(t))


def line(n, now, sport="nba", *, player=None, game="g1", start=7200, stat="points", period="game", book="underdog", ln=10.5, p=0.6, side="over", **kw):
    """One board record with what the hub's order and its record check read."""
    rec = {"sport": sport, "event": {"id": game, "label": "A @ B", "start_utc": stamp(now + start), "lock_utc": stamp(now + start), "status": "scheduled", "competition": None},
           "player": {"id": str(n), "key": player or f"p{n}", "name": f"Player {player or n}", "team": "A"},
           "market": {"stat": stat, "stat_label": stat.title(), "period": period, "line_type": "standard"},
           "offer": {"platform": book, "platform_label": book.title(), "offer_id": f"{book[0]}{n}", "line": ln, "seen_at": stamp(now - 5), "moved_from": None,
                     "over": {"offered": True, "payout": 1.0}, "under": {"offered": True, "payout": 1.0}},
           "state": {"kind": "ok", "reason": None}, "scout": {"side": side, "p_side": p, "p_over": p, "p_under": None if p is None else 1 - p, "grade": "A", "units": 1, "hold": None}, "history": {}}
    for k, v in kw.items():
        node, _, field = k.partition("__")
        if field:
            rec[node][field] = v
        else:
            rec[node] = v
    return rec


def board_of(recs, sport="nba", tail=b"", **top):
    doc = {"sport": sport, "version": "t", "board_at": "x", "feeds": {"underdog": {"state": "ok"}, "prizepicks": {"state": "ok"}}, "platforms": {}, "records": recs, **top}
    return json.dumps(doc, separators=(",", ":")).encode()[:-1] + tail + b"}"


@pytest.fixture(autouse=True)
def production_listener(monkeypatch):
    # These tests open 25 sockets at once. Match server.main's listen queue
    # before the shared env fixture binds its localhost HTTP server.
    monkeypatch.setattr(server.ThreadingHTTPServer, "request_queue_size", 2048)


@pytest.fixture
def flags(monkeypatch):
    monkeypatch.setenv("SCOUT_BOARD_H2H", "1")
    monkeypatch.setenv("SCOUT_PARITY_EDGE", "1")
    bf.reset()
    yield
    settle()
    bf.reset()


def settle(limit=20):
    t0 = time.time()
    while (bf._WORKER[0] or bf._FETCHING or bf._PENDING) and time.time() - t0 < limit:
        time.sleep(.005)
    assert not (bf._WORKER[0] or bf._FETCHING or bf._PENDING)


def cut(recs, sport="nba", now=None, **kw):
    now = now or time.time()
    body = board_of(recs, sport, **kw)
    doc, block, rows, until, end = bf.make(server, sport, body, {}, now=now)
    return body, json.loads(doc + json.dumps(block).encode() + b"}"), until


def keys(doc):
    return [(r["offer"]["platform"], r["offer"]["offer_id"]) for r in doc["records"]]


def test_records_are_byte_slices_and_no_price_only_row_travels(flags):
    now = time.time()
    recs = [line(i, now, p=.5 + i / 1000, player=f"p{i}") for i in range(90)]
    recs[3]["player"]["name"] = 'Jokić "x" ]},{'
    tail = b',"exchange_rows":[{"sport":"nba"}],"novig_rows":[{"a":1}],"comparison_rows":[{"b":2}]'
    body = board_of(recs, tail=tail)
    doc, block, rows, until, end = bf.make(server, "nba", body, {}, now=now)
    assert len(rows) == block["players"] == 48 and block["all"] is False and body[end:].startswith(b'"exchange_rows"')
    for r in rows:
        assert json.dumps(r, separators=(",", ":")).encode() in body
    raw = doc + b"0}"
    assert not any(t.encode() in raw for t in bf.TAIL) and json.loads(raw)["feeds"]["underdog"] == {"state": "ok"}
    assert {k[1] for k in keys(json.loads(raw))} == {f"u{i}" for i in range(42, 90)}               # the 48 best edges
    spaced = json.dumps(json.loads(body), indent=1).encode()                                       # any legal JSON spacing
    assert bf.make(server, "nba", spaced, {}, now=now)[2] == rows


def test_ties_are_never_cut_and_a_start_tie_is_cut_between_games(flags):
    now = time.time()
    recs = [line(i, now, p=.7 if i < 40 else .6) for i in range(70)]                                # players 41-70 share one edge
    assert cut(recs, now=now)[1]["first"]["players"] == 70
    recs = [line(i, now, p=.6) for i in range(130)]
    with pytest.raises(bf.NoPack):                                                                 # 130 on one edge: the page takes the old path
        cut(recs, now=now)
    recs = [line(i, now, sport="nhl", side=None, p=None, game=f"g{i // 10:02d}") for i in range(200)]
    first = cut(recs, "nhl", now=now)[1]["first"]
    assert first["sort"] == "start" and first["players"] == 50 and first["tie_games"] == [f"nhl|g{i:02d}" for i in range(20)]


def test_the_counts_are_the_boards_and_unknown_ones_are_left_out(flags):
    now = time.time()
    recs = [line(i, now, p=.5 + i / 1000) for i in range(60)] + [line(100 + i, now, player="p59", stat="rebounds", p=.51) for i in range(3)]
    recs[5]["offer"]["moved_from"] = 9.5
    recs[6]["scout"]["grade"] = "B"
    recs[7]["scout"]["hold"] = {"label": "Over only"}
    started = line(200, now, start=-5)
    stale = line(201, now, book="prizepicks")
    first = cut(recs + [started, stale], now=now, feeds={"underdog": {"state": "ok"}, "prizepicks": {"state": "stale"}})[1]["first"]
    assert first["counts"] == {"players": 60, "lines": 63, "books": {"underdog": 63}, "moved": 1, "grade_a": 61, "starts": [[stamp(now + 7200), 63]]}
    assert first["more"]["nba|g1|p59"] == 3 and first["more"]["nba|g1|p58"] == 0
    assert not {"re", "tie_games", "pics", "mx", "hits"} & set(first)
    first = cut([line(1, now, sport="cbb", side=None, p=None, scout__grade=None)], "cbb", now=now)[1]["first"]
    assert "grade_a" not in first["counts"] and "held" not in first["counts"] and first["all"] is True


def test_the_next_start_of_any_open_line_ends_the_pack(flags):
    now = float(int(time.time()))
    recs = [line(i, now, p=.5 + i / 1000) for i in range(60)]
    recs[0]["event"].update(start_utc=stamp(now + 30), lock_utc=stamp(now + 30))
    assert cut(recs, now=now)[2] == now + 30
    recs[59]["offer"]["expires_at"] = stamp(now + 9)
    assert cut(recs, now=now)[2] == now + 9
    recs[58].update(inventory_only=True, inventory_until=now + 4)
    assert cut(recs, now=now)[2] == now + 4
    recs[1]["event"].update(start_utc="soon", lock_utc=None)
    with pytest.raises(ValueError):                                                                # a time nobody can read: no pack
        cut(recs, now=now)


def test_alternates_cannot_create_a_default_player_but_stay_in_the_exact_ladder(flags):
    now = int(time.time())
    normal = line(1, now, player="one", scout__grade="B")
    normal["offer"]["under"]["offered"] = False  # one-sided alone is not a variant
    sibling = line(2, now, player="one", market__line_type="alternate", p=.99, ln=6.5, offer__moved_from=7.5)
    variants = [line(10+i, now, market__line_type=kind) for i, kind in enumerate(
        ("Goblin", "gob", "Demon", "dem", "promo", "taco", "boost", "discount", "alt", "ladder rung"))]
    variants += [line(21, now, market__promo=True), line(22, now, offer__promotional=True),
                 line(23, now, scout__std={"line": 9.5}), line(24, now, price_ladder_only=True, inventory_until=now+7)]
    recs = [normal, sibling, *variants]
    body, doc, deadline = cut(recs, now=now)
    assert doc["records"] == [normal, sibling]
    assert json.dumps(sibling, separators=(",", ":")).encode() in body
    assert doc["first"]["more"] == {"nba|g1|one": 0}
    assert doc["first"]["counts"] == {"players": 1, "lines": 1, "books": {"underdog": len(recs)},
                                      "grade_a": 0, "moved": 0, "starts": [[stamp(now+7200), 1]]}
    assert deadline == now+7


def test_inventory_opens_at_the_observation_and_closes_at_the_first_deadline(flags):
    now = int(time.time())
    fractional = stamp(now).replace("Z", ".480765Z")
    rows = [line(1, now), line(2, now, inventory_only=True, inventory_until=now+30, offer__seen_at=fractional,
                              offer__expires_at=stamp(now+5)), line(3, now, inventory_only=True),
            line(4, now, price_ladder_only=True), line(5, now, event__locked=True),
            line(6, now, start=-1, event__lock_utc=stamp(now+7200)), line(7, now, event__status="postponed")]
    for offset, count in [(0, 1), (1, 2), (5, 1)]:
        _, doc, deadline = cut(rows, now=now+offset)
        assert doc["first"]["counts"]["books"] == {"underdog": count}
        assert doc["records"] == rows[:count]
        if offset < 5:
            assert deadline == (bf._ts(fractional) if offset == 0 else now+5)


@pytest.mark.parametrize("platform,seconds", [("novig", 300), ("polymarket", 900), ("polymarket_us", 900), ("kalshi", 900)])
def test_first_page_contract_uses_remaining_display_time_and_no_new_price_clock(flags, platform, seconds):
    now = int(time.time())
    main = line(1, now)
    q = line(2, now, book=platform, offer__seen_at=stamp(now - 5), offer__age_s=seconds - 6.5, offer__moved_from=2.5)
    for offset, visible in [(0, True), (1.49, True), (1.5, False)]:
        _, doc, deadline = cut([main, q], now=now + offset)
        counts = doc["first"]["counts"]
        assert counts["players"] == counts["lines"] == counts["grade_a"] == 1 + visible
        assert counts["moved"] == int(visible) and counts["books"].get(platform, 0) == int(visible)
        assert doc["records"] == ([main, q] if visible else [main])
        assert deadline == now + (1.5 if visible else 7200)


@pytest.mark.parametrize("source", ["market", "event", "offer", "state", "over", "under"])
def test_first_page_uses_earliest_contract_or_offered_side_expiry(flags, source):
    now = int(time.time())
    main = line(1, now)
    q = line(2, now, book="polymarket")
    target = q["offer"][source] if source in ("over", "under") else q[source]
    target["expires_at"] = stamp(now + 3)
    assert cut([main, q], now=now)[2] == now + 3
    assert cut([main, q], now=now + 3)[1]["records"] == [main]
    if source in ("over", "under"):
        target["offered"] = False
        assert cut([main, q], now=now + 3)[1]["records"] == [main, q]


def test_untimed_or_invalid_contract_never_counts_and_does_not_hide_good_prices(flags):
    now = int(time.time())
    live = line(1, now)
    rows = [live] + [line(i, now, book="polymarket", **kw) for i, kw in enumerate([
        {"offer__seen_at": None}, {"offer__seen_at": "bad"}, {"offer__seen_at": stamp(now - 900)},
        {"offer__age_s": -1}, {"offer__age_s": "1"}, {"offer__age_s": True}, {"offer__age_s": None},
        {"market__expires_at": "bad"}, {"offer__seen_at": stamp(now + 2)}], 2)]
    _, doc, deadline = cut(rows, now=now)
    assert doc["records"] == [live] and deadline == now + 2
    assert cut(rows, now=now + 2)[1]["records"] == [live, rows[-1]]


@pytest.fixture
def kept(flags, monkeypatch):
    """The store alone, on a small NBA board; `st` is what the board and its sources are at this moment."""
    now = time.time()
    st = {"snap": {"body": b"x", "gen": 1, "at": now}, "sources": (("a",), {"s"}), "makes": 0}
    monkeypatch.setattr(bf, "_board_now", lambda sport: st["snap"])
    monkeypatch.setattr(workspace_ready, "_sources", lambda sport, now: st["sources"])
    real = bf.make

    def counted(*a, **k):
        st["makes"] += 1
        return real(*a, **k)
    monkeypatch.setattr(bf, "make", counted)
    st["body"] = board_of([line(i, now, p=.5 + i / 1000) for i in range(60)])
    st["note"] = lambda body=None, until=None: bf.note(server, "nba", body or st["body"], st["snap"], st["sources"], until)
    return st


def test_a_hundred_readers_of_a_new_board_are_one_make(kept):
    with ThreadPoolExecutor(max_workers=100) as pool:
        list(pool.map(lambda _: kept["note"](), range(100)))
        settle()
        got = list(pool.map(lambda _: bf.get(server, "nba"), range(100)))
    assert kept["makes"] == 1 and got[0] is not None and all(e is got[0] for e in got)
    doc = json.loads(got[0]["raw"])
    assert brotli.decompress(got[0]["br"]) == got[0]["raw"] == gzip.decompress(bf.gzipped(got[0]))
    assert doc["first"]["until"] <= kept["snap"]["at"] + 80 and doc["first"]["players"] == 48


def test_a_changed_price_row_does_not_scan_the_board_again(kept):
    kept["note"]()
    settle()
    first = bf.get(server, "nba")
    kept["note"](kept["body"][:-1] + b',"comparison_rows":[{"b":2}]}', time.time() + 20)
    settle()
    again = bf.get(server, "nba")
    assert kept["makes"] == 2                       # the first body had no tail, so its end moved: read again once
    kept["note"](kept["body"][:-1] + b',"comparison_rows":[{"b":3}]}', time.time() + 10)
    settle()
    third = bf.get(server, "nba")
    assert kept["makes"] == 2 and third is not again and json.loads(third["raw"])["records"] == json.loads(first["raw"])["records"]
    assert third["until"] <= time.time() + 10


@pytest.mark.parametrize("why", ["hold", "source gone", "board withdrawn", "older board", "deadline"])
def test_a_retired_pack_is_not_served_again(kept, why):
    kept["note"](until=time.time() + (.3 if why == "deadline" else 60))
    settle()
    assert bf.get(server, "nba")
    if why == "hold":
        kept["sources"] = (("b",), {"s"})
    elif why == "source gone":
        kept["sources"] = (("a",), set())
    elif why == "board withdrawn":
        kept["snap"] = None
    elif why == "older board":
        kept["snap"] = dict(kept["snap"], at=kept["snap"]["at"] - 30)
    else:
        time.sleep(.35)
    assert bf.get(server, "nba") is None and bf.get_all(server, ("nba",)) == (None, ["nba"]) and not bf._KEPT


def test_a_hold_set_while_the_body_was_made_leaves_no_pack(kept):
    before = kept["sources"]
    kept["sources"] = (("held",), {"s"})
    bf.note(server, "nba", kept["body"], kept["snap"], before)
    settle()
    assert bf.get(server, "nba") is None


def test_the_all_answer_holds_every_pack_in_hand(kept):
    kept["note"]()
    settle()
    a, missing = bf.get_all(server, ("nba", "nfl"))
    doc = json.loads(a["raw"])
    assert missing == ["nfl"] and doc["sport"] == "all" and list(doc["packs"]) == ["nba"]
    assert doc["packs"]["nba"] == json.loads(bf.get(server, "nba")["raw"]) and doc["first"]["until"] == doc["packs"]["nba"]["first"]["until"]
    assert bf.get_all(server, ("nba", "nfl"))[0] is a


@pytest.fixture
def site(env, monkeypatch):  # noqa: F811
    monkeypatch.setenv("SCOUT_UPGRADE", "1")
    monkeypatch.setenv("SPORTS_UI", "1")
    monkeypatch.setenv("SCOUT_UI_V3", "1")
    monkeypatch.setenv("SCOUT_BOARD_H2H", "1")
    monkeypatch.setenv("SCOUT_PARITY_EDGE", "1")
    monkeypatch.setattr(whop_auth, "cookie_valid", lambda v: bool(v and v.startswith("good-")))
    for k in ("SCOUT_FAST_PAGES", "SCOUT_HEAD_FIRST", "SCOUT_BOARD_FIRST", "SCOUT_FACES_FIRST", "SCOUT_SPORTS_IDLE"):
        monkeypatch.delenv(k, raising=False)
    monkeypatch.setattr("league_ready._feeds_due", lambda srv: False)      # the two CS2 feeds are the fixture's own: never due for a read
    bf.reset()
    yield env
    settle()
    bf.reset()


def pack(site, sport, **kw):
    """The answer once the background make is done: the first ask has nothing in hand and never waits."""
    t0 = time.time()
    while time.time() - t0 < 30:
        st, h, raw = get(site.port, API + "board-first?sport=" + sport, **kw)
        doc = json.loads(raw)
        if st != 200 or doc["first"]:
            return st, h, doc
        settle()
        time.sleep(.05)
        bf._FAILED.clear()
    raise AssertionError((sport, bf.STATS))


@pytest.mark.parametrize("sport", ["cs2", "lol", "nba", "nfl"])
def test_the_route_answers_from_the_members_own_board(site, sport):
    st, h, raw = get(site.port, API + "board-first?sport=" + sport)
    assert st == 200 and json.loads(raw) == {"sport": sport, "first": None} and h["cache-control"] == "private, no-store"
    st, h, doc = pack(site, sport)
    full = get(site.port, API + "board?sport=" + sport)[2]
    assert st == 200 and h["cache-control"] == "private, no-store" and "etag" not in h and "date" in h and doc["sport"] == sport
    for r in doc["records"]:
        assert json.dumps(r, separators=(",", ":")).encode() in full or r in json.loads(full)["records"]
    assert doc["records"] and set(doc) <= set(bf.COPY) | {"records", "first"}
    st, h1, a = get(site.port, API + "board-first?sport=" + sport, CHROME, user="m1")
    st, h2, b = get(site.port, API + "board-first?sport=" + sport, CHROME, user="m2")
    assert a == b and h1["content-encoding"] == "br" and json.loads(brotli.decompress(a)) == json.loads(get(site.port, API + "board-first?sport=" + sport, "gzip")[2] and gzip.decompress(get(site.port, API + "board-first?sport=" + sport, "gzip")[2]))
    assert b"good-m1" not in brotli.decompress(a) and workspace_api.member_key("m1").encode() not in brotli.decompress(a)


def test_a_signed_out_unpaid_or_unlisted_ask_is_answered_as_the_board_is(site, monkeypatch):
    for path in ("sport=nba", "sport=zzz", "sport=soccer"):
        a, b = get(site.port, API + "board-first?" + path, user="x"), get(site.port, API + "board?" + path, user="x")
        assert a[0] == b[0] and (a[0] == 200 or a[2] == b[2]), path
    paths, reached, real = ("sport=nba", "sport=all"), [], workspace_api.handle
    monkeypatch.setattr(workspace_api, "handle", lambda *a, **k: reached.append(1) or real(*a, **k))
    assert all(get(site.port, API + "board-first?" + p)[0] == 200 for p in paths) and len(reached) == 2        # the same asks, signed in
    for session in (None, {"user": "m1", "name": "T", "ok": False}):                                         # signed out / no membership
        monkeypatch.setattr(whop_auth, "session", lambda v, session=session: session)
        reached.clear()
        b = get(site.port, API + "board?sport=nba")
        for path in paths:
            a = get(site.port, API + "board-first?" + path)
            assert (a[0], a[2]) == (b[0], b[2]) == (404, b'{"error": "not found"}'), (path, session)
        assert not reached                                                                                 # stopped at the members' gate
    monkeypatch.setattr(whop_auth, "cookie_valid", lambda v: False)
    page = get(site.port, "/")[2]
    assert b"board-first" not in page and b"scoutFlags" not in page and b'"records"' not in page


def test_a_pack_is_compressed_once_for_all_its_readers(site, monkeypatch):
    """One compression more per board than before, made with the pack; never one per member."""
    made, real = [], server.compress_br
    monkeypatch.setattr(server, "compress_br", lambda body, ctype: made.append(len(body)) or real(body, ctype))
    for s in ("cs2", "nba", "nfl"):
        pack(site, s)
    settle()
    packs = [n for n in made if n in {len(bf._KEPT[s]["raw"]) for s in ("cs2", "nba", "nfl")}]
    assert len(packs) == bf.STATS["made"] == 3
    made.clear()
    with ThreadPoolExecutor(max_workers=25) as pool:
        got = list(pool.map(lambda i: get(site.port, API + "board-first?sport=nba", CHROME, user=f"m{i}"), range(100)))
    assert len({raw for _, _, raw in got}) == 1 and got[0][1]["content-encoding"] == "br" and not made


def test_switch_off_or_no_sport_is_the_unknown_route(site, monkeypatch):
    unknown = get(site.port, API + "no-such-thing")
    assert get(site.port, API + "board-first")[::2] == unknown[::2]
    monkeypatch.setenv("SCOUT_BOARD_FIRST", "0")
    get(site.port, API + "board?sport=nba")
    assert get(site.port, API + "board-first?sport=nba")[::2] == unknown[::2] and unknown[0] == 404
    assert not bf._KEPT and not bf._SEEN and bf._WORKER[0] is None


def test_a_hundred_asks_without_a_pack_are_quick_and_one_make(site, monkeypatch):
    gate, calls = threading.Event(), []
    real = workspace_api._first_board

    def slow(srv, sport):
        calls.append(sport)
        assert gate.wait(30)
        return real(srv, sport)
    monkeypatch.setattr(workspace_api, "_first_board", slow)
    with ThreadPoolExecutor(max_workers=25) as pool:
        got = list(pool.map(lambda i: get(site.port, API + "board-first?sport=nba", user=f"m{i}"), range(100)))
    assert calls == ["nba"] and all(st == 200 and json.loads(raw)["first"] is None for st, _, raw in got)
    before = bf.STATS["made"]
    gate.set()
    settle()
    assert bf.STATS["made"] == before + 1 and bf.get(server, "nba")


def test_every_sport_a_member_sees_comes_in_one_answer(site):
    for s in ("cs2", "lol", "nba", "nfl"):
        pack(site, s)
    st, h, raw = get(site.port, API + "board-first?sport=all")
    doc = json.loads(raw)
    assert st == 200 and h["cache-control"] == "private, no-store" and set(doc["packs"]) == {"cs2", "lol", "nba", "nfl"}
    assert doc["first"]["until"] == min(p["first"]["until"] for p in doc["packs"].values())


def test_the_me_answer_does_not_wait_for_a_stuck_refresh(site, stuck, monkeypatch):
    """Rule 10 over HTTP: every new-sport refresh hangs, each has a copy that may be shown."""
    for k in ("NHL", "CFB", "CBB"):
        monkeypatch.setenv("SCOUT_NEWSPORT_MEMBER_" + k, "1")
    get(site.port, API + "me")                                                                  # imports and stores of the first request
    took = []
    for _ in range(5):
        t0 = time.perf_counter()
        st, _, raw = get(site.port, API + "me")
        took.append(time.perf_counter() - t0)
        features = json.loads(raw)["features"]
        assert st == 200 and set(features["new_sports"]) == {"nhl", "cfb", "cbb"} and "discovery_pending" not in features
    assert min(took) < .05, took                                                                # the wait of before was 1.5 s on every one

# ---------------------------------------------------------------------------------------------------------------- S4: the head

OLD_HEAD = "957b59590a2193388c02df88"         # board-first off, with the v3-only picture list and failed-body cleanup
plain = lambda page: re.sub(rb"(/upgrade/[a-z-]+\.(?:js|css))\?v=[0-9a-f]+", rb"\1", page)                    # without the file versions


@pytest.mark.parametrize("path", ["/", "/lol"])
def test_the_head_asks_before_any_style_sheet(site, monkeypatch, path):
    page = get(site.port, path)[2]
    assert re.search(rb'<link rel="modulepreload" href="/upgrade/hub\.js\?v=[0-9a-f]+">', page) and re.search(rb"link\.href=\(\{[^()]+\?v=[0-9a-f]+[^()]+\}\)\[href\]\|\|href;", page)   # still named by their bytes (SCOUT_ASSET_VERSIONS)
    monkeypatch.setenv("SCOUT_ASSET_VERSIONS", "0")
    page = get(site.port, path)[2]
    marks = [page.index(x) for x in (b'<meta charset', b'<meta name="viewport"', b"html.scout-boot body{", b"root.classList.add('scout-boot')", b"window.scoutFlags={first:1,faces:1,idle:1};",
                                     b"ask('board-first?sport='", b'rel="preconnect"', b"fonts.googleapis.com/css2", b'href="/scout-ui.css', b"window.scoutStylesReady=", b"</head>")]
    assert marks == sorted(marks)
    for m in (b'<link rel="modulepreload" href="/upgrade/hub.js">', b"link.rel='stylesheet';link.href=href;", b"window.scoutEarly=function", b"window.scoutStylesReady="):
        assert page.count(m) == 1, m                                                              # file versioning looks for these bytes
    sheets = lambda b: re.findall(rb"<link[^>]+stylesheet[^>]*>|<style|\['/upgrade/upgrade.css'", b.replace(b"<style>\nhtml.scout-boot", b""))
    monkeypatch.setenv("SCOUT_HEAD_FIRST", "0")
    old = get(site.port, path)[2]
    assert sheets(old) == sheets(page) and server.FAST_HEAD in old and old.index(server.FAST_HEAD) > old.index(b'href="/scout-ui.css')


def test_switches_off_give_the_page_of_before(site, monkeypatch):
    monkeypatch.setenv("SCOUT_HEAD_FIRST", "0")
    monkeypatch.setenv("SCOUT_BOARD_FIRST", "0")
    page = plain(get(site.port, "/")[2])
    old = server.fast_head((0, 1, 1)).replace(b"window.scoutFlags={first:0,faces:1,idle:1};\n", b"")
    assert hashlib.blake2b(old, digest_size=12).hexdigest() == OLD_HEAD and server.fast_head((0, 1, 1)) in page and b"board-first" not in page
    monkeypatch.setenv("SCOUT_FACES_FIRST", "0")
    monkeypatch.setenv("SCOUT_SPORTS_IDLE", "off")
    assert plain(get(site.port, "/")[2]) == page.replace(b"{first:0,faces:1,idle:1}", b"{first:0,faces:0,idle:0}")   # the memo follows a switch at once


def test_the_picture_list_is_still_asked_for_beside_the_board():
    """the first page brings its own pictures; the list behind every other page leaves with the board, as before"""
    ask = b"window.scoutEarlyImg[s]=fetch('/img/index/'+s+'.json'"
    for flags in ((1, 1, 1), (0, 1, 1), (1, 0, 0)):
        head = server.fast_head(flags)
        assert head.count(ask) == 1 and head.index(b"ask(s==='cs2'?'board':'board?sport='+s,1);") < head.index(ask) < head.index(b"window.scoutEarly=function")
        assert head.count(b"{") == head.count(b"}") and head.count(b"(") == head.count(b")")


# ---------------------------------------------------------------------------------------------------------------- S5: rows of other kept answers

def test_market_edge_is_read_only_from_the_kept_copy(kept, monkeypatch):
    built = []
    monkeypatch.setattr(wme, "enabled", lambda: True)
    monkeypatch.setattr(wme, "build", lambda *a, **k: built.append(1))
    monkeypatch.setattr(bp, "_dabble_key", lambda sports: ())
    monkeypatch.setattr(bp, "_DABBLE_LAST", {})
    assert wme.peek(server, "nba") is None
    doc = {"sport": "nba", "as_of": "t", "rows": {"underdog|u59": {"fav": 1}, "underdog|u0": {"fav": 2}},
           "props": {"g1|p59|points|game": {"over": 1}, "g1|p0|points|game": {"over": 2}}}
    bp._DABBLE_LAST["ws_market_edge", "nba"] = ((), 200, json.dumps(doc).encode(), time.time())
    kept["note"]()
    settle()
    first = json.loads(bf.get(server, "nba")["raw"])["first"]
    assert first["mx"] == {**doc, "rows": {"underdog|u59": {"fav": 1}}, "props": {"g1|p59|points|game": {"over": 1}}} and not built
    bp._DABBLE_LAST["ws_market_edge", "nba"] = ((), 200, json.dumps(doc).encode(), time.time() - wme.TTL - wme.STALE_S)
    assert wme.peek(server, "nba") is None                                                    # past the time it would be served
    bp._DABBLE_LAST["ws_market_edge", "nba"] = (("dabble", 1, 5, (0,)), 200, b"{}", time.time())
    assert wme.peek(server, "nba") is None                                                    # a withdrawn quote is never carried
    monkeypatch.setattr(wme, "enabled", lambda: False)
    assert wme.peek(server, "nba") is None and not built


def test_pictures_come_with_the_pack_and_never_stop_it(kept, monkeypatch):
    """img_index.first is the picture part's own function; here only what is done with its answer."""
    asked, face = [], {"p0": "/api/img/x"}
    monkeypatch.setattr(img_index, "first", lambda srv, sport, records, snap: asked.append((sport, len(records), snap == kept["snap"])) or face, raising=False)
    kept["note"]()
    settle()
    doc = json.loads(bf.get(server, "nba")["raw"])
    assert doc["first"]["pics"] == face and asked == [("nba", len(doc["records"]), True)]

    def again(why):
        bf.reset()
        kept["note"]()
        settle()
        first = json.loads(bf.get(server, "nba")["raw"])["first"]
        assert "pics" not in first and first["players"] == 48, why
    monkeypatch.setenv("SCOUT_FACES_FIRST", "0")
    again("switch off")
    assert len(asked) == 1
    monkeypatch.setenv("SCOUT_FACES_FIRST", "1")

    def broken(*a):
        raise RuntimeError("no list")
    monkeypatch.setattr(img_index, "first", broken, raising=False)
    again("failed")


def test_cs2_hit_rates_belong_to_their_exact_row(site, monkeypatch):
    kicks = []
    monkeypatch.setattr(workspace_api, "_hits_kick", lambda *a, **k: kicks.append(1))
    snap = workspace_api.snapshot(server)
    items, key, cols = workspace_api._hits_key(snap)
    (a, x), (b, y) = items[0], items[1]
    rows = {f"{k[0]}|{k[1]}": {"line": 1, "l5": {"n": 5}} for k in (a, b)}
    sigs = {f"{a[0]}|{a[1]}": workspace_api._hits_sig(x, cols), f"{b[0]}|{b[1]}": ("another line",)}
    monkeypatch.setitem(workspace_api._HITS_DOC, "published", (key, b"{}", rows, sigs))
    doc = pack(site, "cs2")[2]
    ka, kb = f"{a[0]}|{a[1]}", f"{b[0]}|{b[1]}"
    assert doc["first"]["hits"][ka] == rows[ka] and kb not in doc["first"]["hits"] and not kicks
    # a row without any history is said to have none only once the copy of these very board rows is finished
    names = {n: r["offer"]["line"] for r in doc["records"] if (n := f'{r["offer"]["platform"]}|{r["offer"]["offer_id"]}') not in (ka, kb)}
    assert names and {n: v for n, v in doc["first"]["hits"].items() if n != ka} == {n: {"line": v} for n, v in names.items()}
    for ttl, k in ((workspace_api.HITS_FILL_TTL, key), (workspace_api.HITS_TTL, "another board")):
        monkeypatch.setitem(workspace_api._HITS_DOC, "ttl", ttl)
        monkeypatch.setitem(workspace_api._HITS_DOC, "published", (k, b"{}", rows, sigs))
        assert set(bf._hits(snap, doc["records"])) == {ka}


# ---------------------------------------------------------------------------------------------------------------- S6: after a start

def test_warming_opens_no_outside_connection_and_queues_no_picture(site, monkeypatch):
    """Rule 5, on the real snapshot paths (CS2's own graded board over the two real feed readers, LoL's file, the sports service)."""
    outside, real_connect, real_dns = [], socket.socket.connect, socket.getaddrinfo

    def connect(self, address):
        if isinstance(address, tuple) and address[0] not in ("127.0.0.1", "::1", "localhost"):
            outside.append(address)
            raise OSError("blocked")
        return real_connect(self, address)

    def dns(host, *a, **k):
        if host not in ("127.0.0.1", "::1", "localhost", None, ""):
            outside.append(host)
            raise OSError("blocked")
        return real_dns(host, *a, **k)
    monkeypatch.setattr(socket.socket, "connect", connect)
    monkeypatch.setattr(socket, "getaddrinfo", dns)
    monkeypatch.setattr(img_index, "index", lambda *a, **k: pytest.fail("the picture list was built"))
    now = time.time()
    monkeypatch.setattr(server, "board_payload", BOARD_PAYLOAD)
    monkeypatch.setattr(underdog, "board", UD_BOARD)
    monkeypatch.setattr(prizepicks, "board", PP_BOARD)
    ud = [r for r in site._feed("underdog")]
    monkeypatch.setattr(underdog, "_BOARD", {**underdog._BOARD, "at": now, "tried": now, "rows": ud, "error": None})
    monkeypatch.setitem(prizepicks._S, "at", now)
    monkeypatch.setitem(prizepicks._S, "tried", now)
    monkeypatch.setattr(server, "BOARD", {r["id"]: {**r, "graded_line": r["line"]} for r in site.rows})
    queued = len(img_cache._QUEUE), len(img_cache._SRC)
    assert not {"nba", "nfl", "dota"} & set(bf.boot_order(server))                              # workspace_ready's own thread makes the first two
    monkeypatch.setenv("SCOUT_BOARD_READY_WARM", "0")
    assert bf.boot_order(server)[-2:] == ("nba", "nfl") and "dota" not in bf.boot_order(server)
    done = bf.warm_boot(server, workspace_api._first_board, sleep=lambda s: None, wait_s=20)
    settle()
    assert done == list(bf.boot_order(server)) and outside == [] and (len(img_cache._QUEUE), len(img_cache._SRC)) == queued
    assert set(bf._KEPT) == set(done) and bf.get(server, "cs2") and bf.get(server, "nba")
    assert json.loads(bf.get(server, "cs2")["raw"])["records"]
    assert "nba" not in workspace_ready._ASKED                                                 # a warmed sport is not kept warm for ever


def test_cs2_is_not_warmed_while_its_feeds_are_due(flags, monkeypatch):
    monkeypatch.setattr(underdog, "_BOARD", {**underdog._BOARD, "at": 0, "tried": 0})
    asked = []
    monkeypatch.setattr(bf, "boot_order", lambda srv: ("cs2", "lol"))
    assert bf.warm_boot(server, lambda srv, s: asked.append(s) or True, sleep=lambda s: None, wait_s=.05) == ["lol"] and asked == ["lol"]


@pytest.mark.parametrize("name", ["SCOUT_BOARD_WARM_BOOT", "SCOUT_BOARD_FIRST"])
def test_nothing_is_warmed_with_its_switch_off(flags, monkeypatch, name):
    monkeypatch.setenv(name, "0")
    assert bf.warm_boot(server, lambda *a: pytest.fail("made"), sleep=lambda s: None) == []


@pytest.mark.parametrize("ui,api,lol,want", [("", "", False, ("cs2",)), ("owner", "1", True, ("cs2", "lol")), ("1", "", True, ("cs2", "lol"))])
def test_a_sport_members_do_not_see_is_not_warmed(flags, monkeypatch, ui, api, lol, want):
    monkeypatch.setenv("SCOUT_BOARD_READY_WARM", "0")
    monkeypatch.setenv("SPORTS_UI", ui)
    monkeypatch.setenv("SPORTS_API", api)
    monkeypatch.setattr(server, "lol_public", lambda: lol)
    assert bf.boot_order(server) == want
    monkeypatch.setenv("SPORTS_UI", "1")
    monkeypatch.setenv("SPORTS_API", "1")
    assert bf.boot_order(server)[-2:] == ("nba", "nfl") and ("lol" in bf.boot_order(server)) is lol


def test_the_pass_and_a_member_share_one_read_of_the_board(site, monkeypatch):
    import workspace_sports as ws
    gate, calls, real = threading.Event(), [], ws._build

    def slow(*a, **k):
        calls.append(1)
        assert gate.wait(30)
        return real(*a, **k)
    monkeypatch.setattr(ws, "_build", slow)
    monkeypatch.setattr(bf, "boot_order", lambda srv: ("nba",))
    with ThreadPoolExecutor(max_workers=2) as pool:
        warm = pool.submit(bf.warm_boot, server, workspace_api._first_board, lambda s: None, 20)
        t0 = time.time()
        while not calls and time.time() - t0 < 20:
            time.sleep(.01)
        member = pool.submit(get, site.port, API + "board?sport=nba")
        time.sleep(.5)
        gate.set()
        assert member.result(30)[0] == 200 and warm.result(30) == ["nba"]
    assert len(calls) == 1


def test_a_failing_board_never_stops_the_pass(flags, monkeypatch):
    monkeypatch.setattr(bf, "boot_order", lambda srv: ("lol", "nba"))

    def board(srv, s):
        if s == "lol":
            raise RuntimeError("down")
        return True
    assert bf.warm_boot(server, board, sleep=lambda s: None, wait_s=.05) == ["nba"] and bf.BOOT["left"] == ["lol"]


# ---------------------------------------------------------------------------------------------------------------- what this must not touch

def test_no_model_file_board_sheet_or_landing_page_is_part_of_this():
    text = (Path(server.__file__).parent / "picklog.py").read_text("utf-8")
    hashed = re.search(r'for f in \(("grader\.py".*?)\):', text, re.S).group(1)
    for f in ("board_first.py", "server.py", "workspace_api.py", "workspace_ready.py", "workspace_newsports.py", "workspace_market_edge.py"):
        assert f'"{f}"' not in hashed


# ---------------------------------------------------------------------------------------------------------------- rule 2: the browser's own order

SAVED = Path(os.environ.get("BOARD_FIRST_SAVED") or "C:/Users/tikic/cs2_scout_ops/logs/board_instant_1222/plan_server/live")    # real boards of 2026-12-23 00:36Z, not in git
SHOWN = """()=>{const t=s=>document.querySelector(s)?.textContent||'';
 return {rows:[...document.querySelectorAll('#hub-rows tr[data-record]')].map(r=>r.dataset.record),count:t('#hub-count'),
  quick:Object.fromEntries([...document.querySelectorAll('#hub-quick9 [data-id]')].map(b=>[b.dataset.id,b.querySelector('small')?.textContent])),
  plays:Object.fromEntries([...document.querySelectorAll('#hub-platform [data-hub=book]')].map(b=>[b.dataset.id,b.querySelector('.h-plays')?.textContent])),
  leagues:document.querySelector('#hub-league')?document.querySelector('#hub-league').options.length-1:null}}"""


@pytest.fixture(scope="module")
def chromium():
    sync_api = pytest.importorskip("playwright.sync_api")
    with sync_api.sync_playwright() as pw:
        try:
            b = pw.chromium.launch()
        except sync_api.Error as e:
            pytest.skip(f"chromium missing: {e}")
        yield b
        b.close()


def shown(browser, site, me, sport, body, now, locale="en-US"):
    """What the page itself draws of this board document (its own rows(), page 1), with the clock at `now`."""
    c = browser.new_context(viewport={"width": 1440, "height": 900}, locale=locale)
    c.add_cookies([{"name": whop_auth.COOKIE, "value": "good-m1", "url": f"http://127.0.0.1:{site.port}"}])
    c.route("https://**/*", lambda r: r.abort())
    api = f"http://127.0.0.1:{site.port}{API}"

    def serve(route):
        path = route.request.url[len(api):]
        if path == "me":
            return route.fulfill(json=me)
        if path.split("&")[0] in ("board", "board?sport=" + sport) and (path != "board" or sport == "cs2"):
            return route.fulfill(body=body, content_type="application/json")
        if path.startswith("board-first"):
            return route.fulfill(json={"sport": sport, "first": None})
        if path.startswith(("board", "state")):
            return route.fallback()
        return route.fulfill(status=404, json={"error": "not found"})
    c.route(api + "**", serve)
    p = c.new_page()
    try:
        p.clock.set_fixed_time(now)
        # Both sides of this comparison use one exact instant. Otherwise
        # rendering one path can cross a subsecond quote boundary before
        # we even read its rows. The next offset tests the other side.
        p.add_init_script("""
            const firstPageOrigin = Date.now();
            Object.defineProperty(performance, 'now', {
                configurable: true, value: () => Date.now() - firstPageOrigin
            });
        """)
        p.goto(f"http://127.0.0.1:{site.port}/#/board?sport={sport}")
        p.wait_for_selector("#hub-rows tr[data-record]", state="attached", timeout=60000)
        p.wait_for_function("!document.querySelector('#hub-count').textContent.includes('Loading')")
        last = None
        for _ in range(40):
            p.wait_for_timeout(200)
            got = p.evaluate(SHOWN)
            if got == last:
                return got
            last = got
        return last
    finally:
        c.close()


def same_first_page(browser, site, monkeypatch, me, sport, body, now, **kw):
    monkeypatch.setattr(server.Handler, "date_time_string", lambda self, t=None: formatdate(now, usegmt=True))
    doc, block, rows, until, end = bf.make(server, sport, body, {}, now=now)
    full = shown(browser, site, me, sport, body, now, **kw)
    small = shown(browser, site, me, sport, doc + json.dumps(block).encode() + b"}", now, **kw)
    assert small["rows"] == full["rows"], (sport, len(full["rows"]), [k for k in full["rows"] if k not in small["rows"]][:5])
    counts = block["counts"]
    assert len(full["rows"]) == min(40, counts["players"])
    nums = [int(x.replace(",", "")) for x in re.findall(r"[\d,]+", full["count"])]
    assert nums == [counts["players"], counts["lines"]], (sport, full["count"])
    for b, n in full["plays"].items():
        if b in ("prizepicks", "underdog") and n is not None:
            assert int(n) == counts["books"].get(b, 0), (sport, b)
    quick = {k: int(v.replace(",", "")) for k, v in full["quick"].items() if v}
    assert quick.get("grade") == counts.get("grade_a") and quick.get("movedOnly", counts["moved"]) == counts["moved"], (sport, quick)
    if "soonOnly" in quick:
        assert quick["soonOnly"] == sum(n for at, n in counts["starts"] if 0 < bf._ts(at) - now <= 3600), sport
    if "leagues" in counts:
        assert full["leagues"] == counts["leagues"]
    return full, block


def test_the_place_in_the_match_is_the_pages_own_number(chromium, flags, monkeypatch):
    """The phone card's "In match #5 of 12" counts the whole board: the server's rule against web/v3/research.js's own functions."""
    import random
    js = (Path(server.__file__).parent / "web/v3/research.js").read_text("utf-8")
    trend = js[js.index(" function trend(r,hits){"):js.index(" function create(env){")]
    index = js[js.index("   function matchRankIndex("):js.index("   /* cards-1223: what the phone board's card prints")]
    now, rnd = time.time(), random.Random(5)
    p = chromium.new_page()
    try:
        for sport in ("nba", "nhl", "lol", "cs2"):
            hits, recs = {}, []
            for i in range(260):
                avg = rnd.choice([None, 0, -1, 7, 7, round(rnd.uniform(0, 30), 1)])
                history = rnd.choice([{}, {"avg": avg, "l10": {"n": rnd.choice([0, 10])}}, {"trend": [avg, 3, 7, 10, 2]}, {"trend": [avg, 3]}])
                r = line(i, now, sport, player=f"p{rnd.randrange(60)}", game=f"g{i % 3}", ln=rnd.choice([7, 10.5, 0.5]), history=history,
                         stat=rnd.choice(["points", "assists"]), period=rnd.choice(["game", "h1"]), book=rnd.choice(["underdog", "prizepicks"]),
                         scout__projection=rnd.choice([None, -2, 7, 12.25]), player__team=rnd.choice(["A", " a ", "B", "", None]))
                if i % 9 == 0:
                    r["event"]["start_utc"] = r["event"]["lock_utc"] = stamp(now - 60)                  # started: not on the board
                recs.append(r)
                if sport == "cs2" and i % 2:
                    hits[f'{r["offer"]["platform"]}|{r["offer"]["offer_id"]}'] = {"line": rnd.choice([r["offer"]["line"], 99]), "trend": [avg, 3, 7, 10, 2]}
            monkeypatch.setitem(workspace_api._HITS_DOC, "published", (0, 0, hits, {}))
            doc = cut(recs, sport, now=now)[1]
            want = p.evaluate("""([recs,shown,hits,now])=>{const finite=Number.isFinite,playerKey=r=>r.sport+'|'+r.player.key;
              %s
              %s
              const of=matchRankIndex(recs.filter(r=>Date.parse(r.event.start_utc)>now),q=>trend(q,hits).avg10??null);
              return shown.map(r=>{const m=of(r);return m?[m.rank,m.total,m.share,['L10 avg','projection','line'].indexOf(m.basis)]:0;});}""" % (trend, index.replace("avgOf=r=>meta(r).avg", "avgOf")),
                              [recs, doc["records"], hits, now * 1000])
            assert doc["first"]["place"] == want and sum(1 for x in want if x) > 20, sport
            assert {x[3] for x in want if x} >= {0, 1}
    finally:
        p.close()


@pytest.mark.parametrize("sport", ["nba", "nfl", "nhl", "cfb", "cbb", "soccer", "cs2", "dota", "valorant"])
def test_the_saved_real_boards_give_the_pages_own_first_page(chromium, site, monkeypatch, sport):
    if not (SAVED / f"board_{sport}.json").is_file():
        pytest.skip("saved boards are not on this machine")
    body, me = (SAVED / f"board_{sport}.json").read_bytes(), json.loads((SAVED / "me.json").read_text("utf-8"))
    # The HTTP Date used by serverNow() has whole-second precision. Freeze both
    # clocks at the first whole second after the newest observation, otherwise a
    # subsecond inventory quote stays in the future for the entire replay.
    now = math.ceil(max(bf._ts(r["offer"]["seen_at"]) for r in json.loads(body)["records"]))
    same_first_page(chromium, site, monkeypatch, me, sport, body, now)


def test_default_board_and_quick_filters_agree_before_and_after_a_subsecond_quote(chromium, site, monkeypatch):
    me = json.loads(get(site.port, API + "me")[2])
    now = int(time.time())
    rows = [line(1, now), line(2, now, player="p1", market__line_type="alternate", ln=4.5, offer__moved_from=6.5),
            line(3, now, scout__std={"line": 8.5}), line(4, now, market__line_type="goblin", start=1800),
            line(5, now, inventory_only=True, inventory_until=now+60, offer__seen_at=stamp(now).replace("Z", ".480765Z"))]
    for offset in (0, 1):
        _, first = same_first_page(chromium, site, monkeypatch, me, "nba", board_of(rows), now+offset)
        assert first["counts"]["players"] == first["counts"]["lines"] == 1+offset
        assert first["counts"]["books"]["underdog"] == 4+offset


@pytest.mark.parametrize("sport,locale", [("cs2", "en-US"), ("cs2", "lt"), ("nba", "en-US")])
def test_ties_maps_one_sided_started_and_view_only_lines(chromium, site, monkeypatch, sport, locale):
    """A board made of every case the order knows, on the fixture's own records."""
    me = json.loads(get(site.port, API + "me")[2])
    real = json.loads(get(site.port, API + "board?sport=" + sport)[2])
    base, now, recs = [r for r in real["records"] if r["market"]["line_type"] == "standard"], float(int(time.time())), []
    for i in range(300):
        r = json.loads(json.dumps(base[i % len(base)]))
        n = i // 3                                                                              # three lines a player
        r["sport"] = sport
        r["event"].update(id=f"g-{'BbaZy'[n % 5]}{n % 7}", status="scheduled", start_utc=stamp(now + 1800 * (1 + n % 4)), lock_utc=None)
        r["player"].update(key=f"k{n}", name=f"Player {'zyAa'[n % 4]}{n % 60}")                       # names repeat
        r["offer"].update(offer_id=f"o{i}", line=10.5 + i % 9, seen_at=stamp(now - 20), moved_from=9.5 if i % 11 == 0 else None, expires_at=None)
        for sd in ("over", "under"):
            r["offer"][sd] = {**(r["offer"].get(sd) or {}), "offered": True, "payout": 1.0}
        r["state"] = {"kind": "ok", "reason": None}
        s = r["scout"]
        s.update(side="over", p_side=round(.5 + (n * 7 % 12) / 100, 3), hold=None, grade=["A", "B", "A+", None][n % 4], units=1, no_stake=n % 9 == 0)   # 12 edges over 100 players
        s.pop("offer_fact", None)
        r.pop("parity", None)
        if sport == "cs2":
            r["market"].update(period=("map1", "maps12", "maps13")[i % 3])                       # the best row's prop is shown Maps 1-3 first
        if i % 17 == 0:
            s["hold"] = {"label": "Over only", "reason": "x"}
            s.update(side=None, p_side=None, grade=None)
        if i % 23 == 0:
            r["event"]["status"] = "started"
        if n % 13 == 0:
            r["event"].update(start_utc=stamp(now - 60))                                         # its own game has begun
        if i % 19 == 0:
            r["offer"]["over"]["offered"] = False
        if sport == "nba" and n % 5 == 0:
            r["view_only"] = True
            s.update(side=None, p_side=None, grade=None)
        recs.append(r)
    real.update(records=recs, sport=sport)
    full, block = same_first_page(chromium, site, monkeypatch, me, sport, json.dumps(real).encode(), now, locale=locale)
    assert block["sort"] == "edge" and block["all"] is False and ("re" in block) is (sport == "nba")


ASKS = [("/", ["me", "board-first?sport=cs2", "board"]), ("/#board/underdog", ["me", "board-first?sport=cs2", "board"]), ("/lol", ["me", "board-first?sport=lol", "board?sport=lol"]),
        ("/#/board?sport=nba", ["me", "board-first?sport=nba", "board?sport=nba"]), ("/#scout/board?sport=cs2", ["me", "board-first?sport=cs2", "board"]),
        ("/#/board", ["me", "board-first?sport=all"]), ("/#/board?sport=all", ["me", "board-first?sport=all"]),
        ("/#/board?welcome=1&sports=nba,nfl&apps=prizepicks&focus=props", ["me", "board-first?sport=all"]), ("/?token=x", []), ("/?player=vargo", ["me"]), ("/#/slips", ["me"])]


def test_each_address_asks_for_its_own_first_answers_and_no_sheet_moves(chromium, site, monkeypatch):
    c = chromium.new_context()
    c.add_cookies([{"name": whop_auth.COOKIE, "value": "good-m1", "url": f"http://127.0.0.1:{site.port}"}])
    c.route("https://**/*", lambda r: r.abort())
    c.route("**/upgrade/upgrade.js*", lambda r: r.fulfill(body="", content_type="text/javascript"))         # only what the head itself asks for
    c.add_init_script("""window.asked=[];const f=window.fetch;window.fetch=(u,o)=>{if(String(u).startsWith('/api/upgrade/'))
      window.asked.push([String(u).slice(13),o&&o.priority||'',document.querySelectorAll('link[rel=stylesheet],head style').length]);return f(u,o)}""")
    p, sheets = c.new_page(), []
    try:
        for path, want in ASKS:
            p.goto("about:blank")
            p.goto(f"http://127.0.0.1:{site.port}{path}", wait_until="commit")
            p.wait_for_function("window.scoutStylesReady!==undefined")
            got = p.evaluate("window.asked.map(x=>x)")
            assert [x[0] for x in got] == want, path
            assert all(x[1] == ("low" if x[0].startswith("board") and "first" not in x[0] else "") and x[2] == 1 for x in got), (path, got)     # 1 = the veil
        for flag in ("1", "0"):
            monkeypatch.setenv("SCOUT_HEAD_FIRST", flag)
            p.goto("about:blank")
            p.goto(f"http://127.0.0.1:{site.port}/")
            p.evaluate("window.scoutStylesReady")
            sheets.append(p.evaluate("""[...document.querySelectorAll('link[rel=stylesheet],style')].filter(x=>!x.textContent.includes('scout-boot::after')).map(x=>x.getAttribute('href')||x.textContent.slice(0,60))"""))
        assert sheets[0] == sheets[1] and len(sheets[0]) > 6
    finally:
        c.close()
