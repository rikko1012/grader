"""Only the current shortened hockey board can cross a restart."""
import json
import threading
import time
from types import SimpleNamespace

import pytest

import board_handoff as bh
import league_cut
import league_ready as lr
import server
import workspace_api as api
import workspace_newsports as wn
import workspace_ready as wr
from tests.test_league_cut_1231 import STARTING, drop_one, evening, key, opened  # noqa: F401


@pytest.fixture
def shortened(evening, monkeypatch):
    clock = [time.time()]
    monkeypatch.setattr(time, "time", lambda: clock[0])
    monkeypatch.setattr(bh, "_CODE", ["same-program"])
    monkeypatch.setattr(wr, "_READY", {})
    evening.lines["underdog", 2, "goals"]["ends"] = clock[0] + 42
    opened(evening)
    owner = lr._READY["nhl"]
    clock[0] += 1
    drop_one(evening)()
    evening.publish()
    cut = league_cut.serve(server, "nhl", (owner,))
    assert cut and league_cut.current("nhl", owner, clock[0]) is cut
    assert clock[0] < cut["until"] < owner["snap_at"] + wr.BOARD_S
    return clock, owner, cut


def read(tag=None):
    h = SimpleNamespace(headers={"If-None-Match": tag} if tag else {}, _br_body=lambda: False,
                        send=lambda status, body, *a, **kw: (status, body))
    return api.get_board(h, server, {"sport": "nhl"}, None, None, "board")


def test_short_copy_revalidates_only_until_its_own_price_ends(shortened, evening, tmp_path, monkeypatch):
    clock, owner, cut = shortened
    row, = bh.save(server, tmp_path)
    assert row["etag"] == cut["etag"] != owner["etag"]
    assert row["until"] == row["proof_until"] == cut["until"]
    accepted = lr._text(server, cut)
    doc = json.loads(accepted)
    assert doc["partial"] == 1 and evening.id("prizepicks", 1, "points") not in set(map(key, doc["records"]))
    lr.reset()
    wn.reset()
    assert bh.load(tmp_path) == ["nhl"]
    with monkeypatch.context() as m:
        # A fresh local build is pending. A failed handoff must request a retry.
        m.setattr(lr, "_RUNS", {"nhl": threading.Event()})
        m.setattr(bh, "FIRST_WAIT_S", 0)
        clock[0] = cut["until"] - .001
        assert read(owner["etag"]) == (200, accepted)
        assert read(cut["etag"])[0] == 304
        clock[0] = cut["until"]
        assert read(cut["etag"]) == read() == STARTING


@pytest.mark.parametrize("replace", [False, True], ids=["new_publication", "new_short_copy"])
def test_publication_during_save_cannot_restore_either_old_copy(shortened, evening, tmp_path, monkeypatch, replace):
    clock, owner, cut = shortened
    changes, state = [], bh.state_of

    def note_current():
        snap = wn._SNAP["nhl"]
        body = snap["body"]
        tag, br = server.compress_br(body, "application/json")
        server._RESULTS["!br", ("ws_board", "nhl")] = (snap["at"], (body, tag), br)
        bh.note("nhl", body, snap)
        with monkeypatch.context() as m:
            m.setattr(lr, "_READY", {})
            assert dict(bh._answers(server, clock[0]))["nhl"]["etag"] == tag

    def advance(sport):
        digest = state(sport)
        if sport == "nhl" and not changes:
            # Equal receipt times force the check to distinguish publications.
            evening.lines.pop(("underdog", 3, "points"))
            evening.publish()
            changes.append(league_cut.serve(server, sport, (owner,)) if replace else None)
        return digest

    note_current()
    monkeypatch.setattr(bh, "state_of", advance)
    saved = bh.save(server, tmp_path)
    assert len(changes) == 1 and wn._SNAP["nhl"]["pub"] != cut["pub"]
    assert league_cut.current("nhl", owner, clock[0]) is changes[0]
    if replace:
        assert changes[0] and changes[0]["etag"] != cut["etag"]
    else:
        note_current()
        assert "nhl" not in dict(bh._answers(server, clock[0]))
    assert saved == [] and bh.load(tmp_path) == []
    assert bh.first("nhl") is None
