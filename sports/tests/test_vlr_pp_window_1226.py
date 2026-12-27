"""PP's last 200 maps must stay exact when reusing a complete, unchanged source."""
from contextlib import closing, contextmanager
from copy import deepcopy
from datetime import timedelta
import sqlite3
from types import SimpleNamespace

import pytest

from sports.new_sports import source_archive, store, vlr_history, vlr_pp
from sports.tests.test_val_prior_pp_1226 import AS_OF, attach, data
from sports.tests.test_vlr_window_1215 import AT, NOW, PID, cold, games, warm


def read_pp(path, at=AT):
    with store.history_batch(reuse_vlr=True, vlr_sample=200) as read:
        return read(path, "valorant", PID, 200, as_of=at.isoformat())


def test_shared_raw_window_does_not_shorten_pp_or_extend_other_research(tmp_path):
    path = tmp_path / "valorant" / "history.db"
    rows = [r for n in range(75) for r in games(0, n)]
    correction = games(0, 0)[0]
    correction["stats"]["kills"] = 42
    correction.update(observed_at=NOW.isoformat(), known_at=NOW.isoformat())
    latest = dict(correction, stats=dict(correction["stats"], kills=49))
    store.append(path, rows + [correction, latest])
    later = AT + timedelta(minutes=1)
    with closing(sqlite3.connect(path)) as db, db:
        db.execute("CREATE TABLE import_availability(revision TEXT PRIMARY KEY, imported_at TEXT)")
        db.execute("INSERT INTO import_availability SELECT revision,? FROM observations"
                   " WHERE rowid=(SELECT MAX(rowid) FROM observations)", (later.isoformat(),))
    assert len(warm(path)) == 120
    assert len(read_pp(path)) == 200
    for at in (AT, later, AT):
        assert read_pp(path, at) == cold(path, at, limit=200)
        assert warm(path, at) == cold(path, at)
        assert next(r["stats"]["kills"] for r in read_pp(path, at) if r["scope"] == "map1") == (49 if at == later else 42)
    store.append(path, [dict(correction, stats=dict(correction["stats"], kills=65))])
    assert read_pp(path) == cold(path, limit=200)
    assert next(r["stats"]["kills"] for r in read_pp(path) if r["scope"] == "map1") == 65


@pytest.mark.parametrize("condition", ["oversize", "archive", "disabled", "damage"])
def test_ordinary_reader_is_authoritative(tmp_path, monkeypatch, condition):
    path = tmp_path / "valorant" / "history.db"
    store.append(path, [r for n in range(94 if condition == "oversize" else 74) for r in games(0, n)])
    cache = path.with_name(".valorant-card-sources-v1.bin")
    if condition == "disabled":
        monkeypatch.setenv("SPORTS_VALORANT_WINDOW_REUSE", "0")
    if condition == "archive":
        status = source_archive.rotate(path.parent, "history", now=AT+timedelta(days=450),
                                       max_rows=71, reserve_bytes=0)
        assert status["status"] == "archived"
    if condition == "damage":
        read_pp(path)
        cache.write_bytes(b"truncated")
    assert read_pp(path) == cold(path, limit=200)
    if condition != "damage":
        assert not cache.exists()


def test_last_pp_player_recovers_under_the_same_half_second_budget(tmp_path, monkeypatch):
    folder = tmp_path / "valorant"
    folder.mkdir()
    event, players, rows, maps = data()
    original = deepcopy(rows)
    real = source_archive.history_snapshot
    seconds = [0.]
    def charge(query):
        if "payload" in query and "FROM observations" in query:
            seconds[0] += .052
    @contextmanager
    def measured(*a, **kw):
        with real(*a, **kw) as reader:
            reader.set_trace_callback(charge)
            yield reader
    monkeypatch.setattr(source_archive, "history_snapshot", measured)
    timer = SimpleNamespace(monotonic=lambda: seconds[0])
    monkeypatch.setattr(vlr_pp, "time", timer)
    monkeypatch.setattr(vlr_history, "time", timer)
    monkeypatch.setenv("SPORTS_VAL_PP_GROUP_1226", "0")
    assert attach(folder, event, players, rows, maps) == 9
    assert "research_log" not in rows[-1]
    seconds[0] = 0.
    fresh = deepcopy(original)
    assert vlr_history.attach(folder, fresh, AS_OF, 50000, 1) == 10
    assert seconds[0] == 0
    assert all(row["research_log"]["prior_only"] and "forecast" not in row and "join" not in row for row in fresh)
    assert [{k:v for k,v in row.items() if k != "research_log"} for row in fresh] == original
    # A warm source never grants an identity on a newly mismatched team.
    wrong = deepcopy(original)
    wrong[-1]["offer"]["team"] = "other"
    assert vlr_history.attach(folder, wrong, AS_OF, 50000, 1) == 0
    assert vlr_history.attach(folder, original, AS_OF, 50000, 0) == 0
    monkeypatch.setenv("SPORTS_VALORANT_WINDOW_REUSE", "0")
    assert vlr_history.attach(folder, original, AS_OF, 50000, 1) == 9
