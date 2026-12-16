"""A final header can precede ESPN's first player statistics."""
import json
import sqlite3
from contextlib import closing
from datetime import date, datetime
from pathlib import Path

import pytest

from sports.new_sports import collect, history, settle

FIX = Path(__file__).parent / "fixtures" / "new_sports_1210" / "cbb.json"


def blank(count=2):
    # Reproduce the shape of 401920802 using the existing public CBB fixture.
    body = json.loads(FIX.read_bytes())
    for team in body["boxscore"]["players"][:count]:
        for group in team["statistics"]:
            for player in group["athletes"]:
                player.update(didNotPlay=True, stats=[])
    return body


@pytest.mark.parametrize("count", [1, 2])
def test_blank_team_never_proves_individual_absence(count):
    assert history.espn_box(blank(count), "cbb", "2026-12-11T04:00:00Z") == []


def test_collect_retries_without_erasing_confirmed_rows(tmp_path, monkeypatch):
    class Clock(datetime):
        @classmethod
        def now(cls, tz):
            return cls(2026, 12, 11, 4, tzinfo=tz)

    monkeypatch.setattr(collect, "datetime", Clock)
    event = blank()["header"]["competitions"][0]["id"]
    path = tmp_path / "cbb" / "history.db"

    class Source:
        response = blank()

        def get(self, url):
            if "scoreboard" in url:
                return json.dumps({"events": [{"id": event, "status": {"type": {"completed": True}}}]})
            return json.dumps(self.response)

    source = Source()

    def collect_one():
        return collect.collect("cbb", date(2026, 12, 10), tmp_path, max_details=1, client=source)

    gap = {"event": event, "reason": "completed_event_without_stats"}
    first = collect_one()
    assert first["errors"] == [gap] and first["new_rows"] == 0 and not first.get("verified_events")
    with closing(sqlite3.connect(path)) as db:
        assert db.execute("SELECT player_rows,problem FROM coverage").fetchone() == (0, gap["reason"])
        assert db.execute("SELECT COUNT(*) FROM observations").fetchone()[0] == 0
    source.response = json.loads(FIX.read_bytes())
    full = collect_one()
    assert not full["errors"] and full["verified_events"] == [event]
    rows = settle.event_rows(path, "cbb", "cbb:espn:" + event, "2026-12-11T04:00:00Z")
    assert full["new_rows"] == len(rows) and sum(bool(r["stats"]) for r in rows) > 0
    assert sum(r["context"].get("did_not_play") is True for r in rows) == 11
    source.response = blank()
    assert collect_one()["errors"] == [gap]
    assert settle.event_rows(path, "cbb", "cbb:espn:" + event, "2026-12-11T04:00:00Z") == rows
    source.response = json.loads(FIX.read_bytes())
    assert collect_one()["new_rows"] == 0
    with closing(sqlite3.connect(path)) as db:
        assert db.execute("SELECT player_rows,problem FROM coverage").fetchone() == (len(rows), None)
