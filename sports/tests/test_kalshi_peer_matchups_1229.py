"""Replay the shared prop read with a locked game in the second league."""
from dataclasses import replace
from datetime import datetime

import pytest

from sports import adapters, cache, identity, kalshi, kalshi_cycle as cycle, kalshi_window as window
from sports import net, store, worker
from sports.tests import helpers as h
from sports.tests.test_kalshi_deferred_1221 import deferred
from sports.tests.test_kalshi_player_window_1221 import captures, clk, pace_clock  # noqa: F401


@pytest.fixture
def con():
    with store.opened() as connection:
        yield connection


def rows(league, at, events):
    body = {"events": [
        {"id": str(i), "date": start, "status": {"type": {"state": status}},
         "competitions": [{"competitors": [
             {"homeAway": side, "team": {"id": tid, "abbreviation": abbr, "displayName": abbr}}
             for side, (tid, abbr) in zip(("away", "home"), teams)]}]}
        for i, (start, status, teams) in enumerate(events, 1)]}
    return adapters.espn_events(body, {"key": league}, at).records


def paired_plan(monkeypatch, clk, lead, slates):
    deferred(clk, True)
    reads = []

    def cached(name, series, age):
        assert name == "kalshi:events" and age == 86400
        reads.append(series)
        return [dict(series_ticker=series, event_ticker=series+"-"+key, sub_title=title)
                for key, title in slates["nba" if series in kalshi.SERIES["nba"] else "nfl"]]

    monkeypatch.setattr(cache, "get", cached)
    monkeypatch.setattr(cache, "fetch", lambda *a, **kw: pytest.fail("no discovery or schedule fetch"))
    monkeypatch.setattr(worker, "_check_budget", lambda: None)
    plan = window.scheduled([lead, "nfl" if lead == "nba" else "nba"], clk.t)
    assert plan["recovery_only"] and len(plan["wanted"]) == len(reads) == len(set(reads)) == 20
    return plan


def test_nfl_kickoff_after_the_nba_lead_keeps_each_series_once(con, clk, monkeypatch):
    at = "2026-12-29T01:23:42Z"
    clk.t = datetime.fromisoformat(at).timestamp()
    games = [("2026-12-29T01:15:00Z", "in", [("1", "MIN"), ("2", "DET")]),
             ("2027-01-03T18:00:00Z", "pre", [("3", "NYG"), ("4", "DAL")])]
    # A sighting of the same schedule refreshes its evidence, never its original known_at.
    assert store.put_many(con, rows("nfl", "2026-12-29T01:00:00Z", games))["inserted"] == 6
    assert store.put_many(con, rows("nfl", "2026-12-29T01:20:51Z", games))["duplicate"] == 6
    plan = paired_plan(monkeypatch, clk, "nba", {
        "nba": [("26DEC28NYKBOS", "NYK @ BOS")],
        "nfl": [("26DEC28MINDET", "MIN @ DET"), ("27JAN03NYGDAL", "NYG @ DAL")]})
    sent = []

    def get(url, params, **kw):
        assert kw["tries"] == 1 and params["status"] == "open"
        sent.append(params["tickers"].split(","))
        return {"events": []}

    monkeypatch.setattr(net, "get_json", get)
    before = cycle._ages()
    result = worker.ingest_league(con, "nba", ("kalshi",), prop_plan=plan)["kalshi"]
    assert sent == [[k.replace("26DEC28MINDET", "27JAN03NYGDAL") for k in plan["wanted"]]]
    assert result["series_checked"] == 0 and cycle._ages() == before and not cycle.price_times()


NBA = [("2026-10-23T18:00:00Z", "post", [("4", "CHI"), ("15", "MIL")]),
       (h.START, "pre", [("18", "NY"), ("2", "BOS")])]


@pytest.mark.parametrize("case", ["valid", "held", "denied", "unresolved_at_receive", "locked_at_receive",
                                  "no_schedule", "expired", "future", "missing_team", "duplicate_team",
                                  "ambiguous", "wrong_clubs", "new_revision", "wrong_title", "disabled",
                                  "wrong_source", "overflow", "corrupt"])
def test_peer_needs_recent_local_schedule_then_fresh_exact_price(con, clk, monkeypatch, case):
    if case == "disabled":
        monkeypatch.setenv("SPORTS_KALSHI_RESUME_1222", "0")
    player = captures()[0]
    when = {"expired": "2026-10-23T19:44:59Z", "future": "2026-10-23T20:00:01Z"}.get(case, h.T0)
    slate = rows("nba", when, NBA + ([NBA[-1]] if case == "ambiguous" else []))
    if case == "missing_team":
        slate.pop(0)
    if case == "duplicate_team":
        slate.append(replace(slate[0], team_id=identity.team_id("nba", "222")))
    if case == "wrong_clubs":
        slate[-1] = replace(slate[-1], home_team_id=h.NY, away_team_id=h.BOS)
    if case == "wrong_source":
        slate[-1] = replace(slate[-1], start_source="other")
    if case == "overflow":
        slate.extend(replace(slate[0], team_id=identity.team_id("nba", str(i)), abbr=f"T{i}") for i in range(100, 223))
    if case != "no_schedule":
        assert store.put_many(con, slate)["invalid"] == 0
    if case == "new_revision":
        assert store.put(con, replace(slate[-1], status="postponed"))["status"] == "revision"
    if case == "corrupt":
        con.execute("UPDATE records SET payload=? WHERE kind='event'", (b"corrupt",))
        con.commit()
    plan = paired_plan(monkeypatch, clk, "nfl", {
        "nba": [("26OCT23CHIMIL", "CHI @ MIL"),
                ("26OCT23NYKBOS", "BOS @ NYK" if case == "wrong_title" else player["sub_title"])],
        "nfl": [("26OCT23MINDET", "MIN @ DET")]})
    sent, writes = [], []

    def get(url, params, **kw):
        sent.append(params["tickers"].split(","))
        if case in ("held", "denied"):
            return clk.call(429, "527")
        return {"events": [player] if player["event_ticker"] in sent[-1] else []}

    def resolver(_con, lg, *_):
        if lg["key"] == "nfl":
            return adapters.Resolver("nfl", identity.Teams("nfl", []))
        if case == "unresolved_at_receive":
            return h.resolver([])
        return h.resolver([h.event("nba:espn:2", start=h.T0 if case == "locked_at_receive" else h.START)])

    monkeypatch.setattr(net, "get_json", get)
    monkeypatch.setattr(worker, "build_resolver", resolver)
    monkeypatch.setattr(worker, "_store_offers", lambda *a: writes.append(a) or {"invalid": 0})
    if case == "held":
        with pytest.raises(net.HttpError):
            clk.call(429, "527")
    before, count = cycle._ages(), len(clk.sent)
    for league in ("nfl", "nba"):
        result = worker.ingest_league(con, league, ("kalshi",), prop_plan=plan)["kalshi"]
        assert result["series_checked"] == 0 and cycle._ages() == before
    eligible = case in ("valid", "held", "denied", "unresolved_at_receive", "locked_at_receive")
    expected = [k.replace("26OCT23CHIMIL", "26OCT23NYKBOS") if eligible else k for k in plan["wanted"]]
    assert sent == [expected]
    if case in ("held", "denied"):
        assert len(clk.sent) == count + int(case == "denied") and window.waiting({}, clk.t)
        assert not cycle.price_times() and result["series_skipped"]["blocked_at"] == "player_batch"
    else:
        assert result["repriced"] == (7 if case == "valid" else 0)
        assert cycle.price_times() == ({"nba": clk.t} if case == "valid" else {})
    assert all(w[-1] is False for w in writes)
