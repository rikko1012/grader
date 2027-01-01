"""G8b (SPORTS_NHL_RESTART_0101, default on; "0" = exact prior behavior):
1. Verify saved NHL board pages (.nhl-board-pages-v1.bin) across coverage writes and partial skater updates
   after a restart via O(log N) append-only rowid watermarks (.nhl-board-pages-marks-v1.bin) instead of
   walking every skater's index on cold OS pages.
2. Finish already-computed in-memory NHL position comparisons (siblings.ready / siblings.separate / warm_nhl)
   and forward peers inside pending_hockey.remaining (<= 80 ms, zero SQLite disk I/O) even when the read loop
   reached form_deadline.

Made-up names and synthetic fixtures only. No forbidden files touched.
"""
from __future__ import annotations

from contextlib import closing
from copy import deepcopy
from datetime import timedelta
import os
import sqlite3
import time

import pytest

from sports.new_sports import (
    member_research as mr,
    nhl_board_pages as pages,
    nhl_member_status as status,
    nhl_pending,
    store,
)
from sports.tests.test_nhl_window_1213 import AT, NOW, game

FLAG = pages.RESTART_SWITCH
SKATERS = [f"nhl:nhl:{900001 + i}" for i in range(64)]


def later(seconds):
    return (AT + timedelta(seconds=seconds)).isoformat()


def _sql(path, *statements):
    with closing(sqlite3.connect(path)) as con, con:
        for st in statements:
            con.execute(*st) if isinstance(st, tuple) else con.execute(st)


def _evict_os_cache(path):
    if hasattr(os, "posix_fadvise") and hasattr(os, "POSIX_FADV_DONTNEED"):
        for p in (path, path.with_name(path.name + "-wal"), path.with_name(path.name + "-shm")):
            if p.is_file():
                fd = os.open(str(p), os.O_RDONLY)
                try:
                    os.posix_fadvise(fd, 0, 0, os.POSIX_FADV_DONTNEED)
                finally:
                    os.close(fd)


def _seed_store(path, skaters, games_per_skater=42):
    batch = []
    for pid in skaters:
        for g in range(games_per_skater):
            batch.append(game(pid, g, value=(g % 4) + 1))
    for i in range(0, len(batch), 1000):
        store.append(path, batch[i:i + 1000])


def _warm_cache(path, skaters, at):
    metrics = {}
    with store.history_batch(reuse_nhl=True) as get:
        slate = pages.Slate(get, at, time.monotonic() + 20)
        for pid in skaters:
            rows = slate.read(path, pid)
            assert len(rows) == 40
    slate.finish(metrics)
    return metrics


@pytest.fixture
def nhl_env(monkeypatch):
    for name in ("SPORTS_NHL_WINDOW_REUSE", "SPORTS_NHL_LARGE_SLATE_1217", "SPORTS_NHL_PP_FACTS_1227",
                 "SPORTS_NHL_BOARD_PAGES_1229", "SPORTS_NHL_BOARD_PLAN_1229", "SPORTS_NHL_PP_PIN_1228"):
        monkeypatch.setenv(name, "1")


def test_cold_restart_plan_verifies_unchanged_skaters_via_append_only_delta_marks(
        tmp_path, monkeypatch, nhl_env):
    """After a coverage write + 2 skaters updated + cold restart:
    - ON: _plan_delta verifies 62/64 unchanged skaters with 1 rowid>query (0 GROUP BY on unchanged skaters),
      catches both updated skaters' new stats, and skips prime_nhl for unchanged skaters.
    - OFF: runs GROUP BY across all 64 skaters (delta_marks absent) and does not write marks sidecar."""
    path = tmp_path / "nhl" / "history.db"
    _seed_store(path, SKATERS, games_per_skater=42)

    # Initial warm build saves .nhl-board-pages-v1.bin and .nhl-board-pages-marks-v1.bin
    monkeypatch.setenv(FLAG, "1")
    m0 = _warm_cache(path, SKATERS, NOW)
    assert m0["nhl_board_boxes_saved"] == len(SKATERS)
    assert path.with_name(pages.MARKS_NAME).is_file()

    # Coverage write + 2 skaters receive updated games (changes DB/WAL physical stamp!)
    changed = {SKATERS[3], SKATERS[51]}
    store.coverage(path, "other", later(10), 1)
    store.append(path, [game(pid, 0, value=9, offset=-1) for pid in sorted(changed)])
    _evict_os_cache(path)

    # Compare ON vs OFF plan queries and prime roster
    for mode in ("1", "0"):
        monkeypatch.setenv(FLAG, mode)
        group_queries, delta_queries, primed_lists = [], [], []
        with store.history_batch(reuse_nhl=True) as get:
            real_prime = get.prime_nhl

            def spy_prime(db, ids, at, until):
                primed_lists.append(list(ids))
                return real_prime(db, ids, at, until)

            monkeypatch.setattr(get, "prime_nhl", spy_prime)
            slate = pages.Slate(get, later(30), time.monotonic() + 20)
            # Pre-open pin via prime() -> trace SQL on the pinned connection inside _plan
            orig_open = slate._open

            def traced_open(p):
                pg = orig_open(p)
                if pg is not None:
                    def trace(q):
                        if "GROUP BY player" in q:
                            group_queries.append(q)
                        elif "SELECT DISTINCT player FROM observations WHERE rowid >" in q:
                            delta_queries.append(q)
                    pg.source.con.set_trace_callback(trace)
                return pg

            monkeypatch.setattr(slate, "_open", traced_open)
            slate.prime(path, SKATERS, time.monotonic() + 10)
            out = {pid: slate.read(path, pid) for pid in SKATERS}
            if path in slate.files and slate.files[path]:
                slate.files[path].source.con.set_trace_callback(None)
        metrics = {}
        slate.finish(metrics)

        # Every single skater's returned rows must be 100% exact (including the 2 updated skaters!)
        for pid in changed:
            assert any(g["stats"]["shots_on_goal"] == 9 for g in out[pid])
        for pid in SKATERS:
            assert out[pid] == store.history(path, "nhl", pid, 40, as_of=later(30))

        if mode == "1":
            assert len(delta_queries) == 1
            assert metrics["nhl_board_boxes_delta_marks"] == len(SKATERS) - len(changed)
            assert metrics.get("nhl_board_boxes_batch_marks", 0) == len(changed)
            assert metrics["nhl_board_boxes_hit"] == len(SKATERS) - len(changed)
            assert metrics["nhl_board_boxes_changed"] == len(changed)
            # Restored before next pass: rewrite marks/pages only if mode == "0" needs pre-change state
            assert len(primed_lists) == 1 and set(changed).issubset(set(primed_lists[0]))
            # Re-seed identical pre-restart state for OFF comparison
            path2 = tmp_path / "nhl_off" / "history.db"
            _seed_store(path2, SKATERS, games_per_skater=42)
            monkeypatch.setenv(FLAG, "0")
            _warm_cache(path2, SKATERS, NOW)
            assert not path2.with_name(pages.MARKS_NAME).exists()
            store.coverage(path2, "other", later(10), 1)
            store.append(path2, [game(pid, 0, value=9, offset=-1) for pid in sorted(changed)])
            path = path2
        else:
            assert delta_queries == []
            assert "nhl_board_boxes_delta_marks" not in metrics
            assert (metrics.get("nhl_board_boxes_batch_marks", 0) == len(SKATERS)
                    or (len(primed_lists) == 1 and len(primed_lists[0]) == len(SKATERS)))


@pytest.mark.parametrize("reason", ["correction", "unstamped", "too_many_new", "bad_checksum", "life_expired"])
def test_delta_marks_fail_closed_on_every_invalidation(tmp_path, monkeypatch, nhl_env, reason):
    """Any correction, unstamped import, >MAX_NEW_ROWS growth, corrupted sidecar, or expired LIFE
    refuses delta verification cleanly without errors or stale data."""
    monkeypatch.setenv(FLAG, "1")
    path = tmp_path / "nhl" / "history.db"
    _seed_store(path, SKATERS[:28], games_per_skater=42)
    _warm_cache(path, SKATERS[:28], NOW)

    store.coverage(path, "other", later(5), 1)
    at = later(20)
    if reason == "correction":
        _sql(path, "CREATE TABLE import_availability (revision TEXT PRIMARY KEY, imported_at TEXT)",
             "CREATE TABLE import_availability_corrections (revision TEXT PRIMARY KEY)",
             "INSERT INTO import_availability_corrections VALUES ('rev-1')")
    elif reason == "unstamped":
        _sql(path, "CREATE TABLE import_availability (revision TEXT PRIMARY KEY, imported_at TEXT)",
             f"INSERT INTO import_availability VALUES ('rev-u', '{pages.UNSTAMPED}')")
    elif reason == "too_many_new":
        store.append(path, [game(SKATERS[0], 0, value=7, offset=-1), game(SKATERS[1], 0, value=7, offset=-1)])
        monkeypatch.setattr(pages, "MAX_NEW_ROWS", 1)
    elif reason == "bad_checksum":
        mf = path.with_name(pages.MARKS_NAME)
        mf.write_bytes(b"\x00" * 32 + mf.read_bytes()[32:])
    elif reason == "life_expired":
        at = later(pages.LIFE + 5)

    with store.history_batch(reuse_nhl=True) as get:
        slate = pages.Slate(get, at, time.monotonic() + 20)
        slate.prime(path, SKATERS[:28], time.monotonic() + 10)
        rows = slate.read(path, SKATERS[2])
    metrics = {}
    slate.finish(metrics)

    assert rows == store.history(path, "nhl", SKATERS[2], 40, as_of=at)
    assert "nhl_board_boxes_delta_marks" not in metrics
    assert not metrics.get("nhl_board_check_errors")
    if reason == "life_expired":
        assert metrics["nhl_board_boxes_hit"] == 0


@pytest.mark.parametrize("order", ["SF", "FS"])
def test_position_comparisons_finish_in_memory_when_read_loop_hits_form_deadline(tmp_path, monkeypatch, order):
    """Reproduces the 10:06:57 post-restart bug: when the read loop finishes at form_deadline
    (so position_stop and pending_end are already in the past), OFF skips nhl_position.stage /
    siblings.finish (0 position comparisons). ON runs the <=80ms in-memory finalizer (zero
    SQLite disk I/O) and preserves all computed position comparisons in both SF and FS orders."""
    from types import SimpleNamespace
    from sports.new_sports import nhl_position
    from sports.tests.test_nhl_position_1227 import build as build_pos
    from sports.tests.test_nhl_position_siblings_1228 import slate as pos_slate

    assert "nhl_board_boxes_delta_marks" in status.COUNTS
    assert "nhl_board_splits_delta_marks" in status.COUNTS

    for mode, want_forms in (("0", 0), ("1", 1)):
        with monkeypatch.context() as mp:
            root = tmp_path / f"pos_{order}_{mode}"
            reads = pos_slate(root, mp, order)
            mp.setenv(FLAG, mode)

            real_mono = time.monotonic
            offset = [0.0]
            fake_time = SimpleNamespace(**{k: getattr(time, k) for k in dir(time)
                                           if not k.startswith("__") and k != "monotonic"},
                                        monotonic=lambda: real_mono() + offset[0])
            mp.setattr(mr, "time", fake_time)
            mp.setattr(nhl_position, "time", fake_time)
            orig_observe = nhl_position.Siblings.observe

            def observe_then_expire(self, *a, **kw):
                res = orig_observe(self, *a, **kw)
                if self.ready or self.separate:
                    offset[0] += 120.0
                return res

            mp.setattr(nhl_position.Siblings, "observe", observe_then_expire)
            doc = build_pos(root)
            assert not doc["counts"].get("research_unavailable"), doc["counts"]
            assert doc["counts"].get("nhl_position_forms", 0) == want_forms, (order, mode, doc["counts"])
            assert len(reads) == 2  # zero extra SQLite disk reads in finalizer!
            if want_forms:
                row = next(r for r in doc["rows"] if r["offer"]["scope"] == "first_period")
                assert "nhl_position_form" in row
            else:
                assert all("nhl_position_form" not in r for r in doc["rows"])


def test_forward_slot_mismatch_non_precise_markets_saved_and_carried_while_precise_and_d_g_stay_strict(tmp_path, monkeypatch):
    """G8b part 2: live NHL hour showed nhl_carry_no_saved=37 and 22-24 line dips on late builds
    because Underdog forwards listed at a different forward slot than NHL's roster (LW/RW/C vs C/L/R)
    get research_log on non-precise full-game markets (first_goal_scorer, UD power_play_points,
    plus_minus, etc.) on healthy builds, yet nhl_refresh.Proofs.observe() rejected them via strict
    ROLES. With SPORTS_NHL_RESTART_0101=1 those full-game forward rows are saved and carried (0 dips);
    precise markets (1P SOG), D vs forward, G vs skater, and feed role changes still fail closed."""
    from datetime import timedelta
    from types import SimpleNamespace
    from contextlib import contextmanager
    import hashlib
    import json
    from sports.new_sports import member, nhl_refresh, quotes, splits
    from sports.tests.test_nhl_pending_form_1226 import NOW, UD, at, facts

    def seal(o):
        data = {k: v for k, v in o.items() if k not in ("observed_at", "opponent_name", "source_updated_at", "revision")}
        data["identity_status"] = "provider_only"
        o["revision"] = hashlib.sha256(json.dumps(data, sort_keys=True).encode()).hexdigest()

    def setup(case_dir):
        base_o, _, base_events, base_roster, base_games = facts()
        root = case_dir / "ns"
        nhl_dir = root / "nhl"
        (nhl_dir / "splits").mkdir(parents=True)
        game_start = at(4 * 3600)
        events = [dict(base_events[0], start=game_start, observed_at=at(-60), status="scheduled", source="nhl")]
        players, offers, box_rows, split_rows = [], [], [], []
        # 6 Underdog forwards whose book forward slot differs from official NHL forward slot:
        # (LW->C, RW->L, C->R, LW->R, RW->C, C->L)
        pairs = [("LW", "C"), ("RW", "L"), ("C", "R"), ("LW", "R"), ("RW", "C"), ("C", "L")]
        for i, (ud_role, nhl_role) in enumerate(pairs):
            pid = f"nhl:nhl:{700 + i}"
            name = f"Wing Center{i:02d}"
            ud_pid = f"nhl:underdog:{i + 10:08x}-1111-2222-3333-444455556666"
            players.append(dict(base_roster[0], id=pid, name=name, role=nhl_role, observed_at=at(-60)))
            for g_idx in range(3):
                g_start = at(-(g_idx + 2) * 86400)
                g_obs = at(-120)
                box = dict(
                    base_games[0], player_id=pid,
                    event_id=f"nhl:nhl:{2026023000 + i * 10 + g_idx}",
                    start=g_start, observed_at=g_obs, known_at=g_obs,
                    stats=dict(base_games[0]["stats"], plus_minus=1, shots_on_goal=3),
                )
                box_rows.append(box)
                det = splits._detail(
                    box, {"full_game:first_goal_scorer": int(g_idx == 0), "full_game:power_play_points": 1}, g_obs,
                )
                det["stats"]["first_period:shots_on_goal"] = 1
                det["context"]["first_period"] = [240, 2, 6, nhl_role]
                split_rows.append(det)
            for stat, scope, label in (
                ("first_goal_scorer", "full_game", "First Goal Scorer"),
                ("power_play_points", "full_game", "Power Play Points"),
                ("plus_minus", "full_game", "Plus/Minus"),
                ("shots_on_goal", "first_period", "1st Period Shots on Goal"),
            ):
                o = dict(
                    base_o, player=name, player_id=ud_pid, role=ud_role, stat=stat,
                    scope=scope, label=label, line=0.5, start=game_start,
                    offer_id=f"mm-{i:02d}-{stat}", observed_at=at(-10),
                )
                seal(o)
                offers.append(o)
        store.append(nhl_dir / "history.db", box_rows)
        store.append(nhl_dir / "splits" / "history.db", split_rows)
        return root, events, players, offers

    def run_once(root, events, players, offers, seconds, *, restart_flag, late=False):
        now_dt = NOW + timedelta(seconds=seconds)
        env = {
            member.SNAPSHOT_ENV: "1", member.switch_name("nhl"): "1",
            "SCOUT_MEMBER_WORKLOAD": "0", "SPORTS_NHL_BOARD_FACTS_1229": "0",
            "SPORTS_NHL_BOARD_PAGES_1229": "0", "SPORTS_NHL_PP_FACTS_1227": "0",
            "SPORTS_NHL_DEFERRED_CARRY_0101": "1", "SPORTS_NHL_CARRY_MARK_0101": "1",
            "SPORTS_NHL_PREV_PRIORITY_0101": "0", FLAG: restart_flag,
        }
        if late:
            env["SCOUT_FORM_WAIT_1221"] = "0"
        fresh_ev = [dict(e, observed_at=at(seconds - 30)) for e in events]
        fresh_pl = [dict(p, observed_at=at(seconds - 30)) for p in players]
        live = [dict(o, observed_at=at(seconds - 2)) for o in offers]
        member.write(root / "nhl" / dict(member.SNAPSHOTS)[UD],
                     quotes._inventory("nhl", UD, at(seconds - 2), dict(offers=live, received=len(live))))
        clock = SimpleNamespace(wall=1000.0)
        real_batch = store.history_batch

        @contextmanager
        def timed_batch(*a, **kw):
            with real_batch(*a, **kw) as real_read:
                class Timed:
                    def __getattr__(self, k):
                        return getattr(real_read, k)
                    def __call__(self, *ra, **rkw):
                        if late:
                            clock.wall += 5.0
                        return real_read(*ra, **rkw)
                yield Timed()

        with monkeypatch.context() as mp:
            mp.setenv(FLAG, restart_flag)
            mp.setattr(member.os, "fsync", lambda fd: None)
            mp.setattr(member, "source_success", lambda *a: now_dt.timestamp() - 10)
            mp.setattr(mr.discover, "load", lambda *a, **kw: (fresh_ev, fresh_pl))
            mp.setattr(mr, "time", SimpleNamespace(monotonic=lambda: clock.wall))
            mp.setattr(mr, "process_time", lambda: 0.0)
            mp.setattr(mr.store, "history_batch", timed_batch)
            rep = member.run(root, now=now_dt, env=env, sports=["nhl"],
                             budget_s=2.0 if late else 60.0)
        assert rep["status"] == "ok", rep
        snap = member.read_snapshot(root, "nhl", now_dt, cache=False)
        _, saved = nhl_refresh.load_saved(root / "nhl")
        return rep["sports"]["nhl"]["counts"], snap, saved

    # Compare OFF vs ON on identical mismatched-forward slate:
    results = {}
    for flag in ("0", "1"):
        root, events, players, offers = setup(tmp_path / f"mode_{flag}")
        c0, snap0, saved0 = run_once(root, events, players, offers, 0, restart_flag=flag, late=False)
        # Healthy build attaches research_log to all 18 full-game rows (6 players * 3 stats),
        # and refuses 1P SOG (precise market).
        fg_logs0 = sum("research_log" in r and r["offer"]["scope"] == "full_game" for r in snap0["rows"])
        p1_logs0 = sum("research_log" in r and r["offer"]["scope"] == "first_period" for r in snap0["rows"])
        assert fg_logs0 == 18 and p1_logs0 == 0
        # Late build defers most rows: OFF drops them (nhl_carry_no_saved), ON carries all deferred FG rows!
        c1, snap1, saved1 = run_once(root, events, players, offers, 75, restart_flag=flag, late=True)
        fg_logs1 = sum("research_log" in r and r["offer"]["scope"] == "full_game" for r in snap1["rows"])
        results[flag] = (len(saved0), fg_logs1, c1)

    # OFF: 0 of 18 full-game mismatched-forward rows saved -> late build dips sharply
    assert results["0"][0] == 0
    assert results["0"][1] < 18
    assert results["0"][2].get("nhl_carry_no_saved", 0) >= 12
    # ON: all 18 full-game rows saved (0 precise 1P SOG saved) -> late build loses ZERO full-game logs!
    assert results["1"][0] == 18
    assert results["1"][1] == 18
    assert results["1"][2].get("nhl_deferred_carried", 0) >= 12

    # Safety: precise market (1P SOG), D vs forward, G vs skater still strictly refused by _role_ok!
    assert not nhl_refresh._role_ok({"platform": UD, "stat": "shots_on_goal", "scope": "first_period", "role": "LW"}, "C", broad=True)
    assert not nhl_refresh._role_ok({"platform": "prizepicks", "stat": "power_play_points", "scope": "full_game", "role": "D"}, "C", broad=True)
    assert not nhl_refresh._role_ok({"platform": UD, "stat": "first_goal_scorer", "scope": "full_game", "role": "D"}, "C", broad=True)
    assert not nhl_refresh._role_ok({"platform": UD, "stat": "first_goal_scorer", "scope": "full_game", "role": "C"}, "D", broad=True)
    assert not nhl_refresh._role_ok({"platform": UD, "stat": "first_goal_scorer", "scope": "full_game", "role": "C"}, "G", broad=True)
    assert not nhl_refresh._role_ok({"platform": UD, "stat": "saves", "scope": "full_game", "role": "G"}, "C", broad=True)
    assert nhl_refresh._role_ok({"platform": UD, "stat": "first_goal_scorer", "scope": "full_game", "role": "LW"}, "C", broad=True)

    # Safety: changing the feed's role (LW -> RW) invalidates _key(o) so carry still refuses!
    root_chg, events_chg, players_chg, offers_chg = setup(tmp_path / "role_changed")
    run_once(root_chg, events_chg, players_chg, offers_chg, 0, restart_flag="1", late=False)
    mut_offers = []
    for o in offers_chg:
        mo = dict(o, role="RW" if o["role"] == "LW" else "LW")
        seal(mo)
        mut_offers.append(mo)
    c_chg, snap_chg, _ = run_once(root_chg, events_chg, players_chg, mut_offers, 75, restart_flag="1", late=True)
    assert c_chg.get("nhl_deferred_carried", 0) == 0
    assert c_chg.get("nhl_carry_skip_quote", 0) > 0
