"""A new balanced ID can arrive before its first grade in the very same feed read."""
from copy import deepcopy
from datetime import datetime, timezone
import time

import pytest
import cs2_line_watch as watch

import prizepicks
import server
import site_watch  # noqa: F401  (activates the private watch observer)
import underdog
import workspace_api as api
from tests.test_cs2_balanced_1226 import feed
from tests.workspace_fixture import row


@pytest.fixture
def replacement(monkeypatch):
    monkeypatch.setenv("SCOUT_CS2_UD_BALANCED", "1")
    clock = time.time() - 1
    raw = feed("kills", "replacement", 30.5, "1.04", ".91")
    rows = underdog.parse(raw)
    item, = rows
    live = dict(at=clock, rows=rows, error=None)
    monkeypatch.setattr(underdog, "_BOARD", live)
    monkeypatch.setattr(underdog, "_IDS", underdog.ids_of(raw))
    monkeypatch.setattr(underdog, "board", lambda **kwargs: live)
    monkeypatch.setattr(prizepicks, "board", lambda **kwargs: dict(at=clock, rows=[], error=None, state="ok"))
    monkeypatch.setattr(server, "BOARD", {})
    monkeypatch.setattr(server, "_GB", {})
    monkeypatch.setattr(server, "_GB_READY", {}, raising=False)
    monkeypatch.setattr(server, "_closing_observe", lambda *args: None)
    monkeypatch.setattr(server, "awp_role", lambda *args: (False, ""))
    monkeypatch.setattr(server, "_row_match_id", lambda *args: "game")
    monkeypatch.setattr(api, "_SNAP", dict(gen=0, index={}, at=0, body=None, last={}, feeds={}))
    monkeypatch.setattr(api, "_HITS_FILL", {"srv": None})
    monkeypatch.setattr(watch, "_CURRENT", {})
    monkeypatch.setenv("SCOUT_SITE_WATCH", "1")
    monkeypatch.setenv("SCOUT_GRADE_EVERY", "0")
    watch.observe("underdog", raw, rows, underdog.ids_of(raw))
    g = row(item["id"], "underdog", item["player"], item["team"], item["opponent"], item["line"],
            "More", .63, 7, item["start"], prop="kills", scope="12",
            at=clock, graded_at=datetime.fromtimestamp(clock, timezone.utc).isoformat(timespec="seconds"), graded_sides={"under": True, "over": True})
    return item, g


@pytest.mark.parametrize("old", ["new", "moved", "reopened", "held"])
def test_replacement_grade_does_not_wait_behind_a_pregrade_board(replacement, old):
    item, fresh = replacement
    if old == "moved":
        server.BOARD[item["id"]] = dict(fresh, graded_line=29.5)
    elif old == "reopened":
        server.BOARD[item["id"]] = dict(fresh, graded_sides={"under": False})
    elif old == "held":
        server.BOARD[item["id"]] = dict(state="HELD", held=True, graded_line=30.5)
    assert not server.graded_board("underdog")["rows"]
    untouched = server.graded_board("prizepicks")
    server._publish_cs2_grade(item, fresh)
    api._build(server)
    c = watch.coverage(server, time.time())["underdog"][1]["kills"]
    assert c["graded"] == c["board"] == c["member"] == 1 and not c["lost_board"]
    current = server.graded_board("underdog")
    assert server.graded_board("prizepicks") is untouched
    assert [(r["id"], r["line"], r["higher"], r["lower"]) for r in current["rows"]] == [
        ("replacement", 30.5, 1.04, .91)]
    server._publish_cs2_grade(item, deepcopy(fresh))
    assert server.graded_board("underdog") is current


@pytest.mark.parametrize("held", [dict(state="HELD", held=True), dict(state="SHADOW", shadow=True), dict(state="RETRY")])
def test_hidden_grade_cannot_open_a_missing_line(replacement, held):
    item, fresh = replacement
    before = server.graded_board("underdog")
    server._publish_cs2_grade(item, dict(held, graded_line=30.5))
    assert server.graded_board("underdog") is before
    api._build(server)
    c = watch.coverage(server, time.time())["underdog"][1]["kills"]
    assert c["member"] == 0 and c["graded"] == 0
    assert c["pending" if held["state"] == "RETRY" else "held"] == 1


@pytest.fixture(params=["prizepicks", "underdog"])
def live_grade(request, replacement, monkeypatch):
    book = request.param
    item, fresh = replacement
    if book == "prizepicks":
        item, = prizepicks.rows_from([dict(line_id="replacement", market="kills", maps="1-2", stat="MAPS 1-2 Kills",
                                           player=item["player"], team=item["team"], opponent=item["opponent"],
                                           line=item["line"], start_time=item["start"], higher=1, lower=1)])
        assert item["book"] == book and item["id"] == "pp:replacement"
        live = dict(at=fresh["at"], rows=[item], error=None, state="ok")
        monkeypatch.setattr(prizepicks, "board", lambda **kwargs: live)
        fresh = dict(fresh, book=book, id=item["id"])
    monkeypatch.setattr(server.letter_containment, "state", lambda sport: {"contained": False})
    monkeypatch.setenv("SCOUT_UNITS_ALL", "0")
    server._publish_cs2_grade(item, fresh)
    assert len(server.graded_board(book)["rows"]) == 1
    return book, item, fresh


@pytest.mark.parametrize("why", ["bench", "shadow", "outage", "not_found"])
def test_withdrawn_grade_expires_only_its_book_once(live_grade, why):
    book, item, fresh = live_grade
    other = "prizepicks" if book == "underdog" else "underdog"
    untouched = server.graded_board(other)
    blocked = {"bench": server.avail_hold_row(item, {}),
               "shadow": server._shadow_row(item, {}, fresh, fresh),
               "outage": server.outage_placeholder(fresh, item),
               "not_found": {"at": time.time(), "state": "NOT FOUND"}}[why]
    server._publish_cs2_grade(item, blocked)
    after = server.graded_board(book)
    assert not after["rows"]
    server._publish_cs2_grade(item, dict(blocked, at=time.time() + 1))
    assert server.graded_board(book) is after
    assert server.graded_board(other) is untouched
    server._publish_cs2_grade(item, fresh)
    assert len(server.graded_board(book)["rows"]) == 1


@pytest.mark.parametrize("cause", [dict(projection_source="HLTV database unreachable"), dict(odds_transient=True)])
def test_first_kept_retry_vetoes_own_stake_until_recovery(live_grade, cause):
    book, item, fresh = live_grade
    initial = server.graded_board(book)
    assert api.record_of(initial["rows"][0])["scout"]["units"] > 0
    kept = server.keep_last_hltv_grade(fresh, cause, item)
    server._publish_cs2_grade(item, kept)
    during = server.graded_board(book)
    record = api.record_of(during["rows"][0])
    assert record["state"]["kind"] == "held"
    assert record["scout"]["units"] == 0 and record["scout"]["no_stake"] == "model_zero"
    again = server.keep_last_hltv_grade(kept, cause, item)
    server._publish_cs2_grade(item, dict(again, hltv_retry="later"))
    assert server.graded_board(book) is during
    server._publish_cs2_grade(item, fresh)
    restored = api.record_of(server.graded_board(book)["rows"][0])
    assert restored["state"]["kind"] == "ok" and restored["scout"]["units"] > 0


def test_known_withdrawal_prunes_while_unknown_source_keeps_last(live_grade):
    book, item, fresh = live_grade
    live = (prizepicks if book == "prizepicks" else underdog).board()
    before = server.graded_board(book)
    assert server.prune_board({book: dict(rows=[], state="failed", error="offline")}) == 0
    assert server.graded_board(book) is before
    live.update(rows=[], state="empty")
    assert server.prune_board({book: live}) == 1
    assert not server.graded_board(book)["rows"]


def test_repeated_grade_clocks_do_not_rebuild_but_changed_constraints_do(live_grade):
    book, item, fresh = live_grade
    cached = server.graded_board(book)
    for i in range(20):
        server._publish_cs2_grade(item, dict(fresh, at=i, graded_at=str(i), nf_retries=i % 3))
    assert server.graded_board(book) is cached
    for change in (dict(units=0), dict(available=False), dict(graded_sides={"over": True, "under": False})):
        fresh = dict(fresh, **change)
        server._publish_cs2_grade(item, fresh)
        updated = server.graded_board(book)
        assert updated is not cached
        cached = updated
    assert not cached["rows"]


def test_a_real_absence_after_admission_still_alerts(replacement, monkeypatch):
    item, fresh = replacement
    server._publish_cs2_grade(item, fresh)
    original = server.board_payload
    monkeypatch.setattr(server, "board_payload", lambda book: dict(original(book), rows=[]))
    api._build(server)
    counts = watch.coverage(server, time.time())["underdog"][1]
    assert counts["kills"]["lost_board"] == 1 and watch.summary(counts)[0] == 1


def test_concurrent_readers_share_one_rebuild_after_a_hold(live_grade, monkeypatch):
    from concurrent.futures import ThreadPoolExecutor
    book, item, fresh = live_grade
    original, calls = server.board_payload, []

    def counted(name):
        calls.append(name)
        return original(name)

    monkeypatch.setattr(server, "board_payload", counted)
    server._publish_cs2_grade(item, server.avail_hold_row(item, {}))
    with ThreadPoolExecutor(max_workers=8) as pool:
        docs = list(pool.map(server.graded_board, [book] * 64))
    assert calls == [book] and all(d is docs[0] and not d["rows"] for d in docs)
