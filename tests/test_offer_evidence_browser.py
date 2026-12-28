"""Regression checks for the player card, using local offer fixtures only."""
from tests.test_card_switch_1223_browser import (  # noqa: F401
    VIEWS, card, engines, env, others, press, settled,
)


@VIEWS
def test_pending_prop_clears_quotes_and_preserves_card_space(card, view):
    page = card(view, "cs2", ahead=False)
    rid = others(page)[-1]
    rail = page.locator("#hub-detail > .v3p-more-lines")
    rail.locator("summary").click()
    rail.locator("details[open] button").first.wait_for()
    h = rail.evaluate("""n => {
        window.previousRail = n;
        window.__lag = 1800;
        return n.getBoundingClientRect().height;
    }""")
    assert h > 0
    press(page, rid)
    page.wait_for_selector("#hub-detail[data-v3wait]")
    assert rail.evaluate("n => n === window.previousRail")
    assert not rail.locator("button,details,[data-prop-owner]").count()
    assert not rail.inner_text().strip()
    assert abs(rail.evaluate("n => n.getBoundingClientRect().height") - h) <= 1
    settled(page, rid)
    assert rail.evaluate("n => n === window.previousRail")
    assert rail.locator("details[open]").get_attribute("data-prop-owner") == rid
    assert not page.errors


@VIEWS
def test_stake_source_never_upgrades_zero_or_unknown_model(card, view):
    page = card(view, "nba", settle=650)
    assert page.evaluate("""() => {
      const label = window.ScoutV3.stakeLabel;
      const board = {stake_basis:"board", units_model:0};
      return [label(board, 1), label(board,"0"), label({units_model:0}, "0.5"),
              label({units_model:1},1), label({},1), label(null,null)];
    }""") == ["Board", "Stake", "Guide", "Stake", "Stake", "Stake"]
    assert not page.errors
