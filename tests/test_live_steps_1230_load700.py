"""live-1230, the load: 700 members with a card open, through the real code from the feed to the card's document. The same board, the same moves and
the same members twice in one run: once as main's pages read (whole boards on their timer), once with live steps. Nothing leaves this computer.

Processes: a stand-in for the sports service (NBA), the web server (server.Handler with its own warmers) and the members (live_steps_members.py)."""
import http.client
import json
import os
import subprocess
import sys
import tempfile
import time
import warnings
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parent.parent
MEMBERS, PROCS, MARKETS = int(os.environ.get("LIVE_MEMBERS", 700)), 3, int(os.environ.get("LIVE_MARKETS", 2500))
CARDS, POPULAR = 350, 5                                  # different cards open; half of the members have one of the first five open
COST_S = .02                                             # processor time of one card's document, on top of the stand-in's own
PART_S = int(os.environ.get("LIVE_PART_S", 80))
PARTS = ("quiet", "popular", "numbers", "lines")          # ordinary play; the lines of the popular cards move; a regrade: every open card says other numbers; every open card's line moves
SPORTS = r'''
import json, random, re, sys, threading, time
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
            q["l"] += 1; q["r"] = re.sub(r":r(\d+):", lambda m: ":r%d:" % (int(m[1]) + 1), q["r"]); doc["fc"][q["f"]]["ln"] = q["l"]
    grade(range(n), by)
def tick():
    while True:
        time.sleep(15)
        with lock:
            doc, now = s.boards["nba"][0], iso(datetime.now(timezone.utc))
            doc["as_of"] = doc["built_at"] = now
            for m in doc["markets"]:
                for q in m["q"]: q["t"] = now
            grade(rng.sample(range(N), 40), rng.choice((.001, -.001)))
threading.Thread(target=tick, daemon=True).start()
print(s.base, flush=True)
for line in sys.stdin:
    how, by = line.split()
    with lock: move(CARDS if how == "lines" else 5, float(by)) if how in ("lines", "popular") else grade(range(int(N * SHARE)), float(by))
    print("done", flush=True)
'''
NBA = r'''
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
import league_ready, workspace_ready
class S(ThreadingHTTPServer):
    daemon_threads, request_queue_size = True, 2048            # as server.py's own
class H(server.Handler):
    def do_GET(self):
        if self.path.startswith("/__move"):
            return self.send(200, {"moved": move(int(self.path.split("=")[1])) if "=" in self.path else number()})
        if self.path == "/__s":
            t = os.times()
            rss = int(open("/proc/self/statm").read().split()[1]) * 4096 / 1e6 if os.path.exists("/proc/self/statm") else 0
            return self.send(200, {"cpu": t.user + t.system, "rss": rss, "made": made[0], "live": live_lines.state()})
        return super().do_GET()
threading.Thread(target=workspace_ready.warm_forever, args=(server, workspace_api._league_board), daemon=True).start()        # as server.main() starts them
threading.Thread(target=league_ready.warm_forever, args=(server, workspace_api._ready_board, workspace_api._league_snapshot), daemon=True).start()
s = S(("127.0.0.1", int(sys.argv[2])), H)
print("port", s.server_address[1], flush=True); s.serve_forever()
'''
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
import league_ready, workspace_ready
class S(ThreadingHTTPServer):
    daemon_threads, request_queue_size = True, 2048            # as server.py's own
class H(server.Handler):
    def do_GET(self):
        if self.path.startswith("/__move"):
            return self.send(200, {"moved": move(int(self.path.split("=")[1])) if "=" in self.path else number()})
        if self.path == "/__s":
            t = os.times()
            rss = int(open("/proc/self/statm").read().split()[1]) * 4096 / 1e6 if os.path.exists("/proc/self/statm") else 0
            return self.send(200, {"cpu": t.user + t.system, "rss": rss, "made": made[0], "live": live_lines.state()})
        return super().do_GET()
threading.Thread(target=workspace_ready.warm_forever, args=(server, workspace_api._league_board), daemon=True).start()        # as server.main() starts them
threading.Thread(target=league_ready.warm_forever, args=(server, workspace_api._ready_board, workspace_api._league_snapshot), daemon=True).start()
s = S(("127.0.0.1", int(sys.argv[2])), H)
print("port", s.server_address[1], flush=True); s.serve_forever()
'''


class Site:
    def __init__(self, sport, on):
        env = {k: v for k, v in os.environ.items() if not k.startswith(("SPORTS_", "RENDER", "RAILWAY", "SCOUT_LIVE"))}
        env.update({"SCOUT_LIVE_LINES": "1"} if on else {})
        self.sport, self.sports = sport, None
        if sport == "nba":
            self.sports = subprocess.Popen([sys.executable, "-c", SPORTS, str(ROOT), str(MARKETS), ".4", str(CARDS)], stdin=subprocess.PIPE, stdout=subprocess.PIPE, text=True, cwd=ROOT, env=env)
            env.update(SPORTS_API="1", SPORTS_API_MODE="service", SPORTS_TOKEN_SECRET="w" * 40, SPORTS_API_BASE=self.sports.stdout.readline().strip())
        self.log = open(os.path.join(tempfile.gettempdir(), "live_steps_server.txt"), "w")
        self.web = subprocess.Popen([sys.executable, "-c", NBA if sport == "nba" else CS2, str(ROOT), "0", str(COST_S)], stdout=subprocess.PIPE, stderr=self.log, text=True, cwd=ROOT, env=env)
        self.port = int(next(x for x in self.web.stdout if x.startswith("port ")).split()[1])

    def get(self, path, **head):
        import whop_auth
        c = http.client.HTTPConnection("127.0.0.1", self.port, timeout=60)
        try:
            c.request("GET", path, headers={"Cookie": whop_auth.COOKIE + "=good-u1", **head})
            r = c.getresponse()
            return r, r.read()
        finally:
            c.close()

    def state(self):
        return json.loads(self.get("/__s")[1])

    def change(self, how):
        if not self.sports:
            return self.get("/__move" + (f"={CARDS if how == 'lines' else POPULAR}" if how != "numbers" else ""))
        self.sports.stdin.write(f"{how} {.6123 if how == 'numbers' else .002}\n")
        self.sports.stdin.flush()
        assert self.sports.stdout.readline().strip() == "done"

    def close(self):
        for p in filter(None, (self.web, self.sports)):
            p.kill()
            p.wait()
        self.log.close()


def table(rows):
    """{kind: [how many, p50, p95, longest in ms, MB, {no answer or a busy one: how many}]}"""
    out = {}
    for kind in sorted({r[0] for r in rows}):
        ms = sorted(r[2] * 1000 for r in rows if r[0] == kind and r[3] in (200, 304))
        bad = [str(r[3]) for r in rows if r[0] == kind and r[3] not in (200, 304)]
        out[kind] = [len(ms) + len(bad), *([round(ms[len(ms) // 2]), round(ms[int(len(ms) * .95)]), round(ms[-1])] if ms else [None] * 3),
                     round(sum(r[4] for r in rows if r[0] == kind) / 1e6, 1), {b: bad.count(b) for b in sorted(set(bad))}]
    return out


def run(sport, on, tmp):
    site = Site(sport, on)
    try:
        url = f"/api/upgrade/board?sport={sport}"
        r, body = site.get(url, **{"Accept-Encoding": "br"})
        assert r.status == 200, (r.status, body[:200])
        size, recs, by = len(body), json.loads(site.get(url)[1])["records"], {}
        for x in recs:
            by.setdefault(x["player"]["name"], []).append(x)
        if sport == "cs2":
            have = {x["offer"]["offer_id"]: x for x in recs}
            cards = [have[i] for i in (f"11111111-0000-4000-8000-{n:012d}" for n in range(CARDS)) if i in have]
            end = time.time() + 60
            while time.time() < end and not json.loads(site.get("/api/upgrade/hits")[1]).get("complete"):
                time.sleep(1)
        else:
            cards = [v[0] for _, v in sorted(by.items(), key=lambda kv: int(kv[0].split()[1]))[:CARDS]]
        assert len(cards) == CARDS
        want = [{"book": x["offer"]["platform"], "id": x["offer"]["offer_id"], "line": x["offer"]["line"], "rev": f"{x['offer']['revision']}|{x['scout'].get('read_rev')}",
                 "prop": "|".join([x["event"]["id"], x["player"]["key"], x["market"]["stat"], x["market"]["period"]])} for x in cards]
        for w in want:                                                       # the cards are open: read once before
            assert site.get(f"/api/upgrade/line?sport={sport}&book={w['book']}&id={w['id']}")[0].status == 200
        etag = site.get(url, **{"Accept-Encoding": "br"})[0].headers["ETag"]
        t0, cuts = time.time() + 8, [PART_S * (i + 1) for i in range(len(PARTS))]
        plan = Path(tmp) / f"plan-{sport}-{on}.json"
        plan.write_text(json.dumps({"port": site.port, "cards": want, "etag": etag, "t0": t0, "end": cuts[-1], "on": on, "sport": sport, "poll": 60 if sport == "cs2" else 120,
                                    "members": MEMBERS, "procs": PROCS, "popular": POPULAR}))
        crowd = [subprocess.Popen([sys.executable, "-c", f"import sys;sys.path.insert(0,{str(ROOT)!r});from tests.live_steps_members import main;main({str(plan)!r},{k})"],
                                  stdout=subprocess.PIPE, text=True, cwd=ROOT) for k in range(PROCS)]
        marks = []
        for at, how in [(0, None), *zip(cuts, PARTS[1:]), (cuts[-1], None)]:
            time.sleep(max(0, t0 + at - time.time()))
            marks.append(site.state())
            if how:
                site.change(how)
        rows, seen = [], []
        for p in crowd:
            got = json.loads(p.communicate(timeout=180)[0].splitlines()[-1])
            rows += got["rows"]
            seen += got["seen"]
        def after(i):
            late = sorted(x - cuts[i - 1] for x in seen if cuts[i - 1] <= x < cuts[i])
            return [len(late)] + ([round(late[int(len(late) * q)], 1) for q in (0, .5, .95)] + [round(late[-1], 1)] if late else [])
        out = {"on": on, "sport": sport, "rows": len(recs), "KB": round(size / 1000), "moved line on the page": {"popular": after(1), "lines": after(3)},
               "rss": [round(m["rss"]) for m in marks], "journal": {k: marks[-1]["live"][k] for k in ("versions", "steps", "big", "same", "delta", "full", "errors", "odd")},
               "journal ms": marks[-1]["live"]["ms"], "journal KB": {k: b["kb"] for k, b in marks[-1]["live"]["boards"].items()}}
        for i, name in enumerate(PARTS):
            out[name] = {**table([r for r in rows if PART_S * i <= r[1] < PART_S * (i + 1)]), "cpu": round(marks[i + 1]["cpu"] - marks[i]["cpu"], 1)}
        return out
    finally:
        site.close()


def busy(part):
    """Busy, late or lost answers (409: the line moved once more while its past games were asked for; the page asks with the new one)."""
    return sum(n for v in part.values() if isinstance(v, list) for k, n in v[5].items() if k != "409")


def report(*runs):
    return [f"LOAD {g['sport']} {'STEPS' if g['on'] else 'main '} {k}: {json.dumps(v)}" for g in runs for k, v in g.items() if k not in ("on", "sport")]


@pytest.mark.parametrize("sport", ["nba", "cs2"])
def test_live_steps_cost_no_more_than_the_whole_boards(tmp_path, sport):
    pytest.importorskip("brotli")
    main, steps = run(sport, False, tmp_path), run(sport, True, tmp_path)
    for x in report(main, steps):
        warnings.warn(x, stacklevel=1)
    assert steps["journal"]["errors"] == steps["journal"]["odd"] == 0 and steps["journal"]["delta"] > 0, steps["journal"]
    assert main["journal"]["versions"] == 0
    for part in PARTS:
        a, b = main[part], steps[part]
        assert busy(b) <= busy(a) + 7, (part, a, b)                       # one answer in a hundred members
        for kind in ("line", "board", "books", "hits", "edge", "research"):
            if a.get(kind) and b.get(kind) and a[kind][2] and b[kind][2]:
                assert b[kind][2] <= a[kind][2] * 1.5 + 250, (part, kind, a[kind], b[kind])
        assert b["step"][2] < 1500, (part, b["step"])
