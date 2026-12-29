"""An exchange's executable ask is displayable, never proof of a two-sided price."""
from dataclasses import replace

import pytest

import card_books
import workspace_ev as ev
import workspace_market_edge as edge
import workspace_markets as tools
import workspace_sports as ws
from gradecore import fair
from sports import adapters, board_view, market_view, snapshots
from sports.model import market
from sports.tests import helpers as h

NOW = 1798510000
T = "2026-12-29T02:06:30Z"
EVENT = h.event(start="2026-12-29T06:00:00Z")


def _rung(bid, ask):
    eid = "KXNBAPTS-26DEC29LACCHI"
    m = dict(volume_fp="12", ticker=eid + "-CHI12-5", event_ticker=eid, yes_bid_dollars=bid,
             yes_ask_dollars=ask, no_bid_dollars=round(1 - ask, 4), no_ask_dollars=round(1 - bid, 4),
             yes_sub_title="Player A: 6+", floor_strike=5.5, strike_type="greater", status="active")
    data = dict(event_ticker=eid, series_ticker="KXNBAPTS", markets=[m])
    q = adapters.kalshi_offers([data], {"key": "nba"}, T, "points").records[0]
    ref = h.offer()
    return replace(q, event_id=ref.event_id, player_id=ref.player_id)


def _price(rows, minimum=2):
    leg = dict(key="k", sport="nba", book_rows=rows, side="over", line=5.5)
    out = ev._price_legs([leg], ev.params({"min_books": minimum}), NOW)[0]
    price, hidden = out["k", "over"]
    return (price if price and price.get("p") is not None else None), hidden


def _card(book):
    r = {"offer": {"platform": "prizepicks", "offer_id": "p"}, "player": {"name": "P"},
         "market": {"stat": "points", "period": "full_game"}, "event": {"start_utc": EVENT.start_utc}}
    s = {"index": {("prizepicks", "p"): {"books": ([book], [])}}}
    return list(card_books._snapshot_rows("nba", [r], s))[0][1]


def _ordinary():
    return dict(platform="fanduel", kind="devig", line=5.5, seen_at=T, over=1.20, under=5.0)


@pytest.mark.parametrize("bid,ask,side", [(.96, 1., "under"), (0., .04, "over")])
def test_actual_kalshi_adapter_endpoints_never_form_a_consensus_or_second_ev_family(bid, ask, side):
    q = _rung(bid, ask)
    assert q.offered_sides() and set(q.offered_sides()) == {side}
    assert market.quote_prob(q, EVENT, T)[0] is None
    pp = h.offer(line=5.5, observed_at=T, known_at=T)
    mk = market_view.row_view([("p", pp)], [("k", q, {})], EVENT, T, "nba", 0., fallback=True)
    assert mk["c"] is None and not mk.get("fb") and not mk["bk"][0]["in"]
    book = ws._book_rows(mk, 5.5)[0][0]
    assert book["kind"] == "one_sided" and book["chance"] is None and not book["in_consensus"]
    assert _price([book], 1)[0] is None
    assert _price([_ordinary(), book]) == (None, "books")
    assert _price([_ordinary(), book], 1)[0]["p"] == _price([_ordinary()], 1)[0]["p"]
    offers = edge._offers_of_bookrow(book, ev.price_limits(), NOW)[1]
    assert [(o[0], o[5]) for o in offers] == [(side, pytest.approx(.04))]
    card = _card(book)
    assert card[side] == {"offered": True, "price": .04}
    assert card["under" if side == "over" else "over"] is None
    assert tools.exchange_prices(book["over"]) == ((None, pytest.approx(25)) if side == "under" else (25, None))


@pytest.mark.parametrize("platform", ["kalshi", "polymarket"])
@pytest.mark.parametrize("missing", ["over", "under"])
def test_missing_offered_flag_vetoes_lingering_yes_numbers_even_when_both_are_inside(platform, missing):
    q = _rung(.46, .48)
    q = replace(q, platform=platform, sides=tuple(replace(s, offered=False) if s.side == missing else s for s in q.sides),
                liquidity=(("volume", 40), ("liquidity", 50)))
    assert market.quote_prob(q, EVENT, T)[0] is None
    raw = dict(q.to_dict(), record_id="x", last_seen_at=T, gradable=False)
    assert board_view.own_chance(raw) is None
    assert board_view.own_chance({"k": [.46, .48], "o": [s.offered for s in q.sides]}) is None
    partial = [.46, None] if missing == "over" else [None, .48]
    assert snapshots.compact_quote(raw)["k"] == partial
    assert market_view.reading(q) == dict(kind="one_sided", c=None, over=partial, under=None)


@pytest.mark.parametrize("pair", [(.96, 1.), (0., .04), (.46, None), (None, .48), (.46, float("nan")),
                                  (.52, .48), (True, .5)])
def test_pre_fix_snapshot_cannot_reopen_ev_or_card_chance(pair):
    b = {"p": "kalshi", "l": 5.5, "kind": "mid", "c": .98, "in": True, "over": pair, "t": T}
    rows, _ = ws._book_rows({"bk": [b]}, 5.5)
    assert all(r["chance"] is None and not r["in_consensus"] for r in rows)
    assert fair.exchange_mid(*pair)[0] is None
    assert _price([dict(platform="kalshi", seen_at=T, line=5.5, kind="mid", over=pair)], 1)[0] is None


def test_valid_pair_unchanged_disallowed_sources_missing_sides_and_expired_fail_closed():
    q = _rung(.46, .48)
    assert market.quote_prob(q, EVENT, T) == (.47, None)
    b = dict(p="kalshi", l=5.5, t=T, **market_view.reading(q))
    book = ws._book_rows({"bk": [b]}, 5.5)[0][0]
    assert _price([book], 1)[0]["p"] == .47
    assert _price([book, _ordinary()])[0]["p"] > .47
    assert _price([dict(book, kind="one_sided")], 1)[0] is None
    assert _price([dict(book, platform="novig")], 1)[0] is None
    assert _price([dict(book, seen_at="2026-12-29T01:00:00Z")], 1)[0] is None
    assert not edge._offers_of_bookrow(dict(book, over=[None, .48]), ev.price_limits(), NOW + 3600)[1]
    assert ev._exchange([.46, .48, .9]) == (None, None)
    assert tools.exchange_prices(book["over"]) == (pytest.approx(1 / .48), pytest.approx(1 / .54))


def test_old_headline_consensus_drops_contamination_without_rescuing_held_leg():
    mk = {"bk": [{"p": "kalshi", "in": True, "l": 5.5, "kind": "mid", "over": [.96, 1.]}],
          "l": 5.5, "c": dict(n=1, used=["kalshi"], po=.98, pu=.02)}
    doc = {"fc": {"f": dict(m="sm-1", po=.63, pu=.37, mu=6.5)}}
    q = {"r": "r", "l": 5.5, "f": "f"}
    assert ws._read_of(doc, {"mk": mk}, q)[2:4] == (None, None)
    mk["c"]["used"] = ["fanduel"]
    assert ws._read_of(doc, {"mk": mk}, q)[2] == mk["c"]
    mk["at"] = {"r": dict(n=1, used=["kalshi"], po=.55, pu=.45)}
    assert ws._read_of(doc, {"mk": mk}, dict(q, l=7.5))[2] == mk["at"]["r"]
    assert ws._book_rows({"bk": [dict(mk["bk"][0], kind="none")]}, 5.5) == ([], [])
