"""An isolated league write must not leave the later sources on a stale WAL view."""
import json
import sqlite3

import pytest

from sports import adapters, config, store, worker
from sports.books import sources
from sports.tests.test_store_slow_1109 import NOW, _o


@pytest.fixture
def writers(tmp_path, monkeypatch):
    monkeypatch.setattr(worker, "CONCURRENCY", 1)
    monkeypatch.setenv("SPORTS_INGEST_BUSY_1229", "1")
    monkeypatch.setenv("SPORTS_INGEST_ISOLATE", "1")
    monkeypatch.setenv("SPORTS_OFFERS_ONE_TX_1223", "1")
    monkeypatch.setenv("SPORTS_AUDIT1215_PP_COMPLETE", "1")
    monkeypatch.setattr(worker, "_give_back", lambda: None)
    monkeypatch.setattr(worker, "_check_budget", lambda: None)
    monkeypatch.setattr(worker, "now_utc", lambda: NOW)
    monkeypatch.setattr(worker, "build_resolver", lambda *args: None)
    path = tmp_path / "canonical.db"
    with store.opened(path) as db, store.opened(path) as writer:
        db.execute("PRAGMA busy_timeout=5")
        yield db, writer


def feeds(monkeypatch, *, partial=False):
    requests = []
    def lines(lg):
        requests.append("pp")
        return {"data":[{"id":"pp-now"}], "meta":{"has_more":partial}}
    def pp(*args):
        batch = adapters.Batch(records=[_o("prizepicks", "pp-now", 0, league="nfl")])
        batch.q("offer", "prizepicks", "bad-row", "invalid source")
        return batch
    def ud(*args):
        return adapters.Batch(records=[_o("underdog", "ud-now", 0, league="nfl")])
    def save(db, name):
        requests.append(name)
        return store.put_many(db, [_o(name, name, 0, league="nfl")])
    monkeypatch.setattr(worker.lines, "_fetch_pp", lines)
    monkeypatch.setattr(worker.lines, "_fetch_ud", lambda *a: requests.append("ud") or {})
    monkeypatch.setenv("SPORTS_UD_COMPLETE_1215", "0")
    monkeypatch.setattr(adapters, "pp_offers", pp)
    monkeypatch.setattr(adapters, "ud_offers", ud)
    monkeypatch.setattr(worker, "_read_injuries", lambda db, *a: save(db, "injuries"))
    monkeypatch.setattr(sources, "polymarket_ingest", lambda db, *a: save(db, "polymarket"))
    return requests


@pytest.mark.parametrize("active", [False, True])
def test_failed_quarantine_cannot_poison_following_feeds_and_job_ledger(writers, monkeypatch, active):
    db, other = writers
    requests = feeds(monkeypatch)
    monkeypatch.setenv("SPORTS_INGEST_BUSY_1229", str(int(active)))
    original, attempts = store.quarantine_many, []
    def busy(con, items, *args):
        if items:
            if not attempts:
                other.execute("INSERT INTO meta VALUES('writer','held')")
            attempts.append(db.execute("PRAGMA busy_timeout").fetchone()[0])
        return original(con, items, *args)
    monkeypatch.setattr(store, "quarantine_many", busy)
    read = worker._board_offers
    def finish_competitor(con, league, source, *args):
        rows = read(con, league, source, *args)
        if source == "underdog":
            # A leaked implicit BEGIN pins the just-read board before this commit.
            other.commit()
        return rows
    monkeypatch.setattr(worker, "_board_offers", finish_competitor)
    jobs = worker.Jobs(db, attempts=1)
    def run():
        return jobs.run("isolated", "ingest", lambda _: worker.ingest_league(
            db, "nfl", ("pp", "ud", "injuries", "polymarket")))
    if active:
        result = run()
        assert result["state"] == "done" and jobs._row("isolated")["state"] == "done"
        assert attempts == [5, 0] and not db.in_transaction
    else:
        with pytest.raises(sqlite3.OperationalError) as failed:
            run()
        assert failed.value.sqlite_errorname == "SQLITE_BUSY_SNAPSHOT"
        assert db.in_transaction and attempts == [5]
        db.rollback()
    assert requests == ["pp", "ud", "injuries", "polymarket"]
    outcomes = json.loads((config.DATA_DIR / worker.OUTCOMES).read_text())["nfl"]
    assert outcomes["prizepicks"]["sqlite_errorname"] == "SQLITE_BUSY"
    if active:
        assert outcomes["prizepicks"]["sqlite_stage"] == "quarantine"
    assert bool(outcomes["prizepicks"].get("sqlite_rolled_back")) == active
    for key in ("underdog", "injuries", "polymarket"):
        if active:
            assert outcomes[key]["inserted"] == 1
        else:
            assert outcomes[key]["sqlite_errorname"] == "SQLITE_BUSY_SNAPSHOT"
    # The successfully committed board stayed intact even though quarantine failed.
    assert db.execute("SELECT seen_count FROM records WHERE source_key='pp-now'").fetchone()[0] == 1
    assert db.execute("PRAGMA busy_timeout").fetchone()[0] == 5


@pytest.mark.parametrize("partial", [False, True])
def test_busy_before_first_write_saves_captured_prices_once_and_respects_newer_lines(writers, monkeypatch, partial):
    db, other = writers
    requests = feeds(monkeypatch, partial=partial)
    store.put_many(db, [_o("prizepicks", k, -2, league="nfl") for k in ("gone", "newer")])
    other.execute("BEGIN IMMEDIATE")
    store.put(other, _o("prizepicks", "newer", 1, league="nfl", line=42.5), commit=False)
    original, attempts = store.put_many, []
    def conflicting(con, records, **kw):
        attempts.append((id(records), id(kw.get("then")), con.execute("PRAGMA busy_timeout").fetchone()[0]))
        try:
            return original(con, records, **kw)
        except sqlite3.OperationalError:
            other.commit()
            raise
    monkeypatch.setattr(store, "put_many", conflicting)
    result = worker.ingest_league(db, "nfl", ("pp",))["prizepicks"]
    assert result["sqlite_busy_recovered"] == 1 and result["inserted"] == 1 and result["removed"] == int(not partial)
    saved = json.loads((config.DATA_DIR / worker.OUTCOMES).read_text())["nfl"]["prizepicks"]
    assert saved["sqlite_stage"] == "records" and saved["sqlite_busy_recovered"] == 1
    assert requests == ["pp"] and len(attempts) == 2 and attempts[0][:2] == attempts[1][:2]
    assert [a[2] for a in attempts] == [5, 0] and db.execute("PRAGMA busy_timeout").fetchone()[0] == 5
    assert not db.in_transaction
    prices = {o.offer_id:o for _, o in store.offers(db, league="nfl")}
    assert prices["newer"].line == 42.5 and prices["newer"].availability == "open"
    assert prices["gone"].availability == ("open" if partial else "removed")
    assert prices["pp-now"].observed_at == NOW
    assert db.execute("SELECT seen_count FROM records WHERE source_key='pp-now'").fetchone()[0] == 1
    assert db.execute("SELECT COUNT(*) FROM quarantine").fetchone()[0] == 1


@pytest.mark.parametrize("fault", ["already_wrote", "constraint", "other", "caller", "concurrent"])
def test_no_retry_after_writes_or_for_an_unowned_connection_or_unrelated_error(writers, monkeypatch, fault):
    db, _ = writers
    if fault == "caller":
        db.execute("INSERT INTO meta VALUES('prior','pending')")
    if fault == "concurrent":
        monkeypatch.setattr(worker, "CONCURRENCY", 2)
    seen, out = [], {"league":"nba"}
    def failed(con):
        seen.append(True)
        if fault in ("already_wrote", "concurrent"):
            con.execute("INSERT INTO meta VALUES('partial','pending')")
        if fault == "constraint":
            raise sqlite3.IntegrityError("bad record")
        exc = sqlite3.OperationalError("database is locked")
        exc.sqlite_errorcode = sqlite3.SQLITE_IOERR if fault == "other" else sqlite3.SQLITE_BUSY
        raise exc
    worker._source(out, "unit", lambda: worker._capture_write(db, "nba", {}, failed), con=db)
    assert seen == [True] and out["unit"]["unexpected"]
    assert db.in_transaction == (fault in ("caller", "concurrent"))
    if fault == "caller":
        assert db.execute("SELECT v FROM meta WHERE k='prior'").fetchone()[0] == "pending"
    if fault == "already_wrote":
        assert not db.execute("SELECT v FROM meta WHERE k='partial'").fetchone()
