"""A persisted game and the completed winners page of a later interrupted sweep."""
import json
from contextlib import closing
from datetime import timedelta

import pytest

from sports import config, game_books, kalshi_cycle as cycle, net, store, supplemental_exchanges, worker
from sports.games import collect, kalshi_lines, store as games
from sports.tests import helpers as h
from sports.tests.test_kalshi_player_window_1221 import captures, clk, pace_clock, setup_past, stub_cache  # noqa: F401


EXTRA = "KXNBAGAME-26OCT23CHIMIL"
ORIGINAL = "KXNBAGAME-26OCT23NYKBOS"


def schedule():
    return [{"id": "1", "start": h.START, "away": h.NBA_TEAMS[0], "home": h.NBA_TEAMS[1]},
            {"id": "2", "start": "2026-10-23T22:00:00Z", "away": h.NBA_TEAMS[2], "home": h.NBA_TEAMS[3]}]


def winner(price="0.5500"):
    return {"series_ticker": "KXNBAGAME", "event_ticker": EXTRA,
            "markets": [{"ticker": EXTRA+"-"+team, "status": "active", "yes_ask_dollars": price,
                         "yes_bid_dollars": "0.5200"} for team in ("CHI", "MIL")]}


@pytest.mark.parametrize("case", ["both", "new_only", "held", "denied", "bad_children", "locked_at_receipt",
                                  "missing_price", "crossed", "nonfinite", "inactive"])
def test_completed_winners_share_one_due_read_without_enabling_another(clk, monkeypatch, case):
    setup_past(clk)
    player, original = captures()[:2]
    stub_cache(monkeypatch, player)
    first, slate = games.dt(h.T0), schedule()
    before = len(clk.sent)
    batches, supplemental = [], []

    def get(url, params, **kw):
        if "series_ticker" in params:
            if params["series_ticker"] == "KXNBAGAME":
                clk.call()
                return {"events": [original, winner("0.9900")]}
            return clk.call(429, "1200" if case == "held" else "600")
        assert kw["tries"] == 1 and params["status"] == "open"
        batches.append(params["tickers"].split(","))
        clk.call(429 if case == "denied" else 200)
        extra = winner()
        if case == "bad_children":
            extra["markets"][0]["ticker"] = EXTRA+"-BOS"
        if case == "missing_price":
            extra["markets"][0].pop("yes_ask_dollars")
        if case == "crossed":
            extra["markets"][0]["yes_ask_dollars"] = "0.4500"
        if case == "nonfinite":
            extra["markets"][0]["yes_bid_dollars"] = "NaN"
        if case == "inactive":
            extra["markets"][0]["status"] = "closed"
        if case == "locked_at_receipt":
            clk.t += 5
        return {"events": [player, extra] + ([] if case == "new_only" else [original])}

    monkeypatch.setattr(net, "get_json", get)
    monkeypatch.setattr(collect, "_now", lambda: first + timedelta(seconds=clk.t - first.timestamp()))
    monkeypatch.setattr(collect, "_games_window", lambda *a: slate)
    monkeypatch.setattr(collect, "_context", lambda *a: {})
    monkeypatch.setattr(game_books, "refresh", lambda *a: {})
    monkeypatch.setattr(supplemental_exchanges, "collect", lambda *a: supplemental.append(a) or {"state": "ok"})
    with closing(games.connect()) as db:
        prior = kalshi_lines.match(kalshi_lines.parse([original], "nba"), "nba", slate)
        assert games.save_market_lines(db, prior, now=first) == 2
        for step in ("rosters", "power", "injuries"):
            collect._mark(db, step + ":nba", first)
        assert "error" in collect.tick(db, ("nba",))["nba"]["kalshi"]
        assert len(clk.sent) == before + 2
        assert not db.all("SELECT * FROM sports_game_market_lines WHERE event_id='2'")
        assert json.loads(games.setting(db, "kalshi-winners:nba"))[1][EXTRA] == "2"
        clk.t = first.timestamp() + 899
        assert "kalshi" not in collect.tick(db, ("nba",), player_window={"wanted": {}})["nba"]
        assert len(clk.sent) == before + 2
    clk.t += 1
    if case == "locked_at_receipt":
        slate[1]["start"] = games.iso(collect._now() + timedelta(seconds=3))
    with store.opened() as con:
        out = worker.ingest_league(con, "nba", ("espn", "games"))
    result = out["games"]["nba"]["kalshi"]
    if case == "held":
        assert len(clk.sent) == before + 2 and not batches and not supplemental and not cycle.price_times()
        assert "error" in result
        return
    assert len(clk.sent) == before + 3 and result["requests"] == 1 and result["partial"]
    assert batches == [[ORIGINAL, player["event_ticker"], EXTRA]]
    saved = case in ("both", "new_only")
    with closing(games.connect()) as db:
        report = db.one("SELECT * FROM sports_game_fetches WHERE kind='kalshi-window'")
        assert report["n_rows"] == (2 if saved else 0)
        prices = db.all("SELECT ask FROM sports_game_market_lines WHERE event_id='2'")
        assert [r["ask"] for r in prices] == ([0.55, 0.55] if saved else [])
        assert games.setting(db, "at:kalshi:nba") == games.iso(first)
        clk.t += 300
        assert "kalshi" not in collect.tick(db, ("nba",))["nba"]
        assert len(clk.sent) == before + 3
    if case == "denied":
        assert report["ok"] == 0 and report["http_status"] == 429 and not supplemental and not cycle.price_times()
        return
    assert result["matched"] == (4 if case == "both" else 2)
    assert result["new_rows"] == result["recovered_winner_rows"] == (2 if saved else 0)
    assert out["player_prices"]["repriced"] == 7
    assert len(supplemental) == int(case != "new_only")


@pytest.mark.parametrize("case", ["valid", "superseded", "future", "expired", "wrong_id", "wrong_team",
                                  "expired_in_context", "rolled_back", "wrong_day", "duplicate", "corrupt",
                                  "full_batch", "full_games", "oversize", "missing_anchor", "duplicate_id",
                                  "expired_at_receipt", "held", "fractional"])
def test_spare_slot_never_displaces_originals_or_extends_discovery(clk, monkeypatch, case):
    now = games.dt(h.T0)
    full = now - timedelta(minutes=30)
    slate, sends = schedule(), []
    anchors = {ORIGINAL: ("KXNBAGAME", "1")}
    players = {"KXNBAPTS-26OCT23NYKBOS": "KXNBAPTS"}
    hints = {EXTRA: "2"}
    dispatch = now
    if case == "future":
        full = now + timedelta(seconds=1)
    if case == "expired":
        full = now - timedelta(days=1, seconds=1)
    if case == "expired_in_context":
        full = now - timedelta(days=1)
        dispatch += timedelta(seconds=1)
    if case == "expired_at_receipt":
        full = now - timedelta(days=1)
        clk.t += 1
    if case == "fractional":
        dispatch += timedelta(milliseconds=90)
    if case == "rolled_back":
        dispatch -= timedelta(seconds=1)
    if case == "wrong_id":
        hints[EXTRA] = "1"
    if case == "wrong_team":
        slate[1]["home"] = h.NBA_TEAMS[0]
    if case == "wrong_day":
        slate[1]["start"] = "2026-10-24T22:00:00Z"
    if case == "duplicate":
        slate.append(dict(slate[1], id="3"))
    if case == "duplicate_id":
        slate.append(dict(slate[0], id="2"))
    if case == "full_batch":
        players.update({f"KXNBAPTS-26OCT23GAME{i}": "KXNBAPTS" for i in range(18)})
    if case == "full_games":
        anchors.update({f"KXNBAGAME-26OCT23GAME{i}": ("KXNBAGAME", str(i+10)) for i in range(9)})
    if case == "oversize":
        hints.update({f"KXNBAGAME-26OCT23GAME{i}": str(i+10) for i in range(32)})
    if case == "missing_anchor":
        anchors.clear()
    if case == "held":
        with pytest.raises(net.HttpError):
            clk.call(429, "1200")

    def get(url, params, **kw):
        clk.call()
        sends.append(params["tickers"].split(","))
        return {"events": [winner()] if EXTRA in sends[-1] else []}

    monkeypatch.setattr(net, "get_json", get)
    with closing(games.connect()) as db:
        collect._mark(db, "kalshi:nba", full)
        raw = json.dumps([games.iso(full), hints])
        games.set_setting(db, "kalshi-winners:nba", "{" if case == "corrupt" else raw)
        if case == "superseded":
            collect._mark(db, "kalshi:nba", full + timedelta(minutes=15))
        result = collect._shared_prices(db, config.league("nba"), slate, now, lambda: dispatch,
                                        {"wanted": players}, anchors)
    if case == "held":
        assert not sends and result["requests"] == 0 and "error" in result
        return
    eligible = case in ("valid", "fractional", "expired_at_receipt")
    assert result["requests"] == 1 and result["matched"] == (2 if case in ("valid", "fractional") else 0)
    assert sends == [[*anchors, *players, *([EXTRA] if eligible else [])]]
