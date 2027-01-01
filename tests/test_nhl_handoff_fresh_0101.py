"""A restart cannot revive rejected NHL bytes or renew a hard deadline."""
import threading
from types import SimpleNamespace

import pytest

import board_handoff as bh
import league_ready as lr
import server
import workspace_api as api
import workspace_newsports as wn
import workspace_ready as wr
from tests.test_league_ready_1223 import site  # noqa: F401
from tests.test_nhl_comparison_grace_1230 import board  # noqa: F401


@pytest.fixture
def restart(tmp_path, monkeypatch):
    bh.reset()
    monkeypatch.setenv("SCOUT_BOARD_HANDOFF", "1")
    monkeypatch.setenv("SCOUT_LEAGUES_READY", "1")
    monkeypatch.setattr(bh, "_CODE", ["same-program"])
    monkeypatch.setattr(wr, "_READY", {})
    monkeypatch.setattr(server, "_RESULTS", {})
    monkeypatch.setattr(api, "_sport_q", lambda *_: "nhl")
    monkeypatch.setattr(api, "_v3_request", lambda *_: True)

    def start():
        bh.save(server, tmp_path)
        bh.reset()
        lr.reset()
        wn.reset()
        bh.load(tmp_path)
        # The new process has no finished board yet. Never start a real read.
        monkeypatch.setattr(lr, "_RUNS", {"nhl": threading.Event()})
        monkeypatch.setattr(bh, "FIRST_WAIT_S", 0)
    yield start
    bh.reset()


def read(tag=None):
    h = SimpleNamespace(headers={"If-None-Match": tag} if tag else {}, _br_body=lambda: False,
                        send=lambda status, body, *args, **kw: (status, body))
    return api.get_board(h, server, {"sport": "nhl"}, None, None, "board")


def note(body, snap):
    tag, br = server.compress_br(body, "application/json")
    server._RESULTS["!br", ("ws_board", "nhl")] = (snap["at"], (body, tag), br)
    bh.note("nhl", body, snap)
    return tag


@pytest.mark.parametrize("retired", [True, False], ids=["retired", "new_hold"])
@pytest.mark.parametrize("also_noted", [False, True])
def test_rejected_answer_cannot_return_through_either_cache(board, restart, retired, also_noted):
    site, snap, _, _, _, publish = board
    entry = publish()
    if also_noted:
        note(lr._text(server, entry), snap)
    if retired:
        entry["nhl_retired"] = True
    else:
        snap["hold_rev"] += 1
    assert lr._why_not("nhl", entry, site["now"][0])
    restart()
    assert (read()[0], read(entry["etag"])[0]) == (503, 503)


def test_comparison_end_is_hard_even_while_research_is_current(board, restart):
    site, _, _, end, _, publish = board
    entry = publish()
    assert entry["hard"] == end < entry["proof_until"]
    restart()
    site["now"][0] = end - .001
    assert read() == (200, lr._text(server, entry))
    assert read(entry["etag"])[0] == 304
    site["now"][0] = end
    assert (read(entry["etag"])[0], read()[0]) == (503, 503)


@pytest.mark.parametrize("drop", [False, True], ids=["proof_elapsed", "dropped"])
def test_recheck_after_decompression(board, restart, monkeypatch, drop):
    site, snap, _, end, _, publish = board
    snap["history_until"] = end - 1
    entry = publish()
    restart()
    assert bh._KEPT["nhl"]["proof_until"] == entry["proof_until"] == end - 1
    unpack = server.brotli.decompress

    def slow(data):
        body = unpack(data)
        if drop:
            bh.drop("nhl")
        else:
            site["now"][0] = entry["proof_until"]
        return body
    monkeypatch.setattr(server.brotli, "decompress", slow)
    assert (read(entry["etag"])[0], read()[0]) == (503, 503)
    assert not bh.STATS["sent"]


@pytest.mark.parametrize("ends_in", [-1, 0, 1])
def test_note_only_never_discards_an_expired_price_deadline(board, restart, ends_in):
    site, snap, *_ = board
    end = snap["price_due"] = site["now"][0] + ends_in
    tag = note(snap["body"], snap)
    restart()
    if ends_in > 0:
        assert read() == (200, snap["body"])
        assert read(tag)[0] == 304
        site["now"][0] = end
    assert (read(tag)[0], read()[0]) == (503, 503)


@pytest.mark.parametrize("phase", ["before_save", "during_save"])
def test_prices_replaced_without_changing_board_text(board, restart, monkeypatch, phase):
    site, snap, _, _, _, publish = board
    entry = publish()
    original = bh.state_of

    def change(sport):
        snap["price_due"] = site["now"][0] + 1
        return original(sport)

    if phase == "before_save":
        change("nhl")
    else:
        monkeypatch.setattr(bh, "state_of", change)
    restart()
    site["now"][0] += 1
    assert read(entry["etag"])[0] == 503


def test_legacy_price_cannot_borrow_another_publications_deadline(board, restart):
    site, snap, _, end, _, publish = board
    old = lr._text(server, publish())
    lr.reset()
    tag = note(old, snap)  # different bytes object from the supplemental cache
    restart()
    site["now"][0] = end
    assert read(tag)[0] == 503


def test_detached_note_is_not_proof_of_a_current_board(board, restart):
    _, snap, *_ = board
    tag = note(snap["body"], snap)
    wn._SNAP.pop("nhl")
    restart()
    assert read(tag)[0] == 503


def test_final_hold_lookup_cannot_revalidate_an_expired_comparison(board, restart, monkeypatch):
    site, _, _, end, _, publish = board
    entry = publish()
    restart()
    site["now"][0] = end - 2
    unpack, state = server.brotli.decompress, bh.state_of

    def slow_decompress(body):
        site["now"][0] = end - .5
        return unpack(body)

    def slow_holds(sport):
        if site["now"][0] >= end - .5:
            site["now"][0] = end
        return state(sport)

    monkeypatch.setattr(server.brotli, "decompress", slow_decompress)
    monkeypatch.setattr(bh, "state_of", slow_holds)
    assert read(entry["etag"])[0] == 503
    assert site["now"][0] == end and not bh.STATS["sent"]


@pytest.mark.parametrize("legacy", [False, True])
def test_unchanged_receipt_does_not_renew_or_discard_the_saved_board(board, restart, legacy):
    site, snap, _, end, _, publish = board
    original = snap["at"]
    if legacy:
        snap["price_due"] = end
        tag = note(snap["body"], snap)
    else:
        tag = publish()["etag"]
    site["now"][0] = snap["at"] = original + 1
    restart()
    assert read(tag)[0] == 304
    assert bh._KEPT["nhl"]["snap_at"] == original
    site["now"][0] = end
    assert read(tag)[0] == 503


def test_previous_expiry_timer_cannot_clear_a_new_generation(board, restart, monkeypatch):
    _, _, _, _, _, publish = board
    timers = []

    def remember(seconds, callback):
        assert seconds == wr.BOARD_S
        return SimpleNamespace(start=lambda: timers.append(callback))

    monkeypatch.setattr(threading, "Timer", remember)
    publish()
    restart()
    assert "nhl" in bh._KEPT and len(timers) == 1
    bh.reset()
    bh._KEPT["nba"] = newer = {"etag": "next"}
    timers[0]()
    assert bh._KEPT.get("nba") is newer
