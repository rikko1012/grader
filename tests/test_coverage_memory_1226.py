"""The site watch must release superseded records and never rebuild an unread board."""
import json
import sys
import weakref
from types import SimpleNamespace

import membudget
import member_coverage as audit
from tests.test_member_coverage_losses_1226 import isolated
from tests.test_member_watch_1226 import NOW, pack, sample


def _board(monkeypatch, raw):
    snap = dict(body=raw, gen=2, at=NOW-10, index={("prizepicks", "r1"): {}},
                publication_watch=dict(waiting={"opaque": {}}, start=NOW-80))
    grader = SimpleNamespace(enabled=lambda: True, empty=lambda row: False,
        _OUT={("nba", None):dict(src=raw, body=raw, at=NOW-5, id=3)})
    monkeypatch.setattr(audit, "_snap", lambda _:snap)
    monkeypatch.setattr(audit, "SPORTS", {"nba": "NBA"})
    monkeypatch.setattr(audit, "_LAST", {})
    monkeypatch.setitem(sys.modules, "grade_every", grader)
    monkeypatch.setitem(sys.modules, "workspace_ready", SimpleNamespace(_READY={}))
    monkeypatch.setattr(membudget, "optional_room", lambda n: True)
    return snap, grader


def test_no_unmatched_or_unindexed_body_decodes(monkeypatch, isolated):
    snap, grader = _board(monkeypatch, pack(sample()))
    def forbidden(*a, **kw):
        raise AssertionError("no comparison is possible")
    monkeypatch.setattr(audit, "measure", forbidden)
    snap["index"] = None
    assert audit._observe("nba",NOW,grader)["cause"] == "missing_index"
    snap["body"] = pack(sample(rid="different"))
    waiting = audit._observe("nba",NOW,grader)
    assert waiting["state"]=="waiting" and waiting["cause"]=="no_ready_board" and not audit._CACHED


def test_pressure_keeps_publication_and_blind_timers_retries_then_reuses_counts(monkeypatch, isolated):
    snap, grader = _board(monkeypatch, pack(sample()))
    readings = []
    def room(n):
        readings.append(n)
        return len(readings) == 2
    monkeypatch.setattr(membudget, "optional_room", room)
    held = audit.collect(NOW)["nba"]
    assert held["state"]=="waiting" and held["cause"]=="memory_pressure"
    assert held["publication"]["active"]==1 and not audit._CACHED
    mem = {"blind": NOW-audit.SHIFT_S-1, "price_loss": NOW-10}
    assert audit.assess("nba",held,mem,NOW,4000)[0]=="wrong" and mem["price_loss"]
    checked = audit.collect(NOW)["nba"]
    assert checked["index_checked"] and checked["counts"]["listed"]==1
    assert audit.collect(NOW)["nba"]==checked and len(readings)==2


def test_pressure_part_way_through_never_publishes_incomplete_counts(monkeypatch, isolated):
    _board(monkeypatch, pack(*[{}]*513))
    calls = []
    def room(n):
        calls.append(n)
        return len(calls) == 1
    monkeypatch.setattr(membudget, "optional_room", room)
    held = audit.collect(NOW)["nba"]
    assert held["cause"]=="memory_pressure" and "counts" not in held and not audit._CACHED


def test_holds_only_keys_while_scanning_and_only_safe_feed_fields_after(monkeypatch, isolated):
    class Card:
        pass
    doc = json.loads(pack(sample(rid=15),sample(rid="pending")))
    doc["feeds"]["prizepicks"]["extra"] = {"private-data":[1,2]}
    raw = json.dumps(doc).encode()
    _, grader = _board(monkeypatch, raw)
    refs = []
    def snap(_):
        card = Card()
        refs.append(weakref.ref(card))
        return dict(body=raw, at=NOW-10, gen=3, index={("prizepicks",15):card},
                    warming={("prizepicks","pending"):card}, extra=card)
    monkeypatch.setattr(audit, "_snap", snap)
    original = audit.measure
    def measured(*a, **kw):
        assert refs[0]() is None
        return original(*a, **kw)
    monkeypatch.setattr(audit, "measure", measured)
    result = audit._observe("nba",NOW,grader)
    assert result["counts"]["listed"]==2 and not result["counts"].get("not_indexed")
    assert "private-data" not in repr(audit._CACHED)
