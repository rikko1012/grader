"""No lost prices, altered projections or stale reuse when popular boards turn over."""
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timedelta, timezone
import json
import threading
from types import SimpleNamespace

import pytest

from sports import expansion_board as boards, expansion_research as research


def _doc(sport, seq=0):
    return {"sport": sport, "built_at": "now", "version": str(seq), "offers": []}


@pytest.fixture()
def local(monkeypatch, tmp_path):
    monkeypatch.setenv("SCOUT_EXPANSION_DATA_DIR", str(tmp_path))
    monkeypatch.setenv("SPORTS_BOUNDED_EXPANSION", "1")
    monkeypatch.setattr(boards, "_PREPARED", {})
    monkeypatch.setattr(boards, "_RESEARCH_BODIES", {})
    return tmp_path


def test_one_generation_per_sport_in_the_wire_cache(local, monkeypatch):
    monkeypatch.setattr(research, "attach", lambda sport, doc: doc)
    tennis = _doc("tennis")
    warm = boards.research_body("tennis", tennis)
    for n in range(3):
        expected = _doc("soccer", n)
        assert json.loads(boards.research_body("soccer", expected)) == expected
    assert sorted(k[0] for k in boards._RESEARCH_BODIES) == ["soccer", "tennis"]
    assert boards.research_body("tennis", tennis) is warm


def test_superseded_research_bytes_released_before_join(local, monkeypatch):
    def attach(sport, doc):
        assert not any(k[0] == sport for k in boards._RESEARCH_BODIES)
        return doc
    monkeypatch.setattr(research, "attach", attach)
    before = boards.research_body("soccer", _doc("soccer"))
    boards.research_body("soccer", _doc("soccer", 1))
    assert json.loads(before)["version"] == "0"  # in-flight references still valid


def test_single_build_in_a_burst_and_no_cross_sport_lock(local, monkeypatch):
    start, unlock = threading.Event(), threading.Event()
    calls = []
    request = lambda sport: SimpleNamespace(query={"sport": sport, "research": "1"})
    monkeypatch.setattr(boards, "board", lambda req: (200, _doc(req.query["sport"])))

    def attach(sport, data):
        if sport == "soccer":
            calls.append(1)
            start.set()
            assert unlock.wait(5)
        return data
    monkeypatch.setattr(research, "attach", attach)
    with ThreadPoolExecutor(max_workers=9) as pool:
        jobs = [pool.submit(boards.http_board, request("soccer")) for _ in range(8)]
        try:
            assert start.wait(4)
            assert pool.submit(boards.http_board, request("tennis")).result(timeout=3)[0] == 200
        finally:
            unlock.set()
        bodies = [job.result()[1] for job in jobs]
    assert len(calls) == 1 and all(b is bodies[0] for b in bodies)


def test_quote_replacement_frees_old_slot_before_next_read(local, monkeypatch):
    now = datetime.now(timezone.utc)
    def read(path, stamp, size):
        assert not any(key[0] == str(path) for key in boards._PREPARED)
        return {"sport": "soccer", "built_at": now.isoformat(), "offers": []}
    monkeypatch.setattr(boards, "_read_snapshot", read)
    for i in range(3):
        st = SimpleNamespace(st_mtime_ns=i, st_size=15)
        boards._prepared(local/"board.json", st, now, "soccer")
    assert len(boards._PREPARED) == 1


def test_recheck_time_on_a_warm_research_hit(local, monkeypatch):
    now = datetime.now(timezone.utc)
    row = dict(platform="prizepicks", offer_id="id", revision="1", sport="soccer",
               start=(now + timedelta(seconds=1)).isoformat(), observed_at=now.isoformat())
    monkeypatch.setattr(boards, "_read_snapshot", lambda *a: dict(
        sport="soccer", built_at=now.isoformat(), offers=[row]))
    monkeypatch.setattr(research, "attach", lambda sport, data: data)
    st = SimpleNamespace(st_mtime_ns=40, st_size=30)
    def at(offset):
        d = boards._prepared(local/"board.json", st, now + timedelta(seconds=offset), "soccer")
        return json.loads(boards.research_body("soccer", d))["offers"]
    assert at(0) == [row] and at(1) == []


def test_failed_parse_cannot_restore_stale_data_or_poison_a_retry(local):
    from sports import expansion_wire
    calls = []

    @expansion_wire.latest
    def load(path, stamp, size):
        calls.append((path, stamp))
        if stamp == 2 and len(calls) == 3:
            raise ValueError("short file")
        return {"seq": stamp}

    warm = load("tennis", 1, 1)
    old = load("soccer", 1, 1)
    with pytest.raises(ValueError):
        load("soccer", 2, 1)
    assert load("tennis", 1, 1) is warm
    assert load("soccer", 2, 1) == {"seq": 2}
    assert load("soccer", 1, 1) is not old
    load.cache_clear()
    assert load("tennis", 1, 1) is not warm


@pytest.mark.parametrize("n", [0, 1, 63, 64, 65, 128, 129, 2701])
def test_exact_board_bytes_and_research_bytes_at_group_edges(local, monkeypatch, n):
    from sports import expansion_wire
    rows = [{"id": i, "name": 'Aa\\\n"\u00e9 \u0161 \U0001f3be', "values": [0.0, 1, None, True]} for i in range(n)]
    doc = dict(offers=rows, forecasts={str(r["id"]): r for r in rows}, literal="{}", extra=[])
    assert expansion_wire.encode(doc) == json.dumps(doc, separators=(',', ':')).encode()
    doc["at"] = datetime(2026, 12, 17, tzinfo=timezone.utc)
    normal = json.dumps(doc, default=str).encode()
    compact = json.dumps(doc, default=str, separators=(',', ':')).encode()
    for switch in ("0", "1"):
        monkeypatch.setenv("SPORTS_BOUNDED_EXPANSION", switch)
        monkeypatch.setattr(expansion_wire, "_COMPACT_AT", len(normal))
        assert expansion_wire.encode(doc, research=True, sport="soccer") == normal
        monkeypatch.setattr(expansion_wire, "_COMPACT_AT", len(normal) - 1)
        assert expansion_wire.encode(doc, research=True, sport="soccer") == compact
        assert expansion_wire.encode(doc, research=True, sport="tennis") == normal


def test_encoder_bounds_single_call_size_on_research_slate(local, monkeypatch):
    from sports import expansion_wire
    calls = []
    dumps = json.dumps
    def observe(obj, **kwargs):
        if isinstance(obj, (dict, list)):
            calls.append(len(obj))
        return dumps(obj, **kwargs)
    monkeypatch.setattr(json, "dumps", observe)
    rows = [{"id": i, "values": list(range(5))} for i in range(1027)]
    doc = {"offers": rows, "research": {str(i):r for i, r in enumerate(rows)}}
    assert json.loads(expansion_wire.encode(doc, research=True, sport="soccer")) == doc
    assert calls and max(calls) <= 64



def test_bounded_wait_does_not_serve_stale_or_block_other_sports(local, monkeypatch):
    from sports import web
    monkeypatch.setattr(web, "REQUEST_BUDGET_S", 0.01)
    monkeypatch.setattr(boards, "board", lambda req: (503, {"error": "stale"}))
    req = SimpleNamespace(query={"sport":"soccer", "research":"1"})
    with boards._RESEARCH_LOCKS["soccer"]:
        with pytest.raises(web.Busy):
            boards.http_board(req)
        response = boards.http_board(SimpleNamespace(query={"sport":"tennis", "research":"1"}))
        assert response == (503, {"error":"stale"})
    assert boards.http_board(req) == (503, {"error":"stale"})


@pytest.fixture
def publishing(local, monkeypatch):
    monkeypatch.setenv("SCOUT_SOCCER_ENABLED", "1")
    path = local / "soccer" / "board.json"
    path.parent.mkdir()
    clock = SimpleNamespace(at=datetime(2026, 12, 29, tzinfo=timezone.utc))
    monkeypatch.setattr(boards, "datetime", SimpleNamespace(now=lambda zone: clock.at))

    def publish(revision, offset=0):
        stamp = (clock.at + timedelta(seconds=offset)).isoformat()
        row = dict(platform="prizepicks", offer_id="id", revision=revision, sport="soccer",
                   start=(clock.at + timedelta(hours=1)).isoformat(), observed_at=stamp)
        tmp = path.with_suffix(".tmp")
        tmp.write_text(json.dumps(dict(sport="soccer", built_at=stamp, offers=[row])), encoding="utf8")
        tmp.replace(path)

    publish("old")
    return clock, publish, SimpleNamespace(query={"sport": "soccer"})


@pytest.mark.parametrize("warm", [False, True])
def test_waiting_reader_checks_replacement_with_post_wait_clock(publishing, monkeypatch, warm):
    clock, publish, req = publishing
    if warm:
        assert boards.board(req)[1]["offers"][0]["revision"] == "old"
    waiting = threading.Event()
    guard = boards._snapshot_guard

    def announce():
        waiting.set()
        return guard()

    monkeypatch.setattr(boards, "_snapshot_guard", announce)
    with ThreadPoolExecutor(max_workers=1) as pool:
        with boards._SNAPSHOT_LOCK:
            reader = pool.submit(boards.board, req)
            assert waiting.wait(2)
            clock.at += timedelta(seconds=1)
            publish("replacement")
        code, doc = reader.result(timeout=2)
    assert code == 200 and doc["offers"][0]["revision"] == "replacement"
    assert doc["built_at"] == clock.at.isoformat()


@pytest.mark.parametrize("timing", ["before", "after", "always", "oversize"])
def test_read_retries_only_one_changed_generation(publishing, monkeypatch, timing):
    clock, publish, req = publishing
    reads = []
    read = boards._read_snapshot
    monkeypatch.setattr(boards, "board_limit", lambda sport: 1024)

    def replace(path, stamp, size):
        reads.append(size)
        if timing == "always" or (timing == "before" and len(reads) == 1):
            publish("changed" * len(reads))
        if timing == "oversize":
            publish("x" * 1100)
        data = read(path, stamp, size)
        if timing == "after" and len(reads) == 1:
            publish("changed")
        return data

    monkeypatch.setattr(boards, "_read_snapshot", replace)
    code, doc = boards.board(req)
    assert len(reads) == (1 if timing == "oversize" else 2)
    if timing in ("always", "oversize"):
        assert code == 503 and not boards._PREPARED
    else:
        assert code == 200 and doc["offers"][0]["revision"] == "changed"
        assert len(boards._PREPARED) == 1


def test_snapshot_wait_is_bounded_and_does_not_rescue_bad_clocks(publishing, monkeypatch):
    from sports import web
    clock, publish, req = publishing
    monkeypatch.setattr(web, "REQUEST_BUDGET_S", 0.01)
    with boards._SNAPSHOT_LOCK:
        assert boards.board(req) == (503, {"error": "sports_busy"})
    for offset in (-301, 1):
        publish(str(offset), offset)
        assert boards.board(req) == (503, {"error": "board_not_ready", "sport": "soccer"})
    publish("current")
    assert boards.board(req)[0] == 200


def test_failed_build_releases_its_lock_and_preserves_other_sport(local, monkeypatch):
    monkeypatch.setattr(boards, "board", lambda req: (200, _doc(req.query["sport"])))
    soccer = SimpleNamespace(query={"sport":"soccer", "research":"1"})
    tennis = SimpleNamespace(query={"sport":"tennis", "research":"1"})
    def load(sport, data):
        if sport == "soccer":
            raise ValueError("fixture unavailable")
        return data
    monkeypatch.setattr(research, "attach", load)
    warmed = boards.http_board(tennis)[1]
    with pytest.raises(ValueError):
        boards.http_board(soccer)
    assert boards.http_board(tennis)[1] is warmed
    monkeypatch.setattr(research, "attach", lambda sport, data: data)
    assert json.loads(boards.http_board(soccer)[1])["sport"] == "soccer"
