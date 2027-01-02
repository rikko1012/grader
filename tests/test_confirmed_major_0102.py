"""When a major poll is unchanged, never make the reader wait for a new grade pass."""
import time

import pytest

import workspace_ready as ready
import workspace_sports as sports
from tests.test_board_nowait_1231 import key, shown, w


def renewed(w):
    w.answer()
    e = ready._READY[w.sport]
    now = time.time()
    snap = sports._SNAP[w.sport]
    e["snap_at"] = snap["at"] = now - ready.BOARD_S - 5
    for at in (now - 75, now - 10):
        snap.update(_poll_chain=sports._poll_chain(snap, at), at=at)
    return e, snap


def test_same_generation_answers_while_working_and_preserves_times(w, monkeypatch):
    e, snap = renewed(w)
    e["at"] = ready._ENDED[w.sport] = time.time() - 10
    first = e["snap_at"], e["until"], e["proof_until"], e["at"]
    monkeypatch.setattr(ready, "_start", lambda *a, **k: None)
    monkeypatch.setattr(ready, "_replacement", lambda *a: pytest.fail("must not wait"))
    got = w.answer()
    assert got["body"] is e["body"]
    assert len(w.made) == 1
    assert first == (e["snap_at"], e["until"], e["proof_until"], e["at"])
    assert ready._due(w.srv, w.sport, e, time.time(), ready.WARM_AGE_S)


def test_retired_line_still_leaves(w):
    e, snap = renewed(w)
    k = key(w.rows[4])
    w.withdraw(k)
    assert k not in shown(ready._deliver(w.srv, w.sport, e))


@pytest.mark.parametrize("case", ("disabled", "failed", "other_index", "new_generation", "gap", "clock",
                                  "too_old", "stale_poll", "bad_chain", "no_index", "new_body"))
def test_no_guessing_at_freshness(w, monkeypatch, case):
    e, snap = renewed(w)
    if case == "disabled":
        monkeypatch.setenv("SCOUT_CONFIRMED_MAJOR_0102", "0")
    elif case == "failed":
        snap.pop("_poll_chain")
    elif case == "other_index":
        snap["index"] = dict(snap["index"])
    elif case == "new_generation":
        snap["gen"] += 1
    elif case == "gap":
        snap.update(_poll_chain=((e["snap_at"] + 10, None), *snap["_poll_chain"][1:]))
    elif case == "clock":
        future = time.time() + 500
        snap.update(at=future, _poll_chain=sports._poll_chain(snap, future))
    elif case == "too_old":
        e["snap_at"] = time.time() - ready.BOARD_S - 61
        snap.update(_poll_chain=((e["snap_at"], None), *snap["_poll_chain"][1:]))
    elif case == "stale_poll":
        snap["at"] = time.time() - 81
        snap["_poll_chain"] = (snap["_poll_chain"][0], snap["at"], snap["gen"], None)
    elif case == "bad_chain":
        snap["_poll_chain"] = (None, snap["at"], snap["gen"], None)
    elif case == "no_index":
        snap.pop("index")
    elif case == "new_body":
        snap["at"] += .001
    assert ready._deliver(w.srv, w.sport, e) is None


def test_new_generation_during_cut_rejects_old_document(w, monkeypatch):
    e, snap = renewed(w)
    w.withdraw(key(w.rows[2]))
    compress = w.srv.compress_br

    def publish(*a):
        w.primary(2)
        return compress(*a)
    monkeypatch.setattr(w.srv, "compress_br", publish)
    assert ready._deliver(w.srv, w.sport, e) is None
