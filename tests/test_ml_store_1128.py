"""storage-1128: the moneyline archive pass must not stall when the keep-set scan alone outlasts the time budget.

Production 2026-11-28 23:40Z: last_pass = {days: [], pending_days: 2, error: null, kept_old_rows: 327,085, took_s: 889}.
The 600 s budget clock started before the keep-set scan, so from Nov 28 every pass stopped before its first day (backlog Nov 24-25; ml_quotes
300,743 rows on Nov 23, 685,809 on Nov 29, mostly the 3-day raw window refilling after the Nov 23 resume) towards the 1,500 MB cap. These tests drive the pass with a fake clock that
makes the scan (and each day) "slow", and check: at least one day is archived per pass, the budget still bounds a pass, the
archive stays verified and complete (archived + live == before, every column, original rowids), the evaluation answers are
identical, crashes leave every row live and the next pass finishes, repeated passes are a no-op, and the stall alert."""
import collections
import sqlite3
import types

import pytest

import ml_eval
import ml_store
import moneyline
from tests.test_ml_store import NOW, all_rows, built, store  # noqa: F401  (fixture re-export)


class FakeClock:
    """time.time() for ml_store only: advances by `keep_s` during the keep-set scan and `day_s` per archived day."""

    def __init__(self, monkeypatch, keep_s=0.0, day_s=0.0):
        self.t = 1_000_000.0
        fake = types.SimpleNamespace(time=lambda: self.t, sleep=lambda s: None)
        monkeypatch.setattr(ml_store, "time", fake)
        real_keep, real_day = ml_store._keep_rowids, ml_store._archive_day

        def keep(*a, **k):
            out = real_keep(*a, **k)
            self.t += keep_s
            return out

        def day(*a, **k):
            out = real_day(*a, **k)
            self.t += day_s
            return out

        monkeypatch.setattr(ml_store, "_keep_rowids", keep)
        monkeypatch.setattr(ml_store, "_archive_day", day)


def _round_trip(db, before):
    names = ["rowid"] + [r[1] for r in sqlite3.connect(db).execute("PRAGMA table_info(ml_quotes)")]
    back = [tuple(r["_rowid"] if c == "rowid" else r[c] for c in names) for r in ml_store.iter_archived()]
    assert len(back) == len({b[0] for b in back})                    # no row archived twice
    assert sorted(back + all_rows(db)) == before                     # every row, every column, exactly once


def _eval(db):
    ex = collections.Counter()
    fwd, _ = ml_eval.forward_rows(str(db), ex)
    return fwd, ex, ml_eval.asks_at_cutoff(str(db))


def test_a_keep_scan_longer_than_the_budget_still_archives_days(store, monkeypatch):
    db, n = built(store)
    before, ev0 = all_rows(db), _eval(db)
    FakeClock(monkeypatch, keep_s=889.0)                             # the production scan time, budget 600 s
    out = ml_store.archive_pass(now=NOW, max_days=4, time_budget_s=600)
    assert out["error"] is None and out["pending_days"] > 4, out
    assert len(out["days"]) == 4 and out["rows"] > 0                 # was: days [] (the stall)
    assert out["keep_s"] >= 889.0 and not out.get("budget_stop")
    assert ml_store.verify_archive() == {}
    _round_trip(db, before)
    assert _eval(db) == ev0                                          # forward cohort, exclusions, asks unchanged


def test_the_budget_still_bounds_a_pass_but_never_below_one_day(store, monkeypatch):
    db, n = built(store)
    before, ev0 = all_rows(db), _eval(db)
    FakeClock(monkeypatch, keep_s=889.0, day_s=700.0)                # every day alone is over the budget
    first = ml_store.archive_pass(now=NOW, max_days=4, time_budget_s=600)
    assert first["error"] is None and len(first["days"]) == 1 and first["budget_stop"] is True
    seen, passes = set(first["days"]), 1
    while True:                                                      # later passes finish the rest, one day each
        nxt = ml_store.archive_pass(now=NOW, max_days=4, time_budget_s=600)
        assert nxt["error"] is None
        passes += 1
        if not nxt["days"]:
            assert nxt["pending_days"] == 0 and nxt["rows"] == 0     # done: a no-op (idempotent)
            break
        assert len(nxt["days"]) == 1 and not set(nxt["days"]) & seen
        seen |= set(nxt["days"])
        assert passes < 200
    assert ml_store.verify_archive() == {}
    _round_trip(db, before)
    assert _eval(db) == ev0
    con = sqlite3.connect(db)
    man = con.execute("SELECT day, part FROM ml_archive").fetchall()
    con.close()
    assert len(man) == len(set(man)) == len(seen)                    # one manifest row per archived day


@pytest.mark.parametrize("crash_at", ["written", "renamed", "manifest", "deleted"])
def test_a_crash_in_the_first_day_after_a_slow_scan_keeps_every_row(store, monkeypatch, crash_at):
    db, n = built(store)
    before, ev0 = all_rows(db), _eval(db)
    FakeClock(monkeypatch, keep_s=889.0)

    def boom(name, **kw):
        if name == crash_at:
            raise RuntimeError(f"crash at {name}")

    monkeypatch.setattr(ml_store, "_step", boom)
    out = ml_store.archive_pass(now=NOW, max_days=4, time_budget_s=600)
    assert out["error"] and "crash at" in out["error"] and out["days"] == []
    assert all_rows(db) == before                                    # nothing left the store
    assert list(ml_store.iter_archived()) == []                      # nothing listed in the manifest
    monkeypatch.setattr(ml_store, "_step", lambda name, **kw: None)
    while ml_store.archive_pass(now=NOW, max_days=4, time_budget_s=600)["days"]:
        pass
    assert ml_store.verify_archive() == {}
    _round_trip(db, before)
    assert _eval(db) == ev0


def test_below_the_disk_floor_nothing_is_written_or_removed(store, monkeypatch):
    db, n = built(store)
    before = all_rows(db)
    FakeClock(monkeypatch, keep_s=889.0)
    monkeypatch.setattr(ml_store, "DISK_FLOOR_MB", 10 ** 9)
    out = ml_store.archive_pass(now=NOW, max_days=4, time_budget_s=600)
    assert out["error"] and "floor" in out["error"] and out["days"] == []
    assert all_rows(db) == before
    assert not [p for p in ml_store.archive_dir().glob("*.gz")] if ml_store.archive_dir().exists() else True


def test_archive_stalled_alert():
    stalled = {"last_pass": {"pending_days": 2, "days": [], "error": None, "keep_s": 889.0, "took_s": 889.0}}
    f = ml_store.compute_alerts(stalled, {})["archive_stalled"]
    assert f["on"] and f["pending_days"] == 2 and f["keep_s"] == 889.0
    for lp in ({"pending_days": 2, "days": ["2026-11-24"], "error": None},       # progress
               {"pending_days": 0, "days": [], "error": None},                    # nothing to do
               {"pending_days": 2, "days": [], "error": "RuntimeError: disk"}):   # reported as archive_error instead
        assert not ml_store.compute_alerts({"last_pass": lp}, {})["archive_stalled"]["on"]
    assert not ml_store.compute_alerts({}, {})["archive_stalled"]["on"]          # no pass yet
