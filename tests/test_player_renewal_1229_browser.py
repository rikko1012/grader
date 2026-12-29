"""Member opens a fresh read while the board still has the old research revision."""
from urllib.parse import parse_qs, urlsplit

import pytest

from tests.test_app_frame_1222_browser import APP, SAFARI, webkit  # noqa: F401
from tests.test_edge_1224_browser import CARD, phone, tap  # noqa: F401
from tests.test_member_discovery_1228_browser import open_board
from tests.test_upgrade_browser import env, no_h_scroll  # noqa: F401


@pytest.mark.parametrize("ua,width", [(APP, 320), (SAFARI, 390)], ids=["app", "safari"])
def test_member_picks_up_same_offer_after_its_research_changes(phone, monkeypatch, ua, width):
    page, records, _ = open_board(phone, monkeypatch, ua, width)
    page.locator(CARD).first.wait_for()
    boards, reads = [], []

    def track(route):
        args = parse_qs(urlsplit(route.request.url).query)
        if args.get("sport") == ["nba"]:
            boards.append(True)
        return route.fallback()

    def newer(route):
        args = parse_qs(urlsplit(route.request.url).query)
        target = next(r for r in records if r["offer"]["offer_id"] == args["id"][0])
        reads.append(target["offer"]["offer_id"])
        target["scout"]["read_rev"] = "renewed"
        return route.fallback()

    page.route("**/api/upgrade/board?*", track)
    page.route("**/api/upgrade/line?*", newer)
    tap(page, CARD + " .h-compare")
    page.wait_for_function("""() => {
        const c=document.querySelector('#hub-detail > .h-card-head')?.__v3Card;
        return c?.row?.scout.read_rev==='renewed' && c.doc?.record?.scout.read_rev==='renewed';
    }""")
    assert len(boards) == 1 and len(reads) == 2 and reads[0] == reads[1]
    assert page.locator('#hub-detail').get_attribute('data-v3tab') == 'lines'
    assert page.locator('#hub-detail .h-line-shop [data-hub="detail-line"][aria-pressed="true"]').count() == 1
    no_h_scroll(page)
    assert not page.errors
