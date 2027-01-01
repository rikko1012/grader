"""A CS2 pick at personal 0U says "Add 0U" before the tap on the desktop board, on Slips and in the CS2 tools, and each button keeps its
own player, side and line in the accessible name. Made-up players only."""
import copy
import json
import os
import re
from pathlib import Path

import pytest

from tests.test_app_frame_1222_browser import APP, SAFARI, app, env, webkit  # noqa: F401
from tests.test_cs2_personal_0u_1231 import MIXED, SECOND
from tests.test_cs2_personal_buttons_1231_browser import cs2_source
from tests.test_installed_member_1227_browser import tap
from tests.test_upgrade_browser import sync_api

DESKTOP = "Mozilla/5.0 (Macintosh; Intel Mac OS X 10_15_7) AppleWebKit/605.1.15 (KHTML, like Gecko) Version/18.0 Safari/605.1.15"
GRADE = json.loads((Path(__file__).parent / "fixtures" / "cs2_tools_grade.json").read_text(encoding="utf-8"))
NAME = f"Made{MIXED}"
OWN = f"Add 0U: {NAME} Over 32.5, own slip only"
# the label's own box beside the box of its button, in CSS px; z turns them into points on the glass
SEEN = """(b, cell) => { const g=document.createRange(); g.selectNodeContents(b); const t=g.getBoundingClientRect(), r=b.getBoundingClientRect(),
    c=(cell?b.closest(cell):b).getBoundingClientRect(), s=getComputedStyle(b), z=visualViewport.scale;
  return {text:b.innerText.trim(), font:parseFloat(s.fontSize), icon:getComputedStyle(b,'::before').content, w:r.width, h:r.height, z, words:t.width,
    inside:t.width>0 && t.left>=r.left && t.right<=r.right+.5 && t.top>=r.top && t.bottom<=r.bottom+.5, fits:r.left>=c.left-.5 && r.right<=c.right+.5}; }"""


def picture(p, name):
    if folder := os.environ.get("ZERO_PREVIEW"):
        Path(folder).mkdir(parents=True, exist_ok=True)
        p.screenshot(path=str(Path(folder) / f"{name}.png"))


@pytest.fixture
def cs2(app, webkit, env, monkeypatch):  # noqa: F811
    cs2_source(env, monkeypatch)
    create = webkit.new_context

    def go(path, w, h, ua=DESKTOP, theme="dark", wait=True, setup=None):
        if ua != DESKTOP:
            monkeypatch.setattr(webkit, "new_context", lambda **kw: create(is_mobile=True, device_scale_factor=2, **kw))
        if ua == APP:
            monkeypatch.setenv("SCOUT_APP_SCALE", "0.75")

        def ready(page):
            page.route("**/*", lambda r: r.continue_() if r.request.url.startswith(env.url + "/") else r.abort())
            if setup:
                setup(page)
        p = app(ua=ua, w=w, h=h, theme=theme, path=path, wait=wait, setup=ready)
        p.evaluate("document.fonts.ready.then(() => true)")
        return p
    go.env = env
    return go


def legs(p):
    return p.evaluate("window.GraderDistinct.legs().map(l=>[l.row_id,l.side,l.line])")


def prop(p, env, match, i=0, stat="kills"):  # noqa: F811
    """a player's row; his second prop is folded under the first"""
    row = p.locator(f'#hub-rows tr[data-record="cs2|underdog|{env.of(match, i, stat)["id"]}"]')
    lead = p.locator("#hub-rows > tr[data-record]:not(.is-sub)").filter(has_text=f"Made{match + i}").first
    lead.wait_for()
    if not row.count():
        lead.locator(".h-prop-toggle").evaluate("e=>e.click()")
    row.wait_for()
    return row


@pytest.mark.parametrize("genie", ["0", "1"], ids=["plain", "genie"])
@pytest.mark.parametrize("width,theme", [(1101, "dark"), (1280, "light"), (1280, "dark"), (1440, "dark")])
def test_desktop_row_says_add_0u(cs2, env, monkeypatch, width, theme, genie):  # noqa: F811
    monkeypatch.setenv("SCOUT_GENIE", genie)                  # Genie's own button shares the cell
    p = cs2("/#/board?sport=cs2", width, 900, theme=theme)
    own = prop(p, env, MIXED).locator(".h-add")
    assert p.locator("#hub-rows td.h-c-add .h-ask-btn").count() > 0 if genie == "1" else not p.locator("#hub-rows .h-ask-btn").count()
    own.evaluate("b=>b.scrollIntoView({block:'center'})")
    picture(p, f"desktop-{width}-{theme}-board" + "-genie" * int(genie))
    box = own.evaluate(SEEN, "td")
    assert box["text"] == "Add 0U" and box["font"] >= 11 and box["inside"] and box["fits"] and box["icon"] == "none" and box["h"] >= 32, box
    contrast = own.evaluate("""b=>{ const g=document.createElement('canvas').getContext('2d'), px=()=>[...g.getImageData(0,0,1,1).data].slice(0,3);
      const under=[]; for(let n=b;n;n=n.parentElement)under.unshift(getComputedStyle(n).backgroundColor);
      const L=c=>{const f=c.map(v=>(v/=255)<=.03928?v/12.92:((v+.055)/1.055)**2.4);return .2126*f[0]+.7152*f[1]+.0722*f[2]};
      for(const c of under){g.fillStyle=c;g.fillRect(0,0,1,1)} const back=L(px()); g.fillStyle=getComputedStyle(b).color; g.fillRect(0,0,1,1); const ink=L(px());
      return (Math.max(back,ink)+.05)/(Math.min(back,ink)+.05); }""")
    assert contrast >= 4.5, contrast
    room = own.evaluate("b=>{ const r=b.getBoundingClientRect(), row=b.closest('tr'); return [r.left-(row.querySelector('.h-ask-btn')||row.querySelector('.h-compare')).getBoundingClientRect().right, row.getBoundingClientRect().right-r.right]; }")
    assert min(room) >= 4, room                                                    # clear of its neighbour and of the table's edge
    sync_api.expect(own).to_have_accessible_name(OWN)
    plain = prop(p, env, SECOND, 1, "hs").locator(".h-add")
    assert not plain.get_attribute("data-own-0u") and plain.get_attribute("aria-label").startswith(f"Add Made{SECOND + 1} ")
    box = plain.evaluate(SEEN, "td")
    assert box["font"] == 0 and (box["w"], box["h"]) == (32, 32) and box["icon"] != "none", box      # a staked row keeps its plus
    assert not p.errors, p.errors


def test_board_names_tell_the_picks_apart(cs2):
    p = cs2("/#/board?sport=cs2", 390, 844, SAFARI)
    for i in range(8):
        prop(p, cs2.env, MIXED, i)
    names = p.locator("#hub-rows .h-add[data-own-0u]").evaluate_all("els=>els.map(b=>[b.getAttribute('aria-label'),b.innerText.trim()])")
    assert len(names) > 5 and len({n for n, _ in names}) == len(names), names
    assert all(re.fullmatch(r"Add 0U: Made\d+ (Over|Under) [\d.]+, own slip only", n) and t == "Add 0U" for n, t in names), names


@pytest.mark.parametrize("width,height,ua,theme", [(390, 844, SAFARI, "light"), (320, 568, APP, "dark")], ids=["390", "app320"])
def test_check_a_slip_says_add_0u(cs2, env, width, height, ua, theme):  # noqa: F811
    p = cs2("/#/board?sport=cs2", width, height, ua, theme)
    p.evaluate("location.hash = '#/slips?tab=slip'")
    p.wait_for_function("!document.getElementById('hub-studio-section').hidden")
    p.evaluate("document.querySelector('[data-hub=studio-tab][data-id=slip]').click()")
    p.locator(".sb-check > summary").evaluate("e=>e.click()")
    p.locator(".sb-check__in").fill(f"{NAME}, Made{SECOND + 1}")
    p.locator(".sb-check__go").evaluate("e=>e.click()")
    own = p.locator(f'.sb-check__add[data-id="cs2|underdog|{env.of(MIXED)["id"]}"]')
    own.wait_for()
    own.evaluate("b=>b.scrollIntoView({block:'center'})")
    picture(p, f"slips-{'app' if ua == APP else ''}{width}")
    sync_api.expect(own).to_have_accessible_name(OWN)
    box = own.evaluate(SEEN, "li")
    assert box["text"] == "Add 0U" and box["font"] * box["z"] >= 11 and box["inside"] and box["fits"] and min(box["w"], box["h"]) * box["z"] >= 44, box
    assert p.evaluate("document.documentElement.scrollWidth <= innerWidth + 1")
    plain = p.locator(f'.sb-check__add[data-id="cs2|underdog|{env.of(SECOND, 1, "hs")["id"]}"]')
    assert plain.evaluate("b=>b.outerHTML") == (f'<button type="button" class="sb-check__add" data-hub="add" data-id="cs2|underdog|{env.of(SECOND, 1, "hs")["id"]}" '
                                                f'aria-label="Add Made{SECOND + 1} Under 13.5">+ Add</button>')
    tap(p, own)
    p.wait_for_function("window.GraderDistinct.legs().length === 1")
    assert legs(p) == [[env.of(MIXED)["id"], "over", 32.5]] and not p.errors, p.errors


def test_check_a_slip_says_it_without_the_new_tools(cs2, env, monkeypatch):  # noqa: F811
    monkeypatch.setenv("SCOUT_TOOLS_NEW", "0")
    p = cs2("/#/board?sport=cs2", 390, 844, SAFARI)
    assert p.evaluate("!window.GraderBoard")
    p.evaluate("location.hash = '#/slips?tab=slip'")
    p.wait_for_function("!document.getElementById('hub-studio-section').hidden")
    p.evaluate("document.querySelector('[data-hub=studio-tab][data-id=slip]').click()")
    p.locator(".sb-check > summary").evaluate("e=>e.click()")
    p.locator(".sb-check__in").fill(NAME)
    p.locator(".sb-check__go").evaluate("e=>e.click()")
    sync_api.expect(p.locator(f'.sb-check__add[data-id="cs2|underdog|{env.of(MIXED)["id"]}"]')).to_have_text("Add 0U")


@pytest.mark.parametrize("width,height,ua", [(1280, 900, DESKTOP), (320, 568, APP)], ids=["1280", "app320"])
def test_prop_grader_says_add_0u(cs2, env, width, height, ua):  # noqa: F811
    def grade(page):
        doc = copy.deepcopy(GRADE)
        doc["player_block"]["player"]["nick"], doc["grade"]["line"], doc["grade"]["prop"] = NAME, 32.5, "kills"
        page.route("**/api/grade?*", lambda r: r.fulfill(json=doc))
    p = cs2(f"/#/tools?v3=grader&p={NAME}&l=32.5&t=kills&bk=underdog", width, height, ua, wait=False, setup=grade)
    add = p.locator(".c2-ans [data-c2=add]")
    add.wait_for(timeout=30000)
    p.locator("#c2-tab").wait_for(timeout=30000)
    add.evaluate("b=>b.scrollIntoView({block:'center'})")
    picture(p, f"grader-{'app' if ua == APP else ''}{width}")
    sync_api.expect(add).to_have_accessible_name(OWN)
    box = add.evaluate(SEEN, ".c2-ans")
    assert box["text"] == "Add 0U" and box["font"] * box["z"] >= 11 and box["inside"] and box["fits"] and (ua != APP or min(box["w"], box["h"]) * box["z"] >= 44), box
    tap(p, add)
    sync_api.expect(add).to_have_text("On slip")
    sync_api.expect(add).to_have_accessible_name("On slip")
    assert legs(p) == [[env.of(MIXED)["id"], "over", 32.5]] and not p.errors, p.errors
    other = env.of(SECOND, 1, "hs")
    p.evaluate("([n]) => { location.hash = '#/tools?v3=grader&p=' + n + '&l=13.5&t=hs&bk=underdog'; }", [other["nick"]])
    sync_api.expect(add).to_have_text("Add to slip")
    assert add.evaluate("b=>b.outerHTML") == '<button type="button" class="c2-btn is-main" data-c2="add">Add to slip</button>'


def test_card_button_and_dock_name_the_side_shown(cs2, env):  # noqa: F811
    p = cs2("/#/board?sport=cs2", 320, 568, APP)
    prop(p, env, MIXED).locator(".h-player").evaluate("e=>e.click()")
    add, dock = p.locator('#hub-decision [data-hub="detail-add"]'), p.locator('#hub-detail > .v3p-dock [data-v3p="add"]')
    sync_api.expect(add).to_have_text("Add Over 32.5 at 0U", timeout=20000)
    sync_api.expect(dock).to_have_attribute("aria-label", OWN)
    box = add.evaluate(SEEN)
    assert box["inside"] and box["h"] * box["z"] >= 44, box
    add.evaluate("b=>b.scrollIntoView({block:'center'})")
    picture(p, "card-app320")
    p.locator('#hub-decision [data-hub=history-side][data-id=under]').evaluate("e=>e.click()")
    sync_api.expect(add).to_have_text("Add Under 32.5 at 0U")
    sync_api.expect(dock).to_have_attribute("aria-label", f"Add 0U: {NAME} Under 32.5, own slip only")
    assert not p.errors, p.errors


EV_PLAIN = '<button class="ev-add" data-ev="add" data-id="{id}" data-side="{side}" aria-label="Add {name} {word} {line} to slip">+ Slip</button>'


def ev_list(p):
    """Edge > Best prices on Underdog, with the legs that have no book price"""
    p.locator('#hub-ev-section [data-ev=app][data-id=underdog]').evaluate("b=>b.click()")
    p.wait_for_function("document.querySelector('#hub-ev-section [data-ev=app][data-id=underdog]')?.getAttribute('aria-pressed') === 'true' && document.querySelector('#hub-ev-section [data-ev=model]')")
    p.locator("#hub-ev-section [data-ev=model]").evaluate("b=>b.click()")
    p.locator("#hub-ev-section .ev-add").first.wait_for()


def ev_add(p, x, side="over"):
    return p.locator(f'#hub-ev-section .ev-add[data-id="cs2|underdog|{x["id"]}"][data-side={side}]')


@pytest.mark.parametrize("width,height,ua,theme", [(1280, 900, DESKTOP, "light"), (390, 844, SAFARI, "dark"), (320, 568, SAFARI, "light"), (320, 568, APP, "dark"), (390, 844, APP, "light")],
                         ids=["1280", "390", "320", "app320", "app390"])
def test_best_prices_says_add_0u_as_the_first_page(cs2, env, monkeypatch, width, height, ua, theme):  # noqa: F811
    monkeypatch.setenv("SCOUT_PICKEM_EV", "1")
    p = cs2("/#/ev", width, height, ua, theme, wait=False)
    p.locator("#hub-ev-section [data-ev=app]").first.wait_for(timeout=30000)
    ev_list(p)
    own = ev_add(p, env.of(MIXED))
    own.evaluate("b=>b.scrollIntoView({block:'center'})")
    picture(p, f"ev-{'app' if ua == APP else ''}{width}")
    sync_api.expect(own).to_have_accessible_name(f"Add 0U: {NAME} Over 32.5 on Underdog, own slip only")
    sync_api.expect(ev_add(p, env.of(MIXED, 1), "under")).to_have_accessible_name(f"Add 0U: Made{MIXED + 1} Under 32.5 on Underdog, own slip only")
    box = own.evaluate(SEEN, ".ev-row")
    assert box["text"] == "Add 0U" and box["font"] * box["z"] >= 11 and box["inside"] and box["fits"] and box["icon"] == "none" and min(box["w"], box["h"]) * box["z"] >= 44, box
    assert p.evaluate("document.documentElement.scrollWidth <= innerWidth + 1")
    for i, side in enumerate(("over", "under")):                                   # a staked row keeps its button as it was
        x = env.of(MIXED, i, "hs")
        assert ev_add(p, x, side).evaluate("b=>b.outerHTML") == EV_PLAIN.format(id="cs2|underdog|" + x["id"], side=side, name=x["nick"], word=side.title(), line="13.5")
    plain = ev_add(p, env.of(MIXED, stat="hs")).evaluate(SEEN, ".ev-row")
    assert (plain["font"], plain["w"], plain["h"]) == ((0, 84, 60) if ua == APP else (0, 44, 44)) if width < 720 else plain["text"] == "+ Slip", plain
    if ua == DESKTOP:
        own.click()
    else:
        tap(p, own)
    p.wait_for_function("window.GraderDistinct.legs().length === 1")
    assert legs(p) == [[env.of(MIXED)["id"], "over", 32.5]] and not p.errors, p.errors


def test_best_prices_never_adds_at_0u_from_a_plain_button(cs2, env, monkeypatch):  # noqa: F811
    """the list was read before the pick went to 0U: its plain button asks for a new read, and that one says Add 0U"""
    monkeypatch.setenv("SCOUT_PICKEM_EV", "1")
    old = {"on": True}

    def before(page):
        def answer(route):
            got = route.fetch()
            doc = got.json()
            for r in doc.get("model_only") or []:
                if old["on"]:
                    r.pop("personal_0u", None)
            route.fulfill(response=got, json=doc)
        page.route("**/api/upgrade/pickem-ev?*", answer)
    p = cs2("/#/ev", 390, 844, SAFARI, wait=False, setup=before)
    p.locator("#hub-ev-section [data-ev=app]").first.wait_for(timeout=30000)
    ev_list(p)
    own = ev_add(p, env.of(MIXED))
    sync_api.expect(own).to_have_text("+ Slip")
    own.evaluate("b=>b.click()")
    p.wait_for_function("document.body.innerText.includes('This pick is now at 0U, for your own slip only. Refresh prices to add it.')")
    assert legs(p) == []
    old["on"] = False
    p.locator("#hub-ev-section [data-ev=refresh]").first.evaluate("b=>b.click()")
    sync_api.expect(own).to_have_text("Add 0U")
    own.evaluate("b=>b.click()")
    p.wait_for_function("window.GraderDistinct.legs().length === 1")
    assert not p.errors, p.errors
