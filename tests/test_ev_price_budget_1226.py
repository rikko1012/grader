"""No variant of a user weight slider may turn a short cache TTL into unlimited retention."""
import threading
import time
from concurrent.futures import ThreadPoolExecutor

import pytest

from gradecore import ev_board
from tests.test_ev_cold_read_1226 import clean  # noqa: F401
import workspace_ev as ev


def custom(i):
    return ev.params({"preset": "custom", "w": "fanduel:" + str(i % 4 * .5),
                      "min_books": str(i // 4 + 1)}, ["fanduel", "betrivers"])


def test_many_weights_inside_one_ttl_keep_default_and_never_share_an_incompatible_set(clean, monkeypatch):
    now = time.time()
    p = ev.params({})
    normal = ev._priced(None, p, now)[1]
    first = ev._priced(None, custom(0), now+.01)[1]
    assert first != normal
    for i in range(1, 12):
        ev._priced(None, custom(i), now+.1*i)
    assert len(ev._FAIR) <= 4
    assert sum(row[2] for row in ev._FAIR.values()) <= ev.FAIR_BYTES
    assert ev._priced(None, p, now+3)[1] is normal
    rebuilt = ev._priced(None, custom(0), now+.01)[1]
    assert rebuilt == first and rebuilt is not first
    assert not ev._SCANNING


def test_budget_is_by_quotes_as_well_as_count_and_never_extends_freshness(clean, monkeypatch):
    now = time.time()
    p = ev.params({})
    normal = ev._priced(None, p, now)[1]
    cost = next(iter(ev._FAIR.values()))[2]
    assert cost > 0
    monkeypatch.setattr(ev, 'FAIR_BYTES', int(cost * 1.1))
    # A one-off custom read can finish even when the retained set fills the budget.
    assert ev._priced(None, custom(1), now + .5)[1]
    assert sum(row[2] for row in ev._FAIR.values()) <= ev.FAIR_BYTES
    assert ev._priced(None, p, now + 1)[1] is normal
    assert ev._priced(None, p, now + ev.TTL)[1] is not normal


def test_retire_the_old_board_but_do_not_pin_an_oversized_response(clean, monkeypatch):
    now = time.time()
    token, legs = ev._legs(None)
    p = ev.params({})
    normal = ev._priced(None, p, now)[1]
    # An actual board revision changes the generation used by all three paths.
    clean["body"] = bytes(bytearray(clean["body"])) if isinstance(clean["body"],bytes) else object()
    new_token, _ = ev._legs(None)
    assert token != new_token
    assert ev._priced(None, p, now+.5)[1] is not normal
    assert all(key[0] == new_token for key in ev._FAIR)
    monkeypatch.setattr(ev, 'FAIR_BYTES', 1)
    ev._FAIR.clear()
    assert ev._priced(None, p, now+1)[1]
    assert ev._FAIR == {} and ev._SCANNING == {}


def test_oversized_price_is_shared_only_while_the_same_read_is_in_flight(clean, monkeypatch):
    now = time.time()
    p = ev.params({})
    monkeypatch.setattr(ev, 'FAIR_BYTES', 1)
    started, release = threading.Event(), threading.Event()
    original = ev_board.price_leg
    calls = []

    def hold(*a, **kw):
        calls.append(a[1])
        started.set()
        assert release.wait(5)
        return original(*a, **kw)

    monkeypatch.setattr(ev_board, 'price_leg', hold)
    with ThreadPoolExecutor(3) as workers:
        first = workers.submit(ev._priced,None,p,now)
        assert started.wait(5)
        others = [workers.submit(ev._priced,None,p,now) for _ in range(2)]
        try:
            end = time.monotonic() + 4
            while time.monotonic() < end:
                with ev._LOCK:
                    if any(k[0] == "fair" and v[1] == 3 for k, v in ev._SCANNING.items()):
                        break
                time.sleep(.01)
            else:
                pytest.fail("parallel readers did not arrive")
        finally:
            release.set()
        output = first.result()[1]
        assert all(other.result()[1] is output for other in others)
    assert sorted(calls) == ["over", "under"]
    assert not ev._FAIR and not ev._SCANNING
    assert ev._priced(None, p, now+1)[1] is not output

def test_no_fair_price_on_one_leg_keeps_the_other_leg_and_reason(clean, monkeypatch):
    original = ev_board.price_leg

    def no_quote(quotes, side, *args, **kwargs):
        if side == "under":
            return {"fair": None, "hidden": "required"}
        return original(quotes, side, *args, **kwargs)

    monkeypatch.setattr(ev_board, "price_leg", no_quote)
    now = time.time()
    p = ev.params({})
    result = ev._priced(None, p, now)[1]
    sides = {side: row for (_, side), row in result.items()}
    assert sides["under"] == (None, "required")
    assert sides["over"][0] is not None
    assert ev._priced(None, p, now+.1)[1] is result
    assert not ev._SCANNING
