"""The member market tab and worksheet both use the earliest cutoff."""
from datetime import timedelta
import pytest
from tests.test_edge_truth_1224_browser import edge_page, NOW, PHONE
from tests.test_hub_shell_browser import market_doc
from tests.test_pricing_1220 import NOW as AT, pricing_doc, sample, scan
from tests.test_upgrade_browser import browser, env, no_h_scroll  # noqa: F401
import workspace_books


@pytest.mark.parametrize("where", ["row","leg"])
def test_earliest_expiry_retired_when_stake_focused(browser, env, monkeypatch, where):
    doc = market_doc()
    pair = doc["sports"]["nba"]["arbitrage"][0]
    pair["leg_id"] = "nba|game|center|points|full_game|24.5"
    (pair if where=="row" else pair["legs"][0])["expires_at"] = (NOW()+timedelta(seconds=20)).isoformat()
    c,p = edge_page(browser,env,monkeypatch,PHONE,"/#/arb",sheet=doc)
    try:
        button = p.get_by_role("button", name="Generate best paired slips")
        button.wait_for()
        assert button.is_enabled()
        p.locator("#hub-mt-stake").fill("54.92")
        p.clock.run_for(22000)
        assert button.is_disabled() and not p.locator("#hub-market-results .h-pc-arbs").count()
        assert not p.errors
    finally:
        c.close()


@pytest.mark.parametrize("pane", ["ev","middles"])
def test_pricing_panel_rereads_every_source_at_exact_expiry(monkeypatch, pane):
    monkeypatch.setenv("SCOUT_RESEARCH_1220","1")
    doc = pricing_doc(monkeypatch, sample())
    markets = doc["sports"]["nba"]["pricing"]["markets"]
    for m in markets:
        for q in m["quotes"]:
            q["expires_at"]=workspace_books._iso(AT+11)
    shown=scan(doc,pane,now=AT)
    assert shown["rows"] and shown["next"]==(AT+11)*1000
    assert not scan(doc,pane,now=AT+11)["rows"]
    for m in markets:
        for q in m["quotes"]:
            q["expires_at"]="bad"
    assert not scan(doc,pane,now=AT)["rows"]
