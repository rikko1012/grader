"""Auto-build must recheck the active allocation on a tap, even before a repaint."""
import pytest

from tests.test_app_native_1223_browser import env, phone, webkit  # noqa: F401
from tests.test_grade_donor_clock_1228_browser import open_read, sample
from tests.test_grade_every_1223 import NOW
from tests.test_upgrade_browser import no_h_scroll


def board_read(phone, monkeypatch, sport, pricing):
    for key in ("SCOUT_GEN_BOARD_LETTERS", "SCOUT_GEN_ALL_SPORTS", "SCOUT_GRADE_EVERY", "SCOUT_EVERY_TRACK",
                "SCOUT_DRAFT_TERMS", "SCOUT_BUILD_MODES", "SCOUT_GA_CLIENT_GUARD"):
        monkeypatch.setenv(key, "1")
    monkeypatch.setenv("SCOUT_PRICE_GUARD", "0")
    monkeypatch.setenv("SCOUT_SELECTION_PRICE", pricing)
    monkeypatch.setenv("SCOUT_GRADE_VALUE", pricing)
    row = sample(2, "prizepicks", .743, 600)
    row.update(sport=sport, research_only=True, slip_ok=False, manual_track=sport == "nba")
    row["scout"].update(ga="ga-1", units_model=0, stake_basis="board", stake_until=NOW+28,
                        stake_reason="Board stake 1U. The sport model assigned 0U.")
    page, line, card, _ = open_read(phone, monkeypatch, row, NOW)
    return page, line, card


@pytest.mark.parametrize("sport,pricing", [("nba", "0"), ("cfb", "0"), ("cfb", "1"), ("nhl", "1")])
def test_expired_board_stake_cannot_anchor_from_open_card(phone, monkeypatch, sport, pricing):
    page, line, card = board_read(phone, monkeypatch, sport, pricing)
    anchor = card.locator('[data-hub="build-around"]')
    due = (NOW+28)*1000
    page.evaluate("t=>afterDeadline(t)", due-1)
    if pricing == "1":
        assert not anchor.count(), card.inner_text()
    else:
        assert anchor.is_visible(), card.inner_text()
    assert "Board stake 1U" in card.inner_text()
    assert card.locator('[data-hub="detail-add"]').is_enabled()
    if pricing == "0":
        # A tap can reach the old button before the browser processes its deadline timer.
        anchor.evaluate("""(button, t) => {
            const real = Date.now, at = real() + t - window.scoutNow();
            Date.now = () => at;
            try { button.click(); } finally { Date.now = real; }
        }""", due)
    assert card.is_visible()
    for at in (due, due+1):
        page.evaluate("t=>afterDeadline(t)", at)
        assert not anchor.count()
        assert "1U" not in card.inner_text() and "1U" not in line.inner_text()
        assert "74.3%" in card.inner_text()
        # Personal tracking explicitly permitted by the sport stays available.
        assert card.locator('[data-hub="detail-add"]').count() == (sport == "nba")
    assert not any(q.startswith(("generate?", "generate-view?")) for q in page.asked)
    no_h_scroll(page)
    assert not page.errors


@pytest.mark.parametrize("pricing", ["0", "1"])
def test_manual_draft_expires_board_size_without_removing_pick(phone, monkeypatch, pricing):
    page, _, card = board_read(phone, monkeypatch, "nba", pricing)
    add = card.locator('[data-hub="detail-add"]')
    add.tap()
    page.evaluate("t=>afterDeadline(t)", (NOW+1)*1000)  # outside the double-tap window
    add.filter(has_text="On slip").tap()
    leg = page.locator("#hub-studio-body .u-leg").first
    amount = leg.locator(".sb-stake")
    amount.wait_for()
    due = (NOW+28)*1000
    page.evaluate("t=>afterDeadline(t)", due-1)
    assert amount.inner_text() == "Board stake 1U"
    assert bool(leg.locator('[data-hub="build-around"]').count()) == (pricing == "0")
    for at in (due, due+1):
        page.evaluate("t=>afterDeadline(t)", at)
        assert not amount.count() and "1U" not in leg.inner_text()
        assert not leg.locator('[data-hub="build-around"]').count()
        assert "Example Player" in leg.inner_text()
    no_h_scroll(page)
    assert not page.errors
