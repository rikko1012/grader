"""Two overlapping V3 reads with a whole-second HTTP Date and the real market document precision."""
from datetime import datetime, timezone
import time
from email.utils import formatdate
from urllib.parse import urlsplit

from tests.test_cards_1223_browser import answers, card, market, v3  # noqa: F401
from tests.test_member_fetch_1226_browser import until
from tests.test_upgrade_browser import browser, context, env  # noqa: F401
from workspace_books import _iso


def test_an_older_index_date_cannot_replace_the_comparison_clock_while_decoding(browser, v3, monkeypatch):
    monkeypatch.setenv('SCOUT_MARKET_EDGE', '1')
    monkeypatch.setenv('SCOUT_RESEARCH_1220', '1')
    monkeypatch.setenv('UI_NEXT', '1')
    ctx = context(browser, v3, {'width': 390, 'height': 844})
    ctx.route('**/*', lambda r: r.continue_() if r.request.url.startswith(v3.url + '/') else r.abort())
    ctx.route('**/api/upgrade/**', answers([]))
    page = ctx.new_page()
    pending = []
    made = []
    # Keep the real browser's fetch, response headers, API reader, and renderer.
    # Hold just the completion of the larger response's JSON decode.
    page.add_init_script("""{
      const json=Response.prototype.json;
      Response.prototype.json=async function(...args){
        const doc=await json.apply(this,args);
        if(this.url.includes('/api/upgrade/market-edge?'))
          await new Promise(done=>window.finishComparison=done);
        if(this.url.includes('/api/upgrade/research-index?'))window.indexRead=true;
        return doc;
      };
    }""")

    def serve(route):
        path = urlsplit(route.request.url).path
        if path.endswith('/research-index'):
            pending.append(route)
        elif path.endswith('/market-edge'):
            now = time.time()
            made.append(int(now))
            doc = dict(market(), as_of=_iso(now))
            route.fulfill(json=doc, headers={'Date': formatdate(now, usegmt=True),
                                            'X-Served-At': datetime.fromtimestamp(now, timezone.utc).isoformat(timespec='milliseconds')})
        else:
            route.fallback()

    page.route('**/api/upgrade/**', serve)
    try:
        page.goto(v3.url + '/sports#/board?sport=nba', wait_until='domcontentloaded')
        until(page, lambda: pending and page.evaluate('!!window.finishComparison'))
        page.wait_for_timeout(180)
        calibrated = page.evaluate('window.scoutNow()')
        assert calibrated >= made[0] * 1000
        pending.pop().fulfill(json={'sport': 'nba', 'at': time.time(), 'players': [], 'defense': []},
                              headers={'Date': formatdate(made[0] - 1, usegmt=True)})
        page.wait_for_function('window.indexRead === true', timeout=2500)
        assert page.evaluate('window.scoutNow()') >= calibrated
        page.evaluate('window.finishComparison()')
        player = card(page, 'Marlon Reyes')
        player.get_by_text('56.1%', exact=True).first.wait_for(timeout=3000)
        assert 'Better line' in player.inner_text()
        assert len(made) == 1
    finally:
        ctx.close()
