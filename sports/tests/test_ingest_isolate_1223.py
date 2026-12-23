"""feeds-1223: one source of the collector pass never stops the ones after it (live, December 23 13:47Z to 16:47Z: PrizePicks' NBA list
was read every cycle while Underdog, Polymarket and DraftKings' NBA lines were not read once). Fixture data, no network."""
import gc
import json
import weakref
from contextlib import closing

import pytest

from sports import adapters, config, flags, net, service, store, worker
from sports.books import sources as book_sources
from sports.tests import helpers as h
from sports.tests.conftest import fixture

ALL = ("espn", "pp", "ud", "injuries", "polymarket", "games")


class Body(dict):
    """A dict the test can watch being freed."""


@pytest.fixture
def pass_(monkeypatch):
    calls, bodies = [], []

    def feed(app, name):
        def read(lg):
            calls.append(app)
            gc.collect()
            calls.extend("held" for ref in bodies if ref() is not None)
            body = Body(fixture(name))
            bodies.append(weakref.ref(body))
            return body
        return read
    monkeypatch.delenv("SPORTS_INGEST_ISOLATE", raising=False)
    monkeypatch.setenv("SPORTS_INGEST", "1")
    monkeypatch.setattr(worker, "build_resolver", lambda *a: h.resolver())
    monkeypatch.setattr(worker, "_check_budget", lambda: None)
    monkeypatch.setattr(worker.lines, "_fetch_pp", feed("pp", "pp_nba.json"))
    monkeypatch.setattr(worker.lines, "_fetch_ud", feed("ud", "ud_nba.json"))
    monkeypatch.setattr(worker, "_read_injuries", lambda con, lg: calls.append("injuries") or {"inserted": 0})
    monkeypatch.setattr(book_sources, "polymarket_ingest", lambda *a: calls.append("polymarket") or {"offers": 3})
    monkeypatch.setattr(worker, "_ingest_games", lambda *a: calls.append("games") or {"nba": {}})
    with closing(store.connect()) as con:
        yield con, calls


def _break(monkeypatch, name, error):
    real = getattr(adapters, name)

    def broken(*a, **k):
        raise type(error)(*error.args)                  # a new one: a kept error keeps its frames, and with them the answer
    monkeypatch.setattr(adapters, name, broken)
    return real


@pytest.mark.parametrize("error", [MemoryError(), KeyError("teams"), TypeError("x")])
def test_prizepicks_failing_leaves_every_other_source_read_and_is_asked_once(pass_, monkeypatch, error):
    con, calls = pass_
    _break(monkeypatch, "pp_offers", error)
    out = worker.Jobs(con, sleep=lambda s: None).run("k", "ingest", lambda ctx: worker.ingest_league(con, "nba", ALL))
    assert out["state"] == "done" and calls == ["pp", "ud", "injuries", "polymarket", "games"]
    assert out["result"]["prizepicks"]["error"].startswith(type(error).__name__) and out["result"]["underdog"]["inserted"] > 0


def test_the_switch_brings_the_old_pass_back(pass_, monkeypatch):
    con, calls = pass_
    monkeypatch.setenv("SPORTS_INGEST_ISOLATE", "0")
    _break(monkeypatch, "ud_offers", MemoryError())
    out = worker.Jobs(con, sleep=lambda s: None).run("k", "ingest", lambda ctx: worker.ingest_league(con, "nba", ALL))
    assert out["state"] == "failed" and calls.count("pp") == worker.JOB_ATTEMPTS and "polymarket" not in calls   # the live fault
    assert not (config.DATA_DIR / worker.OUTCOMES).exists()


def test_one_answer_is_free_before_the_next_is_asked_for(pass_):
    con, calls = pass_
    worker.ingest_league(con, "nba", ALL)
    assert calls == ["pp", "ud", "injuries", "polymarket", "games"]              # no "held": the PrizePicks answer was gone


def test_a_missing_line_is_withdrawn_when_the_source_after_a_failed_one_is_read(pass_, monkeypatch):
    con, calls = pass_
    monkeypatch.setattr(worker, "now_utc", lambda: h.T0)
    worker.ingest_league(con, "nba", ("ud",))
    before = [o.offer_id for _, o in worker._board_offers(con, "nba", "underdog", h.T0) if o.availability == "open"]
    empty = dict(fixture("ud_nba.json"), over_under_lines=[])
    monkeypatch.setattr(worker.lines, "_fetch_ud", lambda lg: empty)
    _break(monkeypatch, "pp_offers", MemoryError())
    out = worker.ingest_league(con, "nba", ("pp", "ud"))
    assert before and out["underdog"]["removed"] == len(before)                  # refreshed or removed, never left standing


def test_offers_just_listed_are_not_decoded_again(pass_, monkeypatch):
    con, _ = pass_
    worker.ingest_league(con, "nba", ("ud",))
    at = worker.now_utc()
    rows = worker._board_offers(con, "nba", "underdog", at)
    ids = {o.offer_id for _, o in rows}
    first = sorted(ids)[0]
    decoded, real = [], store._rec
    monkeypatch.setattr(store, "_rec", lambda r: decoded.append(r["source_key"]) or real(r))
    left = worker._board_offers(con, "nba", "underdog", at, ids - {first})
    assert [o.offer_id for _, o in left] == [first] and decoded == [first]


@pytest.mark.parametrize("error", [worker.BudgetExceeded("full"), flags.FlagOff("off")])
def test_a_full_store_or_a_switched_off_collection_still_ends_the_pass(pass_, monkeypatch, error):
    con, calls = pass_
    _break(monkeypatch, "pp_offers", error)
    with pytest.raises(type(error)):
        worker.ingest_league(con, "nba", ALL)
    assert calls == ["pp"]


def test_admin_ops_names_the_source_that_failed(pass_, monkeypatch):
    con, _ = pass_
    monkeypatch.setattr(worker.lines, "_fetch_pp", lambda lg: (_ for _ in ()).throw(net.HttpError(429, "https://x.test/a?key=1", "")))
    _break(monkeypatch, "ud_offers", MemoryError())
    worker.ingest_league(con, "nba", ALL)
    worker._write_outcomes("nfl", {"league": "nfl", "underdog": {"inserted": 1}})
    worker._write_outcomes("nba", {"league": "nba", "kalshi": {"inserted": 2}})   # its own job: the others' entries stay
    doc = service.settle_stages("ingest_sources.json")
    assert doc["nba"]["prizepicks"]["ok"] is False and doc["nba"]["underdog"]["unexpected"] is True
    assert doc["nba"]["polymarket"]["offers"] == 3 and doc["nba"]["games"]["ok"] and doc["nba"]["kalshi"]["inserted"] == 2
    assert set(doc) == {"nba", "nfl"} and doc["nba"]["underdog"]["at"]
    assert len(json.dumps(doc)) < 4000 and "Synthetic" not in json.dumps(doc)
