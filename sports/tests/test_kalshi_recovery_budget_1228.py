"""Offline dispatch and rotation checks for the shared Kalshi recovery minute."""
import json
import sqlite3
from contextlib import closing

import pytest

from sports import expansion_exchanges as prices, kalshi_pace as pace, kalshi_window as window, net
from sports.tests.test_kalshi_pace_1213 import clock  # noqa: F401


@pytest.fixture(autouse=True)
def live(monkeypatch):
    monkeypatch.delenv("SCOUT_HISTORY_PACE_1214", raising=False)
    for switch in ("SCOUT_KALSHI_RECOVERY_1214", "SPORTS_KALSHI_RECOVERY",
                   "SPORTS_KALSHI_WINDOW_1215", "SPORTS_KALSHI_PLAYERS_1221"):
        monkeypatch.setenv(switch, "1")


def recovery(clock):
    for wait in (60, 120):
        with pytest.raises(net.HttpError) as limit:
            clock.call(429)
        assert not limit.value.held and limit.value.not_before == clock.t + wait
        clock.t += wait
        net._HOLD.clear()


def test_pre_limit_successes_and_rejections_use_the_same_rolling_minute(clock):
    for _ in range(5):
        clock.call()
    for _ in range(2):
        with pytest.raises(net.HttpError) as limit:
            clock.call(429, "5")
        assert not limit.value.held
        clock.t += 5
        net._HOLD.clear()
    assert clock.sent == [10000, 10002, 10004, 10006, 10008, 10010, 10015]
    release = clock.sent[-4] + 60
    job = {}
    assert window.waiting(job, clock.t) and job["hold_until"] == release
    clock.t = release - .01
    with pytest.raises(net.HttpError) as held:
        clock.call()
    assert held.value.held and held.value.not_before == release
    assert len(clock.sent) == 7 and pace.status()["answers_429"] == 2
    clock.t = release
    assert not window.waiting(job, clock.t)
    clock.call()
    with closing(sqlite3.connect(pace._path())) as db:
        assert [r[0] for r in db.execute("SELECT at FROM kalshi_recent ORDER BY at")] == clock.sent[-4:]


def test_new_short_hold_during_slot_wait_still_enforces_recovery_gap(clock, monkeypatch):
    clock.call()

    def peer_limit(seconds):
        pace.limited(2)
        clock.t += seconds

    monkeypatch.setattr(pace.time, "sleep", peer_limit)
    with pytest.raises(net.HttpError) as held:
        clock.call()
    assert held.value.held and held.value.not_before == 10005
    assert clock.sent == [10000]


def collect(clock, sport, *, reject=False, recent=None):
    competitions = ("eng.1", "esp.1", "ita.1") if sport == "soccer" else ("atp", "wta")
    catalogs = {comp: {"match": {"competition": comp, "status": "scheduled", "start": "2099-01-01T00:00:00Z"}}
                for comp in competitions}
    poly = []

    def get(url, params):
        if "series_ticker" in params:
            clock.call(429 if reject else 200, "310" if reject else None, url=url)
            return {"events": []}
        poly.append(params)
        return []

    result = prices.collect(sport, get, clock.directory, catalogs, recent)
    assert len(poly) == len(competitions)
    return result


def kalshi_state(directory):
    state = json.loads((directory / "exchanges-state.json").read_text())
    return {k: v for k, v in state.items() if k.startswith("kalshi:")}


def test_recovery_leaves_each_sport_a_turn_and_rotates_only_real_requests(clock):
    recovery(clock)
    start = clock.t
    old = {"match": {"kalshi": {"start": "2099-01-01T00:00:00Z", "checked_at": "2020-01-01T00:00:00Z"}}}
    (clock.directory / "market-prices.json").write_text(json.dumps(old))
    first = collect(clock, "soccer")
    assert first["verified_series"] == ["KXEPLGAME"] and first["deferred_series"] == 2
    assert first["local_wait"]["not_before"] == start + 60 and not first["errors"]
    before = kalshi_state(clock.directory)
    again = collect(clock, "soccer")
    assert again["deferred_series"] == 3 and not again.get("verified_series")
    assert pace.status()["slot"] == start and len(clock.sent) == 3
    assert kalshi_state(clock.directory) == before
    tennis = collect(clock, "tennis")
    assert tennis["verified_series"] == ["KXATPMATCH"] and tennis["deferred_series"] == 1
    for _ in range(2):
        clock.call()
    assert clock.sent[-4:] == [start, start + 5, start + 10, start + 15]
    with pytest.raises(net.HttpError) as held:
        clock.call()
    assert held.value.held and held.value.not_before == start + 60
    for minute, series in enumerate(("KXLALIGAGAME", "KXSERIEAGAME"), 1):
        clock.t = start + 60 * minute
        assert collect(clock, "soccer")["verified_series"] == [series]
    assert prices.load(clock.directory) == old and pace.status()["answers_429"] == 2


def test_offered_soccer_competition_cannot_monopolize_sustained_recovery(clock, monkeypatch):
    recovery(clock)
    monkeypatch.setattr(prices, "now_utc", lambda: net._iso(clock.t))
    for series in ("KXLALIGAGAME", "KXEPLGAME", "KXSERIEAGAME", "KXLALIGAGAME"):
        result = collect(clock, "soccer", recent={"esp.1": True})
        assert result["verified_series"] == [series]
        clock.t += 60
    clock.t += 600
    result = collect(clock, "soccer", recent={"esp.1": True})
    assert result["verified_series"] == ["KXLALIGAGAME", "KXEPLGAME", "KXSERIEAGAME"]


def test_optional_rejection_remains_visible_and_holds_primary_workers(clock):
    recovery(clock)
    result = collect(clock, "soccer", reject=True)
    assert result["failures"][0]["status"] == 429 and not result["failures"][0]["held"]
    assert result["deferred_series"] == 2 and "local_wait" not in result
    net._HOLD.clear()
    clock.t += 61
    with pytest.raises(net.HttpError) as held:
        clock.call()
    assert held.value.held and held.value.not_before == clock.sent[-1] + 310
    assert len(clock.sent) == pace.status()["answers_429"] == 3


@pytest.mark.parametrize("mode", ["healthy", "archive", "disabled"])
def test_ordinary_and_isolated_collections_keep_their_existing_limits(clock, monkeypatch, mode):
    if mode == "archive":
        monkeypatch.setenv("GITHUB_ACTIONS", "true")
        monkeypatch.setenv("SCOUT_HISTORY_PACE_1214", "1")
    elif mode == "disabled":
        recovery(clock)
        monkeypatch.setenv("SCOUT_KALSHI_RECOVERY_1214", "0")
    assert len(collect(clock, "soccer")["verified_series"]) == 3
    tennis = collect(clock, "tennis")
    assert len(tennis["verified_series"]) == (1 if mode == "archive" else 2)
    assert clock.sent[-1] - clock.sent[-3] == (10 if mode == "disabled" else 4)
