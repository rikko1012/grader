"""kalshi-key-1231: the owner's key is taken away while the stream's store on the disk is still young. Nothing opens or looks at that store any
more and no price of it is shown. A worker never has the key: the service tells it yes or no. Every name, ticker and key here is made up."""
import json
import os
import subprocess
import sys
from pathlib import Path

import pytest

from sports import config, kalshi_feed as kf, scheduler, service, supplemental_exchanges as se, worker
from sports.tests.test_kalshi_feed_1230 import GAME, joined, store, tick, tickers  # noqa: F401 - store is a fixture

MARK = "_SCOUT_KALSHI_KEYED"
MADE_UP = "made-up-value-that-must-not-travel"


def give_key(mp):
    for k in kf.SECRETS:
        mp.setenv(k, MADE_UP)


@pytest.fixture
def spool(store, monkeypatch):  # noqa: F811
    """A store with young NHL and NBA prices, and a process with neither the key nor the service's word."""
    monkeypatch.delenv(MARK, raising=False)
    monkeypatch.setattr(kf, "_BODY", {"at": 0., "made": b""})
    monkeypatch.setattr(se, "_STREAM", {})
    monkeypatch.setattr(se, "_on", lambda: True)
    monkeypatch.setattr(se.member, "member_on", lambda s: True)
    monkeypatch.setattr(se.member, "_default_root", lambda: store)
    monkeypatch.setattr(se, "_file", lambda p: {"rows": []})
    monkeypatch.setattr(se, "_verified", lambda r, *a: True)
    monkeypatch.setattr(se, "_catalog", lambda sport, n: ({GAME: [("e", "a", "b", "NYK", "BOS")]}, {}))
    monkeypatch.setattr(se, "_quote", lambda m, parent, game, people, series, seen: {"source_id": m["ticker"], "seen": seen, "expires": seen + 900})
    now = None
    for series in ("KXNHLPTS", "KXNBAPTS"):
        f, _, now = joined(now, n=2, series=series)
        for t in tickers(series, GAME, 2):
            f.message(tick(t))
        f.flush()
    return now.t


def untouched(mp):
    """The way to the store itself: every reader, and every stat of it, goes through _path()."""
    mp.setattr(kf, "_path", lambda: pytest.fail("the store was looked at"))


def prices(now):
    return [r["source_id"] for r in se.offers("nhl", now) if r.get("price_only")]


def test_with_the_key_the_prices_are_shown(spool, monkeypatch):
    give_key(monkeypatch)
    assert sorted(prices(spool)) == sorted(tickers("KXNHLPTS", GAME, 2))
    assert kf.status(spool)["state"] == "live" and len(json.loads(kf.live_body(spool))["markets"]) == 2


@pytest.mark.parametrize("left", [(), kf.SECRETS[:1], kf.SECRETS[1:]])
def test_without_the_key_a_young_store_is_not_looked_at(spool, monkeypatch, left):
    for k in left:                                                            # half a key is no key
        monkeypatch.setenv(k, MADE_UP)
    untouched(monkeypatch)
    assert prices(spool) == []
    assert kf.read(("nba", "nhl"), spool) == ("off", []) and kf.closed(spool) == {}
    assert kf.status(spool) == {"on": True, "key": False, "grades": False}
    doc = json.loads(kf.live_body(spool))
    assert (doc["state"], doc["markets"], doc["closed"]) == ("off", [], {})


def test_what_was_read_with_the_key_is_not_shown_after_it(spool, monkeypatch):
    with monkeypatch.context() as c:
        give_key(c)
        assert prices(spool) and json.loads(kf.live_body(spool))["markets"]
    untouched(monkeypatch)
    assert prices(spool + 1) == [] and json.loads(kf.live_body(spool + 1))["markets"] == []


def test_the_letter_switch_reads_nothing_without_the_key_either(spool, monkeypatch):
    monkeypatch.setenv("SPORTS_KALSHI_FEED_GRADES", "1")
    untouched(monkeypatch)
    assert worker._store_stream(None, config.league("nba"), None) is None and prices(spool) == []


def as_worker(mp, spec=None):
    """This process takes on what a job's process would get."""
    env = scheduler._child_env(spec or {"argv": ["x"]})
    assert not set(kf.SECRETS) & set(env) and MADE_UP not in json.dumps(env)
    for k in (*kf.SECRETS, MARK):
        mp.delenv(k, raising=False)
    if MARK in env:
        mp.setenv(MARK, env[MARK])
    return env


def test_a_worker_without_the_key_reads_on_the_services_yes(spool, monkeypatch):
    give_key(monkeypatch)
    with_key = se.offers("nhl", spool)
    env = as_worker(monkeypatch)
    monkeypatch.setattr(se, "_STREAM", {})
    assert env[MARK] == "1" and with_key and se.offers("nhl", spool) == with_key
    assert kf.read(("nba",), spool)[0] == "live" and kf.has_key() is False
    assert scheduler._child_env({"argv": ["x"]})[MARK] == "1"                 # a worker's own child hears the same


def test_the_service_decides_not_the_jobs_own_list(spool, monkeypatch):
    env = as_worker(monkeypatch, {"argv": ["x"], "env": {MARK: "1"}})
    assert env[MARK] == "0"
    untouched(monkeypatch)
    assert prices(spool) == [] and kf.read(("nba",), spool) == ("off", [])
    give_key(monkeypatch)
    assert scheduler._child_env({"argv": ["x"], "env": {MARK: "0"}})[MARK] == "1"


@pytest.mark.parametrize("said", ["", "0", "true", "1 ", "yes"])
def test_only_a_plain_1_is_a_yes(spool, monkeypatch, said):
    monkeypatch.setenv(MARK, said)
    untouched(monkeypatch)
    assert prices(spool) == []


def test_the_word_starts_no_stream_and_the_service_does_not_believe_it(spool, monkeypatch):
    monkeypatch.setenv(MARK, "1")
    monkeypatch.setattr(kf, "supervise", lambda *a, **k: pytest.fail("started"))
    service.start_kalshi_feed()
    assert kf.main() == 0 and service._kalshi_keyed() is False and MARK not in kf.child_env({MARK: "1"})

    monkeypatch.setattr(service, "Server", lambda at: type("S", (), {"server_address": at})())
    for name in ("supervise", "tune_allocator"):
        monkeypatch.setattr(service, name, lambda *a: None)
    monkeypatch.setattr(service.service_life, "boot", lambda v: None)
    monkeypatch.setattr(service, "_watchdog", lambda srv: None)
    monkeypatch.setattr("signal.signal", lambda *a: None)
    service.serve("127.0.0.1", 1)
    assert MARK not in os.environ                                             # it came from outside: the service goes by the key alone
    untouched(monkeypatch)
    assert prices(spool) == []


def test_real_child_processes(store, monkeypatch):  # noqa: F811
    """The scheduler's own spawn, with the key in the service, then without it."""
    f, _, _ = joined(n=2)
    for t in tickers("KXNBAPTS", GAME, 2):
        f.message(tick(t))
    f.flush()
    monkeypatch.delenv(MARK, raising=False)
    root = str(Path(__file__).resolve().parents[2])
    code = ("import json, os; from sports import kalshi_feed as kf; state, rows = kf.read(('nba',)); "
            "json.dump([state, len(rows), kf.has_key(), any(k in os.environ for k in kf.SECRETS)], open(os.environ['OUT'], 'w'))")

    def ask(name):
        out = store / name
        p = scheduler.spawn({"argv": [sys.executable, "-c", code], "env": {"SPORTS_DATA_DIR": str(store), "OUT": str(out), "PYTHONPATH": root}})
        try:
            assert p.wait(120) == 0
        except subprocess.TimeoutExpired:
            p.kill()
            raise
        return json.loads(out.read_text())
    assert ask("no.json") == ["off", 0, False, False]
    give_key(monkeypatch)
    f.message(tick(tickers("KXNBAPTS", GAME, 1)[0]))
    f.flush()
    assert ask("yes.json") == ["live", 2, False, False]


def test_the_feed_letter_switch_is_on_only_at_exactly_1():
    """Moved here from tests/test_kalshi_default_off_1231.py: a test of the web side may not import the sports package."""
    for value in (None, "", "0", "true", "on", "1 ", "1"):
        assert kf.grades_on({} if value is None else {"SPORTS_KALSHI_FEED_GRADES": value}) is (value == "1"), value
