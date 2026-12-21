"""A refresh, a sibling quote or a hold must invalidate the CS2 archive together."""
import json
from types import SimpleNamespace

import pytest

import archive_api
import archive_cs2
import workspace_api as wa


@pytest.fixture
def board(monkeypatch):
    x = {"id": "123", "book": "prizepicks", "prop": "kills", "scope": "12", "line": 25.5}
    y = dict(x, id="456", book="underdog", line=25)
    keys = [("prizepicks", "123"), ("underdog", "456")]
    state = {"gen": 1, "index": {keys[0]: x, keys[1]: y}, "props": {("a", "p", "kills", "12"): keys}}
    cache, called = {}, []
    handler = SimpleNamespace(send=lambda code, body, **kw: (code, json.loads(body) if isinstance(body, bytes) else body))

    handler.send_shared = lambda key, code, body, **kw: handler.send(code, body)

    def shared(key, make, **kw):
        if key not in cache:
            cache[key] = make()
        return cache[key]

    def record(r):
        return {"event": {"id": "a"}, "player": {"key": "p"},
                "scout": {"hold": r.get("hold"), "p_side": r.get("p", .55), "grade": r.get("grade", "B")}}

    def line_doc(srv, row, siblings):
        called.append(1)
        return {"line": siblings[1]["line"], "chance_available": not archive_cs2._held(record(row)),
                "p": row.get("p", .55), "grade": row.get("grade", "B"),
                "related": not archive_cs2._held(record(siblings[1]))}

    monkeypatch.setattr(wa, "_SNAP", state)
    monkeypatch.setattr(wa, "snapshot", lambda srv: state)
    monkeypatch.setattr(wa, "record_of", record)
    monkeypatch.setattr(archive_cs2, "line_doc", line_doc)
    srv = SimpleNamespace(shared=shared)

    def read():
        code, answer = archive_api._cs2(handler, srv, {"book": "prizepicks", "id": "123"}, "line")
        assert code == 200
        return answer

    return read, state, x, y, called


def test_same_offer_different_hold_cannot_reuse_an_archive(board):
    read, state, x, y, called = board
    assert read()["chance_available"] and read()["related"] and len(called) == 1
    x["hold"] = "role change"
    assert not read()["chance_available"]
    x.pop("hold")
    y["hold"] = "role change"
    assert not read()["related"]


def test_same_offer_updated_generation_and_sibling_price(board):
    read, state, x, y, called = board
    assert read()["line"] == 25
    y["line"] = 26.5
    assert read()["line"] == 26.5
    x.update(grade="Lean", p=.51)
    assert read()["grade"] == "Lean" and read()["p"] == .51
    state["gen"] += 1
    read()
    assert len(called) == 3  # an identical rebuild can share its trace
    x["graded_at"] = "2026-12-15T14:08:00Z"
    read()
    assert len(called) == 4


def test_board_republished_between_lookups_never_mixes_app_quotes(board, monkeypatch):
    read, state, x, y, called = board
    original = wa.record_of

    def publish_during_lookup(row):
        if not state.get("changed"):
            state.update(changed=True, gen=2,
                         index={**state["index"], ("underdog", "456"): dict(y, line=32)})
        return original(row)

    monkeypatch.setattr(wa, "record_of", publish_during_lookup)
    assert read()["line"] == 25
    assert read()["line"] == 32
