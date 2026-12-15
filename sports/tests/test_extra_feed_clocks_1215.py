"""A replay of a slow resolver / several pages must not backdate newly observed inputs."""

from types import SimpleNamespace

from sports import adapters, cache, espn, kalshi, store, worker
from sports.books import sources
from sports.tests import helpers as h

EARLY = "2026-12-15T19:00:00Z"
BOARD = "2026-12-15T19:00:45Z"
ROSTER = "2026-12-15T19:00:58Z"
INJURY = "2026-12-15T19:01:03Z"
PRICES = "2026-12-15T19:01:09Z"


def test_board_roster_and_injury_receipts_follow_the_read(monkeypatch):
    clock = [EARLY]
    seen = {}

    def at(t):
        clock[0] = t
        return {}

    def events(body, lg, now, prev):
        seen["event"] = now
        return adapters.Batch(records=[h.event()])

    def roster(body, lg, team, now, *args):
        seen["roster"] = now
        return adapters.Batch()

    def injuries(body, lg, now):
        seen["injury"] = now
        return adapters.Batch()

    monkeypatch.setattr(worker, "now_utc", lambda: clock[0])
    monkeypatch.setattr(worker, "_check_budget", lambda: None)
    monkeypatch.setattr(worker, "_espn_teams", lambda _: [])
    monkeypatch.setattr(worker, "_espn_roster", lambda *args: at(ROSTER))
    monkeypatch.setattr(worker, "_espn_injuries_raw", lambda *args: at(INJURY))
    monkeypatch.setattr(espn, "scoreboard_raw", lambda *args: at(BOARD))
    monkeypatch.setattr(adapters, "espn_events", events)
    monkeypatch.setattr(adapters, "espn_roster", roster)
    monkeypatch.setattr(adapters, "espn_injuries", injuries)
    with store.opened() as con:
        run = worker.ingest_league(con, "nba", ("injuries",))
    assert run["observed_at"] == EARLY
    assert seen == {"event": BOARD, "roster": ROSTER, "injury": INJURY}


def test_mixed_kalshi_batch_and_withdrawal_after_read(monkeypatch):
    clock = [EARLY]
    seen = []

    def read(*args, **kwargs):
        clock[0] = PRICES
        return []

    def offers(body, lg, now, *args):
        seen.append(now)
        return adapters.Batch()

    def save(con, book, lg, batch, now, ok):
        seen.append(now)
        return {}

    monkeypatch.setattr(worker, "_check_budget", lambda: None)
    monkeypatch.setattr(worker, "now_utc", lambda: clock[0])
    monkeypatch.setattr(worker, "build_resolver", lambda *args: None)
    monkeypatch.setattr(cache, "fetch", read)
    monkeypatch.setattr(kalshi, "SERIES", {"nba": {"A": "points"}})
    monkeypatch.setattr(adapters, "kalshi_offers", offers)
    monkeypatch.setattr(worker, "_store_offers", save)
    worker.ingest_league(None, "nba", ("kalshi", "ignored"))
    assert seen == [PRICES, PRICES]


def test_polymarket_and_page_specific_odds_clocks(monkeypatch):
    clock = [EARLY]
    seen = []

    def stamp(body, lg, received, *args):
        seen.append(received)
        return adapters.Batch()

    def poly(*args):
        clock[0] = BOARD
        return []

    def get(source, url, **kwargs):
        if url.endswith("/events"):
            return SimpleNamespace(json=lambda: [{"id": "1"}, {"id": "2"}])
        clock[0] = INJURY if url.endswith("/1/odds") else PRICES
        return SimpleNamespace(json=lambda: {"commence_time": "2026-12-15T21:00:00Z"})

    monkeypatch.setattr(sources, "now_utc", lambda: clock[0])
    monkeypatch.setattr(sources, "polymarket_raw", poly)
    monkeypatch.setattr(sources, "polymarket_offers", stamp)
    monkeypatch.setattr(sources, "_get", get)
    monkeypatch.setattr(sources, "_oddsapi_order", lambda evs, now: evs)
    monkeypatch.setattr(sources.ledger, "paced", lambda *args: (True, None))
    monkeypatch.setattr(sources.config, "odds_api_enabled", lambda: True)
    monkeypatch.setenv("ODDS_API_KEY", "unused-in-fixture")
    monkeypatch.setattr(adapters, "oddsapi_offers", stamp)
    with store.opened() as con:
        sources.polymarket_ingest(con, "nba", EARLY, None)
        sources.oddsapi_ingest(con, "nba", EARLY, None, [])
    assert seen == [BOARD, INJURY, PRICES]
