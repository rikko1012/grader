"""Search and open a market outside the first board on an iPhone viewport."""
from pathlib import Path
import os

import pytest
from tests.test_app_native_1223_browser import env, phone, webkit  # noqa: F401
from tests.test_expansion_ladder_1226 import data  # noqa: F401

def save(p,width,stage):
    out=os.environ.get("SCORE_RENDER_DIR")
    if out:
        p.screenshot(path=str(Path(out) / f"markets-{stage}-{width}.png"))


@pytest.mark.parametrize("width",[390,320,1280])
def test_find_a_soccer_player_outside_the_board(phone,data,monkeypatch,width):
    _,_,build=data
    build()
    monkeypatch.setenv("SCOUT_RESEARCH_1220","1")
    monkeypatch.setenv("SCOUT_SOCCER_ENABLED","1")
    p=phone(w=width,h=844,theme="light" if width==320 else "dark",
            path="/#/board?sport=soccer",wait=None)
    try:
        p.locator('.rx-markets-nav [data-rx=more-lines]').first.click(timeout=17000)
        dlg=p.locator('dialog[open][data-kind=more-lines]')
        people=dlg.locator('[data-rx=more-open]')
        people.nth(2).wait_for(timeout=6500)
        assert people.count()==3
        save(p,width,"sheet")
        assert dlg.evaluate('el=>el.scrollWidth<=el.clientWidth+1')
        choice=dlg.locator('[data-rxf=more-stat]')
        choice.select_option("shots_on_target")
        people.nth(2).wait_for(state="detached",timeout=6000)
        people.nth(1).wait_for(timeout=6000)
        assert "Éva" not in dlg.inner_text()
        choice.select_option("")
        people.nth(2).wait_for(timeout=6000)
        dlg.locator('input[type=search]').fill('eva')
        people.nth(1).wait_for(state="detached",timeout=6000)
        people.first.wait_for(timeout=6000)
        assert people.count()==1 and "Éva" in people.first.inner_text()
        people.first.click()
        card=p.locator("#hub-detail")
        card.locator(".v3p-ladder:visible").wait_for(timeout=8000)
        assert "Éva" in card.inner_text()
        assert "Goblin" not in card.inner_text()
        ladder=card.locator(".v3p-ladder:visible")
        assert "Demon" in ladder.inner_text() and "3.5" in ladder.inner_text()
        assert "Over 3.5" in card.inner_text() and "Under 3.5" in card.inner_text()
        save(p,width,"player")
        p.locator('#hub-card [data-hub="card-close"]:visible').first.click(timeout=4500)
        people.first.wait_for(timeout=5500)
        assert people.count()==1 and "Éva" in people.first.inner_text()
        assert not p.errors
    except Exception:
        print("Requests",p.asked[-16:],"errors",p.errors[:3],p.locator("body").inner_text()[:670])
        save(p,width,"error")
        raise
