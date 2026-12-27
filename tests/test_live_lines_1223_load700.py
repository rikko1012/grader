"""live-1223: 700 open pages ask one web server for 20 seconds while a full-size NBA board (7,900 lines, 20 MB) changes under them."""
import http.client
import json
import os
import random
import re
import subprocess
import sys
import threading
import time
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parent.parent
PAGES, SECONDS, NEW_S = 700, 20, 5            # a new board every 5 s: three times as often as the live site makes one
CHILD = r'''
import json, os, random, sys, tempfile, threading, time
sys.path.insert(0, sys.argv[1])
os.environ.update(CS2_DATA_DIR=tempfile.mkdtemp(), SCOUT_UPGRADE="1", SCOUT_UI_V3="1", SCOUT_CARDS_READY="0")
from http.server import ThreadingHTTPServer
import server, whop_auth, workspace_api as wa, live_lines as ll
from tests.test_live_lines_1223 import row, stamp, dump, HEAD
whop_auth.enabled = lambda: True
whop_auth.session = lambda v: {"user": v[5:], "name": "T", "ok": True} if v and v.startswith("good-") else None
whop_auth.cookie_valid = lambda v: bool(v)
wa.access = lambda h, srv, q: {"cs2": True, "nba": True}
rng, clock = random.Random(1), [0]
doc = dict(HEAD, records=[row(rng, i) for i in range(7900)])
for i, r in enumerate(doc["records"]):
    r["history"] = {"note": "x" * 1900}
    if i % 3 == 0: r["scout"].update(stake_basis="board", stake_until=1798013952.5)      # live5-1227: its end moves with every read
BODY = [dump(doc), time.time()]
def board(h, srv, key):
    if time.time() - BODY[1] > float(sys.argv[2]):
        BODY[1] = time.time(); clock[0] += 20
        app = rng.choice(("prizepicks", "underdog", "fanduel"))
        for r in doc["records"]:
            if r["offer"]["platform"] == app:
                r["offer"]["seen_at"] = stamp(clock[0])
                if "stake_until" in r["scout"]: r["scout"]["stake_until"] = 1798013952.5 + clock[0]
        for r in rng.sample(doc["records"], 40): r["offer"]["line"] += 1; r["offer"]["revision"] += "+"
        body = dump(doc)
        ll.note("nba", body, server.compress_br(body, "application/json")[0], order=time.time())     # as workspace_ready.keep tells of each board it keeps
        BODY[0] = body
    h.send_shared(("ws_board", "nba"), 200, BODY[0], keep=60)
wa.get_board = lambda h, srv, q, *a: board(h, srv, "nba")
wa.GET["board"] = wa.get_board
ThreadingHTTPServer.request_queue_size = 2048
class H(server.Handler):
    def do_GET(self):
        if self.path == "/__s":
            t, st = os.times(), open("/proc/self/statm").read().split() if os.path.exists("/proc/self/statm") else [0, 0]
            return self.send(200, {"cpu": t.user + t.system, "rss": int(st[1]) * 4096 / 1e6, "live": ll.state()})
        return super().do_GET()
s = ThreadingHTTPServer(("127.0.0.1", 0), H); s.daemon_threads = True
print(s.server_address[1], flush=True); s.serve_forever()
'''


def measure(new_s=NEW_S, pages=PAGES):
    child = subprocess.Popen([sys.executable, "-c", CHILD, str(ROOT), str(new_s)], stdout=subprocess.PIPE, text=True, cwd=ROOT)
    try:
        port = int(next(x for x in child.stdout if x.strip().isdigit()))
        head = {"Cookie": "", "Accept-Encoding": "identity"}
        import whop_auth
        head["Cookie"] = whop_auth.COOKIE + "=good-u1"

        def get(c, path, **h):
            c.request("GET", path, headers={**head, **h})
            r = c.getresponse()
            return r, r.read()
        one = http.client.HTTPConnection("127.0.0.1", port, timeout=60)
        r, whole = get(one, "/api/upgrade/board?sport=nba", **{"Accept-Encoding": "br"})
        first = re.search("[0-9a-f]{24}", r.headers["ETag"]).group(0)
        t0 = time.time()
        while not json.loads(get(one, "/api/upgrade/live?on=nba")[1])["b"] and time.time() - t0 < 30:
            time.sleep(.1)
        a = json.loads(get(one, "/__s")[1])
        took, sent, bad, every, end, lock = {"stamp": [], "delta": []}, [0], [], [], time.time() + SECONDS, threading.Lock()

        def page(i):
            rng, v, wait = random.Random(i), first, 5
            time.sleep(rng.random() * 5)
            c = http.client.HTTPConnection("127.0.0.1", port, timeout=60)
            while time.time() < end:
                try:
                    t = time.perf_counter()
                    _, b = get(c, "/api/upgrade/live?on=nba")
                    dt, d = time.perf_counter() - t, json.loads(b)
                    now, wait = d["b"]["nba"]["v"], d["every"]
                    with lock:
                        took["stamp"].append(dt)
                        sent[0] += len(b)
                        every.append(wait)
                    if now != v:
                        t = time.perf_counter()
                        r, b = get(c, f"/api/upgrade/live?board=nba&since={v}", **{"Accept-Encoding": "br"})
                        with lock:
                            took["delta"].append(time.perf_counter() - t)
                            sent[0] += len(b)
                            if r.status != 200 or b'"full"' in b[:20]:
                                bad.append(b[:60])
                        v = now
                except Exception as e:                       # noqa: BLE001
                    bad.append(repr(e)[:80])
                    c = http.client.HTTPConnection("127.0.0.1", port, timeout=60)
                time.sleep(wait * (1 + rng.random() * .3))
        ts = [threading.Thread(target=page, args=(i,), daemon=True) for i in range(pages)]
        [t.start() for t in ts]
        peak = a["rss"]
        while time.time() < end:
            time.sleep(1)
            peak = max(peak, json.loads(get(one, "/__s")[1])["rss"])
        z = json.loads(get(one, "/__s")[1])
        mid = lambda x, p: round(sorted(x)[int(len(x) * p)] * 1000, 1) if x else None       # noqa: E731
        live = z["live"]
        return {"stamps": len(took["stamp"]), "stamp ms": [mid(took["stamp"], .5), mid(took["stamp"], .95), mid(took["stamp"], .999)],
                "deltas": len(took["delta"]), "delta ms": [mid(took["delta"], .5), mid(took["delta"], .95), mid(took["delta"], .999)],
                "bad": bad[:3], "n bad": len(bad), "sent MB": round(sent[0] / 1e6, 1), "whole br MB": round(len(whole) / 1e6, 2), "every": sorted(set(every)),
                "cpu s": round(z["cpu"] - a["cpu"], 1), "rss": [round(a["rss"]), round(peak), round(z["rss"])], "steps": live["steps"],
                "compare ms": live["ms"], "held kb": live["boards"]["nba"]["kb"], "answers kb": live["answers_kb"], "versions": live["versions"]}
    finally:
        child.kill()
        child.wait()


def test_700_pages_for_20_seconds():
    pytest.importorskip("brotli")
    got = measure()
    assert not got["n bad"] and got["deltas"] >= PAGES and got["versions"] >= 3, got
    assert got["stamp ms"][1] < 1000 and got["delta ms"][1] < 1500, got
    assert got["held kb"] + got["answers kb"] < 6000 and got["rss"][1] - got["rss"][0] < 400, got
