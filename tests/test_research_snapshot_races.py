"""In-process cache and publication races. No listening socket or external provider."""
from collections import OrderedDict
from concurrent.futures import ThreadPoolExecutor
from io import BytesIO
import inspect
import json
import threading
import time

import pytest

import player_research
import player_research_split
import server
import workspace_api as api
import workspace_build_modes as modes
from tests.test_build_modes_api import board
from tests.workspace_fixture import Fixture


BOOK = "prizepicks"
QUERY = {"platform": BOOK, "sports": "cs2", "slips": "2", "picks": "2"}


class Member:
    def __init__(self, body=b""):
        self.rfile = BytesIO(body)

    def send(self, status, body, *args, **kwargs):
        return status, json.loads(body) if isinstance(body, bytes) else body

    def send_shared(self, key, status, body, *args, **kwargs):
        return self.send(status, body)


def shift_graded_lines(rows, delta):
    # Both publications must have eligible forecasts at their own prices.
    for raw in rows:
        for field in ("line", "graded_line", "proj"):
            raw[field] += delta


@pytest.fixture
def slate(monkeypatch, tmp_path):
    monkeypatch.setenv("SCOUT_RESEARCH_1220", "1")
    monkeypatch.setenv("SCOUT_WB_PRESET_BUILD", "1")
    monkeypatch.setenv("SCOUT_LINE_HISTORY", "0")
    monkeypatch.setenv("SCOUT_LINE_USUAL", "0")
    monkeypatch.setenv("AUTOBUILD_LOG", "0")
    monkeypatch.setenv("CS2_DATA_DIR", str(tmp_path))
    fx = Fixture(tmp_path)
    fx.rows = board()
    for raw in fx.rows:
        raw["prop"] = "headshots"
        raw["l10_avg"] -= 16
    shift_graded_lines(fx.rows, -16)
    for key, val in (("_RESULTS", {}), ("_RES_BYTES", [0, 0.0]), ("_INFLIGHT", {}), ("BOARD", {})):
        monkeypatch.setattr(server, key, val)
    monkeypatch.setattr(server, "graded_board", fx.payload)
    monkeypatch.setattr(server, "studio_rate_ok", lambda *a, **kw: True)
    monkeypatch.setattr(api, "access", lambda *a: {"cs2": True, "lol": True, "nba": True})
    monkeypatch.setattr(api, "_SNAP", {"body": None, "gen": 0, "last": {}})
    monkeypatch.setattr(api, "_HITS_FILL", {"srv": None})
    monkeypatch.setattr(api, "_SLIP_POOL", {})
    monkeypatch.setattr(api, "_slip_table", lambda srv: None)
    monkeypatch.setattr(api, "_log_generated", lambda *a, **kw: None)
    monkeypatch.setattr(modes, "_KEPT", OrderedDict())
    monkeypatch.setattr(modes, "_RUN", {})
    for attr in ("_saved", "_context", "_history", "_cs2_card", "_map_chances", "_market", "_grade_inputs", "_veto"):
        monkeypatch.setattr(api, attr, lambda *a, **kw: {})
    monkeypatch.setattr(api, "forecast_for", lambda *a: {"state": "pending"})
    monkeypatch.setattr(player_research, "for_line", lambda srv, d: {"identity": {
        "revision": d["record"]["offer"]["revision"]}, "line": d["record"]["offer"]["line"]})
    monkeypatch.setattr(player_research_split, "prepare", lambda *args: None)
    return fx


def publish_move(slate):
    shift_graded_lines(slate.rows, 5)
    slate.updated += .01
    api._build(server)


def research(rid, revision):
    query = {"sport": "cs2", "book": BOOK, "id": rid, "rev": revision}
    return api.get_player_research(Member(), server, query, "synthetic", False, "")


def card(rid):
    status, raw = api._line_for(server, "cs2", BOOK, rid)
    assert status == 200
    return json.loads(raw)


def test_same_id_after_line_move_rejects_old_revision_immediately(slate):
    rid = next(r["id"] for r in slate.rows if r["book"] == BOOK)
    old = card(rid)["record"]["offer"]
    assert research(rid, old["revision"])[0] == 200
    publish_move(slate)
    current = api.record_of(api._SNAP["index"][BOOK, rid])["offer"]
    assert current["revision"] != old["revision"]
    assert card(rid)["record"]["offer"]["line"] == current["line"] == old["line"] + 5
    assert research(rid, old["revision"])[0] == 409
    assert research(rid, current["revision"])[1]["line"] == current["line"]


def test_late_first_card_does_not_mix_siblings_or_replace_the_second(slate, monkeypatch):
    started, release = threading.Event(), threading.Event()
    row = next(r for r in slate.rows if r["book"] == BOOK)
    rid, first = row["id"], row["line"]

    def delayed(srv, x):
        if x["line"] == first:
            started.set()
            assert release.wait(5)
        return {"state": "pending"}

    monkeypatch.setattr(api, "forecast_for", delayed)
    with ThreadPoolExecutor(max_workers=2) as pool:
        previous = pool.submit(card, rid)
        try:
            assert started.wait(3)
            publish_move(slate)
            current = pool.submit(card, rid).result(timeout=3)
            assert current["record"]["offer"]["line"] == first + 5
        finally:
            release.set()
        old = previous.result(timeout=3)
    assert old["record"]["offer"]["line"] == first
    assert {q["line"] for q in old["books"]} == {first}
    assert {q["line"] for q in current["books"]} == {first + 5}
    assert card(rid)["record"]["offer"]["line"] == first + 5


@pytest.mark.parametrize("sport", ["lol", "dota", "soccer", "tennis", "nba", "nfl", *api.NEW_SPORTS])
def test_published_cut_is_both_the_key_and_the_card_source(sport, slate, monkeypatch):
    mod = api._adapter(sport)
    assert "snap" in inspect.signature(mod.line_doc).parameters
    source = {"index": {(BOOK, "offer1"): {}}, "at": 1.0, "gen": 1}
    monkeypatch.setattr(mod, "snapshot", lambda *args: source)
    if hasattr(mod, "line_state"):
        monkeypatch.setattr(mod, "line_state", lambda snap, *a: snap["gen"])
    built = []

    def read(*args, snap=None):
        assert snap
        if sport not in ("nba", "nfl"):
            source.update(gen=2, at=2.0)
        built.append(snap["gen"])
        return 200, {"gen": snap["gen"]}

    monkeypatch.setattr(mod, "line_doc", read)
    get = lambda: json.loads(api._line_for(server, sport, BOOK, "offer1")[1])["gen"]
    assert get() == 1
    source.update(gen=2, at=2.0)
    assert get() == get() == 2
    assert built == [1, 2]


def submit(view, query=None):
    raw = json.dumps({"rows": view}).encode()
    return api.post_generate_view(Member(raw), server, query or QUERY, "synthetic", False, "", len(raw))


def test_filtered_build_is_single_flight_per_publication_and_cannot_replay_old_view(slate, monkeypatch):
    def current_view():
        legs = api._slip_pool_of(dict(api.snapshot(server)), "cs2", None)[0]
        return [["cs2", l["row_id"], l["revision"], l["read_rev"], l["side"], l["line"]]
                for l in legs if l["book"] == BOOK]

    view = current_view()
    assert len(view) > 4
    real, builds = api._generate, []

    def count(*args, **kw):
        builds.append(1)
        time.sleep(.03)
        return real(*args, **kw)

    monkeypatch.setattr(api, "_generate", count)
    with ThreadPoolExecutor(max_workers=4) as pool:
        runs = list(pool.map(lambda _: submit(view), range(4)))
        assert all(st == 200 and len(body["slips"]) == 2 for st, body in runs)
        assert len(builds) == 1
        publish_move(slate)
        replies = list(pool.map(lambda _: submit(view), range(4)))
    assert all(st == 200 and not body["slips"] and body["pool"]["legs"] == 0 for st, body in replies)
    assert len(builds) == 2
    # An empty second pool would reject the stale view for the wrong reason.
    fresh = current_view()
    assert {r[1] for r in fresh} == {r[1] for r in view}
    st, body = submit(fresh)
    assert st == 200 and len(body["slips"]) == 2 and body["pool"]["legs"] == len(fresh)
    assert len(builds) == 3
    assert slate.boards == 2 * len(api.BOOKS)


def test_multi_sport_build_pins_only_requested_cuts_before_taking_a_slot(slate, monkeypatch):
    cuts = {"cs2": {"at": 1, "gen": 1}, "nba": {"at": 2, "gen": 2}}
    view = [[sport, "offer1", "rev1", "read1", "under", 10] for sport in cuts]
    sources, computed = [], []

    def snapshot(srv, sport):
        assert not modes._LOCK.locked()
        sources.append(sport)
        return cuts[sport]

    def generate(*args, view_cuts, **kw):
        cuts["nba"].update(at=3, gen=3)
        computed.append({k: v["gen"] for k, v in view_cuts.items()})
        return 200, b'{"slips":[]}'

    monkeypatch.setattr(api, "_sport_snap", snapshot)
    monkeypatch.setattr(api, "_generate", generate)
    for _ in range(3):
        assert submit(view, dict(QUERY, sports="cs2,nba"))[0] == 200
    assert sources.count("cs2") == sources.count("nba") == 3
    assert computed == [{"cs2": 1, "nba": 2}, {"cs2": 1, "nba": 3}]


def test_rollback_keeps_classic_card_call_signature(slate, monkeypatch):
    monkeypatch.setenv("SCOUT_RESEARCH_1220", "0")
    mod = api._adapter("lol")
    monkeypatch.setattr(mod, "snapshot", lambda srv: {"index": {(BOOK, "older"): {}}})
    monkeypatch.setattr(mod, "line_doc", lambda srv, book, rid: (200, {"old": True}))
    assert json.loads(api._line_for(server, "lol", BOOK, "older")[1]) == {"old": True}
