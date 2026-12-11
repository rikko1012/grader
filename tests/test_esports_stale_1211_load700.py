"""es-stale-1211, 700 members at once at the moment the LoL board's rows go stale (board.json unchanged - the outage case): the
classic member board (/api/lol/board) and the workspace LoL board. No 5xx, ONE member-body rebuild and one workspace snapshot build
for the whole crowd, every answer without a letter or stake. Fixture data only."""
import gzip
import http.client
import json
import threading
import time
from concurrent.futures import ThreadPoolExecutor

import pytest

import esports_stale
import server
import whop_auth
import workspace_lol
from tests.test_esports_stale_1211 import _graded_rows, _rewrite_board, ago
from tests.test_workspace_all_sports import API, env, fresh  # noqa: F401 (env is the fixture)


@pytest.fixture
def big_queue(monkeypatch):
    from http.server import ThreadingHTTPServer
    monkeypatch.setattr(ThreadingHTTPServer, "request_queue_size", 2048)


def _p(xs, q):
    xs = sorted(xs)
    return xs[min(len(xs) - 1, int(round(q * (len(xs) - 1))))]


def test_700_members_at_the_stale_moment_one_rebuild(big_queue, env, monkeypatch):
    fx = env
    _rewrite_board(fx, forecasts_at=ago(minutes=1))
    assert _graded_rows(json.loads(server.lol_member_board()))
    n_member, n_ws, lock = [0], [0], threading.Lock()
    real_rebuild, real_build = server._lol_member_rebuild, workspace_lol._build

    def rebuild(*a, **k):
        with lock:
            n_member[0] += 1
        time.sleep(0.05)                     # a slow rebuild: the crowd must wait for this one, never start its own
        return real_rebuild(*a, **k)

    def build(*a, **k):
        with lock:
            n_ws[0] += 1
        return real_build(*a, **k)
    monkeypatch.setattr(server, "_lol_member_rebuild", rebuild)
    monkeypatch.setattr(workspace_lol, "_build", build)
    fresh()
    later = esports_stale.clock() + esports_stale.LOL_QUOTE_MAX_AGE_S + 5
    monkeypatch.setattr(esports_stale, "clock", lambda: later)     # the limit passes; no file is touched
    paths = ["/api/lol/board", API + "board?sport=lol"]
    lat = {p: [] for p in paths}
    codes, bodies = [], []

    def member(i):
        c = http.client.HTTPConnection("127.0.0.1", fx.port, timeout=120)
        out = []
        try:
            for p in paths:
                t0 = time.perf_counter()
                c.request("GET", p, headers={"Cookie": f"{whop_auth.COOKIE}=good-m{i}", "Accept-Encoding": "gzip"})
                r = c.getresponse()
                raw = r.read()
                dt = time.perf_counter() - t0
                if r.getheader("Content-Encoding") == "gzip":
                    raw = gzip.decompress(raw)
                out.append((p, r.status, dt, raw))
        finally:
            c.close()
        return out
    t0 = time.time()
    with ThreadPoolExecutor(max_workers=700) as ex:
        for res in ex.map(member, range(700)):
            for p, st, dt, raw in res:
                codes.append(st)
                lat[p].append(dt)
                if p == "/api/lol/board" and st == 200:
                    bodies.append(raw)
    took = time.time() - t0
    assert codes.count(200) == len(codes) == 1400, {c: codes.count(c) for c in set(codes)}
    assert n_member[0] == 1, n_member                 # one member-body rebuild at the stale moment, shared by the crowd
    assert n_ws[0] <= 2, n_ws                         # one workspace snapshot build (srv.shared single flight; +1 if a TTL edge)
    assert len(set(bodies)) == 1 and not _graded_rows(json.loads(bodies[0]))
    report = {p: {"p95_ms": round(_p(v, 0.95) * 1000, 1), "max_ms": round(max(v) * 1000, 1)} for p, v in lat.items()}
    print("es-stale-1211 700 members at the stale moment:", json.dumps(report), "total_s", round(took, 2),
          "member_rebuilds", n_member[0], "workspace_builds", n_ws[0])
    assert took < 120, took
