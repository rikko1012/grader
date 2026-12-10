"""audit-refresh-1210 (admin ops only): a books provider whose last good read is newer than its last error reads as
recovered (with the time), and each league's board reports its source / snapshot / collector ages apart."""
from datetime import datetime, timedelta, timezone

import pytest

from sports import scheduler, service
from sports.books import base, store as bstore, worker

NOW = datetime(2026, 12, 10, 18, 30, tzinfo=timezone.utc)


def _iso(t):
    return t.strftime("%Y-%m-%dT%H:%M:%SZ")


@pytest.fixture
def db(tmp_path):
    d = bstore.connect(tmp_path / "books.db", dsn="")
    yield d
    d.close()


def test_error_view_needs_both_times_to_call_an_error_recovered():
    ok, err = _iso(NOW), _iso(NOW - timedelta(minutes=5))
    assert worker.error_view(ok, None, None) == {"error_state": None, "recovered_at": None}
    assert worker.error_view(ok, "HTTP 404", err) == {"error_state": "recovered", "recovered_at": ok}
    assert worker.error_view(err, "HTTP 404", ok)["error_state"] == "ongoing"          # error newer than the read
    assert worker.error_view(ok, "HTTP 404", ok)["error_state"] == "ongoing"           # same second: not proven
    assert worker.error_view(None, "HTTP 404", err)["error_state"] == "ongoing"        # never read fine
    assert worker.error_view(ok, "HTTP 404", None) == {"error_state": "time_unknown", "recovered_at": None}
    assert worker.error_view(None, "HTTP 404", None)["error_state"] == "ongoing"


def test_ops_state_marks_a_book_that_read_fine_after_its_error_as_recovered(db):
    """Live 2026-12-10 18:30Z: FanDuel failures 0, last_ok_at newer, last_error still set (note_result keeps it) and no
    time shown - it read as an ongoing outage."""
    bstore.note_result(db, "fanduel", base.FetchResult(error="player-points: HTTP None"), now=NOW - timedelta(minutes=9))
    st = worker.ops_state(db, now=NOW)["providers"]["fanduel"]
    assert st["error_state"] == "ongoing" and st["last_error_at"] == _iso(NOW - timedelta(minutes=9))
    bstore.note_result(db, "fanduel", base.FetchResult(), now=NOW - timedelta(minutes=2))
    st = worker.ops_state(db, now=NOW)["providers"]["fanduel"]
    assert st["last_error"] == "player-points: HTTP None" and st["failures"] == 0       # kept, as before
    assert st["error_state"] == "recovered" and st["recovered_at"] == _iso(NOW - timedelta(minutes=2))
    bstore.note_result(db, "fanduel", base.FetchResult(error="HTTP 500"), now=NOW - timedelta(minutes=1))
    assert worker.ops_state(db, now=NOW)["providers"]["fanduel"]["error_state"] == "ongoing"
    assert worker.ops_state(db, now=NOW)["providers"]["betrivers"]["error_state"] is None


def test_league_freshness_keeps_source_snapshot_and_collector_ages_apart(monkeypatch):
    now = NOW.timestamp()
    manifest = {"as_of": _iso(NOW - timedelta(minutes=9)), "built_at": _iso(NOW - timedelta(minutes=5)),
                "sources": {"prizepicks": {"last_read_at": _iso(NOW - timedelta(minutes=38)), "offers": 1222},
                            "underdog": {"last_read_at": _iso(NOW - timedelta(minutes=37)), "offers": 1214},
                            "oddspapi": {"last_read_at": None, "offers": 0}}}
    monkeypatch.setattr(scheduler, "JOBS", {"ingest-nba": {"last_ok_at": None, "last_start": None, "pid": None,
                                                           "queued_since": now - 767}})
    f = service.league_freshness("nba", manifest, now)
    assert f["snapshot"]["age_s"] == 540.0 and f["snapshot"]["built_age_s"] == 300.0
    assert f["source"]["prizepicks"]["age_s"] == 38 * 60 and f["source"]["underdog"]["age_s"] == 37 * 60
    assert "oddspapi" not in f["source"]                                   # nothing read, nothing on the board
    # after a restart the collector has not run in this process: unknown, never fresh
    assert f["collector"] == {"job": "ingest-nba", "last_start_age_s": None, "last_ok_age_s": None, "running": False,
                              "queued_s": 767.0}
    assert service.league_freshness("nfl", {}, now)["collector"] is None
    assert service.league_freshness("nfl", None, now)["snapshot"]["age_s"] is None
