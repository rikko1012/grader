"""700 members ask the Genie at once while Google is slow: nobody gets an error, the other pages stay quick, never more than 4 calls."""
import http.client
import json
import threading
import time
from concurrent.futures import ThreadPoolExecutor

import pytest

import genie_ai
import whop_auth
import workspace_api
import workspace_genie as genie
from tests.genie_stub import Stub, http_bytes, topics, wait_free
from tests.test_workspace_api import API, env, get  # noqa: F401
from tests.test_workspace_genie import body

MEMBERS = 700


@pytest.mark.parametrize("said", ["allowed", "never asked"])
def test_700_members_ask_at_once(env, monkeypatch, said):  # noqa: F811
    import server
    monkeypatch.setattr(server.hltv, "recent_series", lambda *a, **k: [])
    stub = Stub().install(monkeypatch)
    genie.reset()

    def slow(c, r):
        time.sleep(2.0)
        c.sendall(http_bytes(topics("projection", "grade")))
    stub.reply = slow
    _, d = body(env)
    if said == "allowed":
        for i in range(MEMBERS):
            genie_ai.set_permission(workspace_api.data_dir(), workspace_api.member_key(f"whop:m{i}"), True)
    assert get(env, "me")[0] == 200 and get(env, f"line?book=underdog&id={d['id']}")[0] == 200
    ready, go = threading.Barrier(MEMBERS + 1), threading.Event()

    def member(i):
        """Half ask something of their own, half all ask the same."""
        c = http.client.HTTPConnection("127.0.0.1", env.port, timeout=90)
        c.connect()
        ready.wait(60)
        go.wait(60)
        t0 = time.monotonic()
        try:
            c.request("POST", API + "genie", json.dumps(dict(d, question=f"projection for me {i}" if i % 2 else "projection of this one then")),
                      {"Cookie": f"{whop_auth.COOKIE}=good-m{i}"})
            r = c.getresponse()
            return r.status, json.loads(r.read()), time.monotonic() - t0
        finally:
            c.close()

    pages, over = [], threading.Event()

    def reader():
        go.wait(60)
        while not over.is_set():
            t0 = time.monotonic()
            pages.append((get(env, "me", user="reader")[0], time.monotonic() - t0))
            time.sleep(0.05)
    watch = threading.Thread(target=reader)
    watch.start()
    try:
        with ThreadPoolExecutor(max_workers=MEMBERS) as ex:
            asked = [ex.submit(member, i) for i in range(MEMBERS)]
            ready.wait(60)
            t0 = time.monotonic()
            go.set()
            got = [f.result() for f in asked]
            took = time.monotonic() - t0
    finally:
        go.set()
        over.set()
        watch.join(30)
        stub.close()
    assert [st for st, _, _ in got] == [200] * MEMBERS
    assert all(out["matched"] and out["quota"]["questions_used"] == 1 and "projection" in out["topics"] for _, out, _ in got)
    counts = dict(genie_ai._COUNTS)
    assert {out["ai_permission"] for _, out, _ in got} == {"yes" if said == "allowed" else "ask"}
    if said == "allowed":
        assert 1 <= stub.most <= genie_ai.AT_ONCE
    else:
        assert not stub.requests and not counts
    assert said != "allowed" or counts.get("busy", 0) + counts.get("paused", 0) + counts.get("joined", 0) + counts.get("cached", 0) + len(stub.requests) >= MEMBERS, counts
    waits = sorted(s for _, s in pages)
    print("took", round(took, 1), "calls", len(stub.requests), "at once", stub.most, "slowest answer", round(max(s for _, _, s in got), 1),
          "other page median", round(waits[len(waits) // 2], 3), "max", round(waits[-1], 2), counts)
    assert {st for st, _ in pages} == {200} and waits[len(waits) // 2] < 2.0
    assert took < 60
    assert wait_free()
    genie_ai.reset()
    genie.reset()


def test_700_members_type_a_request_at_once(env, monkeypatch):  # noqa: F811
    """genie-ask: our own rules answer everybody; a name nobody knows gets the question of permission. Google is never called."""
    stub = Stub().install(monkeypatch)
    genie.reset()
    assert get(env, "me")[0] == 200
    ready, go = threading.Barrier(MEMBERS + 1), threading.Event()

    def member(i):
        c = http.client.HTTPConnection("127.0.0.1", env.port, timeout=90)
        c.connect()
        ready.wait(60)
        go.wait(60)
        t0 = time.monotonic()
        text = f"4-pick nba slip on underdog, no team{'abcdefgh'[i % 8]}" if i % 2 else "3 leg flex, tennis and nba, unders only"
        try:
            c.request("POST", API + "genie-ask", json.dumps(dict({"surface": "build", "text": text}, **({"names_ok": False, "ask_first": True} if i % 4 == 1 else {}))),
                      {"Cookie": f"{whop_auth.COOKIE}=good-m{i}"})
            r = c.getresponse()
            return i, r.status, json.loads(r.read()), time.monotonic() - t0
        finally:
            c.close()
    try:
        with ThreadPoolExecutor(max_workers=MEMBERS) as ex:
            asked = [ex.submit(member, i) for i in range(MEMBERS)]
            ready.wait(60)
            t0 = time.monotonic()
            go.set()
            got = [f.result() for f in asked]
            took = time.monotonic() - t0
    finally:
        go.set()
        stub.close()
    assert {st for _, st, _, _ in got} == {200}
    assert all(out == {"ai_permission": "ask"} if i % 4 == 1 else out["by"] == "rules" and out["command"]["picks"] == (4 if i % 2 else 3) for i, _, out, _ in got)
    assert not stub.requests
    print("took", round(took, 1), "slowest answer", round(max(s for *_, s in got), 1))
    assert took < 30
    assert wait_free()
    genie_ai.reset()
    genie.reset()
