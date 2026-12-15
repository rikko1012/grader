"""audit-1215 sports ops cluster: one focused test per fixed finding (indices from the 2026-12-15 audit)."""
import pytest

from sports import adapters, config, net, store, worker
from sports.tests import helpers as h

KAT, TATUM = "nba:player:espn:3134907", "nba:player:espn:4065648"
ROSTERS = {"18": {"athletes": [{"id": "3134907", "displayName": "Karl-Anthony Towns"}]},
           "2": {"athletes": [{"id": "4065648", "displayName": "Jayson Tatum"}]}}


@pytest.fixture
def db():
    con = store.connect()
    yield con
    con.close()


# ------------------------------------------------------------------------- #15 failed roster read keeps identities
def _resolver_env(monkeypatch, roster):
    from sports import espn

    def events(body, lg, at, prev):
        b = adapters.Batch()
        b.add(h.event())
        return b
    monkeypatch.setattr(worker, "_espn_teams", lambda lg: h.NBA_TEAMS)
    monkeypatch.setattr(espn, "scoreboard_raw", lambda lg, d: {})
    monkeypatch.setattr(adapters, "espn_events", events)
    monkeypatch.setattr(worker, "_espn_roster", roster)


_GOOD = {}


def _ident_rows(db):
    return db.execute("SELECT COUNT(*) FROM records WHERE kind IN ('player', 'membership')").fetchone()[0]


def _build(db, monkeypatch, fail_with, at="2026-10-23T21:00:00Z"):
    """One good cycle, then a cycle where New York's roster read fails with fail_with -> (resolver, out)."""
    _resolver_env(monkeypatch, lambda lg, tid: ROSTERS[tid])
    worker.build_resolver(db, config.league("nba"), h.T0, {})
    _GOOD['rows'] = _ident_rows(db)

    def failing(lg, tid):
        if tid == "18":
            raise fail_with
        return ROSTERS[tid]
    monkeypatch.setattr(worker, "_espn_roster", failing)
    out = {}
    return worker.build_resolver(db, config.league("nba"), at, out), out


def test_flag_off_a_failed_roster_read_is_exactly_as_before(db, monkeypatch):
    monkeypatch.delenv("SPORTS_AUDIT1215_ROSTER", raising=False)
    res, out = _build(db, monkeypatch, net.HttpError(503, "https://site.api.espn.com/x", ""))
    assert res.player("Karl-Anthony Towns", "NY", "nba:espn:1") == (None, "name not on the roster of the event's team(s)")
    assert res.player("Jayson Tatum", "BOS", "nba:espn:1") == (TATUM, None)
    with pytest.raises(ValueError):                                     # an unreadable 200 still fails the ingest
        _build(db, monkeypatch, ValueError("Expecting value"))


@pytest.mark.parametrize("err", [net.HttpError(503, "https://site.api.espn.com/x", ""), ValueError("Expecting value")])
def test_flag_on_a_failed_roster_read_resolves_from_the_stored_last_good_read(db, monkeypatch, err):
    monkeypatch.setenv("SPORTS_AUDIT1215_ROSTER", "1")
    res, out = _build(db, monkeypatch, err)
    assert res.player("Karl-Anthony Towns", "NY", "nba:espn:1") == (KAT, None)
    assert res.player("Jayson Tatum", "BOS", "nba:espn:1") == (TATUM, None)
    assert _ident_rows(db) == _GOOD['rows']                            # identity only: no record written
    q = db.execute("SELECT COUNT(*) FROM quarantine WHERE reason LIKE 'roster_fetch_failed%'").fetchone()[0]
    assert q >= 1                                                       # the failure is still reported


def test_settlement_skips_an_unreadable_summary_and_reads_the_next_game(db, monkeypatch):
    from sports import espn
    for eid in ("nba:espn:1", "nba:espn:2"):
        store.put(db, h.event(eid=eid, start="2026-10-23T23:00:00Z"))
    seen = []

    def summary(lg, espn_id, refresh=False):
        seen.append(espn_id)
        if espn_id == "1":
            raise ValueError("Expecting value")
        return {"completed": False}, None
    monkeypatch.setattr(espn, "summary_and_raw", summary)
    monkeypatch.setattr(adapters, "espn_box", lambda *a, **k: adapters.Batch())
    worker.settle_league(db, "nba", now="2026-10-24T03:00:00Z")
    assert sorted(seen) == ["1", "2"]
