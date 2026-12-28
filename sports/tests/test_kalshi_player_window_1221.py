"""Stored, unmodified Kalshi market rows and synthetic clocks. No external calls or owner data."""
from contextlib import closing
from copy import deepcopy
from datetime import timedelta
from types import SimpleNamespace

import pytest

from sports import cache, config, contracts, kalshi, kalshi_cycle as cycle, kalshi_pace as pace
from sports import kalshi_window as window, net, store, worker
from sports.games import collect, kalshi_lines, store as games
from sports.tests import helpers as h
from sports.tests.conftest import fixture
from sports.tests.test_kalshi_pace_1213 import clock as pace_clock  # noqa: F401


@pytest.fixture
def clk(request, monkeypatch):
    c = request.getfixturevalue("pace_clock")
    c.t = games.dt(h.T0).timestamp()
    for m in (cycle, worker):
        monkeypatch.setattr(m, "time", pace.time)
    for m in (worker, contracts):
        monkeypatch.setattr(m, "now_utc", lambda: games.iso(games.dt(h.T0) + timedelta(seconds=c.t - games.dt(h.T0).timestamp())))
    monkeypatch.setenv("SPORTS_KALSHI_PLAYERS_1221", "1")
    monkeypatch.setenv("SPORTS_KALSHI_WINDOW_1215", "1")
    monkeypatch.setenv("SPORTS_KALSHI_RECOVERY", "1")
    monkeypatch.setattr(worker, "CONCURRENCY", 1)
    monkeypatch.setattr(worker, "build_resolver", lambda *a: h.resolver())
    return c


def captures():
    player = fixture("kalshi_nbapts.json")["events"][0]
    # Our capture deliberately includes an Atlanta leg. Test it independently as a malformed response.
    player["markets"] = [r for r in player["markets"] if r["event_ticker"] == player["event_ticker"]]
    return [player] + fixture("games/kalshi_games_nba_26OCT23NYKBOS.json")["events"]


def setup_past(clk):
    clk.t -= 2100
    cycle.record("nba", [("KXNBAPTS", clk.t - 5, "ok", 7)])
    cycle.record("nfl", [("KXNFLPASSYDS", clk.t - 2, "ok", 2)])
    with pytest.raises(net.HttpError):
        clk.call(429)
    cycle.finish(clk.t - 10, 20)
    clk.t += 2100
    assert cycle.last_cycle()["state"] == "partial"


def stub_cache(monkeypatch, player, nfl=False):
    copy = deepcopy(player)
    for r in copy["markets"]:
        r["yes_ask_dollars"] = "0.9900"  # stale, never used
    def cached(name, series, ttl):
        assert name == "kalshi:events" and ttl <= 86400
        if series == "KXNBAPTS":
            return [copy]
        if series == "KXNFLPASSYDS" and nfl:
            return [{"series_ticker": series, "event_ticker": series + "-26OCT23MINDET"}]
        return []
    monkeypatch.setattr(cache, "get", cached)


def test_actual_first_slot_reservation_expires_and_does_not_override_limits(clk, monkeypatch):
    with pace.player_turn():
        with monkeypatch.context() as peer:
            peer.setattr(pace, "_owner", lambda: "separate-worker")
            with pytest.raises(net.HttpError) as hold:
                clk.call()
            assert hold.value.held and not clk.sent and hold.value.not_before == clk.t + 15
        clk.call()
        clk.t += 16
        with monkeypatch.context() as peer:
            peer.setattr(pace, "_owner", lambda: "separate-worker")
            clk.call()
    assert len(clk.sent) == 2
    clk.t += 61
    with pace.player_turn():
        with pytest.raises(net.HttpError):
            clk.call(429, "800")
    with pace.player_turn(), pytest.raises(net.HttpError) as hold:
        clk.call()
    assert hold.value.held and hold.value.not_before == clk.t + 800 and len(clk.sent) == 3


def test_no_reservation_between_workers_or_rollback(clk, monkeypatch):
    with pace.player_turn():
        pass
    with monkeypatch.context() as peer:
        peer.setattr(pace, "_owner", lambda: "separate-worker")
        clk.call()
    clk.t += 30
    with pace.player_turn(), monkeypatch.context() as peer:
        peer.setattr(pace, "_owner", lambda: "separate-worker")
        clk.call()
    monkeypatch.setenv("SPORTS_KALSHI_PLAYERS_1221", "0")
    clk.t += 90
    with pace.player_turn(), monkeypatch.context() as peer:
        peer.setattr(pace, "_owner", lambda: "separate-worker")
        clk.call()
    assert len(clk.sent) == 3
    assert not window.scheduled(["nba", "nfl"], clk.t) and not window.stalled("nba", clk.t)


def test_shared_serial_read_replaces_slot_and_does_not_fake_series_progress(clk, monkeypatch):
    setup_past(clk)
    player = captures()[0]
    stub_cache(monkeypatch, player, nfl=True)
    calls, writes = [], []
    def get(url, params, **kw):
        assert set(params["tickers"].split(",")) == {player["event_ticker"], "KXNFLPASSYDS-26OCT23MINDET"}
        assert kw["tries"] == 1
        calls.append("batch")
        return {"events": [player]}
    def fetch(name, series, *a, **kw):
        clk.t += 3
        calls.append(series)
        return []
    monkeypatch.setattr(net, "get_json", get)
    monkeypatch.setattr(cache, "fetch", fetch)
    monkeypatch.setattr(worker, "_store_offers", lambda *a: writes.append(a) or {"invalid": 0})
    monkeypatch.setattr(worker.flags, "require", lambda *a: None)
    args = SimpleNamespace(sources="kalshi", leagues=["nba", "nfl"], bucket_min=1)
    with store.opened() as con:
        results = worker.cmd_ingest(args, con)
    assert calls[0] == "batch" and len(calls) == sum(len(kalshi.SERIES[lg]) for lg in args.leagues) == 20
    assert results["nba"]["result"]["kalshi"]["repriced"] == 7
    assert results["nfl"]["result"]["kalshi"]["repriced"] == 0
    assert all(w[-1] is False for w in writes)
    assert results["nba"]["result"]["kalshi"]["series_skipped"]["batch_replaced"] == 1
    assert {r.known_at for r in writes[0][3].records} == {h.T0}
    assert writes[0][3].records[0].sides[0].ask == 0.90
    assert cycle.summary()["sports"]["nba"]["last_player_price"] == games.dt(h.T0).timestamp()
    assert "last_player_price" not in cycle.summary()["sports"]["nfl"]
    assert cycle._ages()["nba", "KXNBAPTS"] < games.dt(h.T0).timestamp()
    assert cycle.last_cycle()["state"] == "partial"
    assert window.scheduled(args.leagues, clk.t + 1800) is None


def test_batch_provider_hold_blocks_both_leagues_and_preserves_cursors(clk, monkeypatch):
    setup_past(clk)
    stub_cache(monkeypatch, captures()[0], nfl=True)
    plan = window.scheduled(["nba", "nfl"], clk.t)
    before = cycle._ages()
    monkeypatch.setattr(net, "get_json", lambda *a, **kw: clk.call(429, "527"))
    monkeypatch.setattr(cache, "fetch", lambda *a, **kw: pytest.fail("retry during hold"))
    with store.opened() as con:
        for league in ("nba", "nfl"):
            result = worker.ingest_league(con, league, ("kalshi",), prop_plan=plan)["kalshi"]
            assert result["series_checked"] == 0 and result["errors"] and not result["removed"]
            assert result["series_skipped"]["not_reached"] == 10
    assert cycle._ages() == before and not cycle.price_times()
    assert len(clk.sent) == 2 and not window.stalled("nba", clk.t)


@pytest.mark.parametrize("provider_limit", [False, True])
def test_cold_game_recovery_keeps_only_winner_identity_after_later_hold(clk, monkeypatch, provider_limit):
    """A later blocked page cannot invalidate a completed winner discovery or publish its price."""
    monkeypatch.setenv("SCOUT_KALSHI_RECOVERY_1214", "1")
    for delay in (61, 121):
        with pytest.raises(net.HttpError):
            clk.call(429)
        clk.t += delay
    now = games.dt(h.T0) + timedelta(seconds=182)
    scheduled = [{"id": "1", "start": h.START, "away": h.NBA_TEAMS[0], "home": h.NBA_TEAMS[1]}]
    league = config.league("nba")
    events = captures()
    winner = events[1]["event_ticker"]
    def get(url, params, **kw):
        series = params.get("series_ticker")
        clk.call(429 if provider_limit and series == "KXNBASPREAD" else 200)
        if series:
            return {"events": [e for e in events[1:] if e["series_ticker"] == series], "cursor": ""}
        assert set(params["tickers"].split(",")) == {winner, events[0]["event_ticker"]}
        return {"events": events[:2], "cursor": ""}
    monkeypatch.setattr(net, "get_json", get)
    with closing(games.connect()) as db:
        assert "error" in collect._kalshi(db, league, scheduled, now, lambda: now)
        collect._mark(db, "kalshi:nba", now)
        fetch = db.one("SELECT ok, http_status FROM sports_game_fetches WHERE kind='kalshi'")
        assert fetch["ok"] == 0 and fetch["http_status"] == 429
        assert not db.all("SELECT * FROM sports_game_market_lines")
        assert len(clk.sent) == (4 if provider_limit else 6)
        assert not cycle.price_times()
    clk.t = now.timestamp() + 900
    later = now + timedelta(minutes=15)
    with closing(games.connect()) as db:
        assert not collect._share_games(db, "nba", [dict(scheduled[0], id="2")], later)
        assert not collect._share_games(db, "nba", scheduled * 2, later)
        anchors = collect._share_games(db, "nba", scheduled, later)
        assert anchors == {winner: ("KXNBAGAME", "1")}
        batch = {"wanted": {events[0]["event_ticker"]: "KXNBAPTS"}}
        result = collect._shared_prices(db, league, scheduled, later, lambda: later, batch, anchors)
        assert result["requests"] == 1 and result["matched"] == 2
        assert batch["read"]["events"]["KXNBAPTS"]
        assert len(clk.sent) == (5 if provider_limit else 7)
    with store.opened() as con:
        saved = worker._save_player_batch(con, league, h.resolver(), batch["read"])
        assert saved["repriced"] == saved["inserted"] == 7 and not saved["removed"]
        assert cycle.price_times()["nba"] == clk.t


@pytest.mark.parametrize("mode", ["cursor", "child", "status", "teams", "series", "disabled", "superseded",
                                  "expired", "future", "different_date", "corrupt", "other_match", "nfl"])
def test_cold_winner_anchors_require_complete_current_matching_discovery(clk, monkeypatch, mode):
    now = games.dt(h.T0)
    game = {"id": "1", "start": h.START, "away": h.NBA_TEAMS[0], "home": h.NBA_TEAMS[1]}
    event = captures()[1]
    if mode == "child":
        event["markets"][0]["event_ticker"] = "KXNBAGAME-26OCT23MINDET"
    if mode == "status":
        event["markets"][0]["status"] = "closed"
    if mode == "teams":
        event["markets"][0]["ticker"] = event["event_ticker"] + "-DET"
    if mode == "series":
        event.pop("series_ticker")
    if mode == "disabled":
        monkeypatch.setenv("SPORTS_KALSHI_PLAYERS_1221", "0")
    if mode == "expired":
        now -= timedelta(hours=25)
    if mode == "other_match":
        game["home"] = h.NBA_TEAMS[2]
    league = "nba"
    if mode == "nfl":
        league = "nfl"
        game["away"], game["home"] = {"id": "1", "abbr": "MIN"}, {"id": "2", "abbr": "DET"}
        event = {"series_ticker": "KXNFLGAME", "event_ticker": "KXNFLGAME-26OCT23MINDET",
                 "markets": [{"ticker": "KXNFLGAME-26OCT23MINDET-" + t, "status": "active"} for t in ("MIN", "DET")]}
    def get(url, params, **kw):
        if params["series_ticker"].endswith("GAME") and not params.get("cursor"):
            return {"events": [event], "cursor": "more" if mode == "cursor" else ""}
        raise net.HttpError(429, url)
    monkeypatch.setattr(net, "get_json", get)
    with closing(games.connect()) as db:
        assert "error" in collect._kalshi(db, config.league(league), [game], now, lambda: now)
        collect._mark(db, "kalshi:" + league, now)
        if mode == "superseded":
            collect._mark(db, "kalshi:nba", now + timedelta(minutes=15))
        if mode == "different_date":
            game["start"] = "2026-10-24T23:00:00Z"
        if mode == "other_match":
            game["home"] = h.NBA_TEAMS[1]
        if mode == "corrupt":
            games.set_setting(db, "kalshi-winners:nba", "{")
        at = games.dt(h.T0) + timedelta(minutes=-15 if mode == "future" else 30)
        result = collect._share_games(db, league, [game], at)
        assert result == ({"KXNFLGAME-26OCT23MINDET": ("KXNFLGAME", "1")} if mode == "nfl" else {})


@pytest.mark.parametrize("hold_s", [0, 26, 65])
def test_real_mixed_game_and_player_batch_worker(clk, monkeypatch, hold_s):
    setup_past(clk)
    events = captures()
    stub_cache(monkeypatch, events[0])
    league = "nba"
    now = games.dt(h.T0)
    earlier = now - timedelta(minutes=30)
    schedule = [{"id": "1", "start": h.START, "away": h.NBA_TEAMS[0], "home": h.NBA_TEAMS[1]}]
    rows = kalshi_lines.match(kalshi_lines.parse(events[1:], league), league, schedule)
    assert len(rows) == 102 and all(r["event_id"] == "1" for r in rows)
    with closing(games.connect()) as db:
        games.save_market_lines(db, rows, now=earlier)
        for step in ("rosters", "power", "injuries"):
            collect._mark(db, step + ":nba", now)
        assert not collect._share_games(db, league, schedule, now)
        collect._mark(db, "kalshi:nba", earlier)
        assert not collect._share_games(db, league, [dict(schedule[0], home=h.NBA_TEAMS[2])], now)
        assert not collect._share_games(db, league, [dict(schedule[0], start=h.T0)], now)
        assert not collect._share_games(db, league, schedule * 2, now)
    calls = []
    if hold_s:
        # A peer has imposed a hold at worker entry. Context work below takes 30s.
        clk.t -= 30
        with pytest.raises(net.HttpError):
            clk.call(429, str(hold_s))
        assert window.waiting({}, clk.t)
    sent = len(clk.sent)
    def context(*a):
        if hold_s:
            clk.t += 30
        return {}
    def get(url, params, **kw):
        clk.call()  # real pacing code, fake HTTP response
        if "series_ticker" in params:
            return {"events": [e for e in events[1:] if e["series_ticker"] == params["series_ticker"]], "cursor": ""}
        assert kw["tries"] == 1 and kw["timeout"] == 15
        assert set(params["tickers"].split(",")) == {e["event_ticker"] for e in events}
        calls.append(params)
        return {"events": events, "cursor": ""}
    monkeypatch.setattr(collect, "_now", lambda: now)
    monkeypatch.setattr(collect, "_games_window", lambda *a: schedule)
    monkeypatch.setattr(collect, "_context", context)
    monkeypatch.setattr(net, "get_json", get)
    from sports import game_books
    monkeypatch.setattr(game_books, "refresh", lambda *a: {})
    put = worker._store_offers
    def save(*a):
        assert not worker._COLLECT_LOCK.locked() and a[-1] is False
        return put(*a)
    monkeypatch.setattr(worker, "_store_offers", save)
    with store.opened() as con:
        result = worker.ingest_league(con, league, ("espn", "games"))
    if hold_s > 30:
        assert len(clk.sent) == sent and not calls
        assert "player_prices" not in result and not cycle.price_times()
        assert window.waiting({}, clk.t)
        return
    assert (len(clk.sent) - sent, result.get("player_prices", {}).get("repriced", 0)) == (1, 7)
    monkeypatch.setattr(collect, "_context", lambda *a: {})
    assert result["games"][league]["kalshi"] == {"matched": 102, "new_rows": 0, "requests": 1, "partial": True}
    assert result["player_prices"]["repriced"] == result["player_prices"]["inserted"] == 7
    assert len(calls) == 1 and not window.stalled(league, clk.t)
    assert cycle._ages()["nba", "KXNBAPTS"] < clk.t
    with closing(games.connect()) as db:
        assert games.setting(db, "at:kalshi:nba") == games.iso(earlier)
        assert games.setting(db, "at:kalshi-share:nba") == h.T0
        assert db.one("SELECT MIN(last_seen_at) AS last FROM sports_game_line_state")["last"] == h.T0
        assert not collect._share_games(db, league, schedule, now + timedelta(minutes=40))
        player = {"wanted": {events[0]["event_ticker"]: "KXNBAPTS"}}
        assert "kalshi" not in collect.tick(db, (league,), now + timedelta(minutes=14), player_window=player)[league]
        monkeypatch.setattr(collect, "_kalshi", lambda *a: {"normal": True})
        assert collect.tick(db, (league,), now + timedelta(minutes=15), player_window=player)[league]["kalshi"]["normal"]
        assert collect._share_games(db, league, schedule, now + timedelta(minutes=31))
    assert len(calls) == 1


@pytest.mark.parametrize("bad", ["parent", "prefix", "game_parent", "cursor", "duplicate", "foreign"])
def test_malformed_mixed_response_cannot_write_either_store(clk, monkeypatch, bad):
    events = captures()
    wants = {e["event_ticker"]: e["series_ticker"] for e in events}
    doc = {"events": events}
    if bad == "prefix":
        events[1]["markets"][0]["ticker"] = "KXNBAGAME-26OCT23ATLCHA-ATL"
    elif bad == "parent":
        del events[0]["markets"][0]["event_ticker"]
    elif bad == "game_parent":
        events[1]["markets"][0]["event_ticker"] = events[0]["event_ticker"]
    elif bad == "duplicate":
        events.append(events[0])
    elif bad == "cursor":
        doc["cursor"] = "next"
    else:
        events[0] = fixture("kalshi_nbapts.json")["events"][0]
    monkeypatch.setattr(net, "get_json", lambda *a, **kw: doc)
    with pytest.raises(ValueError):
        window.player_batch(wants, game_tickers={e["event_ticker"] for e in events[1:5]})
    assert not cycle.price_times()


@pytest.mark.parametrize("bad", ["stale", "future", "started", "wrong_game", "unresolved", "closed", "no_ask"])
def test_no_success_marker_without_a_fresh_resolved_quote(clk, bad):
    event = captures()[0]
    resolver = h.resolver()
    if bad == "wrong_game":
        event["sub_title"] = "BOS vs NYK (Oct 23)"
    elif bad == "started":
        resolver = h.resolver([h.event(start=h.T0)])
    elif bad == "unresolved":
        resolver = h.resolver([])
    elif bad == "no_ask":
        for m in event["markets"]:
            m["yes_ask_dollars"] = m["no_ask_dollars"] = "0"
    elif bad == "closed":
        for m in event["markets"]:
            m["status"] = "settled"
    elif bad == "stale":
        clk.t += 901
    elif bad == "future":
        clk.t -= 1
    read = {"received": h.T0, "events": {"KXNBAPTS": [event]}}
    with store.opened() as con:
        result = worker._save_player_batch(con, config.league("nba"), resolver, read)
    assert not result["repriced"] and not cycle.price_times() and not result["removed"]


def test_no_game_success_or_price_claim_when_held(clk, monkeypatch):
    events = captures()
    now = games.dt(h.T0)
    wanted = {events[0]["event_ticker"]: events[0]["series_ticker"]}
    anchors = {events[1]["event_ticker"]: (events[1]["series_ticker"], "1")}
    share = {"wanted": wanted}
    with pytest.raises(net.HttpError):
        clk.call(503, "600")
    monkeypatch.setattr(net, "get_json", lambda *a, **kw: clk.call())
    with closing(games.connect()) as db:
        result = collect._shared_prices(db, config.league("nba"), [], now, lambda: now, share, anchors)
        assert result["requests"] == 0 and result["partial"] and len(clk.sent) == 1
        assert "read" not in share and not cycle.price_times()
        assert db.one("SELECT ok FROM sports_game_fetches WHERE kind='kalshi-window'")["ok"] == 0
        assert not games.setting(db, "at:kalshi:nba")


def test_joint_read_never_exceeds_existing_recovery_budget(clk, monkeypatch):
    for _ in range(2):
        with pytest.raises(net.HttpError):
            clk.call(429, "5")
        clk.t += 5
    # The two rejected dispatches already spent half this rolling minute.
    for _ in range(2):
        clk.call()
    monkeypatch.setattr(net, "get_json", lambda *a, **kw: clk.call())
    with pytest.raises(net.HttpError) as exc:
        window.player_batch({"KXNBAPTS-26OCT23NYKBOS": "KXNBAPTS"})
    assert exc.value.held and exc.value.not_before == clk.sent[0] + 60 and len(clk.sent) == 4
    with pytest.raises(ValueError):
        window.player_batch({str(i): "KXNBAPTS" for i in range(21)})
    assert len(clk.sent) == 4
