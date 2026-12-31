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


def test_rushing_yards_uses_the_published_nfl_series_in_one_existing_turn(tmp_path):
    # https://kalshi.com/markets/kxnflrshyds/pro-football-rushing-yards/kxnflrshyds-26dec27jacdal
    from urllib.parse import parse_qs, urlsplit

    bp.reset()
    sent = []

    def fetch(url, **kw):
        sent.extend(parse_qs(urlsplit(url).query)["series_ticker"])
        return 200, b'{"markets":[]}', None

    try:
        for i in range(10):
            bp.poll_kalshi_props(tmp_path, fetch=fetch, clock=lambda: 1798000000.0 + 5 * i)
        assert len(set(sent)) == len(sent) == 9
        assert "KXNFLRSHYDS" in sent and "KXNFLRUSHYDS" not in sent
        series = bp.providers()["kalshi_props"]["feed"]["series"]["nfl"]
        assert series["KXNFLRSHYDS"] == ["rush_yds", "game"]
    finally:
        bp.reset()


def test_kalshi_props_offers_parses_live_schema():
    now = 1798000000.0
    doc = {
        "markets": [
            {
                "ticker": "KXNBAPTS-26DEC23UTANYK-NYKOANUNOBY8-25",
                "event_ticker": "KXNBAPTS-26DEC23UTANYK",
                "title": "OG Anunoby: 25+ points",
                "floor_strike": 24.5,
                "strike_type": "greater",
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
                "strike_type": "greater",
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
                "strike_type": "greater",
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


class _Resp:
    def __init__(self, code, body=b'{"markets": []}', headers=None):
        self.status_code, self.content, self.headers = code, body, headers or {}

    def raise_for_status(self):
        assert self.status_code < 400


def _market(ticker, player, line=24.5):
    n = int(line + .5)
    return {"ticker": f"{ticker}-26DEC23UTANYK-NYKX-{n}", "event_ticker": f"{ticker}-26DEC23UTANYK", "title": f"{player}: {n}+", "floor_strike": line,
            "strike_type": "greater",
            "yes_ask_dollars": "0.21", "no_ask_dollars": "0.85", "expected_expiration_time": "2027-12-24T03:30:00Z", "status": "active"}


def test_one_series_per_turn_through_the_shared_gate_and_a_hold_keeps_what_was_read(monkeypatch, tmp_path):
    """2026-12-23: nine requests in a row on their own path ran every Kalshi reader of the service into HTTP 429."""
    import kalshi
    monkeypatch.setenv("SCOUT_BOOK_KALSHI_PROPS", "1"); monkeypatch.setenv("SCOUT_DFS_KALSHI_PROPS", "1")
    bp.reset()
    t0, clock, sent, limited = 1798000000.0, [1798000000.0], [], []
    kalshi.COOL.update(until=0.0, hits=0)

    def get(url, params=None, headers=None, timeout=None):
        sent.append(url)
        if limited:
            return _Resp(429, headers={"Retry-After": "40"})
        ticker = url.split("series_ticker=")[1].split("&")[0]
        return _Resp(200, json.dumps({"markets": [_market(ticker, "OG Anunoby")] if ticker.startswith("KXNBA") else []}).encode())
    monkeypatch.setattr(kalshi.requests, "get", get)
    turn = lambda: bp.poll_kalshi_props(str(tmp_path), clock=lambda: clock[0])
    n = sum(len(x) for x in bp.providers()["kalshi_props"]["feed"]["series"].values())
    for i in range(3):
        st = turn(); clock[0] += 5
        assert len(sent) == i + 1 and st["failures"] == 0 and len(st["offers"]) == i + 1        # one request a turn, shown at once
    limited.append(1)
    st = turn()
    assert len(sent) == 4 and st["last_error"] == "HTTP 429" and len(bp.offers("kalshi_props", "nba", clock[0])) == 3
    assert 40 <= st["next_at"] - clock[0] <= 46
    turn(); assert len(sent) == 4                                            # nothing is sent during the hold
    try:
        kalshi.fetch_events(); raise AssertionError("the moneyline reader shares the hold")
    except kalshi.RateLimited:
        assert len(sent) == 4
    limited.clear(); kalshi.COOL.update(until=0.0, hits=0); clock[0] = st["next_at"]
    for _ in range(n - 4):
        turn(); clock[0] += 5
    assert len({u for u in sent}) == n and all(u.startswith(kalshi.API + "/markets?") for u in sent)
    st = turn(); assert len(sent) == n and st["next_at"] == t0 + 300        # every series once, including the 429
    assert [len(bp.offers("kalshi_props", "nba", t0 + x)) for x in (1199, 1204, 1206, 1211)] == [3, 2, 1, 0]
    for i in range(4):
        clock[0] = t0 + 300 + 5 * i
        turn()
        assert len(sent) == n + 1 + i and sent[-1] == sent[i]
    assert len(bp.offers("kalshi_props", "nba", clock[0])) == 4
    kalshi.COOL.update(until=0.0, hits=0)
    bp.reset()


def test_uniform_card_css_rules_present():
    css = (Path(__file__).resolve().parent.parent / "web" / "v3" / "board.css").read_text(encoding="utf-8")
    assert "uniform-cards-1223" in css
    assert "max-width:128px" in css
    assert ".h-c-edge .h-below{white-space:nowrap!important" in css
