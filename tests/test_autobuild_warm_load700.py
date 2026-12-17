"""ab-warm-1210 under load: 700 members press Auto-build right after a restart. Fixture CS2 board, fixture sports service (soccer /
tennis record route added) answering each Results-file / record read after a SIMULATED 0.5 s, fixture LoL center; no network.

Three crowds, each on a freshly emptied process (every shared answer and workspace cache gone, as after a deploy), 700 members at
once over 20 option sets (picks 2-6 x slips 1-4):
  main      SCOUT_AUTOBUILD_WARM=0: the first builds pay the slip table (3 sequential sports reads) inside member requests
  after     the warm thread starts at boot and finishes its boot pass before the crowd arrives: no sports read in any member request
  during    the crowd arrives while the warm's table build is still running: members wait for that one build (single flight), the
            table's reads still happen once
Every crowd: all 200, the same slips per option set as main's (byte-identical but the build clock), and the warm keeps nothing main's
own first build does not keep (no new shared key). LOAD700_MEMBERS=<n> shrinks the crowd for a quick look; LOAD700_OUT=<path> writes
the timings as JSON."""
import http.client
import json
import os
import threading
import time
from concurrent.futures import ThreadPoolExecutor

import pytest

import server
import whop_auth
import workspace_api
from tests.test_workspace_all_sports import API, env  # noqa: F401  (env is the fixture)

N = int(os.environ.get("LOAD700_MEMBERS", "700"))
DELAY = 0.5                                                      # SIMULATED sports-service latency per read
OPTS = [f"generate?platform=prizepicks&type=power&slips={s}&picks={p}&sports=cs2" for p in range(2, 7) for s in range(1, 5)]
RECORD = {"bands": [{"name": "50-55%", "wins": 30, "losses": 25, "printed": 0.52}, {"name": "55-60%", "wins": 20, "losses": 15, "printed": 0.57}]}


class _Stop(Exception):
    pass


@pytest.fixture
def big_queue(monkeypatch):
    """As the running server sets it (server.py __main__): hundreds of connections may wait to be accepted."""
    from http.server import ThreadingHTTPServer
    monkeypatch.setattr(ThreadingHTTPServer, "request_queue_size", 2048)


def _cold():
    server._GB.clear()
    server._RESULTS.clear()
    server._INFLIGHT.clear()
    workspace_api.reset()


def _reads(env):
    c = env.sports.calls
    return c.get("/api/sports/results/public", 0) + c.get("/api/sports/expansion/record", 0)


def _norm(raw):
    d = json.loads(raw)
    d.pop("built_at", None)
    d["pool"].pop("snapshots", None)
    return json.dumps(d, sort_keys=True)


def _pct(v, q):
    v = sorted(v)
    return round(v[min(len(v) - 1, int(len(v) * q))], 4) if v else None


def _one(port, i):
    path = API + OPTS[i % len(OPTS)]
    for k in range(6):                                       # a refused client socket is the harness's OS, never a server answer
        c = http.client.HTTPConnection("127.0.0.1", port, timeout=180)
        try:
            t0 = time.perf_counter()
            c.request("GET", path, headers={"Cookie": f"{whop_auth.COOKIE}=good-m{i}"})
            r = c.getresponse()
            raw = r.read()
            return r.status, time.perf_counter() - t0, raw
        except (ConnectionError, OSError, http.client.HTTPException):
            time.sleep(0.25 * (k + 1))
        finally:
            c.close()
    return "harness", 0.0, b""


def _crowd(env):
    with ThreadPoolExecutor(max_workers=N) as ex:
        got = list(ex.map(lambda i: _one(env.port, i), range(N)))
    return got


def test_700_members_press_autobuild_right_after_a_restart(big_queue, env, monkeypatch):    # noqa: F811
    real = env.sports.route

    def route(path, q):
        if path in ("/api/sports/results/public", "/api/sports/expansion/record"):
            time.sleep(DELAY)
            if path == "/api/sports/expansion/record":
                return dict(RECORD, sport=q.get("sport"))
        return real(path, q)
    env.sports.route = route
    monkeypatch.setattr(workspace_api, "AUTOBUILD_WARM_DELAY_S", 0.0)
    out = {"members": N, "option_sets": len(OPTS), "simulated_sports_read_s": DELAY}

    def run(name, flag, wait_boot):
        _cold()
        monkeypatch.setenv("SCOUT_AUTOBUILD_WARM", flag)
        stop = threading.Event()

        def sleep(s):
            if stop.wait(min(s, 0.2)):
                raise _Stop

        def warm_thread():
            try:
                workspace_api.autobuild_warm_forever(server, sleep=sleep)
            except _Stop:
                pass
        th = threading.Thread(target=warm_thread, daemon=True)
        r0 = _reads(env)
        th.start()
        if wait_boot:
            t0 = time.time()
            while not workspace_api.AUTOBUILD_WARM["boot_done"] and time.time() - t0 < 60:
                time.sleep(0.05)
            assert workspace_api.AUTOBUILD_WARM["boot_done"]
        else:
            time.sleep(0.1)                                    # the warm's table build has started (its first read takes DELAY)
        r1 = _reads(env)
        t0 = time.perf_counter()
        got = _crowd(env)
        wall = time.perf_counter() - t0
        r2 = _reads(env)
        keys = {k for k in server._RESULTS if not (isinstance(k, tuple) and k and k[0] in ("ws_gen", "!fail"))}
        stop.set()
        th.join(5)
        lat = [g[1] for g in got if g[0] == 200]
        assert [g[0] for g in got].count(200) == N, sorted({str(g[0]) for g in got})
        bodies = {}
        for i, g in enumerate(got):
            bodies.setdefault(OPTS[i % len(OPTS)], set()).add(_norm(g[2]))
        assert all(len(v) == 1 for v in bodies.values())       # one answer per option set across the crowd
        out[name] = {"p50_s": _pct(lat, .5), "p95_s": _pct(lat, .95), "max_s": round(max(lat), 4), "wall_s": round(wall, 3),
                     "sports_reads_before_crowd": r1 - r0, "sports_reads_in_crowd": r2 - r1,
                     "boot_stages": workspace_api.AUTOBUILD_WARM["boot_stages"]}
        return {k: next(iter(v)) for k, v in bodies.items()}, keys, r2 - r0

    main, main_keys, main_reads = run("main", "0", False)
    assert out["main"]["sports_reads_in_crowd"] == 3                         # one table build, paid inside the crowd's requests
    assert out["main"]["max_s"] >= 3 * DELAY

    after, after_keys, after_reads = run("after", "1", True)
    assert out["after"]["sports_reads_before_crowd"] == 3 and out["after"]["sports_reads_in_crowd"] == 0
    assert after == main                                                     # the same slips for the same options
    # nothing kept that main's own first build does not keep, but the NBA / NFL / LoL boards members read anyway (warmed since 2026-12-17)
    assert {k for k in after_keys if k[0] not in ("ws_sports", "ws_lol")} <= main_keys
    # latencies are printed / written (LOAD700_OUT), not asserted: the read counts above hold on any runner

    during, _, during_reads = run("during", "1", False)
    assert during_reads == 3                                                 # the warm's build is the only table build
    assert during == main

    if os.environ.get("LOAD700_OUT"):
        with open(os.environ["LOAD700_OUT"], "w", encoding="utf-8") as f:
            json.dump(out, f, indent=1)
    print(json.dumps(out, indent=1))
