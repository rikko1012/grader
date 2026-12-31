"""How many member-API requests one board opening makes while the server is busy, in a real browser against the real routes and
made-up lines. The counts are printed and part of the failure text, so the same test gives the number before and after a change.

The busy server is the one of the live captures of 2026-12-31: every tab check is answered from an ageing copy (deferred), both apps
have lines in every league, and one more league (MLB) is empty and slow to read again."""
import time
from collections import Counter

import pytest

import background_turn
import server
import workspace_newsports as wn
from tests.test_upgrade_browser import PHONE, browser, context, env  # noqa: F401
from tests.test_workspace_newsports_1211 import SW, ns, offer, publish  # noqa: F401

STAY_S = 45                                                    # every early recheck of the page (4 to 23 s apart) is over by then
LEAGUES = {"cbb": ("points", "G"), "cfb": ("pass_yds", "QB"), "nhl": ("shots_on_goal", "C")}


@pytest.fixture
def busy(ns, monkeypatch):  # noqa: F811
    for sport, (stat, role) in LEAGUES.items():
        for app in ("prizepicks", "underdog"):
            publish(ns, monkeypatch, sport, [offer(sport, f"{sport}-{app}", stat=stat, role=role, platform=app, player="Test Player")], platform=app)
        monkeypatch.setenv(SW[sport], "1")
    monkeypatch.setenv(SW["mlb"], "1")
    now, build = time.time(), wn._build
    wn._SNAP["mlb"] = dict(body=b"{}", index={}, props={}, feeds={"prizepicks": {"state": "empty"}}, rows=0, open_until=0, at=now - 30, built_at=now - 30)

    def slow(srv, sport):
        if sport == "mlb":
            time.sleep(2)
            raise wn.Down("busy")
        return build(srv, sport)
    monkeypatch.setattr(wn, "_build", slow)
    monkeypatch.setattr(background_turn, "discovery_deferred", background_turn.discovering)
    return ns


def opened(browser, site, path, ready, stay):  # noqa: F811
    c = context(browser, site, PHONE)
    c.add_cookies([{"name": server.UI_NEXT_COOKIE, "value": "next", "url": site.url}])
    c.add_init_script("try{localStorage.setItem('scout-tour-v1','seen')}catch(e){}")
    p, calls, errors, told = c.new_page(), [], [], []
    p.on("pageerror", lambda e: errors.append(str(e)))
    p.on("response", lambda r: told.append(r) if r.url.endswith("/api/upgrade/me") else None)
    p.on("request", lambda r: calls.append((r.method, r.url.split("/api/upgrade/", 1)[1])) if "/api/upgrade/" in r.url else None)
    try:
        p.goto(site.url + path)
        p.wait_for_selector(ready, timeout=30000)
        p.wait_for_timeout(stay * 1000)
        assert not errors, errors
        return Counter(m + " " + u.split("?")[0] for m, u in calls), calls, [r.json()["features"] for r in told]
    finally:
        c.close()


def test_requests_of_one_board_opening_on_a_busy_server(browser, busy):  # noqa: F811
    n, calls, told = opened(browser, busy, "/#/board?sport=nba", "#hub-rows tr[data-record]", STAY_S)
    pending = [bool(f.get("discovery_pending")) for f in told]
    start = [u for m, u in calls if m == "GET" and u == "state"]
    checks = Counter(u for m, u in calls if u.startswith("sport-lines?"))
    said = f"REQUESTS board: {sum(n.values())} in {STAY_S} s: {dict(n.most_common())} checks {dict(checks)} pending {pending}"
    print(said, flush=True)
    # /me is asked again only while a league that was never read is being read for the first time (the empty one is known here)
    assert told[0].get("sport_recheck") == ["mlb"], told[0]        # named for a link to it; nothing is asked again for that here
    assert len(start) == 1 and n["GET me"] <= 2 and pending[-1] is False and checks and max(checks.values()) <= 1, said
