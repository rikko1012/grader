"""sched-sweep-1212: the results ledger skips its assembly when nothing it is made of changed (sports/ledger_incr.py
"Unchanged skip"). Live 2026-12-12 13:54Z results-ledger read 0 events (0 pending) and still re-assembled NBA for 696 s and
NFL for 41.5 s. Every change still assembles through the same code, byte-identical to one full rebuild."""
import pytest

from sports import snapshots, store, worker
from sports.tests.test_ledger_incr_1211 import LEAGUES, _correct, _events, _full, _live, _ns, world  # noqa: F401


def _no_assembly(monkeypatch):
    def boom(*a, **k):
        raise AssertionError("assembled although nothing changed")
    monkeypatch.setattr(snapshots, "write_results_from_rows", boom)


def test_nothing_changed_skips_the_assembly_and_keeps_the_file(world, tmp_path, monkeypatch):
    world(events=4)
    with store.opened() as con:
        first = worker.cmd_results_ledger(_ns(), con)
        before = _live()
        assert before == _full(con, tmp_path, "0")
        real = snapshots.write_results_from_rows
        _no_assembly(monkeypatch)
        out = worker.cmd_results_ledger(_ns(), con)
        for lg in LEAGUES:
            st = out["ledger"][lg]
            assert st["unchanged"] is True and st["complete"] and st["published"] and st["processed"] == 0
            assert out["results"][lg] == first["results"][lg]     # rows / settled_by_model read back from the file
        assert _live() == before                                   # the very same bytes
        # a change assembles again, through the same code: byte-identical to a full rebuild
        monkeypatch.setattr(snapshots, "write_results_from_rows", real)
        _correct(con, _events(con, "nba")[0])
        out = worker.cmd_results_ledger(_ns(), con)
        assert not out["ledger"]["nba"].get("unchanged") and out["ledger"]["nba"]["processed"] == 1
        assert out["ledger"]["nfl"]["unchanged"] is True
        assert _live() == _full(con, tmp_path, "1")


def test_a_file_this_checkpoint_did_not_publish_is_assembled_again(world, tmp_path):
    world(events=3)
    with store.opened() as con:
        worker.cmd_results_ledger(_ns(), con)
        p = snapshots.snap_root() / "nba" / "results.json"
        p.write_bytes(p.read_bytes().replace(b'"version"', b'"version" ', 1))     # e.g. a manual / --full rewrite
        (snapshots.snap_root() / "nfl" / "results.json").unlink()
        out = worker.cmd_results_ledger(_ns(), con)
        assert not any(out["ledger"][lg].get("unchanged") for lg in LEAGUES)
        assert _live() == _full(con, tmp_path, "x")


def test_a_renamed_player_is_assembled_again(world, tmp_path, monkeypatch):
    world(events=3)
    with store.opened() as con:
        worker.cmd_results_ledger(_ns(), con)
        monkeypatch.setattr(snapshots, "player_names", lambda c, pids, as_of=None: {p: f"Name {p}" for p in pids if p})
        out = worker.cmd_results_ledger(_ns(), con)          # names appear (a Player record arrived): assembled
        assert not any(out["ledger"][lg].get("unchanged") for lg in LEAGUES)
        out = worker.cmd_results_ledger(_ns(), con)
        assert all(out["ledger"][lg]["unchanged"] for lg in LEAGUES)
        monkeypatch.setattr(snapshots, "player_names", lambda c, pids, as_of=None: {p: f"New {p}" for p in pids if p})
        out = worker.cmd_results_ledger(_ns(), con)          # a renamed player: assembled again
        assert not any(out["ledger"][lg].get("unchanged") for lg in LEAGUES)
        assert b"New " in _live()["nba"]


def test_an_unreadable_cached_event_is_never_skipped_over(world, tmp_path):
    """A cached event that no longer decompresses (zlib's own checksum) is not 'unchanged': the run goes on to the
    assembly, which finds it, drops it and keeps the old file (test_ledger_incr_1211's rule)."""
    import sqlite3

    from sports import ledger_incr
    world(events=3)
    with store.opened() as con:
        worker.cmd_results_ledger(_ns(), con)
        c = sqlite3.connect(ledger_incr.cache_path("nba"))
        blob = c.execute("SELECT rows FROM ev ORDER BY ev LIMIT 1").fetchone()[0]
        c.execute("UPDATE ev SET rows = ? WHERE ev = (SELECT MIN(ev) FROM ev)", (blob[:-6] + b"\x00" * 6,))
        c.commit()
        c.close()
        out = worker.cmd_results_ledger(_ns(), con)
        assert not out["ledger"]["nba"].get("unchanged") and out["ledger"]["nba"]["bad_events"] == 1
        assert out["ledger"]["nfl"]["unchanged"] is True


@pytest.mark.parametrize("off", ("0", "off"))
def test_flag_off_assembles_every_run(world, tmp_path, monkeypatch, off):
    world(events=3)
    monkeypatch.setenv("SPORTS_LEDGER_UNCHANGED_SKIP", off)
    with store.opened() as con:
        worker.cmd_results_ledger(_ns(), con)
        out = worker.cmd_results_ledger(_ns(), con)
        assert not any(out["ledger"][lg].get("unchanged") for lg in LEAGUES)
        assert all(out["ledger"][lg]["published"] for lg in LEAGUES)
        assert _live() == _full(con, tmp_path, "off")
