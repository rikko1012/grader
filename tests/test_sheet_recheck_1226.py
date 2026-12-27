"""A revised market page may pick up a newer, already authorized cut exactly once."""
import json
import threading
import time
from concurrent.futures import ThreadPoolExecutor

import pytest

import background_turn as bt
import membudget
import server
import smoke_ns
import workspace_live_prices as live
import workspace_markets as wm
from tests.test_market_first_cut_1226 import reader  # noqa: F401


UNAVAILABLE = (503, {"error": "market_tools_unavailable"})


def metrics():
    return bt.report()["by_class"]["cold"]["sheet"]


def race(reader, monkeypatch, change="", price=False):
    """Install a complete second page during the first page's existing cut."""
    now = time.time()
    monkeypatch.setattr(live, "_CACHE", {})
    monkeypatch.setattr(live, "_enabled", lambda: True)
    before = wm._new_cut
    allowed = dict(reader.allowed)
    body = json.dumps({"sports": {"nba": {"ev": []}, "nfl": {"ev": []}}}).encode()
    clean = b'{"owner":false,"sports":{"nba":{"ev":[]}},"revision":2}'

    def finish(*args):
        output = before(*args)
        if price:
            live._CACHE["nba"] = {"srv": server, "groups": {("fanduel", "game"): (now, [])}}
        else:
            reader.source = 2
        if change == "no-copy":
            return output
        at = time.time()
        revision = wm._posted_prices(server)
        key = ("ws_market_sheet",) + ((revision,) if any(revision) else ()) + wm._published()
        key = smoke_ns.shared_key(key) if change != "other-namespace" else key
        sports = ("nba", "nfl")
        cuts = {wm._cut_key(sports, allowed, False): clean}
        until = at + 10
        stamp, expiry = at, at + 10
        if change == "role":
            reader.owner = True
        elif change == "revoked":
            reader.allowed["nba"] = False
        elif change == "previous":
            stamp = now - 2
        elif change == "expired":
            expiry = at
        elif change == "late":
            stamp = at + 1
        elif change == "cut-expired":
            until = at
        elif change == "other-body":
            body2 = memoryview(body).tobytes()
            assert body2 is not body
        elif change == "different-price":
            live._CACHE["nba"]["groups"] = {("fanduel", "game"): (now - 1, [])}
        elif change == "changed-again":
            reader.source += 1
        elif change == "failed":
            server._RESULTS[("!fail", key)] = (at, (503, b"source"), None, at + 2)
        elif change == "busy":
            server._INFLIGHT[key] = object()
        wm._CUT["current"] = (body, sports, cuts, until)
        server._RESULTS[key] = (stamp, 200, body2 if change == "other-body" else body, expiry, len(body))
        return output

    monkeypatch.setattr(wm, "_new_cut", finish)


@pytest.mark.parametrize("price", [False, True])
def test_a_revised_sheet_can_use_the_concurrent_authorized_answer_only(reader, monkeypatch, price):
    race(reader, monkeypatch, price=price)
    status, doc = reader.read()
    assert status == 200 and doc["revision"] == 2
    assert set(doc["sports"]) == {"nba"} and not doc["owner"]
    assert reader.builds == 1 and reader.cuts == [650] and reader.auth == 2
    assert metrics()["revision_reused"] == 1 and not membudget._OPTIONAL_RESERVED
    assert ("ws_market_sheet", 1) not in server._RESULTS


@pytest.mark.parametrize("change", ["role", "revoked", "expired", "cut-expired", "late", "previous", "changed-again",
                                    "other-body", "no-copy", "different-price", "busy", "failed", "other-namespace"])
def test_never_create_a_cut_or_retry_on_an_unproven_copy(reader, monkeypatch, change):
    race(reader, monkeypatch, change, change == "different-price")
    with smoke_ns.scope("offline" if change == "other-namespace" else None):
        assert reader.read() == UNAVAILABLE
    assert reader.builds == 1 and reader.cuts == [650]
    assert metrics()["revision_unavailable"] == 1 and not membudget._OPTIONAL_RESERVED
    assert not metrics().get("revision_reused")


def test_an_expired_page_never_looks_for_a_replacement(reader, monkeypatch):
    monkeypatch.setattr(wm, "_lifetime", lambda *_: .001)
    assert reader.read() == UNAVAILABLE
    assert not reader.auth and not reader.cuts and reader.builds == 1
    assert metrics()["sheet_expired"] == 1
    assert not metrics().get("revision_unavailable")


def test_filtered_answer_expiry_is_recorded_without_delivery(reader, monkeypatch):
    def closed(*a, **kw):
        raise wm.CutExpired()
    monkeypatch.setattr(wm, "member_bytes", closed)
    assert reader.read() == UNAVAILABLE
    assert metrics()["cut_expired"] == 1 and not metrics().get("revision_unavailable")


def test_real_concurrent_leader_replaces_the_sheet_without_a_third_build(reader, monkeypatch):
    prior = wm._first_cut
    made = threading.Event()
    finish = threading.Event()

    def pause(body):
        prior(body)
        if reader.source == 1:
            made.set()
            assert finish.wait(3)

    monkeypatch.setattr(wm, "_first_cut", pause)
    monkeypatch.setattr(live, "_CACHE", {})
    with ThreadPoolExecutor(max_workers=1) as pool:
        first = pool.submit(reader.read)
        try:
            assert made.wait(1)
            reader.source = 2
            other = reader.read()
            assert other[0] == 200 and not other[1]["owner"]
        finally:
            finish.set()
        assert first.result(1) == other
    assert reader.builds == 2 and reader.cuts == [650, 1300]
    assert metrics()["revision_reused"] == 1
    assert not membudget._OPTIONAL_RESERVED


def test_never_wait_behind_an_occupied_cache_lock(reader, monkeypatch):
    monkeypatch.setattr(live, "_CACHE", {})
    before = time.time()
    assert reader.read()[0] == 200
    with server._RG:
        assert wm.revised_cut(server, before, reader.allowed, False) is None


def test_private_diagnostics_accept_only_supply_outcomes(reader):
    before = bt.report()
    bt.sheet_delivery("other")
    bt.sheet_delivery(["sheet_expired"])
    assert bt.report() == before
