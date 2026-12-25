"""live3-1225: 700 members with a card open, through the real code from the sports service's board to the card's document: the small questions of the
live lines, a regrade that moves the number on every open card at once, and a restart where everybody comes back. SCOUT_LIVE_LINES on and off.

Three kinds of processes: a stand-in for the sports service (one full NBA slate, a player file for each card), the web server (server.Handler) and
the members (tests/live3_members.py: what the page does, with its own waits). Everything is on this computer; nothing leaves it."""
import http.client
import json
import os
import subprocess
import sys
import time
import warnings
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parent.parent
MEMBERS, CARDS, PROCS, MARKETS = int(os.environ.get("LIVE3_MEMBERS", 700)), 350, 3, int(os.environ.get("LIVE3_MARKETS", 2500))
COST_S = .02              # processor time of one card's document, on top of the stand-in's own (card_ready's 240 cards took 13 s in 45: about 50 ms with all parts)
SPORTS = r'''
import json, random, sys, threading, time
sys.path.insert(0, sys.argv[1])
from datetime import datetime, timezone
from tests.workspace_other_fixture import Sports, big_nba_board, games, player, iso
N, SHARE, CARDS = int(sys.argv[2]), float(sys.argv[3]), int(sys.argv[4])
s, rng, lock = Sports(), random.Random(1), threading.RLock()
s.boards["nba"] = big_nba_board(N)
file, card = games("points", [15 + i * 7 % 12 for i in range(60)]), player("G")
real = s.route
def route(path, q):
    if path == "/api/sports/history" and ":b" in q.get("id", ""): return file
    if path == "/api/sports/player" and ":b" in q.get("id", ""): return card
    with lock: return json.loads(json.dumps(real(path, q))) if path == "/api/sports/board" else real(path, q)
s.route = route
def grade(which, by):
    doc = s.boards["nba"][0]
    for i in which:
        for q in doc["markets"][i]["q"]:
            f = doc["fc"][q["f"]]
            f["po"] = round(by if by > .1 else f["po"] + by, 4); f["pu"] = round(1 - f["po"], 4); f["mu"] = round(f["mu"] + .1, 2)
def move(n, by):
    doc = s.boards["nba"][0]
    for i in range(n):
        for q in doc["markets"][i]["q"]:
            q["l"] += 1; q["r"] = q["r"].replace(":r1:", ":r2:"); doc["fc"][q["f"]]["ln"] = q["l"]
    grade(range(n), by)
def tick():
    while True:
        time.sleep(15)
        with lock:
            doc, now = s.boards["nba"][0], iso(datetime.now(timezone.utc))
            doc["as_of"] = doc["built_at"] = now
            for m in doc["markets"]:
                for q in m["q"]: q["t"] = now
            grade(rng.sample(range(CARDS, N), 40), rng.choice((.001, -.001)))
threading.Thread(target=tick, daemon=True).start()
print(s.base, flush=True)
for line in sys.stdin:
    how, by = line.split()
    with lock: move(CARDS, float(by)) if how == "lines" else grade(range(int(N * SHARE)), float(by))
    print("done", flush=True)
'''
SERVER = r'''
import json, os, sys, tempfile, threading, time
sys.path.insert(0, sys.argv[1])
os.environ.update(CS2_DATA_DIR=tempfile.mkdtemp(), SCOUT_UPGRADE="1", SCOUT_UI_V3="1", SPORTS_UI="1", SCOUT_WORKSPACE_V2="1", SCOUT_BOARD_H2H="1", SCOUT_MARKET_EDGE="1", SCOUT_FAST_PAGES="1")
from pathlib import Path
from http.server import ThreadingHTTPServer
import server, whop_auth, workspace_api, workspace_sports, live_lines
from tests.workspace_fixture import Fixture
whop_auth.enabled = lambda: True
whop_auth.session = lambda v: {"user": v[5:], "name": "T", "ok": True} if v and v.startswith("good-") else None
Fixture(Path(os.environ["CS2_DATA_DIR"])).install(setattr)
made, real = [0], workspace_sports.line_doc
def line_doc(*a, **k):
    made[0] += 1
    end = time.thread_time() + float(sys.argv[3])              # the stand-in's player files are small: what a real card costs is put on top
    while time.thread_time() < end: pass
    return real(*a, **k)
workspace_sports.line_doc = line_doc
class S(ThreadingHTTPServer):
    daemon_threads, request_queue_size = True, 2048            # as server.py's own
class H(server.Handler):
    def do_GET(self):
        if self.path == "/__s":
            t = os.times()
            rss = int(open("/proc/self/statm").read().split()[1]) * 4096 / 1e6 if os.path.exists("/proc/self/statm") else 0
            return self.send(200, {"cpu": t.user + t.system, "rss": rss, "made": made[0], "live": live_lines.state()})
        return super().do_GET()
s = S(("127.0.0.1", int(sys.argv[2])), H)
print("port", s.server_address[1], flush=True); s.serve_forever()
'''
BOARD = "/api/upgrade/board?sport=nba"


class Site:
    def __init__(self, on, share, cost=COST_S):
        self.cost = cost
        env = {k: v for k, v in os.environ.items() if not k.startswith(("SPORTS_", "RENDER", "RAILWAY"))}
        self.sports = subprocess.Popen([sys.executable, "-c", SPORTS, str(ROOT), str(MARKETS), str(share), str(CARDS)], stdin=subprocess.PIPE, stdout=subprocess.PIPE, text=True, cwd=ROOT, env=env)
        base = self.sports.stdout.readline().strip()
        self.env = {**env, "SCOUT_LIVE_LINES": "1" if on else "0", "SPORTS_API": "1", "SPORTS_API_MODE": "service", "SPORTS_TOKEN_SECRET": "w" * 40, "SPORTS_API_BASE": base}
        self.port, self.log = 0, open(os.path.join(os.environ.get("TMPDIR") or os.environ.get("TEMP") or "/tmp", "live3_server.txt"), "w")
        self.up()

    def up(self):
        self.web = subprocess.Popen([sys.executable, "-c", SERVER, str(ROOT), str(self.port), str(self.cost)], stdout=subprocess.PIPE, stderr=self.log, text=True, cwd=ROOT, env=self.env)
        self.port = int(next(x for x in self.web.stdout if x.startswith("port ")).split()[1])

    def get(self, path, timeout=60, **head):
        import whop_auth
        c = http.client.HTTPConnection("127.0.0.1", self.port, timeout=timeout)
        try:
            c.request("GET", path, headers={"Cookie": whop_auth.COOKIE + "=good-u1", **head})
            r = c.getresponse()
            return r, r.read()
        finally:
            c.close()

    def state(self):
        return json.loads(self.get("/__s")[1])

    def regrade(self, chance, how="numbers"):
        self.sports.stdin.write(f"{how} {chance}\n")
        self.sports.stdin.flush()
        assert self.sports.stdout.readline().strip() == "done"

    def restart(self, away):
        self.web.kill()
        self.web.wait()
        time.sleep(away)
        self.up()

    def close(self):
        for p in (self.web, self.sports):
            p.kill()
            p.wait()
        self.log.close()


def table(rows):
    """{kind: how many, p50 / p95 / max in ms, KB sent, answers that were no 200 / 304}"""
    out = {}
    for kind in sorted({r[0] for r in rows}):
        ms = sorted(r[2] * 1000 for r in rows if r[0] == kind and r[3] in (200, 304))
        bad = [r[3] for r in rows if r[0] == kind and r[3] not in (200, 304)]
        at = sorted(r[1] for r in rows if r[0] == kind)
        most = max((sum(1 for y in at if x <= y < x + 1) for x in at[::max(1, len(at) // 200)]), default=0)
        out[kind] = {"n": len(ms) + len(bad), "p50": ms and round(ms[len(ms) // 2]), "p95": ms and round(ms[int(len(ms) * .95)]), "max": ms and round(ms[-1]),
                     "most in a second": most, "MB": round(sum(r[4] for r in rows if r[0] == kind) / 1e6, 1), "bad": {str(b): bad.count(b) for b in set(bad)}}
    return out


def run(on, spread=30, cost=COST_S, share=.4, restart=True, tmp=None, quiet=20, regrade=80, back=50, how="numbers"):
    """-> what 700 members saw in three windows: nothing new but the usual few numbers, a regrade of `share` of the board (seen by the pages up to half a minute later; every open card is
    in it), and after a restart."""
    site = Site(on, share, cost)
    try:
        r, body = site.get(BOARD, **{"Accept-Encoding": "br"})
        assert r.status == 200, (r.status, body[:200])
        kb = len(body) / 1000
        plain = json.loads(site.get(BOARD)[1])["records"]
        by = {}
        for x in plain:
            by.setdefault(x["player"]["name"], []).append(x)
        cards = [v[0] for _, v in sorted(by.items(), key=lambda kv: int(kv[0].split()[1]))[:CARDS]]                         # the first players: all inside the regraded share
        assert len(cards) == min(CARDS, MARKETS)
        want = [{"line": f"/api/upgrade/line?sport=nba&book={x['offer']['platform']}&id={x['offer']['offer_id']}", "rev": x["offer"]["revision"],
                 "prop": "|".join([x["event"]["id"], x["player"]["key"], x["market"]["stat"], x["market"]["period"]])} for x in cards]
        for w in want:                                                                # the cards are open: read once before
            assert site.get(w["line"])[0].status == 200
        etag = site.get(BOARD, **{"Accept-Encoding": "br"})[0].headers["ETag"]
        t0, new = time.time() + 6, .6123
        end = quiet + regrade + (back if restart else 0)
        plan = Path(tmp) / f"plan-{on}-{spread}.json"
        plan.write_text(json.dumps({"port": site.port, "cards": want, "etag": etag, "t0": t0, "end": end, "on": on, "what": how, "spread": spread, "regrade": quiet, "new": new,
                                    "members": MEMBERS, "procs": PROCS}))
        crowd = [subprocess.Popen([sys.executable, "-c", f"import sys;sys.path.insert(0,{str(ROOT)!r});from tests.live3_members import main;main({str(plan)!r},{k})"],
                                  stdout=subprocess.PIPE, text=True, cwd=ROOT) for k in range(PROCS)]
        until = lambda s: time.sleep(max(0, t0 + s - time.time()))                    # noqa: E731
        until(0)
        a = site.state()
        until(quiet)
        b = site.state()
        site.regrade(new, how)
        until(quiet + regrade)
        c = site.state()
        down = [quiet + regrade, 0]
        if restart:
            site.restart(3)
            down[1] = time.time() - t0
        rows, seen = [], []
        for p in crowd:
            got = json.loads(p.communicate(timeout=end + 120)[0].splitlines()[-1])
            rows += got["rows"]
            seen += got["seen"]
        d = site.state()
        cut = quiet + regrade
        out = {"on": on, "what": how, "spread": spread, "card s": cost, "board rows": len(plain), "board KB (br)": round(kb),
               "quiet": {**table([r for r in rows if r[1] < quiet]), "server s": round(b["cpu"] - a["cpu"], 1)},
               "regrade": {**table([r for r in rows if quiet <= r[1] < cut]), "server s": round(c["cpu"] - b["cpu"], 1), "documents made": c["made"] - b["made"],
                           "cards that say it": len(seen), "after s": [round(sorted(seen)[int(len(seen) * x)] - quiet, 1) for x in (0, .5, .95)] + [round(max(seen) - quiet, 1)] if seen else None},
               "rss MB": [round(x["rss"]) for x in (a, b, c, d)], "journal": {k: c["live"].get(k) for k in ("versions", "steps", "big", "delta", "full", "errors", "odd")}}
        if restart:
            after = [r for r in rows if r[1] >= down[1]]
            first = {}
            for r in sorted(after, key=lambda r: r[1]):
                if r[3] in (200, 304):
                    first.setdefault(r[5], r[1] + r[2] - down[1])
            f = sorted(first.values())
            out["restart"] = {**table(after), "away s": round(down[1] - down[0], 1), "members back": len(f), "back after s": [round(f[len(f) // 2], 1), round(f[int(len(f) * .95)], 1), round(f[-1], 1)] if f else None,
                              "lost while away": sum(1 for r in rows if cut <= r[1] < down[1] and r[3] not in (200, 304)), "server s": round(d["cpu"], 1)}
        return out
    finally:
        site.close()


def show(got):
    warnings.warn("LOAD " + json.dumps(got), stacklevel=2)          # pytest prints these of a test that passed, too


def fine(part, back=False):
    """No answer lost, and nobody waits long. back: the server makes past games for three members at a time (workspace_api._RESEARCH_READERS) and
    tells the others at once that it is busy (503). A few may hear it just after a restart, when nothing is kept (their cards offer to try again),
    and when a regraded card reads its old research a second time (what it shows stays)."""
    few = lambda k, v: back and k == "research" and set(v["bad"]) <= {"503"} and v["bad"].get("503", 0) <= max(10, v["n"] // 10)      # noqa: E731
    return all((not v["bad"] or few(k, v)) and v["max"] < 15000 for k, v in part.items() if isinstance(v, dict))


def test_live_lines_on(tmp_path):
    pytest.importorskip("brotli")
    got = run(True, tmp=tmp_path)
    show(got)
    assert got["quiet"]["stamp"]["p95"] < 1000 and fine(got["quiet"]), got
    assert got["regrade"]["cards that say it"] == MEMBERS and fine(got["regrade"], True) and got["regrade"]["line"]["p95"] < 5000, got
    assert got["restart"]["members back"] == MEMBERS and fine(got["restart"], True), got


def test_live_lines_off(tmp_path):
    pytest.importorskip("brotli")
    got = run(False, tmp=tmp_path)
    show(got)
    assert fine(got["quiet"]) and fine(got["regrade"]) and fine(got["restart"], True) and "stamp" not in got["quiet"], got


def test_a_regrade_of_the_whole_board(tmp_path):
    """More than the small answers carry: every page takes the board at its own timed read, spread over two minutes."""
    pytest.importorskip("brotli")
    got = run(True, share=1.0, restart=False, tmp=tmp_path)
    show(got)
    assert fine(got["regrade"]), got


def test_what_it_was_without_a_moment_of_their_own(tmp_path):
    """The same regrade when every open card reads at once, as before live3-1225: shown for comparison, nothing is asked of it but that it ends."""
    pytest.importorskip("brotli")
    got = run(True, spread=0, restart=False, tmp=tmp_path)
    show(got)
    assert got["regrade"]["line"]["n"], got


@pytest.mark.parametrize("spread", [60, 2])
def test_the_line_of_every_open_card_moves_at_once(tmp_path, spread):
    """350 markets move their line in one step. 60: the page gives that many cards up to a minute between them (upgrade-hub.js lineMoment);
    2: what a single moved line gets, for comparison. A moved line's past games are new for the server too."""
    pytest.importorskip("brotli")
    got = run(True, spread=spread, restart=False, how="lines", regrade=110, tmp=tmp_path)
    show(got)
    assert got["regrade"]["line"]["n"], got
    if spread == 60:
        assert got["regrade"]["cards that say it"] == MEMBERS and got["regrade"]["line"]["p95"] < 5000 and not got["regrade"]["line"]["bad"], got
