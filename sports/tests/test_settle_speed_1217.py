"""SPORTS_SETTLE_SPEED_1217 / SPORTS_ARCHIVE_SPEED_1217: fewer reads, the same rows, files, counts and refusals."""
import hashlib
import json
import random
import shutil
from dataclasses import replace
from datetime import datetime, timedelta, timezone

import pytest

from sports import adapters, archive, config, espn, settle_run, settlement, store, worker
from sports.tests import helpers as h

SETTLE, ARCHIVE = "SPORTS_SETTLE_SPEED_1217", "SPORTS_ARCHIVE_SPEED_1217"
NOW = datetime(2026, 12, 16, 12, tzinfo=timezone.utc)
STAMP = "2026-12-16T12:00:00Z"
GAMES = [f"nba:espn:{i}" for i in range(1, 7)]
OLD = [f"nba:espn:{i}" for i in (90, 91, 92)]            # before the lookback: settled / offers only / nothing
BOOKS = ("prizepicks", "underdog", "kalshi", "polymarket", "fanduel", "bovada", "oddsapi:abc")
PLAYERS = [f"nba:player:espn:{i}" for i in range(1, 7)]


def ts(t):
    return t.strftime("%Y-%m-%dT%H:%M:%SZ")


def start_of(i):
    return NOW - timedelta(hours=8 + 15 * i)


def fill(con, seed):
    """Shared keys over games and books, moves and returns, late rows, no player, no event, another league, equal times."""
    rnd = random.Random(seed)
    for i, eid in enumerate(GAMES):
        store.put(con, h.event(eid=eid, start=ts(start_of(i)), status="final", observed_at=ts(NOW - timedelta(days=8))))
    for eid in OLD:
        store.put(con, h.event(eid=eid, start="2026-11-20T01:00:00Z", status="final", observed_at="2026-11-20T09:00:00Z"))
    def offer(book, key, eid, when, **kw):
        return store.put(con, h.offer(platform=book, oid=key, event_id=eid, observed_at=ts(when), **kw))["status"]
    offer("prizepicks", "old-settled", OLD[0], NOW - timedelta(days=26))
    offer("prizepicks", "old-open", OLD[1], NOW - timedelta(days=26))
    e = h.event(eid=OLD[0], status="final")
    settlement.record(con, settlement.settle_offer(h.offer(oid="old-settled", event_id=OLD[0]),
                                                   {"pts": h.stat(eid=OLD[0])}, e, "2026-11-20T10:00:00Z"))
    seen = set()
    for n in range(900):
        i = rnd.randrange(len(GAMES))
        when = start_of(i) - timedelta(minutes=rnd.choice((5, 5, 60, 600, 1500, 1501)))
        eid = None if rnd.random() < .03 else GAMES[i]
        key = f"k{rnd.randrange(12)}" if rnd.random() < .25 else f"g{i}:{rnd.randrange(14)}"
        kw = {"league": "nfl"} if rnd.random() < .02 else {}
        seen.add(offer(rnd.choice(BOOKS), key, eid, when, line=rnd.randrange(8, 30) + .5,
                       player_id=None if rnd.random() < .05 else rnd.choice(PLAYERS), **kw))
        if n == 450:
            archive.run_pass(con, now=NOW)               # later puts return to archived identities
            con.isolation_level = ""
    assert {"inserted", "revision", "late"} <= seen


def espn_box(monkeypatch, shift=0, missing=()):
    monkeypatch.setattr(espn, "summary_and_raw", lambda lg, eid, refresh=False: ({"completed": True}, None))

    def box(summ, lg, eid, at, **kw):
        b = adapters.Batch()
        for n, pid in enumerate(PLAYERS):
            if eid in GAMES + OLD and n not in missing:
                b.add(h.stat(pid=pid, part="pts", value=float(9 + 3 * n + shift), eid=eid, observed_at=at,
                             **({"participation": "did_not_play"} if n == 5 else {})))
        return b
    monkeypatch.setattr(adapters, "espn_box", box)


def dump(con):
    names = [r[0] for r in con.execute("SELECT name FROM main.sqlite_master WHERE type='table' AND name NOT LIKE 'sqlite_%' "
                                       "ORDER BY name")]
    return {t: [tuple(r) for r in con.execute(f"SELECT * FROM main.{t} ORDER BY 1")] for t in names}


def clock(monkeypatch):
    for mod in (worker, store):
        monkeypatch.setattr(mod, "now_utc", lambda: STAMP)


TIMES = ("read_s", "write_s", "setup_s", "espn_s", "box_s", "archive", "selection")


def plain(out):
    out = json.loads(json.dumps(out))
    out.pop("moved_check_s")
    for k in TIMES:
        out["settle_io"].pop(k, None)
    return out


@pytest.mark.parametrize("seed,bound", [(0, None), (1, None), (2, None), (3, None), (4, ("CHUNK", 2)),
                                        (5, ("SPAN_MAX", 10))])
def test_a_run_selects_settles_and_stores_exactly_what_the_old_one_did(tmp_path, monkeypatch, seed, bound):
    clock(monkeypatch)
    if bound:
        monkeypatch.setattr(settle_run, *bound)
    with store.opened() as con:
        fill(con, seed)
        con.execute("PRAGMA wal_checkpoint(TRUNCATE)")
    results = {}
    for flag in ("0", "1"):
        base = tmp_path / f"copy{flag}"
        base.mkdir()
        shutil.copy(config.DATA_DIR / "canonical.db", base / "canonical.db")
        shutil.copytree(config.DATA_DIR / "archive", base / "archive")
        monkeypatch.setenv(SETTLE, flag)
        with store.opened(base / "canonical.db") as con:
            got = []
            for shift, missing in ((0, ()), (0, ()), (0, (2,)), (2, ())):     # new, replay, partial box, correction
                espn_box(monkeypatch, shift, missing)
                cands = {}
                real = worker._settle_candidates

                def watch(c, eid, *a, **kw):
                    cands[eid] = real(c, eid, *a, **kw)
                    return cands[eid]
                with monkeypatch.context() as mp:
                    mp.setattr(worker, "_settle_candidates", watch)
                    out = worker.settle_league(con, "nba", now=STAMP)
                got.append((plain(out), cands))
                if flag == "1":
                    used = out["settle_io"]["selection"]
                    if bound == ("SPAN_MAX", 10):
                        assert used["off"] == "rid range" and used["indexed"] == 0
                    else:
                        assert used["off"] is None and used["indexed"] == len(cands) > 4
                        assert used["walks"] == (1 if bound is None else (used["indexed"] + 1) // 2)
            results[flag] = (got, dump(con))
    old, new = results["0"], results["1"]
    assert new[0] == old[0]
    assert new[1] == old[1]
    runs = [r for r, _ in old[0]]
    assert runs[0]["settlements"]["inserted"] > 100 and runs[0]["moved"] > 0
    assert runs[1]["settlements"]["unchanged"] > 0 and runs[2]["settlements"]["kept"] > 0
    assert runs[3]["settlements"]["revision"] > 0
    assert {r[9] for r in old[1]["records"] if r[1] == "settlement"} >= {OLD[0], OLD[1], *GAMES}


def test_a_run_reads_offer_choice_from_index_pages_only():
    """No table row per stored revision: that visit was half of the live run."""
    with store.opened() as con:
        fill(con, 10)
        seen = []
        con.set_trace_callback(seen.append)
        run = settle_run.Run(con, GAMES, worker._settle_source)
        assert run.current(GAMES[0], 100000)
        con.set_trace_callback(None)
        plans = {}
        for sql in seen:
            if sql.lstrip().upper().startswith("SELECT"):
                plans[sql] = " | ".join(r[3] for r in con.execute("EXPLAIN QUERY PLAN " + sql))
        marks = [p for s, p in plans.items() if "INDEXED BY records_event" in s]
        walks = [p for s, p in plans.items() if "INDEXED BY records_current" in s]
        assert len(marks) == len(GAMES) and len(walks) > 4
        assert [p for p in marks + walks if "COVERING INDEX" not in p or "TEMP B-TREE" in p] == []
        cold = next(p for s, p in plans.items() if "arch_text" in s)
        assert all(x in cold for x in ("archive_rows_event", "arch_segs_event", "arch_revs_seg")) and "SCAN" not in cold


def every(con, limit=100000):
    run = settle_run.Run(con, GAMES, worker._settle_source)
    return run, {e: worker._settle_candidates(con, e, limit, run=run) for e in GAMES}


def test_limits_books_and_games_outside_the_run_keep_the_old_window(monkeypatch):
    with store.opened() as con:
        fill(con, 11)
        for limit in (0, 1, 5, 40, 90, 300, 100000):
            assert every(con, limit)[1] == {e: worker._settle_candidates(con, e, limit) for e in GAMES}
        run, _ = every(con)
        assert run.current("nba:espn:777", 100000) is None


def test_a_game_with_more_rows_than_the_limit_but_fewer_offers_stays_on_the_index():
    with store.opened() as con:
        fill(con, 16)
        rows = {e: con.execute("SELECT COUNT(*) FROM records_meta_all WHERE kind='offer' AND event_id=?", (e,)).fetchone()[0]
                for e in GAMES}
        old = {e: worker._settle_candidates(con, e) for e in GAMES}
        limit = max(rows.values()) - 1
        run, got = every(con, limit)
        assert got == old and run.others is not None and run.stats["other"] == 0


def test_two_rows_with_one_revision_number_use_the_old_selection():
    with store.opened() as con:
        for i in range(3):
            store.put(con, h.offer(oid=f"a{i}", event_id=GAMES[i], observed_at=ts(NOW)))
            store.put(con, h.offer(oid=f"a{i}", event_id=GAMES[i], line=30.5, observed_at=ts(NOW)))
        con.execute("DROP INDEX records_ident_rev")
        con.execute("UPDATE records SET revision=1 WHERE source_key='a1'")
        run, got = every(con)
        assert got == {e: worker._settle_candidates(con, e) for e in GAMES}
        assert run.stats["other"] == 1 and ("prizepicks", "a1") in run.maybe_moved(GAMES[1], [("prizepicks", "a1")])


def test_rows_stored_after_the_walk_are_never_missed():
    with store.opened() as con:
        fill(con, 12)
        run, rows = every(con)
        assert run.stats["walks"] == 1 and run.stats["other"] == 0
        when = ts(NOW)
        rid, o = next((r, x) for r, x in rows[GAMES[0]] if x.platform == "prizepicks")
        store.put(con, replace(o, line=o.line + 5, observed_at=when, known_at=when))
        got = worker._settle_candidates(con, GAMES[0], run=run)
        assert got == worker._settle_candidates(con, GAMES[0]) != rows[GAMES[0]]
        _, o = next((r, x) for r, x in rows[GAMES[1]] if x.platform == "underdog")
        store.put(con, replace(o, event_id="nba:espn:500", observed_at=when, known_at=when))     # moved meanwhile
        for use in (run, None):
            out = {"moved": 0, "moved_examples": [], "moved_check_s": 0.0}
            cand = worker._settle_candidates(con, GAMES[1], run=use)
            moved = worker._moved_offers(con, h.event(eid=GAMES[1]), cand, out, raise_errors=True, run=use)
            if use is run:
                kept = moved
            assert any(x["offer_id"] == o.offer_id for x in out["moved_examples"])
        assert moved == kept


def test_archived_during_the_run_and_missing_index_use_the_old_selection():
    with store.opened() as con:
        fill(con, 13)
        run, rows = every(con)
        archive.run_pass(con, now=NOW + timedelta(days=9))
        assert con.execute("SELECT COUNT(*) FROM records WHERE kind='offer'").fetchone()[0] == 0
        assert {e: worker._settle_candidates(con, e, run=run) for e in GAMES} == rows
        con.execute("DROP INDEX records_current")
        assert settle_run.Run(con, GAMES, worker._settle_source).stats["off"] == "no index records_current"
        assert {e: worker._settle_candidates(con, e) for e in GAMES} == rows
        assert settle_run.latest_settlements(con, settlement.settle_offer(
            h.offer(), {"pts": h.stat()}, h.event(status="final"), STAMP)) is None


def test_old_games_are_found_by_seeks_not_a_walk_of_the_archive():
    with store.opened() as con:
        fill(con, 14)
        archive.run_pass(con, now=NOW + timedelta(days=9))
        steps = [0]

        def count():
            steps[0] += 1
            return 0

        def cost(ids):
            steps[0] = 0
            con.set_progress_handler(count, 10)
            got = worker._events_with_offers(con, "nba", ids)
            con.set_progress_handler(None, 0)
            return got, steps[0]
        ids = {*OLD, "nba:espn:x"}
        cost(ids)
        got, before = cost(ids)
        assert got == {OLD[0], OLD[1]}
        con.executemany("INSERT INTO arch_segs (kind,source,source_key,league,event_id,file,min_rev,max_rev) "
                        "SELECT kind,source,source_key||?,league,event_id,file,1,1 FROM arch_segs WHERE id<=300",
                        ((f"-{i}",) for i in range(10)))
        again, after = cost(ids)
        assert again == got and after <= before + 5       # 3,000 more archived segments: under 50 more VM steps


def test_settled_games_match_the_full_listing():
    with store.opened() as con:
        fill(con, 15)
        ids = {*OLD, *GAMES, "NBA:espn:1", "nfl:espn:1"}
        assert worker._settled_among(con, "nba", ids) == worker._settled_events(con, "nba") & ids == {OLD[0]}


# -------------------------------------------------------------------------------------------------------- archive
def test_archive_pass_writes_identical_files_index_and_remaining_rows(tmp_path, monkeypatch):
    with store.opened() as con:
        fill(con, 21)
        con.execute("PRAGMA wal_checkpoint(TRUNCATE)")
    seen = {}
    for flag in ("0", "1"):
        base = tmp_path / f"a{flag}"
        base.mkdir()
        shutil.copy(config.DATA_DIR / "canonical.db", base / "canonical.db")
        shutil.copytree(config.DATA_DIR / "archive", base / "archive")
        monkeypatch.setenv(ARCHIVE, flag)
        with monkeypatch.context() as mp:
            mp.setattr(config, "DATA_DIR", base)
            mp.setattr(archive, "PART_ROWS", 60)
            with store.opened(base / "canonical.db") as con:
                out = archive.run_pass(con, now=NOW + timedelta(days=9))
                assert out["rows"] > 200 and len(out["parts"]) > 3 and not out["error"]
                assert archive.verify(con)["bad"] == []
                con.execute("UPDATE archive_files SET verified_at=NULL")
                files = {p.name: hashlib.sha256(p.read_bytes()).hexdigest()
                         for p in (base / "archive" / "records").glob("*.xz")}
                seen[flag] = (files, dump(con), out["parts"])
                assert con.execute("PRAGMA integrity_check").fetchone()[0] == "ok"
    assert seen["0"] == seen["1"]


def test_the_direct_offer_hash_is_the_records_own_hash():
    from sports.contracts import from_dict
    rnd, n = random.Random(3), 0
    for i in range(300):
        o = h.offer(oid=f"é{i}", platform=rnd.choice(BOOKS), line=rnd.choice((0.5, 7, 21.5, 1e-7)),
                    event_id=rnd.choice((None, "nba:espn:1")), player_id=rnd.choice((None, PLAYERS[0])))
        o = replace(o, sides=tuple(replace(s, price=rnd.choice((None, 1.9, -110, 2)), bid_size=rnd.choice((None, 5.0)))
                                   for s in o.sides), extras=(("note", i),) if i % 3 else ())
        p = json.loads(store.zlib.decompress(store._pack(o.to_dict())))
        assert archive._offer_hash(p) == from_dict(p).content_hash() == o.content_hash()
        n += 1
    assert n == 300
    assert archive._offer_hash({**p, "new": 1}) is None and archive._offer_hash({"kind": "stat"}) is None


def spoil(con, rid, change):
    p = store._unpack(con.execute("SELECT payload FROM records WHERE rid=?", (rid,)).fetchone()[0])
    change(p)
    con.execute("UPDATE records SET payload=? WHERE rid=?", (store._pack(p), rid))


@pytest.mark.parametrize("flag", ["0", "1"])
def test_every_damaged_payload_is_still_refused_and_named(monkeypatch, flag):
    monkeypatch.setenv(ARCHIVE, flag)
    with store.opened() as con:
        for i in range(8):
            store.put(con, h.offer(oid=f"x{i}", observed_at="2026-12-01T00:00:00Z"))
        ids = [r[0] for r in con.execute("SELECT rid FROM records WHERE kind='offer' ORDER BY rid")]
        spoil(con, ids[0], lambda p: p.update(line=99.5))
        spoil(con, ids[1], lambda p: p.pop("line"))
        spoil(con, ids[2], lambda p: p["sides"][0].update(price=7.0))
        spoil(con, ids[3], lambda p: p.update(kind="nothing"))
        spoil(con, ids[4], lambda p: p.update(a_newer_field=1))       # the record ignores it: accepted, as before
        spoil(con, ids[5], lambda p: p.update(extras=[["a", "b"]]))   # outside the hash: accepted, as before
        con.commit()
        con.isolation_level = None
        with pytest.raises(archive.PayloadRejected) as e:
            archive._archive_part(con, "nba", "2026-12-01", ids, STAMP)
        assert set(e.value.rids) == set(ids[:4])
        assert con.execute("SELECT COUNT(*) FROM records WHERE kind='offer'").fetchone()[0] == 8
        assert archive._archive_part(con, "nba", "2026-12-01", ids[4:], STAMP)["rows"] == 4


@pytest.mark.parametrize("flag", ["0", "1"])
@pytest.mark.parametrize("step", ["written", "renamed"])
def test_a_file_damaged_before_or_after_the_rename_removes_nothing(monkeypatch, flag, step):
    monkeypatch.setenv(ARCHIVE, flag)
    import lzma

    def damage(name, **kw):
        if name == step:
            path = kw.get("tmp") or kw["final"]
            lines = lzma.decompress(path.read_bytes()).split(b"\n")
            path.write_bytes(lzma.compress(b"\n".join(lines[1:])))
    with store.opened() as con:
        for i in range(5):
            store.put(con, h.offer(oid=f"x{i}", observed_at="2026-12-01T00:00:00Z"))
        ids = [r[0] for r in con.execute("SELECT rid FROM records WHERE kind='offer'")]
        before = dump(con)
        con.isolation_level = None
        monkeypatch.setattr(archive, "_STEP_HOOK", damage)
        with pytest.raises(RuntimeError, match="failed verification" if step == "written" else "nothing removed"):
            archive._archive_part(con, "nba", "2026-12-01", ids, STAMP)
        assert dump(con) == before
