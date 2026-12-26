"""A short worker pass must not replay the same relay event forever."""
from datetime import timedelta
from types import SimpleNamespace

import pytest

from sports.books import hardrock_relay as relay, store, worker
from sports.tests.test_hardrock_1209 import NOW, game, hr
from sports.tests.test_hardrock_nba_1221 import capture, sample


@pytest.fixture
def db(tmp_path, monkeypatch):
    monkeypatch.setenv("SPORTS_HARDROCK_RELAY", "1")
    monkeypatch.setenv("SPORTS_HARDROCK_NBA", "1")
    monkeypatch.delenv("SPORTS_HARDROCK_STATE", raising=False)
    monkeypatch.setattr(relay, "root", lambda: tmp_path / "spool")
    monkeypatch.setattr(relay, "now_utc", lambda: NOW)
    monkeypatch.setattr(hr.net, "get", lambda *a, **kw: pytest.fail("no network"))
    monkeypatch.setattr(worker.canon, "keys_for", lambda lg, n, events, now:
                        {e.provider_event_id: "espn:" + e.provider_event_id for e in events})
    con = store.connect(path=tmp_path / "books.db", dsn="")
    try:
        yield con
    finally:
        con.close()


def upload(league, game_id, at):
    e = dict(sample() if league == "nba" else game(), id=str(game_id))
    relay.flush(relay.decode(capture(e, league, at), now=at))


def read_one(db, league, at):
    lease = SimpleNamespace(budget=worker.TimeBudget(60), until=None, out_of_time=lambda: True, renew=lambda: True)
    info = dict(fetched=0, offers=0, new_quotes=0, removed=0)
    read = []
    worker._league_reads(db, "hardrockbet", hr.HardRock(), [league], at, info,
                         sink=lambda n, lg, eid, rows, full, observed: read.append((eid, observed)), lease=lease)
    assert info["fetched"] == 1 and info["time_skipped"][league] == "time budget"
    return read[0]


@pytest.mark.parametrize("league", ["nba", "nfl"])
def test_continuously_revised_first_event_cannot_starve_other_games(db, league):
    for i in (1, 2, 3):
        upload(league, i, NOW)
    checks = [read_one(db, league, NOW)]
    for step in (1, 2, 3):
        at = NOW + timedelta(seconds=step * 30)
        upload(league, 1, at)
        checks.append(read_one(db, league, at))
    assert checks == [("espn:1", store.iso(NOW)), ("espn:2", store.iso(NOW)), ("espn:3", store.iso(NOW)),
                      ("espn:1", store.iso(NOW + timedelta(seconds=90)))]
    assert not list(relay.read_batches(db, league, NOW + timedelta(seconds=691)))


def test_fresh_update_precedes_older_unmodified_games_and_preserves_source_time(db):
    for i in (1, 2, 3):
        observed = NOW + timedelta(seconds=i, microseconds=787777)
        upload("nfl", i, observed)
        assert read_one(db, "nfl", observed) == ("espn:" + str(i), store.iso(observed))
    latest = NOW + timedelta(minutes=2)
    upload("nfl", 3, latest)
    assert read_one(db, "nfl", latest + timedelta(seconds=12)) == ("espn:3", store.iso(latest))
    assert len(list(relay.read_batches(db, "nfl", latest + timedelta(seconds=12)))) == 3


def test_not_yet_served_game_beyond_batch_limit_gets_next_turn(db):
    for game_id in range(100, 141):
        upload("nba", game_id, NOW)
    first = list(relay.read_batches(db, "nba", NOW))
    assert len(first) == 40
    assert [g.events[0].provider_event_id for g in first] == list(map(str, range(100, 140)))
    for g in first:
        store.record_events(db, "hardrockbet", "nba", g.events, {}, now=NOW)
    upload("nba", 100, NOW + timedelta(seconds=1))
    second = list(relay.read_batches(db, "nba", NOW + timedelta(seconds=1)))
    assert len(second) == 40
    assert [g.events[0].provider_event_id for g in second[:2]] == ["140", "100"]
