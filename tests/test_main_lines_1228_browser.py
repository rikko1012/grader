"""App + web board show ordinary lines. The exact alternates stay available."""
import re
import time
from urllib.parse import parse_qs, urlsplit

import pytest

from tests.test_app_native_1223_browser import env, phone, webkit  # noqa: F401
from tests.test_board_first_1222 import board_of, line, stamp
from tests.test_ui_v3_board_browser import ROW


def board(page, only_alts=False):
    now = time.time()

    def prop(i, player, kind, n, **fields):
        r = line(i, now, book="prizepicks", player=player, ln=n, period="full_game",
                 market__line_type=kind, player__name=player, player__id=player, **fields)
        if fields.get("price_ladder_only"):
            r.update(inventory_until=now+150, research_only=True, view_only=True, slip_ok=False)
        if kind != "standard":
            r["scout"].update(units=0, p_side=.86)
        return r

    props = [prop(2, "Jones", "goblin", 12.5),       # no std marker, both sides
             prop(3, "Jones", "demon", 32.5),
             prop(4, "Smith", "demon", 8.5, price_ladder_only=True),
             prop(6, "Davis", "standard", 5.5, price_ladder_only=True),
             prop(8, "Closed", "goblin", 18.5, start=-60)]
    if not only_alts:
        props += [prop(1, "Jones", "standard", 24.5, p=.535),
                  line(7, now, player__name="Clark", market__line_type="over only",
                       offer__under={"offered": False}, period="first_half")]
    body = board_of(props, board_at=stamp(now))

    def serve(route):
        if parse_qs(urlsplit(route.request.url).query).get("sport") == ["nba"]:
            route.fulfill(status=200, content_type="application/json", body=body)
        else:
            route.fallback()
    page.route(re.compile(r"/api/upgrade/board[?]"), serve)


@pytest.mark.parametrize("width", [320, 390, 1280])
def test_primary_rows_then_alternate_opt_in(phone, width):
    p = phone(path="/#/board?sport=nba", w=width, setup=board, wait='[data-rx="include-alts"]')
    rows = p.locator(ROW)
    assert rows.count() == 2, rows.all_inner_texts()
    assert rows.filter(has_text="Clark").count() == 1
    first = rows.filter(has_text="Jones")
    assert "24.5" in first.inner_text() and "Goblin" not in first.inner_text()
    alt = p.locator('.rx-markets-nav [data-rx="include-alts"]')
    assert alt.get_attribute("aria-pressed") == "false"
    alt.tap()
    p.wait_for_selector('[data-rx="include-alts"][aria-pressed=true]')
    assert rows.count() == 4, rows.all_inner_texts()
    assert "24.5" in first.inner_text()
    assert rows.filter(has_text="Smith").count() == 1
    assert rows.filter(has_text="Davis").count() == 1
    assert rows.filter(has_text="Closed").count() == 0
    alt.tap()
    p.wait_for_selector('[data-rx="include-alts"][aria-pressed=false]')
    assert rows.count() == 2
    assert p.evaluate("document.documentElement.scrollWidth<=innerWidth")
    assert not p.errors


def test_only_variants_never_disappear_or_replace_standards(phone):
    p = phone(path="/#/board?sport=nba", w=320, setup=lambda p: board(p, True),
              wait='#hub-empty [data-hub="include-alts"]')
    assert not p.locator(ROW).count()
    p.locator('#hub-empty [data-hub="include-alts"]').tap()
    p.wait_for_selector(ROW)
    assert p.locator(ROW).count() == 3
    assert not p.errors


@pytest.mark.parametrize("method", ["book-chip", "slip", "app"])
def test_include_alternates_does_not_escape_its_board(phone, method):
    p = phone(path="/#/board?sport=nba", w=390, setup=board, wait='[data-rx="include-alts"]')
    def pick_book(book):
        p.locator(f'#hub-platform [data-hub="book"][data-id="{book}"]').evaluate("el=>el.click()")
    pick_book("prizepicks")
    chip = p.locator('[data-hub="filter-remove"][data-id="book"]').first
    chip.wait_for(state="attached", timeout=2500)
    alt = p.locator('.rx-markets-nav [data-rx="include-alts"]')
    alt.tap()
    assert alt.get_attribute("aria-pressed") == "true"
    assert p.locator(ROW).filter(has_text="Smith").count() == 1
    if method == "book-chip":
        chip.evaluate("el=>el.click()")
    elif method == "slip":
        p.locator("#hub-platform").evaluate("""el=>{
            const b = document.createElement("button");
            b.dataset.hub = "slip-more";
            b.dataset.id = "all|nba";
            el.append(b); b.click(); b.remove();
        }""")
    else:
        pick_book("all")
    chip.wait_for(state="detached", timeout=2500)
    assert alt.get_attribute("aria-pressed") == "false"
    assert p.locator(ROW).filter(has_text="Clark").count() == 1
    assert p.locator(ROW).filter(has_text="Smith").count() == 0
    pick_book("prizepicks")
    assert alt.get_attribute("aria-pressed") == "false"
    assert not p.errors
