"""storage-room-1222: store limits follow the real disk, stop at the free-space floor and go back to the fixed ones when off."""
import sqlite3
from collections import namedtuple
from contextlib import closing

import pytest

from forecast_feedback import opportunity as op
from sports import config, disk_room as dr
from sports.new_sports import history_capacity as hc, shadow

Usage = namedtuple("Usage", "total used free")
GB = 1_000_000_000


@pytest.fixture(autouse=True)
def limits(monkeypatch):
    for name in ("SPORTS_DISK_ROOM_1222", "SCOUT_TRIAL_JOURNAL_MB", "NS_RECEIPT_HEADROOM_1215", "SPORTS_CBB_HISTORY_ROOM"):
        monkeypatch.delenv(name, raising=False)
    monkeypatch.setattr(op, "CAP", 512 * dr.MIB)
    monkeypatch.setattr(dr, "_set", None)


def disk(monkeypatch, total, free):
    monkeypatch.setattr(dr.shutil, "disk_usage", lambda p: Usage(int(total * GB), int((total - free) * GB), int(free * GB)))


def test_the_live_disk_gives_every_store_its_share(monkeypatch, tmp_path):
    disk(monkeypatch, 158.4, 101.6)
    assert dr.room(tmp_path) == (pytest.approx(69.92 * GB, abs=9), pytest.approx(126.72 * GB, abs=9))
    monkeypatch.setattr(shadow, "_live_mb", lambda p, *a: 1700.0)
    caps = shadow._run_limits(tmp_path, {}, None)
    for store, share in (("forecasts", .12), ("settlements", .03), ("ledger", .02)):
        assert caps[store] == pytest.approx(share * 126_720, abs=1)
    assert dr.fit_trials(tmp_path, {}) == op.CAP == pytest.approx(.02 * 126.72 * GB, abs=9)
    disk(monkeypatch, 300, 250)                                         # a bigger disk raises them by itself
    assert shadow._run_limits(tmp_path, {}, None)["forecasts"] == pytest.approx(.12 * 240_000, abs=1)


def test_the_rewrite_room_of_the_largest_database_is_part_of_the_floor(monkeypatch, tmp_path):
    disk(monkeypatch, 158.4, 101.6)
    monkeypatch.setattr(config, "DATA_DIR", tmp_path)
    sizes = {tmp_path / "canonical.db": 17.5 * GB, tmp_path / "books.db": 9 * GB}
    monkeypatch.setattr(dr, "_size", lambda p: sizes.get(p, 0))
    assert dr.room(tmp_path / "new_sports") == (pytest.approx(61.6 * GB, abs=9), pytest.approx(118.4 * GB, abs=9))


def test_a_limit_does_not_move_ahead_of_a_growing_store(monkeypatch, tmp_path):
    disk(monkeypatch, 158.4, 101.6)
    seen = set()
    for live in (1_000.0, 9_000.0, 15_000.0, 40_000.0):
        monkeypatch.setattr(shadow, "_live_mb", lambda p, *a: live)     # noqa: B023
        seen.add(shadow._run_limits(tmp_path, {}, None)["forecasts"])
    assert len(seen) == 1                                               # one runaway store stops at its share


def test_a_limit_slides_down_to_what_is_stored_as_the_disk_fills(monkeypatch, tmp_path):
    monkeypatch.setattr(shadow, "_live_mb", lambda p, *a: 9000.0)
    got = []
    for free in (100, 40, 36, 33, 31.7):
        disk(monkeypatch, 158.4, free)
        got.append(shadow._run_limits(tmp_path, {}, None)["forecasts"])
    assert got == [pytest.approx(x, abs=1) for x in (15_206, 15_206, 13_320, 10_320, 9_020)]
    for free in (31, 5, 0):                                             # under the floor: the fixed limits, no growth
        disk(monkeypatch, 158.4, free)
        assert shadow._run_limits(tmp_path, {}, None) == shadow.STORE_CAPS_MB and dr.room(tmp_path) == (0, 0)


def test_stores_that_all_fill_their_limits_never_use_the_floor(monkeypatch, tmp_path):
    free, held = 45 * GB, dict.fromkeys(range(12), 0)                   # 13 GB above the floor, twelve stores wanting 15 GB each
    for _ in range(5):
        for k in held:
            disk(monkeypatch, 158.4, free / GB)
            size = max(held[k], dr.limit(held[k], "forecasts", dr.room(tmp_path)))
            free, held[k] = free - (size - held[k]), size
    assert free >= 158.4 * GB * .2 - 1000


def test_the_switch_a_bad_reading_and_a_size_set_by_hand(monkeypatch, tmp_path):
    disk(monkeypatch, 158.4, 101.6)
    off = {"SPORTS_DISK_ROOM_1222": "0"}
    assert dr.room(tmp_path, off) == (0, 0) and dr.fit_trials(tmp_path, off) == 512 * dr.MIB
    assert shadow._run_limits(tmp_path, off, None) == shadow.HOT_CAPS_MB
    assert dr.fit_trials(tmp_path, {"SCOUT_TRIAL_JOURNAL_MB": "300"}) == 512 * dr.MIB
    assert shadow._run_limits(tmp_path, {}, {"forecasts": 5})["forecasts"] == 5

    def fail(p):
        raise OSError("no reading")
    monkeypatch.setattr(dr.shutil, "disk_usage", fail)
    assert dr.room(tmp_path) == (0, 0) and shadow._run_limits(tmp_path, {}, None) == shadow.STORE_CAPS_MB


def test_the_trial_limit_comes_down_again_with_the_disk(monkeypatch, tmp_path):
    disk(monkeypatch, 158.4, 101.6)
    high = dr.fit_trials(tmp_path, {})
    disk(monkeypatch, 158.4, 33)
    low = dr.fit_trials(tmp_path, {})
    disk(monkeypatch, 158.4, 10)
    assert high > low > 512 * dr.MIB == dr.fit_trials(tmp_path, {})
    disk(monkeypatch, 4000, 3900)
    assert dr.fit_trials(tmp_path, {}) == dr.TRIALS_MOST


def test_a_trial_journal_takes_pairs_past_the_old_stop(monkeypatch, tmp_path):
    disk(monkeypatch, 158.4, 101.6)
    (tmp_path / "published").mkdir()
    (tmp_path / "published" / op.FILE).write_bytes(b"x" * 1_000_000)
    assert dr.fit_trials(tmp_path, {}) == pytest.approx(.02 * 126.72 * GB, abs=9)
    with closing(sqlite3.connect(":memory:")) as con:
        pages = op.CAP // con.execute("PRAGMA page_size").fetchone()[0]
        assert con.execute(f"PRAGMA max_page_count={pages}").fetchone()[0] == pages


def test_college_history_goes_past_one_gib_only_with_room(monkeypatch, tmp_path):
    path = tmp_path / "cbb" / "history.db"
    path.parent.mkdir()
    path.write_bytes(b"")
    disk(monkeypatch, 158.4, 101.6)
    assert hc.limit(path, "cbb") == int(.015 * 126.72 * GB) // dr.MIB == 1812
    disk(monkeypatch, 158.4, 32.4)                                      # 0.7 GB above the floor
    assert hc.limit(path, "cbb") == 1024
    monkeypatch.setenv("SPORTS_DISK_ROOM_1222", "0")
    disk(monkeypatch, 158.4, 101.6)
    assert hc.limit(path, "cbb") == 1024
