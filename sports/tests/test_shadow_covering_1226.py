"""Observed shadow readers must match the registered model's population at the exact cutoff."""
from contextlib import closing
from datetime import timedelta
import json
import sqlite3

import pytest

from sports.new_sports import forecast, shadow_population as sp, source_archive, store
from sports.tests.test_cbb_forecast_refresh_1215 import tracing
from sports.tests.test_new_sports_forecast_1211 import AT, goalie, ident, offer, vmap
from sports.tests.test_new_sports_shadow_1211 import NOW, game, iso

SPORTS = ("nhl", "cfb", "valorant")


def history(root, sport):
    path = root / sport / "history.db"
    rows = [game(f"p{p}", i, pts=p + i, sport=sport) for i in range(5) for p in range(9)]
    store.append(path, rows[::-1])
    return path


@pytest.mark.parametrize("sport", SPORTS)
@pytest.mark.parametrize("limit", [1, 23, 60000])
def test_ties_corrections_availability_and_scope(tmp_path, monkeypatch, sport, limit):
    for mod in (forecast, sp):
        monkeypatch.setattr(mod, "POPULATION_LIMIT", limit)
    monkeypatch.setenv("SPORTS_SHADOW_INDEX_READ", "1")
    path = history(tmp_path, sport)
    # The newest revision arrives late. A start moved outside the window
    # must also leave the preceding available observation in the population.
    rows = [game("p0", 0, sport=sport, pts=n) for n in (91, 92, 93)]
    rows.append(game("p1", 0, sport=sport, start=NOW-timedelta(days=401)))
    for r in rows:
        r.update(observed_at=AT, known_at=AT)
    store.append(path, [dict(rows[0], scope="map1"), game("p0", 0), *rows])
    with closing(sqlite3.connect(path)) as db, db:
        db.execute("CREATE TABLE import_availability(revision TEXT PRIMARY KEY, imported_at TEXT NOT NULL)")
        db.execute("INSERT INTO import_availability SELECT revision,observed FROM observations WHERE rowid%4=0")
        db.execute("INSERT OR REPLACE INTO import_availability SELECT revision,? FROM observations"
                   " ORDER BY rowid DESC LIMIT 1 OFFSET 1", (iso(NOW+timedelta(seconds=1)),))
    for dt in (-1, 0, 1):
        at = iso(NOW+timedelta(seconds=dt))
        expected = forecast.population_rows(path, sport, at)
        with tracing(monkeypatch) as sql:
            keys = sp.population_keys(path, sport, at)
        assert keys == [(r["_revision"], r.get("imported_at")) for r in expected]
        assert sp.stream_rows(path, sport, at) == expected
        with closing(sqlite3.connect(path)) as db:
            plans = [r[3] for q in sql if "FROM observations" in q
                     for r in db.execute("EXPLAIN QUERY PLAN " + q) if "observations" in r[3]]
            assert plans and all("COVERING INDEX" in s for s in plans)
        if limit == 60000 and dt >= 0:
            assert len(keys) == 46
            assert any(r["stats"]["pts"] == 92 + dt and r["scope"] == "full_game" for r in expected)


@pytest.mark.parametrize("reason", ["missing", "cap", "disabled", "replay", "archive"])
def test_reference_fallback(tmp_path, monkeypatch, reason):
    path = history(tmp_path, "nhl")
    mode = "replay_event_start" if reason == "replay" else "observed"
    expected = forecast.population_rows(path, "nhl", AT, mode=mode)
    if reason == "missing":
        with closing(sqlite3.connect(path)) as db, db:
            db.execute("DROP INDEX revision_latest")
    elif reason == "cap":
        monkeypatch.setattr(sp, "SLATE_KEYS_MAX", 3)
    elif reason == "disabled":
        monkeypatch.setenv("SPORTS_SHADOW_INDEX_READ", "0")
    elif reason == "archive":
        status = source_archive.rotate(path.parent, "history", now=NOW+timedelta(days=450),
                                       max_rows=16, reserve_bytes=0)
        assert status["status"] == "archived"
    with tracing(monkeypatch) as sql:
        assert sp.stream_rows(path, "nhl", AT, mode=mode) == expected
    if reason == "archive":
        # The archive's pinned merge rebuilds the live store's indexes.
        assert any("INDEXED BY player_history" in q for q in sql)
    else:
        assert any("ROW_NUMBER" in q for q in sql)
    if reason in ("disabled", "replay"):
        assert not any("INDEXED BY player_history" in q for q in sql)


def test_cannot_return_partial_history_on_read_timeout(tmp_path, monkeypatch):
    path = history(tmp_path, "nhl")
    with monkeypatch.context() as patch:
        ticks = iter((1, 2, 3, 4))
        patch.setattr(sp.time, "monotonic", lambda: next(ticks, 5))
        with pytest.raises(sp.ReadBudget):
            sp.stream_rows(path, "nhl", AT, deadline=3)
    assert sp.stream_rows(path, "nhl", AT) == forecast.population_rows(path, "nhl", AT)


@pytest.mark.parametrize("sport", ["nhl", "valorant"])
def test_forecast_cold_and_seeded_bytes_identical(tmp_path, sport):
    if sport == "nhl":
        games = [goalie(f"g{j}", i) for j in range(12) for i in range(6)]
        games += [goalie("me", i, 30, 28) for i in range(10)]
        quote, identity = offer("saves", 26.5, sport), ident("me", sport, source="nhl")
    else:
        games = [vmap(f"q{j}", f"{j}-{i}", p, 15, i=i) for j in range(12) for i in range(4) for p in (1, 2)]
        games += [vmap("me", f"m{i}", p, 18, i=i) for i in range(5) for p in (1, 2)]
        quote, identity = offer("kills", 32.5, sport, "maps1_2"), ident("me", sport, source="vlr")
    store.append(tmp_path / sport / "history.db", games)

    def output():
        doc = forecast.forecast_from_history(tmp_path, quote, identity, forecast_at=AT)
        assert doc["status"] == "ok"
        return json.dumps(doc, sort_keys=True)

    reference = output()
    forecast._POP_CACHE.clear()
    for loads in (1, 0):
        run = sp.RunPopulations(tmp_path, AT)
        run.warm(sport)
        assert output() == reference
        run.finish(sport)
        assert run.stats[sport]["loads"] == loads
        if not loads:
            assert run.stats[sport]["cache"] == "hit" and run.stats[sport]["priors_seeded"] > 0
