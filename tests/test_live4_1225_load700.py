"""live4-1225: 700 members with a few CS2 cards open when those lines move (from the independent check, Dec 25, 2026). The server reads the past
games of three players at a time and answers the others "busy": each page asks again by itself, and nobody is left without them."""
import json
import os
import subprocess
import sys
import time
import warnings
from pathlib import Path

import pytest

import tests.test_live3_1225_load700 as L

ROOT, MEMBERS, PROCS = L.ROOT, L.MEMBERS, 3
EXTRA = r'''
import player_research
real_for, RS, FAIL, asked = player_research.for_line, float(os.environ.get("CHK_RESEARCH_S", "0")), [0.0], [0, 0]
def for_line(srv, source):
    asked[0] += 1
    end = time.thread_time() + RS
    while time.thread_time() < end: pass
    return real_for(srv, source)
player_research.for_line = for_line
class S(ThreadingHTTPServer):
    daemon_threads, request_queue_size = True, 2048
class H(server.Handler):
    def do_GET(self):
        if self.path.startswith("/__fail"):
            FAIL[0] = time.time() + float(self.path.split("=")[1])
            return self.send(200, {"ok": True})
        if self.path.startswith("/__move"):
            return self.send(200, {"moved": number() if "all" in self.path else move(int(self.path.split("=")[1]))})
        if self.path == "/__s":
            t = os.times()
            rss = int(open("/proc/self/statm").read().split()[1]) * 4096 / 1e6 if os.path.exists("/proc/self/statm") else 0
            return self.send(200, {"cpu": t.user + t.system, "rss": rss, "made": made[0], "research": asked[0], "live": live_lines.state()})
        return super().do_GET()
s = S(("127.0.0.1", int(sys.argv[2])), H)
print("port", s.server_address[1], flush=True); s.serve_forever()
'''
NBA = L.SERVER.split("class S(ThreadingHTTPServer)")[0].replace("made[0] += 1", "made[0] += 1\n    if time.time() < FAIL[0]: return 503, {'error': 'busy'}") + "move = lambda n: 0\n" + EXTRA
CS2 = r'''
import json, os, random, sys, tempfile, threading, time
sys.path.insert(0, sys.argv[1])
os.environ.update(CS2_DATA_DIR=tempfile.mkdtemp(), SCOUT_UPGRADE="1", SCOUT_UI_V3="1", SPORTS_UI="1", SCOUT_WORKSPACE_V2="1", SCOUT_BOARD_H2H="1", SCOUT_FAST_PAGES="1")
from pathlib import Path
from datetime import datetime, timedelta, timezone
from http.server import ThreadingHTTPServer
import server, whop_auth, workspace_api, live_lines
from tests.workspace_fixture import Fixture, iso, row
whop_auth.enabled = lambda: True
whop_auth.session = lambda v: {"user": v[5:], "name": "T", "ok": True} if v and v.startswith("good-") else None
fx = Fixture(Path(os.environ["CS2_DATA_DIR"]))
start, lock, rng = iso(datetime.now(timezone.utc) + timedelta(hours=5)), threading.Lock(), random.Random(4)
N = int(os.environ.get("CHK_ROWS", "1400"))
fx.rows = [row(f"11111111-0000-4000-8000-{i:012d}", "underdog", f"p{i}", f"T{i // 5}", f"T{(i // 5) ^ 1}", 30.5 + i % 9, "More" if i % 2 else "Less", 0.55 + (i % 9) / 100, 900 + i // 10, start) for i in range(N // 2)] + \
          [row(f"pp:{8000 + i}", "prizepicks", f"p{i}", f"T{i // 5}", f"T{(i // 5) ^ 1}", 31.5 + i % 7, "Less" if i % 2 else "More", 0.55 + (i % 7) / 100, 900 + i // 10, start) for i in range(N // 2)]
fx.install(setattr)
SER = {}
def history(srv, x, full=False, peek=False, warm_age=None):
    end = time.thread_time() + .0005
    while time.thread_time() < end: pass
    if not full: return None
    s = SER.setdefault(x["nick"], [{"date": "2026-%02d-%02d" % (12 - d // 25, 25 - d % 25), "opponent": f"O{d % 9}", "value": 20 + (d * 7 + len(x["nick"])) % 23, "maps": ["A", "B"], "values": [10, 10]} for d in range(60)])
    return {"ser": s, "mids": ["m%d" % d for d in range(60)], "oids": [d % 9 for d in range(60)], "stats": None}
workspace_api._history = history
made, real = [0], workspace_api._line_body
def body(*a, **k):
    made[0] += 1
    if time.time() < FAIL[0]: return 503, {"error": "busy"}
    end = time.thread_time() + float(sys.argv[3])
    while time.thread_time() < end: pass
    return real(*a, **k)
workspace_api._line_body = body
def shift(which):
    with lock:
        rows = [dict(r) for r in fx.rows]
        for i in which:
            r = rows[i]; r["line"] += 1; r["graded_line"] = r["line"]; r["updated_at"] = iso(datetime.now(timezone.utc))
        fx.rows = rows; fx.updated = time.time()
    return len(which)
move = lambda n: shift(range(n))
def number():
    """a regrade: every chance on the board is a little different, no line moved"""
    with lock:
        rows = [dict(r) for r in fx.rows]
        for r in rows:
            r["p"] = round(r["p"] + .004, 4); r["model_outcomes"] = {"over": r["p"], "under": round(1 - r["p"], 4), "push": 0.0}
        fx.rows = rows; fx.updated = time.time()
    return len(rows)
def usual():
    while True:
        time.sleep(15); shift(rng.sample(range(100, N), 4))
threading.Thread(target=usual, daemon=True).start()
''' + EXTRA


class Cs2(L.Site):
    def __init__(self, cost, on=True):
        self.cost, self.sports = cost, None
        env = {k: v for k, v in os.environ.items() if not k.startswith(("SPORTS_", "RENDER", "RAILWAY"))}
        self.env, self.port = {**env, "SCOUT_LIVE_LINES": "1" if on else "0"}, 0
        self.log = open(os.path.join(os.environ.get("TMPDIR") or os.environ.get("TEMP") or "/tmp", "chk4_server.txt"), "w")
        self.up()

    def up(self):
        self.web = subprocess.Popen([sys.executable, "-c", CS2, str(ROOT), str(self.port), str(self.cost)], stdout=subprocess.PIPE, stderr=self.log, text=True, cwd=ROOT, env=self.env)
        self.port = int(next(x for x in self.web.stdout if x.startswith("port ")).split()[1])

    def close(self):
        self.web.kill()
        self.web.wait()
        self.log.close()


def crowd(tmp, sport, cost, cards=5, how="lines", fail=0, quiet=15, after=60, research=.05, on=True):
    os.environ["CHK_RESEARCH_S"] = str(research)
    was, L.SERVER, L.CARDS = (L.SERVER, L.CARDS), NBA, cards
    site = None
    try:
        site = Cs2(cost, on) if sport == "cs2" else L.Site(True, .4, cost)
        url = f"/api/upgrade/board?sport={sport}"
        r, body = site.get(url, **{"Accept-Encoding": "br"})
        assert r.status == 200, (r.status, body[:200])
        recs = json.loads(site.get(url)[1])["records"]
        if sport == "cs2":
            pick = [next(x for x in recs if x["offer"]["offer_id"] == f"11111111-0000-4000-8000-{i:012d}") for i in range(cards)]
            end = time.time() + 60
            while time.time() < end and not json.loads(site.get("/api/upgrade/hits")[1]).get("complete"):
                time.sleep(1)
        else:
            by = {}
            for x in recs:
                by.setdefault(x["player"]["name"], []).append(x)
            pick = [v[0] for _, v in sorted(by.items(), key=lambda kv: int(kv[0].split()[1]))[:cards]]
        want = [{"book": x["offer"]["platform"], "id": x["offer"]["offer_id"], "rev": x["offer"]["revision"],
                 "prop": "|".join([x["event"]["id"], x["player"]["key"], x["market"]["stat"], x["market"]["period"]])} for x in pick]
        for w in want:
            assert site.get(f"/api/upgrade/line?sport={sport}&book={w['book']}&id={w['id']}")[0].status == 200
        etag = site.get(url, **{"Accept-Encoding": "br"})[0].headers["ETag"]
        t0, end = time.time() + 6, quiet + after
        plan = Path(tmp) / "plan.json"
        plan.write_text(json.dumps({"port": site.port, "cards": want, "etag": etag, "t0": t0, "end": end, "move": quiet, "sport": sport, "members": MEMBERS, "procs": PROCS,
                                    "poll": 60 if sport == "cs2" else 120, "on": on, "line_ms": (max(2, cards * .1) if sport == "cs2" else 2) if how == "lines" else 30}))
        ps = [subprocess.Popen([sys.executable, "-c", f"import sys;sys.path.insert(0,{str(ROOT)!r});from tests.live4_members import main;main({str(plan)!r},{k})"],
                               stdout=subprocess.PIPE, text=True, cwd=ROOT) for k in range(PROCS)]
        time.sleep(max(0, t0 + quiet - time.time()))
        a = site.state()
        if fail:
            site.get(f"/__fail?s={fail}")
        if sport == "cs2":
            site.get(f"/__move?n={cards}" if how == "lines" else "/__move?all=1")
        else:
            site.regrade(.6123, how)
        time.sleep(max(0, t0 + end - time.time()))
        rows, ends = [], []
        for p in ps:
            got = json.loads(p.communicate(timeout=end + 120)[0].splitlines()[-1])
            rows, ends = rows + got["rows"], ends + got["ends"]
        b = site.state()
        waits = sorted(e[2] - e[1] for e in ends if e[1] != "state")
        state = [e for e in ends if e[1] == "state"]
        at = lambda x: round(waits[min(len(waits) - 1, int(len(waits) * x))], 2) if waits else None      # noqa: E731
        late = [r for r in rows if r[1] >= quiet]
        out = {"sport": sport, "card s": cost, "research s": research, "how": how, "fail s": fail, "on": on, "cards": cards, "board rows": len(recs),
               "quiet": L.table([r for r in rows if r[1] < quiet]), "after": L.table(late), "server s": round(b["cpu"] - a["cpu"], 1),
               "documents made": b["made"] - a["made"], "research made": b["research"] - a["research"], "rss": [round(a["rss"]), round(b["rss"])],
               "news to new card s (p50 p95 max)": [at(.5), at(.95), at(1)], "members": len(state), "with the new card": sum(e[2] for e in state),
               "without research at the end": sum(e[3] is False for e in state), "still waiting": sum(e[4] for e in state),
               "journal": {k: b["live"].get(k) for k in ("versions", "steps", "big", "delta", "full", "errors", "odd")}}
        if fail:
            sec = lambda x, y: L.table([r for r in rows if quiet + x <= r[1] < quiet + y and r[0] == "line"]).get("line")      # noqa: E731
            out["line while it fails"], out["line after"] = sec(0, fail), sec(fail, after)
        warnings.warn("LOAD " + json.dumps(out), stacklevel=2)
        return out
    finally:
        L.SERVER, L.CARDS = was
        if site:
            site.close()


def sound(got, kinds=("stamp", "changes", "line", "board", "books", "hits")):
    for k in kinds:
        for part in (got["quiet"], got["after"]):
            if k in part:
                assert not part[k]["bad"] and part[k]["max"] < 15000, (k, got)
    assert got["with the new card"] == got["members"] == MEMBERS, got


@pytest.mark.parametrize("cards,cost", [(5, .02), (5, .05), (40, .02), (40, .05)])
def test_every_member_gets_the_past_games_of_a_moved_line(tmp_path, cards, cost):
    pytest.importorskip("brotli")
    got = crowd(tmp_path, "cs2", cost, cards=cards, research=.05, after=80)
    sound(got)
    assert got["without research at the end"] == 0, got


def test_very_many_moved_lines_lose_no_card(tmp_path):
    """350 CS2 lines in one step: the extreme"""
    pytest.importorskip("brotli")
    got = crowd(tmp_path, "cs2", .02, cards=350, research=.02, after=100)
    sound(got)
    assert got["after"]["line"]["p95"] < 5000, got
