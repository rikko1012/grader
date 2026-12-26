"""gen-2 under load: 700 members press Generate at once on an NBA board whose own letters are held back, over 20 option sets, while the board
is read by them too (stub board, no network). No 5xx, one pool build for the board, the same slips for the same options, and a second board
costs one more."""
import http.client
import json
import threading
import time
from concurrent.futures import ThreadPoolExecutor

import pytest

import grade_every
import slip_quality as sq
import whop_auth
import workspace_api
from tests.test_gen_board_letters_1224 import nba, newest, put, rows  # noqa: F401
from tests.test_workspace_all_sports import API, env  # noqa: F401

N = 700
OPTS = [f"generate?platform={a}&type={k}&slips={s}&picks={p}&sports=nba" for a, k in (("underdog", "standard"), ("prizepicks", "power")) for p in range(2, 6) for s in range(1, 4)][:20]


@pytest.fixture
def big_queue(monkeypatch):
    from http.server import ThreadingHTTPServer
    monkeypatch.setattr(ThreadingHTTPServer, "request_queue_size", 2048)


def crowd(port):
    def member(i):
        out, c = [], http.client.HTTPConnection("127.0.0.1", port, timeout=120)
        try:
            for p in (OPTS[i % len(OPTS)], "board?sport=nba"):
                for k in range(6):                                # a refused client socket is this machine's, never a server answer
                    try:
                        c.request("GET", API + p, headers={"Cookie": f"{whop_auth.COOKIE}=good-m{i}"})
                        r = c.getresponse()
                        raw = r.read()
                        out.append((r.status, raw if p.startswith("generate") else b""))
                        break
                    except (ConnectionError, OSError, http.client.HTTPException):
                        c.close()
                        time.sleep(.25 * (k + 1))
        finally:
            c.close()
        return i % len(OPTS), out
    with ThreadPoolExecutor(max_workers=N) as ex:
        return list(ex.map(member, range(N)))


def test_700_members_share_one_pool_of_board_letters(big_queue, nba, monkeypatch):  # noqa: F811
    built, lock, real = [], threading.Lock(), sq.pool

    def counted(*a, **k):
        with lock:
            built.append(1)
        return real(*a, **k)
    monkeypatch.setattr(sq, "pool", counted)
    for n, wanted in ((40, 1), (44, 2)):
        put(nba, rows(n, stat="assists"))
        if wanted == 2:                                           # and lines only the apps' newest list has
            listed = newest(nba, 20)
            assert len(listed) == 20
            assert all(r["scout"]["units"] == 0 and r["slip_ok"] is False for r in listed)
        t0 = time.time()
        got = crowd(nba.port)
        took, seen = time.time() - t0, {}
        assert all(len(out) == 2 and all(st == 200 for st, _ in out) for _, out in got), sorted({st for _, out in got for st, _ in out})
        for opt, out in got:
            doc = json.loads(out[0][1])
            assert doc["slips"] and all(l["board"] for s in doc["slips"] for l in s["legs"])
            seen.setdefault(opt, set()).add(json.dumps(doc["slips"], sort_keys=True))
        assert all(len(v) == 1 for v in seen.values()) and len(built) == wanted, (built, {k: len(v) for k, v in seen.items()})
        assert not any(l["row_id"].startswith("i-") for l in workspace_api._SLIP_POOL["nba"][2])
        assert grade_every.mark("nba") is not None and took < 150, took
