"""card-step-1224: from the open player card to the next one with a sideways flick or Left / Right (web/v3/qol-1223.js, parts 6 and 7), and the
number that rolls when it changes. Chromium and WebKit with the iPhone app's user agent and a computer; the real page over the local fixture."""
import pytest

from tests.test_app_size_1224_browser import opened
from tests.test_expansion_main_board import expansion  # noqa: F401
from tests.test_launch_feel_browser import app, engines  # noqa: F401
from tests.test_ui_qol_1216_browser import member_flags  # noqa: F401  (what a member gets today)
from tests.test_upgrade_browser import env  # noqa: F401

BOTH = pytest.mark.parametrize("which", ["chromium", "webkit"])
MAIN = "[...document.querySelectorAll('#hub-rows > tr[data-record]:not(.is-sub)')]"
NOW = """() => { const q = s => document.querySelector('#hub-detail ' + s), id = document.querySelector('#hub-detail').dataset.id, c = document.querySelector('#hub-card');
  return {open: !c.hidden, id, name: (q('.h-card-head h3') || {}).textContent, q: document.querySelector('#hub-q').value, list: Math.round(document.querySelector('#hub-center').scrollTop), steps: history.length,
    top: document.querySelector('#hub-detail').scrollTop, focus: c.contains(document.activeElement), rows: """ + MAIN + """.map(n => n.dataset.record).join(' ')}; }"""
# one finger, as both engines tell the page of it: from (x, y) to (x2, y2), how = up / cancel / hold / two
TOUCH = """async ([x, y, x2, y2, how]) => { const n = document.elementFromPoint(x, y), wait = ms => new Promise(r => setTimeout(r, ms));
  const say = (kind, x, y, down) => { const t = {clientX: x, clientY: y, identifier: 1, target: n}, e = new Event(kind, {bubbles: true, cancelable: true});
    Object.defineProperty(e, 'touches', {value: Array(down).fill(t)}); Object.defineProperty(e, 'changedTouches', {value: [t]}); n.dispatchEvent(e); };
  say('touchstart', x, y, 1); if (how === 'two') say('touchstart', x, y, 2); await wait(how === 'hold' ? 760 : 30); say('touchmove', (x + x2) / 2, (y + y2) / 2, 1); say('touchmove', x2, y2, 1);
  say(how === 'cancel' ? 'touchcancel' : 'touchend', x2, y2, 0); }"""
SPOT = "s => { const r = document.querySelector('#hub-detail ' + s).getBoundingClientRect(); return [r.left, r.top + r.height / 2, r.width]; }"
ROLLS = """(() => { window.R = []; const real = Element.prototype.animate; Element.prototype.animate = function (f, o) { const s = JSON.stringify(f);
  if (this.closest && this.closest('#hub-detail') && /translateY/.test(s)) window.R.push(this.className || this.parentNode.className); return real.call(this, f, o); }; })()"""


def show(p, i):
    ids = p.evaluate(MAIN + ".map(n => n.dataset.record)")
    assert len(ids) >= 4, ids
    p.evaluate("i => " + MAIN + "[i].querySelector('.h-player').click()", i)
    settled(p, ids[i])
    return ids


def settled(p, key):
    p.wait_for_function("k => document.querySelector('#hub-detail').dataset.id === k && !!document.querySelector('#hub-detail > .v3p-tabs3') && !document.querySelector('#hub-detail .is-loading')", arg=key, timeout=20000)
    p.wait_for_timeout(350)


def flick(p, dx, dy=0, how="up", x=None, on="#hub-decision .v3p-sel3"):
    y = p.evaluate(SPOT, on)[1]
    wide = p.evaluate("document.documentElement.clientWidth")
    x = wide / 2 - dx / 2 if x is None else x
    p.evaluate(TOUCH, [x, y, x + dx, y + dy, how])


@BOTH
def test_a_flick_goes_to_the_next_player_and_back_leads_to_the_board(app, which):  # noqa: F811
    p = app("/#all-sports", engine=which)
    p.wait_for_timeout(900)
    before = p.evaluate(NOW)
    ids = show(p, 1)
    was = p.evaluate(NOW)
    flick(p, -160)
    settled(p, ids[2])
    s = p.evaluate(NOW)
    assert s["open"] and s["focus"] and s["top"] == 0 and s["steps"] == was["steps"] and s["list"] == before["list"] and s["rows"] == before["rows"], (was, s)
    flick(p, 160)
    settled(p, ids[1])
    stay = ids[1]
    wide = p.evaluate("document.documentElement.clientWidth")
    for name, move in {"left edge": dict(dx=200, x=12), "right edge": dict(dx=-200, x=wide - 12), "cancelled": dict(dx=-160, how="cancel"), "held": dict(dx=-160, how="hold"), "two fingers": dict(dx=-160, how="two"),
                       "short": dict(dx=-40), "down the card": dict(dx=-90, dy=80)}.items():
        flick(p, **move)
        p.wait_for_timeout(250)
        assert p.evaluate(NOW)["id"] == stay, name
    p.evaluate("document.querySelector('#hub-detail').scrollTop = 0")
    p.evaluate("() => { const n = document.querySelector('#hub-detail .h-card-head h3'), r = document.createRange(); n.style.cssText += ';user-select:text;-webkit-user-select:text'; r.selectNodeContents(n); getSelection().removeAllRanges(); getSelection().addRange(r); }")
    flick(p, -160)
    p.wait_for_timeout(250)
    assert p.evaluate(NOW)["id"] == stay                       # he is selecting text
    p.evaluate("getSelection().removeAllRanges()")
    p.go_back(wait_until="commit")
    p.wait_for_function("document.querySelector('#hub-card').hidden")
    p.wait_for_timeout(300)
    s = p.evaluate(NOW)
    assert s["list"] == before["list"] and s["rows"] == before["rows"] and p.evaluate("!history.state") and not p.errors


@BOTH
def test_what_moves_sideways_itself_keeps_the_finger(app, which):  # noqa: F811
    p = app("/#all-sports", engine=which)
    p.wait_for_timeout(900)
    count = p.evaluate(MAIN + ".length")
    for i in range(count):                                     # the first player whose results are drawn
        ids = show(p, i)
        if p.evaluate("!!document.querySelector('#hub-detail .v3p-c2__plot')"):
            break
        p.go_back(wait_until="commit")
        p.wait_for_function("document.querySelector('#hub-card').hidden")
        p.wait_for_timeout(400)
    for on in (".v3p-tabs3", ".v3p-c2__plot"):
        p.evaluate("s => document.querySelector('#hub-detail ' + s).scrollIntoView({block: 'center'})", on)
        flick(p, -160, on=on)
        p.wait_for_timeout(250)
        assert p.evaluate(NOW)["id"] == ids[i], on
    assert not p.errors


@BOTH
def test_the_search_and_the_filters_stay_and_the_ends_hold(app, which):  # noqa: F811
    p = app("/#all-sports", engine=which)
    p.wait_for_timeout(900)
    p.evaluate("() => { const q = document.querySelector('#hub-q'); q.value = 'a'; q.dispatchEvent(new Event('input', {bubbles: true})); }")
    p.wait_for_timeout(900)
    ids = p.evaluate(MAIN + ".map(n => n.dataset.record)")
    assert len(ids) >= 2, ids
    p.evaluate(MAIN + "[0].querySelector('.h-player').click()")
    settled(p, ids[0])
    flick(p, 160)
    p.wait_for_timeout(300)
    assert p.evaluate(NOW)["id"] == ids[0]                     # nobody before the first
    for key in ids[1:]:
        flick(p, -160)
        settled(p, key)
    flick(p, -160)
    p.wait_for_timeout(300)
    s = p.evaluate(NOW)
    assert s["id"] == ids[-1] and s["q"] == "a" and s["rows"].split() == ids and not p.errors


SLOW = """(() => { const real = window.fetch; window.__slow = {}; window.fetch = function (u, o) { const s = String(u && u.url || u), id = /[?&]id=([^&]+)/.exec(s), ms = id && window.__slow[decodeURIComponent(id[1])];
  return ms ? new Promise(r => setTimeout(r, ms)).then(() => real.call(window, u, o)) : real.call(window, u, o); }; })()"""


@BOTH
def test_a_fast_series_ends_on_the_right_player_with_his_own_research(app, which):  # noqa: F811
    p = app("/#all-sports", engine=which, setup=lambda p: p.add_init_script(SLOW))
    p.wait_for_timeout(900)
    ids = show(p, 0)
    p.evaluate("ids => ids.slice(1, 3).forEach((k, i) => { window.__slow[k.split('|').slice(2).join('|')] = 1500 - i * 500; })", ids)
    for _ in range(3):
        flick(p, -160)
    settled(p, ids[3])
    want = p.evaluate("k => { const r = window.ScoutV3.boardRecs()[k]; return [r.player.name, String(r.offer.line)]; }", ids[3])
    for wait in (0, 1800):                                     # and nothing older is painted over it
        p.wait_for_timeout(wait)
        s = p.evaluate(NOW)
        line = p.evaluate("document.querySelector('#hub-decision .v3p-sel3 h4').textContent")
        doc = p.evaluate("document.querySelector('#hub-detail .h-card-head').__v3Card.doc.record.offer.offer_id")
        assert s["id"] == ids[3] and s["name"].startswith(want[0]) and line.endswith(want[1]) and ids[3].endswith(doc), (s, line, want)
    assert not p.errors


@BOTH
def test_keys_step_on_a_computer_and_leave_fields_and_sheets_alone(app, which):  # noqa: F811
    p = app("/#all-sports", engine=which, w=1366, h=850, ua="Mozilla/5.0 (Windows NT 10.0; Win64; x64)")
    p.wait_for_timeout(900)
    ids = show(p, 0)
    p.keyboard.press("ArrowRight")
    settled(p, ids[1])
    assert p.evaluate(NOW)["focus"]
    p.keyboard.press("ArrowLeft")
    settled(p, ids[0])
    p.evaluate("() => { const o = document.createElement('div'); o.className = 'sc-tour'; document.body.append(o); }")
    p.keyboard.press("ArrowRight")
    p.wait_for_timeout(250)
    assert p.evaluate(NOW)["id"] == ids[0]                     # the tour is up
    p.evaluate("() => { document.querySelector('.sc-tour').remove(); const d = document.createElement('dialog'); d.id = 'qa'; document.body.append(d); d.showModal(); }")
    p.keyboard.press("ArrowRight")
    p.wait_for_timeout(250)
    assert p.evaluate(NOW)["id"] == ids[0]                     # a sheet is open
    p.evaluate("document.querySelector('#qa').close()")
    p.wait_for_timeout(400)
    p.evaluate("() => { const i = document.createElement('input'); i.id = 'qa-in'; document.querySelector('#hub-detail').append(i); i.focus(); }")
    p.keyboard.press("ArrowRight")
    p.wait_for_timeout(250)
    assert p.evaluate(NOW)["id"] == ids[0]                     # he is in a field
    p.evaluate("document.querySelector('#qa-in').remove()")
    p.keyboard.press("ArrowRight")
    settled(p, ids[1])
    p.go_back(wait_until="commit")
    p.wait_for_function("document.querySelector('#hub-card').hidden")
    assert p.evaluate("location.pathname") == "/" and not p.errors


@BOTH
def test_the_app_at_three_quarters_reads_the_finger_in_page_pixels(engines, env, expansion, monkeypatch, which):  # noqa: F811
    monkeypatch.delenv("SCOUT_APP_SCALE", raising=False)
    monkeypatch.setenv("SCOUT_CARD_LAYOUT", "3")
    c, p = opened(engines(which), env)
    try:
        assert abs(p.evaluate("document.documentElement.clientWidth") - 536) <= 1
        ids = show(p, 0)
        flick(p, 200, x=24)
        flick(p, -200, x=536 - 24)
        p.wait_for_timeout(300)
        assert p.evaluate(NOW)["id"] == ids[0]
        flick(p, -120)
        settled(p, ids[1])
        assert not p.errors
    finally:
        c.close()


@pytest.mark.parametrize("calm", [False, True], ids=["moving", "calm"])
@BOTH
def test_only_the_number_that_changed_rolls(app, which, calm):  # noqa: F811
    p = app("/#all-sports", engine=which, calm=calm, setup=lambda p: p.add_init_script(ROLLS))
    p.wait_for_timeout(900)
    ids = show(p, 0)
    flick(p, -160)
    settled(p, ids[1])
    p.wait_for_timeout(600)
    assert p.evaluate("R") == []                               # not on a first look, nor on the next player's own numbers
    names = p.evaluate("[...document.querySelectorAll('#hub-detail *')].length")
    p.evaluate("() => { document.querySelector('#hub-decision .v3p-sel3__n').textContent = '99.5'; }")
    p.wait_for_timeout(700)
    assert p.evaluate("R") == ([] if calm else ["v3p-sel3__n"])        # that one, once
    assert p.evaluate("[...document.querySelectorAll('#hub-detail *')].length") == names and not p.evaluate("!!document.querySelector('#hub-detail [class*=q-roll]')")
    assert not p.errors
