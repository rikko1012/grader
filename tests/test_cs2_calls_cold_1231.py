"""Underdog maps 1-2 headshots on a cold P1 snapshot, with genuine SQLite joins."""
from concurrent.futures import ThreadPoolExecutor, wait
from datetime import timedelta
import json
import sqlite3
import threading
import time
from types import SimpleNamespace

import pytest

import archive_cs2 as calls
import archive_api as api
from tests.test_archive_1220 import T0, _board, _iso, _learning_db, _seed, picklog_db  # noqa: F401


@pytest.fixture
def slate(picklog_db, monkeypatch, tmp_path):
    import esports_cal
    import learning

    calls.reset()
    origin = time.monotonic()
    monkeypatch.setattr(calls, "time", SimpleNamespace(
        time=lambda: T0.timestamp() + time.monotonic() - origin, monotonic=time.monotonic))
    monkeypatch.setattr(learning, "DB_PATH", tmp_path / "learning.db")
    monkeypatch.setattr(esports_cal, "live_doc", lambda: None)
    monkeypatch.setattr(calls, "_closing_by", lambda *args: {})
    monkeypatch.setattr(calls, "_potd_keys", lambda reader: set())
    board = _board(player_id=4040, nick="SkaterX", player="SkaterX", prop="hs", scope="12",
                   book="underdog", id="fixture", match_id="hltv:9200001", line=15.5)
    server = SimpleNamespace(picklog=picklog_db)
    con = sqlite3.connect(picklog_db.DB)

    def row(i, *, pid=4040, book="underdog", push=False, private=False, scope="12"):
        logged = T0 - timedelta(hours=36 + i)
        mid = 8100000 + i
        slug = f"hltv-{mid}"
        result = [[16, 9], [15, 8]][:len(scope)]
        actual = sum(r[1] for r in result)
        line = actual if push else actual - 1.5
        pk, fc = _seed(con, slug, pid, "SkaterX", "hs", scope, book, line, [("More", .63)],
                       t0=logged, test=1 if private else 2, on_board=int(not private))
        detail = dict(source="hltv", identity="hltv id", hltv_match=mid, maps_used=list(map(int, scope)), per_map=result)
        con.execute("UPDATE picks SET status=?,actual=?,result=? WHERE id=?",
                    ("push" if push else "settled", actual, json.dumps(detail), pk))
        con.execute("UPDATE forecasts SET units=.5 WHERE pick_id=?", (pk,))
        record = dict(match=slug, forecast_id=fc[0][0], prop="hs", scope=scope, p=.63, units=.5,
                      start=_iso(logged + timedelta(hours=6)), logged=_iso(logged))
        if not push:
            record.update(book=book, line=line, actual=actual, over=1)
        return record

    try:
        valid = [row(i) for i in range(6)]
        pushed = row(6, push=True)
        rows = valid + [row(7, private=True), row(8, pid=4041), row(9, scope="1"),
                        dict(row(10), lm0={"live_source": "hidden-bo3"})]
        # The P1 unit key excludes book. The duplicate in another app must
        # disqualify both before the request chooses its app.
        rows += [row(11), row(11, book="prizepicks")]
        # A reused forecast ID cannot survive just because its second row
        # has the wrong market or an old match format.
        duplicate = row(12)
        rows += [duplicate, dict(duplicate, match="legacy", prop="kills")]
        con.commit()
    finally:
        con.close()
    _learning_db(learning.DB_PATH, {"at": _iso(T0), "rows": rows, "pushes": [pushed]})
    try:
        yield server, board, [r["forecast_id"] for r in valid + [pushed]]
    finally:
        calls.reset()


def verify(doc, ids, stamp=T0):
    assert doc["as_of"] == _iso(stamp) and doc["total"] == 7
    assert [c["forecast_id"] for c in doc["calls"]] == ids
    assert all(c["stat"] == "hs" and c["scope"] == "12" and c["actual"] == 17
               and c["book"] == "underdog" and str(c["player_id"]) == "4040" for c in doc["calls"])
    assert doc["summary"]["calls"] == 6 and doc["summary"]["pushes"] == 1


@pytest.fixture
def request_calls(slate, monkeypatch):
    import workspace_api as wa
    srv, board, ids = slate
    # Force the requests through the P1 gate even for repeated offer keys.
    # A route-level hit must not disguise duplicate index work.
    srv.shared = lambda key, fn, **kwargs: fn()
    monkeypatch.setattr(api, "_cs2_row", lambda srv, row: row)
    monkeypatch.setattr(wa, "record_of", lambda row: {})
    monkeypatch.setattr(wa, "offer_rev", lambda row: row["id"])

    def send(status, body, headers=None):
        return status, json.loads(body) if isinstance(body, bytes) else body, headers or {}
    handler = SimpleNamespace(send=send, send_shared=lambda k, st, body, **kw: send(st, body))

    def request(**change):
        return api._cs2(handler, srv, dict(board, **change), "calls")
    return request


def busy(response):
    code, body, headers = response
    assert code == 503 and int(headers["Retry-After"]) > 0
    assert "calls" not in body and "summary" not in body


def ready(request, **kwargs):
    stop = time.monotonic() + 3
    while True:
        result = request(**kwargs)
        if result[0] == 200:
            return result[1]
        busy(result)
        assert time.monotonic() < stop, "cold archive never became usable"
        time.sleep(.01)


def test_cold_index_exact_games_and_warm_hit(slate, request_calls, monkeypatch):
    _, _, ids = slate
    doc = ready(request_calls)
    verify(doc, ids)

    def unexpected(*args, **kwargs):
        pytest.fail("warm request rebuilt the archive")
    monkeypatch.setattr(calls, "_load_export", unexpected)
    monkeypatch.setattr(calls, "_meta_for", unexpected)
    assert ready(request_calls) == doc
    other = ready(request_calls, player_id=4041)
    assert other["total"] == 1 and other["calls"][0]["match"] == "hltv:8100008"


def test_one_cold_refresh_releases_leader_and_retries(slate, request_calls, monkeypatch):
    _, _, ids = slate
    load = calls._load_export
    starts, entered, release = [], threading.Event(), threading.Event()

    def blocked(*args, **kwargs):
        starts.append(1)
        entered.set()
        assert release.wait(10)
        return load(*args, **kwargs)

    monkeypatch.setattr(calls, "_load_export", blocked)
    with ThreadPoolExecutor(max_workers=5) as pool:
        try:
            responses = [pool.submit(request_calls)]
            assert entered.wait(2)
            responses += [pool.submit(request_calls) for _ in range(3)]
            responses.append(pool.submit(request_calls, id="other-offer", player_id=4041))
            _, pending = wait(responses, timeout=2)
            assert not pending, "a member thread is still blocked on the cold export"
            for answer in responses:
                busy(answer.result())
            assert starts == [1]
        finally:
            release.set()
    verify(ready(request_calls), ids)
    assert starts == [1]


def test_failed_rebuild_does_not_republish_previous_snapshot(slate, request_calls, monkeypatch):
    import learning
    _, _, ids = slate
    verify(ready(request_calls), ids)
    stamp = T0 + timedelta(minutes=10)
    with sqlite3.connect(learning.DB_PATH) as db:
        db.execute("UPDATE meta SET v=json_set(v,'$.at',?) WHERE k='p1_units'", (_iso(stamp),))
    db.close()
    monkeypatch.setitem(calls._IDX, "checked", 0.)
    load, attempted, release = calls._load_export, threading.Event(), threading.Event()

    def failed(*args, **kwargs):
        attempted.set()
        assert release.wait(10)
        raise sqlite3.OperationalError("interrupted")

    monkeypatch.setattr(calls, "_load_export", failed)
    with ThreadPoolExecutor(max_workers=2) as pool:
        try:
            first = pool.submit(request_calls)
            assert attempted.wait(2)
            # New offer key while the old snapshot is still resident.
            second = pool.submit(request_calls, id="other-offer")
            busy(second.result(timeout=2))
        finally:
            release.set()
        busy(first.result(timeout=2))
    busy(request_calls())
    monkeypatch.setattr(calls, "_load_export", load)
    verify(ready(request_calls), ids, stamp)


@pytest.mark.parametrize("stage", ["_export_key", "_load_export", "_meta_for"])
def test_waiting_app_gets_progress_never_empty_games(slate, request_calls, monkeypatch, stage):
    _, _, ids = slate
    original = getattr(calls, stage)
    started, unlock = threading.Event(), threading.Event()

    def slow(*args):
        started.set()
        assert unlock.wait(10)
        return original(*args)

    monkeypatch.setattr(calls, stage, slow)
    try:
        status, body, headers = request_calls(defer="1")
        assert started.is_set()
        assert status == 202 and body == {"sport": "cs2", "tab": "calls", "pending": True}
        assert headers["Cache-Control"] == "no-store" and headers["Retry-After"] == "3"
    finally:
        unlock.set()
    verify(ready(request_calls, defer="1"), ids)


def test_only_verifiable_logged_rows_cost_pick_reads(slate, monkeypatch):
    server, _, ids = slate
    export = calls._load_export(server)
    example = export["rows"][0]
    for i, patch in enumerate([
        {"match": "another-provider-990"},
        {"logged": "2026-12-05T00:00:00+01:00"},
        {"logged": "2026-12-10T01:00:00"},
        {"logged": example["start"]},
    ]):
        export["rows"].append(dict(example, forecast_id=9000000 + i, **patch))
    original, got = calls._meta_for, []

    def collect(con, fids):
        got.extend(fids)
        return original(con, fids)

    monkeypatch.setattr(calls, "_meta_for", collect)
    index = calls.build_index(export, server.picklog._read_db)
    assert all(i < 9000000 for i in got)
    assert [call.forecast_id for call in index["4040"]] == ids
    assert calls._candidate(dict(match="hltv:999", logged="2026-12-04T19:00:00-05:00",
                                 start="2026-12-05T00:30:00Z"))


@pytest.mark.parametrize("first_key_missing", [False, True])
def test_export_changing_inside_the_join_cannot_be_published(slate, request_calls, monkeypatch, first_key_missing):
    _, _, ids = slate
    real = calls._export_key
    looked = []

    def changed(server):
        key = real(server)
        looked.append(key)
        if first_key_missing and len(looked) == 1:
            return None
        return (key[0], key[1] + 1) if len(looked) == 2 else key

    monkeypatch.setattr(calls, "_export_key", changed)
    busy(request_calls())
    assert calls._IDX["key"] is None
    verify(ready(request_calls), ids)


def test_missing_source_keys_cannot_publish_a_timed_export(slate, request_calls, monkeypatch):
    _, _, ids = slate
    with monkeypatch.context() as m:
        m.setattr(calls, "_export_key", lambda server: None)
        busy(request_calls(defer="1"))
        assert calls._IDX["key"] is None
    verify(ready(request_calls, defer="1"), ids)


def test_no_first_export_is_progress_and_never_a_zero(slate, request_calls, monkeypatch):
    _, _, ids = slate
    with monkeypatch.context() as m:
        m.setattr(calls, "_export_key", lambda server: None)
        m.setattr(calls, "_load_export", lambda server: {})
        code, doc, _ = request_calls(defer="1")
        assert code == 202 and doc["pending"] and "calls" not in doc
    monkeypatch.setitem(calls._IDX, "checked", calls._IDX["checked"] - 4)
    verify(ready(request_calls, defer="1"), ids)
