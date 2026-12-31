"""Verify a cold disk can finish the exact small read off the interactive card path."""
import copy
import sqlite3
import threading
from contextlib import closing
from types import SimpleNamespace

import pytest

import cs2_peer_recheck as cache
import cs2_peer_legacy as legacy
import research_cs2 as R
import research_focus as F
import smoke_ns
from tests.test_cs2_peer_legacy_1231 import case, insert  # noqa: F401
from tests.test_matchup_board_pair_1231 import GAME, PICK


@pytest.fixture
def active(case, monkeypatch):
    case.save()
    case.data["series"][:0] = [copy.deepcopy(GAME), dict(GAME, id=124, player_id=33, player="Other")]
    with closing(sqlite3.connect(case.path)) as db:
        db.execute("CREATE INDEX picks_match ON picks(match_slug)")
        insert(db, "picks", dict(PICK, opponent="Inner Circle"))
        db.commit()
    monkeypatch.setenv("SCOUT_CS2_PEER_IO_1231", "1")
    monkeypatch.setenv("SCOUT_CS2_PEER_RECHECK_1231", "1")
    monkeypatch.setattr(cache, "_RECENT", {})
    monkeypatch.setattr(cache, "_ACTIVE", None)
    monkeypatch.setattr(R, "prices", lambda: {})
    monkeypatch.setattr(R, "opponent_rows", lambda name: case.data)
    return case


def key(c):
    return cache.identity(c.x["opp_name"], c.x, c.data, "2026-12-05")


def view(c):
    doc = F._peer_doc(None, object(), c.x)
    data = F._public(doc, "cs2", "similar", {})["data"]
    assert len(data["rows"]) == 3
    assert all(not set(r).intersection({"id", "player_id", "result_json", "team_id", "actual_maps"})
               for r in data["rows"])
    return [r["line"] for r in data["rows"] if r.get("line") is not None], data.get("archive_pending", False)


@pytest.mark.parametrize("both", [False, True])
def test_real_receipts_return_once_without_blocking_or_leaking(active, monkeypatch, both):
    start, allow = threading.Event(), threading.Event()
    original = F._picks
    jobs = []
    calls = []

    def rows(ids, **kw):
        calls.append(kw)
        if "recheck_until" in kw:
            jobs.append(threading.current_thread())
            start.set()
            assert allow.wait(8)
        elif both:
            raise sqlite3.OperationalError("read timed out")
        return original(ids, **kw)

    restore = legacy.restore

    def old(*args, **kw):
        if not kw.get("recheck"):
            return {}, True
        return restore(*args, **kw)

    monkeypatch.setattr(F, "_picks", rows)
    monkeypatch.setattr(legacy, "restore", old)
    try:
        early = view(active)
        assert start.wait(4)
        assert early == ([] if both else [12.5], True)
        for _ in range(8):
            assert view(active) == early
        assert len(calls) == 2
        assert jobs[0].daemon
        other = cache.identity("Different", active.x, active.data, "2026-12-05")
        cache.submit(other, {}, F._peer_evidence)
        assert cache.lookup(other) is None
    finally:
        allow.set()
        for j in jobs:
            j.join(3)
    assert cache._ACTIVE is None
    assert view(active) == ([12.5, 16.5], False)
    assert len(calls) == 2
    values = cache.lookup(key(active))[0].values()
    assert all(not set(v).intersection({"id", "player_id", "actual_maps", "result", "status", "test"}) for v in values)


@pytest.mark.parametrize("change", ["stat", "scope", "opponent", "score", "player", "team",
                                    "legacy", "flag", "smoke", "db", "too_many", "single", "large"])
def test_no_cross_talk_or_disabled_reuse(active, monkeypatch, change):
    old = key(active)
    cache._RECENT[old] = (float("inf"), {}, False)
    g = active.data["series"][0]
    if change == "stat":
        active.x["prop"] = "kills"
    if change == "scope":
        active.x["scope"] = "1"
    if change == "opponent":
        active.x["opp_name"] = "Other"
    if change == "score":
        g["maps"][0][5] += 1
    if change == "player":
        g["player_id"] += 2
    if change == "team":
        active.data["team_id"] += 1
    if change == "legacy":
        monkeypatch.setenv("SCOUT_CS2_LEGACY_1231", "0")
    if change == "flag":
        monkeypatch.setenv("SCOUT_CS2_PEER_RECHECK_1231", "0")
    if change == "db":
        import picklog
        monkeypatch.setattr(picklog, "DB", active.index)
    if change == "too_many":
        active.data["series"].extend(dict(GAME, id=i+1000) for i in range(10))
    if change == "single":
        del active.data["series"][1]
    if change == "large":
        g["player"] = "X" * (130 * 1024)
    with smoke_ns.scope("test" if change == "smoke" else None):
        current = key(active)
        assert current != old and cache.lookup(current) is None
        if change in {"too_many", "single", "large", "flag"}:
            assert current is None


@pytest.mark.parametrize("fault", ["timeout", "changed", "changed_pending", "exception", "empty",
                                   "oversize", "late", "deadline", "no_thread"])
def test_guard_no_downgrade_and_cleanup(active, monkeypatch, fault):
    token, tick, work = key(active), [0.], []
    initial = {("123", "ace"): PICK}
    monkeypatch.setattr(cache, "time", SimpleNamespace(monotonic=lambda: tick[0]))

    def read(R, x, data, started, *, until):
        assert x == active.x and data == active.data
        assert until == 8.0 and started == 0.
        if fault == "exception":
            raise sqlite3.OperationalError("interrupted")
        if fault.startswith("changed"):
            return {("123", "ace"): dict(PICK, line=1)}, fault == "changed_pending"
        if fault == "empty":
            return {}, False
        if fault == "oversize":
            return {("1", "big"): dict(PICK, player="a"*100000), **initial}, False
        if fault == "late":
            tick[0] = 8.1
            return initial, False
        return {}, True

    def launch(**kw):
        if fault == "no_thread":
            raise RuntimeError("thread refused")
        work.append(lambda: kw["target"](*kw["args"]))
        return SimpleNamespace(start=lambda: None)

    monkeypatch.setattr(cache, "threading", SimpleNamespace(Thread=launch))
    cache.submit(token, initial, read)
    if fault == "no_thread":
        assert cache._ACTIVE is None and cache.lookup(token) is None
        return
    if fault == "deadline":
        tick[0] = 9.
    work[0]()
    assert cache._ACTIVE is None
    if fault in {"late", "deadline", "changed", "changed_pending", "empty"}:
        assert cache.lookup(token) is None
        return
    assert cache.lookup(token) == (cache._public(initial), True)
    assert view(active) == ([12.5], True)
    cache.submit(token, initial, read)
    assert len(work) == 1
    tick[0] += 4
    assert cache.lookup(token) is None


@pytest.mark.parametrize("why", ["scope", "players", "expired", "cpu", "rows"])
def test_recheck_disk_caps(active, monkeypatch, why):
    ids, players, end = {123, 124}, {32, 33}, F.time.monotonic() + 6
    if why == "scope":
        ids = {123}
    if why == "players":
        players = {32}
    if why == "expired":
        end = 0
    if why == "cpu":
        clock = iter([0, 1])
        monkeypatch.setattr(F, "thread_time", lambda: next(clock, 1))
    if why == "rows":
        with closing(sqlite3.connect(active.path)) as db:
            for i in range(201):
                insert(db, "picks", dict(PICK, id=i+100))
            db.commit()
    with pytest.raises(sqlite3.OperationalError):
        F._picks(ids, market=("hs", "12"), player_ids=players, recheck_until=end)


@pytest.mark.parametrize("wal", [False, True])
def test_recheck_survives_other_players_committing_during_and_after_read(active, monkeypatch, wal):
    ready, release = threading.Event(), threading.Event()
    jobs = []
    original = F._peer_evidence

    def paused(*args, **kw):
        if "until" not in kw:
            return {}, True
        jobs.append(threading.current_thread())
        facts, pending = original(*args, **kw)
        ready.set()
        assert release.wait(7)
        return facts, pending

    monkeypatch.setattr(F, "_peer_evidence", paused)
    with closing(sqlite3.connect(active.path)) as db:
        if wal:
            assert db.execute("PRAGMA journal_mode=WAL").fetchone()[0] == "wal"
        token = key(active)
        try:
            assert view(active) == ([], True)
            assert ready.wait(5)
            insert(db, "picks", dict(PICK, id=501, player_id=777, player="Other match", match_slug="hltv-777"))
            db.commit()
        finally:
            release.set()
            for job in jobs:
                job.join(2)
        assert cache._ACTIVE is None and key(active) == token
        assert view(active) == ([12.5, 16.5], False)
        db.execute("UPDATE picks SET line=13.5 WHERE id=501")
        db.commit()
        assert view(active) == ([12.5, 16.5], False)
        assert len(jobs) == 1


@pytest.mark.parametrize("wal", [False, True])
def test_same_database_correction_visible_on_receipt_expiry(active, monkeypatch, wal):
    tick = [0.]
    monkeypatch.setattr(cache, "time", SimpleNamespace(monotonic=lambda: tick[0]))
    with closing(sqlite3.connect(active.path)) as db:
        if wal:
            assert db.execute("PRAGMA journal_mode=WAL").fetchone()[0] == "wal"
        token = key(active)
        initial = cache._public({("123", "ace"): PICK})
        cache._finish(token, initial, lambda *a, **kw: (initial, False), 8.)
        assert view(active) == ([12.5], False)
        db.execute("UPDATE picks SET test=1 WHERE id=?", (PICK["id"],))
        db.commit()
        assert key(active) == token
        tick[0] = 25.
        assert cache.lookup(token) is None
        assert view(active) == ([16.5], False)


def test_database_replacement_during_read_discards_receipt(active, monkeypatch):
    token = key(active)
    initial = cache._public({("123", "ace"): PICK})
    monkeypatch.setattr(cache, "_stamp", lambda unused: ("replaced", 0, 88))
    cache._finish(token, initial, lambda *a, **kw: (initial, False), F.time.monotonic()+8)
    assert cache.lookup(token) is None and key(active) != token


def test_different_offer_and_non_operational_read(active, monkeypatch):
    a = key(active)
    active.x["_archive_binding"] = ("some-other-offer",)
    assert a != key(active)

    def denied(*args, **kwargs):
        raise sqlite3.DatabaseError("ledger unavailable")
    monkeypatch.setattr(F, "_picks", denied)
    started = F.time.monotonic()
    assert F._peer_evidence(R, active.x, active.data, started, until=started+8) == ({}, True)


def test_delayed_receipt_never_adds_another_full_cache_lifetime(active, monkeypatch):
    import research_api as api
    import workspace_api as wa
    monkeypatch.setattr(api, "on", lambda: True)
    monkeypatch.setattr(wa, "_sport_q", lambda *args: "cs2")
    monkeypatch.setattr(F, "_anchor_source", lambda *args: (active.x, {}, None))
    monkeypatch.setattr(F, "_tag", lambda *args: {"player": "Ace"})
    seen = []
    def shared(k, fn, **kwargs):
        result = fn()
        seen.append(result[2] if len(result) > 2 else kwargs["ttl"])
        return result[:2]
    h = SimpleNamespace(send=lambda s, b, **kw: (s, b))
    srv = SimpleNamespace(shared=shared, studio_rate_ok=lambda *a, **kw: True)
    q = dict(sport="cs2", tab="similar", id="one", book="underdog", revision="1")
    active.x["_archive_binding"] = ("ws_research_focus", "similar", ("Ace",), None)
    cache._RECENT[key(active)] = (float("inf"), cache._public({("123", "ace"): PICK}), False)
    status, data = F.get_focus(h, srv, q, None, None, None)
    assert status == 200 and b"_rechecked" not in data and b"_archive_binding" not in data
    assert seen == [1]
