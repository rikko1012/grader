"""A failed canonical write cannot carry a transaction into the next book."""
from contextlib import closing
from datetime import timedelta
import json

import pytest

from sports import config, store, worker
from sports.books import base, bridge, live_prices, providers
from sports.books import store as book_store, worker as book_worker
from sports.tests.test_books_speed_1217 import Feed, NOW, Resolver, _iso, _offers


@pytest.fixture
def books(tmp_path, monkeypatch):
    monkeypatch.delenv("SPORTS_DB_DSN", raising=False)
    monkeypatch.setenv("SPORTS_BOOKS_FAST_WRITE_1217", "1")
    monkeypatch.setenv("SPORTS_INGEST_ISOLATE", "1")
    monkeypatch.setenv("SPORTS_INGEST_BUSY_1229", "1")
    monkeypatch.setenv("SPORTS_LIVE_BOOK_PRICES", "1")
    monkeypatch.setattr(worker, "CONCURRENCY", 2)  # cmd_books is serial even outside the scheduler
    monkeypatch.setattr(worker, "build_resolver", lambda *args: Resolver())
    monkeypatch.setattr(live_prices, "now_utc", lambda: _iso(NOW + timedelta(seconds=20)))
    monkeypatch.setattr(book_worker, "_now", lambda: NOW)
    monkeypatch.setattr(book_worker.canon, "keys_for", lambda *a, **k: {"g1":"espn:1"})
    path = tmp_path / "canonical.db"
    calls = []

    def fetch(name, game):
        calls.append((name, game))
        return base.FetchResult(offers=_offers(name, game, [(1, 23.5)]), requests=1, http_status=200)

    with store.opened(path) as db, store.opened(path) as other:
        db.execute("PRAGMA busy_timeout=5")
        resolver = worker._BookResolvers(db, _iso(NOW))
        def run(name):
            monkeypatch.setattr(providers, "PROVIDERS", {name:Feed(name, ("g1",), fetch)})
            return worker._ingest_books(db, config.league("nba"), resolver_for=resolver, probe=False)
        yield db, other, run, calls, tmp_path / "snapshots" / "nba" / live_prices.FILE


@pytest.mark.parametrize("enabled", [False, True])
def test_book_ledger_advances_once_and_only_committed_prices_publish(books, monkeypatch, enabled):
    db, other, run, calls, price_file = books
    monkeypatch.setenv("SPORTS_INGEST_BUSY_1229", str(int(enabled)))
    convert, save = bridge.to_offers, store.quarantine_many
    def one_bad_line(*args):
        batch = convert(*args)
        if batch.records[0].platform == "fanduel":
            batch.q("offer", "fanduel", "bad", "invalid line")
        return batch
    def blocked(*args, **kw):
        # Competing writer arrives after the successful offer commit.
        other.execute("INSERT INTO meta VALUES('writer','pending')")
        return save(*args, **kw)
    monkeypatch.setattr(bridge, "to_offers", one_bad_line)
    monkeypatch.setattr(store, "quarantine_many", blocked)
    first = run("fanduel")
    assert first["ok"] is False and first["sqlite_errorname"] == "SQLITE_BUSY"
    assert bool(first.get("sqlite_rolled_back")) == enabled
    other.commit()
    assert not price_file.exists()
    assert store.offers(other, platform="fanduel")[0][1].line == 23.5
    with closing(book_store.connect(dsn="")) as local:
        assert book_store.due(local, "fanduel", "nba", "g1")
        assert not book_store.provider_state(local, "fanduel")["cooldown_until"]
    second = run("betrivers")
    assert second["sc1_offers"]["betrivers"]["inserted"] == 1
    assert calls == [("fanduel", "g1"), ("betrivers", "g1")]
    assert store.offers(db, platform="betrivers")[0][1].line == 23.5
    if enabled:
        assert not db.in_transaction
        assert store.offers(other, platform="betrivers")[0][1].line == 23.5
        group, = json.loads(price_file.read_text())["groups"]
        assert group["book"] == "betrivers" and group["complete"] and group["rows"][0][3] == 23.5
    else:
        assert db.in_transaction and not store.offers(other, platform="betrivers")
        assert not price_file.exists()  # Even an uncommitted legacy write stays private.
        db.rollback()


def test_failed_resolver_preflight_releases_only_its_own_work(books, monkeypatch):
    db, other, run, calls, price_file = books
    builds = []
    def fail_preflight(con, lg, at, out):
        builds.append(lg["key"])
        other.execute("INSERT INTO meta VALUES('writer','busy')")
        store.quarantine_many(con, [{"kind":"player", "source":"espn", "reason":"unavailable"}])
    monkeypatch.setattr(worker, "build_resolver", fail_preflight)
    first = run("fanduel")
    assert "OperationalError" in first["resolver_error"]["nba"] and not db.in_transaction
    other.commit()
    assert "OperationalError" in run("betrivers")["resolver_error"]["nba"]
    assert builds == ["nba"] and not calls and not price_file.exists()
    db.execute("INSERT INTO meta VALUES('later','ok')")
    db.commit()
    assert other.execute("SELECT v FROM meta WHERE k='later'").fetchone()[0] == "ok"


def test_caller_transaction_cannot_replace_a_committed_live_price(books):
    db, other, _, _, price_file = books
    sink = bridge.sink(db, lambda lg: Resolver())
    def send(line, seconds):
        sink("betrivers", {"key":"nba"}, "espn:1", _offers("betrivers", "g1", [(1, line)]),
             True, _iso(NOW + timedelta(seconds=seconds)))
    send(20.5, 0)
    original = price_file.read_bytes()
    db.execute("INSERT INTO meta VALUES('caller','uncommitted')")
    send(23.5, 5)
    assert db.in_transaction and price_file.read_bytes() == original
    assert db.execute("SELECT v FROM meta WHERE k='caller'").fetchone()[0] == "uncommitted"
    db.rollback()
    assert store.offers(other, platform="betrivers")[0][1].line == 20.5


@pytest.mark.parametrize("stage", ["resolver", "sink"])
def test_book_errors_leave_an_existing_caller_transaction_untouched(books, monkeypatch, stage):
    db, other, run, calls, price_file = books
    db.execute("INSERT INTO meta VALUES('caller','pending')")
    def fail(*args, **kw):
        raise OSError("local write unavailable")
    if stage == "resolver":
        monkeypatch.setattr(worker, "build_resolver", fail)
    else:
        monkeypatch.setattr(bridge, "store_game", fail)
    result = run("fanduel")
    if stage == "resolver":
        assert "OSError" in result["resolver_error"]["nba"] and not calls
    else:
        assert result["ok"] is False and calls == [("fanduel", "g1")]
    assert db.in_transaction and not price_file.exists()
    assert db.execute("SELECT v FROM meta WHERE k='caller'").fetchone()[0] == "pending"
    assert not other.execute("SELECT v FROM meta WHERE k='caller'").fetchone()
