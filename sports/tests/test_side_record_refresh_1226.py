"""Bounded model-side refresh, using only isolated synthetic receipt stores."""
from contextlib import closing
import json
import sqlite3

import pytest

from sports.new_sports import forecast, receipt_archive, settle, side_record as sr
from sports.tests.test_side_record_1215 import _fill, case  # noqa: F401


def test_an_already_full_disposable_index_can_resume_without_losing_captures(case, tmp_path, monkeypatch):
    f, rs, now = case
    monkeypatch.setattr(sr.time, "time", lambda: now)
    monkeypatch.setattr(sr, "INDEX_PAGES", 32)
    _fill(tmp_path, f, rs)
    assert sr.refresh(tmp_path, seconds=5, rss_ok=lambda: True) == "published"
    original = sr.read(tmp_path)
    with closing(sqlite3.connect(tmp_path / sr.INDEX)) as db:
        db.execute("PRAGMA max_page_count=32")
        written, start, data = db.execute("SELECT written,start,data FROM selected_v1").fetchone()
        # The old order always failed on the first new row once this happened.
        # Repeated captures are still in-window and cannot be fixed by TTL alone.
        with pytest.raises(sqlite3.OperationalError, match="full"):
            for i in range(1, 2000):
                with db:
                    db.execute("INSERT INTO selected_v1 VALUES(?,?,?,?)", (written-i, f"{i:064d}", start, data))
        assert db.execute("SELECT COUNT(*) FROM selected_v1").fetchone()[0] > 32
    new = dict(f, inputs_hash="changed")
    forecast.capture(tmp_path / forecast.DB_NAME, new, captured_at=new["captured_at"])
    paths = [tmp_path / p for p in (forecast.DB_NAME, settle.DB_NAME)]
    before = [p.read_bytes() for p in paths]
    now += sr.CYCLE + 50
    assert sr.refresh(tmp_path, seconds=5, rss_ok=lambda: True) == "published"
    fresh = sr.read(tmp_path)
    assert fresh["sports"] == original["sports"] and fresh["as_of"] == int(now)
    assert [p.read_bytes() for p in paths] == before
    with closing(sqlite3.connect(tmp_path / sr.INDEX)) as db:
        assert db.execute("SELECT n FROM cursor_v1").fetchone() == (2,)
        assert db.execute("SELECT COUNT(*) FROM selected_v1").fetchone()[0] == 2
        assert db.execute("PRAGMA page_count").fetchone()[0] <= 32


def test_page_boundaries_preserve_latest_choice_corrections_and_unique_events(case, tmp_path, monkeypatch):
    f, rs, now = case
    _fill(tmp_path, f, rs)
    written, rid, start, payload = sr._lite(f)
    d = json.loads(payload)
    other = d.copy()
    other[3], other[8], other[10] = "player-two", "second-offer", "native-player-two"
    for r in rs:
        second = dict(r, player_id=other[3], offer_id=other[8], provider_player_id=other[10])
        second["offer_key"] = settle.offer_key(second)
        settle.record(tmp_path / settle.DB_NAME, second)
    refused = d[:-1] + ["refused"]
    # These are separate keys, even when their numeric line and player agree.
    rest = []
    for i, value in ((1, "underdog"), (2, "another-event"), (4, "another-stat"), (5, "first_half"),
                     (6, d[6]+1), (7, ["over"])):
        part = refused.copy()
        part[i] = value
        rest.append((written, f"extra-{i}", start, json.dumps(part)))
    rows = [(written, "z", start, payload), (written, "a", start, json.dumps(refused)),
            (written+1, "future", now+86400, json.dumps(refused)),
            (written, "second", start, json.dumps(other)), *rest]
    expected = sr.aggregate(rows, receipt_archive._iter_table(tmp_path / settle.DB_NAME, "receipts",
                                                              ["offer_key", "seq", "payload"]), now, lambda: None)
    counts = expected["wnba"]["standard"]
    assert counts["events"] == 1 and counts["win"] == 2 and counts["refused"] == 6
    with closing(sqlite3.connect(":memory:")) as db:
        db.execute("CREATE TABLE selected_v1(written REAL, rid TEXT PRIMARY KEY, start REAL, data TEXT)")
        db.executemany("INSERT INTO selected_v1 VALUES (?,?,?,?)", rows)
        db.commit()
        monkeypatch.setattr(sr, "INDEX_PAGES", 1)
        sr._make_room(db, lambda: None)
        assert {rid for rid, in db.execute("SELECT rid FROM selected_v1")} == {row[1] for row in rows} - {"a"}
        for page in (1, 2, 100):
            monkeypatch.setattr(sr, "PAGE", page)
            assert sr._aggregate_index(db, tmp_path / settle.DB_NAME, now, lambda: None) == expected


def test_diagnostics_preserve_the_last_complete_snapshot_and_disclose_no_payloads(case, tmp_path, monkeypatch):
    f, rs, now = case
    _fill(tmp_path, f, rs)
    monkeypatch.setattr(sr.time, "time", lambda: now)
    assert sr.status(tmp_path) == {}
    assert sr.refresh(tmp_path, seconds=4, rss_ok=lambda: True) == "published"
    complete = (tmp_path / sr.FILE).read_bytes()
    assert sr.status(tmp_path)["stale"] is False
    assert sr.status(tmp_path, now + 2*sr.CYCLE)["stale"] is True
    now += 411402
    with pytest.raises(TimeoutError):
        sr.refresh(tmp_path, seconds=4, rss_ok=lambda: False)
    info = sr.status(tmp_path)
    assert info["age_s"] == 411402 and info["stale"] is True
    assert info["last_attempt"] == {"at": int(now), "status": "budget"}
    assert (tmp_path / sr.FILE).read_bytes() == complete
    (tmp_path / sr.ATTEMPT).write_text(json.dumps({"status": "private", "at": 9999999999, "payload": f}), encoding="utf-8")
    assert "last_attempt" not in sr.status(tmp_path)
    assert "private" not in json.dumps(sr.status(tmp_path))
