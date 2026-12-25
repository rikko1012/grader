"""How much memory the web process keeps, measured on the real server with made-up boards of live size (Dec 25, 2026).

    python scripts/web_memory_bench.py drive <seconds> [K=V ...]     Linux; one server process + simulated members, prints one line RESULT {json}
    python scripts/web_memory_bench.py server <port>                 what drive starts

Real: server.Handler and every step a board goes through behind it (listings, price rows, grades, kept answers, card index, app tabs,
+EV, market edge, spent copies, the minute's trim). Made up: the rows (random names and numbers in the shape of an NBA and an NFL
board), the sports service's answers, the exchange quotes, two more leagues that are only parsed and kept, and the HLTV answers that
trickle into the bounded cache. No outside connection. Never against the live site.

K=V goes into the server's environment (PYTHONMALLOC, LD_PRELOAD, MALLOC_..., SCOUT_...). The driver's own keys: MEMBERS, STEP (seconds
between two boards; live has about 60), TRIM (seconds between two trims; live has 60), BURST (seconds between two moments when many
members open many things at once), ROWS (rows per board), QUIET (seconds without anybody at the end), CROWD (700: so many members at the same
moment near the end), GARBAGE=1 (instead: what only the cycle collector could free, and what it hangs on), FAIL=1 (one league's read fails
every time)."""
import datetime as dt
import gzip
import http.client
import json
import os
import random
import socket
import subprocess
import sys
import tempfile
import threading
import time

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
SPORTS = ("nba", "nfl")
STATS = {"nba": "points rebounds assists threes pra pr pa ra steals blocks turnovers".split(),
         "nfl": "pass_yds rush_yds rec_yds rec targets rush_att pass_att pass_td".split()}
APPS = {"nba": ("underdog", "prizepicks", "fanduel", "betrivers", "unibet_au", "polymarket"),
        "nfl": ("underdog", "prizepicks", "fanduel", "betrivers", "unibet_au", "polymarket", "bovada")}
LABEL = {"underdog": "Underdog", "prizepicks": "PrizePicks", "fanduel": "FanDuel", "betrivers": "BetRivers", "unibet_au": "Unibet (AU)",
         "polymarket": "Polymarket", "bovada": "Bovada"}


def compact(x):
    return json.dumps(x, default=str, separators=(",", ":"))


def iso(t):
    return dt.datetime.fromtimestamp(int(t), dt.timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


def made_up(lg, n, now, seed=7):
    """(rows, head, inventory, quotes) of a board with about n rows. Names and numbers are random."""
    rnd = random.Random(f"{lg}{seed}")
    word = lambda k: "".join(rnd.choice("abcdefghijklmnoprstuvw") for _ in range(k)).title()
    hexa = lambda k: "%0*x" % (k, rnd.getrandbits(k * 4))
    games = [(f"{lg}:espn:{401900000 + i}", word(3).upper(), word(3).upper(), now + 7200 + 3600 * i) for i in range(15)]
    people = []
    for i in range(200):
        g = games[i % 15]
        home = i % 2
        people.append((f"{lg}:player:espn:{4000000 + i}", f"{word(6)} {word(8)}", g, g[1 + home], g[2 - home]))
    rows, quotes, inv = [], [], {"prizepicks": [], "underdog": []}
    i = 0
    while len(rows) < n:
        pid, name, g, team, opp = people[i % 200]
        st = STATS[lg][(i // 200) % len(STATS[lg])]
        rung = i // (200 * len(STATS[lg]))
        i += 1
        base = 4.5 + (i * 7919) % 25 + rung
        over = round(.35 + rnd.random() * .3, 6)
        event = {"id": g[0], "id_kind": "canonical", "label": f"{g[1]} at {g[2]}", "teams": [g[1], g[2]], "competition": lg.upper(), "best_of": None,
                 "start_utc": iso(g[3]), "lock_utc": iso(g[3]), "status": "scheduled"}
        player = {"id": pid, "key": pid.replace(":", ""), "name": name, "team": team, "opponent": opp, "role": "SF", "team_abbr": team}
        cut = lambda k: {"over": k // 2, "under": k - k // 2, "push": 0, "n": k}
        hist = {"l5": cut(5), "l10": cut(10), "l20": cut(20), "avg": None, "recent": None, "trend": [round(rnd.random() * 30, 1) for _ in range(5)],
                "h2h": {**cut(2), "opponent": opp}, "season": {**cut(24), "season": "2027"}}
        for app in APPS[lg]:
            if app not in ("underdog", "prizepicks") and rnd.random() < .3:
                continue
            dec = app not in ("underdog", "prizepicks")
            price = (lambda: round(1.6 + rnd.random() * .6, 3)) if dec else (lambda: None)
            r = {"sport": lg, "key": f"{lg}.{g[0]}.{player['key']}.{st}.full_game.{base}", "event": event, "player": player,
                 "market": {"stat": st, "stat_label": st.replace("_", " ").title(), "period": "full_game", "period_label": "Full game", "line_type": "standard"},
                 "offer": {"platform": app, "platform_label": LABEL[app], "offer_id": "s-" + hexa(24), "revision": "d-" + hexa(16), "revision_kind": "exact", "line": base,
                           "seen_at": iso(now - 60), "over": {"offered": True, "payout": None, "price": price()}, "under": {"offered": True, "payout": None, "price": price()},
                           "moved_from": None, "moved_at": None},
                 "scout": {"side": "over" if over > .5 else "under", "read_rev": "r-" + hexa(16), "p_side": max(over, 1 - over), "p_over": over, "p_under": round(1 - over, 6),
                           "p_push": 0.0, "projection": round(base + rnd.random() * 3 - 1.5, 6), "range80": [round(base - 4, 2), round(base + 5, 2)], "grade": "Lean", "units": 0,
                           "stake_reason": "No stake: the market prices this side at least as high.", "hold": None, "model_version": "sm-1", "forecast_at": iso(now - 7200),
                           "validation": {"kind": "research", "label": "Grader grade", "detail": "Grader grade. No stake: the market prices this side at least as high."},
                           "projection_model": "nmr-1:" + hexa(16), "projection_at": iso(now - 900), "rotation": {"minutes": 29.05, "games": 20, "role": "recent", "out": 1},
                           "no_stake": "no_edge", "chance_basis": "excl_push",
                           "shown": {"basis": "excl_push", "label": "Chance excluding pushes", "p_over": over, "p_under": round(1 - over, 6), "p_push": 0.0, "p_side": max(over, 1 - over)},
                           "confirmed_at": iso(now - 900), "units_model": 0},
                 "history": hist, "market_chance": {"p_over": .4441, "p_under": .3805, "sources": 2}, "state": {"kind": "ok", "reason": None},
                 "parity": {"be": 0.57735, "be_american": -137, "be_decimal": 1.73, "entry": "PrizePicks Power 2-pick", "hit": {"hits": 6, "n": 10, "key": 0.02265, "below": False}},
                 "payout": {"modifier": "standard", "break_even": {"over": .5774, "under": .5774}, "basis": "pp_power2", "edge_vs_own_break_even": -.0687}}
            rows.append(r)
        if rung == 0:
            for k in range(3):
                quotes.append({"sport": lg, "source_id": f"q{len(quotes)}", "book": "novig", "kind": "ask", "start": int(g[3]), "line": base + k, "over": .52, "under": .52, "stat": st,
                               "period": "full_game", "teams": [g[1], g[2]], "player": name})
            for a in inv:
                inv[a].append(["i-" + hexa(24), int(g[3]), g[0], pid, name, team, opp, "G", st, st.title(), "first_half", base / 2, True, True, 0])
    head = {"sport": lg, "version": "ui-snap-1", "feeds": {a: {"state": "ok", "at": None, "error": None} for a in ("underdog", "prizepicks")},
            "platforms": {a: {"label": LABEL[a], "short": LABEL[a][:2].upper(), "slip": a in ("underdog", "prizepicks"),
                              "kind": "multiplier" if a == "underdog" else "modifier" if a == "prizepicks" else "decimal"} for a in APPS[lg]}}
    return rows, head, inv, quotes


# ------------------------------------------------------------------------------------------------------------------ the server
def allocator():
    """What Python's own allocator and glibc hold, and how much of it is empty."""
    out = {}
    r, w = os.pipe()
    keep = os.dup(2)
    text = []
    t = threading.Thread(target=lambda: text.append(os.fdopen(r, "rb").read()))
    t.start()
    os.dup2(w, 2)
    try:
        sys._debugmallocstats()
    finally:
        os.dup2(keep, 2)
        os.close(w)
        os.close(keep)
    t.join()
    for line in text[0].decode("utf-8", "replace").splitlines():
        for name, key in (("arenas allocated current", "arenas"), ("bytes in allocated blocks", "py_used"), ("bytes in available blocks", "py_free_blocks"),
                          ("unused pools", "py_free_pools"), ("Total  ", "py_held")):
            if name in line and "=" in line:
                n = line.split("=")[-1].replace(",", "").strip()
                if n.isdigit():
                    out[key] = int(n) if key == "arenas" else round(int(n) / 1e6, 1)
    import memmap
    a = memmap.allocator()
    out.update({k: a.get(k) for k in ("heap_mb", "large_mb", "in_use_mb", "free_mb", "jemalloc")})
    return out


def rss():
    v = {}
    with open("/proc/self/status") as f:
        for line in f:
            if line.startswith(("VmRSS", "RssAnon", "VmHWM")):
                v[line.split(":")[0]] = int(line.split()[1]) * 1024 / 1e6
    return round(v["RssAnon"], 1)


def server(port):
    env = os.environ
    sys.path.insert(0, ROOT)
    import web_allocator
    web_allocator.start()                                       # as server.py does: may start this process again
    step, trim_s, rows_n = float(env.get("STEP", "60")), float(env.get("TRIM", "60")), int(env.get("ROWS", "7000"))
    os.chdir(ROOT)
    env["CS2_DATA_DIR"] = tempfile.mkdtemp(prefix="webmem_")
    for k, v in dict(SCOUT_UPGRADE="1", SPORTS_UI="1", SPORTS_API="1", SCOUT_UI_V3="1", SCOUT_LINE_HISTORY="0", SCOUT_LIVE_BOOK_PRICES="off", SCOUT_BOOK_DABBLE="0",
                     SCOUT_BOOK_KALSHI_PROPS="0", SCOUT_BOOK_DRAFTKINGS="0", SCOUT_BOOK_THUNDERPICK="0", SCOUT_GRADE_EVERY="1").items():
        env.setdefault(k, v)
    connect, info = socket.socket.connect, socket.getaddrinfo
    home = ("127.0.0.1", "localhost", "::1", None, "")

    def inside(self, a):
        if isinstance(a, tuple) and a[0] not in home:
            raise OSError("no outside connection in this measure")
        return connect(self, a)

    def names(h, *a, **k):
        if h not in home:
            raise OSError("no outside connection in this measure")
        return info(h, *a, **k)
    socket.socket.connect, socket.getaddrinfo = inside, names
    import server as srv
    srv.apply_default_flags()
    env["SCOUT_LINE_HISTORY"] = "0"
    import short_turns
    short_turns.start()
    import membudget
    membudget.tune_allocator(trim_every=trim_s)
    import book_providers as bp
    import card_books  # noqa: F401 - in the process as on the live site
    import grade_every as ge
    import img_cache
    import img_index
    import spent
    import supplemental_books as sb
    import supplemental_quotes as sq
    import units_all
    import whop_auth
    import workspace_api as wa
    import workspace_books as wb
    import workspace_listings as wl
    import workspace_ready as wr
    import workspace_sports as ws
    start = time.time()
    whop_auth.enabled = lambda: True
    whop_auth.session = lambda v: {"user": v[5:], "name": "T", "ok": True} if v and v.startswith("good-") else None
    whop_auth.cookie_valid = lambda v: bool(v)
    data = {}
    for lg in SPORTS:
        rows, head, inv, quotes = made_up(lg, rows_n, start)
        data[lg] = {"rows": [compact(r) for r in rows], "head": head, "inv": compact(inv), "quotes": compact(quotes)}
    del rows, inv, quotes
    gen = lambda now=None: int(((time.time() if now is None else now) - start) // step)
    stamp = lambda g: start + g * step - 2
    last, builds = {}, {"board": 0, "quotes": 0}

    def moved(r, i, g):
        o = r["offer"]
        h = (i * 2654435761 + g * 40503) & 0xffff
        o["seen_at"] = iso(stamp(g) - (i % 50))
        if g and h % 20 == 0:
            o["line"] = round(o["line"] + (1 if h & 64 else -1 if o["line"] > 1.5 else 1), 1)
            o["revision"] = "d-%016x" % (h * 7919 + g)
        if g and h % 3 == 0:
            for k in ("over", "under"):
                if isinstance(o[k].get("price"), float):
                    o[k]["price"] = round(o[k]["price"] * (1 + ((h >> 4) % 9 - 4) / 200), 3)
        return r

    def build(_srv, lg):
        """The shape workspace_sports._build leaves behind, from the made-up rows of this step."""
        s, g, now = ws._SNAP[lg], gen(), time.time()
        if last.get(lg) == g and s["body"] is not None:
            s["at"] = now
            return 200, s["body"]
        builds["board"] += 1
        recs = [moved(json.loads(t), i, g) for i, t in enumerate(data[lg]["rows"])]
        index, props, books, shared = {}, {}, {}, {}
        for r in recs:
            p = r["offer"]["platform"]
            k = (r["event"]["id"], r["player"]["key"], r["market"]["stat"], r["market"]["period"])
            if p not in ws.PICKEM:
                books.setdefault(k, []).append({"platform": p, "platform_label": ws.book_label(p), "line": r["offer"]["line"], "kind": "mid" if p == "polymarket" else "decimal", "chance": None,
                                                "over": r["offer"]["over"].get("price"), "under": r["offer"]["under"].get("price"), "variant": "main", "seen_at": r["offer"]["seen_at"],
                                                "in_consensus": True})
        for r in recs:
            o, e, p, m, c = r["offer"], r["event"], r["player"], r["market"], r["scout"]
            k = (e["id"], p["key"], m["stat"], m["period"])
            bk = (k, o["line"])
            if bk not in shared:
                shared[bk] = ([b for b in books.get(k, ()) if b["line"] == o["line"]], [b for b in books.get(k, ()) if b["line"] != o["line"]])
            index[o["platform"], o["offer_id"]] = {
                "r": o["offer_id"], "p": o["platform"], "l": o["line"], "o": [int(o["over"]["offered"]), int(o["under"]["offered"])], "m": None, "g": c.get("grade"), "ud": None,
                "fid": "f" + o["offer_id"], "po": c.get("p_over"), "pu": c.get("p_under"), "pp": c.get("p_push"), "mu": c.get("projection"), "model": c.get("model_version"),
                "at": c.get("forecast_at"), "lean": c.get("side"), "start": e["start_utc"], "started": False, "e": e["id"], "pid": p["id"], "name": p["name"], "team": p["team"],
                "st": m["stat"], "scope": m["period"], "rev": o["revision"], "read_rev": c.get("read_rev"), "rid": o["offer_id"], "pkey": p["key"], "variant": "main",
                "line_type": m["line_type"], "oid": None, "books": shared[bk], "rec": compact(r).encode()}
            props.setdefault(k, []).append((o["platform"], o["offer_id"]))
        feeds = {p: dict(v, at=iso(stamp(g)), state="ok") for p, v in data[lg]["head"]["feeds"].items()}
        body = compact({"sport": lg, "version": "ui-snap-1", "board_at": iso(stamp(g)), "feeds": feeds, "platforms": data[lg]["head"]["platforms"], "records": recs}).encode()
        spent.equal(list(index.values()))
        ws._SNAP[lg] = dict(s, at=time.time(), body=body, index=index, props=props, feeds=feeds, as_of=iso(stamp(g)), built_at=iso(stamp(g)), gen=s["gen"] + 1, exchange_on=True,
                            exchange_due=None, ua=units_all.key(), price_due=None, counts={}, alias={}, parts={}, src={}, etags={})
        last[lg] = g
        return 200, body
    ws._build = build
    ws.on = lambda h, q, owner: True
    base_id = wl._base_id
    wl._base_id = lambda app, key: key if str(key).startswith("s-") else base_id(app, key)

    def call(_srv, path, query=None, etag=None, timeout=5):
        q = query or {}
        if path == "/api/sports/board" and q.get("part") == "inventory":
            lg, g = q["league"], gen()
            if etag == f"inv{g}":
                return ws._NOT_MODIFIED, etag
            return {"books": [dict(book=a, league=lg, v=1, at=stamp(g), rows=r) for a, r in json.loads(data[lg]["inv"]).items()]}, f"inv{g}"
        if path == "/api/sports/history":
            rnd, lg = random.Random(q["id"]), q["league"]
            return {"family": "basketball" if lg == "nba" else "football", "player_id": q["id"], "games": [
                {"start_utc": iso(start - 86400 * 2 * (n + 1)), "opponent": {"team_id": f"t{rnd.randrange(30)}", "abbr": "BOS"}, "home": bool(n & 1), "participation": "played",
                 "values": {k: rnd.randrange(30) for k in STATS[lg]}, "season": 2027, "season_type": 2, "event_id": f"{lg}:{n}:{q['id'][-4:]}",
                 "team": {"team_id": "t1", "abbr": "LAL"}, "parts": {"min": 30}} for n in range(82)]}, None
        raise ws.Down("not made up")
    ws.call = call
    sb.refresh = lambda *a, **k: None

    def quotes(sport, now):
        if sport not in SPORTS:
            return
        builds["quotes"] += 1
        g = gen(now)
        seen = stamp(g)
        for i, q in enumerate(json.loads(data[sport]["quotes"])):
            d = .005 * (((i * 31 + g * 17) % 5) - 2)
            yield dict(q, seen=seen, expires=seen + 170, over=round(q["over"] + d, 3), under=round(q["under"] - d, 3))
    sq._other = quotes
    inputs = sq._inputs
    sq._inputs = lambda sport, now: (lambda r: (r[0], r[1], ("gen", gen(now)), r[3], r[4]))(inputs(sport, now))
    bp.start = lambda *a, **k: None
    bp.freshness = lambda st, feed, now: "ok"

    def offers(pid, sport=None, now=None):
        if sport not in SPORTS or not bp.enabled(pid) or bp.providers()[pid].get("source") != "direct":
            return []
        st = bp.state(pid)
        st["at"] = now
        out, n = [], sum(map(ord, pid))
        for i, ((p, rid), x) in enumerate(ws._SNAP[sport]["index"].items()):
            if p != "prizepicks" or (i + n) % 2:
                continue
            r = json.loads(x["rec"])
            side = {"offered": True, "payout": 1.8, "price": None}
            out.append(dict(sport=sport, player_norm=bp.norm(x["name"]), stat=x["st"], period=x["scope"], team_norm=bp.norm(x["team"]), event_start=wb._ts(x["start"]),
                            event_teams=[bp.norm(v) for v in r["event"]["teams"]], line=x["l"], over=side, under=dict(side), source_at=stamp(gen(now)), observed_at=stamp(gen(now)),
                            subject_id=rid, raw_stat=x["st"], game_id=x["e"]))
        return out
    bp.offers = offers
    if hasattr(img_index, "_first_disk"):
        img_index._first_disk = lambda *a, **k: {"p": {}, "n": {}, "tn": {}}
    img_cache.start_warmer = lambda *a, **k: None
    if env.get("FAIL", "0") != "1":                # FAIL=1: one league's read fails every time, as when a source is away
        import workspace_lol
        workspace_lol.snapshot = lambda srv_: None

    # what else lives in the web process: boards of other leagues (parsed, indexed, kept as body), answers of HLTV that trickle into the bounded cache
    kept = {}

    def leagues():
        text = {lg: "[" + ",".join(data["nba"]["rows"][:n]) + "]" for lg, n in (("soccer", 4500), ("nhl", 3500), ("cfb", 2000), ("cbb", 1500))}
        while True:
            for lg, t in text.items():
                rows = spent.share(json.loads(t))
                kept[lg] = {"index": {r["offer"]["offer_id"]: dict(r["offer"], rec=compact(r).encode()) for r in rows}, "body": compact(rows).encode()}
                kept[lg]["gz"] = gzip.compress(kept[lg]["body"], 1)
                time.sleep(step / 4)
    hltv = membudget.BudgetLRU("hltv", 100)

    def trickle():
        rnd, n = random.Random(3), 0
        while True:
            n += 1
            hltv.put(("map", n), json.loads(compact({"id": n, "players": [{"nick": f"p{n}{i}", "kills": rnd.randrange(30), "deaths": rnd.randrange(30), "rating": rnd.random(),
                                                                          "rounds": [rnd.randrange(5) for _ in range(24)], "team": f"t{n % 90}"} for i in range(10)]})))
            time.sleep(.004)
    threading.Thread(target=leagues, daemon=True).start()
    threading.Thread(target=trickle, daemon=True).start()

    late, trims, marks, track = [], [], [], []

    def sleeper():
        while True:
            t = time.perf_counter()
            time.sleep(.02)
            late.append(time.perf_counter() - t - .02)
    threading.Thread(target=sleeper, daemon=True).start()

    def sampler():
        done = 0
        while True:
            now = rss()
            marks.append((round(time.time() - start, 1), now))
            if len(marks) % 80 == 1:
                a = allocator()
                track.append({"t": round(time.time() - start), "anon": now, "py_held": round(a.get("arenas", 0) * 1.048576), "py_used": a.get("py_used"), "c_held": round((a.get("heap_mb") or 0) + (a.get("large_mb") or 0)),
                              "c_used": round((a.get("in_use_mb") or 0) + (a.get("large_mb") or 0)), "je": a.get("jemalloc"), "threads": threading.active_count(), "cpu": round(time.process_time())})
            if membudget.ALLOC["trims"] != done:
                done = membudget.ALLOC["trims"]
                trims.append(now)
            time.sleep(.25)
    threading.Thread(target=sampler, daemon=True).start()

    def state():
        x = sorted(late)
        third = trims[len(trims) // 2:] or [0]
        return {"seconds": round(time.time() - start), "now_mb": rss(), "peak_mb": max(m for _, m in marks), "after_trim_mb": trims, "settled_mb": round(sum(third) / len(third)),
                "each_10s_mb": [round(m) for _, m in marks[::40]], "cpu_s": round(time.process_time(), 1), "builds": dict(builds, grade=ge.STATS["built"], ready=wr.STATS["refreshed"]),
                "late_ms": {"p50": round(x[len(x) // 2] * 1000, 1), "p99": round(x[int(len(x) * .99)] * 1000, 1), "p999": round(x[int(len(x) * .999)] * 1000, 1), "max": round(x[-1] * 1000)},
                "allocator": allocator(), "track": track, "hltv": hltv.stats(), "trim": membudget.ALLOC, "trim_ms": one_trim(), "bodies_mb": {s: round(len((wl.LIVE.get(s) or ws._SNAP[s] or {}).get("body") or b"") / 1e6, 1) for s in SPORTS}}

    def one_trim():
        import ctypes
        t = time.perf_counter()
        ctypes.CDLL("libc.so.6").malloc_trim(0)
        return round((time.perf_counter() - t) * 1000)

    def what():
        """The deep size of everything the app's own modules keep, and of what this harness itself keeps beside them."""
        import gc
        import memmap
        h = memmap.holders(ROOT, top=45)
        big = {}
        for o in gc.get_objects():
            if type(o) in (list, dict) and len(o) > 1000:
                big[f"{type(o).__name__} {len(o)}"] = big.get(f"{type(o).__name__} {len(o)}", 0) + 1
        return {"stores_mb": h["total_mb"], "modules": h["modules"], "stores": [(x["name"], x["mb"]) for x in h["stores"][:45]], "harness_mb": round(memmap.Walk().size([data, kept], 10**7) / 1e6),
                "big": sorted(big.items(), key=lambda x: -x[1] * int(x[0].split()[1]))[:40], "waiting": spent.STATS, "stacks": len(sys._current_frames())}

    def gc_off():
        import gc
        short_turns.full()
        gc.disable()
        return "off"

    def garbage():
        """What only the cycle collector can free since gc_off(), and which functions, frames and errors it hangs on."""
        import collections
        import gc
        import types
        gc.unfreeze()
        gc.set_debug(gc.DEBUG_SAVEALL)
        n = gc.collect()
        gc.set_debug(0)
        g = list(gc.garbage)
        gc.garbage.clear()
        inside, leaf = {id(x) for x in g}, (str, bytes, float)

        def reach(roots):
            total, todo, seen = 0, list(roots), set()
            while todo:
                y = todo.pop()
                if id(y) in seen:
                    continue
                seen.add(id(y))
                if isinstance(y, leaf):
                    total += sys.getsizeof(y)
                elif id(y) in inside:
                    total += sys.getsizeof(y, 0)
                    todo += gc.get_referents(y)
            return total
        by = collections.defaultdict(list)
        for x in g:
            if isinstance(x, types.FunctionType):
                by[f"def {x.__module__}.{x.__qualname__}"].append(x)
            elif isinstance(x, types.FrameType):
                by[f"frame {os.path.basename(x.f_code.co_filename)}:{x.f_code.co_name}"].append(x)
            elif isinstance(x, BaseException):
                by[f"error {type(x).__name__} {str(x)[:50]}"].append(x)
            elif isinstance(x, types.GeneratorType):
                by[f"generator {x.__qualname__}"].append(x)
        rows = sorted(((round(reach(v) / 1e6, 2), len(v), k) for k, v in by.items()), reverse=True)
        return {"objects": n, "mb": round(reach(g) / 1e6, 1), "from": rows[:60]}

    def peak():
        """The highest since the last call, and now."""
        got = max([m for _, m in marks[peak.at:]] or [0])
        peak.at = len(marks)
        return {"peak_mb": got, "now_mb": rss()}
    peak.at = 0

    def ids(lg):
        return random.sample([(b, i, "|".join((x["e"], x["pkey"], x["st"], x["scope"]))) for (b, i), x in list(ws._SNAP[lg]["index"].items()) if b in ws.PICKEM], 40)

    class Handler(srv.Handler):
        def do_GET(self):
            path, _, q = self.path.partition("?")
            fn = {"/__state": state, "/__what": what, "/__gcoff": gc_off, "/__garbage": garbage, "/__peak": peak, "/__ids": lambda: ids(q)}.get(path)
            if fn is None:
                return super().do_GET()
            b = json.dumps(fn()).encode()
            self.send_response(200)
            self.send_header("Content-Length", str(len(b)))
            self.end_headers()
            self.wfile.write(b)
    from http.server import ThreadingHTTPServer
    ThreadingHTTPServer.request_queue_size = 2048
    httpd = ThreadingHTTPServer(("127.0.0.1", port), Handler)
    httpd.daemon_threads = True
    threading.Thread(target=wr.warm_forever, args=(srv, wa._league_board), daemon=True).start()
    threading.Thread(target=spent.run_forever, args=(srv,), daemon=True).start()
    print("ready", flush=True)
    httpd.serve_forever()


# ------------------------------------------------------------------------------------------------------------------ the members
def drive(seconds, over):
    mine = {k: float(over.pop(k, v)) for k, v in dict(MEMBERS="40", BURST="120", QUIET="100", GARBAGE="0", CROWD="0").items()}
    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        port = s.getsockname()[1]
    log = tempfile.TemporaryFile()
    two = (lambda: os.sched_setaffinity(0, {0, 1})) if hasattr(os, "sched_setaffinity") and (os.cpu_count() or 1) > 2 else None      # the live site has two
    p = subprocess.Popen([sys.executable, os.path.abspath(__file__), "server", str(port)], env=dict(os.environ, **over), stdout=log, stderr=subprocess.STDOUT, preexec_fn=two)
    said = lambda: (log.seek(0), log.read().decode("utf-8", "replace"))[1]
    took, codes, guard, stop = {}, {}, threading.Lock(), threading.Event()

    def ask(path, head=None):
        t = time.perf_counter()
        try:
            c = http.client.HTTPConnection("127.0.0.1", port, timeout=300)
            c.request("GET", path, headers={"Accept-Encoding": "br, gzip", "Cookie": "cs2s=good-m1", **(head or {})})
            r = c.getresponse()
            b, code, etag = r.read(), r.status, r.getheader("ETag")
            c.close()
        except OSError as e:
            b, code, etag = b"", type(e).__name__, None
        route = path.partition("?")[0]
        with guard:
            took.setdefault(route, []).append(time.perf_counter() - t)
            codes[f"{route} {code}"] = codes.get(f"{route} {code}", 0) + 1
        return b, etag
    known = {}

    def one(rnd, me, kind, etags):
        from urllib.parse import urlencode
        lg = rnd.choice(SPORTS)
        if kind == "board":
            etags[lg] = ask(f"/api/upgrade/board?sport={lg}", dict(me, **({"If-None-Match": etags[lg]} if etags.get(lg) else {})))[1]
            ask(f"/api/upgrade/market-edge?sport={lg}", me)
        elif kind == "tab":
            ask(f"/api/upgrade/book-board?sport={lg}&book={rnd.choice(['sleeper', 'splash', 'hotstreak', 'epick', 'fanduel', 'betrivers', 'unibet_au', 'bovada'])}", me)
        elif kind == "ev":
            ask(f"/api/upgrade/pickem-ev?sport={lg}", me)
        else:
            if time.time() - known.get(lg, (0,))[0] > 20:
                known[lg] = (time.time(), json.loads(ask(f"/__ids?{lg}")[0] or b"[]"))
            if known[lg][1]:
                b, i, prop = rnd.choice(known[lg][1])
                ask("/api/upgrade/line?" + urlencode(dict(sport=lg, book=b, id=i)), me)
                ask("/api/upgrade/card-lines?" + urlencode(dict(sport=lg, prop=prop)), me)

    def member(i):
        rnd, etags, me = random.Random(i), {}, {"Cookie": f"cs2s=good-m{i}"}
        while not stop.wait(rnd.random() * 30):
            one(rnd, me, rnd.choices(("board", "card", "tab", "ev"), (4, 4, 1, 1))[0], etags)

    def crowd(n):
        from urllib.parse import urlencode
        ids = {lg: json.loads(ask(f"/__ids?{lg}")[0]) for lg in SPORTS}
        ask("/__peak")
        gate, took_, said_ = threading.Barrier(n + 1), [], {}

        def visit(i):
            lg = SPORTS[i % 2]
            b, rid, prop = ids[lg][i % 40]
            c, head = http.client.HTTPConnection("127.0.0.1", port, timeout=300), {"Accept-Encoding": "br, gzip", "Cookie": f"cs2s=good-c{i}"}
            gate.wait()
            for path in (f"/api/upgrade/board?sport={lg}", "/api/upgrade/line?" + urlencode(dict(sport=lg, book=b, id=rid)), "/api/upgrade/card-lines?" + urlencode(dict(sport=lg, prop=prop)),
                         f"/api/upgrade/market-edge?sport={lg}"):
                t = time.perf_counter()
                try:
                    c.request("GET", path, headers=head)
                    a = c.getresponse()
                    a.read()
                    code = a.status
                except (OSError, http.client.HTTPException) as e:
                    code = type(e).__name__
                    c.close()
                with guard:
                    took_.append(time.perf_counter() - t)
                    said_[str(code)] = said_.get(str(code), 0) + 1
            time.sleep(1)
            c.close()
        ts = [threading.Thread(target=visit, args=(i,), daemon=True) for i in range(n)]
        for t in ts:
            t.start()
        gate.wait()
        t0_ = time.perf_counter()
        for t in ts:
            t.join(400)
        all_s = round(time.perf_counter() - t0_, 1)
        x = sorted(took_)
        return dict(json.loads(ask("/__peak")[0]), members=n, seconds=all_s, codes=said_, p50_ms=round(x[len(x) // 2] * 1000), p95_ms=round(x[int(len(x) * .95)] * 1000), max_ms=round(x[-1] * 1000))

    def burst():
        """What the live site showed before each step up: many different large things asked for in the same second."""
        while not stop.wait(mine["BURST"]):
            for k in range(24):
                threading.Thread(target=one, args=(random.Random(time.time() + k), {"Cookie": f"cs2s=good-b{k}"}, ("tab", "board", "ev", "card")[k % 4], {}), daemon=True).start()
    try:
        t0 = time.time()
        while "ready" not in said():
            if p.poll() is not None or time.time() - t0 > 180:
                raise SystemExit("the server did not start: " + said()[-3000:])
            time.sleep(.5)
        for i in range(int(mine["MEMBERS"])):
            threading.Thread(target=member, args=(i,), daemon=True).start()
        threading.Thread(target=burst, daemon=True).start()
        if mine["GARBAGE"]:                            # another question: what do the routes leave behind that only the collector can free?
            time.sleep(seconds / 2)
            ask("/__gcoff")
            time.sleep(seconds / 2)
            stop.set()
            time.sleep(20)
            return dict(json.loads(ask("/__garbage")[0]), codes=codes)
        time.sleep(seconds)
        busy = json.loads(ask("/__state")[0])
        busy["what"] = json.loads(ask("/__what")[0])
        stop.set()
        if mine["CROWD"]:                              # so many members at the same moment, each on a connection of his own that stays open
            time.sleep(20)
            busy["crowd"] = crowd(int(mine["CROWD"]))
        time.sleep(mine["QUIET"])                      # nobody asks any more: what stays now is what the process keeps
        out = json.loads(ask("/__state")[0])
        out["what"] = json.loads(ask("/__what")[0])
        out["busy"] = {k: busy[k] for k in ("now_mb", "allocator", "what", "crowd") if k in busy}
        out["routes"] = {k: {"n": len(v), "p50_ms": round(sorted(v)[len(v) // 2] * 1000, 1), "p95_ms": round(sorted(v)[int(len(v) * .95)] * 1000), "max_ms": round(max(v) * 1000)}
                         for k, v in sorted(took.items()) if not k.startswith("/__")}
        out["codes"], out["settings"], out["python"] = codes, over, sys.version.split()[0]
        out["log"] = said()[-600:]
        return out
    finally:
        p.kill()
        p.wait()


if __name__ == "__main__":
    if sys.argv[1] == "server":
        server(int(sys.argv[2]))
    else:
        print("RESULT " + json.dumps(drive(float(sys.argv[2]), dict(x.split("=", 1) for x in sys.argv[3:]))), flush=True)
