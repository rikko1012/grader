"""back-1227: the page that whoever signed out of an Apple subscription finds at the next start (the two addresses: test_app_welcome_back_1227.py)."""
import pytest

import tour_v2
import whop_auth as w
from tests.test_app_tour_1223 import CHECK, bought, env, kit, phone, site  # noqa: F401


@pytest.fixture
def noted(phone, site, monkeypatch):  # noqa: F811
    monkeypatch.setattr(tour_v2, "restore_on", lambda: True)
    make, show = phone

    def go(size=(402, 778), **k):
        ctx = make(size, shell="apple", **k)
        ctx.add_cookies([{"name": w.APPLE_NOTE, "value": "1", "url": site.base}])
        return show(ctx)
    return go


@pytest.mark.parametrize("size", [(402, 778), (440, 860), (320, 568)])
def test_one_tap_opens_the_board(noted, size, tmp_path):
    p = noted(size)
    assert p.locator("#in-title").inner_text() == "Welcome back"
    assert p.locator("#in .hello p:visible").all_inner_texts() == ["Your Apple subscription opens your board. This does not charge you again."]
    assert p.locator("#in .go :is(a.cta,button):visible").all_inner_texts() == ["Open my board", "Sign in with Whop", "See the plans"]
    assert p.evaluate(CHECK) == []
    look = "e => getComputedStyle(e).backgroundColor"                             # one button stands out: the way to the board
    assert p.locator("#in .cta.aback").evaluate(look) == "rgb(239, 246, 255)" != p.locator("#whop").evaluate(look)
    p.screenshot(path=str(tmp_path / "back.png"))
    b = p.locator("#in .cta.aback")
    box = b.bounding_box()
    assert box["height"] >= 44 and box["y"] + box["height"] < size[1]
    assert not bought(p)                                                             # never by itself in an app that needs a tap
    b.click()
    p.wait_for_function("__sent.some(([n, m]) => n === 'buy' && m.action === 'restore')")
    assert [m["action"] for m in bought(p)] == ["restore"]


def test_the_plans_and_the_tour_stay_one_tap_away(noted):
    p = noted()
    p.locator("#in .alt.nomem").click()
    p.wait_for_function("document.documentElement.dataset.open !== 'in'")
    assert p.locator("#dock").is_visible() and not bought(p)


def test_without_the_note_or_with_the_switch_off_it_is_the_opening_screen(phone, noted, site, monkeypatch):  # noqa: F811
    make, show = phone
    assert show(make(shell="apple")).evaluate("document.documentElement.dataset.account") is None
    monkeypatch.setenv("SCOUT_APPLE_BACK", "0")
    assert noted().evaluate("document.documentElement.dataset.account") is None
