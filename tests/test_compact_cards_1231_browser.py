"""Keep narrow cards and their price/grade columns readable on the same tap grid."""
import pytest

from tests.test_cards_1223_browser import CARD, CUT, browser, env, nba, v3  # noqa: F401


@pytest.mark.parametrize("width", [320, 330, 339])
def test_narrow_main_cards_share_the_full_matchup_row(browser, v3, width):  # noqa: F811
    c, p = nba(browser, v3, width)
    try:
        # A short line that could otherwise take up the right-hand half,
        # while the game and time wrap to four lines on the left.
        p.evaluate(CUT, ["Wellington vs Mel Victory", "Natus Vincere vs LEGION", "Lynn Vision vs WXM"])
        p.wait_for_function("document.fonts.status==='loaded'")
        rows = p.locator(CARD+":not(.is-sub) .h-player").evaluate_all("""players => players.map(el => {
          const b = s => el.querySelector(s).getBoundingClientRect(),
                name = b('.pc-name'), line = b('.pc-bet'), market = b('.pc-stat'), meta = b('.pc-l2 small'),
                box = el.getBoundingClientRect();
          return [name.right < line.left, Math.max(line.bottom,name.bottom) <= market.top + 1,
                  market.bottom <= meta.top + 1, meta.right <= box.right + 1, meta.width >= box.width - 1,
                  meta.height <= 54, Math.abs(line.right - box.right) < 1];
        })""")
        assert len(rows) >= 3 and all(all(row) for row in rows), rows
        assert not p.errors
    finally:
        c.close()
