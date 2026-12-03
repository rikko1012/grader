"""dota-ud-1203: 700 members at once on the Dota board and Dota line cards (Underdog and PrizePicks rows) through the real
server.Handler, in three feed situations: PrizePicks stale + Underdog current, PrizePicks down + Underdog current, PrizePicks
current + Underdog failing, PrizePicks down + Underdog failing (its last good board kept). The shared board is expired every 0.1 s (a rebuild on almost every wave). No 5xx, no member waits on
Underdog, at most ONE Underdog read per refresh window, and the PrizePicks snapshot read stays shared. Fixtures only (no network)."""
import http.client
import json
import threading
import time
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timezone, timedelta

import pytest

import dota_history
import dota_underdog as du
import server
import whop_auth
import workspace_api
import workspace_dota as wd
from tests.test_workspace_all_sports import env, API  # noqa: F401
from tests.test_workspace_dota import feed
from tests.test_workspace_dota_ud import shifted


@pytest.fixture
def big_queue(monkeypatch):
    from http.server import ThreadingHTTPServer
    monkeypatch.setattr(ThreadingHTTPServer, "request_queue_size", 2048)


def _get(port, path, user="owner"):
    c = http.client.HTTPConnection("127.0.0.1", port, timeout=60)
    c.request("GET", API + path, headers={"Cookie": f"{whop_auth.COOKIE}=good-{user}"})
    r = c.getresponse()
    body = r.read()
    c.close()
    return r.status, body


def test_700_members_on_the_dota_board_with_underdog(big_queue, env, monkeypatch):
    monkeypatch.setenv("SCOUT_DOTA_ENABLED", "1")
    monkeypatch.delenv("SCOUT_DOTA_UD", raising=False)
    lock = threading.Lock()
    box = {"pp": "stale", "pp_reads": 0, "ud_reads": 0, "ud_fail": False, "hist_reads": 0}
    ud_gate, hist_gate = threading.Event(), threading.Event()     # open: reads finish; cleared: Underdog / its history hang
    ud_gate.set(); hist_gate.set()
    doc = feed()
    good = shifted()

    def board(max_age=0):
        with lock:
            box["pp_reads"] += 1
        time.sleep(0.02)                                    # a real round trip: concurrent members must share it
        if box["pp"] == "down":
            raise OSError("database unavailable")
        age = 45 if box["pp"] == "stale" else 5
        return json.loads(json.dumps(doc)), (datetime.now(timezone.utc) - timedelta(minutes=age)).isoformat()

    def read(records):
        if "Player" not in {r["player"]["name"] for r in records}:   # the Underdog kills names (the PrizePicks fixture is 'Player')
            with lock:
                box["hist_reads"] += 1
            hist_gate.wait(60)
        if box["pp"] == "down":
            raise OSError("database unavailable")
        return {}

    def fetch():
        with lock:
            box["ud_reads"] += 1
        time.sleep(0.3)                                     # slow Underdog: nobody may wait for it
        ud_gate.wait(60)
        if box["ud_fail"]:
            raise OSError("underdog unavailable")
        return good
    monkeypatch.setattr(dota_history, "board", board)
    monkeypatch.setattr(dota_history, "read", read)
    monkeypatch.setattr(du, "_fetch", fetch)
    wd.reset()
    # the first read after a restart: the board answers at once with PrizePicks only and starts ONE background Underdog read
    t0 = time.time()
    st, body = _get(env.port, "board?sport=dota")
    assert st == 200 and time.time() - t0 < 0.3 + 5
    first = json.loads(body)
    assert first["feeds"]["underdog"]["state"] == "loading" and {r["offer"]["platform"] for r in first["records"]} == {"prizepicks"}
    for t in threading.enumerate():
        if t.name.startswith("dota-underdog"):
            t.join(10)
    assert box["ud_reads"] == 1 and du._B["body"] is not None
    server._RESULTS.clear()

    def ids():
        st_, b_ = _get(env.port, "board?sport=dota")
        assert st_ == 200, b_[:200]
        recs = json.loads(b_)["records"]
        return ({p: next((r["offer"]["offer_id"] for r in recs if r["offer"]["platform"] == p), None) for p in ("prizepicks", "underdog")},
                json.loads(b_))

    def join_bg():
        for t in threading.enumerate():
            if t.name.startswith("dota-underdog"):
                t.join(10)

    def phase(name, pp, ud_fail, ud_due, hist_due=False):
        box.update(pp=pp, ud_fail=ud_fail)
        server._RESULTS.clear()
        got, doc_ = ids()
        join_bg()
        if ud_due:                                          # Underdog's 5-minute refresh is due during this wave
            du._B["at"] = du._B["tried"] = time.time() - du.REFRESH - 1
        if hist_due:                                        # and / or its DLTV history read is due
            wd._UD_HIST.update(at=0.0, failed=0.0)
        box.update(pp_reads=0, ud_reads=0, hist_reads=0)
        # review dota-ud-1203: the due reads HANG until after the wave. The request that starts them, and every member after it,
        # must answer from memory; a build that waited on Underdog or on the history read would take the gates' 60 s.
        ud_gate.clear(); hist_gate.clear()
        server._RESULTS.clear()
        t0 = time.time()
        st0, _b0 = _get(env.port, "board?sport=dota")
        first_s = time.time() - t0
        assert st0 == 200 and first_s < 2, (st0, first_s)
        paths = ["board?sport=dota"] + [f"line?sport=dota&book={p}&id={i}" for p, i in got.items() if i]
        stop = threading.Event()

        def swing():
            while not stop.is_set():
                server._RESULTS.clear()                     # expire the shared board, as its 60 s TTL would
                time.sleep(0.1)
        sw = threading.Thread(target=swing, daemon=True)

        def member(i):
            out = []
            h = http.client.HTTPConnection("127.0.0.1", env.port, timeout=120)
            cookie = {"Cookie": f"{whop_auth.COOKIE}=good-m{i}", "Accept-Encoding": "gzip"}
            try:
                for p in paths:
                    h.request("GET", API + p, headers=cookie)
                    x = h.getresponse(); x.read(); out.append(x.status)
            finally:
                h.close()
            return out
        t1 = time.time()
        sw.start()
        codes = []
        try:
            with ThreadPoolExecutor(max_workers=700) as ex:
                for out in ex.map(member, range(700)):
                    codes.extend(out)
        finally:
            stop.set()
            sw.join(5)
            ud_gate.set(); hist_gate.set()                  # the hung reads finish only now, after every member has its answer
        took = time.time() - t1
        join_bg()
        swings = max(1, round(took / 0.1))
        print(f"\nload700 dota {name}:", {k: codes.count(k) for k in set(codes)}, "pp reads", box["pp_reads"],
              "ud reads", box["ud_reads"], "history reads", box["hist_reads"], "first %.2fs" % first_s, "took %.1fs" % took)
        assert codes and set(codes) == {200}, {k: codes.count(k) for k in set(codes)}
        assert box["ud_reads"] == (1 if ud_due else 0), box["ud_reads"]       # one Underdog read per refresh window, never more
        assert box["hist_reads"] == (1 if hist_due else 0), box["hist_reads"] # one history read; a failed one not retried per build
        assert box["pp_reads"] <= 3 * swings + 4, (box["pp_reads"], took)      # shared rebuilds, never one per member
        assert took < 55, took                             # under the hung reads' 60 s: nobody waited for them
        return got, doc_

    got, doc_ = phase("pp stale + ud ok", "stale", False, False, hist_due=True)
    assert got["underdog"] and got["prizepicks"]
    assert doc_["feeds"]["prizepicks"]["state"] == "stale" and doc_["feeds"]["underdog"]["state"] == "ok"
    got, doc_ = phase("pp down + ud ok", "down", False, False, hist_due=True)
    assert got["underdog"] and not got["prizepicks"] and doc_["feeds"]["prizepicks"]["state"] == "failed"
    got, doc_ = phase("pp ok + ud failing", "ok", True, True)
    assert got["underdog"] and got["prizepicks"]                       # the last good Underdog board is kept
    assert doc_["feeds"]["prizepicks"]["state"] == "ok"
    assert du._B["error"]                                              # the due read ran once and failed
    got, doc_ = phase("pp down + ud failing", "down", True, True)
    assert got["underdog"] and not got["prizepicks"]                   # Underdog's last good board still shows
    assert doc_["feeds"]["prizepicks"]["state"] == "failed" and doc_["feeds"]["underdog"]["state"] == "ok"
    workspace_api.reset()
