"""Disk inventory is anonymous, non-invasive, trend-only, and tolerant of WAL races."""
import json
import os
import stat
from types import SimpleNamespace

import pytest

from forecast_feedback import storage_runway as runway
from sports import service, storage_inventory, worker


def _file(root, rel, size):
    path = root / rel
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open("wb") as f:
        f.truncate(size)


def test_one_pass_anonymous_decimal_units_and_no_double_count(tmp_path, monkeypatch):
    for key, n in {
        "books.db": 2, "books.db-wal": 1, "books/ledger.db": 5,
        "canonical.db": 3, "canonical.db-shm": 1,
        "model/forecasts.db": 1, "model/shadow.db": 4, "model/learning.db": 1,
        "new_sports/forecast-receipts.db": 3, "new_sports/settlement-receipts.db": 1,
        "new_sports/shadow-ledger.db": 2, "new_sports/archive/shadow-receipts/private-id.db": 5,
        "private-id.db": 6,
    }.items():
        _file(tmp_path, key, n * 1_000_000)
    seen = set()
    real = os.scandir

    def once(path):
        assert str(path) not in seen
        seen.add(str(path))
        return real(path)

    with monkeypatch.context() as patch:
        patch.setattr(os, "scandir", once)
        snap = storage_inventory.sample(tmp_path)
    assert len(seen) == 6
    assert snap["data_mb"] == {"books": 8, "canonical": 4, "model": 6, "new_sports": 11, "other": 6}
    assert snap["store_mb"] == 4
    assert snap["largest_file"] == {"file": "other", "mb": 6}
    assert "private-id" not in json.dumps(snap)
    actual = {k: v for k, v in snap["writer_mb"].items() if v}
    assert actual == {"books_quotes": 2, "books_quotes_wal": 1, "books_ledger": 5,
                      "model_inputs": 1, "model_shadow": 4, "model_learning": 1, "canonical": 3,
                      "new_forecasts": 3, "new_settlements": 1, "new_ledger": 2, "new_archive": 5}
    assert snap["writer_mb"]["model_shadow_wal"] == 0
    snap["store_cap"] = {"cap_mb": 1000}
    sizes, limits = runway.sports_limits({"feeds": snap}, 1, 1, 1)
    assert sizes["data_dir"] == 35
    assert set(limits) == {"data_dir"}
    assert sizes["writer_books_quotes"] == 2 and sizes["writer_books_ledger"] == 5


def test_private_pregame_archive_counts_anonymously(tmp_path):
    # A private job's database and live WAL occupy space without exposing
    # an archive-specific key to the service.
    _file(tmp_path, "pregame_news.db", 2_000_000)
    _file(tmp_path, "pregame_news.db-wal", 100_000)
    inv = storage_inventory.sample(tmp_path)
    assert inv["data_mb"] == {"other": 2.1}
    assert "pregame_news" not in json.dumps(inv)


def test_unknown_until_a_day_of_samples_no_new_limits(tmp_path, monkeypatch):
    clock = [1797465600]
    monkeypatch.setenv("SCOUT_STORAGE_RUNWAY", "1")
    monkeypatch.setattr(runway.time, "time", lambda: clock[0])
    _file(tmp_path, "model/forecasts.db", 2_500_000)
    _file(tmp_path, "books.db", 500_000)
    _file(tmp_path, "books.db-wal", 100_000)
    first = storage_inventory.sample(tmp_path)
    assert first["largest_file"] == {"file": "model/forecasts.db", "mb": 2.5}
    assert "model_shadow" not in first["writer_mb"]
    a = service.storage_runway_state({"feeds": first})
    assert a["mb_per_day"]["writer_model_inputs"] is None
    clock[0] += runway.DAY
    _file(tmp_path, "model/forecasts.db", 3_800_000)
    _file(tmp_path, "books.db-wal", 0)
    b = service.storage_runway_state({"feeds": storage_inventory.sample(tmp_path)})
    assert b["mb_per_day"]["writer_model_inputs"] == 1.3
    assert b["mb_per_day"]["writer_books_quotes_wal"] == -.1
    assert b["mb_per_day"]["writer_books_quotes"] == 0
    assert not b["stores"]


class _Entry:
    def __init__(self, name, mode):
        self.name = name
        self.mode = mode
        self.calls = 0

    def stat(self, *, follow_symlinks):
        assert follow_symlinks is False
        self.calls += 1
        if isinstance(self.mode, Exception):
            raise self.mode
        return SimpleNamespace(st_size=1_000_000, st_mode=self.mode)


class _Entries(list):
    def __enter__(self):
        return self

    def __exit__(self, *exc):
        pass


def test_disappearing_wal_symlinks_and_special_files(tmp_path, monkeypatch):
    entries = _Entries([_Entry("books.db-wal", FileNotFoundError()),
                        _Entry("books.db", stat.S_IFLNK), _Entry("pipe", stat.S_IFIFO),
                        _Entry("canonical.db", stat.S_IFREG)])
    with monkeypatch.context() as patch:
        patch.setattr(os, "scandir", lambda path: entries)
        snap = storage_inventory.sample(tmp_path)
    assert snap["data_mb"] == {"canonical": 1}
    assert snap["writer_mb"] == {"canonical": 1, "canonical_wal": 0}
    assert all(e.calls == 1 for e in entries)


def test_unreadable_entry_emits_no_partial_totals(tmp_path, monkeypatch):
    entries = _Entries([_Entry("books.db", stat.S_IFREG), _Entry("private-id.db", PermissionError())])
    with monkeypatch.context() as patch:
        patch.setattr(os, "scandir", lambda path: entries)
        with pytest.raises(PermissionError):
            storage_inventory.sample(tmp_path)


@pytest.mark.parametrize("incomplete", [True, False])
def test_feed_and_alert_never_rescan_after_inventory(incomplete, monkeypatch):
    from sports.books import store as books
    calls = []

    def sample(path):
        calls.append(path)
        if incomplete:
            raise PermissionError("private-id")
        return {"data_mb": {}, "store_mb": 0, "writer_mb": {}, "largest_file": {"file": None, "mb": 0}}

    def stop(*args, **kwargs):
        raise FileNotFoundError()

    monkeypatch.setattr(service, "_OPS", {"v": None, "t": 0})
    monkeypatch.setattr(service.web, "store_ro", stop)
    monkeypatch.setattr(books, "connect", stop)
    monkeypatch.setattr(storage_inventory, "sample", sample)
    monkeypatch.setattr(worker, "largest_file", lambda *a: pytest.fail("second walk"))
    feeds = service.feed_state()
    assert service.feed_state() is feeds and len(calls) == 1
    alerts = service.alerts({"feeds": feeds, "flags": {}, "service": {"requests": 0},
                             "db_pool": {}, "token_configured": True})
    assert ("storage_scan_incomplete" in {a["code"] for a in alerts}) is incomplete
    assert "private-id" not in json.dumps([feeds, alerts])
    if incomplete:
        assert not set(feeds).intersection({"data_mb", "largest_file", "writer_mb", "store_cap"})
    else:
        assert "store_cap" in feeds
