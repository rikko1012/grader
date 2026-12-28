"""Member cards explain the selected offer price, never a different offer's price."""
import json
import os
from pathlib import Path
import pytest
import grade_every as ge
from tests.test_app_native_1223_browser import env, phone, webkit  # noqa: F401
from tests.test_grade_donor_clock_1228_browser import sample
from tests.test_grade_every_1223 import NOW
from tests.test_price_form_1228_browser import render
from tests.test_upgrade_browser import no_h_scroll


@pytest.mark.parametrize("width,app,p", [(320,"prizepicks",.570722),(390,"prizepicks",.62),(1280,"underdog",.615)])
def test_selected_side_and_live_terms(phone,monkeypatch,width,app,p):
    for k in ("SCOUT_GRADE_EVERY","SCOUT_GRADE_VALUE","SCOUT_SELECTION_PRICE"):
        monkeypatch.setenv(k,"1")
    ge.reset()
    r = sample(1,app,p,600)
    with monkeypatch.context() as m:
        m.setattr(ge.time,"time",lambda:NOW)
        doc = dict(record=r,forecast=dict(r["scout"]),books=[],history=dict(series=[],scope="full_game"))
        detail = json.loads(ge.card_body("nba",app,"o1",json.dumps(doc).encode()))
    assert detail.get("grade_reference")
    shown = detail["record"]
    page = render(phone, monkeypatch, shown, detail, int(NOW*1000),width)
    line = page.locator('#hub-rows tr[data-record]').filter(has_text="Example Player").first
    line.wait_for(timeout=7000)
    line.locator('.h-player:visible,.pc-name:visible,.h-c-player:visible').first.tap(timeout=5000)
    page.locator('#hub-decision').wait_for(timeout=5000)
    box=page.locator('#hub-detail .v3p-price-test').first
    box.wait_for(state="attached",timeout=5000)
    page.locator('#hub-detail [data-v3p-tab="evidence"]:visible').first.tap(timeout=5000)
    box.wait_for(timeout=5000)
    assert ("57.74%" if app=="prizepicks" else "53.45%") in box.inner_text()
    assert ("−0.7 pts" if p<.58 else "+") in box.inner_text()
    assert "independent" in box.inner_text()
    no_h_scroll(page)
    if os.getenv("PRICE_SHOTS"):
        dest=Path(os.environ["PRICE_SHOTS"])
        dest.mkdir(exist_ok=True,parents=True)
        box.scroll_into_view_if_needed()
        box.locator("..").screenshot(path=str(dest/f"card-{width}.png"))
    assert not page.errors
    ge.reset()
