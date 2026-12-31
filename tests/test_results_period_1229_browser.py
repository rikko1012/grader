"""A supported offer can have valid past results for a different period."""
import pytest

from tests.test_expansion_main_board import expansion  # noqa: F401
from tests.test_player_splits_browser import open_fixture, switches  # noqa: F401
from tests.test_upgrade_browser import browser, env  # noqa: F401


@pytest.mark.parametrize("sport", ["soccer", "tennis"])
def test_results_respect_history_period(browser, env, expansion, monkeypatch, sport):
    if sport == "soccer":                        # a match that can reach extra time: its 90 minutes do not settle the line
        for q in expansion["soccer"]["research"].values():
            q["identity"]["competition"] = "eng.fa"
    c, p = open_fixture(browser, env, monkeypatch, sport=sport, mode="details")
    try:
        chart = p.locator("#hub-detail .v3p-c2").first
        p.wait_for_function("() => document.querySelector('#hub-detail .v3s-count')?.textContent.includes('of 24')")
        bars = chart.locator("[data-v3p-bar]")
        assert "Regulation time" in chart.text_content() or sport == "tennis"
        assert bars.count() >= 5 and "Average" in chart.text_content()
        assert "Median" in chart.text_content()
        if sport == "soccer":
            assert "Regulation time" in chart.text_content()
            assert "against the line" not in chart.get_attribute("aria-label")
            assert not chart.locator(".v3p-c2__line,.v3p-c2__proj,.v3p-parlay-strip,.v3p-parlay-sig,.li-study,[data-split-line]").count()
            assert not chart.locator(".v3p-c2__bar:is(.is-over,.is-under,.is-push,.is-miss,.is-hit)").count()
            assert "At line" not in chart.locator(".v3s-log thead").text_content()
            assert not chart.locator(".v3s-readout b").count()
            assert p.locator("#hub-detail .mp-form .mp-compare").count() == 2
            bars.last.click()
            assert chart.locator("[data-v3p-bar][aria-pressed=true]").count() == 1
            assert "Regulation time" in chart.locator(".v3p-c2__detail").inner_text()
            assert not chart.locator(".v3p-c2__detail .v3p-c2__st").count()
            chart.locator("[data-split-action=open]").click()
            assert "%" not in p.locator("dialog[open] [data-split-count]").inner_text()
        else:
            assert chart.locator(".v3p-c2__line").count() == 1
            assert chart.locator("[data-split-line]").count() == 1
            assert "At line" in chart.locator(".v3s-log thead").text_content()
            assert chart.locator(".v3s-readout b").count()
        assert not p.errors
    finally:
        c.close()


def test_a_soccer_match_without_extra_time_draws_its_line(browser, env, expansion, monkeypatch):
    """The server's flag (settles_line) puts the line and the counts back; the period keeps its name."""
    from tests import test_player_splits_browser as splits
    marker = "out.comparable=false;\n"
    fixture = splits.FIXTURE.replace("\r\n", "\n")
    assert fixture.count(marker) == 1
    monkeypatch.setattr(splits, "FIXTURE", fixture.replace(marker, "out.comparable=false;out.settles_line=true;\n"))
    c, p = open_fixture(browser, env, monkeypatch, sport="soccer", mode="details")
    try:
        chart = p.locator("#hub-detail .v3p-c2").first
        p.wait_for_function("() => document.querySelector('#hub-detail .v3s-count')?.textContent.includes('of 24')")
        assert "Regulation time" in chart.text_content() and "different period" not in p.locator("#hub-detail").text_content()
        assert chart.locator(".v3p-c2__line").count() == 1 and chart.locator("[data-split-line]").count() == 1
        assert not p.errors
    finally:
        c.close()


def test_partial_period_in_research_suppresses_full_game_signal(browser, env, monkeypatch):
    from tests import test_player_splits_browser as splits
    monkeypatch.setenv("SCOUT_LAUNCH_OFF", "why")
    marker = "return new Response(JSON.stringify(out),"
    assert splits.FIXTURE.count(marker) == 1
    monkeypatch.setattr(splits, "FIXTURE", splits.FIXTURE.replace(
        marker, "out.comparable=false; out.history_scope='first_half';" + marker))
    c, p = open_fixture(browser, env, monkeypatch, sport="nba")
    try:
        p.wait_for_selector("#hub-detail .v3s-scope")
        chart = p.locator("#hub-detail .v3p-c2").first
        assert "%" in p.locator("#hub-decision .h-dec-chance > b").inner_text()
        assert chart.locator("[data-v3p-bar]").count() > 0
        assert not chart.locator(".v3p-parlay-sig").count()
        assert not chart.locator(".v3p-parlay-strip,.v3p-c2__line,.v3p-c2__proj").count()
        assert not p.errors
    finally:
        c.close()
