"""Kalshi public player-prop feed + uniform player card polish regression tests."""
import json
from pathlib import Path

import book_providers as bp


def test_kalshi_props_registered_in_providers_and_pollers():
    p = bp.providers()
    assert "kalshi_props" in p
    assert "kalshi_props" in bp.POLLERS
    cfg = p["kalshi_props"]
    assert cfg["flag"] == "SCOUT_BOOK_KALSHI_PROPS"
    assert cfg["board_flag"] == "SCOUT_DFS_KALSHI_PROPS"
    assert cfg["board_only"] is True
    assert set(cfg["sports"]) == {"nba", "nfl"}


def test_kalshi_props_offers_parses_live_schema():
    now = 1798000000.0
    doc = {
        "markets": [
            {
                "ticker": "KXNBAPTS-26DEC23UTANYK-NYKOANUNOBY8-25",
                "event_ticker": "KXNBAPTS-26DEC23UTANYK",
                "title": "OG Anunoby: 25+ points",
                "floor_strike": 24.5,
                "yes_ask_dollars": "0.2100",
                "no_ask_dollars": "0.8500",
                "expected_expiration_time": "2027-12-24T03:30:00Z",
                "status": "active",
            },
            {
                "ticker": "KXNBAPTS-26DEC23UTANYK-NYKCLOSED-10",
                "event_ticker": "KXNBAPTS-26DEC23UTANYK",
                "title": "Closed Player: 10+ points",
                "floor_strike": 9.5,
                "yes_ask_dollars": "0.50",
                "no_ask_dollars": "0.50",
                "expected_expiration_time": "2027-12-24T03:30:00Z",
                "status": "closed",
            },
        ]
    }
    offers, skipped = bp.kalshi_props_offers(doc, "nba", "KXNBAPTS", ["points", "game"], now)
    assert len(offers) == 1
    o = offers[0]
    assert o["player"] == "OG Anunoby"
    assert o["team"] == "NYK"
    assert o["stat"] == "points"
    assert o["period"] == "game"
    assert o["line"] == 24.5
    assert o["over"]["offered"] is True and abs(o["over"]["price"] - 0.21) < 1e-6
    assert o["under"]["offered"] is True and abs(o["under"]["price"] - 0.85) < 1e-6
    assert o["event_teams"] == ["nyk", "uta"]
    assert skipped.get("not open") == 1


def test_poll_kalshi_props_updates_state_and_offers(tmp_path):
    bp.reset()
    sample = {
        "markets": [
            {
                "ticker": "KXNBAPTS-26DEC23UTANYK-NYKOANUNOBY8-25",
                "event_ticker": "KXNBAPTS-26DEC23UTANYK",
                "title": "OG Anunoby: 25+ points",
                "floor_strike": 24.5,
                "yes_ask_dollars": "0.2100",
                "no_ask_dollars": "0.8500",
                "expected_expiration_time": "2027-12-24T03:30:00Z",
                "status": "active",
            }
        ]
    }
    raw = json.dumps(sample).encode("utf-8")

    def fake_fetch(url, **kw):
        if "KXNBAPTS" in url:
            return 200, raw, {}
        return 200, b'{"markets":[]}', {}

    st = bp.poll_kalshi_props(str(tmp_path), fetch=fake_fetch, clock=lambda: 1798000000.0, sleep=lambda _: None)
    assert st["failures"] == 0
    assert len(st["offers"]) == 1
    assert st["offers"][0]["player"] == "OG Anunoby"


def test_uniform_card_css_rules_present():
    css = (Path(__file__).resolve().parent.parent / "web" / "v3" / "board.css").read_text(encoding="utf-8")
    assert "uniform-cards-1223" in css
    assert "max-width:128px" in css
    assert ".h-c-edge .h-below{white-space:nowrap!important" in css
