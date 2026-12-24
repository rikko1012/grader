"""tools-new-1224: the CS2 prop grader, slate and match research inside the board's page, as members use them. /api/grade is a saved answer."""
import copy
import json
import re
from pathlib import Path

import pytest

from tests.test_upgrade_browser import browser, context, env  # noqa: F401 (fixtures)

PHONE, SMALL, DESK = {"width": 402, "height": 778}, {"width": 320, "height": 568}, {"width": 1440, "height": 900}
GRADE = json.loads((Path(__file__).parent / "fixtures" / "cs2_tools_grade.json").read_text(encoding="utf-8"))
CARD = "#u-hub #hub-detail"


@pytest.fixture(autouse=True)
def on(monkeypatch):
    monkeypatch.setenv("SCOUT_CLASSIC_BOARD", "0")
    monkeypatch.setenv("SCOUT_UI_V3", "1")
    monkeypatch.delenv("SCOUT_TOOLS_NEW", raising=False)


@pytest.fixture
def member(browser, env):  # noqa: F811
    made = []

    def go(path, size=PHONE, answer=None):
        c = context(browser, env, size)
        made.append(c)
        p = c.new_page()
        p.errors, p.asked, p.whole = [], [], []
        p.on("pageerror", lambda e: p.errors.append(str(e)))
        p.on("request", lambda r: p.whole.append(r.url) if r.is_navigation_request() else None)

        def grade(route):
            q = dict(re.findall(r"[?&]([a-z_]+)=([^&]*)", route.request.url))
            p.asked.append(q)
            x = answer(q, len(p.asked)) if answer else None
            if x is None:
                d = copy.deepcopy(GRADE)
                d["player_block"]["player"]["nick"], d["grade"]["line"], d["grade"]["prop"] = q["player"], float(q["line"]), q["prop"]
                x = (200, d)
            route.fulfill(status=x[0], content_type="application/json", body=json.dumps(x[1]))
        c.route("**/api/grade?*", grade)
        p.goto(env.url + path)
        return p
    yield go
    for c in made:
        c.close()


def done(p):
    p.wait_for_selector(".c2-ans", timeout=30000)
    p.wait_for_selector("#c2-tab", timeout=30000)


def first(p):
    """a listed standard kills line that has a side, as the board holds it"""
    p.wait_for_function("()=>window.GraderBoard&&Object.values(ScoutV3.boardRecs()).some(r=>r.sport==='cs2'&&r.scout.side)", timeout=30000)
    return p.evaluate("""()=>{const r=Object.values(ScoutV3.boardRecs()).find(r=>r.sport==='cs2'&&r.scout.side&&r.market.stat==='kills'&&(r.market.line_type||'standard')==='standard'&&!GraderBoard.refuse(r));
        const l=GraderBoard.look(r);return {name:r.player.name,line:String(r.offer.line),book:r.offer.platform,side:r.scout.side,p:(100*r.scout.p_side).toFixed(1)+'%',grade:r.scout.grade,stake:l.stake,key:['cs2',r.offer.platform,r.offer.offer_id].join('|')}}""")


def test_an_old_shared_link_grades_on_open_with_the_boards_own_answer(member):
    p = member("/#/tools?v3=matches")
    r = first(p)
    p = member(f"/?p={r['name']}&l={r['line']}&t=kills&bk={r['book']}")
    done(p)
    assert "/#/tools?v3=grader" in p.url and "p=" + r["name"] in p.url
    head = p.locator(".c2-ans").inner_text()
    assert r["name"] in head and r["p"] in head and f"{r['side'].title()} {r['line']}" in head and (r["stake"] is None or r["stake"] + "U" in head), head
    assert (p.locator(".c2-ans .c2-chip").count() == 1) == (r["grade"] not in (None, "Lean"))
    q = p.asked[0]
    assert len(p.asked) == 1 and q["player"] == r["name"] and q["line"] == r["line"] and q["prop"] == "kills" and q["maps"] == "12" and q["line_type"] == "standard" and q["book"] == r["book"]
    p.reload()                                                                  # the address is the whole question
    done(p)
    assert r["p"] in p.locator(".c2-ans").inner_text() and not p.errors, p.errors


def test_the_same_line_reads_the_same_in_every_tool(member):
    p = member("/#/tools?v3=matches")
    r = first(p)
    p.locator(".c2-game", has_text=re.compile("lines")).first.wait_for()
    for i in range(p.locator(".c2-game").count()):
        p.locator(".c2-game").nth(i).click()
        if p.locator(f".c2-props [data-id='{r['key']}']").count():
            break
    row = p.locator(f".c2-props [data-id='{r['key']}']").inner_text()
    p.locator(".c2-tabs a", has_text="Slate").click()
    p.fill("#c2-text", f"{r['name']} {r['line']} K {'pp' if r['book'] == 'prizepicks' else 'ud'}")
    p.locator("[data-c2=slate-go]").click()
    card = p.locator(f".c2-pick[data-id='{r['key']}']")
    card.wait_for()
    assert r["p"] in row and r["p"] in card.inner_text() and p.asked == []        # a listed line is already graded: nothing is asked
    if r["stake"]:
        assert r["stake"] + "U" in row and r["stake"] + "U" in card.inner_text()
    p.locator("[data-c2=slate-add]").click()
    p.wait_for_function("()=>!document.querySelector('[data-c2=slate-add]')")
    assert len(p.whole) == 1 and not p.errors, (p.whole, p.errors)                # one page load for all of it


def test_a_typed_line_shows_the_grade_as_sent_and_side_lines_carry_no_letter(member):
    def verdict(q, n):
        d = copy.deepcopy(GRADE)
        d["player_block"]["player"]["nick"] = q["player"]
        d["grade"].update(line=float(q["line"]), line_type=q["line_type"])
        d["verdict"].update(side="More", state="GRADE", grade="B+", p=0.6412, units=1.0, side_unavailable=None, available=True)
        return 200, d
    p = member("/?p=somebody&l=21.5&t=kills", answer=verdict)
    done(p)
    head = p.locator(".c2-ans").inner_text()
    assert "64.1%" in head and "B+" in head and "1.0U" in head.replace("1U", "1.0U") and "Over 21.5" in head and p.locator("[data-c2=add]").count() == 0
    p.locator("[data-c2=change]").click()
    p.locator("[data-c2-set=lt]").select_option("goblin")
    p.locator("form.c2-form [type=submit]").click()
    p.wait_for_function("()=>/Goblin/.test((document.querySelector('.c2-ans')||{}).innerText||'')&&document.querySelector('#c2-tab')")
    assert p.locator(".c2-ans .c2-chip").count() == 0 and "Lean Over" in p.locator(".c2-ans").inner_text() and not p.errors


def test_a_typed_line_of_a_listed_prop_shows_its_own_chance_only(member):
    """std-1: the letter and the stake are the standard line's; another number of the same prop carries neither."""
    def verdict(q, n):
        d = copy.deepcopy(GRADE)
        d["player_block"]["player"]["nick"] = q["player"]
        d["grade"].update(line=float(q["line"]), line_type=q["line_type"])
        d["verdict"].update(side="More", state="GRADE", grade="B+", p=0.6412, units=1.0, side_unavailable=None, available=True, stake_reason=None)
        return 200, d
    r = first(member("/#/tools?v3=matches"))
    p = member(f"/#/tools?v3=grader&p={r['name']}&l={float(r['line']) + 7}&t=kills", answer=verdict)
    done(p)
    head = p.locator(".c2-ans").inner_text()
    assert "64.1%" in head and "B+" not in head and "Stake" not in head and "The letter is given at the standard line, " in head, head
    assert not p.errors


def test_the_app_comes_back_to_the_same_place_in_a_tool(member):
    r = first(member("/#/tools?v3=matches"))
    p = member(f"/#/tools?v3=grader&p={r['name']}&l={r['line']}&t=kills&bk={r['book']}")
    p.context.add_init_script("Object.defineProperty(navigator,'standalone',{get:()=>true})")
    p.reload()
    done(p)
    at = "()=>document.getElementById('hub-center').scrollTop"
    p.evaluate("()=>{document.getElementById('hub-center').scrollTop=500}")
    p.wait_for_timeout(1200)                                                    # app-like.js notes the place a moment after a move
    was = p.evaluate(at)
    p.reload()
    done(p)
    p.wait_for_function("(y)=>Math.abs(document.getElementById('hub-center').scrollTop-y)<60", arg=was, timeout=15000)
    assert was > 300 and p.evaluate("!!window.AppPlace") and not p.errors, (was, p.errors)


def test_a_failed_read_keeps_the_boards_answer_and_one_refusal_never_ends_the_session(member):
    p = member("/#/tools?v3=matches")
    r = first(p)
    p = member(f"/#/tools?v3=grader&p={r['name']}&l={r['line']}&t=kills&bk={r['book']}", answer=lambda q, n: (503, {}) if n < 3 else (401, {"error": "members_only"}) if n == 3 else None)
    p.wait_for_selector(".sc-errbox [data-c2=again]", timeout=30000)
    assert r["p"] in p.locator(".c2-ans").inner_text() and len(p.asked) == 2
    p.locator(".sc-errbox [data-c2=again]").click()
    done(p)
    assert "session has ended" not in p.locator("#v3-tool-section").inner_text() and len(p.asked) == 4 and not p.errors


def test_a_name_nobody_has_offers_the_nearest(member):
    p = member("/#/tools?v3=grader", answer=lambda q, n: (404, {"error": "x", "suggestions": ["vargo"]}) if q["player"] == "vargoo" else None)
    p.fill("#c2-player", "vargoo")
    p.fill("#c2-line", "38,5")
    p.locator("form.c2-form [type=submit]").click()
    p.locator("[data-c2=name]").click()
    done(p)
    assert "vargo" in p.locator(".c2-ans h2").inner_text() and p.asked[0]["line"] == "38.5"


def test_the_slate_asks_two_at_a_time_and_every_bad_line_says_so(member):
    p = member("/#/tools?v3=slate")
    p.locator("[data-c2=slate-go]").click()
    assert "at least one line" in p.locator("#c2-out").inner_text()
    p.fill("#c2-text", "aaa 21.5\nbbb 22.5 hs\nccc 12.5 BO1\nddd 30 m13 demon\nnot a line")
    assert p.locator("#c2-prev li").count() == 5 and p.locator("#c2-prev .is-bad").count() == 1
    p.keyboard.press("Tab")
    p.locator("#c2-text").press("Control+Enter")
    p.wait_for_function("()=>document.querySelectorAll('.c2-pick').length===4", timeout=30000)
    assert sorted((q["player"], q["prop"], q["maps"], q["line_type"]) for q in p.asked) == [("aaa", "kills", "12", "standard"), ("bbb", "hs", "12", "standard"),
                                                                                           ("ccc", "kills", "1", "standard"), ("ddd", "kills", "123", "demon")]
    assert "Needs a player and a line" in p.locator("#c2-out").inner_text() and not p.errors


def test_a_match_opens_its_card_and_the_address_keeps_the_view(member):
    p = member("/#/tools?v3=matches")
    p.locator(".c2-game").first.click()
    p.wait_for_selector(".c2-props button")
    assert "open=" in p.url
    p.reload()
    p.wait_for_selector(".is-open .c2-props button", timeout=30000)
    p.locator(".is-open .c2-props button").first.click()
    p.wait_for_selector(CARD + " #hub-card-title", timeout=30000)
    p.go_back()
    p.wait_for_function("()=>{const c=document.getElementById('hub-detail');return !c||c.hidden||!c.offsetParent}")
    assert p.locator(".is-open .c2-props button").first.is_visible() and "v3=matches" in p.url
    p.fill("#c2-find", "zzzz")
    p.wait_for_selector("text=No lines match these filters.")
    p.locator("#c2-out [data-c2=r-clear]").click()
    assert p.locator(".c2-game").count() >= 1 and not p.errors, p.errors


WORDS = re.compile(r"hit[ -]rate|\bno bet\b|\bno play\b|skip it|coming soon|\bbeta\b|updating|faceit|bo3\.gg|\bNaN\b|undefined|\[object|\bnull\b|\b(?:his|her|he|she|him)\b", re.I)


@pytest.mark.parametrize("size", [PHONE, SMALL, DESK], ids=["402", "320", "1440"])
def test_every_part_fits_reads_plainly_and_can_be_tapped(member, size):
    p = member("/?p=vargo&l=27.5&t=kills", size)
    done(p)

    def look(where):
        o = p.evaluate("""()=>{const c=document.getElementById('hub-center'),s=document.querySelector('.c2'),vis=e=>e.offsetParent;
            return {text:s.innerText,over:Math.max(c.scrollWidth-c.clientWidth,document.documentElement.scrollWidth-innerWidth),
            small:[...s.querySelectorAll('*')].filter(e=>vis(e)&&[...e.childNodes].some(n=>n.nodeType===3&&n.data.trim())&&parseFloat(getComputedStyle(e).fontSize)<11).length,
            tap:[...s.querySelectorAll('button,a,select,input,textarea,summary')].filter(e=>vis(e)&&e.getBoundingClientRect().height<43.5).map(e=>e.className+' '+e.textContent.slice(0,20))}}""")
        assert o["over"] <= 1 and o["small"] == 0 and o["tap"] == [] and not WORDS.search(o["text"]), (where, o["over"], o["small"], o["tap"], WORDS.findall(o["text"]))
    for tab in ("overview", "history", "match", "lines"):
        p.locator("#c2-t-" + tab).click()
        look(tab)
    p.locator("[data-c2=compare]").click()
    look("compare")
    p.locator(".c2-tabs a", has_text="Matches").click()
    p.locator("[data-c2=filters]").click()
    p.locator(".c2-game").first.click()
    look("matches")
    assert not p.errors, p.errors


def test_the_links_lead_into_the_page_and_the_switch_brings_the_old_ones_back(member, monkeypatch):
    p = member("/#/tools", DESK)
    p.wait_for_selector("#hub-tools-body .h-tool-grid", timeout=30000)
    p.locator("#hub-tools-body a[href='/#/tools?v3=grader']").first.click()
    p.wait_for_selector("#c2-player")
    p.go_back()
    p.wait_for_selector("#hub-tools-body .h-tool-grid")
    assert not p.locator("#v3-tool-section").is_visible() and len(p.whole) == 1
    monkeypatch.setenv("SCOUT_TOOLS_NEW", "0")
    p = member("/#/tools", DESK)
    p.wait_for_selector("#hub-tools-body .h-tool-grid", timeout=30000)
    assert p.locator("#hub-tools-body a[href='/?view=classic#one']").count() == 1 and p.locator("#hub-tools-body a[href*='v3=grader']").count() == 0


def test_next_line_and_compare_keep_the_boards_numbers(member):
    p = member("/#/tools?v3=matches")
    r = first(p)
    p = member(f"/#/tools?v3=grader&p={r['name']}&l={r['line']}&t=kills&bk={r['book']}")
    done(p)
    p.locator("[data-c2=compare]").click()
    assert r["p"] in p.locator("#c2-more table").first.inner_text()
    was = p.locator(".c2-ans").inner_text()
    p.locator("[data-c2=turn][data-v='1']").click()
    p.wait_for_function("t=>{const a=document.querySelector('.c2-ans');return a&&a.innerText!==t&&document.querySelector('#c2-tab')}", arg=was)
    p.locator("[data-c2=turn][data-v='-1']").click()
    p.wait_for_function("t=>(document.querySelector('.c2-ans')||{}).innerText.includes(t)", arg=r["name"])
    assert r["p"] in p.locator(".c2-ans").inner_text() and not p.errors, p.errors


# ---------------------------------------------------------------- findings of the two reviews
def _board(p, change):
    """the board as the server sends it, with one change"""
    def handle(route):
        a = route.fetch(headers={k: v for k, v in route.request.headers.items() if k.lower() != "if-none-match"})
        d = a.json()
        change(d["records"])
        route.fulfill(status=200, content_type="application/json", body=json.dumps(d))
    p.context.route(re.compile(r"/api/upgrade/board(\?sport=cs2)?$"), handle)                     # CS2 is the board asked for without a sport


def _demon(records):
    r = next(r for r in records if r["scout"].get("side") and r["market"]["stat"] == "kills" and (r["market"].get("line_type") or "standard") == "standard")
    d = copy.deepcopy(r)
    d["market"]["line_type"] = "demon"
    d["offer"].update(platform="prizepicks", platform_label="PrizePicks", offer_id="9900001", line=r["offer"]["line"] + 4)
    d["scout"].update(grade="B", units=0.5, side="over", p_side=0.571, p_over=0.571, p_under=None)
    d["player"].update(name="zzdemon", key="zzdemon")
    records.append(d)


@pytest.mark.parametrize("tool", ["matches", "slate"])
def test_a_demon_never_has_a_letter_or_a_stake(member, tool):
    p = member("/#/tools")
    _board(p, _demon)
    p.goto(p.url.split("#")[0] + "#/tools?v3=" + tool)
    p.reload()
    p.wait_for_function("()=>window.ScoutV3&&Object.values(ScoutV3.boardRecs()).some(r=>r.player.name==='zzdemon')", timeout=30000)
    line = p.evaluate("()=>String(Object.values(ScoutV3.boardRecs()).find(r=>r.player.name==='zzdemon').offer.line)")
    if tool == "matches":
        p.fill("#c2-find", "zzdemon")
        p.wait_for_function("()=>/(^|\\D)1 line/.test([...document.querySelectorAll('.c2-game')].map(e=>e.innerText).join('|'))")
        p.locator(".c2-game").first.click()
        t = p.locator(".c2-props button[data-id='cs2|prizepicks|9900001']")
    else:
        p.fill("#c2-text", f"zzdemon {line} K demon")
        p.locator("[data-c2=slate-go]").click()
        t = p.locator(".c2-pick").first
    t.wait_for()
    x = t.inner_text()
    assert "demon" in x and "57.1%" in x and "Lean Over" in x and not re.search(r"\dU\b|Stake", x) and t.locator(".c2-chip").count() == 0, x
    assert not re.search(r"\bB\b", x), x
    if tool == "matches":
        for want, n in (("u", 0), ("B", 0), ("55", 1)):                          # not among the staked or the lettered lines
            if not p.locator("[data-c2-set='r.g']").is_visible():
                p.locator("[data-c2=filters]").click()
            p.locator("[data-c2-set='r.g']").select_option(want)
            p.wait_for_function("n=>document.querySelectorAll('.c2-game').length===n", arg=n)
    assert not p.errors, p.errors


def test_back_returns_to_the_same_place_in_the_slate(member):
    p = member("/#/tools?v3=matches")
    first(p)
    names = p.evaluate("()=>Object.values(ScoutV3.boardRecs()).filter(r=>r.sport==='cs2'&&r.scout.side&&(r.market.line_type||'standard')==='standard').slice(0,14).map(r=>r.player.name+' '+r.offer.line+(r.market.stat==='hs'?' hs':' K')).join('\\n')")
    p.locator(".c2-tabs a", has_text="Slate").click()
    at = "()=>document.getElementById('hub-center').scrollTop"
    p.fill("#c2-text", names + "\naaa 21.5\nbbb 22.5\nccc 23.5\nddd 24.5\neee 25.5")
    p.locator("[data-c2=slate-go]").click()
    p.wait_for_function("()=>document.querySelectorAll('.c2-pick').length>=6", timeout=30000)
    p.wait_for_timeout(600)
    p.evaluate("()=>{const c=document.getElementById('hub-center');c.scrollTop=c.scrollHeight}")
    p.wait_for_timeout(300)
    was = p.evaluate(at)
    p.locator("[data-c2=slate-open]").last.click()
    p.wait_for_function("()=>/Prop grader/.test(document.querySelector('.c2-head h1').textContent)")
    p.wait_for_function("()=>document.getElementById('hub-center').scrollTop<5")   # a tap opens a tool from its top
    p.go_back()
    p.wait_for_selector(".c2-pick")
    p.wait_for_function("y=>Math.abs(document.getElementById('hub-center').scrollTop-y)<40", arg=was, timeout=8000)
    assert was > 150 and not p.errors, (was, p.errors)


def test_match_lines_are_ticked_for_compare_where_they_stand(member):
    p = member("/#/tools?v3=matches")
    r = first(p)
    p.fill("#c2-find", r["name"])
    p.locator(".c2-game").first.click()
    t = p.locator(f".c2-tick[data-k='{r['key']}']")
    box = t.bounding_box()
    assert box["width"] >= 43.5 and box["height"] >= 43.5
    t.click()
    p.wait_for_selector("#c2-tray table")
    assert t.get_attribute("aria-pressed") == "true" and r["name"] in p.locator("#c2-tray").inner_text() and r["p"] in p.locator("#c2-tray").inner_text()
    p.locator("[data-c2=untray]").click()
    p.wait_for_function("()=>!document.querySelector('#c2-tray table')")
    assert t.get_attribute("aria-pressed") == "false" and not p.errors


def test_a_view_is_saved_by_name_and_the_old_ones_come_along(member):
    p = member("/#/tools")
    p.evaluate("()=>localStorage.setItem('cs2s_views',JSON.stringify([{n:'Old hs',v:{bk:'prizepicks',p:'hs',sc:'12',sd:'Less',c:'0.55',s:'p',k:['bump'],q:''}}]))")
    p.goto(p.url.split("#")[0] + "#/tools?v3=matches")
    p.reload()
    first(p)
    p.locator("[data-c2=filters]").click()
    p.locator("[data-c2=v-use]", has_text="Old hs").click()
    v = p.evaluate("()=>[...document.querySelectorAll('#v3-tool-section [data-c2-set]')].map(e=>e.dataset.c2Set+'='+e.value)")
    for x in ("r.bk=prizepicks", "r.t=hs", "r.m=12", "r.sd=under", "r.g=55", "r.x=moved", "r.o=chance"):
        assert x in v, (x, v)
    p.locator("[data-c2-set='r.x']").select_option("differ")
    p.locator("[data-c2=v-name]").click()
    p.fill("#c2-view", "Gaps")
    p.locator("#c2-view").press("Enter")
    p.reload()
    first(p)
    p.locator("[data-c2=filters]").click()
    assert p.locator("[data-c2=v-use]").all_inner_texts() == ["Gaps", "Old hs"] and p.locator("[data-c2=v-use][aria-pressed=true]").inner_text() == "Gaps"
    p.locator("[data-c2=v-drop]").first.click()
    assert p.locator("[data-c2=v-use]").all_inner_texts() == ["Old hs"] and not p.errors


def test_lines_new_in_the_last_hour(member):
    from datetime import datetime, timedelta, timezone
    now = datetime.now(timezone.utc)

    def fresh(records):
        s = [r for r in records if r["scout"].get("side")]
        for r in records:
            r["offer"].pop("new_at", None)
        s[0]["offer"]["new_at"] = (now - timedelta(minutes=20)).isoformat(timespec="seconds")
        s[1]["offer"]["new_at"] = (now - timedelta(minutes=70)).isoformat(timespec="seconds")
    p = member("/#/tools")
    _board(p, fresh)
    p.goto(p.url.split("#")[0] + "#/tools?v3=matches&x=new")
    p.reload()
    p.locator(".c2-game").first.click(timeout=30000)
    assert p.locator(".c2-game").count() == 1 and p.locator(".c2-props .c2-tick").count() == 1 and not p.errors
