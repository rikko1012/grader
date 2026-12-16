"""Recheck post-final placeholders through the existing GitHub catch-up worker."""
from contextlib import closing
from datetime import datetime, timedelta, timezone
import json
import sqlite3

import pytest
import requests

from scripts import github_sport_backfill as worker
from sports.new_sports import automatic, collect, store
from sports.tests.test_cbb_blank_final_1216 import blank, FIX

NOW = datetime(2026, 12, 12, 3, tzinfo=timezone.utc)
EVENT = "401920852"
URL = "https://site.api.espn.com/apis/site/v2/sports/basketball/mens-college-basketball/summary?event="


class Source:
    def __init__(self, body):
        self.body, self.calls = body, []

    def get(self, url):
        self.calls.append(url)
        if isinstance(self.body, Exception):
            raise self.body
        return json.dumps(self.body)

    def collect(self, *args, **kw):
        return collect.collect(*args, client=self, **kw)


def setup(tmp_path, monkeypatch):
    class Clock(datetime):
        @classmethod
        def now(cls, tz):
            return NOW

    monkeypatch.setattr(collect, "datetime", Clock)
    path = tmp_path / "cbb" / "history.db"
    with closing(automatic.connect(tmp_path)) as db, db:
        automatic.seed(db, NOW.date(), NOW.timestamp())
        db.execute("UPDATE jobs SET due=?", (NOW.timestamp() + 5000,))
    return path


def tick(root, src, delay=0, **kw):
    return automatic.tick(root, now=NOW.timestamp() + delay, collector=src.collect,
                          sport="cbb", catch_up=True, **kw)


def test_blank_survives_restart_and_clears_only_after_corrected_stats(tmp_path, monkeypatch):
    path = setup(tmp_path, monkeypatch)
    source = Source(blank())
    first = source.collect("cbb", NOW.date(), tmp_path, target_list=[(URL + EVENT, {"id": EVENT})])
    first.update(status="collected", kind="previous")
    gaps = worker.Gaps()
    gaps.update("cbb", first, worker.outcome("cbb", first))
    assert gaps.pending() == [EVENT] and not gaps.recovered
    assert tick(tmp_path, source, 299) == {"status": "idle"}
    assert tick(tmp_path, source, 300, recent_only=True) == {"status": "idle"}
    assert len(source.calls) == 1
    source.body = json.loads(FIX.read_bytes())
    result = tick(tmp_path, source, 300)
    assert result["kind"] == "late_boxes" and result["verified_events"] == [EVENT]
    assert result["new_rows"] > 0 and source.calls == [URL + EVENT] * 2
    gaps.update("cbb", result, worker.outcome("cbb", result))
    gaps.update("cbb", result, worker.outcome("cbb", result))
    assert gaps.recovered == 1 and not gaps.pending()
    assert tick(tmp_path, source, 605) == {"status": "idle"}
    with closing(sqlite3.connect(path)) as db:
        assert db.execute("SELECT player_rows,problem FROM coverage").fetchone() == (result["new_rows"], None)


@pytest.mark.parametrize("fault", ["blank", "wrong_game", "wrong_header", "missing_team", "wrong_team", "score", "not_final"])
def test_unproven_final_stays_due(tmp_path, monkeypatch, fault):
    path = setup(tmp_path, monkeypatch)
    store.coverage(path, EVENT, (NOW - timedelta(minutes=10)).isoformat(), 0)
    doc = blank() if fault == "blank" else json.loads(FIX.read_bytes())
    game = doc["header"]["competitions"][0]
    if fault == "wrong_game":
        game["id"] = "401920853"
    if fault == "wrong_header":
        doc["header"]["id"] = "401920853"
    if fault == "missing_team":
        doc["boxscore"]["players"].pop()
    if fault == "wrong_team":
        doc["boxscore"]["players"][0]["team"]["id"] = "12345"
    if fault == "score":
        game["competitors"][0]["score"] = "99"
    if fault == "not_final":
        game["status"]["type"]["completed"] = False
    src = Source(doc)
    out = tick(tmp_path, src)
    assert worker.outcome("cbb", out) == "failed" and not out.get("verified_events")
    assert src.calls == [URL + EVENT] and tick(tmp_path, src, 299) == {"status": "idle"}
    with closing(sqlite3.connect(path)) as db:
        assert db.execute("SELECT problem FROM coverage").fetchone() == ("completed_event_without_stats",)
        assert db.execute("SELECT COUNT(*) FROM observations").fetchone() == (0,)


def test_only_eligible_ids_and_normal_http_backoff(tmp_path, monkeypatch):
    path = setup(tmp_path, monkeypatch)
    stale = (NOW - timedelta(minutes=15)).isoformat()
    for event in ("", "40190?852", "../path", "123", "4019208511", "９01920890"):
        store.coverage(path, event, stale, 0)
    store.coverage(path, "401920848", stale, 0, missing="different_problem")
    store.coverage(path, "401920849", stale, 31)
    store.coverage(path, "401920850", NOW.isoformat(), 0)
    for num in range(401920852, 401920859):
        store.coverage(path, num, stale, 0)
    assert [e["id"] for _, e in collect.cbb_gaps(tmp_path, NOW.timestamp())] == [str(i) for i in range(401920852, 401920856)]
    response = requests.Response()
    response.status_code = 429
    response.headers["Retry-After"] = "3900"
    src = Source(requests.HTTPError(response=response))
    out = tick(tmp_path, src)
    assert out["retry_at"] == NOW.timestamp() + 3900
    assert tick(tmp_path, src, 3899) == {"status": "idle"}
    assert src.calls == [URL + EVENT]


def test_multi_game_and_mixed_failures_are_never_cleared_by_partial_recovery():
    gaps = worker.Gaps()
    second = "401920853"
    fail = dict(status="collected", sport="cbb", kind="previous",
                errors=[dict(event=e, reason="completed_event_without_stats") for e in [EVENT, second]])
    gaps.update("cbb", fail, "failed")
    gaps.update("cbb", dict(fail, errors=fail["errors"] + [dict(reason="unrelated")]), "degraded")
    ok = dict(status="collected", sport="cbb", kind="late_boxes", verified_events=[EVENT])
    gaps.update("nhl", dict(ok, sport="nhl", verified_events=[second]), "collected")
    gaps.update("cbb", dict(ok, sport="nhl"), "collected")
    assert gaps.pending() == [EVENT, second] and gaps.recovered == 0
    gaps.update("cbb", ok, "collected")
    assert gaps.pending() == [second] and gaps.recovered == 0
    gaps.update("cbb", dict(ok, verified_events=[second], errors=fail["errors"][1:]), "failed")
    assert gaps.pending() == [second] and gaps.recovered == 0
    gaps.update("cbb", dict(ok, verified_events=[second]), "collected")
    assert gaps.recovered == 2 and not gaps.pending()  # 3 failed batches, mixed failure still charged


def test_normal_sweep_can_clear_the_same_gap_on_an_idempotent_recheck(tmp_path, monkeypatch):
    path = setup(tmp_path, monkeypatch)
    src = Source(json.loads(FIX.read_bytes()))
    def sweep():
        return src.collect("cbb", NOW.date(), tmp_path, target_list=[(URL + EVENT, {"id": EVENT})])
    full = sweep()
    assert full["new_rows"] > 0
    src.body = blank()
    assert sweep()["errors"]
    src.body = json.loads(FIX.read_bytes())
    src.body["boxscore"]["players"].pop()
    partial = sweep()
    assert partial["errors"] and not partial.get("verified_events")
    assert tick(tmp_path, src, 301, kind="backfill") == {"status": "idle"}
    src.body = json.loads(FIX.read_bytes())
    repaired = sweep()
    assert repaired["verified_events"] == [EVENT] and repaired["new_rows"] == 0
    assert not collect.cbb_gaps(tmp_path, NOW.timestamp() + 600)
    with closing(sqlite3.connect(path)) as db:
        assert db.execute("SELECT COUNT(*) FROM observations").fetchone()[0] == full["new_rows"]
