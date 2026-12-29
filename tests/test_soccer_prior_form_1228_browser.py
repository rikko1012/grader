"""Actual board, mobile WebKit. Hold survives the independent form clock."""
import pytest
import grade_every
from tests.test_app_native_1223_browser import env, phone, webkit  # noqa: F401
from tests.test_price_form_1228_browser import render, snap
from tests.test_expansion_ladder_1226 import data as soccer  # noqa: F401
from tests.test_soccer_prior_form_1228 import fixture, _bind
from tests.test_ui_v3_board_browser import ROW


@pytest.mark.parametrize("stat,label", [("saves", "Goalie Saves"), ("passes_attempted", "Passes Attempted"), ("shots", "Shots")])
@pytest.mark.parametrize("width", [320,390,1280])
def test_soccer_recent_form_without_reviving_the_held_prior(soccer,phone,monkeypatch,width,stat,label):
    r,o,q,f,now = fixture(soccer,monkeypatch,stat,label)
    _bind(r,o,q,f,now)
    rec = grade_every.view(r,now=now)
    detail = dict(record=rec, books=[], history=dict(series=[], scope="regulation"))
    p=render(phone,monkeypatch,rec,detail,int(now*1000),width)
    row=p.locator(ROW).first
    form=row.locator(".pc-n,.h-history-projection").filter(has_text="Form")
    form.wait_for(state="visible")
    digits = 2 if width == 1280 else 1
    assert format(rec["point_estimate"]["projection"], f".{digits}f") in form.inner_text()
    assert "No grade" in form.get_attribute("title")
    assert "3.25" not in row.inner_text() and "Stake 0.5" not in row.inner_text()
    assert p.evaluate("document.documentElement.scrollWidth <= innerWidth")
    snap(p, f"soccer-holder-{stat}-{width}")
    for sel in (".h-player",".pc-name",".h-c-player"):
        if row.locator(sel).first.is_visible():
            row.locator(sel).first.tap()
            break
    else:
        row.tap()
    card=p.locator("#hub-decision")
    card.wait_for(state="visible")
    snap(p, f"soccer-holder-{stat}-open-{width}")
    mean=card.locator("[data-form-mean]")
    mean.wait_for(state="visible")
    assert "2.18 from 8 matches" in mean.inner_text()
    assert "3.25" not in card.inner_text()
    p.evaluate("t => window.afterDeadline(t)", rec["history_until"] * 1000 + 10)
    form.wait_for(state="hidden")
    mean.wait_for(state="hidden")
    assert not p.errors
