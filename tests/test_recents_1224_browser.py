"""recents-1224: the member's last searches while the board's search field is open and empty (web/v3/board.js wireSearch). On a phone and in the
installed app one row under the field that scrolls sideways; on a computer a small list over the page, so no row moves and a click on a row opens
that row. Finished searches only, five at most, this member's only, Clear and Sign out. Chromium and WebKit over the local fixture."""
import json

import pytest

import whop_auth
from tests.test_app_feel_1222_browser import APP, SAFARI
from tests.test_expansion_main_board import expansion  # noqa: F401
from tests.test_launch_feel_browser import engines  # noqa: F401
from tests.test_ui_qol_1216_browser import member_flags, ROW  # noqa: F401
from tests.test_upgrade_browser import env, OWNER  # noqa: F401

KEY = "pg_recent_q_v2:"
FIVE = ["Jalen Brunson", "Karl-Anthony Towns", "Shai Gilgeous-Alexander", "Lakers", "Wembanyama"]
SIZES = {"phone": (402, 778, SAFARI), "app": (402, 778, APP), "computer": (1366, 850, None)}
STRIP = """() => { const t = document.querySelector('.sc-bd-recent'), box = n => { const r = n.getBoundingClientRect(); return {l: r.left, t: r.top, r: r.right, b: r.bottom, w: r.width, h: r.height}; };
  if (!t || t.hidden || !t.getClientRects().length) return null;
  const row = t.querySelector('.sc-bd-recent-row'), taps = [...t.querySelectorAll('button')];
  return {box: box(t), field: box(document.querySelector('#hub-q')), clear: box(t.querySelector('.sc-bd-recent-clr')), names: [...t.querySelectorAll('[data-rq]')].map(n => n.dataset.rq),
    taps: taps.map(n => [n.offsetWidth, n.offsetHeight]), tops: [...new Set([...t.querySelectorAll('[data-rq]')].map(n => Math.round(n.getBoundingClientRect().top)))].length,
    slides: row.scrollWidth - row.clientWidth, text: Math.min(...[...t.querySelectorAll('button,span')].map(n => parseFloat(getComputedStyle(n).fontSize))),
    page: document.documentElement.scrollWidth - document.documentElement.clientWidth}; }"""
TOPS = "[...document.querySelectorAll('#hub-rows>tr[data-record]')].slice(0, 6).map(r => Math.round(r.getBoundingClientRect().top))"
OPEN = "document.querySelector('#hub-card').hidden ? null : document.querySelector('#hub-detail').dataset.id"


@pytest.fixture
def tab(engines, env, expansion):  # noqa: F811
    made = []

    def go(size="phone", which="chromium", kept=None, user=OWNER, blocked=False, theme="dark"):
        w, h, ua = SIZES[size]
        phone = size != "computer"
        c = engines(which).new_context(viewport={"width": w, "height": h}, has_touch=phone, is_mobile=phone, color_scheme=theme, storage_state=kept, **({"user_agent": ua} if ua else {}))
        c.clear_cookies()
        c.route("https://**/*", lambda r: r.abort())
        c.add_cookies([{"name": whop_auth.COOKIE, "value": f"good-{user}", "url": env.url}])
        c.add_init_script("try{localStorage.setItem('scout-theme','%s');localStorage.setItem('scout-tour-v1','seen')}catch(e){}" % theme)
        if blocked:                                    # private mode: every touch of the storage throws
            c.add_init_script("for (const k of ['getItem','setItem','removeItem']) { const o = Storage.prototype[k]; Storage.prototype[k] = function (n) { if (/pg_recent/.test(n)) throw new DOMException('blocked', 'SecurityError'); return o.apply(this, arguments); }; }")
        p = c.new_page()
        p.set_default_timeout(20000)
        p.errors = []
        p.on("pageerror", lambda e: p.errors.append(str(e)) if "ResizeObserver" not in str(e) else None)
        p.goto(env.url + "/#all-sports")
        p.wait_for_selector(ROW, timeout=30000)
        p.wait_for_function("document.querySelector('.sc-bd-recent') && window.GraderBell && window.GraderBell().member")
        p.wait_for_timeout(1200)
        p.phone = phone
        made.append((c, p))
        return p
    yield go
    errors = [e for _, p in made for e in p.errors]
    for c, _ in made:
        c.close()
    assert not errors, errors


def member(p):
    return p.evaluate("window.GraderBell().member")


def kept(p, names=None):
    if names is not None:
        p.evaluate("([k, v]) => localStorage.setItem(k, v)", [KEY + member(p), json.dumps(names)])
    return json.loads(p.evaluate("k => localStorage.getItem(k)", KEY + member(p)) or "[]")


def search(p):
    """the field, opened as a member opens it"""
    p.locator('.sc-v3-bar [data-v3="search"]').click() if p.phone else p.locator("#hub-q").click()
    p.wait_for_function("document.activeElement.id === 'hub-q'")
    p.wait_for_timeout(150)


@pytest.mark.parametrize("which", ["chromium", "webkit"])
@pytest.mark.parametrize("size", ["phone", "app"])
def test_one_row_under_the_open_field_on_a_phone(tab, size, which):
    p = tab(size, which)
    kept(p, FIVE)
    assert p.evaluate(STRIP) is None
    search(p)
    s = p.evaluate(STRIP)
    assert s and s["names"] == FIVE and s["tops"] == 1 and s["slides"] > 20 and s["page"] <= 0, s
    assert s["box"]["t"] >= s["field"]["b"] - 1 and s["box"]["h"] <= 46 and s["text"] >= 11, s
    assert all(w >= 44 and h >= 44 for w, h in s["taps"]), s
    assert s["clear"]["r"] <= p.evaluate("document.documentElement.clientWidth"), s                      # Clear is not behind the sliding names
    first = p.evaluate("Math.min(...[...document.querySelectorAll('#hub-rows>tr[data-record]')].map(r => r.getBoundingClientRect().top))")
    assert first >= s["box"]["b"] - 1, (first, s)
    p.locator("#hub-q").type("a")
    assert p.evaluate(STRIP) is None
    p.locator("#hub-q").fill("")
    assert p.evaluate(STRIP)
    p.evaluate("document.querySelectorAll('.sc-bd-recent-chip')[1].scrollIntoView({inline: 'center', block: 'nearest'})")
    p.locator(".sc-bd-recent-chip").nth(1).click()
    p.wait_for_function("document.querySelector('#hub-q').value === 'Karl-Anthony Towns' && document.activeElement.id !== 'hub-q'")
    p.wait_for_timeout(100)
    assert p.evaluate(STRIP) is None and p.locator("#hub-q").is_visible() and kept(p) == [FIVE[1], FIVE[0], *FIVE[2:]]


@pytest.mark.parametrize("which", ["chromium", "webkit"])
@pytest.mark.parametrize("size", ["phone", "app"])
def test_with_the_tools_open_the_row_stands_under_the_field_too(tab, size, which):
    p = tab(size, which)
    kept(p, FIVE)
    search(p)
    p.evaluate("document.querySelector('#hub-board-section').setAttribute('data-pg-tools', 'open')")
    s = p.evaluate(STRIP)
    assert s and -1 <= s["box"]["t"] - s["field"]["b"] < 12, s


@pytest.mark.parametrize("which", ["chromium", "webkit"])
@pytest.mark.parametrize("theme", ["dark", "light"])
def test_on_a_computer_nothing_moves_and_a_click_on_a_row_opens_that_row(tab, which, theme):
    p = tab("computer", which, theme=theme)
    kept(p, FIVE)
    p.wait_for_function("() => { const t = JSON.stringify(%s), same = t === window.__tops; window.__tops = t; return same; }" % TOPS, polling=700)      # the page's own head is in its place
    before = p.evaluate(TOPS)
    search(p)
    s = p.evaluate(STRIP)
    assert s and s["names"] == FIVE and p.evaluate(TOPS) == before and s["page"] <= 0, (s, before, p.evaluate(TOPS))
    assert abs(s["box"]["l"] - s["field"]["l"]) <= 1 and 0 < s["box"]["t"] - s["field"]["b"] <= 12 and s["box"]["w"] <= 300, s
    on_top = """() => [...document.querySelectorAll('.sc-bd-recent button')].every(b => { const r = b.getBoundingClientRect(); return b.contains(document.elementFromPoint(r.left + r.width / 2, r.top + r.height / 2)); })"""
    assert p.evaluate(on_top)                                                                            # it lies over the table, its head and the views
    # a real press on a row that the list does not cover, with the time a hand takes
    n, want, x, y = p.evaluate("""() => { const low = document.querySelector('.sc-bd-recent').getBoundingClientRect().bottom, all = [...document.querySelectorAll('#hub-rows>tr[data-record]')];
      const i = all.findIndex((r, i) => i > 0 && r.getBoundingClientRect().top >= low), r = all[i].querySelector('.h-player').getBoundingClientRect(); return [i, all[i].dataset.record, r.left + 30, r.top + r.height / 2]; }""")
    p.mouse.move(x, y)
    p.mouse.down()
    p.wait_for_timeout(120)
    assert p.evaluate(TOPS) == before
    p.mouse.up()
    p.wait_for_function(f"({OPEN}) !== null")
    assert n and p.evaluate(OPEN) == want
    assert p.evaluate(STRIP) is None


@pytest.mark.parametrize("which", ["chromium", "webkit"])
@pytest.mark.parametrize("size", ["phone", "app"])
def test_on_a_phone_a_press_on_a_card_opens_that_card_while_the_row_is_there(tab, size, which):
    p = tab(size, which)
    kept(p, FIVE)
    search(p)
    assert p.evaluate(STRIP)
    p.evaluate("document.addEventListener('mousedown', () => { window.__at = %s; }, true); document.addEventListener('mouseup', () => { window.__then = %s; }, true)" % (TOPS, TOPS))
    first = p.locator(ROW).first
    want = first.get_attribute("data-record")
    first.locator(".h-player").click(delay=80)
    p.wait_for_function(f"({OPEN}) !== null")
    assert p.evaluate(OPEN) == want and p.evaluate("window.__at.length > 0 && String(window.__at) === String(window.__then)")
    p.wait_for_function("!document.querySelector('#hub-board-section').classList.contains('sc-bd-search')")
    assert p.evaluate("document.querySelector('.sc-bd-recent').hidden")


def test_a_second_press_on_the_search_button_keeps_the_field(tab):
    p = tab("phone")
    kept(p, FIVE)
    search(p)
    search(p)
    p.wait_for_timeout(200)
    assert p.locator("#hub-q").is_visible() and p.evaluate(STRIP)


@pytest.mark.parametrize("which", ["chromium", "webkit"])
def test_only_finished_searches_are_kept(tab, which):
    p = tab("computer", which)
    q = p.locator("#hub-q")
    q.click()
    q.type("br", delay=30)
    p.wait_for_timeout(1900)
    assert kept(p) == []                                       # two letters that only stood there
    q.type("u", delay=30)
    p.wait_for_timeout(400)
    q.type("nso", delay=30)
    p.wait_for_timeout(600)
    p.evaluate("document.activeElement.blur()")
    assert kept(p) == []                                       # half a word, nothing pressed
    p.wait_for_timeout(1300)
    assert kept(p) == ["brunso"]                               # it stood
    q.click()
    q.press("End")
    q.type("n")
    q.press("Enter")
    assert kept(p) == ["brunson"]                              # the whole word takes the place of its beginning
    q.press("Backspace")
    q.press("Backspace")
    p.wait_for_timeout(1900)
    assert kept(p) == ["brunson"]                              # half deleted is no search
    q.fill("  <b>x</b> ")
    q.press("Enter")
    for name in ("Lakers", "BRUNSON", "Towns", "Knicks", "Wemby"):
        q.fill(name)
        q.press("Enter")
    assert kept(p) == ["Wemby", "Knicks", "Towns", "BRUNSON", "Lakers"]                                   # five, the newest first, each once
    q.fill("<img src=x onerror=window.__bad=1>")
    q.press("Enter")
    q.fill("")
    assert p.evaluate(STRIP)["names"][0].startswith("<img") and p.evaluate("!window.__bad && !document.querySelector('.sc-bd-recent img')")


def test_opening_a_result_finishes_the_search(tab):
    p = tab("computer")
    name = p.locator(ROW + " .h-player b").first.inner_text().split()[0][:6]
    p.locator("#hub-q").fill(name)
    p.wait_for_timeout(300)
    assert kept(p) == []
    p.locator(ROW + " .h-player").first.click()
    p.wait_for_function(f"({OPEN}) !== null")
    assert kept(p) == [name]


def test_the_list_is_reached_by_the_keyboard(tab):
    p = tab("computer")
    kept(p, FIVE[:2])
    search(p)
    p.keyboard.press("Tab")
    p.wait_for_timeout(100)
    assert p.evaluate("document.activeElement.dataset.rq") == FIVE[0] and p.evaluate(STRIP)
    p.keyboard.press("Escape")
    p.wait_for_timeout(100)
    assert p.evaluate("document.activeElement.id") == "hub-q" and p.evaluate(STRIP)
    p.keyboard.press("Tab")
    p.keyboard.press("Enter")
    assert p.locator("#hub-q").input_value() == FIVE[0]
    p.evaluate("document.activeElement.blur()")


@pytest.mark.parametrize("size", ["phone", "computer"])
def test_clear_empties_the_list_for_good(tab, size):
    p = tab(size)
    kept(p, FIVE)
    search(p)
    p.locator(".sc-bd-recent-clr").click()
    p.wait_for_timeout(150)
    assert p.evaluate(STRIP) is None and kept(p) == [] and p.evaluate("document.activeElement.id") == "hub-q"
    p.evaluate("document.activeElement.blur()")
    p.wait_for_timeout(100)
    search(p)
    assert p.evaluate(STRIP) is None


def test_each_member_has_a_list_of_their_own_and_sign_out_takes_it_along(tab):
    p = tab("computer")
    mine = member(p)
    kept(p, FIVE[:2])
    other = tab("computer", kept=p.context.storage_state(), user="user_other1224")
    if member(other) == mine:
        pytest.fail("the second member is the first one")
    search(other)
    assert other.evaluate(STRIP) is None                       # the same phone, another member
    other.locator("#hub-q").fill("Lakers")
    other.locator("#hub-q").press("Enter")
    assert kept(other) == ["Lakers"] and other.evaluate("k => JSON.parse(localStorage.getItem(k))", KEY + mine) == FIVE[:2]
    link = "stay => { const a = document.createElement('a'); a.href = '/auth/logout'; a.id = 'out'; document.body.append(a); if (stay) a.addEventListener('click', e => e.preventDefault()); a.click(); a.remove(); }"
    other.context.route("**/auth/logout", lambda r: r.fulfill(status=200, content_type="text/html", body="<title>out</title>"))
    who = KEY + member(other)
    other.evaluate(link, True)
    other.wait_for_timeout(100)
    assert kept(other) == ["Lakers"]                           # asked, and stayed
    other.evaluate(link, False)
    other.wait_for_function("document.title === 'out'")
    assert other.evaluate("k => localStorage.getItem(k)", who) is None and other.evaluate("k => JSON.parse(localStorage.getItem(k))", KEY + mine) == FIVE[:2]


def test_private_mode_throws_nothing(tab):
    p = tab("computer", blocked=True)
    search(p)
    p.locator("#hub-q").fill("Lakers")
    p.locator("#hub-q").press("Enter")
    p.locator("#hub-q").fill("")
    p.wait_for_timeout(200)
    assert p.evaluate(STRIP) is None                           # the page's errors are read when it closes
