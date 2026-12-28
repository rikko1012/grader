"""Price-only alternate deadlines must apply to both the board and cards."""
import re
import time

from tests.test_app_native_1223_browser import env, phone, webkit  # noqa: F401
from tests.test_board_first_1222 import board_of, line, stamp
from tests.test_ui_v3_board_browser import ROW


def test_short_lived_alternates_are_retired_on_their_earliest_deadline(phone):
    now = time.time()
    def extra(i, name, **kwargs):
        return line(i, now, player=name, book='prizepicks', ln=4.5, period='full_game',
                    player__id=name, market__line_type='goblin', offer__revision=name,
                    price_ladder_only=True, view_only=True, research_only=True, slip_ok=False,
                    scout__units=0, **kwargs)
    rows = [
        line(1, now, player="Control", offer__revision='ok'),
        extra(2, 'Fresh', inventory_until=now+140),
        extra(3, 'Stale', inventory_until=now-1),
        extra(4, 'Short', inventory_until=now+3, offer__expires_at=stamp(now+200)),
        extra(5, 'ShortPrice', inventory_until=now+200, offer__expires_at=stamp(now+3)),
        extra(6, 'Broken', inventory_until=str(now+80)),
        extra(7, 'NoDate'),
        extra(8, 'PriceOnly', offer__expires_at=stamp(now+160)),
        extra(9, 'NoClock', inventory_until=None),
        extra(10, 'Expired', offer__expires_at=stamp(now-1), inventory_until=now+200),
    ]
    def setup(page):
        page.route(re.compile(r"/api/upgrade/board[?]sport=nba(?:&|$)"),
                   lambda route:route.fulfill(status=200, content_type="application/json",
                                              body=board_of(rows, board_at=stamp(now))))
    p=phone(path="/#/board?sport=nba",w=390,setup=setup,wait='[data-rx="include-alts"]')
    p.locator('.rx-markets-nav [data-rx="include-alts"]').tap()
    visible = p.locator(ROW)
    def names():
        return set(re.findall(r"Player ([A-Za-z]+)", " ".join(visible.all_inner_texts())))
    assert names()=={"Control","Fresh","Short","ShortPrice","PriceOnly"},visible.all_inner_texts()
    visible.filter(has_text="Player Short").first.wait_for(state='detached', timeout=6500)
    assert names()=={"Control","Fresh","PriceOnly"}
    assert not p.errors
