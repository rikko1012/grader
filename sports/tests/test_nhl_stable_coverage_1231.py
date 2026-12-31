"""A repeated completed NHL box keeps its audit time outside the unchanged player store."""
from contextlib import closing
from datetime import date, datetime, timezone
import json
import sqlite3

import pytest

from sports.new_sports import automatic, collect, nhl_sources, source_archive, store

FLAG = "SPORTS_NHL_STABLE_COVERAGE_1231"
REUSE = "SPORTS_NHL_WINDOW_REUSE"
GAME = "2026020647"
DAY = date(2026, 12, 31)


def at(minute):
    return datetime(2026, 12, 31, 2, minute, tzinfo=timezone.utc)


def coverage(path):
    with closing(sqlite3.connect(path.resolve().as_uri()+"?mode=ro", uri=True)) as db:
        return db.execute("SELECT checked_at, player_rows, problem FROM coverage WHERE source_event=?", (GAME,)).fetchone()


@pytest.fixture
def source(tmp_path, monkeypatch):
    class Local:
        def get(self, url):
            if "/score/" in url:
                return json.dumps(dict(games=[dict(id=int(GAME), gameState=self.state)]))
            if "/goalie/summary?" in url:
                return json.dumps(dict(total=1, data=[dict(gameId=GAME, playerId=2, gamesStarted=self.starter)]))
            assert url.endswith("/"+GAME+"/boxscore")
            return json.dumps(self.body)

    client = Local()
    client.state, client.starter = "FINAL", 1
    client.body = dict(id=int(GAME), gameState="OFF", startTimeUTC="2026-12-31T00:00:00Z",
                       homeTeam=dict(id=1), awayTeam=dict(id=2), playerByGameStats=dict(homeTeam=dict(
                           forwards=[dict(playerId=1, position="C", toi="14:00", sog=3)],
                           goalies=[dict(playerId=2, position="G", toi="60:00", saves=24)])))

    def run(minute, scheduled=False):
        class Clock(datetime):
            @classmethod
            def now(cls, tz):
                return at(minute)
        monkeypatch.setattr(collect, "datetime", Clock)
        if scheduled:
            def read(*args, **kw):
                return collect.collect(*args, **kw, client=client)
            return automatic.tick(tmp_path, sport="nhl", kind="recent", now=at(minute).timestamp(), collector=read)
        return collect.collect("nhl", DAY, tmp_path, client=client)

    monkeypatch.setenv(FLAG, "1")
    monkeypatch.setenv(REUSE, "1")
    assert run(0)["new_rows"] == 2
    return tmp_path/"nhl"/"history.db", client, run


@pytest.mark.parametrize("disabled", [None, FLAG, REUSE])
def test_current_report_persists_without_changing_a_pinned_snapshot(source, monkeypatch, disabled):
    path, _, run = source
    if disabled:
        monkeypatch.setenv(disabled, "0")
    with source_archive.history_snapshot(path) as held:
        old = nhl_sources._stamp(path)
        result = run(3, scheduled=True)
        assert held.execute("SELECT checked_at FROM coverage").fetchone()[0] == at(0).isoformat()
        assert (old == nhl_sources._stamp(path)) == (disabled is None)
    assert result["status"] == "collected" and result["verified_events"] == [GAME]
    assert result["new_rows"] == 0 and result["fetched"] == 1 and result["cycle_complete"]
    assert coverage(path) == (at(3 if disabled else 0).isoformat(), 2, None)
    with closing(automatic.connect(path.parent.parent)) as jobs:
        report = json.loads(jobs.execute("SELECT report FROM jobs WHERE sport='nhl' AND kind='recent'").fetchone()[0])
    if disabled:
        assert "unchanged_boxes" not in report
    else:
        assert result["unchanged_boxes"] == report["unchanged_boxes"] == [
            dict(event=GAME, checked_at=at(3).isoformat(), player_rows=2)]


def test_same_count_score_or_goalie_correction_is_always_a_real_update(source):
    path, client, run = source
    skater = client.body["playerByGameStats"]["homeTeam"]["forwards"][0]
    for minute, shots, start in [(1, 4, 1), (2, 3, 1), (3, 3, 0)]:
        skater["sog"], client.starter = shots, start
        old = nhl_sources._stamp(path)
        result = run(minute)
        assert result["new_rows"] == 1 and "unchanged_boxes" not in result
        assert coverage(path) == (at(minute).isoformat(), 2, None) and old != nhl_sources._stamp(path)
        assert store.history(path, "nhl", "nhl:nhl:1")[0]["stats"]["shots_on_goal"] == shots
        assert store.history(path, "nhl", "nhl:nhl:2")[0]["context"]["goalie_started"] is bool(start)


def test_live_fixture_cannot_refresh_a_final_and_missing_boxes_keep_retrying(source):
    path, client, run = source
    client.state = "LIVE"
    assert run(1)["fetched"] == 0 and coverage(path) == (at(0).isoformat(), 2, None)
    client.state = "FINAL"
    # The score index can finalize before the player detail does.
    client.body["gameState"] = "LIVE"
    assert run(2)["errors"] and coverage(path) == (at(2).isoformat(), 0, "completed_event_without_stats")
    client.body["gameState"] = "OFF"
    old = client.body.pop("playerByGameStats")
    for minute in (3, 4):
        result = run(minute)
        assert result["errors"] and "unchanged_boxes" not in result
        assert coverage(path) == (at(minute).isoformat(), 0, "completed_event_without_stats")
    assert not collect.hockey_gaps(path.parent.parent, at(6).timestamp())
    assert collect.hockey_gaps(path.parent.parent, at(7).timestamp())[0][1]["id"] == GAME
    client.body["playerByGameStats"] = old
    result = run(7)
    assert result["new_rows"] == 0 and "unchanged_boxes" not in result
    assert coverage(path) == (at(7).isoformat(), 2, None)
    assert not collect.hockey_gaps(path.parent.parent, at(11).timestamp())


def test_player_count_and_duplicate_rows_cannot_certify_a_repeat(source):
    path, client, run = source
    rows = client.body["playerByGameStats"]["homeTeam"]
    rows.pop("goalies")
    assert "unchanged_boxes" not in run(1) and coverage(path)[1] == 1
    rows["forwards"] *= 2
    for minute in (2, 3):
        assert "unchanged_boxes" not in run(minute)
        assert coverage(path) == (at(minute).isoformat(), 2, None)


@pytest.mark.parametrize("name", ["nhl/splits/history.db", "nhl/other.db", "cbb/history.db", "cfb/history.db"])
def test_nhl_hint_never_suppresses_another_store(tmp_path, name):
    path = tmp_path / name
    store.coverage(path, GAME, at(0).isoformat(), 2)
    assert not store.coverage(path, GAME, at(1).isoformat(), 2, same_nhl_box=True)
    assert coverage(path) == (at(1).isoformat(), 2, None)
