"""A CS2 quote id may be reused across markets and even players. No database or server."""
import json
import threading

import pytest

import workspace_api as api


@pytest.fixture
def board(monkeypatch):
    monkeypatch.setattr(api, "_HITS_DOC", dict(body=None, lock=threading.Lock(), at=0, ttl=60))
    monkeypatch.setattr(api.workspace_h2h, "board_enabled", lambda: False)
    monkeypatch.setenv("SCOUT_RESEARCH_1220", "1")
    monkeypatch.setattr(api, "_hits_kick", lambda *args: None)
    reads = []

    def history(srv, x, full):
        reads.append(x["id"])
        return {"ser": [{"value": x["final"]}]}
    monkeypatch.setattr(api, "_history", history)
    row = dict(line=10.5, l10_n=10, l10_over=5, l10_push=0, player_id=2, nick="One",
               match_slug="hltv-1", team="Blue", opponent="Red", start="2026-01-01T12:00:00Z",
               prop="kills", scope="12")
    index = {("underdog", "a"): dict(row, id="a", final=9), ("underdog", "b"): dict(row, id="b", final=8)}
    before = json.loads(api._hits_doc(None, {"index": index}))
    assert before["complete"] and len(before["rows"]) == 2
    reads.clear()
    return index, reads


@pytest.mark.parametrize("change", [
    dict(player_id=9), dict(nick="Two"), dict(team="Green"), dict(opponent="Violet"),
    dict(match_id="canonical-2"), dict(match_slug="hltv-2"), dict(settle_slug="hltv-3"),
    dict(scope="1"), dict(prop="hs"), dict(start="2026-01-01T13:00:00Z"), dict(line=12.5),
    dict(l10_over=4), dict(l10_n=9), dict(l10_push=1),
])
def test_changed_rows_are_removed_immediately_and_refilled_once(board, change):
    source, reads = board
    key = ("underdog", "a")
    snap = {"index": {**source, key: dict(source[key], final=15, **change)}}
    assert api._hits_key(snap)[1] != api._hits_key({"index": source})[1]
    # While another pass holds the lock a request may reuse only this board's unchanged cells.
    with api._HITS_DOC["lock"]:
        first = api._hits_request(None, snap)
        assert first is api._hits_request(None, snap)
        assert json.loads(api._hits_doc(None, snap)) == json.loads(first)
        waiting = json.loads(first)
        assert not waiting["complete"] and set(waiting["rows"]) == {"underdog|b"}
        assert not reads
    filled = json.loads(api._hits_doc(None, snap))
    assert reads == ["a"] and filled["complete"]
    assert filled["rows"]["underdog|a"]["trend"][0] == 15
    assert filled["rows"]["underdog|b"]["trend"][0] == 8
    assert json.loads(api._hits_request(None, snap)) == filled


def test_new_offers_keep_verified_rows_and_remove_gone_ones(board):
    source, reads = board
    retained = ("underdog", "b")
    snap = {"index": {retained: dict(source[retained]), ("prizepicks", "c"): dict(source[retained], id="c")}}
    assert set(json.loads(api._hits_request(None, snap))["rows"]) == {"underdog|b"}
    assert json.loads(api._hits_doc(None, snap))["complete"] and reads == ["c"]


def test_missing_result_cannot_restore_a_previous_player(board, monkeypatch):
    source, _ = board
    key = ("underdog", "a")
    replacement = {"index": {key: dict(source[key], player_id=99)}}
    monkeypatch.setattr(api, "_history", lambda *args, **kwargs: None)
    assert not json.loads(api._hits_doc(None, replacement))["rows"]
    assert not json.loads(api._hits_request(None, replacement))["rows"]


def test_rebuilt_unchanged_rows_do_not_repeat_history_reads(board, monkeypatch):
    source, reads = board
    snap = {"index": {k: dict(v, graded_at="later") for k, v in source.items()}}
    assert json.loads(api._hits_doc(None, snap))["complete"] and not reads
    monkeypatch.setenv("SCOUT_RESEARCH_1220", "0")
    unlabelled = json.loads(api._hits_doc(None, snap))
    assert all("trend" not in row for row in unlabelled["rows"].values())
