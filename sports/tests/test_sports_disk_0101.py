"""disk-room-0101 (SPORTS_DISK_ROOM_0101): unstick multi-league archive cursor pinning, speed up arch-2 index
writes inside BEGIN IMMEDIATE, stop started-game Polymarket revision churn, and stop duplicate quarantine
AUTOINCREMENT/WAL writes.

Switch SPORTS_DISK_ROOM_0101=0 restores exact prior behavior everywhere."""
from __future__ import annotations

import hashlib
import os
import subprocess
import sys
import textwrap
from datetime import datetime, timedelta, timezone
from pathlib import Path

import pytest

from sports import adapters, archive, store
from sports.books import sources
from sports.contracts import SideQuote
from sports.tests import helpers as h
from sports.tests.test_canonical_room_1222 import _rows, _ts, _use

FLAG = "SPORTS_DISK_ROOM_0101"
NOW = datetime(2027, 1, 1, 6, 0, tzinfo=timezone.utc)


def _quote(src, key, league, ev, t, p):
    sides = (SideQuote("over", True, "exchange_yes_no", bid=p, ask=round(p + 0.02, 2)),
             SideQuote("under", True, "exchange_yes_no", bid=round(0.98 - p, 2), ask=round(1 - p, 2)))
    return h.offer(platform=src, oid=key, league=league, event_id=f"{league}:espn:{ev}",
                   player_id=f"{league}:player:espn:{ev}", line=20.5 + (int(p * 100) % 3),
                   sides=sides, observed_at=_ts(t))


def _seed_multileague_livelock(con, seed_round=0):
    """Reproduce the live 2026-12-28..2027-01-01 cursor stall:
    - bovada/nba has a small cold tail (< PART_ROWS)
    - bovada/nfl has many cold rows (several full PART_ROWS parts) + ongoing inflow
    - later sources (fanduel, kalshi, polymarket, prizepicks, underdog) have cold rows behind bovada."""
    old = NOW - timedelta(days=5)
    if seed_round == 0:
        for i in range(4):
            store.put(con, _quote("bovada", f"nba_{i:02d}", "nba", i % 4, old, 0.44), commit=False)
        for i in range(55):
            k = hashlib.md5(f"bovada_nfl_0_{i}".encode()).hexdigest()[:16]
            store.put(con, _quote("bovada", k, "nfl", i % 6, old, 0.46), commit=False)
        for src in ("fanduel", "kalshi", "polymarket", "prizepicks", "underdog"):
            for i in range(14):
                k = hashlib.md5(f"{src}_{i}".encode()).hexdigest()[:16]
                store.put(con, _quote(src, k, "nba", i % 5, old, 0.48), commit=False)
    else:
        for i in range(38):
            k = hashlib.md5(f"bovada_nfl_{seed_round}_{i}".encode()).hexdigest()[:16]
            store.put(con, _quote("bovada", k, "nfl", i % 6, old, 0.46), commit=False)
    con.commit()


def test_multileague_cursor_advances_across_all_sources(monkeypatch, tmp_path):
    """Before disk-room-0101: a < PART_ROWS tail of bovada/nba followed by >= PART_ROWS of bovada/nfl kept
    marks[1] pinned on bovada/nba forever while bounded passes ran out of parts/budget. With SPORTS_DISK_ROOM_0101=1,
    the completed nba tail flushes first, releasing marks[1] and draining every downstream source."""
    for name, val in (("PART_ROWS", 10), ("ROOM_EMIT_ROWS", 25), ("ROOM_SCAN_ROWS", 200)):
        monkeypatch.setattr(archive, name, val)

    results = {}
    for mode in ("0", "1"):
        monkeypatch.setenv(FLAG, mode)
        con = _use(monkeypatch, tmp_path, f"live_{mode}")
        cursors = []
        for r in range(6):
            _seed_multileague_livelock(con, seed_round=r)
            out = archive.run_pass(con, now=NOW, max_parts=4)
            assert out["error"] is None, out
            cursors.append(archive._read_json(archive._state_path()).get("cursor"))
        archived_sources = {
            row[0] for row in con.execute(
                "SELECT DISTINCT d.v FROM arch_segs g JOIN archive_dims d ON d.id = g.source"
            )
        }
        assert archive.verify(con)["bad"] == []
        results[mode] = (archived_sources, cursors)
        con.close()

    # OFF reproduces the exact production livelock: stuck on bovada forever, zero downstream sources archived.
    assert results["0"][0] == {"bovada"}
    assert all(c is None or c[0] == "bovada" for c in results["0"][1])

    # ON breaks the livelock and reaches every downstream source.
    assert results["1"][0] == {"bovada", "fanduel", "kalshi", "polymarket", "prizepicks", "underdog"}
    assert len({c[0] for c in results["1"][1] if c}) >= 3


def test_fast_index2_produces_identical_rows_with_zero_seg_updates_and_restores_wal_pragma(monkeypatch, tmp_path):
    """_write_index2_fast writes identical arch_segs/arch_revs/arch_text rows with zero UPDATE arch_segs inside
    BEGIN IMMEDIATE, and run_pass restores wal_autocheckpoint cleanly."""
    for name, val in (("PART_ROWS", 15), ("ROOM_EMIT_ROWS", 30), ("ROOM_SCAN_ROWS", 200)):
        monkeypatch.setattr(archive, name, val)

    snapshots = {}
    seg_updates = {}
    for mode in ("0", "1"):
        monkeypatch.setenv(FLAG, mode)
        con = _use(monkeypatch, tmp_path, f"idx_{mode}")
        before_wal = con.execute("PRAGMA wal_autocheckpoint").fetchone()[0]
        old = NOW - timedelta(days=5)
        for i in range(20):
            for rev_i, price in enumerate((0.40, 0.45, 0.50)):
                t = old + timedelta(minutes=rev_i * 10)
                store.put(con, _quote("fanduel", f"fd:{i:02d}", "nba" if i % 2 == 0 else "nfl", i % 4, t, price),
                          commit=False)
        con.commit()
        want = _rows(con, "records")

        sql_log = []
        con.set_trace_callback(sql_log.append)
        out = archive.run_pass(con, now=NOW)
        con.set_trace_callback(None)
        assert out["error"] is None and out["stopped"] == "done"
        assert con.execute("PRAGMA wal_autocheckpoint").fetchone()[0] == before_wal
        assert _rows(con, "records_all") == want
        assert archive.verify(con)["bad"] == []

        seg_updates[mode] = [q for q in sql_log if "UPDATE arch_segs" in q]
        segs = sorted(tuple(r) for r in con.execute(
            "SELECT dk.v, ds.v, g.source_key, dl.v, de.v, dp.v, dst.v, dpl.v, g.min_rev, g.max_rev "
            "FROM arch_segs g "
            "JOIN archive_dims dk ON dk.id = g.kind "
            "JOIN archive_dims ds ON ds.id = g.source "
            "LEFT JOIN archive_dims dl ON dl.id = g.league "
            "LEFT JOIN archive_dims de ON de.id = g.event_id "
            "LEFT JOIN archive_dims dp ON dp.id = g.player_id "
            "LEFT JOIN archive_dims dst ON dst.id = g.stat "
            "LEFT JOIN archive_dims dpl ON dpl.id = g.platform"
        ).fetchall())
        revs = sorted(tuple(r) for r in con.execute("SELECT rid, revision, h, known, late FROM arch_revs").fetchall())
        texts = sorted(tuple(r) for r in con.execute("SELECT rid, record_id, known_at FROM arch_text").fetchall())
        snapshots[mode] = (segs, revs, texts)
        con.close()

    assert len(seg_updates["0"]) > 0
    assert seg_updates["1"] == []
    assert snapshots["1"] == snapshots["0"]


def test_late_scan_scales_emit_rows_to_remaining_budget(monkeypatch, tmp_path):
    """After writing parts, a follow-up scan caps emit_rows to what can fit in the remaining time instead of
    scanning a full ROOM_EMIT_ROWS batch that cannot be moved before timeout."""
    monkeypatch.setenv(FLAG, "1")
    monkeypatch.setattr(archive, "PART_ROWS", 10)
    monkeypatch.setattr(archive, "ROOM_EMIT_ROWS", 50)
    monkeypatch.setattr(archive, "ROOM_SCAN_ROWS", 500)
    con = _use(monkeypatch, tmp_path, "emit_cap")
    old = NOW - timedelta(days=5)
    for i in range(90):
        store.put(con, _quote("fanduel", f"k{i:03d}", "nba", i % 5, old, 0.45), commit=False)
    con.commit()

    clock = [1000.0]
    monkeypatch.setattr(archive.time, "time", lambda: clock[0])
    real_part = archive._archive_part
    real_scan = archive.scan
    emits = []

    def fake_part(*a, **k):
        clock[0] += 40.0
        return real_part(*a, **k)

    def spy_scan(*a, **k):
        emits.append(k.get("emit_rows"))
        return real_scan(*a, **k)

    monkeypatch.setattr(archive, "_archive_part", fake_part)
    monkeypatch.setattr(archive, "scan", spy_scan)

    out = archive.run_pass(con, now=NOW, time_budget_s=280)
    assert out["error"] is None
    assert emits[0] == 50
    assert len(emits) >= 2 and emits[1] < 50
    assert archive.verify(con)["bad"] == []
    con.close()


_KILL_0101 = textwrap.dedent("""
    import os, sys
    sys.path.insert(0, ROOT)
    os.environ["SPORTS_DATA_DIR"] = DATA
    os.environ["SPORTS_DISK_ROOM_0101"] = "1"
    from sports import archive, config, store
    from pathlib import Path
    from datetime import datetime, timezone
    config.DATA_DIR = Path(DATA)
    archive.PART_ROWS, archive.ROOM_EMIT_ROWS, archive.ROOM_SCAN_ROWS = 10, 25, 200
    left = [NTH]
    def hook(name, **kw):
        if name == STEP:
            left[0] -= 1
            if left[0] == 0:
                os._exit(9)
    archive._STEP_HOOK = hook
    archive.run_pass(store.connect(Path(DATA) / "canonical.db"), now=datetime(2027, 1, 1, 6, tzinfo=timezone.utc))
""")


@pytest.mark.parametrize("step", ["written", "renamed", "manifest", "deleted", "part done"])
def test_crash_safety_under_disk_room_0101(monkeypatch, tmp_path, step):
    monkeypatch.setenv(FLAG, "1")
    for name, val in (("PART_ROWS", 10), ("ROOM_EMIT_ROWS", 25), ("ROOM_SCAN_ROWS", 200)):
        monkeypatch.setattr(archive, name, val)
    con = _use(monkeypatch, tmp_path, f"crash_{step.replace(' ', '_')}")
    _seed_multileague_livelock(con, seed_round=0)
    want = _rows(con, "records")
    data_dir = Path(con.execute("PRAGMA database_list").fetchone()[2]).parent
    con.close()

    root = str(Path(__file__).resolve().parents[2])
    code = f"ROOT={root!r}\nDATA={str(data_dir)!r}\nSTEP={step!r}\nNTH=2\n" + _KILL_0101
    r = subprocess.run([sys.executable, "-c", code], capture_output=True, text=True, timeout=120,
                       stdin=subprocess.DEVNULL, env={**os.environ, FLAG: "1"})
    assert r.returncode == 9, r.stderr[-1500:]

    c = store.connect(data_dir / "canonical.db")
    assert _rows(c) == want
    for _ in range(10):
        out = archive.run_pass(c, now=NOW)
        assert out["error"] is None
        if out["stopped"] == "done":
            break
    assert out["stopped"] == "done"
    assert _rows(c) == want and archive.verify(c)["bad"] == []
    assert c.execute("SELECT COUNT(*) FROM records WHERE kind='offer'").fetchone()[0] == 0
    c.close()


def test_polymarket_skips_started_and_past_games_only_when_enabled(monkeypatch):
    obs = "2027-01-01T05:45:00Z"
    ev_future = {
        "id": "10", "title": "Knicks vs. Celtics", "slug": "nba-nyk-bos-2027-01-02",
        "markets": [{
            "id": "m_future", "question": "Jayson Tatum: Points O/U 26.5", "outcomes": '["Yes", "No"]',
            "bestBid": 0.48, "bestAsk": 0.51, "line": 26.5, "gameStartTime": "2027-01-02 00:00:00+00",
            "liquidityNum": 500.0, "active": True, "closed": False, "acceptingOrders": True,
            "sportsMarketType": "points", "updatedAt": "2027-01-01T05:40:00Z",
        }],
    }
    ev_started = {
        "id": "11", "title": "Lakers vs. Warriors", "slug": "nba-lal-gsw-2027-01-01",
        "markets": [{
            "id": "m_started", "question": "LeBron James: Points O/U 24.5", "outcomes": '["Yes", "No"]',
            "bestBid": 0.62, "bestAsk": 0.65, "line": 24.5, "gameStartTime": "2027-01-01 03:00:00+00",
            "liquidityNum": 800.0, "active": True, "closed": False, "acceptingOrders": True,
            "sportsMarketType": "points", "updatedAt": "2027-01-01T05:44:00Z",
        }, {
            "id": "m_exact_tip", "question": "Stephen Curry: Points O/U 27.5", "outcomes": '["Yes", "No"]',
            "bestBid": 0.49, "bestAsk": 0.51, "line": 27.5, "gameStartTime": "2027-01-01 05:45:00+00",
            "liquidityNum": 800.0, "active": True, "closed": False, "acceptingOrders": True,
            "sportsMarketType": "points", "updatedAt": "2027-01-01T05:44:00Z",
        }],
    }
    ev_old_nostart = {
        "id": "12", "title": "Bulls vs. Heat", "slug": "nba-chi-mia-2026-12-28",
        "markets": [{
            "id": "m_old_slug", "question": "Jimmy Butler: Points O/U 19.5", "outcomes": '["Yes", "No"]',
            "bestBid": 0.40, "bestAsk": 0.45, "line": 19.5, "gameStartTime": None,
            "liquidityNum": 100.0, "active": True, "closed": False, "acceptingOrders": True,
            "sportsMarketType": "points", "updatedAt": "2026-12-28T23:00:00Z",
        }],
    }
    ev_today_nostart = {
        "id": "13", "title": "Suns vs. Nuggets", "slug": "nba-phx-den-2027-01-01",
        "markets": [{
            "id": "m_today_nostart", "question": "Nikola Jokic: Points O/U 28.5", "outcomes": '["Yes", "No"]',
            "bestBid": 0.49, "bestAsk": 0.52, "line": 28.5, "gameStartTime": None,
            "liquidityNum": 200.0, "active": True, "closed": False, "acceptingOrders": True,
            "sportsMarketType": "points", "updatedAt": "2027-01-01T05:40:00Z",
        }],
    }
    evs = [ev_future, ev_started, ev_old_nostart, ev_today_nostart]

    monkeypatch.setenv(FLAG, "1")
    b_on = sources.polymarket_offers(evs, "nba", obs)
    assert [r.offer_id for r in b_on.records] == ["polymarket:m_future", "polymarket:m_today_nostart"]
    assert b_on.skipped_started == 3

    monkeypatch.setenv(FLAG, "0")
    b_off = sources.polymarket_offers(evs, "nba", obs)
    assert [r.offer_id for r in b_off.records] == [
        "polymarket:m_future", "polymarket:m_started", "polymarket:m_exact_tip",
        "polymarket:m_old_slug", "polymarket:m_today_nostart",
    ]
    # Upcoming rows are byte-identical between ON and OFF.
    assert b_on.records[0] == b_off.records[0]
    assert b_on.records[1] == b_off.records[4]


def test_quarantine_stops_autoincrement_inflation_and_updated_at_duplication(monkeypatch, tmp_path):
    """Repeating unchanged non-timed PrizePicks quarantine rows must not inflate sqlite_sequence/MAX(qid),
    and timed invalid offers differing only in source_updated_at must update the existing row."""
    seqs = {}
    counts = {}
    for mode in ("0", "1"):
        monkeypatch.setenv(FLAG, mode)
        con = _use(monkeypatch, tmp_path, f"q_{mode}")
        for r in range(5):
            at = f"2027-01-01T0{r}:00:00Z"
            b = adapters.Batch()
            for i in range(50):
                b.q("offer", "prizepicks", f"pp_combo_{i}", "multi_player_or_non_single_stat",
                    {"projection_type": "Combo"})
            # Invalid timed offer whose source_updated_at ticks on every poll.
            bad_offer = h.offer(oid="pp_bad_timed", line=float("nan"), observed_at=at, known_at=at,
                                source_updated_at=f"2027-01-01T0{r}:05:00Z", source_time_unknown=False)
            b.add(bad_offer)
            store.quarantine_many(con, b.quarantine, "nfl", at)
        # Insert one brand-new row after the repeats to observe MAX(qid) jump.
        store.quarantine(con, "offer", "prizepicks", "pp_brand_new", "scope_unknown", {"stat": "X"}, "nfl",
                         "2027-01-01T05:00:00Z")
        seqs[mode] = con.execute("SELECT seq FROM sqlite_sequence WHERE name = 'quarantine'").fetchone()[0]
        max_qid = con.execute("SELECT MAX(qid) FROM quarantine").fetchone()[0]
        total_rows = con.execute("SELECT COUNT(*) FROM quarantine").fetchone()[0]
        timed_rows = con.execute("SELECT COUNT(*), MAX(seen_count) FROM quarantine WHERE source_key = 'pp_bad_timed'").fetchone()
        combo_meta = con.execute("SELECT last_seen_at, seen_count FROM quarantine WHERE source_key = 'pp_combo_0'").fetchone()
        counts[mode] = (max_qid, total_rows, tuple(timed_rows), tuple(combo_meta))
        con.close()

    # OFF reproduces live behavior: 4*50 = 200 wasted AUTOINCREMENT ticks + 5 separate rows for ticking source_updated_at.
    assert seqs["0"] > 200 and counts["0"][0] > 200
    assert counts["0"][2] == (5, 1)

    # ON: zero wasted AUTOINCREMENT ticks (50 combos + 1 timed + 1 new = 52), timed deduplicated to 1 row seen 5 times,
    # and non-timed combo keeps (last_seen_at=None, seen_count=1) matching test_canonical_room_1222.
    assert seqs["1"] == 52
    assert counts["1"][0] == 52 and counts["1"][1] == 52
    assert counts["1"][2] == (1, 5)
    assert counts["1"][3] == (None, 1)
