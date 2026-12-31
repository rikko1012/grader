"""Only a transient CS2 archive read warrants refreshing a historical table."""
import json
import sqlite3
from types import SimpleNamespace

import pytest

import research_api as api
import research_cs2 as R
import research_focus as focus
import workspace_api as wa
from tests.test_matchup_board_pair_1231 import GAME, PICK


def test_narrow_offers_not_results(monkeypatch):
    seen = []
    past = dict(GAME, id=100, date="2026-12-04", player_id=75)
    monkeypatch.setattr(R, "opponent_rows", lambda _: {"series": [GAME, past]})
    monkeypatch.setattr(R, "prices", lambda: {})
    monkeypatch.setattr(focus, "_picks", lambda ids, **kw: seen.append((ids, kw)) or [PICK])
    data = focus._peer_doc(SimpleNamespace(_cs2_tonight=lambda *a: None), None, PICK)
    assert seen == [({"123"}, {"market": ("hs","12"), "player_ids": {32}})]
    rows = focus._public(data, "cs2", "similar", {})["data"]["rows"]
    assert len(rows) == 2
    assert [r.get("line") for r in rows] == [12.5, None]
    assert all(r["value"] == 8 for r in rows)


def test_opponent_groups_follow_fixture_not_date(monkeypatch):
    games = [GAME, dict(GAME, player_id=37, player="Other"), dict(GAME, id=124)]
    monkeypatch.setattr(R, "opponent_rows", lambda _: {"series": games})
    monkeypatch.setattr(R, "prices", lambda: {})
    monkeypatch.setattr(focus, "_picks", lambda ids, **kw: [])
    data = focus._peer_doc(SimpleNamespace(_cs2_tonight=lambda *a: None), None, PICK)
    rows = focus._public(data, "cs2", "similar", {})["data"]["rows"]
    assert len(rows) == 3
    # The newest series sorts first, irrespective of the loader order.
    assert [r["series_group"] for r in rows] == [1, 2, 2]
    assert {r["player"] for r in rows if r["series_group"] == 2} == {"Ace", "Other"}
    assert all(not {"id","player_id","match_id"}.intersection(r) for r in rows)


@pytest.mark.parametrize("failure", [OSError("device busy"), sqlite3.OperationalError("database locked"),
                                     sqlite3.OperationalError("CS2 picks archive timed out")])
def test_transient_states_keep_results_and_expire_fast(monkeypatch, failure):
    monkeypatch.setattr(api, "on", lambda: True)
    monkeypatch.setattr(wa, "_sport_q", lambda *a: "cs2")
    monkeypatch.setattr(focus, "_anchor_source", lambda *a: (PICK, {}, None))
    monkeypatch.setattr(focus, "_tag", lambda *a: {"player": "other"})
    monkeypatch.setattr(api, "_cs2_tonight", lambda *a: None)
    monkeypatch.setattr(R, "opponent_rows", lambda _: {"series": [GAME]})
    monkeypatch.setattr(R, "prices", lambda: {123: ("B Team","A Team",.385)})
    replies = iter([failure, [PICK], []])
    def archive(*a, **k):
        reply = next(replies)
        if isinstance(reply, Exception):
            raise reply
        return reply
    monkeypatch.setattr(focus, "_picks", archive)
    kept = []
    def shared(key, fn, ttl, wait):
        response = fn()
        kept.append(response[2] if len(response) == 3 else ttl)
        return response[:2]
    srv = SimpleNamespace(shared=shared, studio_rate_ok=lambda *a, **k: True)
    h = SimpleNamespace(send=lambda status, body, **k: (status, body))
    q = dict(sport="cs2", book="underdog", tab="similar", id="xx", revision="1")
    def payload():
        status, body = focus.get_focus(h, srv, q, "test", None, None)
        assert status == 200 and b"database" not in body
        return json.loads(body)["data"]
    partial, complete, empty = payload(), payload(), payload()
    assert kept == [1, 40, 40]
    assert partial.pop("archive_pending") is True
    assert partial == empty
    assert "archive_pending" not in complete and "archive_pending" not in empty
    a, b = partial["rows"][0], complete["rows"][0]
    assert a["value"] == b["value"] == 8 and a["win_p"] == b["win_p"] == .615
    assert a.get("line") is None and b["line"] == 12.5 and b["projection"] == 11.9
    assert a["maps"] == b["maps"] == ["Dust 2", "Mirage"]
