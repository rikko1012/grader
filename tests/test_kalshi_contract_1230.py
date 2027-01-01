"""A Kalshi contract that contradicts itself, is closed or whose asks cross has no price on the Kalshi tab; a withdrawn one leaves at once."""
import json
from pathlib import Path

import pytest

import book_providers as bp
from price_contracts import kalshi_contract as kc

NOW = 1798000000.0
EVENT = "KXNBAPTS-26DEC23UTANYK"
SERIES = ["points", "game"]


@pytest.fixture(autouse=True)
def _switched_on(monkeypatch):
    """What this file describes is behind the owner's switches, which are off unless he sets them to 1."""
    monkeypatch.setenv("SCOUT_KALSHI_NEWEST_1230", "1")


def contract(n=20, **k):
    return {"ticker": f"{EVENT}-NYKJDOE1-{n}", "event_ticker": EVENT, "status": "active", "market_type": "binary", "result": "",
            "yes_sub_title": f"Jon Doe: {n}+", "title": f"Jon Doe: {n}+ points", "strike_type": "greater", "floor_strike": n - .5,
            "yes_bid_dollars": "0.4300", "yes_ask_dollars": "0.4500", "no_bid_dollars": "0.5500", "no_ask_dollars": "0.5700",
            "open_time": "2026-12-20T00:00:00Z", "close_time": "2027-12-25T00:00:00Z", "occurrence_datetime": "2027-12-24T03:30:00Z", **k}


def rows(*markets):
    return bp.kalshi_props_offers({"markets": list(markets)}, "nba", "KXNBAPTS", SERIES, NOW)


def test_a_sound_contract_is_shown_as_before():
    (o,), skipped = rows(contract())
    assert (o["player"], o["team"], o["line"], o["over"]["price"], o["under"]["price"], skipped) == ("Jon Doe", "NYK", 19.5, .45, .57, {})
    assert len(rows({k: v for k, v in contract().items() if k != "yes_sub_title"})[0]) == 1    # the title is the one that counts
    (o,), _ = rows(contract(no_ask_dollars="1.0000", yes_bid_dollars="0.0000", yes_bid_size_fp="0.00"))
    assert o["over"]["offered"] and not o["under"]["offered"] and o["under"]["price"] is None


@pytest.mark.parametrize("change, why", [
    (dict(floor_strike=21.5, strike_type="less"), "contradictory contract"),
    (dict(floor_strike=21.5), "contradictory contract"),
    (dict(strike_type="less"), "contradictory contract"),
    (dict(strike_type=""), "contradictory contract"),
    (dict(strike_type="between", cap_strike=24.5), "contradictory contract"),
    (dict(cap_strike=24.5), "contradictory contract"),
    (dict(title="Jon Doe: 22+ points"), "contradictory contract"),
    (dict(title="Sam Roe: 20+ points"), "contradictory contract"),
    (dict(ticker=EVENT + "-NYKJDOE1-22"), "contradictory contract"),
    (dict(market_type="scalar"), "contradictory contract"),
    (dict(floor_strike=None), "no strike"),
    *((dict(title=t, **sub), "no player title") for sub in ({}, dict(yes_sub_title=None)) for t in
      (None, "", 20, "Jon Doe", "Will Jon Doe score 20+ points?", "Jon Doe: at least 20 points", "Sam Roe: at least 20 points", ": 20+ points")),
    (dict(yes_sub_title="Jon Doe: at least 20"), "no player title"),
    (dict(yes_sub_title="Sam Roe: 20+"), "contradictory contract"),
    (dict(event_ticker="KXNBAREB-26DEC23UTANYK"), "another event"),
    (dict(ticker="KXNBAPTS-26DEC24UTANYK-NYKJDOE1-20"), "another event"),
    (dict(status="closed"), "not open"),
    (dict(status="finalized"), "not open"),
    (dict(result="yes"), "not open"),
    (dict(close_time="2026-12-20T00:00:00Z"), "not open"),
    (dict(open_time="2027-12-20T00:00:00Z"), "not open"),
    *((dict([(k, v)]), "unreadable time") for k in kc.TIMES for v in ("soon", 1798000000, "2027-12-20", "")),
    *((dict([(k, v)]), "unreadable size") for k in ("yes_ask_size_fp", "yes_bid_size_fp") for v in ("-1.00", "many", True, "")),
    (dict(yes_ask_dollars=".40", no_ask_dollars=".40", yes_bid_dollars=None, no_bid_dollars=None), "crossed price"),
    (dict(yes_ask_dollars=".40", no_ask_dollars=".60", yes_bid_dollars=None, no_bid_dollars=None), "crossed price"),
    (dict(yes_ask_dollars=".40", no_ask_dollars=None, yes_bid_dollars=".45", no_bid_dollars=None), "crossed price"),
    (dict(yes_ask_dollars=None, no_ask_dollars=".57", yes_bid_dollars=None, no_bid_dollars=".57"), "crossed price"),
    (dict(no_bid_dollars=".78"), "contradictory prices"),
    (dict(yes_bid_dollars=".38"), "contradictory prices"),
    (dict(no_bid_dollars=".5501"), "contradictory prices"),
    (dict(yes_ask_dollars="1.0000"), "contradictory prices"),
    (dict(no_ask_dollars="0"), "contradictory prices"),
    (dict(yes_ask_dollars="1.0", no_ask_dollars="0", yes_bid_dollars="0", no_bid_dollars="0"), "no two-sided price"),
    (dict(yes_ask_dollars=None, no_ask_dollars=None), "no two-sided price"),
    *((dict([(k, v)]), "unreadable price") for k in ("yes_ask_dollars", "no_ask_dollars", "yes_bid_dollars", "no_bid_dollars") for v in ("nan", True, "", "1.01", "-0.01")),
    *((dict.fromkeys(k, "0.00"), "a price with nothing for sale") for k in (("yes_ask_size_fp",), ("yes_bid_size_fp",), ("yes_ask_size_fp", "yes_bid_size_fp"))),
])
def test_a_contract_that_does_not_hold_together_shows_no_price(change, why):
    got, skipped = rows(contract(**change), contract(25))
    assert [o["line"] for o in got] == [24.5] and skipped == {why: 1}


def _before(m, now):
    """What the reader asked for before Dec 30, 2026: (player, line, Over price, Under price) or None."""
    title, line = str(m.get("title") or ""), kc.number(m.get("floor_strike"))
    price = [p if (p := kc.number(m.get(k))) is not None and 0 < p < 1 else None for k in ("yes_ask_dollars", "no_ask_dollars")]
    ok = m.get("status") in ("active", "open") and ":" in title and title.split(":")[0].strip() and line is not None and line >= 0 and any(price)
    return (title.split(":", 1)[0].strip(), line, *price) if ok else None


def test_the_check_only_refuses():
    """Every pair of odd values: a contract that has a price now had the same player, line and two prices before."""
    odd = {"title": (None, "", "Jon Doe", "Sam Roe: 20+ points", "Jon  Doe: 20+ points", " Jon Doe : 20+", "Will Jon Doe score 20+?"),
           "yes_sub_title": (None, "", "Sam Roe: 20+", "Jon Doe", "jon doe: 20+"), "floor_strike": (None, "19.5", 20, -.5, 21.5), "status": ("open", "closed", None),
           "strike_type": (None, "less"), "cap_strike": (21.5,), "result": ("yes", None), "market_type": (None, "scalar"),
           "yes_ask_dollars": (None, "0", "1.0000", "0.60", .45), "no_ask_dollars": (None, "1.0000", "0.40"), "yes_bid_dollars": (None, "0.50"),
           "yes_ask_size_fp": ("0", "5"), "yes_bid_size_fp": ("0.00", None), "close_time": (None, "2026-01-01T00:00:00Z"), "open_time": (None, "2027-12-01T00:00:00Z"),
           "ticker": (EVENT + "-NYKJDOE1", EVENT + "-NYKJDOE1-21")}
    one = [(k, v) for k, vs in odd.items() for v in vs]
    shown = 0
    for a in one:
        for b in one:
            m = contract(**{**dict([a]), **dict([b])})
            got = kc.read(m, "KXNBAPTS", NOW)[0]
            shown += got is not None
            assert got is None or got == _before(m, NOW), (a, b)
    assert shown > 100


def test_real_saved_contracts_all_pass():
    doc = json.loads((Path(__file__).resolve().parent.parent / "sports/tests/fixtures/kalshi_nbapts.json").read_text(encoding="utf-8"))
    ms = [m for e in doc["events"] for m in e["markets"]]
    assert len(ms) == 8 and all(kc.read(m, "KXNBAPTS", kc.epoch(m["open_time"]) + 3600)[1] is None for m in ms)


def test_a_withdrawn_price_leaves_at_once_and_a_failed_read_withdraws_nothing(monkeypatch, tmp_path):
    monkeypatch.setenv("SCOUT_BOOK_KALSHI_PROPS", "1")
    monkeypatch.setenv("SCOUT_DFS_KALSHI_PROPS", "1")
    bp.reset()
    clock, answer = [NOW], [[contract()]]

    def fetch(url, **k):
        if answer[0] is None:
            raise bp.FetchError("HTTP 500", 500)
        ms = answer[0] if "series_ticker=KXNBAPTS&" in url else []
        return 200, json.dumps({"markets": ms}).encode(), None

    def turns(n=9):
        for _ in range(n):
            bp.poll_kalshi_props(str(tmp_path), fetch=fetch, clock=lambda: clock[0])
            clock[0] += 5
    try:
        turns()
        assert len(bp.offers("kalshi_props", "nba", clock[0])) == 1
        answer[0], clock[0] = None, NOW + 301
        turns(1)
        assert bp.state("kalshi_props")["failures"] == 1 and len(bp.offers("kalshi_props", "nba", clock[0])) == 1
        assert bp.offers("kalshi_props", "nba", NOW + 1201) == []      # the last good reading, within its own age only
        answer[0], clock[0] = [], bp.state("kalshi_props")["next_at"] + 1
        turns(1)
        assert bp.offers("kalshi_props", "nba", clock[0]) == []
    finally:
        bp.reset()
