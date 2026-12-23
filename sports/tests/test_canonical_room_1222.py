"""canonical-room 2026-12-22 (SPORTS_CANONICAL_ROOM_1222): the archive pass goes on where the last one stopped, moves a part with a
short write lock, and loses nothing.

- a store drained by the new loop reads the same as a TWIN that kept every row, and as a store drained by the former loop:
  past moments, one game's offers, revisions, settlement and closing-line reads;
- a pass killed at any step, also between a part's commit and the saved resume key, leaves every row readable exactly once;
- no cold row is skipped, and every source is reached although a few rows of a rare day are always held;
- the read-ahead visits every index and changes nothing; its failure never stops a part;
- a rejected record read again unchanged is counted on its first row, any other change is a new row."""
import hashlib
import os
import random
import subprocess
import sys
import textwrap
import zlib
from datetime import datetime, timedelta, timezone
from pathlib import Path

import pytest

from sports import adapters, archive, line_moves, line_vs_usual, settle_heads, settlement, store, worker
from sports.contracts import SideQuote
from sports.tests import helpers as h

FLAG = "SPORTS_CANONICAL_ROOM_1222"
NOW = datetime(2026, 10, 24, 12, 0, tzinfo=timezone.utc)
SOURCES = ("betrivers", "fanduel", "kalshi", "polymarket", "prizepicks", "underdog")


def _ts(t):
    return t.strftime("%Y-%m-%dT%H:%M:%SZ")


def _quote(src, key, league, ev, t, p):
    sides = (SideQuote("over", True, "exchange_yes_no", bid=p, ask=round(p + 0.02, 2)),
             SideQuote("under", True, "exchange_yes_no", bid=round(0.98 - p, 2), ask=round(1 - p, 2)))
    return h.offer(platform=src, oid=key, league=league, event_id=f"{league}:espn:{ev}", player_id=f"{league}:player:espn:{ev}",
                   line=20.5 + (int(p * 100) % 3), sides=sides, observed_at=_ts(t))


def _fill(con, seed=3, n=150):
    """Every source and both leagues; lines listed for hours up to nine days, prices that return to an earlier value."""
    rnd, rows = random.Random(seed), []
    for i in range(n):
        src, lg = SOURCES[i % len(SOURCES)], ("nba", "nfl")[i % 5 == 0]
        t = NOW - timedelta(days=rnd.uniform(0.5, 12))
        for _ in range(rnd.randint(1, 9)):
            rows.append((t, src, f"{src}:{(i * 7919) % 1000:03d}", lg, i % 12, rnd.choice((0.40, 0.45, 0.50))))
            t += timedelta(hours=rnd.uniform(0.2, 40))
            if t > NOW:
                break
    for t, *a in sorted(rows):
        store.put(con, _quote(*a[:4], t, a[4]), commit=False)
    for ev in range(12):
        for lg in ("nba", "nfl"):
            store.put(con, h.event(eid=f"{lg}:espn:{ev}", start=_ts(NOW - timedelta(days=2))), commit=False)
    con.commit()


def _rows(con, tbl="records_all", exact=True):
    out = {}
    for r in con.execute(f"SELECT * FROM {tbl} WHERE kind='offer'"):
        d = dict(r)
        assert d["rid"] not in out, "a row is readable twice"
        if isinstance(d["payload"], (bytes, bytearray)):
            d["payload"] = zlib.decompress(d["payload"]).decode()
        if not exact:                                   # another store: written at another second
            d.pop("stored_at")
            d["content_hash"] = d["content_hash"].split("~")[0]
        out[d["rid"]] = d
    return out


def _reads(con):
    """What settlement, closing lines, graded history and past-moment readers get."""
    out = {}
    for k in range(0, 13 * 24, 9):
        at = _ts(NOW - timedelta(hours=k))
        for lg in ("nba", "nfl"):
            out["as_of", lg, at] = store.offers(con, league=lg, as_of=at, limit=100000)
    for lg in ("nba", "nfl"):
        for ev in range(12):
            eid = f"{lg}:espn:{ev}"
            final = h.event(eid=eid, status="final")
            cand = worker._settle_candidates(con, eid)
            box = {"pts": h.stat(pid=f"{lg}:player:espn:{ev}", eid=eid)}
            out["settle", eid] = (cand, [settlement.settle_offer(o, box, final, _ts(NOW)) for _, o in cand])
            out["heads", eid] = [tuple(r) for r in settle_heads.current(con, eid, 100000, store.CURRENT_SQL)]
    keys = sorted({(r["source"], r["source_key"]) for r in _rows(con).values()})
    for k in keys:
        out["revisions", k] = [({**m, "content_hash": str(m.get("content_hash")).split("~")[0]}, o)
                               for m, o in store.revisions(con, "offer", *k)]
        out["latest", k] = store.latest(con, "offer", *k)
        revs = [dict(r) for r in con.execute("SELECT rid, revision, line, late, known_at, event_id FROM records_all WHERE "
                                             "kind='offer' AND source=? AND source_key=? ORDER BY revision", k)]
        out["closing", k] = line_vs_usual.closing_of(revs, _ts(NOW - timedelta(days=2)))
    out["moves"] = sorted(line_moves._batch(con, keys, line_moves.monotonic() + 60))
    for r in _rows(con).values():
        m = store.row_meta(con, r["record_id"])             # an archived row brings more columns: compare the named ones
        m = {k: m.get(k) for k in ("observed_at", "known_at", "last_seen_at", "seen_count", "late", "revision",
                                   "source_updated_at", "last_source_updated_at", "origin")}
        out["meta", r["record_id"]] = (m, store.get(con, r["record_id"]))
    return out


@pytest.fixture
def small(monkeypatch):
    for name, v in (("PART_ROWS", 10), ("ROOM_EMIT_ROWS", 25), ("ROOM_SCAN_ROWS", 120), ("SCAN_EMIT_ROWS", 60),
                    ("SCAN_MAX_ROWS", 200)):
        monkeypatch.setattr(archive, name, v)


def _drain(con, now=NOW, **kw):
    for n in range(1, 200):
        out = archive.run_pass(con, now=now, **kw)
        assert out["error"] is None, out
        if out["stopped"] == "done":
            return n
    raise AssertionError("never finished")


def _use(monkeypatch, tmp_path, name):
    from sports import config
    d = tmp_path / name
    d.mkdir()
    monkeypatch.setattr(config, "DATA_DIR", d)
    return store.connect(d / "canonical.db")


def test_the_same_answers_as_a_store_that_kept_every_row(monkeypatch, tmp_path, small):
    twin = _use(monkeypatch, tmp_path, "twin")
    _fill(twin)
    # 40 lines come back (many of them archived by then): at a price never seen, then at the price of an old stored revision
    back = [_quote(s, k, *e.split(":espn:"), NOW + timedelta(hours=t), p) for s, k, e in
            twin.execute("SELECT source, source_key, MAX(event_id) FROM records WHERE kind='offer' GROUP BY 1, 2 ORDER BY 1, 2 "
                         "LIMIT 40").fetchall() for t, p in ((1, 0.31), (2, 0.40))]
    before = _reads(twin)
    store.put_many(twin, back)                          # half of these lines were archived in the other two stores
    after, want = _reads(twin), _rows(twin, exact=False)
    got = {}
    for mode in ("1", "0", "10"):                       # "10": switched 1, 0, 1, 0 ... between passes that share one resume key
        con = _use(monkeypatch, tmp_path, "mode" + mode)
        _fill(con)
        for n in range(200):
            monkeypatch.setenv(FLAG, mode[n % len(mode)])
            out = archive.run_pass(con, now=NOW, max_parts=3)
            assert out["error"] is None, out
            if out["stopped"] == "done" and n >= 4:
                break
        monkeypatch.setenv(FLAG, "0")
        _drain(con)                                     # a full pass finds nothing the short ones skipped for good
        assert con.execute("SELECT COUNT(*) FROM arch_revs").fetchone()[0] > 200
        assert _reads(con) == before
        store.put_many(con, back)
        assert _reads(con) == after and _rows(con, exact=False) == want
        got[mode] = ({r["rid"] for r in _rows(con, "records").values()}, store.offers(con, league="nba", limit=100000),
                     store.offers(con, league="nfl", platform="kalshi", limit=100000))
        assert archive.verify(con)["bad"] == []
        con.close()
    assert got["1"] == got["0"] == got["10"]            # the same rows moved, the same current lists
    twin.close()


_KILL = textwrap.dedent("""
    import os, sys
    sys.path.insert(0, ROOT)
    os.environ["SPORTS_DATA_DIR"] = DATA
    from sports import archive, config, store
    from pathlib import Path
    from datetime import datetime, timezone
    config.DATA_DIR = Path(DATA)
    archive.PART_ROWS, archive.ROOM_EMIT_ROWS, archive.ROOM_SCAN_ROWS = 10, 25, 120
    left = [NTH]
    def hook(name, **kw):
        if name == STEP:
            left[0] -= 1
            if left[0] == 0:
                os._exit(9)
    archive._STEP_HOOK = hook
    archive.run_pass(store.connect(Path(DATA) / "canonical.db"), now=datetime(2026, 10, 24, 12, tzinfo=timezone.utc))
""")


@pytest.mark.parametrize("step", ["written", "renamed", "manifest", "deleted", "part done"])
def test_a_pass_killed_again_and_again_loses_and_skips_nothing(step, small):
    from sports import config
    con = store.connect()
    _fill(con)
    want, cut = _rows(con, "records"), _ts(NOW - timedelta(hours=archive.AFTER_H))
    cold = {r[0] for r in archive.scan(con, cut)["rows"]}
    con.close()
    root = str(Path(__file__).resolve().parents[2])
    for nth in (1, 4, 3):                               # killed at the 1st, then the 4th, then the 3rd time it gets there
        code = f"ROOT={root!r}\nDATA={str(config.DATA_DIR)!r}\nSTEP={step!r}\nNTH={nth}\n" + _KILL
        r = subprocess.run([sys.executable, "-c", code], capture_output=True, text=True, timeout=120, stdin=subprocess.DEVNULL,
                           env={**os.environ, FLAG: "1"})
        assert r.returncode == 9, r.stderr[-1500:]
        c = store.connect()
        assert _rows(c) == want
        c.close()
    c = store.connect()
    assert _drain(c) <= 2                               # one pass to the end of the index, at most one for what lies before
    assert _rows(c) == want and archive.verify(c)["bad"] == []
    assert not cold & set(_rows(c, "records"))          # every cold row left the hot table
    c.close()


def _more(con, src, tag, n, days=5):
    for i in range(n):
        key = hashlib.md5(f"{tag}{i}".encode()).hexdigest() if n > 1 else tag    # as live: keys do not follow time
        store.put(con, _quote(src, key, "nba", i % 12, NOW - timedelta(days=days), 0.4), commit=False)
    con.commit()


def test_every_source_is_reached_while_new_cold_lines_keep_coming_at_the_front(monkeypatch, tmp_path, small):
    """Live 2026-12-22/23: each pass had time for about the cold rows of the first 1,000,000 index rows, one held row kept the
    resume key at the start, and new cold rows arrived there before the next pass: the sources behind them never moved."""
    done = {}
    for mode in ("1", "0"):
        monkeypatch.setenv(FLAG, mode)
        con = _use(monkeypatch, tmp_path, "m" + mode)
        _more(con, "betrivers", "0", 1, days=9)
        for s in SOURCES[1:]:
            _more(con, s, "x", 35)
        keys = []
        for n in range(24):
            _more(con, "betrivers", f"n{n:02d}", 31)
            assert archive.run_pass(con, now=NOW, max_parts=3)["error"] is None
            keys.append(archive._read_json(archive._state_path())["cursor"])
        done[mode] = ({r[0] for r in con.execute("SELECT DISTINCT d.v FROM arch_segs g JOIN archive_dims d ON d.id = g.source")},
                      keys)
        con.close()
    assert done["1"][0] == set(SOURCES) and len({k[0] for k in done["1"][1] if k}) >= 4
    assert done["0"] == ({"betrivers"}, [None] * 24)    # the former loop: only the first source, the key never moves


def test_a_pass_that_starts_midway_reads_every_row_once(small, monkeypatch):
    con = store.connect()
    _fill(con)
    total = con.execute("SELECT COUNT(*) FROM records WHERE kind='offer'").fetchone()[0]
    key = con.execute("SELECT source, league, source_key FROM records WHERE kind='offer' ORDER BY 1, 2, 3 LIMIT 1 OFFSET ?",
                      (total // 2,)).fetchone()
    archive._write_json(archive._state_path(), {"cursor": list(key)})
    out = archive.run_pass(con, now=NOW)
    lp = archive.last_pass()
    assert out["stopped"] == "done" and not out["more_pending"] and lp["rows_scanned"] <= total + archive.ROOM_SCAN_ROWS
    assert not archive.scan(con, _ts(NOW - timedelta(hours=archive.AFTER_H)))["rows"]
    assert lp["quarantine_rows"] == 0 and lp["part_split_s"]["lock"] >= 0 and lp["remaining_estimate_rows"] == 0
    con.close()


def test_a_refused_row_stays_hot_and_everything_else_leaves(small):
    con = store.connect()
    _fill(con)
    cut = _ts(NOW - timedelta(hours=archive.AFTER_H))
    cold = {r[0] for r in archive.scan(con, cut)["rows"]}
    bad = sorted(cold)[len(cold) // 2]
    con.execute("UPDATE records SET content_hash = 'tampered' || rid WHERE rid = ?", (bad,))
    con.commit()
    want, outs = _rows(con, "records"), []
    for _ in range(archive.REFUSE_AFTER + 1):
        outs.append(archive.run_pass(con, now=NOW))
        assert _rows(con) == want
    assert all("do not re-derive their content hash" in o["error"] for o in outs[:-1])
    assert outs[-1]["error"] is None and outs[-1]["stopped"] == "done"
    assert cold & set(_rows(con, "records")) == {bad} and archive.last_pass()["refused_rows"] == 1
    con.close()


def test_no_batch_and_no_part_starts_past_the_budget(small, monkeypatch):
    con = store.connect()
    _fill(con)
    clock, real = [1000.0], archive._archive_part
    monkeypatch.setattr(archive.time, "time", lambda: clock[0])

    def part(*a, **k):
        clock[0] += 200
        return real(*a, **k)
    monkeypatch.setattr(archive, "_archive_part", part)
    out = archive.run_pass(con, now=NOW, time_budget_s=600)
    assert out["error"] is None and out["stopped"] == "time budget" and len(out["parts"]) == 2 and clock[0] == 1400.0
    con.close()


def test_the_read_ahead_visits_every_index_and_is_only_advice(small, monkeypatch):
    con = store.connect()
    _fill(con)
    names = {r[1] for r in con.execute("PRAGMA main.index_list(records)")}
    assert names == {n for n, _ in archive.WARM_LOOKUPS}    # a new index must be added there
    con.execute("CREATE TEMP TABLE warm_ids (r INTEGER PRIMARY KEY)")
    plan = " | ".join(r[3] for r in con.execute("EXPLAIN QUERY PLAN " + archive.warm_sql(con)))
    for n in names:
        assert f"INDEX {n} (" in plan, (n, plan)
    assert "SCAN x" not in plan and "SEARCH r USING INTEGER PRIMARY KEY" in plan
    rids = [r[0] for r in con.execute("SELECT rid FROM records WHERE kind='offer' AND late=0")]
    want, path = _rows(con, "records"), con.execute("PRAGMA database_list").fetchone()[2]
    got = archive._warm_chunk(path, rids, archive.time.monotonic() + 30)
    assert set(got[1:]) == {float(len(rids))} and len(got) == 13    # each row's entry was found in all twelve
    assert archive._warm(con, rids) is True and _rows(con, "records") == want

    def broken(*a):
        raise OSError("disk")
    monkeypatch.setattr(archive, "_warm_chunk", broken)
    assert archive._warm(con, rids) is False
    _drain(con)
    assert _rows(con) == want
    con.close()


def test_switch_off_is_the_former_pass(small, monkeypatch):
    con = store.connect()
    _fill(con)
    monkeypatch.setenv(FLAG, "0")
    seen, real = [], archive._archive_part
    monkeypatch.setattr(archive, "_archive_part", lambda *a, **k: seen.append(k) or real(*a, **k))
    monkeypatch.setattr(archive, "_warm", lambda *a: pytest.fail("no read-ahead"))
    monkeypatch.setattr(archive, "_drain_room", lambda *a: pytest.fail("the new loop"))
    assert archive.run_pass(con, now=NOW)["error"] is None
    lp = archive.last_pass()
    assert seen and not any(seen) and "lock" not in lp["part_split_s"] and "quarantine_rows" not in lp
    con.close()


def _reject(con, at, line=float("nan"), key="bad"):
    b = adapters.Batch()
    b.add(h.offer(oid=key, line=line, observed_at=at, known_at=at))
    b.q("context", "espn", None, "injury_without_athlete_id")
    b.q("offer", "prizepicks", "combo", "multi_player_or_non_single_stat", {"projection_type": "Combo"})
    store.quarantine_many(con, b.quarantine, "nba", at)


def _kept(con):
    return [tuple(r) for r in con.execute("SELECT source_key, observed_at, last_seen_at, seen_count FROM quarantine ORDER BY qid")]


def test_a_rejected_record_is_stored_once_and_counted(monkeypatch):
    con, t = store.connect(), [f"2026-10-24T0{i}:00:00Z" for i in range(5)]
    for at in t[:3]:
        _reject(con, at)
    assert _kept(con) == [("bad", t[0], t[2], 3), (None, t[0], t[2], 3), ("combo", t[0], None, 1)]
    _reject(con, t[3], line=float("inf"))               # another reason: a real change is a new row
    assert [r[0] for r in _kept(con)] == ["bad", None, "combo", "bad"]
    b = adapters.Batch()
    b.add(h.offer(oid="bad", line=float("nan"), observed_at=t[4], known_at=t[4], player_name="Someone Else"))
    store.quarantine_many(con, b.quarantine, "nba", t[4])   # the same reason, other content: a new row too
    assert _kept(con)[-1] == ("bad", t[4], None, 1) and len(_kept(con)) == 5
    monkeypatch.setenv(FLAG, "0")                       # as before: a row per read
    n = len(_kept(con))
    _reject(con, t[3])
    _reject(con, t[4])
    assert len(_kept(con)) == n + 4
    con.close()
