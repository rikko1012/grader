import json, pytest, time, re
import playwright  # noqa
from tests.test_ui_qol_1216_browser import *  # noqa
from tests.test_ui_qol_1216_browser import member_flags, browser, env, expansion  # noqa
VID = "11111111-0000-4000-8000-000000000001"
TAP = """(() => { const f = window.fetch; window.__t = []; window.fetch = async function (u, o) { const r = await f.apply(this, arguments);
  if (/upgrade\\/(board|line\\?)/.test(String(u && u.url || u))) r.clone().json().then(d => { const x = d.record || (d.records || []).find(q => q.offer.offer_id === '%s' && q.offer.platform === 'underdog');
    if (x) window.__t.push([Math.round(performance.now()), String(u && u.url || u).slice(-60), x.offer.revision, x.scout.read_rev, x.offer.line, x.event.id, x.player.key, x.market.stat, x.market.period, x.event.start_utc, x.sport]); }).catch(() => {}); return r; }; })()""" % VID
@pytest.mark.parametrize("n", range(14))
def test_open(browser, env, expansion, monkeypatch, n):
    setup(env, monkeypatch, "dark")
    real = browser.new_context
    def nc(*a, **k):
        c = real(*a, **k); c.add_init_script(TAP); return c
    monkeypatch.setattr(browser, "new_context", nc, raising=False)
    c, p = member(browser, env, PHONE if n % 2 else DESK)
    p.set_default_timeout(8000)
    try:
        search(p, ""); pick_sport(p, "cs2"); search(p, WANT["cs2"][0]); p.wait_for_timeout(400); p.locator(f"{ROW} .h-player").first.click()
        p.wait_for_selector("#hub-detail.v3p-l3 .v3p-c2:not(.is-loading)", timeout=6000); bad = False
    except Exception:
        bad = True
    print("@@", n, "BAD" if bad else "OK", time.strftime("%H:%M:%S"))
    for r in p.evaluate("window.__t"): print("@@", r)
    c.close()
    assert 0
