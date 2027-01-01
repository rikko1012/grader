"""A collector that crosses midnight cannot treat a historical scoreboard as a fresh active read."""
from contextlib import closing
from datetime import datetime, timedelta, timezone
import sqlite3
from types import SimpleNamespace

import pytest

from sports import adapters, cache, config, espn, store, worker


@pytest.mark.parametrize("rollover,age", [(True, 5400), (False, 300), (False, 301)])
def test_resolver_only_sights_an_active_scoreboard(monkeypatch, rollover, age):
    acquired = datetime(2031, 1, 3, 0, 0, 1, tzinfo=timezone.utc)
    opened = acquired - timedelta(seconds=2 if rollover else 0)
    old, fresh = "2031-01-02T22:00:00Z", "2031-01-03T00:00:01Z"
    page = opened.date() - timedelta(days=1)
    lg = config.league("nba")
    # A moved game can linger on the old page. No current page confirms it here.
    clubs = [{"homeAway": side, "team": {"id": i, "abbreviation": code, "displayName": code}}
             for side, i, code in (("away", "1", "MIN"), ("home", "2", "DEN"))]
    body = {"events": [{"id": "401900101", "date": "2031-01-03T02:00:00Z", "season": {"year": 2031, "type": 2},
                        "competitions": [{"competitors": clubs, "status": {"type": {"state": "pre"}}}]}]}
    calls = []

    def offline(*args, **kwargs):
        calls.append(True)
        raise OSError("offline")

    monkeypatch.setattr(worker, "datetime", SimpleNamespace(now=lambda _: opened))
    monkeypatch.setattr(espn, "datetime", SimpleNamespace(now=lambda _: acquired))
    monkeypatch.setattr(worker, "now_utc", lambda: fresh)
    monkeypatch.setattr(worker, "_espn_teams", lambda *_: [])
    monkeypatch.setattr(worker, "_espn_roster", lambda *_: {})
    monkeypatch.setattr(espn.net, "get_json", offline)
    clock = [acquired.timestamp()]
    monkeypatch.setattr(cache, "time", SimpleNamespace(time=lambda: clock[0]))
    with store.opened(":memory:") as con, closing(sqlite3.connect(":memory:")) as db:
        db.execute("CREATE TABLE kv (bucket TEXT, name TEXT, at REAL, data BLOB, UNIQUE(bucket, name))")
        monkeypatch.setattr(cache, "_con", lambda: db)
        for offset in range(worker.WINDOW_DAYS["nba"] + 2):
            day = page + timedelta(days=offset)
            clock[0] = acquired.timestamp() - (0 if offset else age)
            cache.put("espn:scoreboard", f"nba:{day:%Y%m%d}", {} if offset else body)
        store.put_many(con, adapters.espn_events(body, lg, old).records)
        if rollover:
            assert espn.scoreboard_raw(lg, page) == body  # historical cache really returns the 90-minute answer
        if not rollover and age > 300:
            with pytest.raises(OSError, match="offline"):
                worker.build_resolver(con, lg, old, {})
            assert calls == [True]
        else:
            worker.build_resolver(con, lg, old, {})
            assert not calls
        row = con.execute("SELECT observed_at, last_seen_at FROM records WHERE kind='event'").fetchone()
        assert tuple(row) == (old, fresh if not rollover and age <= 300 else old)
