"""Keep a repeated provider limit inside the same active recovery window."""
import sqlite3
from contextlib import closing

import pytest

from sports import kalshi_pace as pace, kalshi_window as window, net
from sports.tests.test_kalshi_pace_1213 import clock  # noqa: F401


def third_limit(clock):
    for n in range(3):
        if n:
            clock.t += 250
        with pytest.raises(net.HttpError):
            clock.call(429)
    assert pace.status()["streak"] == 3


@pytest.mark.parametrize("delta", [649, 830, 687, 945])
def test_fourth_limit_cannot_relax_an_active_three_strike_budget(clock, monkeypatch, delta):
    monkeypatch.setenv("SCOUT_KALSHI_RECOVERY_1214", "1")
    monkeypatch.setenv("SPORTS_KALSHI_RESUME_1222", "1")
    third_limit(clock)
    clock.t += delta
    with pytest.raises(net.HttpError) as limit:
        clock.call(429, "20")
    assert limit.value.not_before == clock.t + 20
    assert pace.status()["streak"] == 1
    net._HOLD.clear()
    clock.t += 19
    with pytest.raises(net.HttpError) as held:
        clock.call()
    assert held.value.held and len(clock.sent) == 4
    clock.t += 1
    # The just-rejected request itself was one of the four sends.
    for _ in range(3):
        clock.call()
    assert window.waiting({}, clock.t)
    with pytest.raises(net.HttpError) as blocked:
        clock.call()
    assert blocked.value.held and len(clock.sent) == 7
    # Reopen from disk just before the original deadline. No extra recovery period.
    clock.t = clock.sent[2] + 1795
    net._HOLD.clear()
    for _ in range(5):
        clock.call()
    assert clock.sent[7] == clock.sent[2] + 1795
    assert clock.sent[8] == clock.sent[2] + 1800


@pytest.mark.parametrize("flag", [None, "SPORTS_KALSHI_RESUME_1222", "SCOUT_KALSHI_RECOVERY_1214"])
def test_expiry_and_disabled_recovery_keep_previous_reset(clock, monkeypatch, flag):
    third_limit(clock)
    if flag:
        monkeypatch.setenv(flag, "0")
    clock.t += 945 if flag else 1800
    with pytest.raises(net.HttpError) as limit:
        clock.call(429)
    assert limit.value.not_before == clock.t + 60
    assert pace.status()["streak"] == 1


def test_repeat_without_header_keeps_local_hold_and_longer_provider_wait(clock, monkeypatch):
    monkeypatch.setenv("SCOUT_KALSHI_RECOVERY_1214", "1")
    monkeypatch.setenv("SPORTS_KALSHI_RESUME_1222", "1")
    third_limit(clock)
    clock.t += 945
    with pytest.raises(net.HttpError) as limited:
        clock.call(429)
    assert limited.value.not_before == clock.t + 60
    clock.t += 60
    for _ in range(4):
        clock.call()
    with pytest.raises(net.HttpError) as blocked:
        clock.call()
    assert blocked.value.held and len(clock.sent) == 8
    clock.t += 901
    with pytest.raises(net.HttpError) as long:
        clock.call(429, "3600")
    assert long.value.not_before == clock.t + 3600
    assert pace.status()["answers_429"] == 5


def test_bad_recovery_note_cannot_rollback_a_provider_hold(clock, monkeypatch):
    monkeypatch.setenv("SCOUT_KALSHI_RECOVERY_1214", "1")
    monkeypatch.setenv("SPORTS_KALSHI_RESUME_1222", "1")
    third_limit(clock)
    clock.t += 945
    with closing(sqlite3.connect(pace._path())) as db, db:
        db.execute("CREATE TABLE kalshi_recovery(unreadable REAL)")
    with pytest.raises(net.HttpError) as limited:
        clock.call(429, "2300")
    assert limited.value.not_before == clock.t + 2300
    net._HOLD.clear()
    assert pace.status()["hold_s"] == 2300 and pace.status()["answers_429"] == 4
    assert window.waiting({}, clock.t)
