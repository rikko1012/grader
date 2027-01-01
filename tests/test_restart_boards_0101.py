"""restart-boards-0101 (SCOUT_RESTART_BOARDS_0101, default on; "0" = exact prior behavior):
during a sports-service restart/outage, keep serving the last verified board of every sports-backed
league strictly inside its existing deadlines (price_due / KEEP_S / SNAPSHOT_MAX_AGE_S / hard /
until / proof_until / comparisons_end) while the warmer retries in the background, instead of
failing with 503 board_unavailable (workspace_expansion) or stalling into 503 board_starting
(league_ready past 110 s).

Never extends any deadline, never serves expired quotes/history/proofs, never bypasses holds,
switches, retired NHL publications, or newer upstream publications. Made-up names only.
"""
import gzip
import json
import threading
import time

import pytest

import board_handoff
import league_cut
import league_ready as lr
import self_audit
import server
import supplemental_quotes as sq
import units_all
import workspace_api
import workspace_expansion as we
import workspace_newsports as wn
import workspace_ready as wr

FLAG = "SCOUT_RESTART_BOARDS_0101"


def _clear_shared():
    with server._RG:
        server._RESULTS.clear()
        server._INFLIGHT.clear()


def _text(e):
    if e["raw"] is not None:
        return e["raw"]
    return server.brotli.decompress(e["br"]) if e["br"] else gzip.decompress(e["gz"])


def _seed_expansion(sport, now, *, price_due_offset=240.0, size=3000):
    body = json.dumps({"sport": sport, "records": [{"id": f"{sport}-r1", "player": "Player Alpha"}],
                       "pad": "x" * size}).encode()
    snap = {
        "etag": f'"{sport}-v1"',
        "good_until": now + we.SAME_S,
        "price_due": None if price_due_offset is None else now + price_due_offset,
        "body": body,
        "index": {},
        "props": {},
        "at": now,
        "images": {},
        "feeds": {},
        "ua": units_all.key(),
        "pending": {},
        "pending_cards": {},
        "ladder_pages": {},
        "ladder_links": {},
        "hold_rev": 1,
    }
    we._SNAP[sport] = snap
    return snap


def _seed_newsport(sport, now, *, price_due_offset=240.0, history_offset=240.0, dfs_offset=240.0,
                   pub=1, size=3000):
    body = json.dumps({"sport": sport, "records": [{"id": f"{sport}-r1", "player": "Player Beta"}],
                       "pad": "x" * size}).encode()
    snap = {
        "body": body,
        "at": now,
        "built_at": now,
        "price_due": now + price_due_offset,
        "price_flags": wn._price_flags(sport),
        "hold_rev": 1,
        "pub": pub,
        "feeds": {},
    }
    if sport == "nhl":
        snap["history_until"] = now + history_offset
    if sport == "cbb":
        snap["dfs_until"] = now + dfs_offset
    wn._SNAP[sport] = snap
    return snap


@pytest.fixture
def restart_env(monkeypatch):
    lr.reset()
    we.reset()
    wn.reset()
    league_cut.reset()
    board_handoff.reset()
    _clear_shared()
    now = [1_800_000_000.0]
    inputs = [(), (), None, None, ()]
    monkeypatch.setattr(sq, "CACHE", {})
    monkeypatch.setattr(sq, "_inputs", lambda sport, t: tuple(inputs))
    monkeypatch.setattr(self_audit, "enabled", lambda: False)
    monkeypatch.setattr(lr.time, "time", lambda: now[0])
    monkeypatch.setattr(we.time, "time", lambda: now[0])
    monkeypatch.setattr(wn.time, "time", lambda: now[0])
    monkeypatch.setattr(server.time, "time", lambda: now[0])
    monkeypatch.setenv("SCOUT_SOCCER_ENABLED", "1")
    monkeypatch.setenv("SCOUT_TENNIS_ENABLED", "1")
    for sp in wn.NEW_SPORTS:
        monkeypatch.setenv(wn.SWITCH_PREFIX + sp.upper(), "1")
    yield {"now": now, "inputs": inputs}
    lr.reset()
    we.reset()
    wn.reset()
    league_cut.reset()
    board_handoff.reset()
    _clear_shared()


@pytest.mark.parametrize("sport", ["soccer", "tennis"])
def test_expansion_snapshot_survives_sports_restart_inside_price_due_and_refuses_past_it(
        restart_env, monkeypatch, sport):
    """Reproduces the 07:45:30Z (+92s) soccer/tennis board_unavailable outage:
    OFF returns None as soon as srv.shared expires and _build raises Down.
    ON keeps the verified snapshot strictly until price_due, never mutating clocks or extending deadlines."""
    now = restart_env["now"]
    snap = _seed_expansion(sport, now[0], price_due_offset=240.0)
    orig_at, orig_due = snap["at"], snap["price_due"]

    def down(_srv, _sport):
        raise we.Down("sports restarting")

    monkeypatch.setattr(we, "_build", down)

    # Advance past srv.shared 20s TTL + 60s stale window (simulating 07:45:30Z = +92s, +150s, +173s)
    for dt in (92.0, 150.0, 173.0):
        now[0] = orig_at + dt
        _clear_shared()
        monkeypatch.setenv(FLAG, "0")
        assert we.snapshot(server, sport) is None

        _clear_shared()
        monkeypatch.setenv(FLAG, "1")
        got = we.snapshot(server, sport)
        assert got is snap
        assert got["at"] == orig_at and got["price_due"] == orig_due  # clocks never extended

    # A quote_only fallback snapshot must NEVER use outage fallback (keeps recovery path exact)
    snap["quote_only"] = True
    now[0] = orig_at + 92.0
    _clear_shared()
    assert we.snapshot(server, sport) is None
    snap.pop("quote_only", None)

    # Past OUTAGE_MAX_AGE_S (180s): MUST refuse even before price_due
    now[0] = orig_at + we.OUTAGE_MAX_AGE_S + 0.5
    _clear_shared()
    assert we.snapshot(server, sport) is None

    # Earlier price_due (< 180s): MUST refuse at exact price_due (never extends quotes)
    snap["price_due"] = orig_at + 120.0
    now[0] = orig_at + 120.0
    _clear_shared()
    assert we.snapshot(server, sport) is None


@pytest.mark.parametrize("sport", ["soccer", "tennis"])
def test_expansion_empty_snapshot_bounded_by_keep_s_and_policy_change(restart_env, monkeypatch, sport):
    """An empty soccer/tennis snapshot (price_due is None) is bounded by KEEP_S (150s) and units_all key."""
    now = restart_env["now"]
    snap = _seed_expansion(sport, now[0], price_due_offset=None)
    t0 = snap["at"]
    monkeypatch.setattr(we, "_build", lambda _srv, _s: (_ for _ in ()).throw(we.Down("down")))
    monkeypatch.setenv(FLAG, "1")

    now[0] = t0 + we.KEEP_S - 1.0
    _clear_shared()
    assert we.snapshot(server, sport) is snap

    # Policy change must refuse immediately
    snap["ua"] = ("other-policy",)
    _clear_shared()
    assert we.snapshot(server, sport) is None
    snap["ua"] = units_all.key()

    # Past KEEP_S must refuse immediately
    now[0] = t0 + we.KEEP_S + 1.0
    _clear_shared()
    assert we.snapshot(server, sport) is None


@pytest.mark.parametrize("sport", ["soccer", "tennis"])
def test_league_ready_expansion_serves_through_restart_past_110s_and_refuses_all_invalidations(
        restart_env, monkeypatch, sport):
    """Across +92s..+173s of a sports restart, soccer/tennis prepared answers stay 200 inside
    price_due & OUTAGE_MAX_AGE_S (180s) instead of hitting 503 board_unavailable, avoid per-request
    rebuild storms via FRESH_S reuse, and refuse holds, switches, gone sources, and expiry."""
    now = restart_env["now"]
    snap = _seed_expansion(sport, now[0], price_due_offset=240.0)
    t0 = now[0]
    down = [False]
    builds = [0]

    def build_upstream(_srv, _sp):
        if down[0]:
            raise we.Down("sports restarting")
        return 200, we._SNAP[_sp]["body"]

    monkeypatch.setattr(we, "_build", build_upstream)

    def make(srv, sp):
        builds[0] += 1
        s = we.snapshot(srv, sp)
        return (s["body"], s) if s else (None, None)

    monkeypatch.setenv(FLAG, "1")
    first = lr.answer(server, sport, make)
    assert first is not None and builds[0] == 1

    # Sports server restarts: down from +10s through +173s.
    # At +92s (< 110s): normal grace keeps `first`.
    down[0] = True
    now[0] = t0 + 92.0
    _clear_shared()
    assert lr.answer(server, sport, make) is first and builds[0] == 1

    # Switch OFF at +124s reproduces the exact pre-fix 503 board_unavailable failure!
    monkeypatch.setenv(FLAG, "0")
    now[0] = t0 + 124.0
    _clear_shared()
    assert lr.answer(server, sport, make) is None
    lr._FAILED.clear()

    # Switch ON at +124s: one verified outage rebuild succeeds (200), then subsequent reads
    # within FRESH_S (15s) reuse it with 0 extra builds!
    monkeypatch.setenv(FLAG, "1")
    builds_before = builds[0]
    now[0] = t0 + 124.0
    _clear_shared()
    rebuilt = lr.answer(server, sport, make)
    assert rebuilt is not None and _text(rebuilt) == snap["body"]
    assert builds[0] == builds_before + 1

    for dt in (125.0, 130.0, 138.0):
        now[0] = t0 + dt
        got = lr.answer(server, sport, make)
        assert got is rebuilt and builds[0] == builds_before + 1 and sport in lr._DUE

    # 1) Hold change -> refuses immediately (and rebuild fails closed if hold changes during _make)
    now[0] = t0 + 126.0
    assert lr._still_valid_on_outage(sport, rebuilt, now[0])
    monkeypatch.setitem(self_audit._STATE, "gen", self_audit._STATE["gen"] + 1)
    assert not lr._still_valid_on_outage(sport, rebuilt, now[0])
    monkeypatch.setitem(self_audit._STATE, "gen", self_audit._STATE["gen"] - 1)

    # 2) Switch change -> refuses immediately
    monkeypatch.setenv("SCOUT_PRICE_COMPARISON", "0")
    assert not lr._still_valid_on_outage(sport, rebuilt, now[0])
    monkeypatch.delenv("SCOUT_PRICE_COMPARISON", raising=False)

    # 3) Price source withdrawn -> refuses immediately
    rebuilt["have"] = {"secondary"}
    assert not lr._still_valid_on_outage(sport, rebuilt, now[0])
    rebuilt["have"] = set()

    # 4) proof_until expired -> refuses immediately
    rebuilt["proof_until"] = t0 + 125.0
    assert not lr._still_valid_on_outage(sport, rebuilt, now[0])
    rebuilt["proof_until"] = None

    # 5) Past OUTAGE_MAX_AGE_S (180s) -> refuses immediately with None (503)
    now[0] = t0 + we.OUTAGE_MAX_AGE_S + 1.0
    _clear_shared()
    assert lr.answer(server, sport, make) is None
    lr._FAILED.clear()

    # 6) Sports recovers with a fresh snapshot -> serves new board!
    down[0] = False
    now[0] = t0 + 190.0
    fresh = _seed_expansion(sport, now[0], price_due_offset=240.0, size=3100)
    _clear_shared()
    recovered = lr.answer(server, sport, make)
    assert recovered is not None and _text(recovered) == fresh["body"]


@pytest.mark.parametrize("sport", ["cfb", "cbb", "wnba", "mlb", "valorant", "cod"])
def test_league_ready_newsports_prevent_rebuild_storm_past_110s_inside_snapshot_max_age(
        restart_env, monkeypatch, sport):
    """After a sports restart passes 110 s (wr.BOARD_S), the first read does one verified rebuild
    (preserving test_league_live_0101 & hold checks), and then ON reuses that freshly verified
    outage copy for FRESH_S (15 s) with 0 extra rebuilds — preventing the per-request rebuild storm
    that stalled into 503 board_starting at 07:46:02Z..07:46:51Z — while refusing every deadline."""
    now = restart_env["now"]
    snap = _seed_newsport(sport, now[0], price_due_offset=240.0, history_offset=240.0, dfs_offset=240.0)
    t0 = now[0]
    slow = [False]
    stall = threading.Event()
    builds = [0]

    monkeypatch.setattr(board_handoff, "FIRST_WAIT_S", 0.08)
    monkeypatch.setattr(league_cut, "MORE_S", 0.05)

    def make(_srv, sp):
        builds[0] += 1
        if slow[0]:
            stall.wait(1.0)
            return None, None
        s = wn._SNAP.get(sp)
        return (s["body"], s) if s else (None, None)

    monkeypatch.setenv(FLAG, "1")
    first = lr.answer(server, sport, make)
    assert first is not None and builds[0] == 1

    # First read past 110s performs ONE verified outage rebuild (rebuilt["at"] = t0 + 124).
    now[0] = t0 + 124.0
    rebuilt = lr.answer(server, sport, make)
    assert rebuilt is not None and rebuilt is not first and builds[0] == 2

    # Subsequent reads within FRESH_S (15s) while sports is still slow/restarting:
    # ON serves `rebuilt` immediately with 0 extra builds and 0 board_starting!
    slow[0] = True
    for dt in (125.0, 130.0, 138.0):
        now[0] = t0 + dt
        got = lr.answer(server, sport, make)
        assert got is rebuilt and builds[0] == 2 and sport in lr._DUE

    # Switch OFF at +126s immediately triggers another rebuild on every request -> stalls into NotYet!
    monkeypatch.setenv(FLAG, "0")
    now[0] = t0 + 126.0
    with pytest.raises(board_handoff.NotYet):
        lr.answer(server, sport, make)
    stall.set()
    for _ in range(50):
        if sport not in lr._RUNS:
            break
        time.sleep(0.01)
    stall.clear()
    lr._FAILED.clear()

    # Switch ON again: verify strict deadline refusals!
    monkeypatch.setenv(FLAG, "1")
    now[0] = t0 + 126.0
    assert lr.answer(server, sport, make) is rebuilt

    # Past SNAPSHOT_MAX_AGE_S (180s): MUST refuse!
    rebuilt["at"] = t0 + 175.0  # even if recently rebuilt, SNAPSHOT_MAX_AGE_S is absolute
    now[0] = t0 + wn.SNAPSHOT_MAX_AGE_S + 0.5
    assert not lr._still_valid_on_outage(sport, rebuilt, now[0])
    rebuilt["at"] = t0 + 124.0

    # Sport-specific deadlines inside 180s MUST refuse immediately
    now[0] = t0 + 126.0
    if sport == "cbb":
        snap["dfs_until"] = t0 + 125.0
        assert not lr._still_valid_on_outage(sport, rebuilt, now[0])
        snap["dfs_until"] = t0 + 240.0

    # A changed upstream body (new publication arrived) MUST NOT use outage shortcut!
    snap_new = _seed_newsport(sport, t0 + 126.0, pub=2, size=3100)
    assert not lr._still_valid_on_outage(sport, rebuilt, now[0])
    slow[0] = False
    recovered = lr.answer(server, sport, make)
    assert recovered is not None and _text(recovered) == snap_new["body"]


def test_nhl_keeps_its_own_110s_limit(restart_env, monkeypatch):
    """NHL keeps its existing 110 s age bound (test_nhl_delivery_1230); _still_valid_on_outage never bypasses it."""
    now = restart_env["now"]
    _seed_newsport("nhl", now[0], price_due_offset=240.0, history_offset=240.0)
    t0 = now[0]
    monkeypatch.setenv(FLAG, "1")
    e = lr.answer(server, "nhl", lambda _srv, sp: (wn._SNAP[sp]["body"], wn._SNAP[sp]))
    assert e is not None
    e["at"] = t0 + 124.0
    now[0] = t0 + 125.0
    assert not lr._still_valid_on_outage("nhl", e, now[0])


def test_warmer_does_not_spin_15s_per_league_during_sports_outage(restart_env, monkeypatch):
    """During a sports restart past BOARD_S with no shared renewal in flight, scheduled refresh()
    returns False promptly instead of spinning WAIT_NEW_S (15s) per league on the serial warmer."""
    now = restart_env["now"]
    t0 = now[0]
    for sp in ("soccer", "tennis", "cfb", "cbb"):
        if sp in ("soccer", "tennis"):
            _seed_expansion(sp, t0, price_due_offset=240.0)
        else:
            _seed_newsport(sp, t0, price_due_offset=240.0)

    def make(_srv, sp):
        s = we._SNAP[sp] if sp in ("soccer", "tennis") else wn._SNAP[sp]
        return s["body"], s

    def outage_snap(_srv, sp):
        return we._SNAP[sp] if sp in ("soccer", "tennis") else wn._SNAP[sp]

    monkeypatch.setenv(FLAG, "1")
    for sp in ("soccer", "tennis", "cfb", "cbb"):
        assert lr.answer(server, sp, make) is not None

    # Advance to +120s while sports server is down (snapshot returns old snap with at=t0, no flight)
    now[0] = t0 + 120.0
    t_start = time.monotonic()
    for sp in ("soccer", "tennis", "cfb", "cbb"):
        assert lr.refresh(server, sp, make, outage_snap, scheduled=True) is False
    elapsed = time.monotonic() - t_start
    assert elapsed < 1.0, f"warmer spun {elapsed:.2f}s during outage"


def test_cs2_and_lol_unaffected_by_restart_boards_switch(restart_env, monkeypatch):
    """CS2 and LoL are local boards (not in LEAGUES) and never extend past LIVE_S."""
    now = restart_env["now"]
    t0 = now[0]
    monkeypatch.setenv(FLAG, "1")
    monkeypatch.setattr(workspace_api, "_SNAP", {"body": b"{}", "at": t0})
    e = {"at": t0, "snap_at": t0, "src": hash(b"{}"), "until": float("inf"), "hard": float("inf"),
         "have": set(), "prices": None}
    e["same"], e["have"], e["prices"] = lr._sources("cs2", t0)
    assert not lr._still_valid_on_outage("cs2", e, t0 + lr.LIVE_S + 5)
    assert not lr._still_valid_on_outage("lol", e, t0 + lr.LIVE_S + 5)


def test_nested_shared_waiters_yield_heavy_slot_preventing_1246_cascade(monkeypatch):
    """Reproduces the 12:46-12:50Z non-restart 503 burst (market-edge 25, more-props 11+,
    team-odds 15, board 1): when 1 slow sports board holds a heavy slot and 2 dependent
    builds (market-edge, more-props) wait on its in-flight event, OFF pins all 3 slots
    and turns unrelated cold requests into 503 _ADMISSION_BUSY. ON yields the waiters'
    slots during ev.wait(), keeping unrelated sports/routes at 0 refusals."""
    import background_turn as bt
    import membudget

    monkeypatch.setattr(membudget, "worker_headroom", lambda *a, **kw: {"allowed": True, "headroom_mb": 4000, "required_mb": 0, "reason": "ready"})
    monkeypatch.setattr(bt, "COLD_WAIT_S", 0.25)

    for mode, want_ok in (("0", False), ("1", True)):
        monkeypatch.setenv(FLAG, mode)
        with server._RG:
            server._RESULTS.clear()
            server._INFLIGHT.clear()
        bt.COUNTS["high"] = 0
        slow_entered = threading.Event()
        release_slow = threading.Event()
        waiters_started = [threading.Event(), threading.Event()]
        outcomes = {}

        def slow_board():
            slow_entered.set()
            release_slow.wait(3.0)
            return 200, b'{"board":"nba"}'

        def dep_build(idx, label):
            def fn():
                waiters_started[idx].set()
                return server.shared(("ws_sports", "nba", "u1"), slow_board, ttl=20)
            outcomes[label] = server.shared((label, "nba"), fn, ttl=20)

        t0 = threading.Thread(target=lambda: outcomes.setdefault("board", server.shared(("ws_sports", "nba", "u1"), slow_board, ttl=20)))
        t0.start()
        assert slow_entered.wait(2.0)

        t1 = threading.Thread(target=dep_build, args=(0, "ws_market_edge"))
        t2 = threading.Thread(target=dep_build, args=(1, "ws_more_props"))
        t1.start(); t2.start()
        assert waiters_started[0].wait(2.0) and waiters_started[1].wait(2.0)
        time.sleep(0.08)

        # Unrelated cold requests arrive while slow_board is still running and t1/t2 wait on it:
        unrelated = {}
        def run_other(key):
            unrelated[key] = server.shared(key, lambda: (200, b'{"ok":true}'), ttl=20)

        others = [
            threading.Thread(target=run_other, args=(("ws_market_edge", "cs2"),)),
            threading.Thread(target=run_other, args=(("ws_more_props", "nhl"),)),
            threading.Thread(target=run_other, args=(("ws_team_odds", "dota"),)),
        ]
        for t in others:
            t.start()
        for t in others:
            t.join(3.0)

        release_slow.set()
        for t in (t0, t1, t2):
            t.join(3.0)

        assert bt.COUNTS["running"] == 0
        assert bt.COUNTS["high"] <= bt.MAX_LEADERS
        if want_ok:
            assert all(v[0] == 200 for v in unrelated.values()), unrelated
            assert bt.report()["slot_yields"] >= 2
        else:
            assert any(v is server._ADMISSION_BUSY for v in unrelated.values()), unrelated


def test_queued_board_and_dependent_waiters_never_deadlock_on_heavy_slots(monkeypatch):
    """Breaks the AB-BA deadlock: when a board registers in _INFLIGHT while waiting for a
    heavy slot and dependent builds hold all 3 slots waiting on that board's event, ON
    yields their slots so the board immediately runs and all 4 finish cleanly."""
    import background_turn as bt
    import membudget

    monkeypatch.setattr(membudget, "worker_headroom", lambda *a, **kw: {"allowed": True, "headroom_mb": 4000, "required_mb": 0, "reason": "ready"})
    monkeypatch.setattr(bt, "COLD_WAIT_S", 0.35)
    monkeypatch.setenv(FLAG, "1")
    with server._RG:
        server._RESULTS.clear()
        server._INFLIGHT.clear()

    board_key = ("ws_expansion", "soccer", "u1")
    hold = threading.Event()
    holders_ready = [threading.Event() for _ in range(3)]
    results = {}

    # Fill all 3 slots momentarily so board_key queues in _wait_slot after inserting _INFLIGHT
    def holder(i):
        def fn():
            holders_ready[i].set()
            hold.wait(2.0)
            # Now call board_key while holding our slot!
            return server.shared(board_key, lambda: (200, b'{"soccer":1}'), ttl=20)
        results[f"dep{i}"] = server.shared((f"ws_market_edge", f"s{i}"), fn, ttl=20)

    hs = [threading.Thread(target=holder, args=(i,)) for i in range(3)]
    for t in hs:
        t.start()
    for ev in holders_ready:
        assert ev.wait(2.0)

    # Start board_key — it registers _INFLIGHT and queues in _wait_slot (all 3 slots busy)
    tb = threading.Thread(target=lambda: results.setdefault("board", server.shared(board_key, lambda: (200, b'{"soccer":1}'), ttl=20)))
    tb.start()
    deadline = time.monotonic() + 2.0
    while board_key not in server._INFLIGHT and time.monotonic() < deadline:
        time.sleep(0.005)
    time.sleep(0.03)

    # Release holders into server.shared(board_key) -> they yield their slots -> board runs immediately!
    t0 = time.monotonic()
    hold.set()
    for t in (*hs, tb):
        t.join(3.0)
    elapsed = time.monotonic() - t0
    assert bt.COUNTS["running"] == 0
    assert all(results.get(k, (0,))[0] == 200 for k in ("board", "dep0", "dep1", "dep2")), results
    assert elapsed < 0.30, f"deadlocked or stalled: {elapsed:.2f}s"


def test_slow_sports_http_reads_yield_heavy_slots_during_network_io(monkeypatch):
    """When Sports CPU is throttled (83%) and 3 sports HTTP calls take seconds in urlopen/read,
    OFF pins all 3 heavy slots so unrelated market-edge/more-props/team-odds return 503.
    ON yields _HEAVY during workspace_sports._service socket I/O and reacquires before
    decompression/JSON parse, giving 0 refusals while keeping peak active builds <= 3."""
    import background_turn as bt
    import membudget
    import workspace_sports as ws

    monkeypatch.setattr(membudget, "worker_headroom", lambda *a, **kw: {"allowed": True, "headroom_mb": 4000, "required_mb": 0, "reason": "ready"})
    monkeypatch.setattr(bt, "COLD_WAIT_S", 0.25)
    monkeypatch.setattr(ws, "_token", lambda srv: ("tok", "http://sports.local"))

    for mode, want_ok in (("0", False), ("1", True)):
        monkeypatch.setenv(FLAG, mode)
        with server._RG:
            server._RESULTS.clear()
            server._INFLIGHT.clear()
        bt.COUNTS["high"] = 0
        entered = [threading.Event() for _ in range(3)]
        release = threading.Event()
        idx_lock = threading.Lock()
        idx = [0]

        class FakeResp:
            headers = {"ETag": '"e1"'}
            def __enter__(self): return self
            def __exit__(self, *a): return False
            def read(self, _n=-1):
                release.wait(3.0)
                return b'{"ok":true}'

        def slow_open(base, path_q, head, timeout):
            with idx_lock:
                i = idx[0]
                idx[0] += 1
            if i < 3:
                entered[i].set()
            return FakeResp()

        monkeypatch.setattr(ws, "_open_routed", slow_open)

        def slow_sports(tag):
            def fn():
                st, raw, _ = ws._service(server, "/api/sports/board", {"league": tag}, None, 5.0)
                return st, raw
            return server.shared(("ws_sports", tag), fn, ttl=20)

        slow_threads = [threading.Thread(target=slow_sports, args=(f"lg{i}",)) for i in range(3)]
        for t in slow_threads:
            t.start()
        for ev in entered:
            assert ev.wait(2.0)
        time.sleep(0.06)

        # Unrelated market-edge / more-props / team-odds arrive while all 3 sports reads block on I/O
        got = {}
        for k in (("ws_market_edge", "cs2"), ("ws_more_props", "nhl"), ("ws_team_odds", "cs2")):
            got[k] = server.shared(k, lambda: (200, b'{"ok":1}'), ttl=20)

        release.set()
        for t in slow_threads:
            t.join(3.0)

        assert bt.COUNTS["running"] == 0
        assert bt.COUNTS["high"] <= bt.MAX_LEADERS
        if want_ok:
            assert all(v[0] == 200 for v in got.values()), got
        else:
            assert all(v is server._ADMISSION_BUSY for v in got.values()), got
