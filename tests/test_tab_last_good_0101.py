"""G8d (SCOUT_TAB_LAST_GOOD_0101): when market-edge, team-odds, more-props or market-tools
hits a transient refusal (capacity/memory _ADMISSION_BUSY, SharedWaitTimeout, or slow/503 sports),
serve the last good 200 copy strictly inside its own price/game/withdrawal deadlines instead of 503.
Never extends any deadline; fails closed once expired or withdrawn; switch=0 restores exact prior behavior."""
from __future__ import annotations

from datetime import datetime, timezone
import json
import threading
import time
import pytest

import background_turn as bt
import book_providers as bp
import book_tabs
import server
import team_odds
import workspace_books as wb
import workspace_market_edge as wme
import workspace_markets as wm


def _iso(ts: float) -> str:
    return datetime.fromtimestamp(ts, timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


@pytest.fixture
def clean_cache(monkeypatch):
    monkeypatch.setenv("SCOUT_TAB_LAST_GOOD_0101", "1")
    with server._RG:
        server._RESULTS.clear()
        server._INFLIGHT.clear()
        server._HARD_END.clear()
        server._RES_BYTES[0] = 0
    bp._DABBLE_LAST.clear()
    bp._DABBLE_BG.clear()
    yield
    with server._RG:
        server._RESULTS.clear()
        server._INFLIGHT.clear()
        server._HARD_END.clear()
        server._RES_BYTES[0] = 0
    bp._DABBLE_LAST.clear()
    bp._DABBLE_BG.clear()


def test_team_odds_last_good_serves_on_capacity_timeout_and_upstream_503_until_expiry(clean_cache, monkeypatch):
    now = time.time()
    good_body = json.dumps({
        "sport": "nba",
        "events": {
            "ev1": {
                "seen_at": _iso(now - 5),
                "expires_at": _iso(now + 220),
                "home": 0.55,
                "away": 0.45,
            }
        },
    }, separators=(",", ":")).encode()

    calls = [0]

    def compute():
        calls[0] += 1
        if calls[0] == 1:
            return 200, good_body
        return 503, b'{"error":"team_odds_unavailable"}'

    # 1. Initial successful build stores both stale window and strict hard_until (<= expires_at)
    st, body = server.shared(("ws_team_odds", "nba"), compute, ttl=30, wait=8, stale=90,
                             hard_until=team_odds._hard_until)
    assert st == 200 and body == good_body

    # 2. Age entry past ttl + stale (125s), still well inside event expires_at (+220s)
    with server._RG:
        e = server._RESULTS[("ws_team_odds", "nba")]
        aged = (now - 125.0, e[1], e[2], now - 5.0, e[4])
        info = server._HARD_END.pop(id(e))
        server._RESULTS[("ws_team_odds", "nba")] = aged
        server._HARD_END[id(aged)] = info

    # 2a. Leader hits upstream 503 -> serves verified last good 200 instead of 503!
    st2, body2 = server.shared(("ws_team_odds", "nba"), compute, ttl=30, wait=8, stale=90,
                               hard_until=team_odds._hard_until)
    assert st2 == 200 and body2 == good_body

    # 2b. Cached 503 during FAIL_KEEP -> still serves verified last good 200!
    st3, body3 = server.shared(("ws_team_odds", "nba"), compute, ttl=30, wait=8, stale=90,
                               hard_until=team_odds._hard_until)
    assert st3 == 200 and body3 == good_body

    # 2c. Admission busy (_ADMISSION_BUSY capacity/memory refusal) -> serves verified last good 200!
    with server._RG:
        server._RESULTS.pop(("!fail", ("ws_team_odds", "nba")), None)
    monkeypatch.setattr(server, "_build_shared", lambda *a, **k: server._ADMISSION_BUSY)
    st4, body4 = server.shared(("ws_team_odds", "nba"), compute, ttl=30, wait=8, stale=90,
                               hard_until=team_odds._hard_until)
    assert st4 == 200 and body4 == good_body

    # 2d. Waiter hits wait timeout (SharedWaitTimeout) -> serves verified last good 200 instead of raising!
    with server._RG:
        server._RESULTS.pop(("!fail", ("ws_team_odds", "nba")), None)
        ev = server._INFLIGHT[("ws_team_odds", "nba")] = threading.Event()
    try:
        st5, body5 = server.shared(("ws_team_odds", "nba"), compute, ttl=30, wait=0.02, stale=90,
                                   hard_until=team_odds._hard_until)
        assert st5 == 200 and body5 == good_body
    finally:
        with server._RG:
            server._INFLIGHT.pop(("ws_team_odds", "nba"), None)
        ev.set()

    # 3. Past event expires_at -> FAILS CLOSED (never extends a price or game clock!)
    with server._RG:
        cur = server._RESULTS[("ws_team_odds", "nba")]
        server._HARD_END[id(cur)] = (now - 1.0, None)
    st_exp, _ = server.shared(("ws_team_odds", "nba"), compute, ttl=30, wait=8, stale=90,
                              hard_until=team_odds._hard_until)
    assert st_exp == 503

    # 4. Rollback switch SCOUT_TAB_LAST_GOOD_0101=0 -> restores exact 503 behavior even inside hard_until
    with server._RG:
        cur = server._RESULTS[("ws_team_odds", "nba")]
        server._HARD_END[id(cur)] = (now + 200.0, None)
        server._RESULTS.pop(("!fail", ("ws_team_odds", "nba")), None)
    monkeypatch.setenv("SCOUT_TAB_LAST_GOOD_0101", "0")
    st_off, _ = server.shared(("ws_team_odds", "nba"), compute, ttl=30, wait=8, stale=90,
                              hard_until=team_odds._hard_until)
    assert st_off == 503


def test_more_props_last_good_fails_closed_on_expiry_and_book_withdrawal(clean_cache, monkeypatch):
    now = time.time()
    good_body = json.dumps({
        "sport": "nba",
        "records": [{
            "offer": {"platform": "sleeper", "expires_at": _iso(now + 250)},
            "event": {"start_utc": _iso(now + 600)},
        }],
    }, separators=(",", ":")).encode()

    withdrawn = {"sleeper": False}
    monkeypatch.setattr(wb, "withdrawn", lambda pid: withdrawn.get(pid, False))

    calls = [0]

    def compute():
        calls[0] += 1
        if calls[0] == 1:
            return 200, good_body
        return server._ADMISSION_BUSY

    st, body = server.shared(("ws_more_props", "nba"), compute, ttl=60, wait=10, stale=120,
                             hard_until=book_tabs._more_hard_until)
    assert st == 200 and body == good_body

    # Age past ttl + stale (180s), still inside expires_at (+250s)
    with server._RG:
        e = server._RESULTS[("ws_more_props", "nba")]
        aged = (now - 190.0, e[1], e[2], now - 5.0, e[4])
        info = server._HARD_END.pop(id(e))
        server._RESULTS[("ws_more_props", "nba")] = aged
        server._HARD_END[id(aged)] = info

    # Capacity refusal serves valid last good copy
    st2, body2 = server.shared(("ws_more_props", "nba"), compute, ttl=60, wait=10, stale=120,
                               hard_until=book_tabs._more_hard_until)
    assert st2 == 200 and body2 == good_body

    # Book withdrawn -> FAILS CLOSED immediately even though expires_at is in the future!
    withdrawn["sleeper"] = True
    with server._RG:
        server._RESULTS.pop(("!fail", ("ws_more_props", "nba")), None)
    st3, _ = server.shared(("ws_more_props", "nba"), compute, ttl=60, wait=10, stale=120,
                           hard_until=book_tabs._more_hard_until)
    assert st3 == 503


def test_market_edge_last_good_survives_dabble_poll_and_capacity_refusal(clean_cache, monkeypatch):
    now = time.time()
    good_body = json.dumps({
        "sport": "nba",
        "as_of": _iso(now),
        "rows": {},
        "props": {"p1": {"expires_at": _iso(now + 200), "n": 2}},
    }, separators=(",", ":")).encode()

    stamp = [("dabble", now - 2, None, (0,))]
    monkeypatch.setattr(bp, "_dabble_key", lambda sports: stamp[0])
    monkeypatch.setattr(bp, "state", lambda pid: {"deadlines": {"nba": [now + 220]}})
    monkeypatch.setattr(wb, "withdrawn", lambda pid: False)

    calls = [0]

    def compute():
        calls[0] += 1
        if calls[0] == 1:
            return 200, good_body
        return server._ADMISSION_BUSY

    key = wme._shared_key("nba")
    st, body = bp.shared_with_dabble(server, key, compute, ("nba",), ttl=30, wait=10, stale=60,
                                     hard_until=wme._edge_hard_until("nba"))
    assert st == 200 and body == good_body

    # Simulate Dabble poll advancing 'at' + elapsed past 90s stale window, while still inside +200s deadline
    stamp[0] = ("dabble", now + 100, None, (0,))
    bp._DABBLE_LAST[key] = (bp._DABBLE_LAST[key][0], 200, good_body, now - 100.0)
    # New stamp hits _ADMISSION_BUSY -> falls back to valid last good copy (200) instead of 503!
    st2, body2 = bp.shared_with_dabble(server, key, compute, ("nba",), ttl=30, wait=10, stale=60,
                                       hard_until=wme._edge_hard_until("nba"))
    assert st2 == 200 and body2 == good_body

    # Simulate Dabble deadline crossing (hard stamp changes!) -> MUST FAIL CLOSED (503)!
    stamp[0] = ("dabble", now + 105, None, (1,))
    st3, _ = bp.shared_with_dabble(server, key, compute, ("nba",), ttl=30, wait=10, stale=60,
                                   hard_until=wme._edge_hard_until("nba"))
    assert st3 == 503


def test_market_tools_last_good_serves_previous_valid_sheet_across_key_change_on_busy(clean_cache, monkeypatch):
    now = time.time()
    monkeypatch.setenv("SCOUT_EDGE_OPEN", "1")
    good_sheet = b'{"sports":{"nba":{"ev":[]}}}'

    # Existing valid sheet under an earlier live+source key inside its strict _lifetime (now + 120)
    old_key = ("ws_market_sheet", "live-1", "src-1")
    with server._RG:
        server._store_result(old_key, 200, good_sheet, ttl=60, keep=120)

    # New key arrives because live prices ticked, and admission refuses (650 MB busy!)
    monkeypatch.setattr("workspace_live_prices.suffix", lambda srv, ts: ("live-2",))
    monkeypatch.setattr(wm, "_published", lambda: ("src-2",))
    monkeypatch.setattr(server, "_build_shared", lambda *a, **k: server._ADMISSION_BUSY)

    st, body = wm.shared(server, view=True)
    assert st == 200 and body == good_sheet

    # Once old sheet passes its strict _lifetime -> FAILS CLOSED (503)!
    with server._RG:
        e = server._RESULTS[old_key]
        server._RESULTS[old_key] = (e[0], e[1], e[2], now - 1.0, e[4])
        server._RESULTS.pop(("!fail", ("ws_market_sheet", "live-2", "src-2")), None)
    st_exp, _ = wm.shared(server, view=True)
    assert st_exp == 503


def test_a_new_answer_never_inherits_the_limit_of_a_removed_one(monkeypatch):
    """Other code removes answers from _RESULTS itself; a later answer can get the same address."""
    import server
    monkeypatch.setenv("SCOUT_TAB_LAST_GOOD_0101", "1")

    class Ends(dict):                       # every address looks used before
        def pop(self, k, *d):
            self.cleared = getattr(self, "cleared", 0) + 1
            return dict.pop(self, k, *d)
    ends = Ends()
    monkeypatch.setattr(server, "_HARD_END", ends)
    key = ("inherit_test_0101",)
    try:
        with server._RG:
            server._store_result(key, 200, b"{}", 1, 1)
        assert ends.cleared >= 1 and id(server._RESULTS[key]) not in ends
    finally:
        server._RESULTS.pop(key, None)
