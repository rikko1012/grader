"""One earned player batch, one ticker per series. No provider calls.

NFL replays the recorded retry clock with synthetic matchups and an empty
response. It establishes ordering only. NBA uses a synthetic schedule with
the archived NYK/BOS provider events, revalidated at their fixture clock.
"""
from dataclasses import replace
from datetime import UTC, datetime

import pytest

from sports import adapters, cache, identity, kalshi, kalshi_cycle as cycle, kalshi_window as window, net, worker
from sports.tests import helpers as h
from sports.tests.test_kalshi_deferred_1221 import deferred
from sports.tests.test_kalshi_player_window_1221 import captures, clk, pace_clock  # noqa: F401


def replay(clk, monkeypatch, league, resolver, slates, response=(), held=False):
    deferred(clk, True)
    received, reads, writes = [], [], []
    peer = "nba" if league == "nfl" else "nfl"

    def cached(name, series, age):
        assert name == "kalshi:events" and age == 86400
        reads.append(series)
        return [dict(series_ticker=series, event_ticker=series+"-"+key, sub_title=title)
                for key, title in slates[league if series in kalshi.SERIES[league] else peer]]

    def get(url, params, **kwargs):
        assert kwargs["tries"] == 1 and params["status"] == "open"
        received.append(params["tickers"].split(","))
        if held:
            return clk.call()
        return {"events": [r for r in response if r["event_ticker"] in received[-1]]}

    monkeypatch.setattr(cache, "get", cached)
    monkeypatch.setattr(net, "get_json", get)
    monkeypatch.setattr(worker, "build_resolver", lambda *a: resolver)
    monkeypatch.setattr(worker, "_store_offers", lambda *a: writes.append(a) or {"invalid": 0})
    monkeypatch.setattr(worker, "_check_budget", lambda: None)
    plan = window.scheduled([league, peer], clk.t)
    assert plan["recovery_only"]
    if held:
        with pytest.raises(net.HttpError):
            clk.call(429, "620")
        sent = len(clk.sent)
    before = cycle._ages()
    result = worker.ingest_league(None, league, ("kalshi",), prop_plan=plan)["kalshi"]
    assert len(received) == 1 and len(set(received[0])) == len(received[0]) == 20
    assert len(reads) == len(set(reads)) == 20
    assert {key.split("-")[0] for key in received[0]} == set(reads)
    assert all(w[-1] is False for w in writes)
    assert result["series_checked"] == 0 and cycle._ages() == before
    if held:
        assert len(clk.sent) == sent and window.waiting({}, clk.t)
        assert result["series_skipped"]["blocked_at"] == "player_batch" and not cycle.price_times()
    return received[0], result


def test_earned_nfl_retry_uses_next_matchup_within_the_same_slots(clk, monkeypatch):
    clk.t = datetime(2026, 12, 28, 7, 32, 50, tzinfo=UTC).timestamp()
    teams = identity.Teams("nfl", [{"id": str(i), "abbr": name, "name": name}
                                  for i, name in enumerate(("MIN", "DET", "NYG", "DAL"), 1)])
    games = [replace(h.event("nfl:espn:"+str(i), home=identity.team_id("nfl", str(2*i)),
                             away=identity.team_id("nfl", str(2*i-1)), start=start, status=status,
                             known_at="2026-12-28T07:32:50Z", observed_at="2026-12-28T07:32:50Z"), league="nfl")
             for i, (start, status) in enumerate([("2026-12-28T01:20:00Z", "final"),
                                                 ("2026-12-29T01:15:00Z", "scheduled")], 1)]
    resolver = adapters.Resolver("nfl", teams, games)
    slates = {"nfl": [("26DEC27MINDET", "MIN @ DET"), ("26DEC28NYGDAL", "NYG @ DAL")],
              "nba": [("26DEC28NYKBOS", "NYK @ BOS")]}
    tickers, result = replay(clk, monkeypatch, "nfl", resolver, slates)
    assert sum(k.endswith("26DEC28NYGDAL") for k in tickers) == 10
    assert sum(k.endswith("26DEC28NYKBOS") for k in tickers) == 10
    assert not result["repriced"] and not cycle.price_times()


@pytest.mark.parametrize("case", ["final", "started", "future", "unknown", "wrong_team", "ambiguous", "wrong_title",
                                  "naive", "future_clock", "no_resume", "held"])
def test_recovered_slot_still_needs_a_fresh_archived_exact_price(clk, monkeypatch, case):
    player = captures()[0]
    earlier = h.event("nba:espn:2", h.MIL, h.CHI, "2026-10-23T18:00:00Z", "final")
    if case == "started":
        earlier = replace(earlier, status="scheduled", start_utc=h.T0)
    if case == "future":
        earlier = replace(earlier, status="scheduled", start_utc="2026-10-23T22:00:00Z")
    if case == "no_resume":
        monkeypatch.setenv("SPORTS_KALSHI_RESUME_1222", "0")
    games = [h.event()] if case == "unknown" else [earlier, h.event()]
    if case == "ambiguous":
        games.append(h.event("nba:espn:3"))
    resolver = h.resolver(games)
    if case in ("naive", "future_clock"):
        resolver.index.events[earlier.event_id] = replace(earlier, known_at=h.T0[:-1] if case == "naive" else h.START)
    slates = {"nba": [("26OCT23CHIMIL", "CHI @ MIL"),
                      ("26OCT23NYKBOS", "BOS @ NYK" if case == "wrong_team" else player["sub_title"])],
              "nfl": [("26OCT23MINDET", "MIN @ DET")]}
    if case == "wrong_title":
        slates["nba"].append(("26OCT23CHIMIL", "GS @ MIL"))
    tickers, result = replay(clk, monkeypatch, "nba", resolver, slates, [player], held=case == "held")
    valid = case in ("final", "started", "held")
    assert (player["event_ticker"] in tickers) is valid
    if case == "held":
        assert not result.get("repriced")
        return
    assert result["repriced"] == (7 if valid else 0)
    assert cycle.price_times() == ({"nba": clk.t} if valid else {})
