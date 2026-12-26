"""Do not erase a two-sided primary quote when the same book repeats it as an alternate."""
from types import SimpleNamespace

import pytest

from sports import config
from sports.books import base, bridge, fanduel, live_prices

NOW = "2026-12-26T02:39:30Z"
START = "2026-12-26T03:30:00Z"
LEAGUE = config.league("nba")
EVENT = "nba:espn:2"
PID = "nba:player:espn:18"


def quotes(book):
    common = dict(provider=book, book=book, jurisdiction="oh", league="nba", provider_event_id="game",
                  player="Taylor Jones", provider_player_id=55 if book == "betrivers" else None,
                  market="rebounds", period="game", line=6.5, status="open", start=START)
    return [
        base.make_offer(**common, side=side, price_decimal=price, market_type=variant, provider_market_id=mid,
                        provider_selection_id=str(i+1))
        for i, (side, price, variant, mid) in enumerate([("over", 1.984321, "standard", "main"),
                                                         ("under", 1.75, "standard", "main"),
                                                         ("over", 1.984321, "alternate", "rung")])
    ]


def handoff(rows):
    resolver = SimpleNamespace(player=lambda *_: (PID, None))
    batch = bridge.to_offers(rows, LEAGUE, "espn:2", NOW, resolver)
    assert not batch.quarantine
    return live_prices._rows("nba", rows[0]["book"], EVENT, NOW, rows, batch.records)


@pytest.mark.parametrize("book", ["betrivers", "fanduel"])
@pytest.mark.parametrize("repeat", ["over", "under", "both"])
def test_exactly_repeated_price_preserves_complete_standard_market_in_either_order(book, repeat):
    a, b, alt = quotes(book)
    other = {**b, "market_type": "alternate", "provider_market_id": "rung", "provider_selection_id": "4"}
    extras = [alt] if repeat == "over" else [other] if repeat == "under" else [alt, other]
    expected = [[PID, "rebounds", "full_game", 6.5, 1.984321, 1.75, "main"]]
    assert handoff([a, b, *extras]) == handoff([*extras, a, b]) == expected


@pytest.mark.parametrize("field,change", [("price_decimal", 1.984322), ("provider_player_id", 99), ("player", "Taylor Jones Jr."),
                                          ("provider_market_id", "main"), ("provider_selection_id", None), ("start", "2026-12-26T03:31:00Z")])
def test_ambiguous_or_materially_different_terms_remain_excluded(field, change):
    a, b, alt = quotes("betrivers")
    alt[field] = change
    assert handoff([a, b, alt]) == handoff([alt, a, b]) == []


def test_a_second_listing_is_never_a_synthetic_side_or_price_source():
    a, b, alt = quotes("betrivers")
    assert handoff([b, alt]) == []
    assert handoff([a, alt]) == []
    assert handoff([a, b, alt, dict(alt, provider_market_id="another")]) == []
    assert handoff([a, b, alt, dict(alt, price_decimal=1.984322)]) == []
    assert handoff([a, b, dict(alt, line=7.5)]) == [
        [PID, "rebounds", "full_game", 6.5, 1.984321, 1.75, "main"],
        [PID, "rebounds", "full_game", 7.5, 1.984321, None, "alternate"],
    ]


@pytest.fixture
def fd(monkeypatch):
    monkeypatch.setenv("SPORTS_FANDUEL_STATE", "oh")
    player = "Taylor Jones"
    event = base.Event("12345", "nba", "A @ B", "B", "A", START)

    def runner(sid, name, price):
        return dict(selectionId=sid, runnerName=name, handicap=6.5, runnerStatus="ACTIVE",
                    winRunnerOdds=dict(trueOdds=dict(decimalOdds=dict(decimalOdds=price))))

    def market(mid, title, kind, *runners):
        return dict(marketId=mid, eventId=12345, marketName=title, marketType=kind, marketStatus="OPEN",
                    bettingType="MOVING_HANDICAP" if kind == "PLAYER_REBOUNDS" else "ODDS",
                    runners=list(runners))

    products = [
        market("739.10", player + " - Rebounds", "PLAYER_REBOUNDS",
               runner(1, player + " Over", 1.82), runner(2, player + " Under", 1.94)),
        market("739.11", player + " - Alt Rebounds", "PLAYER_ALT_REBOUNDS",
               runner(3, player + " Over 6.5", 1.85)),
        market("739.12", "To Record 7+ Rebounds", "SEVEN_REBOUNDS", runner(4, player, 1.87)),
    ]
    body = {"attachments": {"markets": {m["marketId"]: m for m in products}}}
    return fanduel.parse_props(body, LEAGUE, event)


def test_fd_distinct_products_never_supply_a_side_or_improve_the_main_price(fd):
    a, b, ladder, milestone = fd
    expected = [[PID, "rebounds", "full_game", 6.5, 1.82, 1.94, "main"]]
    assert handoff([milestone]) == [[PID, "rebounds", "full_game", 6.5, 1.87, None, "alternate"]]
    assert handoff([ladder, milestone]) == handoff([milestone, ladder]) == []
    for others in ([ladder], [milestone], [ladder, milestone]):
        assert handoff([a, b, *others]) == handoff([*reversed(others), b, a]) == expected
        assert handoff([a, *others]) == handoff([b, *others]) == []
    # The two native types remain separate in the canonical store.
    batch = bridge.to_offers(fd, LEAGUE, "espn:2", NOW, SimpleNamespace(player=lambda *_: (PID, None)))
    assert {(q.variant, q.side("over").price) for q in batch.records} == {("main", 1.82), ("alternate", 1.87)}
    assert handoff([a, b, dict(ladder, line=8.5)]) == expected + [
        [PID, "rebounds", "full_game", 8.5, 1.85, None, "alternate"],
    ]


@pytest.mark.parametrize("index,field,change", [
    (0, "provider_market_id", "739.20"), (1, "provider_selection_id", 1),
    (0, "stat_label", "Points"), (1, "stat_label", "Blocks"),
    (2, "provider_market_id", "739.10"), (2, "provider_selection_id", 2),
    (2, "provider_player_id", 11), (2, "player", "Taylor Jones Jr."), (2, "side", "under"),
    (2, "stat_label", "Alt Blocks"), (3, "stat_label", "To Record 6+ Rebounds"),
    (3, "provider_market_id", "739.11"), (3, "provider_selection_id", 3),
    (3, "provider_updated_at", "2026-12-26T02:39:00Z"), (3, "start", "2026-12-26T03:29:00Z"),
])
def test_fd_conflicting_identity_label_selection_or_timing_cannot_rescue_a_pair(fd, index, field, change):
    fd[index][field] = change
    assert handoff(fd) == handoff(fd[::-1]) == []


def test_fd_repeated_or_ambiguous_products_cannot_add_a_second_vote(fd):
    a, b, ladder, milestone = fd
    for extra in (a, ladder, dict(a, price_decimal=1.91),
                  dict(milestone, provider_market_id="739.20", provider_selection_id=5),
                  dict(ladder, provider_market_id="739.21", provider_selection_id=6)):
        assert handoff([*fd, extra]) == handoff([extra, *fd]) == []
    assert handoff([dict(o, jurisdiction="other") for o in fd]) == []
    assert handoff([dict(o, start=NOW) for o in fd]) == []
    assert handoff([dict(o, provider="bovada", book="bovada") for o in fd]) == []


def test_fd_mismatch_between_bridge_and_native_products_fails_closed(fd):
    resolver = SimpleNamespace(player=lambda *_: (PID, None))
    batch = bridge.to_offers(fd, LEAGUE, "espn:2", NOW, resolver)
    for i in (0, 1, 3):
        raw = fd.copy()
        raw[i] = dict(fd[i], price_decimal=1.97)
        assert live_prices._rows("nba", "fanduel", EVENT, NOW, raw, batch.records) == []
