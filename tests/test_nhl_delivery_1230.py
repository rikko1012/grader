"""One delivery decision for a verified repair and the next member's request."""
import threading

import pytest

import board_handoff as bh
import league_ready as lr
import server
import supplemental_quotes as sq
import workspace_newsports as wn
import workspace_ready as wr
from tests.test_league_ready_1223 import site, text  # noqa: F401
from tests.test_nhl_repair_1229 import held  # noqa: F401


def _older_source(held, monkeypatch, age=93):
    s, old, new = held
    monkeypatch.setenv("SCOUT_BOARD_GRACE", "1")
    monkeypatch.setenv("SCOUT_LEAGUES_READY_WARM", "1")
    monkeypatch.setattr(bh, "FIRST_WAIT_S", 1)
    now = s["now"][0]
    # The old board aged out. The replacement is built from a newer source
    # that is still inside the normal 110 s age bound.
    snap = wn._SNAP["nhl"]
    snap.update(at=now-age, built_at=now-age-20, history_until=now+25, price_due=now+23)
    old.update(snap_at=now-120, at=now-119, hold_rev=snap["hold_rev"])
    assert lr._why_not("nhl", old, now) == "board too old"
    assert not lr._late_ok("nhl", old, "board too old", now)
    return s, old, new, snap


@pytest.mark.parametrize("age", [80, 93, 109.99])
def test_repaired_board_delivers_on_first_request_under_same_rule_as_second(held, monkeypatch, age):
    s, old, new, snap = _older_source(held, monkeypatch, age)
    clocks = (snap["at"], snap["built_at"], snap["history_until"], snap["price_due"])
    first = s["get"]("nhl")
    assert first is not old and first is lr._READY["nhl"]
    assert text(first) == new and s["n"] == 2
    assert s["get"]("nhl") is first and s["n"] == 2
    assert "nhl" in lr._DUE
    assert first["snap_at"] == clocks[0] and first["hard"] == min(clocks[2:])
    assert (snap["at"], snap["built_at"], snap["history_until"], snap["price_due"]) == clocks


@pytest.mark.parametrize("race", [
    "age_limit", "grace_off", "warming_off", "price", "receipt", "history",
    "document", "future", "new_hold", "new_source", "body", "different_ready", "deadline",
    "changed_switch", "unknown_prices"
])
def test_repair_never_extends_terms_or_accepts_another_publication(held, monkeypatch, race):
    s, old, new, snap = _older_source(held, monkeypatch)
    keep = lr._keep

    def changed(*args):
        e = keep(*args)
        now = s["now"][0]
        if race == "age_limit":
            s["now"][0] = e["snap_at"] + wr.BOARD_S
        if race == "grace_off":
            monkeypatch.setenv("SCOUT_BOARD_GRACE", "0")
        if race == "warming_off":
            monkeypatch.setattr(lr, "warm_on", lambda: False)
        if race == "price":
            snap["price_due"] = now
        if race == "receipt":
            e["proof_until"] = now
        if race == "history":
            snap["history_until"] = now
        if race == "document":
            snap["built_at"] = now - wn.SNAPSHOT_MAX_AGE_S
        if race == "future":
            snap["built_at"] = now + 1
        if race == "new_hold":
            snap["hold_rev"] += 1
        if race == "new_source":
            e["prices"] = ("earlier",)
        if race == "body":
            snap["body"] = b'{"records":[]}'
        if race == "different_ready":
            lr._READY["nhl"] = old
        if race == "deadline":
            e["until"] = now
        if race == "changed_switch":
            snap["price_flags"] = ("earlier generation",)
        if race == "unknown_prices":
            e["unknown_prices"] = True
        return e

    monkeypatch.setattr(lr, "_keep", changed)
    with pytest.raises(bh.NotYet):
        s["get"]("nhl")
    assert s["n"] == 2 and not lr._RUNS


def test_timeout_after_publication_checks_the_new_copy_without_waiting_again(held, monkeypatch):
    s, old, new, snap = _older_source(held, monkeypatch)
    signal = threading.Event()
    release = threading.Event()

    def slow(*args):
        signal.set()
        release.wait(4)

    def timeout(run):
        assert signal.wait(2)
        raise bh.NotYet()

    monkeypatch.setattr(lr, "_first_page", slow)
    monkeypatch.setattr(bh, "wait_first", timeout)
    try:
        actual = lr.answer(server, "nhl", s["make"])
        assert actual is not old and text(actual) == new
        assert s["n"] == 2
    finally:
        release.set()


def test_attached_comparison_cannot_expire_during_compression(held, monkeypatch):
    s, old, body, snap = _older_source(held, monkeypatch)
    now = s["now"][0]
    attached = body[:-1] + b',"comparison_rows":[{"offer":{"platform":"fixture"}}]}'
    sq._keep("nhl", body, None, None, now-20, now+.1, attached, hard=now+.1)
    compress = server.compress_br

    def slow(*args):
        s["now"][0] = now + .2
        return compress(*args)

    monkeypatch.setattr(server, "compress_br", slow)
    with pytest.raises(bh.NotYet):
        lr.answer(server, "nhl", lambda *_: (attached, snap))
    current = lr._READY["nhl"]
    assert lr._why_not("nhl", current, now+.2) == "document too old"
    assert current["hard"] == now+.1


@pytest.mark.parametrize("case", ["expire", "hold", "prices", "withdraw", "body", "replace"])
def test_last_observation_is_rechecked_after_the_price_read(held, monkeypatch, case):
    s, old, body, snap = _older_source(held, monkeypatch)
    current = lr._make(server, "nhl", s["make"])
    sources = lr._sources

    def changing(sport, when):
        same, have, prices = sources(sport, when)
        if case == "expire":
            s["now"][0] = current["hard"]
        elif case == "hold":
            snap["hold_rev"] += 1
        elif case == "prices":
            prices = ("different",)
        elif case == "withdraw":
            have = {"other"}
        elif case == "body":
            snap["body"] = b"different"
        else:
            lr._READY["nhl"] = old
        return same, have, prices

    monkeypatch.setattr(lr, "_sources", changing)
    assert not lr._repair_deliverable("nhl", current, old)
