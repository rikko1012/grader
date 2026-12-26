"""Ready slips must expire and follow already-published withdrawals, including across same-second cache hits."""
from contextlib import contextmanager
import json
import time
from types import SimpleNamespace

import pytest

import background_turn
import server
import workspace_api as api
import workspace_auto as auto
import workspace_books as books
import workspace_ev as ev
import workspace_listings as listing
import workspace_live_prices as live
import workspace_markets as markets
import workspace_sports as sports
from tests.test_auto_slips import _fresh_market
from tests.test_auto_slips_cost import _nba_board


NBA = {"nba": True}
KEY = ("ev", ("nba",))


@pytest.fixture
def ready(monkeypatch):
    state = SimpleNamespace(now=int(time.time()) + .75)
    monkeypatch.setattr(time, "time", lambda: state.now)
    for name in ("_STORE", "_PARTS", "_DEMAND", "_USED"):
        monkeypatch.setattr(auto, name, {})
    monkeypatch.setattr(auto, "_THREAD", dict(auto._THREAD))
    monkeypatch.setattr(auto, "start", lambda _: False)
    monkeypatch.setattr(server, "_RESULTS", {})
    monkeypatch.setattr(server, "_INFLIGHT", {})
    monkeypatch.setattr(server, "_RES_BYTES", [0, 0])
    monkeypatch.setenv("SCOUT_PICKEM_EV", "1")
    monkeypatch.delenv("SCOUT_AUTO_ARB", raising=False)
    monkeypatch.setenv("SCOUT_LIVE_BOOK_PRICES", "1")
    monkeypatch.setattr(listing, "enabled", lambda: True)
    monkeypatch.setattr(listing, "LIVE", {})
    monkeypatch.setattr(sports, "call", lambda *a, **k: pytest.fail("unexpected remote read"))
    monkeypatch.setattr(sports, "_SNAP", {})
    monkeypatch.setattr(live, "_CACHE", {
        lg: dict(srv=server, groups={}, retry=state.now + 3600, etag=None) for lg in ("nba", "nfl")
    })
    return state


def doc():
    status, body = auto.serve(server, NBA)
    assert status == 200
    return json.loads(body)


def slips(d):
    return [s for e in d["ev"]["entries"] for s in e["slips"]]


def example(end, **leg):
    return {"state": "ok", "entries": [{"app": "prizepicks", "entry": "power", "n": 2,
            "slips": [{"mean_ev": .04, "legs": [leg, {}], "expires_at": end}]}]}


@pytest.mark.parametrize("reason", ["closed_event", "listing_withdrawn", "app_stale", "empty_market"])
def test_published_change_invalidates_the_assembled_real_slips_and_their_part(ready, monkeypatch, reason):
    monkeypatch.setattr(api, "_slip_table", lambda _: {"sport_bands": {}})
    items = _nba_board(monkeypatch, n_ev=4, per=1)
    snapshot = sports._SNAP["nba"] = books.records(server, "nba")[1]
    assert slips(doc())
    if reason == "listing_withdrawn":
        listing.LIVE["nba"] = {"at": ready.now, "cards": {}, "omit": set(snapshot["index"])}
    elif reason == "app_stale":
        for feed in snapshot["feeds"].values():
            feed["state"] = "stale"
    else:
        if reason == "empty_market":
            items.clear()
            snapshot["index"] = {}
        else:
            for r, _ in items:
                r["event"]["status"] = "closed"
        snapshot["body"] = json.dumps({"records": [r for r, _ in items]}).encode()
    assert not slips(doc())
    assert not slips(doc())


def test_after_quote_withdrawal_even_a_failed_scan_cannot_keep_the_old_slip(ready, monkeypatch):
    group = ("fanduel", "one")
    source = live._CACHE["nba"]
    source["groups"] = {group: (ready.now - 10, [{}])}
    monkeypatch.setattr(auto, "ev_part", lambda *a: example(ready.now + 100))
    assert slips(doc())
    source["groups"] = {group: (ready.now - 4, [])}

    def down(*a):
        raise RuntimeError("source unavailable")

    monkeypatch.setattr(auto, "ev_part", down)
    ready.now += 2
    assert not slips(doc())


def test_arb_prices_follow_published_quiet_and_withdrawn_revisions(ready, monkeypatch):
    monkeypatch.delenv("SCOUT_PICKEM_EV")
    monkeypatch.setenv("SCOUT_MARKET_TOOLS", "1")
    monkeypatch.setenv("SCOUT_AUTO_ARB", "1")
    sheet, r = _fresh_market()
    live._CACHE["nba"]["groups"] = {("fanduel", "one"): (ready.now - 10, [{}])}
    monkeypatch.setattr(markets, "shared", lambda _: (200, json.dumps(sheet).encode()))
    assert doc()["arb"]["pairs"]
    live._CACHE["nba"]["groups"] = {("fanduel", "one"): (ready.now - 5, [])}
    r["legs"][0]["odds"] = 1.1
    assert not doc()["arb"]["pairs"]


def test_shared_result_cannot_undo_a_deadline_inside_its_one_second_cache(ready, monkeypatch):
    end = int(ready.now) + 1
    monkeypatch.setattr(auto, "ev_part", lambda *a: example(end))
    assert slips(doc())
    ready.now = end
    assert not slips(doc())


@pytest.mark.parametrize("bad", [None, "bad", float("inf"), float("nan")])
def test_undated_receipt_fails_closed(ready, bad):
    ev, _ = auto._trim("ev", {"part": example(bad)}, ready.now)
    assert not slips({"ev": ev})


@pytest.mark.parametrize("field", ["start_utc", "lock_utc", "offer_until"])
def test_a_leg_cannot_outlive_the_earliest_deadline(ready, monkeypatch, field):
    end = int(ready.now) + 2
    monkeypatch.setattr(auto, "ev_part", lambda *a: example(end + 50, **{field: end}))
    assert slips(doc())
    ready.now = end
    assert not slips(doc())


def test_coalesced_build_spanning_a_withdrawal_must_not_publish_stale_slips(ready, monkeypatch):
    source = live._CACHE["nba"]
    group = ("fanduel", "one")
    source["groups"] = {group: (ready.now - 10, [{}])}

    def change(*a):
        source["groups"] = {group: (ready.now - 1, [])}
        return example(ready.now + 50)

    monkeypatch.setattr(auto, "ev_part", change)
    status, body = auto.serve(server, NBA)
    assert status == 503 and json.loads(body) == {"error": "temporarily_busy"}
    assert KEY not in auto._PARTS
    assert ("nba",) not in auto._STORE


@pytest.mark.parametrize("background", [False, True])
def test_denied_cold_or_optional_allocation_never_scans_or_overwrites(ready, monkeypatch, background):
    old = None
    if background:
        monkeypatch.setattr(auto, "ev_part", lambda *a: example(ready.now + 50))
        assert slips(doc())
        old = auto._PARTS[KEY]
        ready.now += 1.1
    called = []

    @contextmanager
    def turn(mb, *, optional=False):
        assert not auto._LOCK.locked()
        called.append((mb, optional))
        yield False

    monkeypatch.setattr(background_turn, "allocation", turn)
    monkeypatch.setattr(auto, "ev_part", lambda *a: pytest.fail("scan while low on room"))
    if background:
        auto._ensure(server, KEY, force=True, pace=auto._pacer())
        assert auto._PARTS[KEY] is old
        assert slips(doc())
    else:
        status, body = auto.serve(server, NBA)
        assert status == 503 and json.loads(body) == {"error": "temporarily_busy"}
        assert not auto._STORE and not auto._PARTS
    assert called == [(440, background)]


def test_only_temporary_pressure_gets_the_page_retry(ready, monkeypatch):
    handler = SimpleNamespace(send=lambda st, data: (st, data))
    monkeypatch.setattr(api, "access", lambda *a: NBA)

    def fetch(message):
        monkeypatch.setattr(auto, "serve", lambda *a: (503, message))
        return api.get_auto_slips(handler, server, {}, None, False, "")

    assert fetch(b'{"error":"temporarily_busy"}') == (503, {"error": "busy"})
    assert fetch(b"{}") == (503, {"error": "Prices are unavailable just now."})


def test_a_first_publication_rechecks_only_the_first_entry_without_an_extra_catalogue_read(ready, monkeypatch):
    calls = []

    def first(srv, e, allowed, sports_seen, known, now):
        calls.append(e["n"])
        head = example(ready.now + 15)["entries"][0]
        if len(calls) == 1:
            sports._SNAP["nba"] = {"body": b"newly published"}
        else:
            head["slips"] = []
        return dict(head, n=e["n"], priced_legs=0), {}

    monkeypatch.setattr(auto, "_entry_slips", first)
    monkeypatch.setattr(auto, "_ev_entries", lambda: [{"app": "prizepicks", "n": n} for n in (2, 3)])
    monkeypatch.setattr(ev, "known_books", lambda *_: pytest.fail("unused catalogue read"))
    assert not slips(doc()) and calls == [2, 2, 3]
    assert not slips(doc()) and calls == [2, 2, 3]


def test_member_refresh_can_pass_a_deferring_background_leader(ready, monkeypatch):
    admissions = []

    @contextmanager
    def turn(mb, *, optional=False):
        admissions.append((mb, optional))
        yield True

    monkeypatch.setattr(background_turn, "allocation", turn)
    monkeypatch.setattr(auto, "ev_part", lambda *a: example(ready.now + 100))
    assert slips(doc())

    def member_arrives():
        assert not auto._LOCK.locked()
        assert ("ws_auto_part", KEY) not in server._INFLIGHT
        assert admissions == [(440, False)]
        sports._SNAP["nba"] = {"body": b"newly closed market"}
        monkeypatch.setattr(auto, "ev_part", lambda *a: {"state": "ok", "entries": []})
        assert not slips(doc())

    member_arrives.state = {"used": 0, "deferred": .05}
    updated = auto._ensure(server, KEY, force=True, pace=member_arrives)
    assert updated is auto._PARTS[KEY]
    assert not slips(doc())
    assert admissions == [(440, False), (440, False)]


def test_arb_scan_honors_room_and_passes_a_nested_deferral_through(ready, monkeypatch):
    monkeypatch.delenv("SCOUT_PICKEM_EV")
    monkeypatch.setenv("SCOUT_MARKET_TOOLS", "1")
    monkeypatch.setenv("SCOUT_AUTO_ARB", "1")
    admissions = []

    @contextmanager
    def turn(mb, *, optional=False):
        admissions.append((mb, optional))
        yield True

    monkeypatch.setattr(background_turn, "allocation", turn)
    monkeypatch.setattr(markets, "shared", lambda _: (503, b'{"error":"temporarily_busy"}'))
    assert auto.serve(server, NBA) == (503, b'{"error":"temporarily_busy"}')
    assert admissions == [(650, False)] and not auto._PARTS and not auto._STORE


def test_stable_etags_and_other_sports_never_invalidate_this_member(ready, monkeypatch):
    published = {"body": b"one", "etags": {"primary": '"tag"'}}
    sports._SNAP["nba"] = published
    monkeypatch.setattr(auto, "ev_part", lambda *a: example(ready.now + 100))
    one = auto.serve(server, NBA)[1]
    monkeypatch.setattr(auto, "ev_part", lambda *a: pytest.fail("unnecessary full scan"))
    sports._SNAP.update(nba=dict(published, gen=2, body=b"equivalent"), nfl={"body": b"new"})
    assert auto.serve(server, dict(NBA, lol=True, cs2=True))[1] is one
    assert len(auto._STORE) == 1 and len(auto._DEMAND) == 1
