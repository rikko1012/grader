"""rc-1 (results-fast-1210): the cached public Results build writes the SAME bytes as the full build.

results_public.json and nba/mvlean_record_preview.json are compared byte for byte (built_at frozen) between the full
stream (SPORTS_RESULTS_CACHE=0, origin/main's code path) and the cached build: cold, warm, and after every kind of change
the cache must notice - a late settlement / provider correction on an old game, a newly settled game that sorts into
the MIDDLE of the chunk list, one at the end, new as-shown / shown / fallback rows and an as-shown correction for an
already cached forecast, a flag flipped between builds, a fill stopped by its budget, a corrupt cache file, a swallowed
shown.db read error, and a chunk whose rows name another game. The season holds the record's first-shown-grade inputs
(as-shown snapshots with letters and Lean, shown calibrated chances, calibration-fallback marks), pushes (whole lines
settled on the number), voids (did not play), unresolved sides, revision-2 corrections and many settled days.
"""
import json
import os
import random

import pytest

from sports import config, results_cache as rc, results_public as rp, snapshots, store
from sports.contracts import Event
from sports.model import shown
from sports.tests import season_world as sw

NOW = "2026-11-05T12:00:00Z"
FILES = ("results_public.json", "mvlean_record_preview.json")


@pytest.fixture(autouse=True)
def _frozen(monkeypatch):
    monkeypatch.setattr(rp, "now_utc", lambda: "2026-11-05T12:00:01Z")
    for k in ("SPORTS_RESULTS_CACHE", "SPORTS_RESULTS_CACHE_BUDGET_S", "SPORTS_LATEST_LINE", "SPORTS_PP_ONESIDED",
              "SPORTS_PP_ONESIDED_FROM", "NBA_STATS8", "SPORTS_UI_MODELS", "NBA_MVLEAN1", "NBA_MVLEAN1_FROM"):
        monkeypatch.delenv(k, raising=False)


def _files():
    out = {}
    for p in (rp.path(), rp.mv_preview_path()):
        out[p.name] = p.read_bytes() if p.exists() else None
    return out


def _build(monkeypatch, cache):
    monkeypatch.setenv("SPORTS_RESULTS_CACHE", "1" if cache else "0")
    for p in (rp.path(), rp.mv_preview_path()):
        if p.exists():
            p.unlink()
    with store.opened(read_only=True) as con:
        res = rp.build(con, now=NOW)
    return res, _files()


def _same(monkeypatch, reads=None):
    """old (full stream) == cached build, both files byte for byte; -> (cached result, files, chunks re-read)."""
    _, old = _build(monkeypatch, cache=False)
    calls = []
    real = rp._rows_from
    monkeypatch.setattr(rp, "_rows_from", lambda *a: (calls.append(a[1]), real(*a))[1])
    res, new = _build(monkeypatch, cache=True)
    monkeypatch.setattr(rp, "_rows_from", real)
    assert old["results_public.json"] is not None and old["mvlean_record_preview.json"] is not None
    assert new == old
    if reads is not None:
        assert len(calls) == reads, (len(calls), res)
    return res, new, len(calls)


def _push_props(con, lg, eid, day, n=3):
    """Whole-number pick'em lines settled ON the number (pushes), with Grader + market forecasts."""
    rng = random.Random(5)
    recs, st = [], []
    for i in range(n):
        o = sw._offer(lg, eid, f"{lg}:player:espn:{7000 + i}", sw.STATS[lg][0], "prizepicks", f"pp:{eid}:push{i}",
                      12.0, 0, sw._ts(day, 23, 30))
        orid = store.put(con, o, commit=False)["record_id"]
        for m in ("sm-1", "mc-1"):
            recs.append(sw._fc(o, orid, m, rng, 0))
        st += sw._settle(o, 12.0, "decided", sw._ts(day + 1, 6))
    con.commit()
    store.put_many(con, recs)
    store.put_many(con, st)


def _event(con, lg, eid, day, players=3, seed=21):
    """One more settled game (forecasts on pick'em / book / Kalshi lines, settlements) - for a game settled LATER."""
    rng = random.Random(seed)
    start = sw._ts(day, 23, 30)
    store.put(con, Event(event_id=eid, league=lg, season=2027, season_type="regular", home_team_id=f"{lg}:team:espn:1",
                         away_team_id=f"{lg}:team:espn:2", start_utc=start, start_source="espn", status="final",
                         observed_at=sw._ts(day, 10), known_at=sw._ts(day, 10)))
    recs, setts = [], []
    for p in range(players):
        pid = f"{lg}:player:espn:{1000 + p}"
        for st in sw.STATS[lg][:2]:
            base = round(rng.uniform(3, 30)) + 0.5
            for platform, oid, line, models in (("prizepicks", f"pp:{eid}:{pid}:{st}", base, ("sm-1", "mi-1", "mc-1")),
                                                ("fanduel", f"fd:{eid}:{pid}:{st}:a", base - 2, ("sm-1", "mc-1"))):
                cur = None
                for rev in range(2):
                    o = sw._offer(lg, eid, pid, st, platform, oid, line, rev, start)
                    orid = store.put(con, o, commit=False)["record_id"]
                    cur = o
                    recs += [sw._fc(o, orid, m, rng, rev) for m in models]
                setts.append((cur, float(round(base + rng.gauss(0, 5)))))
    con.commit()
    store.put_many(con, recs)
    st_recs = []
    for o, v in setts:
        st_recs += sw._settle(o, v, "decided", sw._ts(day + 1, 6))
    store.put_many(con, st_recs)


def _fids(con, lg, n, offset=0):
    return [r[0] for r in con.execute("SELECT record_id FROM records WHERE kind='forecast' AND league=? ORDER BY rid "
                                      "LIMIT ? OFFSET ?", (lg, n, offset))]


def _shown_rows(con, lg, fids, at="2026-10-22T12:00:00Z"):
    """The record's first-shown-grade inputs: as-shown snapshots (letters, Lean, no side), shown calibrated chances and
    calibration-fallback marks for these forecasts."""
    ents, cal = [], []
    for i, fid in enumerate(fids):
        fc = store.get(con, fid)
        grade = ("A", "B", "C", "Lean", None)[i % 5]
        side = None if grade is None else ("over" if i % 2 else "under")
        ents.append({"forecast_id": fid, "record_id": fc.offer_snapshot_ids[0], "platform": "prizepicks", "league": lg,
                     "stat": fc.stat, "line": fc.line, "side": side, "grade": grade,
                     "chance": None if side is None else 0.5 + (i % 7) / 50, "basis": "incl_push", "p_win": 0.55,
                     "p_loss": 0.45, "p_push": 0.0, "p_over": fc.p_over, "p_under": fc.p_under,
                     "offered": [True, True], "reason": None if side else "hold:cap", "versions": {"as": "sh-2"},
                     "detail": {"gr0": grade, "mw": "why" if grade == "Lean" else None}, "shown_at": at})
        cal.append((fid, fc.stat, fc.line, {"po": 0.61, "pu": 0.39 - (fc.p_push or 0), "pp": fc.p_push or 0.0,
                                            "raw": [fc.p_over, fc.p_under, fc.p_push], "v": "cal-mi-1:t", "mode": "S",
                                            **({"calfb": "identity"} if i % 3 == 0 else {})}))
    shown.record_as_shown(ents[::2], at)
    shown.record(lg, cal[1::2], at)


@pytest.fixture
def season():
    with store.opened() as con:
        info = sw.build(con, events=10, players=4, stats=2, revisions=3, extra_settled=3)
        for lg in ("nba", "nfl"):
            _push_props(con, lg, f"{lg}:espn:903", 24)
            _shown_rows(con, lg, _fids(con, lg, 60))
    assert info["forecasts"] > 2000 and info["events"] == 20
    return info


# ------------------------------------------------------------------------------------------------------- tests
def test_cold_and_warm_builds_are_byte_identical_and_warm_reads_nothing(season, monkeypatch):
    res, files, n_read = _same(monkeypatch)
    assert n_read == 6 and res["ok"] and not res.get("partial")      # 10 games / league in chunks of 4: 3 + 3
    _same(monkeypatch, reads=0)                                       # warm: every chunk from the cache
    doc = json.loads(files["results_public.json"])
    nba = doc["leagues"]["nba"]
    # the fixture exercises what the record decides on
    assert nba["void"] > 0 and nba["leans"]["pushes"] > 0 and nba["leans"]["n"] > 0 and nba["head_to_head"]["rows"]
    assert len(nba["models"]) >= 4 and nba["recent"] and sum(1 for d in nba["calendar"]["days"] if d["decided"]) >= 1
    st = rc.stats()
    assert st["exists"] and st["chunks"]["nba"][0] == 3 and st["forecast_ids"] > 0


def test_rebuild_after_new_settlements_corrections_and_shown_rows(season, monkeypatch):
    _same(monkeypatch)
    with store.opened() as con:
        # a provider correction (revision 2) arriving late for an old game
        o = store.get(con, con.execute("SELECT record_id FROM records WHERE kind='offer' AND platform='prizepicks' AND "
                                       "event_id='nba:espn:901' ORDER BY rid DESC LIMIT 1").fetchone()[0])
        store.put_many(con, sw._settle(o, 40.0, "decided", "2026-11-01T09:00:00Z", rev=2))
        # a game settled late whose id sorts into the MIDDLE of the chunk list, and one at the end
        _event(con, "nba", "nba:espn:9005", 22)
        _event(con, "nba", "nba:espn:999", 29, seed=4)
        # new shown rows and an as-shown correction for forecasts already in the cache (NFL: no settlement change)
        fids = _fids(con, "nfl", 40, offset=200)
        _shown_rows(con, "nfl", fids, at="2026-10-30T12:00:00Z")
        first = _fids(con, "nfl", 1)[0]
        rid = store.get(con, first).offer_snapshot_ids[0]
        shown.append_correction(first, rid, {"side": "over", "grade": "B", "chance": 0.58}, "dedupe: test", "T2")
    _, _, n_read = _same(monkeypatch)
    assert 0 < n_read < 7                               # changed / moved chunks only (NBA 12 games -> 3 chunks)
    _same(monkeypatch, reads=0)


def test_flags_flipped_between_builds(season, monkeypatch):
    _same(monkeypatch)
    monkeypatch.setenv("SPORTS_LATEST_LINE", "1")
    monkeypatch.setenv("SPORTS_PP_ONESIDED", "1")
    monkeypatch.setenv("SPORTS_PP_ONESIDED_FROM", "2026-10-21T00:00:00Z")
    _same(monkeypatch, reads=6)                         # the chunks' context changed: every chunk re-read
    _same(monkeypatch, reads=0)
    monkeypatch.setenv("SPORTS_UI_MODELS", "mi-1,sm-1")   # used after the cache (one pick per prop): nothing re-read
    _same(monkeypatch, reads=0)


@pytest.mark.parametrize("flags", [
    {"NBA_MVLEAN1": "1", "NBA_MVLEAN1_FROM": "2026-10-01T00:00:00Z"},
    {"NBA_STATS8": "1"},
    {"SPORTS_PP_ONESIDED": "1", "SPORTS_PP_ONESIDED_FROM": "2026-10-21T00:00:00Z"},
    {"SPORTS_LATEST_LINE": "1"},
    {"SPORTS_LATEST_LINE": "0"},
])
def test_every_record_flag_flipped_on_a_warm_cache_stays_identical(season, monkeypatch, flags):
    _same(monkeypatch)
    for k, v in flags.items():
        monkeypatch.setenv(k, v)
    _same(monkeypatch)
    if "SPORTS_PP_ONESIDED_FROM" in flags:              # the FROM date alone moved
        monkeypatch.setenv("SPORTS_PP_ONESIDED_FROM", "2026-10-25T00:00:00Z")
        _same(monkeypatch, reads=6)
    for k in flags:
        monkeypatch.delenv(k)
    _same(monkeypatch)


def test_a_fill_stopped_by_its_budget_keeps_the_last_file_and_resumes(season, monkeypatch):
    _, old = _build(monkeypatch, cache=False)
    monkeypatch.setenv("SPORTS_RESULTS_CACHE_BUDGET_S", "0")      # one chunk per run
    rp.path().write_bytes(b"last good file")
    runs = 0
    while True:
        monkeypatch.setenv("SPORTS_RESULTS_CACHE", "1")
        with store.opened(read_only=True) as con:
            res = rp.build(con, now=NOW)
        runs += 1
        if not res.get("partial"):
            break
        assert res["ok"] and rp.path().read_bytes() == b"last good file"     # a partial run never writes the file
        assert runs < 10
    assert runs == 6 and _files() == old


def test_a_corrupt_cache_file_is_rebuilt(season, monkeypatch):
    _same(monkeypatch)
    for s in ("-wal", "-shm"):
        try:
            os.unlink(str(rc.path()) + s)
        except OSError:
            pass
    rc.path().write_bytes(b"not a database" * 100)
    _same(monkeypatch, reads=6)
    _same(monkeypatch, reads=0)


def test_a_swallowed_shown_read_error_is_used_once_never_cached(season, monkeypatch):
    real = shown.get_many
    monkeypatch.setattr(shown, "get_many", lambda fids: {})      # get_many answers {} on a read error
    _same(monkeypatch)                                           # this run = the full build under the same error
    monkeypatch.setattr(shown, "get_many", real)
    _, _, n_read = _same(monkeypatch)                            # chunks holding shown rows were not kept
    assert n_read >= 1
    _same(monkeypatch, reads=0)


def test_a_failed_offer_read_is_never_cached(season, monkeypatch):
    monkeypatch.setenv("SPORTS_PP_ONESIDED", "1")               # one_sided_forecast reads offers (a failure: False)
    _same(monkeypatch)
    real = store.get
    with store.opened(read_only=True) as con:
        ud = {r[0] for r in con.execute("SELECT record_id FROM records WHERE kind='offer' AND platform='underdog'")}

    for s in ("", "-wal", "-shm"):
        try:
            os.unlink(str(rc.path()) + s)
        except OSError:
            pass
    seen = []
    real_read = rc._read_chunk

    def spy(con, cc, tabs, lg, part, *a):
        n0 = len(failed_ids)
        eid = real_read(con, cc, tabs, lg, part, *a)
        seen.append((eid, len(failed_ids) > n0))
        return eid
    failed_ids = []

    def flaky(con, rid):
        if rid in ud:
            failed_ids.append(rid)
            raise OSError("archive file unreadable")
        return real(con, rid)
    monkeypatch.setattr(rc, "_code", lambda: "fixed")     # the code hash would see the test's flaky store.get
    monkeypatch.setattr(rc, "_read_chunk", spy)
    monkeypatch.setattr(store, "get", flaky)
    res, _ = _build(monkeypatch, cache=True)
    monkeypatch.setattr(store, "get", real)
    monkeypatch.setattr(rc, "_read_chunk", real_read)
    assert res["ok"] and len(seen) == 6 and any(f for _e, f in seen)
    assert all((eid < 0) == failed for eid, failed in seen)     # a chunk with a failed read: this run only
    kept = sum(1 for eid, _f in seen if eid > 0)
    _same(monkeypatch, reads=6 - kept)


def test_rows_naming_another_game_fall_back_to_the_full_stream(season, monkeypatch):
    real = rp._rows_from

    def stray(con, lg, setts):
        rows = real(con, lg, setts)
        if rows and lg == "nfl":
            rows[0] = dict(rows[0], event_id="nfl:espn:elsewhere")
        return rows
    monkeypatch.setattr(rp, "_rows_from", stray)
    _, old = _build(monkeypatch, cache=False)
    res, new = _build(monkeypatch, cache=True)
    assert new == old
    assert rc.stats()["chunks"].get("nfl") is None              # the league read as a full stream, nothing cached


def test_cache_off_is_the_full_stream_and_writes_no_cache(season, monkeypatch):
    _build(monkeypatch, cache=False)
    assert not rc.path().exists()


def test_chunks_match_the_streamed_read(season):
    """The cache's chunks are exactly the chunks results_public.settlement_chunks reads."""
    with store.opened(read_only=True) as con:
        for lg in ("nba", "nfl"):
            parts = rp.event_batches(con, lg)
            assert parts and all(len(p) <= snapshots.RESULTS_EVENTS_PER_PASS for p in parts)
            got = [sorted({s.event_id for s in ss}) for ss in rp.settlement_chunks(con, lg)]
            assert got == [sorted(p) for p in parts]


def test_cache_lives_in_the_data_folder_not_the_spill_folder(season, monkeypatch):
    _same(monkeypatch)
    assert rc.path().parent == config.DATA_DIR and rc.path().exists()
    assert not any((config.DATA_DIR / "tmp").glob("results-public-*"))      # per-chunk spills are removed


def test_an_unreadable_kept_reduction_falls_back_to_the_stream_and_is_read_again(season, monkeypatch):
    import sqlite3
    _same(monkeypatch)
    c = sqlite3.connect(str(rc.path()))
    c.execute("UPDATE entry SET data = x'00' WHERE id = (SELECT MIN(id) FROM entry WHERE lg = 'nba')")
    c.commit()
    c.close()
    _same(monkeypatch, reads=3)                         # NBA from the full stream (3 chunk reads), NFL from the cache
    _same(monkeypatch, reads=1)                         # the dropped chunk is read again, once
    _same(monkeypatch, reads=0)
