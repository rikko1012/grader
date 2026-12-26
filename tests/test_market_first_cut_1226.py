"""A first market read cannot lose its own filtered answer to a second admission."""
import json
from types import SimpleNamespace

import pytest

import background_turn as bt
import book_providers
import membudget
import server
import workspace_api as api
import workspace_live_prices as live
import workspace_markets as wm


@pytest.fixture
def reader(monkeypatch):
    monkeypatch.setenv("SCOUT_MARKET_TOOLS", "1")
    monkeypatch.setenv("SCOUT_WEB_HEADROOM", "1")
    monkeypatch.setenv("SCOUT_ANON_ADMISSION", "1")
    monkeypatch.setenv("SCOUT_ONE_HEAVY", "1")
    monkeypatch.setenv("SCOUT_EDGE_OPEN", "1")
    monkeypatch.setattr(server, "_RESULTS", {})
    monkeypatch.setattr(server, "_INFLIGHT", {})
    monkeypatch.setattr(server, "_RES_BYTES", [0., 0.])
    monkeypatch.setattr(bt, "_BY_KIND", {"cold": {}, "optional": {}})
    monkeypatch.setattr(bt, "COLD_WAIT_S", .01)
    monkeypatch.setattr(wm, "_CUT", {})
    monkeypatch.setattr(wm, "_CUT_LOADING", None)
    monkeypatch.setattr(book_providers, "start", lambda *_: None)
    state = SimpleNamespace(owner=False, allowed={"nba": True}, anon=1650, builds=0, cuts=[], reads=[], auth=0, source=1)
    monkeypatch.setattr(live, "suffix", lambda *_: ())
    monkeypatch.setattr(wm, "_published", lambda: (state.source,))
    monkeypatch.setattr(wm, "_log", lambda *_: None)

    def memory():
        state.reads.append(state.anon)
        return {"container_mb": 4240, "container_limit_mb": 4295, "container_anon_mb": state.anon}

    def access(*args):
        state.auth += 1
        return dict(state.allowed)

    def build(_srv):
        state.builds += 1
        return {"sports": {"nba": {"ev": [], "flagged": [{"reason": "secret", "legs": []}]}, "nfl": {"ev": []}},
                "method": {"ev": "owner-only"}}

    original = wm._new_cut

    def cut(*a):
        state.cuts.append(membudget._OPTIONAL_RESERVED)
        return original(*a)

    monkeypatch.setattr(wm, "build", build)
    monkeypatch.setattr(wm, "_new_cut", cut)
    monkeypatch.setattr(api, "access", access)
    monkeypatch.setattr(membudget, "process_memory", memory)
    h = SimpleNamespace(_sports_owner=lambda: state.owner, send=lambda status, doc: (status, doc),
                        send_shared=lambda key, status, body, keep: (status, json.loads(body)))
    state.read = lambda: api.get_market_tools(h, server, {}, None, False, "")
    return state


class LastTurn:
    """Two concurrent leaders. An unrelated reader grabs the last slot as soon as the sheet releases."""
    acquired = released = 0

    def acquire(self, blocking=False):
        if self.acquired:
            return False
        self.acquired += 1
        return True

    def release(self):
        self.released += 1


def test_first_reader_keeps_its_turn_but_still_rechecks_memory(reader, monkeypatch):
    last = LastTurn()
    monkeypatch.setattr(bt, "_HEAVY", last)
    code, public = reader.read()
    assert code == 200 and set(public["sports"]) == {"nba"} and public["method"] == {}
    assert "secret" not in str(public)
    assert reader.cuts == [650] and len(reader.reads) >= 2
    assert not membudget._OPTIONAL_RESERVED and last.acquired == last.released == 1
    assert reader.read() == (code, public)
    assert reader.builds == 1 and reader.cuts == [650]
    reader.owner = True
    assert reader.read() == (503, {"error": "busy"})
    assert bt.report()["by_class"]["cold"]["cut"]["deferred_capacity"] == 1


def test_revoked_scope_cannot_get_a_prepared_owner_response(reader, monkeypatch):
    reader.owner, reader.allowed = True, {"nba": True, "nfl": True}
    real = wm._new_cut

    def revoke(*args):
        out = real(*args)
        reader.owner, reader.allowed = False, {"nba": True}
        return out

    monkeypatch.setattr(wm, "_new_cut", revoke)
    code, public = reader.read()
    assert code == 200 and public["owner"] is False and set(public["sports"]) == {"nba"}
    assert "secret" not in str(public) and "owner-only" not in str(public)


def test_pressure_while_building_never_returns_the_raw_sheet(reader, monkeypatch):
    real = wm.build

    def loaded(srv):
        reader.anon = 4100
        return real(srv)

    monkeypatch.setattr(wm, "build", loaded)
    assert reader.read() == (503, {"error": "busy"})
    assert not reader.cuts and not wm._CUT and not membudget._OPTIONAL_RESERVED
    assert bt.report()["by_class"]["cold"]["cut"]["nested_memory"] == 1
    reader.anon = 1500
    assert reader.read()[0] == 200 and reader.builds == 1


def test_existing_cut_is_never_waited_on_while_holding_sheet_permit(reader, monkeypatch):
    waits = []

    def wait(timeout):
        waits.append(membudget._OPTIONAL_RESERVED)
        wm._CUT_LOADING = None
        return True

    monkeypatch.setattr(wm, "_CUT_LOADING", SimpleNamespace(wait=wait))
    assert reader.read()[0] == 200 and waits == [0]


def test_first_cut_cannot_extend_a_quote_or_survive_a_new_generation(reader, monkeypatch):
    import time
    clock = [1_800_000_000.]
    monkeypatch.setattr(time, "time", lambda: clock[0])
    monkeypatch.setattr(wm, "_lifetime", lambda *_: 9.)
    before = wm._new_cut

    def slow(*args):
        clock[0] += 4
        return before(*args)

    monkeypatch.setattr(wm, "_new_cut", slow)
    assert reader.read()[0] == 200
    assert server._RESULTS[("ws_market_sheet", 1)][3] <= 1_800_000_009.
    clock[0] = 1_800_000_009.
    assert reader.read()[0] == 200 and reader.builds == 2
    reader.source = 2
    assert reader.read()[0] == 200 and reader.builds == 3


def test_a_slip_or_an_unscoped_read_never_prepares_a_cut(reader):
    assert wm.shared(server)[0] == 200
    assert wm.shared(server, True)[0] == 200
    assert reader.builds == 1 and not reader.cuts and not reader.auth


def test_cold_prepare_never_lends_its_duration_to_a_later_slip(reader, monkeypatch):
    import time
    clock = [1_800_000_000.]
    monkeypatch.setattr(time, "time", lambda: clock[0])
    before = wm._new_cut

    def slow(*args):
        clock[0] += 6
        return before(*args)

    monkeypatch.setattr(wm, "_new_cut", slow)
    assert reader.read()[0] == 200
    clock[0] = 1_800_000_000. + wm.TTL
    assert wm.shared(server)[0] == 200 and reader.builds == 2
    # A fourth field on an unrelated shared answer cannot opt into this clock.
    assert server.shared(("other",), lambda: (200, b"ok", 30, 1.), 30) == (200, b"ok")
    assert server._RESULTS[("other",)][0] == clock[0]


@pytest.mark.parametrize("change", ["lock", "published", "live-price"])
def test_new_cut_finishing_after_lock_or_revision_is_never_published(reader, monkeypatch, change):
    import time
    import workspace_books as wb
    clock = [1_800_000_000.]
    monkeypatch.setattr(time, "time", lambda: clock[0])
    build = wm.build

    def priced(srv):
        doc = build(srv)
        doc["sports"]["nba"]["ev"] = [{"kind": "sportsbook", "book": "fanduel", "book_label": "FanDuel",
                                         "seen_at": wb._iso(clock[0]), "lock_utc": wb._iso(clock[0] + 1)}]
        return doc

    monkeypatch.setattr(wm, "build", priced)
    monkeypatch.setattr(live, "_CACHE", {})
    before = wm._new_cut

    def changed(*args):
        if change == "lock":
            clock[0] += 1
        elif change == "published":
            reader.source += 1
        else:
            live._CACHE["nba"] = {"srv": server, "groups": {("fanduel", "event"): (clock[0], [])}}
        return before(*args)

    monkeypatch.setattr(wm, "_new_cut", changed)
    status, public = reader.read()
    assert status == 503 and set(public) == {"error"}
    assert ("ws_market_sheet", 1) not in server._RESULTS
    assert not membudget._OPTIONAL_RESERVED and wm._CUT_LOADING is None
