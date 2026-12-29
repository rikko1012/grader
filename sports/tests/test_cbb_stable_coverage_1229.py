"""A duplicate ESPN success must not force a cold read of every college box."""
from contextlib import closing
from datetime import date, datetime
import json
import sqlite3

import pytest

from sports.new_sports import cbb_sources, collect, nhl_sources, store
from sports.tests.test_cbb_blank_final_1216 import FIX, blank

FLAG = "SPORTS_CBB_STABLE_COVERAGE_1229"
PLAYER = "cbb:espn:5313542"


def page(path, at):
    with store.history_batch() as history:
        pages = cbb_sources.Pages(path.parent, history, at)
        games = pages.read(PLAYER)
        pages.finish({}, True)
    pages.flush()
    assert games == store.history(path, "cbb", PLAYER, 40, as_of=at)
    return games[0]["stats"]["pts"], pages.hits


@pytest.fixture
def events(tmp_path, monkeypatch):
    body = json.loads(FIX.read_bytes())
    event = body["header"]["competitions"][0]["id"]
    class Source:
        def get(self, url):
            if "scoreboard" in url:
                return json.dumps({"events": [{"id":event, "status":{"type":{"completed":True}}}]})
            return json.dumps(self.body)
    client = Source()
    def run(minute, response=body):
        class Clock(datetime):
            @classmethod
            def now(cls, tz):
                return cls(2026, 12, 11, 4, minute, tzinfo=tz)
        monkeypatch.setattr(collect, "datetime", Clock)
        client.body = response
        return collect.collect("cbb", date(2026,12,10), tmp_path, max_details=1, client=client)
    path = tmp_path / "cbb" / "history.db"
    monkeypatch.setenv(FLAG, "1")
    monkeypatch.setenv("SPORTS_CBB_WINDOW_REUSE", "1")
    assert run(0)["new_rows"] == 30
    assert page(path, "2026-12-11T04:00:00Z") == (10, 0)
    return path, event, run


@pytest.mark.parametrize("disabled", [None, FLAG, "SPORTS_CBB_WINDOW_REUSE"])
def test_complete_repeat_is_audited_and_keeps_the_exact_page(events, monkeypatch, disabled):
    path, eid, run = events
    if disabled:
        monkeypatch.setenv(disabled, "0")
    original = nhl_sources._stamp(path)
    report = run(3)
    assert report["new_rows"] == 0 and report["verified_events"] == [eid]
    checked = "2026-12-11T04:03:00+00:00"
    assert (nhl_sources._stamp(path) == original) == (disabled is None)
    if disabled:
        assert "unchanged_boxes" not in report
    else:
        assert report["unchanged_boxes"] == [dict(event=eid, checked_at=checked, player_rows=30)]
    assert page(path, checked) == (10, int(disabled is None))


def test_same_count_correction_expires_the_cache(events):
    path, eid, run = events
    changed = json.loads(FIX.read_bytes())
    changed["boxscore"]["players"][0]["statistics"][0]["athletes"][0]["stats"][1] = "12"
    before = nhl_sources._stamp(path)
    report = run(2, changed)
    assert report["new_rows"] == 1 and not report.get("unchanged_boxes")
    assert before != nhl_sources._stamp(path)
    assert page(path, "2026-12-11T04:02:00Z") == (12, 0)
    assert page(path, "2026-12-11T04:01:00Z") == (10, 1)


def test_missing_and_repaired_boxes_always_record_real_check_time(events):
    path, eid, run = events
    for minute in (1, 2):
        missing = run(minute, blank())
        assert missing["errors"] and not missing.get("unchanged_boxes")
        with closing(sqlite3.connect(path)) as con:
            assert con.execute("SELECT checked_at,player_rows,problem FROM coverage").fetchone() == (
                f"2026-12-11T04:0{minute}:00+00:00", 0, "completed_event_without_stats")
    fixed = run(4)
    assert not fixed["new_rows"] and not fixed.get("unchanged_boxes")
    with closing(sqlite3.connect(path)) as con:
        assert con.execute("SELECT checked_at,player_rows,problem FROM coverage").fetchone() == (
            "2026-12-11T04:04:00+00:00", 30, None)


@pytest.mark.parametrize("sport,count", [("cbb", 7), ("cbb", 0), ("cfb", 25), ("nhl", 25)])
def test_count_change_gaps_and_other_sports_always_write(tmp_path, sport, count):
    path = tmp_path / sport / "history.db"
    store.coverage(path, "123", "2026-12-11T04:00:00Z", 25)
    later = "2026-12-11T04:05:00Z"
    assert not store.coverage(path, "123", later, count, same_cbb_box=True)
    with closing(sqlite3.connect(path)) as con:
        assert con.execute("SELECT checked_at,player_rows FROM coverage").fetchone() == (later, count)
