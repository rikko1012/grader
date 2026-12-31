"""Cold calls retain the full public record's exclusions across all books."""
from datetime import timedelta
import json
import sqlite3
import threading

import pytest

import archive_cs2 as calls
import learning
from tests.test_archive_1220 import _iso, _settled, picklog_db  # noqa: F401
from tests.test_cs2_calls_cold_1231 import T0, busy, ready, request_calls, slate, verify  # noqa: F401


def test_pending_link_during_boot_is_not_a_completed_empty_sample(slate, request_calls):
    srv, _, ids = slate
    srv.WARM_START = {"finished": False}
    code, doc, _ = request_calls(defer="1", player_id=None)
    assert code == 202 and doc["pending"] and "calls" not in doc
    assert request_calls(player_id=None)[1]["available"] is False
    assert request_calls(defer="1", prop="unsupported")[1]["available"] is False
    srv.WARM_START["finished"] = True
    assert request_calls(defer="1", player_id=None)[1]["available"] is False
    verify(ready(request_calls), ids)


def _publish(export):
    with sqlite3.connect(learning.DB_PATH) as db:
        db.execute("UPDATE meta SET v=? WHERE k='p1_units'", (json.dumps(export),))
    db.close()


def test_scoped_answers_equal_full_index_without_relying_on_pick_keys(slate, request_calls, monkeypatch):
    srv, board, ids = slate
    record = calls._load_export(srv)
    with sqlite3.connect(srv.picklog.DB) as db:
        # No canonical key anywhere on the requested player's valid calls.
        db.execute("UPDATE picks SET key=NULL WHERE player_id=4040")
        extra = [_settled(db, i, pid=4040 + i % 4, nick=board["nick"], book="underdog",
                          scope="1" if i < 500 else "12" if i < 800 else "123") for i in range(1000)]
    db.close()
    # The Map 1 gate depends on other markets. Separate the colliding IDs
    # and cross-book unit by two SQL batches. Includes a bookless push.
    record["rows"][11:11] = extra
    _publish(record)
    full = calls.build_index(record, srv.picklog._read_db)
    assert any(c.scope == "1" and c.stat == "hs" for c in full["4040"])
    expected = {}
    for prop in ("hs", "kills"):
        for scope in ("12", "1", "123"):
            for book in ("underdog", "prizepicks"):
                expected[prop, scope, book] = calls.calls_doc(srv, dict(board, prop=prop, scope=scope, book=book),
                                                               now=T0.timestamp())
    calls.reset()
    query, selected = calls._meta_for, []

    def capture(con, fids):
        selected.extend(fids)
        return query(con, fids)
    monkeypatch.setattr(calls, "_meta_for", capture)
    first = ready(request_calls)
    verify(first, ids)
    assert selected and not set(selected).intersection(r["forecast_id"] for r in extra)
    for (prop, scope, book), doc in expected.items():
        assert ready(request_calls, prop=prop, scope=scope, book=book) == doc
    assert len(set(selected)) == len(selected)
    # Complete views for every prior market still exist; the unscoped
    # synchronous API must never receive only the last member market.
    before = list(selected)
    assert ready(request_calls) == first and before == selected
    assert calls.p1_index(srv)["by_id"] == full


def test_pending_other_market_cannot_receive_a_false_zero(slate, request_calls, monkeypatch):
    _, _, ids = slate
    entered, release = threading.Event(), threading.Event()
    original = calls._meta_for

    def hold(*args):
        entered.set()
        assert release.wait(5)
        return original(*args)

    monkeypatch.setattr(calls, "_meta_for", hold)
    try:
        assert request_calls(defer="1")[0] == 202 and entered.is_set()
        code, reply, _ = request_calls(defer="1", prop="kills")
        assert code == 202 and reply.get("pending") and "calls" not in reply
    finally:
        release.set()
    verify(ready(request_calls), ids)
    assert ready(request_calls, prop="kills")["total"] == 0


@pytest.mark.parametrize("during_read", [False, True])
def test_new_market_cannot_extend_old_publication_after_failure(slate, request_calls, monkeypatch, during_read):
    srv, _, ids = slate
    verify(ready(request_calls), ids)
    record = calls._load_export(srv)
    watch = T0 + timedelta(minutes=1)
    record["at"] = _iso(watch)
    record["rows"] = record["rows"][1:]
    if not during_read:
        _publish(record)
    with monkeypatch.context() as mp:
        def fault(*args):
            if during_read:
                _publish(record)
            raise sqlite3.OperationalError("interrupted")
        mp.setattr(calls, "_load_export", fault)
        busy(request_calls(prop="kills"))
        busy(request_calls())
    new = ready(request_calls)
    assert new["as_of"] == _iso(watch) and [c["forecast_id"] for c in new["calls"]] == ids[1:]


def test_cold_read_longer_than_check_period_uses_final_version_probe(slate, request_calls, monkeypatch):
    _, _, ids = slate
    elapsed, probes = [0.], []
    monkeypatch.setattr(calls.time, "monotonic", lambda: elapsed[0])
    monkeypatch.setattr(calls.time, "time", lambda: T0.timestamp() + elapsed[0])
    start, release = threading.Event(), threading.Event()
    key, meta = calls._export_key, calls._meta_for

    def delayed(*args):
        start.set()
        assert release.wait(5)
        return meta(*args)

    def probe(*args):
        probes.append(elapsed[0])
        return key(*args) if len(probes) <= 2 else None

    monkeypatch.setattr(calls, "_meta_for", delayed)
    monkeypatch.setattr(calls, "_export_key", probe)
    try:
        assert request_calls(defer="1")[0] == 202 and start.wait(2)
        done = calls._FLIGHT["event"]
        elapsed[0] = calls.CALLS_CHECK_S + 11
    finally:
        release.set()
    assert done.wait(2)
    status, doc, _ = request_calls(defer="1")
    assert status == 200
    verify(doc, ids)
    assert probes == [0., elapsed[0]]
    elapsed[0] += calls.CALLS_CHECK_S
    busy(request_calls(defer="1"))
    assert len(probes) == 3
