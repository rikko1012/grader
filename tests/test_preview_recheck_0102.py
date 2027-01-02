"""The All board can reuse a league read without advancing the price, grade or polling clock."""
from contextlib import nullcontext
import time

import pytest

import board_first as bf
import league_ready as lr
import server
import workspace_newsports as wn
from tests.test_league_ready_1223 import site  # noqa: F401
from tests.test_preview_parallel_0102 import batch  # noqa: F401


@pytest.fixture
def available(site, monkeypatch):
    monkeypatch.setenv("SCOUT_PREVIEW_RECHECK_0102", "1")
    monkeypatch.setattr(lr, "_first_page", lambda *a: None)
    monkeypatch.setattr(lr.membudget, "optional_turn", lambda *a: nullcontext(True))
    monkeypatch.setattr(bf, "get", lambda *a: None)
    calls = []
    monkeypatch.setattr(bf, "note", lambda *a: calls.append(a) or True)
    e = site["get"]("nhl")
    assert e and site["n"] == 1
    site["now"][0] += 2
    return site, e, wn._SNAP["nhl"], calls


def test_late_all_request_reuses_exact_publication_and_keeps_due_work(available):
    st, e, snap, calls = available
    e["proof_until"] = snap["at"] + 30
    before = dict(e)
    lr._DUE.add("nhl")

    def no_io(*a):
        pytest.fail("a fresh board already supplied this preview")
    assert lr.refresh(server, "nhl", st["make"], no_io)
    assert st["n"] == 1 and len(calls) == 1
    _, sport, body, source, held, until = calls[0]
    assert sport == "nhl" and body == snap["body"] and held == (e["same"], e["have"])
    assert source == snap and source is not snap and until == e["proof_until"]
    assert before == e and "nhl" in lr._DUE
    snap["at"] = st["now"][0]
    assert source["at"] == e["snap_at"]


@pytest.mark.parametrize("why", ["scope", "due", "proof", "hold", "quote", "lost", "date", "cost", "reading", "switch"])
def test_reuse_never_rescues_unconfirmed_rows(available, monkeypatch, why):
    st, e, snap, calls = available
    if why == "scope":
        st["put"]("nhl", n=2)
    elif why == "due":
        st["now"][0] = snap["at"] + lr.FRESH_S
    elif why == "proof":
        e["proof_until"] = st["now"][0] + 2
    elif why == "hold":
        snap["hold_rev"] = 3
    elif why == "quote":
        snap["price_due"] = st["now"][0]
    elif why == "lost":
        e["have"] = frozenset({"no-longer-active"})
    elif why == "date":
        snap["at"] += 1
    elif why == "cost":
        monkeypatch.setattr(lr.membudget, "optional_turn", lambda *a: nullcontext(False))
    elif why == "reading":
        def moved(*a):
            snap["hold_rev"] = 2
            return snap["body"]
        monkeypatch.setattr(lr, "_text", moved)
    elif why == "switch":
        monkeypatch.setenv("SCOUT_PREVIEW_RECHECK_0102", "0")
    assert not lr._supply_preview(server, "nhl")
    assert not calls


def test_scheduled_warming_still_checks_its_source(available):
    st, e, snap, calls = available
    reads = []
    assert lr.refresh(server, "nhl", st["make"], lambda *a: reads.append(a) or snap, scheduled=True)
    assert reads and not calls


@pytest.mark.parametrize("state", ["packed", "pending", "cutting", "old", "none", "switched"])
def test_queue_checks_again_after_another_league_takes_time(batch, monkeypatch, state):
    monkeypatch.setenv("SCOUT_PREVIEW_RECHECK_0102", "0" if state == "switched" else "1")
    calls = []
    ticket = bf._FETCHING["nhl"] = object()
    monkeypatch.setattr(bf, "get", lambda *_: {} if state in ("packed", "switched") else None)
    monkeypatch.setattr(bf, "wants", lambda *_: False)
    if state == "pending":
        bf._PENDING["nhl"] = (time.time() + 30,)
    if state in ("cutting", "old"):
        bf._CUTTING["nhl"] = (time.time() + 30, time.monotonic() + (-1 if state == "old" else 20))
    bf._fetch(server, ["nhl"], lambda *a: calls.append(a), ticket)
    assert not bf._FETCHING
    assert bool(calls) == (state in ("old", "none", "switched"))
    assert bool(calls) == ("nhl" in bf._FAILED)
