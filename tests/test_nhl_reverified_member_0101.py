"""NHL withheld forecasts stay withheld from disk through the member card."""
from contextlib import closing
from copy import deepcopy
import json
import sqlite3
from types import SimpleNamespace

import pytest

from offer_contracts import nhl_reverified as proof
from sports.new_sports import current_quotes as quotes, forecast, member, member_research, store
from sports.tests.test_nhl_position_1227 import seal
from sports.tests.test_nhl_reverified_0101 import case, NOW, UD, at


@pytest.fixture()
def board(tmp_path, monkeypatch):
    o, receipt, events, players, boxes = case()
    root = tmp_path / "nhl"
    store.append(root / "history.db", boxes)
    sibling = seal(dict(o, offer_id="new", stat="shots_on_goal", label="Shots on Goal", line=2.5))
    rid = member.row_id("nhl", UD, o["offer_id"])
    with closing(sqlite3.connect(tmp_path / forecast.DB_NAME)) as con, con:
        con.execute("CREATE TABLE forecasts(id, payload, sport, platform, offer_id, version, status, forecast_at)")
        con.execute("INSERT INTO forecasts VALUES(?,?,?,?,?,?,?,?)",
                    ("nsf-" + "1"*32, json.dumps(receipt), "nhl", UD, o["offer_id"],
                     forecast.VERSION, "ok", receipt["forecast_at"]))
    env = {member.SNAPSHOT_ENV:"1", member.switch_name("nhl"):"1", "SCOUT_MEMBER_WORKLOAD":"0",
           "SCOUT_QUOTE_HISTORY":"1", "SCOUT_RESEARCH_1220":"1", quotes.SWITCH:"1", proof.SWITCH:"1"}
    for k, v in env.items():
        monkeypatch.setenv(k, v)
    monkeypatch.setenv("SCOUT_PP_LADDERS", "0")
    monkeypatch.setenv("SPORTS_NHL_WINDOW_REUSE", "0")
    monkeypatch.setattr(member, "_BOARD", {})
    monkeypatch.setattr(member, "_READ", {})
    monkeypatch.setattr(quotes, "_CACHE", {})
    monkeypatch.setattr(member, "source_success", lambda *a: NOW.timestamp()-12)
    monkeypatch.setattr(member_research.discover, "load", lambda *a: (events, players))
    calls, read = [], store.history

    def counted(*args, **kwargs):
        calls.append(args[2])
        return read(*args, **kwargs)

    monkeypatch.setattr(store, "history", counted)

    def save(when=-2, alone=False, **changes):
        offers = [dict(o, observed_at=at(when), **changes)]
        if not alone:
            offers.append(dict(sibling, observed_at=at(when)))
        data = dict(sport="nhl", inventory_v=1, platform=UD, received=len(offers), inventory_rows=len(offers),
                    built_at=at(when), offers=offers)
        member.write(root / "underdog-offers.json", data)

    def build(**extra):
        result = member.build(tmp_path, "nhl", now=NOW, env={**env, **extra})
        member.write(root / member.SNAPSHOT_NAME, result)
        return result

    def fetch(**extra):
        status, body = member.board(tmp_path, "nhl", now=NOW, env={**env, **extra})
        assert status == 200, body
        return json.loads(body)

    save()
    return SimpleNamespace(save=save, build=build, fetch=fetch, calls=calls, receipt=receipt, offer=o, rid=rid,
                           env=env, boxes=boxes)


def test_worker_member_web_current_boxes_on_pending_only(board, monkeypatch):
    import workspace_newsports as web
    b = board
    off = b.build(**{proof.SWITCH:"0"})
    assert proof.FIELD not in off and b.calls == [b.receipt["player_id"]]
    b.calls.clear()
    base = b.build()
    assert b.calls == [b.receipt["player_id"]]
    assert base["rows"] == off["rows"] and not any(r["row_id"] == b.rid for r in base["rows"])
    assert base["counts"]["forecast_stale"] == base["counts"]["withheld_transient"] == 1
    assert set(base[proof.FIELD]) == {b.rid}
    doc = b.fetch()
    assert doc[proof.FIELD] == base[proof.FIELD]
    pending, = [r for r in doc["rows"] if r["row_id"] == b.rid]
    assert set(pending) == {"row_id", "no_forecast", "offer", "quote"}
    assert pending["quote"]["missing_reason"] == "refresh_pending"
    monkeypatch.setattr(web, "time", SimpleNamespace(time=lambda: NOW.timestamp()+1))
    monkeypatch.setattr(web, "_SNAP", {})
    monkeypatch.setattr(web.remote, "call", lambda *a, **kw: (deepcopy(doc), "etag"))
    monkeypatch.setattr(web.remote, "same_on", lambda: True)
    assert web._build(None, "nhl")[0] == 200
    status, line = web.line_doc(None, "nhl", UD, b.rid, web._SNAP["nhl"])
    assert status == 200 and line["forecast"] is None
    rec = line["record"]
    assert rec["research_only"] and not rec["slip_ok"] and rec["scout"]["projection"] is None
    assert rec["history"]["l10"] == {"n":1, "over":1, "under":0, "push":0}
    assert [p["value"] for p in line["history"]["series"]] == [1]
    assert b.calls == [b.receipt["player_id"]]


def test_no_sibling_does_not_force_a_read(board):
    board.save(alone=True)
    assert proof.FIELD not in board.build() and board.calls == []


def test_newer_quotes_and_switches_never_reuse_bad_games(board, monkeypatch):
    b = board
    snapshot = b.build()
    initial = b.fetch()
    assert initial[proof.FIELD] == snapshot[proof.FIELD]
    for name in (proof.SWITCH, quotes.SWITCH, "SCOUT_RESEARCH_1220", "SCOUT_QUOTE_HISTORY"):
        assert proof.FIELD not in b.fetch(**{name:"0"})
        assert b.fetch()[proof.FIELD] == initial[proof.FIELD]
    monkeypatch.setenv(proof.SWITCH, "0")
    assert proof.FIELD not in b.fetch()
    monkeypatch.setenv(proof.SWITCH, "1")
    b.save(-1)
    assert b.fetch()[proof.FIELD] == initial[proof.FIELD]
    b.save(0, line=1.5)
    assert proof.FIELD not in b.fetch()
    assert b.calls == [b.receipt["player_id"]]


def test_exact_byte_bound(board):
    base = board.build()
    limit = member._size(base)
    packets = base.pop(proof.FIELD)
    member._append_reverified(base, packets, limit)
    assert proof.FIELD not in base
    member._append_reverified(base, packets, limit+128, spare=lambda: False)
    assert proof.FIELD not in base
    member._append_reverified(base, packets, limit+128)
    assert base[proof.FIELD] == packets
