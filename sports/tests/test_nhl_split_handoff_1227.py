"""An empty primary prime must not waste already-completed split reads."""
from contextlib import closing
from datetime import timedelta
import sqlite3
import time

import pytest

from sports.new_sports import member_research, nhl_window, store
from sports.tests.test_nhl_window_1213 import AT, NOW, IDS, game


def _recover(tmp_path, monkeypatch, change="none"):
    db = tmp_path / "nhl" / "splits" / "history.db"
    store.append(db, [game(p, 0, i + 1, -5) for i, p in enumerate(IDS)])
    with closing(sqlite3.connect(db)) as con, con:
        con.execute("CREATE TABLE import_availability(revision TEXT PRIMARY KEY, imported_at TEXT)")
        con.execute("INSERT INTO import_availability SELECT revision, ? FROM observations WHERE player=?",
                    ((AT + timedelta(hours=1)).isoformat(), IDS[-1]))
    pages = {}
    other = (AT - timedelta(seconds=1)).isoformat()
    if change == "slots":
        monkeypatch.setattr(nhl_window, "MAX_PLAYERS", 24)
    if change == "bytes":
        monkeypatch.setattr(nhl_window, "MAX_TEXT", 2000)

    def attach(directory, sport, rows, as_of, room, seconds, fetch, *args):
        fetch.prime_nhl(db, IDS, NOW, time.monotonic() - 1)
        for p in IDS:
            loaded = fetch(db, "nhl", p, 40, as_of=other if change == "primary" else NOW)
            if loaded:
                loaded[0]["stats"]["shots_on_goal"] = 999

    with monkeypatch.context() as m:
        m.setattr(member_research, "_attach", attach)
        member_research.attach(db.parent.parent, "nhl", [], NOW, 50000, 1, nhl_handoff=pages)
    return db, pages


def test_only_completed_packed_split_reads_pass_to_prices(tmp_path, monkeypatch):
    db, pages = _recover(tmp_path, monkeypatch)
    assert set(pages[db][2]) == set(IDS[:-1])
    metrics = {}
    with store.history_batch(reuse_nhl=True) as read:
        read.bind_nhl(pages, NOW, True, metrics)
        for p in IDS:
            actual = read(db, "nhl", p, 40, as_of=NOW)
            assert actual == store.history(db, "nhl", p, 40, as_of=NOW)
            assert bool(actual) == (p != IDS[-1])
    assert not pages and metrics == {"nhl_reused_detail": len(IDS) - 1}


@pytest.mark.parametrize("change", ["primary", "cutoff", "sample", "revision", "import", "different_db", "disabled"])
def test_fallback_pages_still_need_the_same_clock_and_snapshot(tmp_path, monkeypatch, change):
    db, pages = _recover(tmp_path, monkeypatch, change)
    if change == "revision":
        store.append(db, [game(IDS[0], 0, 51, -1)])
    elif change == "import":
        with closing(sqlite3.connect(db)) as con, con:
            con.execute("INSERT INTO import_availability SELECT revision, ? FROM observations WHERE player=?",
                        ((AT + timedelta(hours=1)).isoformat(), IDS[0]))
    elif change == "different_db":
        db = tmp_path / "elsewhere" / "nhl" / "splits" / "history.db"
        store.append(db, [game(IDS[0], 0, 73, -1)])
    elif change == "disabled":
        monkeypatch.setenv("SPORTS_NHL_WINDOW_REUSE", "0")
    at = (AT - timedelta(hours=1)).isoformat() if change == "cutoff" else NOW
    limit = 32 if change == "sample" else 40
    metrics = {}
    with store.history_batch(reuse_nhl=True) as read:
        read.bind_nhl(pages, NOW, True, metrics)
        result = read(db, "nhl", IDS[0], limit, as_of=at)
    assert not metrics
    assert result == store.history(db, "nhl", IDS[0], limit, as_of=at)


@pytest.mark.parametrize("change", ["slots", "bytes"])
def test_fallback_never_exceeds_original_prime_limits(tmp_path, monkeypatch, change):
    db, pages = _recover(tmp_path, monkeypatch, change)
    packed = pages[db][2]
    assert 0 < len(packed) < len(IDS) - 1
    assert len(packed) <= nhl_window.MAX_PLAYERS
    assert sum(len(raw) + len(stamp or "") + len(rev) for hits in packed.values()
               for raw, stamp, rev in hits) <= nhl_window.MAX_TEXT
