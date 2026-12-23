"""storage-room-1222: store limits follow the real disk, stop at the free-space floor and go back to the fixed ones when off."""
import os
import sqlite3
from collections import namedtuple
from contextlib import closing

import pytest

from forecast_feedback import journal_room as jr, opportunity as op
from sports import disk_room as dr
from sports.new_sports import history_capacity as hc, shadow

Usage = namedtuple("Usage", "total used free")
GB = 1_000_000_000


@pytest.fixture(autouse=True)
def limits(monkeypatch):
    for name in ("SPORTS_DISK_ROOM_1222", "SCOUT_TRIAL_JOURNAL_MB", "NS_RECEIPT_HEADROOM_1215", "SPORTS_CBB_HISTORY_ROOM"):
        monkeypatch.delenv(name, raising=False)
    monkeypatch.setattr(op, "CAP", 512 * dr.MIB)


def disk(monkeypatch, total, free):
    monkeypatch.setattr(dr.shutil, "disk_usage", lambda p: Usage(int(total * GB), int((total - free) * GB), int(free * GB)))


def test_the_live_disk_gives_every_store_its_share(monkeypatch, tmp_path):
    disk(monkeypatch, 158.4, 101.6)
    assert dr.room(tmp_path) == (pytest.approx(69.92 * GB, abs=9), pytest.approx(126.72 * GB, abs=9))
    monkeypatch.setattr(shadow, "_live_mb", lambda p, *a: 1700.0)
    caps = shadow._run_limits(tmp_path, {}, None)
    for store, share in (("forecasts", .12), ("settlements", .03), ("ledger", .02)):
        assert caps[store] == pytest.approx(share * 126_720, abs=1)
    disk(monkeypatch, 300, 250)                                         # a bigger disk raises them by itself
    assert shadow._run_limits(tmp_path, {}, None)["forecasts"] == pytest.approx(.12 * 240_000, abs=1)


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
    assert dr.room(tmp_path, off) == (0, 0)
    assert shadow._run_limits(tmp_path, off, None) == shadow.HOT_CAPS_MB
    assert shadow._run_limits(tmp_path, {}, {"forecasts": 5})["forecasts"] == 5

    def fail(p):
        raise OSError("no reading")
    monkeypatch.setattr(dr.shutil, "disk_usage", fail)
    assert dr.room(tmp_path) == (0, 0) and shadow._run_limits(tmp_path, {}, None) == shadow.STORE_CAPS_MB


def test_the_trial_limit_is_one_number_for_every_process_of_the_sports_service(monkeypatch, tmp_path):
    disk(monkeypatch, 158.4, 101.6)
    monkeypatch.delenv("SPORTS_DATA_DIR", raising=False)
    assert jr.disk_mb() == 512                                          # the website: its own small disk
    monkeypatch.setenv("SPORTS_DATA_DIR", str(tmp_path))
    size = jr.disk_mb()
    assert size == int(158.4 * GB * .016) // dr.MIB == 2416
    disk(monkeypatch, 158.4, 1)                                         # free space never changes it
    assert jr.disk_mb() == size and jr.apply() == op.CAP == size * dr.MIB
    disk(monkeypatch, 4000, 1)
    assert jr.disk_mb() == 4096
    monkeypatch.setenv("SPORTS_DISK_ROOM_1222", "0")
    assert jr.disk_mb() == 512
    monkeypatch.delenv("SPORTS_DISK_ROOM_1222")
    monkeypatch.setattr(jr.shutil, "disk_usage", lambda p: os.stat(tmp_path / "missing"))
    assert jr.disk_mb() == 512


def test_a_journal_over_a_smaller_limit_refuses_results(monkeypatch, tmp_path):
    """Why it is one number: the reason a limit must not differ between two writers of one journal."""
    path = tmp_path / op.FILE
    with closing(sqlite3.connect(path)) as con:
        op._schema(con)
        con.execute("CREATE TABLE filler(b)")
        con.executemany("INSERT INTO filler VALUES(?)", ((b"x" * 4000,) for _ in range(600)))
        con.commit()
    monkeypatch.setattr(op, "CAP", 1 * dr.MIB)
    with closing(sqlite3.connect(path)) as con, pytest.raises(sqlite3.OperationalError, match="full"):
        op._schema(con)
        con.executemany("INSERT INTO filler VALUES(?)", ((b"x" * 4000,) for _ in range(50)))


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
