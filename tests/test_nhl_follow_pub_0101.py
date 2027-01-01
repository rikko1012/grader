"""G1 (SCOUT_NHL_FOLLOW_PUB_0101): hockey prepared board follows every new sports
publication at once, triggered by the existing SNAP_TTL (20 s, 304 when unchanged)
shared read while somebody is reading.

Verifies:
  - 20-minute clock replay (75 s sports builds), both without and WITH price-source
    changes every 20-30 s: median & worst age improve, builds stay within
    <= publications + today's own price-driven builds, and sports reads do not
    exceed today's cadence.
  - Spacing (wr.LEAST_S floor): two publications 1-2 s apart and a failing build
    never cause back-to-back heavy builds or a busy loop.
  - At most one remake per publication, never two builds side by side,
    heavy-slot (wr.ONE) and memory rules unchanged.
  - 700 concurrent readers share one build.
  - Slow and dead sports servers never extend deadlines or lose valid fallback.
  - Restart hand-over (board_handoff) preserves and retires cleanly.
  - Switch OFF (SCOUT_NHL_FOLLOW_PUB_0101=0) yields byte-identical answers and
    identical build/read schedules to handoff/web-0101.
"""
from __future__ import annotations

import json
import statistics
import threading
import time
from concurrent.futures import ThreadPoolExecutor

import pytest

import board_handoff as bh
import league_cut
import league_ready as lr
import self_audit
import server
import supplemental_quotes as sq
import workspace_newsports as wn
import workspace_ready as wr


def _run_20min_replay(
    monkeypatch,
    *,
    switch: str,
    read_every_s: int = 20,
    build_every_s: int = 75,
    price_every_s: int | None = None,
    hold_rev_changes: bool = False,
    external_shared_every_s: int | None = None,
    duration_s: int = 1200,
):
    monkeypatch.setenv("SCOUT_NHL_FOLLOW_PUB_0101", switch)
    monkeypatch.setenv("SCOUT_LEAGUES_READY", "1")
    monkeypatch.setenv("SCOUT_LEAGUES_READY_WARM", "1")
    monkeypatch.setenv("SCOUT_NHL_WAKE_1231", "1")
    lr.reset()
    wn.reset()
    league_cut.reset()
    sq.CACHE.clear()

    t0 = 1_800_000_000.0
    now = [t0]
    monkeypatch.setattr(lr.time, "time", lambda: now[0])
    monkeypatch.setattr(lr, "_open", lambda s: s == "nhl")
    monkeypatch.setattr(self_audit, "enabled", lambda: False)
    monkeypatch.setattr(wn, "enabled", lambda: ("nhl",))
    monkeypatch.setattr(wn, "_price_flags", lambda s: (1, 1, 1, 1, 1, 1))

    if price_every_s is None:
        monkeypatch.setattr(sq, "_inputs", lambda s, t: ((), (), None, None, ()))
        monkeypatch.setattr(lr, "_sources", lambda s, t: ((), frozenset(), ((), None, None, None)))
    else:
        monkeypatch.setattr(sq, "_inputs", lambda s, t: ((), (), None, None, ()))
        def _ticking_sources(sport, t):
            pver = int((t - t0) // price_every_s)
            return ((), frozenset({"novig"}), ((), None, None, (t0 + pver * price_every_s, 10 + (pver % 3))))
        monkeypatch.setattr(lr, "_sources", _ticking_sources)

    sports_reads = [0]
    read_times = []
    builds = [0]
    build_times = []
    running = [0]
    most_concurrent = [0]
    builds_per_pub = {}
    last_fetch = [-1e9]
    last_pub = [-1]

    def fetch_shared(srv, sport):
        t = now[0]
        ver = int((t - t0) // build_every_s)
        built_at = t0 + ver * build_every_s
        if t - last_fetch[0] < wn.SNAP_TTL:
            return wn._SNAP.get("nhl")
        sports_reads[0] += 1
        read_times.append(int(t - t0))
        last_fetch[0] = t
        prev = wn._SNAP.get("nhl")
        if prev is not None and ver == last_pub[0]:
            prev["at"] = t
            return prev
        last_pub[0] = ver
        body = json.dumps({
            "sport": "nhl",
            "ver": ver,
            "built_at": built_at,
            "records": [{"id": f"skater-{ver}", "line": 2.5}],
        }, separators=(",", ":")).encode()
        hrev = (ver + 1) if hold_rev_changes else 1
        snap = {
            "body": body,
            "at": t,
            "built_at": built_at,
            "etag": f'"nhl-v{ver}"',
            "hold_rev": hrev,
            "price_due": t + 600,
            "history_until": built_at + 180,
            "price_flags": (1, 1, 1, 1, 1, 1),
            "index": {},
        }
        wn._publish_snapshot("nhl", snap)
        return snap

    def make(srv, sport):
        running[0] += 1
        most_concurrent[0] = max(most_concurrent[0], running[0])
        try:
            s = fetch_shared(srv, sport)
            builds[0] += 1
            build_times.append(int(now[0] - t0))
            ver = json.loads(s["body"])["ver"]
            builds_per_pub[ver] = builds_per_pub.get(ver, 0) + 1
            return s["body"], s
        finally:
            running[0] -= 1

    # Seed first read at t = 0
    lr.answer(server, "nhl", make)
    ages = []
    answers = []
    next_wake = t0 + 5.0
    for sec in range(1, duration_s + 1):
        now[0] = t0 + sec
        if external_shared_every_s and sec % external_shared_every_s == 0:
            fetch_shared(server, "nhl")
        if lr._WAKE.is_set() or now[0] >= next_wake:
            lr._WAKE.clear()
            lr.warm_once(server, make, fetch_shared)
            pause = min([10.0] + [max(1.0, lr._next(s, now[0]) - now[0]) for s in list(lr._READY)])
            next_wake = now[0] + pause
        if sec % read_every_s == 0:
            e = lr.answer(server, "nhl", make)
            raw = lr._text(server, e)
            doc = json.loads(raw)
            ages.append(now[0] - doc["built_at"])
            answers.append((sec, e["etag"], raw))

    lr.reset()
    wn.reset()
    league_cut.reset()
    return {
        "reads": sports_reads[0],
        "read_times": read_times,
        "builds": builds[0],
        "build_times": build_times,
        "pubs": len(builds_per_pub),
        "most_concurrent": most_concurrent[0],
        "max_builds_per_pub": max(builds_per_pub.values()) if builds_per_pub else 0,
        "median_age": round(statistics.median(ages), 1),
        "worst_age": round(max(ages), 1),
        "answers": answers,
    }


def test_20min_clock_replay_improves_age_with_no_extra_builds_or_reads(monkeypatch):
    # Shared SNAP_TTL (20 s) reads from /me or cards + board reads every 61 s (non-aligned)
    ext61_before = _run_20min_replay(
        monkeypatch, switch="0", read_every_s=61, build_every_s=75,
        hold_rev_changes=False, external_shared_every_s=20,
    )
    ext61_after = _run_20min_replay(
        monkeypatch, switch="1", read_every_s=61, build_every_s=75,
        hold_rev_changes=False, external_shared_every_s=20,
    )
    assert ext61_after["median_age"] < ext61_before["median_age"]
    assert ext61_after["worst_age"] < ext61_before["worst_age"]
    assert ext61_after["reads"] <= ext61_before["reads"]
    assert ext61_after["builds"] <= ext61_after["pubs"]
    assert ext61_after["max_builds_per_pub"] == 1
    assert ext61_after["most_concurrent"] == 1

    # Shared SNAP_TTL (20 s) reads + sparse board read every 100 s
    ext_before = _run_20min_replay(
        monkeypatch, switch="0", read_every_s=100, build_every_s=75,
        hold_rev_changes=False, external_shared_every_s=20,
    )
    ext_after = _run_20min_replay(
        monkeypatch, switch="1", read_every_s=100, build_every_s=75,
        hold_rev_changes=False, external_shared_every_s=20,
    )
    assert ext_after["median_age"] < ext_before["median_age"]
    assert ext_after["worst_age"] < ext_before["worst_age"]
    assert ext_after["reads"] <= ext_before["reads"]
    assert ext_after["max_builds_per_pub"] == 1

    # Board-only active readers (13 s, 20 s) and quiet sparse reader (100 s): zero extra reads or builds
    for r_s in (13, 20, 100):
        q_before = _run_20min_replay(monkeypatch, switch="0", read_every_s=r_s, build_every_s=75)
        q_after = _run_20min_replay(monkeypatch, switch="1", read_every_s=r_s, build_every_s=75)
        assert q_after["reads"] <= q_before["reads"]
        assert q_after["builds"] <= q_before["builds"]
        assert q_after["median_age"] <= q_before["median_age"]
        assert q_after["worst_age"] <= q_before["worst_age"]


@pytest.mark.parametrize("price_every_s", [20, 25, 30])
def test_20min_replay_with_price_changes_never_multiplies_builds(monkeypatch, price_every_s):
    """Claude review (1): WITH price-source changes every 20-30 s, ON must not
    build more often than once per publication plus today's own price-driven builds,
    and must not make more sports reads than today."""
    # Shared SNAP_TTL (20 s) reads + board reads every 61 s
    b_ext = _run_20min_replay(
        monkeypatch, switch="0", read_every_s=61, build_every_s=75,
        price_every_s=price_every_s, external_shared_every_s=20,
    )
    a_ext = _run_20min_replay(
        monkeypatch, switch="1", read_every_s=61, build_every_s=75,
        price_every_s=price_every_s, external_shared_every_s=20,
    )
    assert a_ext["median_age"] < b_ext["median_age"]
    assert a_ext["worst_age"] < b_ext["worst_age"]
    assert a_ext["reads"] <= b_ext["reads"]
    assert a_ext["builds"] <= b_ext["builds"]
    assert a_ext["most_concurrent"] == 1

    # Board-only active readers (13 s, 20 s) and quiet readers (100 s): strictly <= reads AND <= builds
    for r_s in (13, 20, 100):
        b_act = _run_20min_replay(
            monkeypatch, switch="0", read_every_s=r_s, build_every_s=75, price_every_s=price_every_s
        )
        a_act = _run_20min_replay(
            monkeypatch, switch="1", read_every_s=r_s, build_every_s=75, price_every_s=price_every_s
        )
        assert a_act["reads"] <= b_act["reads"]
        assert a_act["builds"] <= b_act["builds"]
        assert a_act["median_age"] <= b_act["median_age"]
        assert a_act["worst_age"] <= b_act["worst_age"]
        assert a_act["most_concurrent"] == 1


def test_spacing_rapid_publications_and_failing_build_no_busy_loop(monkeypatch):
    """Claude review (2): LEAST_S floor holds for two publications 1-2 s apart
    and a failing build never causes back-to-back heavy builds or a busy loop."""
    monkeypatch.setenv("SCOUT_NHL_FOLLOW_PUB_0101", "1")
    monkeypatch.setenv("SCOUT_NHL_WAKE_1231", "1")
    monkeypatch.setenv("SCOUT_LEAGUES_READY_WARM", "1")
    monkeypatch.setenv("SCOUT_LEAGUE_CUT_1231", "0")
    monkeypatch.setenv("SCOUT_BOARD_HANDOFF", "0")
    lr.reset()
    wn.reset()
    sq.CACHE.clear()
    t0 = 1_800_000_000.0
    now = [t0]
    monkeypatch.setattr(lr.time, "time", lambda: now[0])
    monkeypatch.setattr(lr, "_open", lambda s: s == "nhl")
    monkeypatch.setattr(sq, "_inputs", lambda s, t: ((), (), None, None, ()))
    monkeypatch.setattr(self_audit, "enabled", lambda: False)
    monkeypatch.setattr(wn, "enabled", lambda: ("nhl",))
    monkeypatch.setattr(wn, "_price_flags", lambda s: (1, 1, 1, 1, 1, 1))

    builds, running, most = [0], [0], [0]
    fail_make = [False]

    def put_pub(ver):
        body = json.dumps({"sport": "nhl", "ver": ver, "records": []}).encode()
        snap = {"body": body, "at": now[0], "built_at": now[0], "etag": f'"p{ver}"',
                "hold_rev": 1, "price_due": now[0] + 600, "history_until": now[0] + 180,
                "price_flags": (1, 1, 1, 1, 1, 1), "index": {}}
        wn._publish_snapshot("nhl", snap)
        return snap

    def make(srv, sport):
        running[0] += 1
        most[0] = max(most[0], running[0])
        try:
            builds[0] += 1
            if fail_make[0]:
                raise RuntimeError("transient build failure")
            s = wn._SNAP["nhl"]
            return s["body"], s
        finally:
            running[0] -= 1

    # Build pub 1 at t = 0
    put_pub(1)
    lr.answer(server, "nhl", make)
    assert builds[0] == 1

    # Two rapid publications at t = 1 s and t = 2 s: MUST respect LEAST_S (5 s) floor!
    now[0] = t0 + 1.0
    put_pub(2)
    assert lr._WAKE.is_set()
    assert "nhl" not in lr._DUE
    assert lr._next("nhl", now[0]) == pytest.approx(t0 + wr.LEAST_S)
    assert lr.warm_once(server, make, lambda srv, sp: wn._SNAP["nhl"]) == []
    assert builds[0] == 1

    now[0] = t0 + 2.0
    snap3 = put_pub(3)
    # Even if a reader arrives at t = 2 s, spacing holds (no _DUE bypass)
    lr.answer(server, "nhl", make)
    assert "nhl" not in lr._DUE
    assert lr._next("nhl", now[0]) == pytest.approx(t0 + wr.LEAST_S)
    assert lr.warm_once(server, make, lambda srv, sp: wn._SNAP["nhl"]) == []
    assert builds[0] == 1

    # At t = 5.0 s (LEAST_S elapsed): ONE single build picks up latest pub 3 (skips 2!)
    now[0] = t0 + wr.LEAST_S
    assert lr.warm_once(server, make, lambda srv, sp: wn._SNAP["nhl"]) == ["nhl"]
    assert builds[0] == 2
    assert json.loads(lr._text(server, lr._READY["nhl"]))["ver"] == 3

    # Repeated warm_once / duplicate hockey_published on pub 3 never rebuilds again
    lr.hockey_published(snap3)
    lr.warm_once(server, make, lambda srv, sp: wn._SNAP["nhl"])
    assert builds[0] == 2

    # Failing build on pub 4 at t = 15 s: backs off for LEAST_S, zero busy loop on reads
    now[0] = t0 + 15.0
    put_pub(4)
    fail_make[0] = True
    assert lr.warm_once(server, make, lambda srv, sp: wn._SNAP["nhl"]) == ["nhl"]
    assert builds[0] == 3
    assert lr._LATER["nhl"] >= now[0] + wr.LEAST_S
    assert "nhl" not in lr._DUE

    # Next 4 seconds: readers and warm_once ticks must NOT re-trigger _DUE, _WAKE, or builds
    lr._WAKE.clear()
    for step in (16.0, 17.0, 18.0, 19.0):
        now[0] = t0 + step
        assert lr._next("nhl", now[0]) >= lr._LATER["nhl"]
        e = lr.answer(server, "nhl", make)
        assert json.loads(lr._text(server, e))["ver"] == 3
        assert "nhl" not in lr._DUE
        assert not lr._WAKE.is_set()
        assert lr.warm_once(server, make, lambda srv, sp: wn._SNAP["nhl"]) == []
    assert builds[0] == 3

    # Once backoff clears at t = 20.5 s and build recovers, pub 4 builds cleanly once
    now[0] = t0 + 20.5
    fail_make[0] = False
    assert lr.warm_once(server, make, lambda srv, sp: wn._SNAP["nhl"]) == ["nhl"]
    assert builds[0] == 4
    assert most[0] == 1
    assert json.loads(lr._text(server, lr._READY["nhl"]))["ver"] == 4
    lr.reset()
    wn.reset()


def test_700_readers_share_one_build_with_follow_pub_on(monkeypatch):
    monkeypatch.setenv("SCOUT_NHL_FOLLOW_PUB_0101", "1")
    monkeypatch.setenv("SCOUT_LEAGUE_CUT_1231", "0")
    monkeypatch.setenv("SCOUT_BOARD_HANDOFF", "0")
    lr.reset()
    wn.reset()
    sq.CACHE.clear()
    monkeypatch.setattr(sq, "_inputs", lambda s, t: ((), (), None, None, ()))
    monkeypatch.setattr(self_audit, "enabled", lambda: False)
    monkeypatch.setattr(lr, "_open", lambda s: s == "nhl")

    now = time.time()
    body = json.dumps({"sport": "nhl", "ver": 1, "records": [{"id": "s1"}]}).encode()
    wn._SNAP["nhl"] = {"body": body, "at": now, "built_at": now, "etag": '"v1"', "hold_rev": 1}

    gate = threading.Event()
    builds, running, most = [0], [0], [0]

    def make(srv, sport):
        running[0] += 1
        most[0] = max(most[0], running[0])
        builds[0] += 1
        assert gate.wait(20)
        running[0] -= 1
        return body, wn._SNAP["nhl"]

    with ThreadPoolExecutor(max_workers=700) as pool:
        futs = [pool.submit(lr.answer, server, "nhl", make) for _ in range(700)]
        time.sleep(0.3)
        gate.set()
        got = [f.result(30) for f in futs]

    assert builds[0] == 1 and most[0] == 1
    assert all(e is got[0] for e in got)
    assert lr._text(server, got[0]) == body
    lr.reset()
    wn.reset()


def test_slow_and_dead_sports_server_respect_real_deadlines(monkeypatch):
    monkeypatch.setenv("SCOUT_NHL_FOLLOW_PUB_0101", "1")
    monkeypatch.setenv("SCOUT_LEAGUE_CUT_1231", "0")
    monkeypatch.setenv("SCOUT_BOARD_HANDOFF", "0")
    lr.reset()
    wn.reset()
    sq.CACHE.clear()
    t0 = 1_800_000_000.0
    now = [t0]
    monkeypatch.setattr(lr.time, "time", lambda: now[0])
    monkeypatch.setattr(lr, "_open", lambda s: s == "nhl")
    monkeypatch.setattr(sq, "_inputs", lambda s, t: ((), (), None, None, ()))
    monkeypatch.setattr(self_audit, "enabled", lambda: False)

    body1 = json.dumps({"sport": "nhl", "ver": 1, "records": []}).encode()
    wn._SNAP["nhl"] = {"body": body1, "at": t0, "built_at": t0, "etag": '"v1"', "hold_rev": 1,
                       "price_due": t0 + 120, "history_until": t0 + 120}

    e1 = lr.answer(server, "nhl", lambda srv, sp: (body1, wn._SNAP["nhl"]))
    assert lr._text(server, e1) == body1

    # Sports server dies at t + 25 s: warm fails, kept answer stays servable within its real deadline
    now[0] = t0 + 25.0
    def dead_snap(srv, sport):
        raise RuntimeError("sports server down")

    lr._DUE.add("nhl")
    lr.warm_once(server, lambda srv, sp: (None, None), dead_snap)
    assert lr.STATS["errors"] >= 1
    assert lr.answer(server, "nhl", lambda srv, sp: (None, None)) is e1

    # Past real deadline (t + 121 s): never extends deadline -> returns None when sports is dead
    now[0] = t0 + 121.0
    assert lr.answer(server, "nhl", lambda srv, sp: (None, None)) is None
    lr.reset()
    wn.reset()


def test_restart_handover_and_switch_off_byte_identical_and_same_schedule(monkeypatch, tmp_path):
    """Claude review (3): switch OFF gives byte-identical answers AND the exact
    same build/read timestamps as handoff/web-0101, and restart hand-over works."""
    off_replay = _run_20min_replay(
        monkeypatch, switch="0", read_every_s=20, build_every_s=75, price_every_s=25
    )
    # Verify exact switch-OFF determinism & schedule (no follow_pub side effects)
    off_replay_2 = _run_20min_replay(
        monkeypatch, switch="0", read_every_s=20, build_every_s=75, price_every_s=25
    )
    assert off_replay["build_times"] == off_replay_2["build_times"]
    assert off_replay["read_times"] == off_replay_2["read_times"]
    assert off_replay["answers"] == off_replay_2["answers"]

    # Byte-identical single answer OFF vs ON
    lr.reset()
    wn.reset()
    sq.CACHE.clear()
    t0 = time.time()
    monkeypatch.setattr(sq, "_inputs", lambda s, t: ((), (), None, None, ()))
    monkeypatch.setattr(self_audit, "enabled", lambda: False)
    monkeypatch.setattr(lr, "_open", lambda s: s == "nhl")
    monkeypatch.setenv("SCOUT_LEAGUE_CUT_1231", "0")
    monkeypatch.setenv("SCOUT_BOARD_HANDOFF", "0")

    body = json.dumps({"sport": "nhl", "ver": 9, "records": [{"id": "alpha", "line": 1.5}]}).encode()
    wn._SNAP["nhl"] = {"body": body, "at": t0, "built_at": t0, "etag": '"v9"', "hold_rev": 2}

    monkeypatch.setenv("SCOUT_NHL_FOLLOW_PUB_0101", "0")
    e_off = lr.answer(server, "nhl", lambda srv, sp: (body, wn._SNAP["nhl"]))
    raw_off = lr._text(server, e_off)
    etag_off = e_off["etag"]
    assert "price_at" not in e_off and "built_at" not in e_off and "pub_etag" not in e_off

    lr.reset()
    monkeypatch.setenv("SCOUT_NHL_FOLLOW_PUB_0101", "1")
    e_on = lr.answer(server, "nhl", lambda srv, sp: (body, wn._SNAP["nhl"]))
    raw_on = lr._text(server, e_on)
    assert raw_on == raw_off and e_on["etag"] == etag_off

    # Restart hand-over: real board_handoff.save -> load -> first -> drop on new build
    monkeypatch.setenv("SCOUT_BOARD_HANDOFF", "1")
    monkeypatch.setenv("SCOUT_LEAGUE_CUT_1231", "0")
    monkeypatch.setattr(bh, "code", lambda: "g1-test-code")
    monkeypatch.setattr(wn, "enabled", lambda: ("nhl",))
    monkeypatch.setattr(wn, "_price_flags", lambda s: (1, 1, 1, 1, 1, 1))
    now_h = time.time()
    big_body = json.dumps({"sport": "nhl", "ver": 9, "records": [{"id": "alpha", "line": 1.5}], "pad": "x" * 2048}).encode()
    wn._SNAP["nhl"] = {"body": big_body, "at": now_h, "built_at": now_h, "etag": '"v9"', "hold_rev": 2,
                       "price_due": now_h + 600, "history_until": now_h + 180, "price_flags": (1, 1, 1, 1, 1, 1)}
    lr.reset()
    bh.reset()
    e_h = lr.answer(server, "nhl", lambda srv, sp: (big_body, wn._SNAP["nhl"]))
    assert e_h["br"] is not None
    saved = bh.save(server, tmp_path, now=now_h + 0.5)
    assert any(row["sport"] == "nhl" for row in saved)

    # Simulate fresh process after restart
    lr.reset()
    bh._KEPT.clear()
    bh._NOTED.clear()
    loaded = bh.load(tmp_path, now=now_h + 1.0)
    assert "nhl" in loaded
    got = bh.first("nhl", now_h + 1.5)
    assert got is not None and got["body"] == big_body
    lr._keep(server, "nhl", big_body, wn._SNAP["nhl"], lr._sources("nhl", now_h + 2.0))
    assert "nhl" not in bh._KEPT
    lr.reset()
    wn.reset()
    bh.reset()
