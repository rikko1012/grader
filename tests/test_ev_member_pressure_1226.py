"""Member dispatch under a single synchronized local burst, no upstream access."""
import json
import threading
import time
import weakref
from concurrent.futures import ThreadPoolExecutor
from contextlib import contextmanager
from types import SimpleNamespace

import pytest

import background_turn
import server
import workspace_api as api
import workspace_build_modes as bm
import workspace_ev as ev
from tests.test_build_modes_api import fx, gen, watch  # noqa: F401
from tests.test_price_slips_api import ev_doc
from tests.test_workspace_api import env, get  # noqa: F401


@pytest.fixture
def quote(env, monkeypatch):  # noqa: F811
    monkeypatch.setenv("SCOUT_PICKEM_EV", "1")
    monkeypatch.setattr(api, "_log_generated", lambda *a, **kw: None)
    info = SimpleNamespace(epoch=1, calls=0, documents=[], live=0)
    info.data = ev_doc(env)
    info.body = ev._PricedAnswer(json.dumps(info.data).encode())
    info.body.window = (time.time() - 1, time.time() + 60, (info.epoch,))
    monkeypatch.setattr(ev, "publication", lambda *a: (info.epoch,))
    monkeypatch.setattr(ev, "shared", lambda *a: (200, info.body))
    info.get = lambda user: get(env, "ev-slips?app=prizepicks&entry=power&n=2&slips=1&sports=cs2", user=user)
    loads, build = json.loads, api._generate

    class Decoded(dict):
        pass

    def read(raw, *a, **kw):
        if raw is not info.body:
            return loads(raw, *a, **kw)
        result = Decoded(loads(raw, *a, **kw))
        info.documents.append(weakref.ref(result))
        return result

    def make(*a, **kw):
        info.calls += 1
        info.live = sum(ref() is not None for ref in info.documents)
        return build(*a, **kw)

    monkeypatch.setattr(json, "loads", read)
    monkeypatch.setattr(api, "_generate", make)
    return info


def test_four_members_share_one_price_decode_and_no_warm_reparse(quote, monkeypatch):
    all_waiting = threading.Barrier(4, timeout=10)
    shared = server.shared

    def overlap(key, compute, *a, **kw):
        if key[0] == "ws_ev_slips":
            all_waiting.wait()
        return shared(key, compute, *a, **kw)

    monkeypatch.setattr(server, "shared", overlap)
    with ThreadPoolExecutor(max_workers=4) as group:
        replies = list(group.map(quote.get, ["m1", "m2", "m3", "m4"]))
    monkeypatch.setattr(server, "shared", shared)
    assert all(st == 200 and d["slips"] for st, d in replies)
    assert all(r == replies[0] for r in replies)
    assert quote.get("warm") == replies[0]
    assert (quote.calls, quote.live, len(quote.documents)) == (1, 1, 1)
    assert not any(ref() is not None for ref in quote.documents)


def test_ev_cache_is_invalidated_when_source_restrictions_change(quote, monkeypatch):
    enabled = [False]
    monkeypatch.setattr(api.sq, "source_holds_on", lambda: enabled[0])
    assert quote.get("first")[0] == 200
    assert quote.get("other")[0] == 200 and quote.calls == 1
    enabled[0] = True
    assert quote.get("later")[0] == 200
    assert quote.calls == 2


def test_a_withdrawal_before_the_first_generate_mark_wins(quote, monkeypatch):
    def handoff(*a):
        price = quote.body
        quote.epoch += 1
        return 200, price
    monkeypatch.setattr(ev, "shared", handoff)
    st, d = quote.get("m1")
    assert st == 409 and not d.get("slips") and not quote.calls


def test_previously_valid_quote_rechecked_after_its_copy_is_decoded(quote, monkeypatch):
    read = json.loads

    def interrupted(raw, *a, **kw):
        doc = read(raw, *a, **kw)
        if raw is quote.body:
            quote.epoch += 1
        return doc

    monkeypatch.setattr(json, "loads", interrupted)
    st, d = quote.get("m1")
    assert st == 409 and not d.get("slips") and not quote.calls


def test_price_memory_denial_does_not_copy_the_board(quote, monkeypatch):
    @contextmanager
    def deny(*args, **kw):
        yield False
    monkeypatch.setattr(background_turn, "allocation", deny)
    st, d = quote.get("m1")
    assert st == 503 and not d.get("slips") and not quote.calls and not quote.documents


def test_watchlist_failure_handed_off_but_recovery_is_immediate(fx, monkeypatch):  # noqa: F811
    watch(fx, "u1", ["plr00x", "plr10x", "plr20x"])
    original = api._generate
    monkeypatch.setattr(api, "_generate", lambda *a, **kw: (503, b'{"error":"busy"}'))
    assert gen(fx, mode="watch")[0] == 503
    monkeypatch.setattr(api, "_generate", original)
    status, answer = gen(fx, mode="watch")
    assert status == 200 and answer["slips"] and not bm._RUN


def test_distinct_watchlists_keep_selections_private_and_share_the_pool(fx, monkeypatch):  # noqa: F811
    users = {"u"+str(i): ["plr0%dx" % i, "plr1%dx" % i] for i in range(4)}
    for user, names in users.items():
        watch(fx, user, names)
    api._SLIP_POOL.clear()
    calls, original = [], api.sq.pool

    def once(*a, **kw):
        calls.append(1)
        return original(*a, **kw)

    monkeypatch.setattr(api.sq, "pool", once)
    with ThreadPoolExecutor(max_workers=4) as group:
        results = list(group.map(lambda u: gen(fx, user=u, mode="watch"), users))
    for (status, result), own in zip(results, users.values()):
        assert status == 200 and result["slips"]
        assert {leg["player"] for s in result["slips"] for leg in s["legs"]} == set(own)
    assert len(calls) == 1 and not bm._RUN and len(bm._KEPT) == len(users)
