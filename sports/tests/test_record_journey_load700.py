"""Load coverage 2026-12-03 (Codex decision G), sports-service side: 700 members, each with its own member token, at once on
the REAL sports HTTP server (service.Server, the production slot cap) reading what the pending record repairs change:
  - the public Results file (GET /api/sports/results/public): PR #109 made its build read shown_cf marks
    (results_public._rows_from -> shown.fallback_many). That read is build-time only (the sheets job); a member request
    serves the written file, so 700 members cost zero builds and zero shown.db reads;
  - the tennis settled chance-band record (GET /api/sports/expansion/record?sport=tennis -> expansion_settle.record): the
    tennis repair (Codex decision F: identity dedupe, hidden demon / goblin offers out of member bands) changes what
    record() counts; this pins that 700 members on a warm record cost no store scan, and records what a COLD record costs.
A 503 sports_busy (slot cap, Retry-After) is retried as a real page does (as cs2_scout_ops/load700.py does); every final
answer must be 200 and the busy count is printed. Fixture world only (no network); every id and chance is a TEST FIXTURE."""
import http.client
import json
import threading
import time
import urllib.parse
from concurrent.futures import ThreadPoolExecutor

import pytest

from sports import authtoken, expansion_forecasts, expansion_settle as es, results_public, service, store
from sports.model import shown
from sports.tests.test_picks import con, tw  # noqa: F401 - the pick-check world (its own store connection)
from sports.tests.test_ui_snapshots import NOW, built  # noqa: F401 - the shared built world

N = 700
SECRET = "k" * 40


def _seed_tennis(n):
    """n tennis forecasts with a review each; every fifth a PrizePicks demon/goblin (letter_basis chance_payout_unknown)."""
    with expansion_forecasts.connect("tennis") as c:
        for i in range(n):
            hidden = i % 5 == 0
            p = 0.51 + (i % 17) * 0.01
            f = {"id": f"t{i}", "p_side": p, "side": "over" if i % 2 else "under", "grade": "A" if p >= 0.6 else "B",
                 "line": 2.5, "stat": "aces", "scope": "full_game", "platform": "prizepicks" if hidden or i % 3 else "underdog",
                 "letter_basis": "chance_payout_unknown" if hidden else "chance", "made_at": "2026-11-20T00:00:00Z",
                 "identity": {"event_id": f"ev{i // 2}", "player_id": f"pl{i}"}}
            c.execute("INSERT INTO forecasts VALUES (?,?,?,?,?,?)", (f"t{i}", f"k{i}", "atp.1", f"ev{i // 2}", "2026-11-20T00:00:00Z", json.dumps(f)))
            actual = 1 + i % 5
            outcome = "push" if actual == 2.5 else "over" if actual > 2.5 else "under"
            c.execute("INSERT INTO reviews VALUES (?,?,?,?)", (f"t{i}-r0", f"t{i}", "2026-11-21T00:00:00Z",
                                                                json.dumps({"actual": actual, "outcome": outcome})))
        c.commit()


@pytest.fixture
def world(built, monkeypatch, tmp_path):        # noqa: F811
    monkeypatch.setenv("SPORTS_TOKEN_SECRET", SECRET)
    monkeypatch.delenv("SPORTS_TOKEN_SECRET_PREV", raising=False)
    monkeypatch.setenv("SPORTS_API", "1")
    monkeypatch.delenv("SPORTS_API_MODE", raising=False)
    monkeypatch.setenv("SCOUT_TENNIS_ENABLED", "1")
    monkeypatch.setenv("SCOUT_EXPANSION_DATA_DIR", str(tmp_path / "expansion"))
    from sports import web
    monkeypatch.setattr(web, "_CACHE", {})
    monkeypatch.setattr(es, "_RECORD", {})
    monkeypatch.setattr(es, "_RECORD_BUSY", set())
    _seed_tennis(400)
    con = store.connect()
    results_public.build(con, now=NOW)
    con.close()
    counts, lock = {"build": 0, "fallback_many": 0, "get_many": 0, "record": 0}, threading.Lock()

    def counted(name, fn, slow=0.0):
        def run(*a, **k):
            with lock:
                counts[name] += 1
            if slow:
                time.sleep(slow)
            return fn(*a, **k)
        return run
    monkeypatch.setattr(results_public, "build", counted("build", results_public.build))      # never in a member request
    monkeypatch.setattr(shown, "fallback_many", counted("fallback_many", shown.fallback_many))  # #109: build-time only
    monkeypatch.setattr(shown, "get_many", counted("get_many", shown.get_many))
    monkeypatch.setattr(es, "record", counted("record", es.record, slow=0.05))                 # a real scan takes time
    monkeypatch.setattr(service, "_STATE", {"draining": False})
    monkeypatch.setattr(service, "STATS", dict(service.STATS))
    srv = service.Server(("127.0.0.1", 0))                                                     # production slot cap
    threading.Thread(target=srv.serve_forever, daemon=True).start()
    yield srv.server_address[1], counts
    srv.shutdown()
    srv.server_close()


def _get(port, path, token, tries=8):
    """-> (final status, body, 503-busy answers seen). A 503 sports_busy is retried after a short wait (Retry-After)."""
    busy = 0
    for k in range(tries):
        try:
            c = http.client.HTTPConnection("127.0.0.1", port, timeout=60)
            c.request("GET", path, headers={"Authorization": "Bearer " + token, "Accept-Encoding": "identity"})
            r = c.getresponse()
            raw = r.read()
            c.close()
        except (ConnectionRefusedError, ConnectionResetError, http.client.RemoteDisconnected):
            time.sleep(min(2.0, 0.25 * (k + 1)))
            continue
        if r.status == 503 and b"sports_busy" in raw and k < tries - 1:
            busy += 1
            time.sleep(0.5 + 0.1 * k)
            continue
        return r.status, raw, busy
    return 0, b"", busy


PATHS = ("/api/sports/results/public", "/api/sports/expansion/record?sport=tennis")


def _crowd(port, paths):
    toks = [authtoken.mint(f"whop_member_{i}", "member")["token"] for i in range(N)]

    def member(i):
        t0 = time.time()
        out = [_get(port, p, toks[i]) for p in paths]
        return out, time.time() - t0
    with ThreadPoolExecutor(max_workers=N) as ex:
        return list(ex.map(member, range(N)))


def test_700_members_read_the_record_files_with_no_build_and_no_scan(world):
    port, counts = world
    st, body, _ = _get(port, PATHS[1], authtoken.mint("whop_primer", "member")["token"])      # the esports side's first read
    assert st == 200 and json.loads(body)["forecasts"] > 0 and counts["record"] == 1
    for k in counts:
        counts[k] = 0
    t0 = time.time()
    res = _crowd(port, PATHS)
    took = time.time() - t0
    codes = [st for out, _ in res for st, _, _ in out]
    busy = sum(b for out, _ in res for _, _, b in out)
    lat = sorted(t for _, t in res)
    print(f"\nsports load700: {took:.1f} s, member p50 {lat[N // 2]:.2f} s p95 {lat[int(N * .95)]:.2f} s max {lat[-1]:.2f} s; "
          f"busy retries {busy}; counts {counts}; peak inflight {service.STATS.get('peak_inflight')}")
    assert codes.count(200) == len(codes) == N * len(PATHS), {c: codes.count(c) for c in set(codes)}
    assert counts == {"build": 0, "fallback_many": 0, "get_many": 0, "record": 0}, counts       # file reads only
    bodies = {p: {b for out, _ in res for (st, b, _), q in zip(out, PATHS) if q == p} for p in PATHS}
    assert all(len(v) == 1 for v in bodies.values())                                           # one answer for everyone
    rec = json.loads(next(iter(bodies[PATHS[1]])))
    assert {b["name"] for b in rec["bands"]} == {"50-55%", "55-60%", "60-65%", "65%+"}
    if "corrections" in rec:        # the tennis repair (Codex F, claude/tennis-record-1203): its shape switches this on
        assert rec["basis"] == "unique_prop" and rec["corrections"]["left_out_hidden"] == 400 // 5, rec   # demon / goblin out
        assert all(isinstance(b.get("quotes"), dict) for b in rec["bands"]) and rec["quotes"] >= rec["forecasts"], rec
    doc = json.loads(next(iter(bodies[PATHS[0]])))
    assert doc["version"] == "rp-2" and "nba" in doc["leagues"]
    assert took < 150, took


@pytest.mark.xfail(strict=True, raises=AssertionError,
                   reason="expansion_settle.http_record has no in-flight guard while its cache is EMPTY: every concurrent "
                          "first caller runs record() (two full forecasts.db scans on main; three with the tennis repair's "
                          "corrections table, claude/tennis-record-1203). Warm reads are one scan per RECORD_TTL. Found "
                          "2026-12-03 (load coverage); in production the esports side reaches it through "
                          "workspace_api._slip_table's single flight, so it sees 1-2 callers. The fix is to make the other "
                          "cold callers WAIT for the one fill (there is no result to serve yet). Remove this xfail then. "
                          "raises=AssertionError: a setup / fixture error is a real failure, never absorbed as XFAIL.")
def test_a_cold_record_is_scanned_once_for_a_burst_of_members(world, monkeypatch):
    port, counts = world
    entered, three, lock = [0], threading.Event(), threading.Lock()
    real = es.record

    def gated(sport):
        """Held until a third caller is inside (or 5 s): the outcome never depends on how fast a runner schedules threads.
        With a single-flight cold fill only one caller ever enters, waits out the 5 s and the test passes (XPASS = fixed)."""
        with lock:
            entered[0] += 1
            if entered[0] >= 3:
                three.set()
        three.wait(5)
        return real(sport)
    monkeypatch.setattr(es, "record", gated)
    toks = [authtoken.mint(f"whop_cold_{i}", "member")["token"] for i in range(48)]
    go = threading.Event()

    def member(i):
        go.wait()
        return _get(port, PATHS[1], toks[i])[0]
    with ThreadPoolExecutor(max_workers=48) as ex:
        futs = [ex.submit(member, i) for i in range(48)]
        time.sleep(0.2)
        go.set()
        codes = [f.result() for f in futs]
    print(f"\ncold record burst: 48 members, record() scans {entered[0]}")
    assert codes.count(200) == 48
    assert entered[0] <= 2, entered


def test_700_members_check_picks_over_http(tw, monkeypatch):          # noqa: F811
    """GET/POST /api/sports/picks/check: the request-time check every esports recheck / track reaches (workspace_sports.live_check,
    single flight per leg there). #109 (displayed_source / calibration block) and #110 (research_grade on P(side | no push))
    change sports/picks.check, which runs per request here (no single flight on this side; the read pool is bounded)."""
    from sports.tests.test_picks import _item
    con, legs = tw
    monkeypatch.setenv("SPORTS_TOKEN_SECRET", SECRET)
    monkeypatch.delenv("SPORTS_TOKEN_SECRET_PREV", raising=False)
    monkeypatch.setenv("SPORTS_API", "1")
    monkeypatch.delenv("SPORTS_API_MODE", raising=False)
    monkeypatch.setattr(service, "_STATE", {"draining": False})
    monkeypatch.setattr(service, "STATS", dict(service.STATS))
    from sports import picks
    n, lock, real = [0], threading.Lock(), picks.check

    def counted(*a, **k):
        with lock:
            n[0] += 1
        return real(*a, **k)
    monkeypatch.setattr(picks, "check", counted)
    srv = service.Server(("127.0.0.1", 0))
    threading.Thread(target=srv.serve_forever, daemon=True).start()
    port = srv.server_address[1]
    items = [[_item(*legs["h1"])], [_item(*legs["h2"], side="under")]]
    toks = [authtoken.mint(f"whop_chk_{i}", "member")["token"] for i in range(N)]
    try:
        def member(i):
            q = urllib.parse.quote(json.dumps(items[i % 2], separators=(",", ":")))
            return _get(port, f"/api/sports/picks/check?picks={q}", toks[i])
        t0 = time.time()
        with ThreadPoolExecutor(max_workers=N) as ex:
            res = list(ex.map(member, range(N)))
        took = time.time() - t0
    finally:
        srv.shutdown()
        srv.server_close()
    busy = sum(b for _, _, b in res)
    print(f"\nsports picks/check load700: {took:.1f} s; busy retries {busy}; picks.check runs {n[0]}; "
          f"peak inflight {service.STATS.get('peak_inflight')}")
    assert [st for st, _, _ in res].count(200) == N, {st for st, _, _ in res}
    assert all(json.loads(b)["results"][0]["ok"] for _, b, _ in res)
    # every request reached the check, and never more than once (a shared / single-flight check may later make it fewer)
    assert 1 <= n[0] <= N, n
    assert service.STATS.get("peak_inflight", 0) <= service.THREADS
    assert took < 150, took
