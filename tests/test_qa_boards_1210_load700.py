"""700 members at once on /book-lines while a book's feed is stale after a good read (qa-boards-1210 boards-3): every member gets 200,
the last good count still stands and is named under 'kept', from one shared build (no build or provider request per member)."""
import http.client
import json
import threading
import time
from concurrent.futures import ThreadPoolExecutor

import pytest

import book_providers as bp
import server
import workspace_api
import workspace_books as wb
from tests.test_workspace_api import env, API  # noqa: F401
from tests.test_phase4_load700 import big_queue  # noqa: F401
from tests.test_phase4_books import _sleeper_cs2


@pytest.mark.parametrize("route", ["book-lines", "book-lines?sport=cs2"])
def test_700_members_read_book_lines_with_a_kept_count(big_queue, env, monkeypatch, route):  # noqa: F811
    import whop_auth
    monkeypatch.setenv("LOL_PUBLIC", "1")
    monkeypatch.setenv("SCOUT_BOOK_SLEEPER", "1")
    bp.reset(); wb.reset()
    workspace_api._BOOK_LINES_GOOD.clear()
    monkeypatch.setattr(bp, "start", lambda d: False)
    calls = []
    monkeypatch.setattr(bp, "http_get", lambda *a, **k: calls.append(a) or (_ for _ in ()).throw(AssertionError("no member request may reach a provider")))
    now = time.time()
    bp.state("sleeper").update(at=now, offers=_sleeper_cs2(now))

    def one(i):
        c = http.client.HTTPConnection("127.0.0.1", env.port, timeout=60)
        try:
            c.request("GET", API + route, headers={"Cookie": f"{whop_auth.COOKIE}=good-m{i}"})
            r = c.getresponse()
            return r.status, json.loads(r.read() or b"{}")
        finally:
            c.close()
    st, doc = one(0)                                                       # a good read first
    assert st == 200 and doc["books"]["sleeper"]["cs2"] == 1 and "kept" not in doc, doc
    bp.state("sleeper")["at"] = now - 3600                                 # the feed goes stale
    server._RESULTS.clear()
    builds, lock, real = [0], threading.Lock(), wb.build

    def counted(*a, **k):
        with lock:
            builds[0] += 1
        time.sleep(0.05)
        return real(*a, **k)
    monkeypatch.setattr(wb, "build", counted)
    t0 = time.time()
    with ThreadPoolExecutor(max_workers=700) as ex:
        out = list(ex.map(one, range(700)))
    took = time.time() - t0
    assert all(st == 200 for st, _ in out), {st for st, _ in out}
    if "?" in route:
        assert all(set(v) <= {"cs2"} for _, d in out for v in d["books"].values())
        assert all(set(v) <= {"cs2"} for _, d in out for v in d["feeds"].values())
    assert all(d["books"].get("sleeper", {}).get("cs2") == 1 and "cs2" in d.get("kept", {}).get("sleeper", []) for _, d in out)
    assert builds[0] <= 2 * len(bp.providers()["sleeper"]["sports"]), builds
    assert not calls
    assert took < 120, took
