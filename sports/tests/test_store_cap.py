"""2026-11-05: the 4,000 MB cap from the old 5 GB disk paused every NBA/NFL feed for ~14 h on a 105 GB disk, silently.
store-cap-1210: the automatic cap = disk - 2 x the largest file (room for a SQLite rewrite) - the free-disk floor."""
import types

import pytest

from sports import worker

GB105 = types.SimpleNamespace(total=105_583e6, used=44_140e6, free=61_443e6)     # the live disk, 2026-12-10


@pytest.fixture(autouse=True)
def _no_explicit(monkeypatch):
    monkeypatch.delenv("SPORTS_STORE_CAP_MB", raising=False)
    monkeypatch.setattr(worker, "DISK_FREE_FLOOR_MB", 5000.0)
    worker._LARGEST.clear()
    yield
    worker._LARGEST.clear()


def _disk(monkeypatch, ns):
    import shutil
    monkeypatch.setattr(shutil, "disk_usage", lambda p: ns)


def test_cap_leaves_room_to_rewrite_the_largest_file(tmp_path, monkeypatch):
    _disk(monkeypatch, GB105)
    cap, free = worker.store_cap_mb(env_cap=4000, base=tmp_path, largest_mb=16_888)        # canonical.db, Dec 10
    assert cap == pytest.approx(105_583 - 2 * 16_888 - 5000) == pytest.approx(66_807)
    assert free == pytest.approx(61_443)
    assert cap > 0.5 * 105_583                                                             # more room than half the disk
    # every MB the largest file grows takes 2 MB off the cap: the rewrite room never disappears
    assert worker.store_cap_mb(4000, tmp_path, 20_000)[0] == pytest.approx(105_583 - 40_000 - 5000)


def test_store_full_leaves_rewrite_room_plus_floor(monkeypatch, tmp_path):
    """At the cap, free disk = total - store >= 2 x largest + floor (the VACUUM of the largest file still fits)."""
    _disk(monkeypatch, GB105)
    for largest in (1_000, 11_705, 16_888, 30_000):
        cap = worker.store_cap_mb(1500, tmp_path, largest)[0]
        assert 105_583 - cap >= 2 * largest + 5000 - 1e-6


def test_largest_file_is_measured_from_the_data_dir(tmp_path, monkeypatch):
    (tmp_path / "model").mkdir()
    (tmp_path / "model" / "shadow.db").write_bytes(b"x" * 3_000_000)
    (tmp_path / "canonical.db").write_bytes(b"x" * 1_000_000)
    mb, name = worker.largest_file(tmp_path, fresh=True)
    assert mb == pytest.approx(3.0) and name == "model/shadow.db"
    disk = types.SimpleNamespace(total=1_000e6, used=0, free=900e6)
    _disk(monkeypatch, disk)
    d = worker.store_cap_detail(env_cap=10, base=tmp_path)
    assert d["cap_mb"] == 10 and d["rule"] == "SPORTS_STORE_MAX_MB"                         # small disk: env cap
    monkeypatch.setattr(worker, "DISK_FREE_FLOOR_MB", 100.0)
    d = worker.store_cap_detail(env_cap=10, base=tmp_path)
    assert d["cap_mb"] == pytest.approx(1_000 - 2 * 3.0 - 100) and d["rule"] == "disk_minus_rewrite_room"
    assert d["largest_file"] == "model/shadow.db"


def test_one_walk_measures_total_and_largest_and_the_cap_is_unchanged(tmp_path, monkeypatch):
    """PR #185 review: _check_budget walks the data dir ONCE (data_usage) and hands the largest file to store_cap_mb;
    the cap equals the one store_cap_mb derives from its own largest_file walk."""
    (tmp_path / "model").mkdir()
    (tmp_path / "model" / "shadow.db").write_bytes(b"x" * 3_000_000)
    (tmp_path / "canonical.db").write_bytes(b"x" * 1_000_000)
    (tmp_path / "books.db").write_bytes(b"x" * 500_000)
    monkeypatch.setattr(worker.config, "DATA_DIR", tmp_path)
    monkeypatch.setattr(worker, "STORE_MAX_MB", 1.0)
    monkeypatch.setattr(worker, "DISK_FREE_FLOOR_MB", 100.0)
    _disk(monkeypatch, types.SimpleNamespace(total=1_000e6, used=0, free=900e6))
    total, largest, name = worker.data_usage()
    assert total == pytest.approx(4.5) and largest == pytest.approx(3.0) and name == "model/shadow.db"
    assert worker.data_mb() == pytest.approx(total)
    assert worker.largest_file(fresh=True) == (largest, name)
    worker._LARGEST.clear()
    walked = worker.store_cap_mb()                                          # its own largest_file walk
    worker._LARGEST.clear()
    assert worker.store_cap_mb(None, None, largest) == walked               # same cap from the one-pass value
    assert walked[0] == pytest.approx(1_000 - 2 * 3.0 - 100)

    calls, real = [], worker.data_usage
    monkeypatch.setattr(worker, "data_usage", lambda base=None: calls.append(base) or real(base))
    monkeypatch.setattr(worker, "largest_file", lambda *a, **k: pytest.fail("a second walk"))
    worker._check_budget()                                                  # 4.5 MB under the cap: runs
    assert len(calls) == 1
    monkeypatch.setattr(worker, "DISK_FREE_FLOOR_MB", 997.0)                # auto cap = 1000 - 6 - 997 < 4.5 MB
    monkeypatch.setattr(worker.store, "size_mb", lambda: 1.0)
    _disk(monkeypatch, types.SimpleNamespace(total=1_000e6, used=0, free=2_000e6))
    expect = worker.store_cap_detail(None, tmp_path, largest)["cap_mb"]
    with pytest.raises(worker.BudgetExceeded, match=rf"sports data \d+ MB > cap {expect:.0f} MB"):
        worker._check_budget()
    assert len(calls) == 2


def test_small_disk_keeps_the_configured_cap(tmp_path, monkeypatch):
    _disk(monkeypatch, types.SimpleNamespace(total=5_000e6, used=1e6, free=4_000e6))
    assert worker.store_cap_mb(env_cap=4000, base=tmp_path, largest_mb=1_000)[0] == 4000


def test_legacy_env_only_raises_the_cap(tmp_path, monkeypatch):
    """SPORTS_STORE_MAX_MB still carries the old small value on the live service: it must never lower the cap."""
    _disk(monkeypatch, GB105)
    assert worker.store_cap_mb(4000, tmp_path, 16_888)[0] == pytest.approx(66_807)
    assert worker.store_cap_mb(1500, tmp_path, 16_888)[0] == pytest.approx(66_807)
    assert worker.store_cap_mb(90_000, tmp_path, 16_888)[0] == 90_000                     # upward still works


def test_explicit_cap_wins_both_ways(tmp_path, monkeypatch):
    _disk(monkeypatch, GB105)
    monkeypatch.setenv("SPORTS_STORE_CAP_MB", "45000")
    d = worker.store_cap_detail(90_000, tmp_path, 16_888)
    assert d["cap_mb"] == 45_000 and d["rule"] == "SPORTS_STORE_CAP_MB"                    # below auto AND legacy
    monkeypatch.setenv("SPORTS_STORE_CAP_MB", "95000")
    assert worker.store_cap_mb(4000, tmp_path, 16_888)[0] == 95_000                         # above auto
    monkeypatch.setenv("SPORTS_STORE_CAP_MB", "not-a-number")
    assert worker.store_cap_mb(4000, tmp_path, 16_888)[0] == pytest.approx(66_807)         # bad value: ignored
    monkeypatch.setenv("SPORTS_STORE_CAP_MB", "")
    assert worker.store_cap_mb(4000, tmp_path, 16_888)[0] == pytest.approx(66_807)


def test_unreadable_disk_falls_back_to_configured(tmp_path, monkeypatch):
    import shutil

    def boom(p):
        raise OSError("gone")
    monkeypatch.setattr(shutil, "disk_usage", boom)
    assert worker.store_cap_mb(4000, tmp_path) == (4000, None)
    monkeypatch.setenv("SPORTS_STORE_CAP_MB", "7000")
    assert worker.store_cap_mb(4000, tmp_path) == (7000, None)


def test_low_free_disk_still_pauses(monkeypatch):
    monkeypatch.setattr(worker, "data_usage", lambda base=None: (100.0, 10.0, "canonical.db"))
    monkeypatch.setattr(worker, "store_cap_mb", lambda *a: (50_000.0, 1_000.0))
    with pytest.raises(worker.BudgetExceeded, match="disk free"):
        worker._check_budget()


def test_free_disk_floor_pauses_even_under_a_huge_explicit_cap(tmp_path, monkeypatch):
    monkeypatch.setattr(worker.config, "DATA_DIR", tmp_path)
    monkeypatch.setenv("SPORTS_STORE_CAP_MB", "1000000")
    _disk(monkeypatch, types.SimpleNamespace(total=105_583e6, used=101_000e6, free=4_583e6))
    monkeypatch.setattr(worker, "data_usage", lambda base=None: (100_000.0, 16_888.0, "canonical/canonical.db"))
    with pytest.raises(worker.BudgetExceeded, match="disk free 4583 MB < floor 5000 MB"):
        worker._check_budget()


def test_pause_at_the_cap_is_unchanged(tmp_path, monkeypatch):
    """Over the derived cap: the same BudgetExceeded message as before; under it (with free disk): no pause."""
    monkeypatch.setattr(worker.config, "DATA_DIR", tmp_path)
    monkeypatch.setattr(worker, "STORE_MAX_MB", 4000.0)
    (tmp_path / "canonical.db").write_bytes(b"")
    monkeypatch.setattr(worker, "largest_file", lambda *a, **k: pytest.fail("_check_budget measures it in its own walk"))
    monkeypatch.setattr(worker.store, "size_mb", lambda: 16_888.0)
    _disk(monkeypatch, GB105)
    monkeypatch.setattr(worker, "data_usage", lambda base=None: (66_900.0, 16_888.0, "canonical/canonical.db"))
    with pytest.raises(worker.BudgetExceeded, match=r"sports data 66900 MB > cap 66807 MB: ingestion paused"):
        worker._check_budget()
    monkeypatch.setattr(worker, "data_usage", lambda base=None: (44_094.0, 16_888.0, "canonical/canonical.db"))
    worker._check_budget()                                                                  # the live store today: runs


def test_a_fully_paused_ingest_is_a_failed_job(monkeypatch):
    monkeypatch.setattr(worker.flags, "require", lambda f: None)
    monkeypatch.setattr(worker.Jobs, "run", lambda self, key, job, fn: {"state": "failed", "error": "sports data 9000 MB > cap 4000 MB: ingestion paused"})
    monkeypatch.setattr(worker.store, "size_mb", lambda: 1.0)
    a = types.SimpleNamespace(sources="pp", leagues=["nba", "nfl"], bucket_min=1)
    with pytest.raises(SystemExit) as e:
        worker.cmd_ingest(a, None)
    assert e.value.code == 3


def test_games_vacuum_never_starts_without_twice_the_file_free(tmp_path, monkeypatch):
    """games/backfill_job.compact VACUUMs games.db automatically; it had no free-disk check."""
    from sports.games import backfill_job, store as gstore
    monkeypatch.delenv("SPORTS_DB_DSN", raising=False)
    db = gstore.connect(tmp_path / "games.db")
    try:
        monkeypatch.setattr(backfill_job, "COMPACT_MIN_FREE_MB", 0)
        size_mb = (tmp_path / "games.db").stat().st_size / 1e6
        _disk(monkeypatch, types.SimpleNamespace(total=10e9, used=0, free=(2 * size_mb + 4_999) * 1e6))
        assert backfill_job.compact(db).startswith("skipped: disk free")
        _disk(monkeypatch, types.SimpleNamespace(total=10e9, used=0, free=(2 * size_mb + 5_001) * 1e6))
        assert backfill_job.compact(db).startswith("vacuumed")
    finally:
        db.close()

@pytest.mark.parametrize("switch", ["0", "1"])
def test_full_data_check_is_new_for_each_collection(tmp_path, monkeypatch, switch):
    monkeypatch.setenv("SPORTS_DISK_SCAN_0102", switch)
    folder = tmp_path / "model" / "data"
    folder.mkdir(parents=True)
    small = tmp_path / "canonical.db-wal"
    small.write_bytes(b"abc")
    big = folder / "z.db"
    big.write_bytes(b"xxxxx")
    (tmp_path / ".read").write_bytes(b"xx")
    assert worker._scan_sizes(tmp_path) == worker._path_sizes(tmp_path) == (10, 5, "model/data/z.db")
    assert worker.data_usage(tmp_path) == (10 / 1e6, 5 / 1e6, "model/data/z.db")
    small.write_bytes(b"x" * 12)
    assert worker.data_usage(tmp_path) == (19 / 1e6, 12 / 1e6, "canonical.db-wal")
    assert worker.largest_file(tmp_path) == (12 / 1e6, "canonical.db-wal")
    small.unlink()
    assert worker.data_usage(tmp_path) == (7 / 1e6, 5 / 1e6, "model/data/z.db")


def test_scan_error_retries_from_the_root_with_original_walk(tmp_path, monkeypatch):
    monkeypatch.setenv("SPORTS_DISK_SCAN_0102", "1")
    (tmp_path / "canonical.db").write_bytes(b"x" * 111)

    def failed(root):
        raise OSError("read error")

    monkeypatch.setattr(worker, "_scan_sizes", failed)
    assert worker.data_usage(tmp_path) == (111 / 1e6, 111 / 1e6, "canonical.db")
