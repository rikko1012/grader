"""kes-1: Kalshi esports player-stat series discovery (admin smoke only, bounded, feeds nothing)."""
import json
from pathlib import Path

import kalshi_esports_stats as kes

FIX = json.loads((Path(__file__).parent / "fixtures" / "kalshi_series_esports_fixture.json").read_text(encoding="utf-8"))


class R:
    def __init__(self, doc):
        self.doc = doc

    def json(self):
        return self.doc


def fake_get(calls):
    def get(url, params):
        calls.append((url, dict(params)))
        if url.endswith("/series"):
            return R(FIX)
        return R({"events": [{"markets": [{"title": "player 20+ kills", "floor_strike": 19.5}, {"title": "x"}]}], "cursor": ""})
    return get


def setup_function():
    kes.reset()


def test_only_esports_player_stat_series_are_kept():
    got = [s["ticker"] for s in kes.pick_series(FIX)]
    assert got == ["KXTESTCS2KILLS", "KXTESTLOLKILLS"]


def test_status_discovers_once_then_serves_the_cache():
    calls = []
    a = kes.status(get=fake_get(calls), now=1000.0)
    assert a["inventory"]["esports_stat_series"][0]["events"]["markets"] == 2 and a["requests_sent"] == 4      # 2 listings + 2 series
    n = len(calls)
    kes.status(get=fake_get(calls), now=1000.0 + 60)
    assert len(calls) == n                                         # cached: no new request inside REFRESH_S
    kes.status(get=fake_get(calls), now=1000.0 + kes.REFRESH_S + 1)
    assert len(calls) == 2 * n


def test_series_listed_with_and_without_the_sports_category():
    """Review m6: Kalshi may not file esports series under "Sports" - one pass with the category, one without, merged by ticker."""
    calls = []

    def get(url, params):
        calls.append((url, dict(params)))
        if url.endswith("/series"):
            if params.get("category") == "Sports":
                return R({"series": []})
            return R(FIX)
        return R({"events": []})
    inv, n = kes.discover(get=get)
    assert [p for u, p in calls if u.endswith("/series")] == [{"category": "Sports"}, {}]
    assert [s["ticker"] for s in inv["esports_stat_series"]] == ["KXTESTCS2KILLS", "KXTESTLOLKILLS"]
    assert inv["esports_stat_series"][0]["listed_in"] == ["all categories"] and inv["series_listed"]["Sports"] == 0


def test_one_listing_failing_keeps_the_other():
    def get(url, params):
        if url.endswith("/series") and not params:
            raise RuntimeError("429")
        return R(FIX) if url.endswith("/series") else R({"events": []})
    inv, _ = kes.discover(get=get)
    assert inv["listing_errors"] == {"all categories": "RuntimeError"} and len(inv["esports_stat_series"]) == 2


def test_failure_keeps_last_inventory_and_waits_retry():
    calls = []
    kes.status(get=fake_get(calls), now=0.0)

    def boom(url, params):
        raise RuntimeError("429")
    v = kes.status(get=boom, now=kes.REFRESH_S + 1)
    assert v["inventory"] is not None and "RuntimeError" in v["last_error"]
    v2 = kes.status(get=fake_get(calls), now=kes.REFRESH_S + 2)      # inside RETRY_S: nothing sent
    assert v2["inventory_at"] == 0.0


def test_flag_zero(monkeypatch):
    monkeypatch.setenv("SCOUT_KALSHI_ESPORTS_STATS", "0")
    assert not kes.enabled()
