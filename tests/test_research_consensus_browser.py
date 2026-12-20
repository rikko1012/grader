"""A named, versioned fixture proves both sides of the market-compare screen. No live prices."""
import datetime as dt

import pytest

from tests.test_upgrade_browser import browser, context, env, no_h_scroll  # noqa: F401
from tests.test_ui_v3_board_browser import PROD_FLAGS, ROW
from tests.test_research_views_browser import capture, select_view


def _price_route(rows, route):
    import time

    at = int(time.time() - 2) * 1000
    since = dt.datetime.fromtimestamp(at / 1000, dt.timezone.utc).isoformat()
    until = at + 60_000
    response = {}
    for i, r in enumerate(rows):
        o = r["offer"]
        ident = ["nba", o["platform"], o["offer_id"], o["revision"], r["event"]["id"],
                 r["player"]["id"], r["player"]["key"], r["market"]["stat"], r["market"]["period"],
                 "standard", r["scout"]["read_rev"], o["seen_at"], r["event"]["start_utc"], o["line"]]
        if i == 2:
            ident[3] = "earlier-revision"
        item = dict(id=ident, side="over", pm=[
            dict(platform="kalshi", implied_over=.49, implied_under=.51, line=o["line"],
                 until=at + 300_000, seen_at=since, held=False, edge=.13),
            dict(platform="polymarket", implied_over=.46, implied_under=.54, line=o["line"],
                 until=at + 300_000, seen_at=since, held=False, edge=.16)])
        if i != 1:
            item["fair"] = dict(excl_push=True, sharp_book=False, p_over=.51, p_under=.49,
                                books=["fanduel", "betrivers"], families=2,
                                until=until, gap=.11, disagree=True)
        response[r["key"]] = item
    route.fulfill(json=dict(version="mcol-1", sport="nba", at=at, until=until, rows=response))


def _board(rows, route):
    response = route.fetch()
    if not response.ok:
        route.fulfill(response=response)
        return
    data = response.json()
    now = (dt.datetime.now(dt.timezone.utc)-dt.timedelta(seconds=30)).isoformat()
    rows.clear()
    for i, r in enumerate(data["records"][:3]):
        o = r["offer"]
        r["state"] = {"kind": "ok"}
        r.update(sport="nba", key="fixture-compare-" + str(i))
        r["market"].update(line_type="standard", period="full_game")
        r["event"].update(status="scheduled")
        r["player"]["id"] = "example-"+str(i)
        if i == 1:
            r["player"]["name"] = "Alexander Montgomery-Richardson"
        o.update(seen_at=now, revision="v2", platform="prizepicks", platform_label="PrizePicks")
        for side in ["over", "under"]:
            o[side].update(offered=True, payout=1)
        r["scout"].update(side="over", p_side=.62, p_over=.62, p_under=.38, p_push=0, read_rev="scout-v2",
                          shown=None, letter_held=False, uncalibrated=False, hold=None, chance_withheld=False)
        r["parity"] = dict(be=3**-.5, entry="PrizePicks Power 2-pick")
        r["payout"] = dict(modifier="standard", basis="pp_power2",
                           break_even=dict(over=3**-.5, under=3**-.5))
        rows.append(r)
    data["records"] = rows
    route.fulfill(response=response, json=data)


@pytest.mark.parametrize("width,theme", [(390, "dark"), (320, "light"), (1280, "dark")])
def test_consensus_filters_and_locked_prices(browser, env, monkeypatch, width, theme):
    for flag in PROD_FLAGS + ("SCOUT_UI_V3",):
        monkeypatch.setenv(flag, "1")
    ctx = context(browser, env, dict(width=width, height=850))
    ctx.add_init_script(f"localStorage.setItem('scout-theme', '{theme}')")
    rows, errors = [], []
    ctx.route("**/api/upgrade/board?sport=nba*", lambda route: _board(rows, route))
    ctx.route("**/api/upgrade/market-column?sport=nba*", lambda route: _price_route(rows, route))
    p = ctx.new_page()
    p.on("pageerror", lambda e: errors.append(str(e)))
    p.set_default_timeout(12000)
    try:
        p.goto(env.url + "/#/board?sport=nba")
        p.wait_for_selector(ROW)
        assert len(rows) == 3
        select_view(p, "signals")
        p.locator(".rx-sources").first.wait_for()
        cards = p.locator(".rx-signals>article")
        assert cards.count() == 2  # the third pointed at a previous revision
        assert "2 independent sources" in cards.first.inner_text()
        assert "Price only" in cards.first.inner_text()
        assert "Contract price only" in cards.nth(1).inner_text()
        assert "11.0 pts" in cards.first.inner_text()
        assert "16.0 pts" not in cards.first.inner_text()
        no_h_scroll(p)
        capture(p, f"compare-{width}-{theme}", p.locator(".rx-signals"))
        choice = p.locator("[data-rxf=signals]")
        choice.select_option("split")
        assert cards.count() == 1
        choice.select_option("contracts")
        assert cards.count() == 2
        choice.select_option("wide")
        assert cards.count() == 1
        choice.select_option("both")
        assert not cards.count()
        p.locator("[data-rx=resetSignal]").click()
        assert cards.count() == 2
        assert not errors, errors
    finally:
        ctx.close()
