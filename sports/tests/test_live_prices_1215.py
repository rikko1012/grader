"""Offline direct-book receipt and read-only handoff checks."""

import json
from types import SimpleNamespace

import pytest

from sports import api_board, config, store
from sports.books import base, bridge, live_prices
from sports.tests import helpers as h

AT = "2026-10-23T20:00:00Z"
LATER = "2026-10-23T20:00:20Z"
EVENT = "nba:espn:1"
PLAYER = "nba:player:espn:3134907"


def side(which="over", book="fanduel", **changes):
    raw = {
        "provider": book,
        "book": book,
        "jurisdiction": "oh",
        "league": "nba",
        "provider_event_id": "private-game",
        "provider_market_id": "private-market",
        "provider_selection_id": "private-selection-" + which,
        "player": "Karl-Anthony Towns",
        "market": "points",
        "period": "game",
        "line": 22.5,
        "side": which,
        "price_decimal": 1.91,
        "market_type": "standard",
        "status": "open",
        "start": h.START,
    }
    return base.make_offer(**{**raw, **changes})


def part(league="nba"):
    return api_board.board(SimpleNamespace(query={"league": league, "part": "prices"}))


def groups(league="nba"):
    status, body, mime = part(league)
    assert status == 200 and mime == "application/json"
    assert b"private-" not in body and b"Towns" not in body
    doc = json.loads(body)
    assert doc == {"version": "live-1", "league": league, "groups": doc["groups"]}
    return {(g["book"], g["event"]): g for g in doc["groups"]}


@pytest.fixture
def feed(monkeypatch):
    monkeypatch.setenv("SPORTS_LIVE_BOOK_PRICES", "1")
    monkeypatch.setattr(live_prices, "now_utc", lambda: "2026-10-23T20:05:00Z")
    with store.opened(config.FORECAST_DB) as db:
        yield db, bridge.sink(db, lambda lg: h.resolver())


def send(sink, rows, at=AT, complete=True, book="fanduel", event="espn:1"):
    return sink(book, {"key": "nba"}, event, rows, complete, at)


def test_complete_same_read_and_withdrawal(feed, monkeypatch):
    db, sink = feed
    send(sink, [side(), side("under")])
    with monkeypatch.context() as m:
        m.setattr(store, "connect", lambda *a, **kw: pytest.fail("DB on request"))
        assert groups() == {
            ("fanduel", EVENT): {
                "book": "fanduel",
                "event": EVENT,
                "at": AT,
                "complete": True,
                "rows": [[PLAYER, "points", "full_game", 22.5, 1.91, 1.91, "main"]],
            }
        }
        assert part("nfl")[0] == 503
        assert part("../nba")[0] == 400
    send(sink, [], LATER)
    assert groups()["fanduel", EVENT] == {
        "book": "fanduel",
        "event": EVENT,
        "at": LATER,
        "complete": True,
        "rows": [],
    }
    assert store.offers(db, league="nba")[0][1].availability == "removed"
    send(sink, [side()], AT)
    assert groups()["fanduel", EVENT]["at"] == LATER and not groups()["fanduel", EVENT]["rows"]


@pytest.mark.parametrize("book", ["fanduel", "betrivers", "hardrockbet", "bovada"])
def test_exact_group_filtering_missing_sides_and_variants(feed, book):
    _, sink = feed
    raw = [
        side("under", book, market_type="alternate", period="regulation"),
        side(book=book, player="Not On Roster"),
        side(book=book, status="suspended", line=23.5),
        side(book=book, market_type="promo", line=24.5),
    ]
    send(sink, raw, book=book)
    variant = "ladder_rung" if book in ("bovada", "hardrockbet") else "alternate"
    assert groups()[book, EVENT]["rows"] == [[PLAYER, "points", "regulation", 22.5, None, 1.91, variant]]


@pytest.mark.parametrize(
    "bad", [{"price_decimal": 2.11}, {"provider_market_id": "other"}, {"status": "suspended"}]
)
def test_collision_is_not_last_side_wins(feed, bad):
    _, sink = feed
    send(sink, [side(), side("under"), side(**bad), side(line=24.5)])
    assert groups()["fanduel", EVENT]["rows"] == [[PLAYER, "points", "full_game", 24.5, 1.91, None, "main"]]


def test_partial_replaces_only_its_own_group_and_cannot_pair_with_old_prices(feed):
    _, sink = feed
    send(sink, [side("under")])
    send(sink, [side(book="betrivers")], book="betrivers")
    send(sink, [], book="fanduel", event="espn:2")
    send(sink, [side()], LATER, False)
    data = groups()
    assert data["fanduel", EVENT] == {
        "book": "fanduel",
        "event": EVENT,
        "at": LATER,
        "complete": False,
        "rows": [],
    }
    assert data["betrivers", EVENT]["rows"] and data["fanduel", "nba:espn:2"]["complete"]
    send(sink, [side()], "2026-10-23T20:01:00Z")
    assert groups()["fanduel", EVENT]["rows"][0][4:6] == [1.91, None]


def test_non_direct_unmapped_and_disabled_do_not_publish(feed, monkeypatch):
    _, sink = feed
    send(sink, [side(provider="oddspapi")], book="oddspapi")
    send(sink, [side(book="unibet_au")], book="unibet_au")
    send(sink, [side()], event="espn:../1")
    send(sink, [], event=None)
    assert part()[0] == 503
    send(sink, [side()])
    monkeypatch.setenv("SPORTS_LIVE_BOOK_PRICES", "0")
    send(sink, [], LATER)
    assert part()[0] == 503
    monkeypatch.setenv("SPORTS_LIVE_BOOK_PRICES", "1")
    assert groups()["fanduel", EVENT]["at"] == AT


def test_original_clock_expiration_equal_clock_ambiguity_and_bound(feed, monkeypatch):
    _, sink = feed
    send(sink, [side()])
    send(sink, [side(price_decimal=2.1)])
    assert groups()["fanduel", EVENT]["complete"] is False
    send(sink, [side()], LATER)
    send(sink, [], event="espn:2")
    monkeypatch.setattr(live_prices, "now_utc", lambda: "2026-10-23T20:35:01Z")
    send(sink, [], "2026-10-23T20:35:01Z", event="espn:3")
    assert set(groups()) == {("fanduel", EVENT), ("fanduel", "nba:espn:3")}
    assert groups()["fanduel", EVENT]["at"] == LATER
    monkeypatch.setattr(live_prices, "MAX_ROWS", 0)
    send(sink, [side()], "2026-10-23T20:35:01Z")
    assert groups()["fanduel", EVENT]["rows"] == [] and not groups()["fanduel", EVENT]["complete"]


def test_canonical_rejection_never_revives_a_price(feed):
    db, sink = feed
    send(sink, [side(provider_updated_at=AT)])
    send(sink, [side(price_decimal=2.3, provider_updated_at="2026-10-23T19:59:00Z")], LATER)
    assert store.offers(db, league="nba")[0][1].side("over").price == 1.91
    assert groups()["fanduel", EVENT] == {
        "book": "fanduel",
        "event": EVENT,
        "at": LATER,
        "complete": False,
        "rows": [],
    }


def test_atomic_write_failure_preserves_file_and_canonical_success(feed, monkeypatch):
    db, sink = feed
    send(sink, [side()])
    before = part()[1]

    def broken(*args):
        raise OSError("no space")

    monkeypatch.setattr(live_prices.os, "replace", broken)
    send(sink, [side(price_decimal=2.1)], LATER)
    assert store.offers(db, league="nba")[0][1].side("over").price == 2.1
    assert sink.totals["fanduel"]["revision"] == 1 and part()[1] == before
    assert not list((api_board._root() / "nba").glob(".prices-*"))


@pytest.mark.parametrize("raises", [False, True])
def test_real_worker_incomplete_read_revokes_only_price_trust(feed, monkeypatch, tmp_path, raises):
    from sports.books import store as books
    from sports.books import worker
    from sports.contracts import parse_utc
    from sports.tests import test_books_budget_1210 as budget

    db, sink = feed
    send(sink, [side()])
    calls = []
    provider = budget.Feed("fanduel", [h.START], calls)

    def partial(lg, event):
        calls.append("read")
        return base.FetchResult(error="unreadable second tab", offers=budget._offers("fanduel", lg, event))

    monkeypatch.setattr(provider, "props", partial)
    monkeypatch.setattr(
        worker.canon,
        "keys_for",
        lambda lg, prov, evs, now=None: {e.provider_event_id: "espn:1" for e in evs},
    )
    if raises:

        def fail(*args):
            raise RuntimeError("snapshot unavailable")

        monkeypatch.setattr(sink, "partial", fail)
    bdb = books.connect(tmp_path / "books.db", dsn="")
    try:
        result = worker.run_once(
            bdb, ("nba",), now=parse_utc(LATER), provs={"fanduel": provider}, sink=sink, probe=False
        )
    finally:
        bdb.close()
    assert calls == ["read"] and result["providers"]["fanduel"]["offers"] == 2
    assert len(store.offers(db, league="nba")) == 1 and sink.totals["fanduel"]["offers"] == 1
    if not raises:
        assert groups()["fanduel", EVENT] == {
            "book": "fanduel",
            "event": EVENT,
            "at": LATER,
            "complete": False,
            "rows": [],
        }


def test_invalid_scope_price_duplicate_type_and_future_source_are_never_sent(feed):
    _, sink = feed
    send(
        sink,
        [
            side(line=19.5, provider_updated_at=LATER),
            side(line=20.5, period="first_half"),
            side(line=21.5, market="private-market"),
            side(line=22.5),
            side("under", line=22.5, market_type="alternate"),
            side(line=23.5) | {"price_decimal": 0.95},
            side(line=24.5, start=AT),
            side(line=25.5),
        ],
    )
    assert groups()["fanduel", EVENT]["rows"] == [[PLAYER, "points", "full_game", 25.5, 1.91, None, "main"]]


def test_bad_observation_or_cross_league_input_is_not_a_complete_read(feed):
    _, sink = feed
    for at in ("2026-10-23T20:05:01Z", "2026-10-23T19:29:59Z", "not a timestamp"):
        sink.partial("fanduel", {"key": "nba"}, "espn:1", at)
    assert part()[0] == 503
    send(sink, [side(league="nfl")])
    assert groups()["fanduel", EVENT] == {
        "book": "fanduel",
        "event": EVENT,
        "at": AT,
        "complete": False,
        "rows": [],
    }
    assert part("nfl")[0] == 503


def test_canonical_store_failure_cannot_publish_a_new_price(feed, monkeypatch):
    _, sink = feed
    send(sink, [side()])

    def fail(*args, **kwargs):
        raise OSError("canonical unavailable")

    monkeypatch.setattr(bridge, "store_game", fail)
    with pytest.raises(OSError):
        send(sink, [side(price_decimal=2.22)], LATER)
    assert groups()["fanduel", EVENT]["at"] == AT


def test_saved_nba_nfl_books_roundtrip_without_names_or_provider_ids(feed):
    from sports.books import betrivers, fanduel
    from sports.tests import test_sports_books as sample

    db, _ = feed

    def resolver(league):
        def player(name, team, event):
            lookup = {"Paul George": "13", "DK Metcalf": "14", "Payton Pritchard": "15"}
            if name not in lookup:
                return None, "unresolved"
            return f"{league}:player:espn:{lookup[name]}", None

        return SimpleNamespace(player=player)

    sink = bridge.sink(db, resolver)
    fd = fanduel.parse_props(sample.J("fanduel_nba_points.json"), sample.NBA, sample.KNICKS)
    send(sink, fd)
    assert any(
        r[:4] == ["nba:player:espn:13", "points", "full_game", 17.5]
        for r in groups()["fanduel", EVENT]["rows"]
    )
    ev = base.Event("1028736320", "nba", "NY@BOS", "BOS", "NY", h.START)
    br = betrivers.parse_props(sample.J("betrivers_nba_event.json"), sample.NBA, ev)
    send(sink, br, book="betrivers")
    assert any(
        r[:4] == ["nba:player:espn:15", "points", "full_game", 15.5]
        for r in groups()["betrivers", EVENT]["rows"]
    )
    ev = base.Event("35605985", "nfl", "PIT@NO", "NO", "PIT", "2026-10-25T13:30:00Z")
    nfl = fanduel.parse_props(sample.J("fanduel_nfl_receiving.json"), sample.NFL, ev)
    sink("fanduel", sample.NFL, "espn:2", nfl, True, AT)
    assert any(
        r[:4] == ["nfl:player:espn:14", "rec_yds", "full_game", 58.5]
        for r in groups("nfl")["fanduel", "nfl:espn:2"]["rows"]
    )
    assert len(groups()) == 2
