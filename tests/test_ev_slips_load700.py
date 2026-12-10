"""audit-ev-1210: 700 members at once on the EV slip route (ev-slips) after it started reading only the sports the EV board prices and
attaching the one eligibility breakdown to each batch: no 5xx, one build per (prices, settings) for everyone (single flight), each
answer carrying pool.ev. Fixture data only (the EV board is the fixture's PrizePicks rows, priced)."""
import json
import threading
import time
from concurrent.futures import ThreadPoolExecutor

import pytest

import workspace_api as wa
import workspace_ev as we
from tests.test_price_slips_api import ev_doc
from tests.test_workspace_api import env, API  # noqa: F401


@pytest.fixture
def big_queue(monkeypatch):
    from http.server import ThreadingHTTPServer
    monkeypatch.setattr(ThreadingHTTPServer, "request_queue_size", 2048)


def test_700_members_at_once_on_ev_slips(big_queue, env, monkeypatch):
    monkeypatch.setenv("SCOUT_PICKEM_EV", "1")
    monkeypatch.setattr(wa, "GEN_PER_MIN", 10_000)                  # the per-member limit is not what this measures
    doc = ev_doc(env)
    for r in doc["rows"]:
        r["sport"] = "cs2"
    body = json.dumps(doc).encode()
    monkeypatch.setattr(we, "shared", lambda *a: (200, body))
    builds, lock, real = [0], threading.Lock(), wa._generate

    def count(*a, **k):
        with lock:
            builds[0] += 1
        time.sleep(0.05)
        return real(*a, **k)
    monkeypatch.setattr(wa, "_generate", count)
    path = API + "ev-slips?app=prizepicks&entry=power&n=2&slips=1&sports=cs2,lol"
    codes, evs = [], []

    def member(i):
        import http.client
        import whop_auth
        c = http.client.HTTPConnection("127.0.0.1", env.port, timeout=60)
        try:
            c.request("GET", path, headers={"Cookie": f"{whop_auth.COOKIE}=good-m{i}"})
            r = c.getresponse()
            raw = r.read()
            return r.status, (json.loads(raw).get("pool") or {}).get("ev") if r.status == 200 else None
        finally:
            c.close()
    t0 = time.time()
    with ThreadPoolExecutor(max_workers=700) as ex:
        for st, ev in ex.map(member, range(700)):
            codes.append(st)
            evs.append(ev)
    took = time.time() - t0
    assert codes.count(200) == 700, {c: codes.count(c) for c in set(codes)}
    assert all(e and e["supported"]["legs"] >= 2 for e in evs)
    assert builds[0] <= 2, builds                                   # one shared build per window, never one per member
    assert took < 120, took
