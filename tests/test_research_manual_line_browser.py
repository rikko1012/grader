import pytest
from tests.test_member_line_replay_browser import (  # noqa: F401
    DESK, NARROW, PHONE, browser, env, open_replay, shot, switches,
)


@pytest.mark.parametrize('size,theme', [(NARROW, 'dark'), (PHONE, 'light'), (DESK, 'dark')])
def test_member_typed_line_is_not_an_offer(browser, env, monkeypatch, size, theme):
    c, p, official = open_replay(browser, env, monkeypatch, size=size, theme=theme)
    try:
        official.wait_for()
        card = p.locator('#hub-detail .lr-test')
        card.locator('summary').click(timeout=5000)
        entry = card.locator('input')
        before = p.evaluate("JSON.stringify(lrCase.h.offers)")
        grade = p.locator('#hub-decision').inner_text()
        requests = []
        p.on("request", lambda r: requests.append(r.url) if r.resource_type in ('xhr','fetch') else None)
        assert card.locator('.ml-answer').inner_text() == ''
        assert card.locator('[data-ml-book]').count() == 6
        card.locator('[data-ml-book=novig]').click()
        assert card.locator('[data-ml-book=novig]').get_attribute('aria-pressed') == 'true'
        entry.fill('40')
        shot(p, 'edit-%s-%s' % (size['width'],theme))
        assert entry.evaluate("""i=>{
          function lum(s){
            const v=s.match(/\\d+/g).slice(0,3).map(n=>+n/255).map(x=>x<.04045?x/12.92:((x+.055)/1.055)**2.4);
            return .2126*v[0]+.7152*v[1]+.0722*v[2];
          }
          const s=getComputedStyle(i), f=lum(s.webkitTextFillColor||s.color), b=lum(s.backgroundColor);
          return (Math.max(f,b)+.05)/(Math.min(f,b)+.05)>=4.5;
        }""")
        card.locator('[data-ml-run]').click()
        assert card.locator('.ml-count').evaluate("""n=> {
          const b=n.getBoundingClientRect(); return b.top>=98 && b.bottom<=innerHeight-80;
        }""")
        assert 'Your line · Novig' in card.locator('.ml-results').inner_text()
        assert '2 of 10 over · 2 tied' in card.locator('.ml-results').inner_text()
        assert '4 of 10 results change' in card.locator('.ml-count').inner_text()
        assert card.locator('.ml-answer li').count() == 4
        shot(p, 'manual-%s-%s' % (size['width'],theme))
        assert card.evaluate("""n=>[n,...n.querySelectorAll('button,li,.ml-results>div')].every(
            x=>x.scrollWidth<=x.clientWidth+1 && x.getBoundingClientRect().left>=-1 &&
            x.getBoundingClientRect().right<=innerWidth+1)""")
        assert card.locator(':is([data-record],[data-id],[data-action],[data-rx])').count() == 0
        card.locator('[data-ml-book=novig]').click()
        assert 'Novig' not in card.locator('.ml-results').inner_text()
        entry.fill('38,5')
        assert card.locator('.ml-answer').inner_text() == ''
        entry.press('Enter')
        assert 'Same line' in card.locator('.ml-count').inner_text()
        for invalid in ['+40', '1e2', 'NaN', '', '13x', '20.5.1', '1.00001', '0x20', '-4']:
            entry.fill(invalid)
            entry.press('Enter')
            assert entry.get_attribute('aria-invalid') == 'true'
            assert card.locator('.ml-answer').inner_text() == ''
        assert before == p.evaluate("JSON.stringify(lrCase.h.offers)")
        assert grade == p.locator('#hub-decision').inner_text()
        assert 'Over 40.0' in official.inner_text()
        assert not any('novig' in u or 'betmgm' in u or 'line=' in u for u in requests)
        assert not p.errors
    finally:
        c.close()


def test_single_source_manual_works_and_expires(browser, env, monkeypatch):
    c, p, official = open_replay(browser, env, monkeypatch, extra='h.offers=[r];')
    try:
        assert not official.count()
        card = p.locator('#hub-detail .lr-test')
        card.locator('summary').click(timeout=5000)
        card.locator('input').fill('40')
        card.locator('[data-ml-run]').click()
        assert card.locator('.ml-answer li').count() == 4
        p.evaluate("lrCase.h.now=()=>Date.now()+10*86400000; window.dispatchEvent(new Event('pageshow'))")
        card.wait_for(state='hidden',timeout=5000)
        assert not card.locator('.ml-answer li').count()
        assert not p.errors
    finally:
        c.close()
