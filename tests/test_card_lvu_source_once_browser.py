"""lc-4 item 6 in a real browser: the live reason that already ends "(market price)" shows "market price" once on the Why line
and in "Behind the grade", with its date kept; item 1: a block carrying the offered side (one-sided line) renders no side in the
block. Both designs, 1440 and a 375px phone, no page error, no horizontal scroll."""
import json
import re

import pytest

import line_usual as lu
import workspace_api
import server
from tests.test_upgrade_browser import browser, env, context, no_h_scroll  # noqa: F401
from tests.test_card_line_vs_usual_browser import DESK, PHONE, LABEL, open_nba_card, card, flags  # noqa: F401

LIVE = "Lunacy win chance for this match 29% vs a median of 54% in 6 of the matches behind the usual line (market price)"


def live_block(line):
    prior = [{"event": f"e{i}", "start": f"2026-11-{10 + i:02d}T18:00:00Z", "line": line + 3.0} for i in range(6)]
    b = lu.block(line, lu.usual(prior), [{"code": "underdog_more", "text": LIVE, "source": "market price", "as_of": "2026-11-29T12:00:00Z"}])
    b["headline"] = lu.headline(b)
    b.update({"sides": ["over"], "available_side": "over", "side": "under", "one_sided": True})   # item 1: never rendered
    return b


def inject(c):
    def handle(route):
        resp = route.fetch()
        try:
            doc = resp.json()
        except Exception:
            return route.fulfill(response=resp)
        line = ((doc.get("record") or {}).get("offer") or {}).get("line")
        if isinstance(line, (int, float)):
            doc["line_vs_usual"] = live_block(line)
        route.fulfill(response=resp, body=json.dumps(doc), headers={**resp.headers, "content-type": "application/json"})
    c.route(re.compile(r"/line\?"), handle)


@pytest.mark.parametrize("design", ["previous", "next"])
@pytest.mark.parametrize("size", [DESK, PHONE], ids=["1440", "375"])
def test_market_price_source_shows_once_with_its_date(browser, env, monkeypatch, design, size):
    monkeypatch.delenv("UI_NEXT", raising=False)
    workspace_api.reset()
    c = context(browser, env, size)
    if design == "next":
        c.add_cookies([{"name": server.UI_NEXT_COOKIE, "value": "next", "url": env.url}])
    inject(c)
    try:
        p = open_nba_card(c, env, size)
        got = card(p)
        assert len(got["own"]) == 1, got
        why = got["own"][0]["text"]
        assert why.count("market price") == 1 and "(market price) (2026-11-29)" in why, why          # was "(market price) (market price, 2026-11-29)"
        assert why.count(LABEL) == 1
        assert got["lvu"].count("market price") == 1 and "2026-11-29" in got["lvu"], got["lvu"]     # Behind the grade: once, date kept
        assert got["rows"] == 2
        assert not re.search(r"\b(over|under|more|less)\b", got["lvu"], re.I), got["lvu"]            # no side in the block
        no_h_scroll(p)
        assert not p.errors, p.errors
    finally:
        c.close()
