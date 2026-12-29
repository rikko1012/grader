"""A first-half form display cannot become a full-game pick in WebKit."""
import pytest
import grade_every

from tests.test_app_native_1223_browser import env, phone, webkit  # noqa: F401
from tests.test_price_form_1228_browser import render, snap
from tests.test_nfl_first_half_kicker_form_1228 import AT, fixture, render as data
from tests.test_ui_v3_board_browser import ROW


@pytest.mark.parametrize("width", [320, 390, 1280])
def test_first_half_on_open_card(phone, monkeypatch, width):
    monkeypatch.setenv("SCOUT_GRADE_EVERY","1")
    line,event,proof,_ = fixture()
    rec = grade_every.view(data(monkeypatch,line,event,proof),now=AT)
    assert rec["price_ladder_only"] and rec["market"]["line_type"] == "goblin"
    assert rec["market"]["period"] == "first_half" and not rec["slip_ok"]
    detail = dict(record=rec, books=[], history=dict(series=[],scope="first_half"))
    page = render(phone,monkeypatch,rec,detail,AT*1000,width)
    # The only quote on this slate is a Goblin. It must not be silently
    # promoted into the default standard-line list to show a form point.
    show = page.locator('#hub-empty [data-hub="include-alts"]')
    show.wait_for(state="visible")
    toggle = page.locator('.rx-markets-nav [data-rx="include-alts"]')
    assert toggle.get_attribute("aria-pressed") == "false"
    assert not page.locator(ROW).count()
    show.tap()
    page.wait_for_selector('.rx-markets-nav [data-rx="include-alts"][aria-pressed="true"]')
    assert page.locator(ROW).count() == 1
    row = page.locator(ROW).first
    form = row.locator(".pc-n,.h-history-projection").filter(has_text="Form")
    form.wait_for(state="visible")
    assert "0.8" in form.inner_text()
    toggle.tap()
    show.wait_for(state="visible")
    assert toggle.get_attribute("aria-pressed") == "false"
    assert not page.locator(ROW).count()
    toggle.tap()
    form.wait_for(state="visible")
    assert toggle.get_attribute("aria-pressed") == "true"
    for sel in (".h-player", ".pc-name", ".h-c-player"):
        if row.locator(sel).first.is_visible():
            row.locator(sel).first.tap()
            break
    else:
        row.tap()
    mean = page.locator("#hub-decision [data-form-mean]")
    mean.wait_for(state="visible")
    assert "0.80 from 5 first halves" in mean.inner_text()
    assert not page.locator("#hub-decision button.h-dec-add").count()
    snap(page,f"kicker-form-open-{width}")
    assert page.evaluate("document.documentElement.scrollWidth <= innerWidth")
    page.evaluate("t => window.afterDeadline(t)",rec["history_until"] * 1000 + 10)
    mean.wait_for(state="hidden")
    form.wait_for(state="hidden")
    assert not page.errors
