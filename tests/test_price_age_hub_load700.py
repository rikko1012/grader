"""po-1204 hub re-check (repair R3) under load: 700 members read a full NFL board while its sportsbook prices cross the 30-min
too-old limit. Each build re-applies the hold at its own clock and, once a shown book price crosses, the next build reads the
whole board again (workspace_sports._build `aging` / price_due). The risk is a rebuild storm or slow answers. Fixture upstreams
only (no network); the real limit (gradecore EV_STALE_S), PRICE_RECHECK_S and BOARD_TTL are NOT patched - quotes are placed so
their last_seen_at crosses the limit at staggered times while 700 members read in waves.

Bound, from the code (one league):
  builds B          <= floor(T / BOARD_TTL) + 1    server.shared(ttl=BOARD_TTL): a build starts only after the last one's
                                                  answer (stamped at store time) is BOARD_TTL old; T = last build start - first
  forced re-reads F <= floor(T / PRICE_RECHECK_S)  price_due = max(next crossing, build clock + PRICE_RECHECK_S), so forced
                                                  builds start >= PRICE_RECHECK_S after the first build and after each other
  full primary reads (etag None) = 1 + F; Sports board reads = 3 (1 + F) + 2 (B - 1 - F)  (full build: primary, view and more;
                                                  revalidation: primary 304 + view 304)
  exposure: a crossed price is served lettered at most PRICE_RECHECK_S + BOARD_TTL + (gap to the next read) + build time.
SCOUT_PRICE_AGE_HOLD_1204=0: price_due is never set, F = 0, nothing is held for age (main's hub)."""
import bisect
import errno
import hashlib
import http.client
import http.server
import json
import math
import threading
import time
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timedelta, timezone

import pytest

import server
import whop_auth
import workspace_api
import workspace_sports as ws
from tests.test_workspace_all_sports import env, API  # noqa: F401
from tests.workspace_other_fixture import event, forecast, iso

N = 700
WAVE_S = 10.0                   # a wave of 700 members every 10 s (each member: one read per wave, as a page polling)
WAVES = 16                      # waves at W+5 .. W+155: long enough for two forced re-reads at the real PRICE_RECHECK_S
N_MARKETS = 500                 # 500 player props x (PrizePicks + Underdog + 4 books) = 3,000 board rows (< MAX_RECORDS)
BOOKS = ("fanduel", "draftkings", "betmgm", "caesars")
CROSS_FROM, CROSS_TO = 15, 105  # book prices cross the limit 15..105 s after the fixture is made
STATS = (("rec", "Receptions", 4.5), ("rec_yds", "Receiving yards", 48.5), ("rush_yds", "Rushing yards", 52.5),
         ("pass_yds", "Passing yards", 236.5), ("rush_att", "Rush attempts", 12.5))
GRADES = ("A", "B", "C", "Lean")
CAP = {"b": "cap", "t": "Held: priced far from even", "v": "cap-3"}
RESULTS = {}


@pytest.fixture
def big_queue(monkeypatch):
    """As the running server sets it (server.py __main__): hundreds of connections may wait to be accepted."""
    from http.server import ThreadingHTTPServer
    monkeypatch.setattr(ThreadingHTTPServer, "request_queue_size", 2048)


def _q(p, oid, line, fid, t, x, **kw):
    q = {"r": f"offer:{p}:{oid}:r1:{hashlib.sha1(oid.encode()).hexdigest()[:10]}", "p": p, "l": line, "v": "standard", "o": [1, 1],
         "t": t, "su": None, "g": 1, "f": fid, "x": x}
    q.update(kw)
    return q


def _rid(q):
    """The hub record's offer_id for a quote (workspace_sports.record_of)."""
    return "s-" + hashlib.sha256(f"{q['p']}|{ws.offer_id(q['r'], q['p'])}".encode()).hexdigest()[:24]


def nfl_slate(t_fix):
    """(board, view, meta). meta: (platform, offer_id) -> {"kind": pickem/book, "group", "cross": epoch the price crosses or None}.
    Book rows: 10% already past the limit (pre), 70% crossing during the run (cross), 15% seen a minute ago (fresh for the run), 5% held by Sports
    itself for a far-from-even price with an old time (cap: keeps its own hold). Pick'em rows carry a 2 h old time (never held)."""
    lim = ws.price_max_age_s()
    old = iso(datetime.fromtimestamp(t_fix - 7200, timezone.utc))
    start = datetime.now(timezone.utc) + timedelta(hours=26)
    events, markets, fc, rows, meta = {}, [], {}, {}, {}
    for g in range(16):
        events[f"nfl:espn:L{g}"] = event(f"H{g:02d}", f"A{g:02d}", start + timedelta(minutes=30 * (g % 4)), "nfl")
    for i in range(N_MARKETS):
        g = i % 16
        eid, pid = f"nfl:espn:L{g}", f"nfl:player:espn:L{i}"
        st, _, line = STATS[i % len(STATS)]
        team = f"H{g:02d}" if i % 2 else f"A{g:02d}"
        po = round(0.40 + (i % 21) * 0.01, 4)
        sig = {"v": "cf-2", "ln": "over" if po > 0.5 else "under", "gr": GRADES[i % 4], "gp": "sports-gp-1"}
        qs = []
        for k, p in enumerate(("prizepicks", "underdog") + BOOKS):
            fid = f"fc-{i * 8 + k:016x}"
            fc[fid] = forecast(po, round(1 - po, 4), line + (1 if po > 0.5 else -1), line=line)
            oid = f"{p}:L{i}"
            if p in ws.PICKEM:
                q = _q(p, oid, line, fid, old, dict(sig), **({"m": [1.0, 1.0]} if p == "underdog" else {}))
                meta[(p, _rid(q))] = {"kind": "pickem", "group": "pickem", "cross": None}
            else:
                j = 4 * i + k - 2
                r = j % 20
                if r in (0, 1):
                    group, cross = "pre", t_fix - 5 - (j % 50)
                elif r == 2:
                    group, cross = "cap", None
                elif r in (3, 4, 5):
                    group, cross = "fresh", t_fix + lim - 60          # seen a minute ago: fresh for the whole run
                else:
                    group, cross = "cross", t_fix + CROSS_FROM + (j * 7) % (CROSS_TO - CROSS_FROM + 1)
                t = old if cross is None else iso(datetime.fromtimestamp(cross - lim, timezone.utc))
                q = _q(p, oid, line, fid, t, dict(CAP) if group == "cap" else dict(sig), d=[1.91, 1.91])
                meta[(p, _rid(q))] = {"kind": "book", "group": group, "cross": cross}
            qs.append(q)
        bk = [{"p": b, "l": line, "kind": "devig", "c": 0.5, "over": 1.91, "under": 1.91, "t": old, "su": None, "age": 60, "in": True, "why": None} for b in BOOKS]
        m = {"k": f"{eid}|{pid}|{st}|full_game", "e": eid, "pid": pid, "n": f"Player {i:03d}", "pos": "WR", "tm": team, "tid": f"nfl:team:espn:{team}",
             "st": st, "pr": 1, "cap": "supported", "q": qs, "kn": [], "kr": 0, "alt": 0, "promo": 0, "sc": len(qs), "hid": None,
             "mk": {"l": line, "hp": "prizepicks", "c": {"po": 0.5, "pu": 0.5, "pp": 0.0, "n": 4, "used": list(BOOKS)}, "bk": bk, "at": {}}}
        markets.append(m)
        rows[m["k"]] = {"lines": {str(line): [5, 5, 0, 10, 3, 2, 0, 5]}, "played": 12, "seasons10": [2027], "from10": iso(start), "to10": iso(start), "sd10": 9.0}
    now = iso(datetime.now(timezone.utc))
    doc = {"version": "ui-snap-1", "league": "nfl", "built_at": now, "as_of": now, "part": "primary", "secondary_markets": 0,
           "stats": {s: lbl for s, lbl, _ in STATS}, "models": [], "events": events, "injuries": {}, "markets": markets, "fc": fc}
    return doc, {"version": "ui-snap-1", "league": "nfl", "part": "view", "rule": "bv-1", "rows": rows}, meta


class Probe:
    """Hub-side view of every Sports board read and every board build (start, end, clock, forced, body)."""

    def __init__(self, monkeypatch):
        self.lock, self.calls, self.builds, self.bodies, self.local = threading.Lock(), [], [], {}, threading.local()
        real_call, real_build, real_pass = ws.call, ws._build, ws._price_age_pass

        def call(srv, path, query=None, **kw):
            t = time.time()
            out = real_call(srv, path, query, **kw)
            if path == "/api/sports/board":
                with self.lock:
                    self.calls.append((t, (query or {}).get("part"), kw.get("etag") is None, out[0] is ws._NOT_MODIFIED))
            return out

        def price_pass(lg, cands, now):
            self.local.now = now.timestamp()
            return real_pass(lg, cands, now)

        def build(srv, lg):
            s = ws._SNAP[lg]
            t0, gen0, due, warm = time.time(), s["gen"], s.get("price_due"), s["body"] is not None
            self.local.now = None
            with self.lock:
                n0 = len(self.calls)
            out = real_build(srv, lg)
            t1 = time.time()
            s = ws._SNAP[lg]
            etag = None
            if s["gen"] != gen0:
                etag = '"' + hashlib.blake2b(s["body"], digest_size=12).hexdigest() + '"'
                self.bodies[etag] = (s["body"], self.local.now, t0)
            with self.lock:
                full = any(p == "primary" and none for _, p, none, _ in self.calls[n0:])
                # forced = a warm build that read the primary part with no etag (no other `aging` cause exists in this run)
                self.builds.append({"t0": t0, "t1": t1, "forced": warm and full, "full_primary": full, "due_before": due, "new": etag,
                                    "due": s.get("price_due")})
            return out

        monkeypatch.setattr(ws, "call", call)
        monkeypatch.setattr(ws, "_price_age_pass", price_pass)
        monkeypatch.setattr(ws, "_build", build)


def _pre_send(e):
    """A connect that failed before any request byte left this client: the Windows accept backlog refused it, or every ephemeral
    port is in TIME_WAIT (WinError 10048, 11,200 closed connections per run). The server never saw a request."""
    return isinstance(e, ConnectionRefusedError) or getattr(e, "winerror", None) == 10048 or e.errno in (errno.EADDRINUSE, errno.EADDRNOTAVAIL)


def _read(port, cookie, etag, idle_s=None, before_send=None):
    """(start, end, status, ETag without -gz, pre-send retries, idle retries, client silence s). A new connection per read, as the
    other load harnesses.
    The members run in the server's own process (one GIL, one CI runner). A stall of that process between this thread's connect
    and its send leaves the server's handler reading nothing, and server.Handler.timeout (30 s) closes it with no response:
    the client sees RemoteDisconnected. A real member's request bytes are in the server's socket before its handler reads, so
    that timer cannot cut a member who sent. Such a close is retried only when this client was itself silent for >= idle_s
    (timed from the moment connect returned, so a stall before connect never counts and the silence is never over-stated), and
    _run checks the server logged at least that many idle closes; a close after a prompt send fails the test."""
    idle_s = server.Handler.timeout if idle_s is None else idle_s
    t0, tries, idle, silent = time.time(), 0, 0, 0.0
    while True:
        c = http.client.HTTPConnection("127.0.0.1", port, timeout=120)
        t_conn = t_sent = None
        try:
            h = {"Cookie": cookie, "Accept-Encoding": "gzip"}
            if etag:
                h["If-None-Match"] = etag
            try:
                c.connect()
            except OSError as e:
                if not _pre_send(e):
                    raise
                tries += 1
                if tries > 12:
                    return t0, time.time(), 0, None, tries, idle, silent
                time.sleep(min(2.0, 0.25 * tries))
                continue
            t_conn = time.time()
            if before_send:
                before_send(idle)
            c.request("GET", API + "board?sport=nfl", headers=h)
            t_sent = time.time()
            r = c.getresponse()
            r.read()
            tag = r.getheader("ETag")
            return t0, time.time(), r.status, (tag[:-4] + '"' if tag and tag.endswith('-gz"') else tag), tries, idle, silent
        except (ConnectionResetError, BrokenPipeError, ConnectionAbortedError):   # RemoteDisconnected is a ConnectionResetError
            gap = (t_sent or time.time()) - t_conn
            if gap < idle_s or idle >= 2:
                raise                                                             # the server dropped a request it had in hand
            idle, silent = idle + 1, max(silent, gap)
        finally:
            c.close()


def _pct(xs, p):
    xs = sorted(xs)
    return xs[min(len(xs) - 1, max(0, math.ceil(p / 100 * len(xs)) - 1))] if xs else float("nan")


def _rss():
    try:
        import psutil
        return psutil.Process().memory_info().rss
    except Exception:
        return None


def _held(s):
    return (s.get("grade") is None and s.get("side") is None and not s.get("units") and s.get("p_side") is None and s.get("p_over") is None
            and s.get("p_under") is None and (s.get("hold") or {}).get("short") == "Price too old" and s.get("chance_withheld") is True)


def _lettered(s):
    return s.get("grade") in GRADES and s.get("side") in ("over", "under") and (s.get("units") or 0) > 0 and s.get("p_over") is not None and not s.get("hold")


def _run(env, monkeypatch, flag):
    for f in ("SCOUT_UPGRADE", "SPORTS_UI", "SCOUT_BOARD_H2H", "SCOUT_WORKSPACE_V2"):
        monkeypatch.setenv(f, "1")
    monkeypatch.setenv("SCOUT_PRICE_AGE_HOLD_1204", flag)
    workspace_api.reset(); ws.reset()
    lim = ws.price_max_age_s()
    assert lim == 1800 and ws.PRICE_RECHECK_S == 60 and ws.BOARD_TTL == 20       # the real limiters, unpatched
    t_fix = float(int(time.time()))
    doc, view, meta = nfl_slate(t_fix)
    env.sports.boards["nfl"] = (doc, view)
    probe = Probe(monkeypatch)
    timed_out, real_log = [], server.Handler.log_error

    def log_error(self, fmt, *a):                           # the server's own record of every idle close (stdlib handle_one_request)
        if fmt.startswith("Request timed out"):
            timed_out.append(time.time())
        real_log(self, fmt, *a)
    monkeypatch.setattr(server.Handler, "log_error", log_error)
    rss0, rss_peak, stop = _rss(), [_rss() or 0], threading.Event()

    def sample():
        while not stop.is_set():
            v = _rss()
            if v:
                rss_peak[0] = max(rss_peak[0], v)
            stop.wait(0.25)
    sampler = threading.Thread(target=sample, daemon=True)
    sampler.start()

    # warm-up: the first build (cold), and proof the crossing rows are lettered, staked and priced before they cross
    st, _, code, tag0, *_ = _read(env.port, f"{whop_auth.COOKIE}=good-m0", None)
    assert code == 200, code
    W = probe.builds[0]["t0"]
    first = json.loads(probe.bodies[tag0][0])
    recs = {(r["offer"]["platform"], r["offer"]["offer_id"]): r for r in first["records"]}
    assert len(recs) == len(meta) == 6 * N_MARKETS, (len(recs), len(meta))
    crossing = [k for k, m in meta.items() if m["group"] == "cross"]
    assert crossing and all(_lettered(recs[k]["scout"]) for k in crossing), "crossing rows must carry a letter, stake and chance before they cross"
    del first, recs

    def member(i):
        cookie, etag, out = f"{whop_auth.COOKIE}=good-m{i}", None, []
        for k in range(WAVES):
            time.sleep(max(0.0, W + 5 + k * WAVE_S - time.time()))
            t0, t1, code, tag, tries, idle, silent = _read(env.port, cookie, etag)
            if code == 200:
                etag = tag
            out.append((k, t0, t1, code, tag if code in (200, 304) else None, tries, idle, silent))
        return out
    with ThreadPoolExecutor(max_workers=N) as ex:
        res = [r for out in ex.map(member, range(N)) for r in out]
    stop.set(); sampler.join(2)
    t_end = time.time()

    # ---- statuses
    codes = [r[3] for r in res]
    assert len(res) == N * WAVES
    assert set(codes) <= {200, 304}, {c: codes.count(c) for c in set(codes)}
    assert all(r[3] == 200 for r in res if r[0] == 0), "every member's first (unconditional) read is a 200"
    retries = sum(r[5] for r in res)
    idle_retries, max_silence = sum(r[6] for r in res), max(r[7] for r in res)
    assert idle_retries <= len(timed_out), (idle_retries, len(timed_out))   # each one is an idle close the server itself logged

    # ---- reads from Sports and the derived bound
    builds, calls = probe.builds, probe.calls
    B = len(builds)
    F = sum(1 for b in builds if b["forced"])
    T = builds[-1]["t0"] - builds[0]["t0"]
    full_primary = sum(1 for _, p, none, _ in calls if p == "primary" and none)
    bound_B, bound_F = math.floor(T / ws.BOARD_TTL) + 1, math.floor(T / ws.PRICE_RECHECK_S)
    assert B <= bound_B, (B, bound_B, T)
    assert F <= bound_F, (F, bound_F, T)
    for b in builds[1:]:                                    # a forced read happens exactly when the served board's price_due has passed
        if b["forced"]:
            assert flag != "0" and b["due_before"] is not None and b["due_before"] <= b["t1"], b
        else:
            assert flag == "0" or b["due_before"] is None or b["due_before"] > b["t0"], b
    assert full_primary == 1 + F, (full_primary, F)
    assert len(calls) == 3 * (1 + F) + 2 * (B - 1 - F), (len(calls), B, F)
    forced_starts = [b["t0"] for b in builds if b["forced"]]
    gaps = [b - a for a, b in zip([W] + forced_starts, forced_starts)]
    assert all(g >= ws.PRICE_RECHECK_S for g in gaps), gaps
    starts = [b["t0"] for b in builds]
    assert all(b - a >= ws.BOARD_TTL for a, b in zip(starts, starts[1:])), starts

    # ---- what every distinct body served says about every row
    last_cross = max(m["cross"] for m in meta.values() if m["group"] == "cross")
    served = {r[4] for r in res if r[4]}
    assert served <= set(probe.bodies), served - set(probe.bodies)
    checked = 0
    for tag, (body, now_b, _) in probe.bodies.items():
        out = {(r["offer"]["platform"], r["offer"]["offer_id"]): r["scout"] for r in json.loads(body)["records"]}
        assert set(out) == set(meta)
        for k, m in meta.items():
            s = out[k]
            if m["group"] == "cap":
                assert s["hold"] and s["hold"]["short"] != "Price too old" and s.get("grade") is None, s      # Sports' own hold stays
            elif m["kind"] == "pickem":
                assert _lettered(s), s                                                                          # never held for age
            elif flag == "0":
                assert _lettered(s), (k, s)                                                                     # main: no hub hold
            else:
                assert now_b is not None
                assert (_held(s) if now_b > m["cross"] else _lettered(s)), (k, m, now_b, s)                   # exact at the build clock
            checked += 1
    exposure = 0.0
    if flag != "0":
        crosses = sorted(m["cross"] for m in meta.values() if m["group"] == "cross")
        for r in res:
            now_b = probe.bodies[r[4]][1]
            j = bisect.bisect_right(crosses, now_b)
            if j < len(crosses) and crosses[j] < r[1]:
                exposure = max(exposure, r[1] - crosses[j])                    # a crossed price this response still showed lettered
        max_build = max(b["t1"] - b["t0"] for b in builds)
        grace = ws.PRICE_RECHECK_S + ws.BOARD_TTL + WAVE_S + max_build + 1.0
        assert exposure <= grace, (exposure, grace)
        assert F >= 1 and len(probe.bodies) >= 2
        done = next(b for b in builds if b["new"] and probe.bodies[b["new"]][1] > last_cross)                # every crossing held
        assert not any(b["forced"] for b in builds if b["t0"] > done["t0"]), "no forced read after the last crossing is held"
        last = json.loads(probe.bodies[res[-1][4]][0]) if res[-1][4] else None
        n_held = sum(1 for r in last["records"] if _held(r["scout"])) if last else 0
        assert n_held == sum(1 for m in meta.values() if m["group"] in ("pre", "cross")), n_held
    else:
        assert F == 0 and full_primary == 1 and ws._SNAP["nfl"].get("price_due") is None and len(probe.bodies) == 1

    # ---- latency: per wave, classed by what the build in that wave did
    lat_by = {"all": [], "no build (304 from cache)": [], "TTL build (Sports 304)": [], "forced re-read": []}
    for k in range(WAVES):
        rs = [r for r in res if r[0] == k]
        lo, hi = min(r[1] for r in rs), max(r[2] for r in rs)
        bs = [b for b in builds if lo - 0.5 <= b["t0"] <= hi]
        cls = "forced re-read" if any(b["forced"] for b in bs) else ("TTL build (Sports 304)" if bs else "no build (304 from cache)")
        lat = [r[2] - r[1] for r in rs]
        lat_by[cls] += lat
        lat_by["all"] += lat
    lat_by = {k: v for k, v in lat_by.items() if v}
    forced_ms = [round((b["t1"] - b["t0"]) * 1000) for b in builds if b["forced"]]
    ttl_ms = [round((b["t1"] - b["t0"]) * 1000) for b in builds[1:] if not b["forced"]]
    out = {"flag": flag, "requests": len(res), "200": codes.count(200), "304": codes.count(304), "retries": retries,
           "idle_retries": idle_retries, "max_client_silence_s": round(max_silence, 1), "server_idle_closes": len(timed_out), "B": B, "bound_B": bound_B,
           "F": F, "bound_F": bound_F, "T": round(T, 1), "full_primary": full_primary, "sports_board_calls": len(calls),
           "bodies": len(probe.bodies), "rows": len(meta), "checked": checked, "exposure_s": round(exposure, 1),
           "cold_build_ms": round((builds[0]["t1"] - builds[0]["t0"]) * 1000), "forced_build_ms": forced_ms, "ttl_build_ms": ttl_ms,
           "rss_growth_mb": None if rss0 is None else round((rss_peak[0] - rss0) / 1e6, 1), "run_s": round(t_end - W, 1),
           "lat": {k: (round(_pct(v, 50) * 1000), round(_pct(v, 95) * 1000), round(max(v) * 1000), len(v)) for k, v in lat_by.items()}}
    RESULTS[flag] = out
    print(f"\nSCOUT_PRICE_AGE_HOLD_1204={flag}: {json.dumps(out, indent=1)}")
    return out


def test_700_members_while_book_prices_cross_the_limit(big_queue, env, monkeypatch):
    out = _run(env, monkeypatch, "1")
    assert out["lat"]["all"][2] < 60000, out["lat"]


class _Stub(http.server.BaseHTTPRequestHandler):
    """The stdlib request loop server.Handler runs on (it overrides no part of it), with a short idle timeout."""
    protocol_version, timeout, drop, closes = "HTTP/1.1", 0.3, False, []

    def log_message(self, *a):
        pass

    def log_error(self, fmt, *a):
        if fmt.startswith("Request timed out"):
            _Stub.closes.append(time.time())

    def do_GET(self):
        if _Stub.drop:                                  # a server that drops a request it has read, with no response
            self.close_connection = True
            return
        self.send_response(200)
        self.send_header("ETag", '"x"')
        self.send_header("Content-Length", "2")
        self.end_headers()
        self.wfile.write(b"{}")


@pytest.fixture
def stub(monkeypatch):
    monkeypatch.setattr(_Stub, "drop", False)
    monkeypatch.setattr(_Stub, "closes", [])
    srv = http.server.ThreadingHTTPServer(("127.0.0.1", 0), _Stub)
    srv.daemon_threads = True
    threading.Thread(target=srv.serve_forever, daemon=True).start()
    yield srv.server_address[1]
    srv.shutdown()
    srv.server_close()


def test_harness_retries_only_a_client_that_was_silent_past_the_idle_timeout(stub):
    """The CI failure of 2026-12-04 (run 47433624523): this client connected, then sent nothing for the server's idle timeout;
    the server logged 'Request timed out' and closed. The read is retried, counted, and matched by the server's own log."""
    _, _, code, tag, tries, idle, silent = _read(stub, "c=1", None, idle_s=_Stub.timeout,
                                                 before_send=lambda n: time.sleep(3 * _Stub.timeout) if n == 0 else None)
    assert (code, tag, tries, idle) == (200, '"x"', 0, 1) and silent >= _Stub.timeout
    assert len(_Stub.closes) == 1


def test_harness_still_fails_when_the_server_drops_a_prompt_request(stub):
    """A close without a response after a prompt send is a server failure: never retried."""
    _Stub.drop = True
    with pytest.raises(ConnectionResetError):          # http.client.RemoteDisconnected
        _read(stub, "c=1", None, idle_s=_Stub.timeout)
    assert _Stub.closes == []


def test_server_idle_timeout_never_cuts_a_member_who_sent(env, monkeypatch):
    """The production claim behind the harness rule: server.Handler.timeout only measures a client's silence. A member whose
    request is in the socket waits on a board build longer than that timeout and still gets the board (no idle close)."""
    for f in ("SCOUT_UPGRADE", "SPORTS_UI", "SCOUT_BOARD_H2H", "SCOUT_WORKSPACE_V2"):
        monkeypatch.setenv(f, "1")
    monkeypatch.setenv("SCOUT_PRICE_AGE_HOLD_1204", "1")
    workspace_api.reset(); ws.reset()
    doc, view, _ = nfl_slate(float(int(time.time())))
    env.sports.boards["nfl"] = (doc, view)
    monkeypatch.setattr(server.Handler, "timeout", 0.5)
    closes, real_build, real_log = [], ws._build, server.Handler.log_error
    monkeypatch.setattr(server.Handler, "log_error",
                        lambda self, fmt, *a: closes.append(fmt) if fmt.startswith("Request timed out") else real_log(self, fmt, *a))
    monkeypatch.setattr(ws, "_build", lambda srv, lg: (time.sleep(4 * server.Handler.timeout), real_build(srv, lg))[1])
    t0, t1, code, tag, tries, idle, _ = _read(env.port, f"{whop_auth.COOKIE}=good-m0", None)
    assert code == 200 and tag and (tries, idle) == (0, 0) and t1 - t0 >= 4 * server.Handler.timeout, (code, t1 - t0)
    assert closes == []


def test_700_members_rollback_reads_by_etag_only(big_queue, env, monkeypatch):
    out = _run(env, monkeypatch, "0")
    assert out["lat"]["all"][2] < 60000, out["lat"]
    if "1" in RESULTS:
        on = RESULTS["1"]
        print("\nlatency ms (p50, p95, max, n)  flag=1 vs flag=0")
        for k in sorted(set(on["lat"]) | set(out["lat"])):
            print(f"  {k:28s} {on['lat'].get(k)}  |  {out['lat'].get(k)}")
