"""An ESPN schedule repeat belongs to one immutable event revision and an exact cutoff."""
from contextlib import closing
from dataclasses import replace
from datetime import date
import sqlite3
from types import SimpleNamespace

import pytest

from sports import adapters, cache, config, espn, snapshots, store
from sports.contracts import SourceId


FIRST = "2031-01-01T17:00:00Z"
SEEN = "2031-01-01T19:59:00Z"
AS_OF = "2031-01-01T20:00:00Z"
TIP = "2031-01-02T01:00:00Z"


def _board(tip=TIP):
    clubs = [{"homeAway": side, "team": {"id": i, "abbreviation": code, "displayName": code}}
             for side, i, code in (("away", "1", "MIN"), ("home", "2", "DEN"))]
    return {"events": [{"id": "401900101", "date": tip, "season": {"year": 2031, "type": 2},
                        "competitions": [{"competitors": clubs, "status": {"type": {"state": "pre"}}}]}]}


def _record(con, when, tip=TIP, previous=None):
    batch = adapters.espn_events(_board(tip), config.league("nba"), when, previous)
    assert not batch.quarantine
    store.put_many(con, batch.records)


def _ui(con, tmp_path, monkeypatch, when):
    """Capture the actual ui-snap-1 document, stopping before unrelated player files."""
    class SlateBuilt(Exception):
        pass

    def capture(path, data):
        if path.name == "slate.json":
            raise SlateBuilt(data)
        return 0

    monkeypatch.setattr(snapshots, "now_utc", lambda: when)
    monkeypatch.setattr(snapshots, "_write", capture)
    monkeypatch.setattr(snapshots, "source_coverage", lambda *_: {})
    monkeypatch.setattr(snapshots.forecast_detail, "enrich", lambda *a, **kw: {})
    monkeypatch.setattr(snapshots.game_lines, "game_lines", lambda *_: {})
    with pytest.raises(SlateBuilt) as result:
        snapshots.build(con, "nba", now=when, base=tmp_path, history=False, results=False)
    slate = result.value.args[0]
    assert slate["version"] == "ui-snap-1" and slate["as_of"] == when
    assert len(slate["events"]) == 1
    return slate["events"][0]


def test_real_espn_revision_never_renews_on_build_future_or_change(tmp_path, monkeypatch):
    monkeypatch.setattr(config, "DATA_DIR", tmp_path)
    monkeypatch.setattr(config, "CACHE_DB", tmp_path/"cache.db")
    with closing(store.connect(":memory:")) as con:
        _record(con, FIRST)
        initial = _ui(con, tmp_path, monkeypatch, AS_OF)
        assert initial["observed_at"] == FIRST and "last_seen_at" not in initial
        _record(con, SEEN)
        assert _ui(con, tmp_path, monkeypatch, "2031-01-01T19:58:59Z") == initial
        assert _ui(con, tmp_path, monkeypatch, AS_OF) == dict(initial, last_seen_at=SEEN)
        assert _ui(con, tmp_path, monkeypatch, "2031-01-01T20:24:00Z") == initial
        _record(con, AS_OF, tip="2031-01-02T02:00:00Z")
        moved = _ui(con, tmp_path, monkeypatch, AS_OF)
        assert moved["record_id"] != initial["record_id"] and "last_seen_at" not in moved


def test_espn_repeat_requires_the_exact_official_revision_and_matching_clocks():
    event = adapters.espn_events(_board(), config.league("nba"), FIRST).records[-1]
    meta = dict(source_key=event.event_id, known_at=FIRST, last_seen_at=SEEN)
    assert snapshots._espn_repeat(event, meta, AS_OF) == SEEN
    for fields in ({"last_seen_at": "bad"}, {"last_seen_at": None}, {"last_seen_at": FIRST},
                   {"last_seen_at": "2030-12-31T18:00:00Z"}, {"last_seen_at": TIP}, {"known_at": SEEN},
                   {"source_key": "nba:espn:401900102"}):
        assert snapshots._espn_repeat(event, {**meta, **fields}, AS_OF) is None
    for other in (replace(event, source_ids=()), replace(event, source_ids=(SourceId("espn", "401900102"),)),
                  replace(event, status="postponed"), replace(event, status="in_progress")):
        assert snapshots._espn_repeat(other, meta, AS_OF) is None
    assert snapshots._espn_repeat(event, meta, TIP) is None
    moved = adapters.espn_events(_board("2031-01-02T02:00:00Z"), config.league("nba"),
                                 FIRST, {event.event_id: event}).records[-1]
    assert moved.reschedules and snapshots._espn_repeat(moved, meta, AS_OF) is None


def test_current_scoreboard_is_never_served_stale_on_error(monkeypatch):
    lg = config.league("nba")
    today = date.today()
    key = f"nba:{today:%Y%m%d}"
    clock = [1000]
    calls = []

    def offline(*args, **kwargs):
        calls.append(True)
        raise OSError("offline")

    monkeypatch.setattr(espn.net, "get_json", offline)
    monkeypatch.setattr(cache, "time", SimpleNamespace(time=lambda: clock[0]))
    with closing(sqlite3.connect(":memory:")) as db:
        db.execute("CREATE TABLE kv (bucket TEXT, name TEXT, at REAL, data BLOB, UNIQUE(bucket, name))")
        monkeypatch.setattr(cache, "_con", lambda: db)
        cache.put("espn:scoreboard", key, _board())
        clock[0] += 300
        assert espn.scoreboard_raw(lg, today) == _board() and not calls
        clock[0] += 1
        with pytest.raises(OSError, match="offline"):
            espn.scoreboard_raw(lg, today)
        assert calls == [True] and cache.saved_at("espn:scoreboard", key) == 1000
