"""The team resolver may only reuse identities from one successful, unexpired roster."""

from datetime import timedelta

import pytest

from sports import cache, config, net, store, worker
from sports import roster_proof as proof
from sports.contracts import parse_utc
from sports.tests import helpers as h
from sports.tests import test_audit1215_sportsops as ops


@pytest.fixture
def db(monkeypatch):
    monkeypatch.setenv("SPORTS_AUDIT1215_ROSTER", "1")
    con = store.connect()
    try:
        yield con
    finally:
        con.close()


def run(db, monkeypatch, seconds):
    at = (parse_utc(h.T0) + timedelta(seconds=seconds)).strftime("%Y-%m-%dT%H:%M:%SZ")
    monkeypatch.setattr(worker, "now_utc", lambda: at)
    return worker.build_resolver(db, config.league("nba"), at, {})


def held(lg, tid):
    if tid == "18":
        raise net.HttpError(429, "https://site.api.espn.com/x", "", held=True)
    return ops.ROSTERS[tid]


def ny(r, name="Karl-Anthony Towns"):
    return r.player(name, "NY", "nba:espn:1")[0]


def test_new_roster_omission_survives_an_outage(db, monkeypatch):
    ops._resolver_env(monkeypatch, lambda lg, tid: ops.ROSTERS[tid])
    assert ny(run(db, monkeypatch, 0)) == ops.KAT
    new = {"athletes": [{"id": "3934672", "displayName": "Jalen Brunson"}]}
    monkeypatch.setattr(worker, "_espn_roster", lambda lg, tid: new if tid == "18" else ops.ROSTERS[tid])
    assert ny(run(db, monkeypatch, 60)) is None
    monkeypatch.setattr(worker, "_espn_roster", held)
    recovered = run(db, monkeypatch, 120)
    assert ny(recovered) is None
    assert ny(recovered, "Jalen Brunson") == "nba:player:espn:3934672"


@pytest.mark.parametrize(
    "body",
    [
        {"athletes": []},
        {**ops.ROSTERS["18"], "count": 2},
        {**ops.ROSTERS["18"], "pageCount": 2},
        {**ops.ROSTERS["18"], "pagination": {"pageCount": 2}},
        {"athletes": [None]},
        {**ops.ROSTERS["18"], "team": {"id": "2"}},
        {**ops.ROSTERS["18"], "links": {"next": "more"}},
        {"athletes": [{"position": "offense", "items": ops.ROSTERS["18"]["athletes"], "count": 2}]},
        {"athletes": ops.ROSTERS["18"]["athletes"] * 2},
        {"athletes": ops.ROSTERS["18"]["athletes"] + [{"id": "111"}]},
    ],
)
def test_partial_read_does_not_create_or_retain_proof(db, monkeypatch, body):
    ops._resolver_env(monkeypatch, lambda lg, tid: ops.ROSTERS[tid])
    assert ny(run(db, monkeypatch, 0)) == ops.KAT
    monkeypatch.setattr(worker, "_espn_roster", lambda lg, tid: body if tid == "18" else ops.ROSTERS[tid])
    run(db, monkeypatch, 60)
    monkeypatch.setattr(worker, "_espn_roster", held)
    assert ny(run(db, monkeypatch, 120)) is None


@pytest.mark.parametrize("off", [False, True])
def test_real_response_cache_hit_held_refresh_and_hard_expiry(db, monkeypatch, off):
    monkeypatch.setenv("SPORTS_AUDIT1215_ROSTER", "0" if off else "1")
    monkeypatch.setenv("SPORTS_ROSTER_EARLY_1213", "1")
    ops._resolver_env(monkeypatch, worker._espn_roster)
    clock = [parse_utc(h.T0).timestamp()]
    monkeypatch.setattr(cache.time, "time", lambda: clock[0])
    monkeypatch.setattr(worker.net, "get_json", lambda url: ops.ROSTERS[url.split("/")[-2]])
    assert ny(run(db, monkeypatch, 0)) == ops.KAT
    expected = (None, ()) if off else (h.T0, [ops.KAT])
    assert proof.read(h.NY, h.T0) == expected
    monkeypatch.setattr(worker.net, "get_json", lambda url: held(None, url.split("/")[-2]))
    clock[0] += 34000
    assert ny(run(db, monkeypatch, 34000)) == ops.KAT
    assert proof.read(h.NY, h.T0) == expected
    clock[0] += 3000
    assert ny(run(db, monkeypatch, 37000)) == ops.KAT
    assert proof.read(h.NY, h.T0) == expected
    clock[0] += 6201
    assert ny(run(db, monkeypatch, 43201)) is None


def test_missing_proof_never_falls_back_to_open_membership(db, monkeypatch):
    ops._resolver_env(monkeypatch, lambda lg, tid: ops.ROSTERS[tid])
    monkeypatch.setenv("SPORTS_AUDIT1215_ROSTER", "0")
    assert ny(run(db, monkeypatch, 0)) == ops.KAT
    monkeypatch.setenv("SPORTS_AUDIT1215_ROSTER", "1")
    monkeypatch.setattr(worker, "_espn_roster", held)
    assert ny(run(db, monkeypatch, 30)) is None


def test_raw_cache_cannot_contradict_saved_ids(db, monkeypatch):
    ops._resolver_env(monkeypatch, lambda lg, tid: ops.ROSTERS[tid])
    assert ny(run(db, monkeypatch, 0)) == ops.KAT
    cache.put("espn:roster", "nba:18", {"athletes": [{"id": "3934672", "displayName": "Jalen Brunson"}]})
    monkeypatch.setattr(worker, "_espn_roster", held)
    assert ny(run(db, monkeypatch, 30)) is None


def test_nfl_grouped_response_ids():
    body = {
        "team": {"id": "24"},
        "athletes": [{"position": "offense", "items": [{"id": "123", "displayName": "Test Player"}]}],
    }
    assert proof.members(body, "nfl", "24") == ["nfl:player:espn:123"]


def test_game_collector_refresh_replaces_resolver_proof(db, monkeypatch):
    ops._resolver_env(monkeypatch, worker._espn_roster)
    monkeypatch.setattr(worker.net, "get_json", lambda url: ops.ROSTERS[url.split("/")[-2]])
    assert ny(run(db, monkeypatch, 0)) == ops.KAT
    prior = proof.read(h.NY, h.T0)
    assert prior == (h.T0, [ops.KAT])
    # Another consumer of _espn_roster can be first to observe an omission.
    monkeypatch.setattr(
        worker.net,
        "get_json",
        lambda url: {"athletes": [{"id": "3934672", "displayName": "Jalen Brunson"}]},
    )
    cache._con().execute("UPDATE kv SET at=0 WHERE bucket='espn:roster' AND name='nba:18'")
    cache._con().commit()
    worker._espn_roster(config.league("nba"), "18")
    assert proof.read(h.NY, h.T0) == (h.T0, ["nba:player:espn:3934672"])
    monkeypatch.setattr(worker, "_espn_roster", held)
    assert ny(run(db, monkeypatch, 30)) is None
