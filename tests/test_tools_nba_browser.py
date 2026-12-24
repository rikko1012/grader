"""tools-new-1224: every function of the old NBA / NFL Sheets, Compare, with / without and player pages, in the sections that replace them. Real
answers of Dec 24 2026, cut down (data/tools_nba/nba.json.gz), behind the real server and its own /me; the page's clock stands at their time."""
import copy
import gzip
import hashlib
import json
import re
from datetime import datetime, timezone
from pathlib import Path
from urllib.parse import parse_qs, quote, urlsplit

import pytest

from tests.test_upgrade_browser import browser, context, env, no_h_scroll  # noqa: F401 (fixtures)

PHONE, SMALL, DESK = {"width": 402, "height": 778}, {"width": 320, "height": 568}, {"width": 1440, "height": 900}
NOW = datetime(2026, 12, 24, 6, 8, tzinfo=timezone.utc)
REAL = json.loads(gzip.decompress((Path(__file__).parent / "data" / "tools_nba" / "nba.json.gz").read_bytes()))
PID = REAL["player"]["player_id"]
PLAYER = f"/#/tools?v3=player&id={PID}&lg=nba&stat=points"
CLOCK = "(()=>{const D=Date,off=%d-D.now();class X extends D{constructor(...a){a.length?super(...a):super(D.now()+off+(window.__skew||0))}static now(){return D.now()+off+(window.__skew||0)}}window.Date=X})()" % int(NOW.timestamp() * 1000)


class Api:
    """the sports service and the board; mode[name] = a status, 'gone' (no connection) or 'hang' instead of the answer"""

    def __init__(self):
        self.mode, self.hits, self.docs = {}, [], copy.deepcopy(REAL)

    def name(self, u):
        q = parse_qs(u.query)
        last = u.path.rsplit("/", 1)[-1]
        if u.path == "/api/upgrade/board":
            return "hub" if q.get("sport") == ["nba"] else None
        return {"sheets": q.get("sheet", [""])[0], "board": q.get("part", [""])[0], "check": "check"}.get(last, last)

    def handle(self, route):
        u = urlsplit(route.request.url)
        n = self.name(u)
        if n is None:
            return route.fallback()
        self.hits.append(n)
        mode = self.mode.get(n)
        if callable(mode):
            mode = mode()
        if mode == "gone":
            return route.abort()
        if mode == "hang":
            return None
        if isinstance(mode, int):
            return route.fulfill(status=mode, json={"error": "snapshot_not_ready" if mode == 503 else "no"})
        if n == "token":
            return route.fulfill(json={"token": f"t{len(self.hits)}", "exp": NOW.timestamp() + 900, "ttl_s": 900, "api_base": ""})
        if n == "check":
            its = [x.split("~") for x in parse_qs(u.query)["items"][0].split(",")]
            return route.fulfill(json={"checked_at": "2026-12-24T06:07:00Z", "items": [{"p": p, "o": o, "l": float(ln), "status": "ok"} for p, o, ln in its]})
        if n in ("player", "history") and parse_qs(u.query)["id"] != [PID]:
            return route.fulfill(status=404, json={"error": "not found"})
        return route.fulfill(json=self.docs[n]) if n in self.docs else route.fulfill(status=404, json={"error": "not found"})


@pytest.fixture
def go(browser, env, monkeypatch):
    monkeypatch.setenv("SCOUT_UI_V3", "1")
    monkeypatch.setenv("SCOUT_TOOLS_NEW", "1")
    made = []

    def open_(path="/#/tools?v3=sheets&lg=nba", size=PHONE, mode=None, theme="dark"):
        c = context(browser, env, size)
        c.add_init_script(CLOCK + f";try{{localStorage.setItem('scout-theme','{theme}');localStorage.setItem('scout-tour-v1','seen')}}catch(e){{}}")
        a = Api()
        a.mode.update(mode or {})
        c.route("**/api/sports/**", a.handle)
        c.route("**/api/upgrade/board?*", a.handle)
        p = c.new_page()
        p.set_default_timeout(20000)
        p.errors, p.api = [], a
        p.on("pageerror", lambda e: p.errors.append(str(e)))
        p.goto(env.url + path)
        made.append((c, p))
        return p
    yield open_
    errors = [e for _, p in made for e in p.errors]
    for c, _ in made:
        c.close()
    assert not errors, errors


def rows(p):
    p.wait_for_selector(".vt-sheet tbody th[scope=row]")
    p.wait_for_function("!document.querySelector('.vt-sheet .vt-wait')")
    return p.locator(".vt-sheet tbody tr")


def names(p):
    return p.locator(".vt-sheet .vt-who b").all_inner_texts()


def filters(p):
    b = p.locator(".vt-fbtn")
    if b.is_visible() and b.get_attribute("aria-expanded") != "true":
        b.click()


def pick(p, key, value):
    filters(p)
    p.locator(f".vt-filters [data-key={key}]").select_option(value)


# ------------------------------------------------------------------------------------------------ Sheets
@pytest.mark.parametrize("size", [PHONE, SMALL, DESK], ids=["402", "320", "1440"])
def test_sheets_show_the_board_s_own_picks(go, size):
    p = go("/#/tools?v3=sheets&lg=nba&sheet=underdog", size)
    n = rows(p).count()
    assert n == p.evaluate("SportsSheets.buildRows(%s).length" % json.dumps(REAL["underdog"]))
    rec = {(r["player"]["name"], r["market"]["stat"], r["offer"]["line"]): r for r in REAL["hub"]["records"] if r["offer"]["platform"] == "underdog" and r["offer"]["offer_id"].startswith("s-")}
    letters = [r for r in rec.values() if r["scout"].get("grade") in ("A", "B", "C", "D")]
    assert p.locator(".vt-sheet .vt-l").count() == len(letters) > 1
    for r in letters:
        s, cells = r["scout"], p.locator(".vt-sheet tr", has=p.locator(".vt-l")).all_inner_texts()
        assert any(r["player"]["name"] in t and s["grade"] in t.split() and f"{100 * s['p_over']:.1f}%" in t and f"{s['units']}U" in t for t in cells), (r["player"]["name"], cells)
    assert "Lean Over" in p.locator(".vt-sheet").inner_text() or "Lean Under" in p.locator(".vt-sheet").inner_text()
    no_h_scroll(p)
    small = p.evaluate("""[...document.querySelectorAll('#v3-tool-section :is(button,a,select,input:not([type=checkbox]))')].filter(e => e.offsetParent && e.getBoundingClientRect().height < 43.5).map(e => e.outerHTML.slice(0, 90))""")
    tiny = p.evaluate("""[...document.querySelectorAll('#v3-tool-section *')].filter(e => e.offsetParent && [...e.childNodes].some(n => n.nodeType === 3 && n.data.trim()) && parseFloat(getComputedStyle(e).fontSize) < 11).map(e => e.outerHTML.slice(0, 90))""")
    assert small == [] and tiny == []


def test_goblins_and_demons_never_carry_a_letter_or_a_stake(go):
    p = go()
    rows(p)
    pick(p, "variant", "goblin")
    assert rows(p).count() > 0
    assert p.locator(".vt-sheet .vt-l").count() == 0 and not re.search(r"\d(\.\d)?U\b|Lean ", p.locator(".vt-sheet .c-pick").all_inner_texts().__str__())
    assert p.locator(".vt-sheet .vt-cmp").count() == 0                                       # the old page's rule: these are never compared
    pick(p, "variant", "demon")
    assert p.locator(".vt-sheet .vt-l").count() == 0


@pytest.mark.parametrize("kind", ["goblin", "demon", "alternate"])
def test_no_other_line_carries_a_letter_even_if_an_answer_has_one(go, kind):
    """The services' own answers put a letter on some goblins, and here the board does too: neither the player page nor Compare shows it."""
    m = next(x for x in REAL["player"]["markets"] if x["stat"] == "points" and x["scope"] == "full_game")
    q = next(x for x in m["quotes"] + m["alternates"] if x["variant"] == kind)
    p = go("/#/tools", DESK)
    p.wait_for_selector("#hub-tools-body .h-tool-grid")
    rec = copy.deepcopy(next(r for r in REAL["hub"]["records"] if r["scout"].get("grade") == "B" and r["offer"]["offer_id"].startswith("s-")))
    rec["player"].update(id=PID, name="Jalen Brunson")
    rec["market"].update(stat="points", line_type=kind)
    rec["offer"].update(platform=q["platform"], line=q["line"], offer_id="s-" + hashlib.sha256(f"{q['platform']}|{q['offer_id']}".encode()).hexdigest()[:24])
    p.api.docs["hub"]["records"].append(rec)
    p.goto(p.url.split("#")[0] + PLAYER[1:] + "&q=" + quote(q["record_id"], safe=""))
    p.reload()
    p.wait_for_selector(".vt-block")
    p.wait_for_function("!document.querySelector('.vt-block .vt-wait')")
    block = p.locator(".vt-block").inner_text()
    assert f"{q['line']:g} Points" in block, block
    assert p.locator(".vt-block .vt-l").count() == 0 and not re.search(r"Stake|\dU\b|Lean ", block), block
    p.evaluate("([k, o, l, r, id, e]) => SportsCompare.save('nba', [{p: k, o, l, r, k: null, pid: id, n: 'Jalen Brunson', st: 'points', e}])",
               [q["platform"], q["offer_id"], q["line"], q["record_id"], PID, m["event_id"]])
    p.goto(p.url.split("#")[0] + "#/tools?v3=compare&lg=nba")
    p.reload()
    p.wait_for_selector(".vt-compare .vt-body > *", state="attached")
    p.wait_for_timeout(2500)
    t = p.locator(".vt-compare").inner_text()
    assert p.locator(".vt-compare .vt-l").count() == 0 and not re.search(r"Stake \d|Lean ", t), t


def test_filters_search_order_and_reset_are_kept(go, env):
    p = go(size=DESK)
    full = rows(p).count()
    assert p.locator(".vt-filters [data-vt=reset]").is_disabled()
    pick(p, "stat", "points")
    some = rows(p).count()
    assert 0 < some < full and f"{some} of {full} lines" in p.locator(".vt-count").inner_text()
    p.locator("#vt-q").fill("zzzz")
    assert "No lines match these filters." in p.locator(".vt-empty").inner_text()
    p.locator("#vt-q").fill("brunson")
    assert set(names(p)) == {"Jalen Brunson"}
    pick(p, "lean", "lean")
    pick(p, "lean", "any")
    p.locator(".vt-filters [data-key=gap]").check()
    p.locator(".vt-filters [data-key=gap]").uncheck()
    p.locator("[data-sort=line]").click()
    assert p.locator("th.c-line").get_attribute("aria-sort") == "descending"
    down = p.locator("td.c-line b").all_inner_texts()
    p.locator("[data-sort=line]").click()
    assert p.locator("td.c-line b").all_inner_texts() == down[::-1] or sorted(map(float, down)) == [float(x) for x in p.locator("td.c-line b").all_inner_texts()]
    p.reload()
    assert set(names(p) if rows(p).count() else []) == {"Jalen Brunson"} and p.locator("#vt-q").input_value() == "brunson"
    p.locator(".vt-filters [data-vt=reset]").click()
    assert rows(p).count() == full and p.locator("#vt-q").input_value() == ""


def test_most_consistent_and_the_three_sheets(go):
    p = go()
    rows(p)
    p.locator(".vt-tabs a", has_text="Most consistent").click()
    p.wait_for_selector(".vt-last")
    assert "sheet=consistent" in p.url and rows(p).count() > 0
    before = rows(p).count()
    pick(p, "min", "0")
    assert rows(p).count() > before
    pick(p, "dir_", "under")
    assert set(p.locator(".vt-sheet tbody .vt-side").all_inner_texts()) == {"Under"}
    p.locator(".vt-filters [data-key=l20]").check()
    assert "What each column counts" in p.locator(".vt-body").inner_text()
    p.locator(".vt-tabs a", has_text="PrizePicks").click()
    p.wait_for_selector(".c-pick")
    assert "sheet=prizepicks" in p.url


def test_a_pick_opens_its_card_and_a_name_its_page(go):
    p = go(size=DESK)
    rows(p)
    p.locator(".vt-sheet .vt-open").first.click()
    p.wait_for_selector("#hub-card:not([hidden]) #hub-detail")
    assert "v3=sheets" in p.url
    p.keyboard.press("Escape")
    p.locator("#vt-q").fill("brunson")
    p.locator(".vt-sheet .vt-who").first.click()
    p.wait_for_selector(".vt-id h1")
    assert "v3=player" in p.url and p.locator(".vt-id h1").inner_text() == "Jalen Brunson"
    p.locator("[data-vt=back]").click()
    rows(p)
    assert "v3=sheets" in p.url and p.locator("#vt-q").input_value() == "brunson"


# ------------------------------------------------------------------------------------------------ what can go wrong
def test_a_placeholder_then_a_sentence_and_another_try(go):
    p = go(mode={"prizepicks": 503})
    p.wait_for_selector("#v3-tool-section [data-tool=sheets] .vt-body button")
    assert "still being built" in p.locator(".vt-body").inner_text()
    p.api.mode.clear()
    p.locator(".vt-body button").first.click()
    assert rows(p).count() > 0
    p2 = go(mode={"prizepicks": "hang"})
    p2.wait_for_selector("[data-tool=sheets] .vt-body .sc-skel")
    assert p2.locator(".vt-tabs a").count() == 3


def test_a_failed_read_keeps_the_last_answer(go):
    p = go()
    full = rows(p).count()
    p.api.mode["prizepicks"] = "gone"
    p.evaluate("document.querySelector('[data-tool=sheets]').vtDo.again()")
    p.wait_for_selector("text=The update did not load.")
    assert rows(p).count() == full
    p.api.mode.clear()
    p.locator("[data-vt=again]").first.click()
    p.wait_for_selector("text=The update did not load.", state="detached")


def test_one_refusal_never_says_the_session_ended(go):
    turn = iter([401])
    p = go(mode={"prizepicks": lambda: next(turn, None)})
    assert rows(p).count() > 0 and p.api.hits.count("token") == 2
    q = go(mode={"prizepicks": 401})
    q.wait_for_selector(".vt-body button, .vt-body .vt-say")
    assert "session" not in q.locator(".vt-body").inner_text()


def test_without_the_board_the_sheet_stands_and_says_so(go):
    p = go(mode={"hub": 500})
    p.wait_for_selector("text=The grades did not load.")
    assert rows(p).count() > 0 and p.locator(".vt-sheet .vt-l").count() == 0


# ------------------------------------------------------------------------------------------------ Compare
@pytest.mark.parametrize("size", [PHONE, DESK], ids=["402", "1440"])
def test_compare_holds_six_and_takes_back_what_it_dropped(go, size):
    p = go("/#/tools?v3=sheets&lg=nba&sheet=underdog", size)
    rows(p)
    n = p.locator(".vt-sheet .vt-cmp").count()
    assert n >= 7
    for i in range(7):
        p.locator(".vt-sheet .vt-cmp").nth(i).click()
    assert p.locator(".vt-sheet .vt-cmp[aria-pressed=true]").count() == 6                    # the seventh is refused with a word
    p.locator(".vt-cmplink").click()
    p.wait_for_selector(".vt-side6")
    heads = p.locator(".vt-side6 tbody th").all_inner_texts()
    for w in ("Pick", "Chance", "vs books", "Over", "Under", "Push", "Books", "Projection", "Last 10", "Last 5", "Confidence", "Game", "Checked", "Rank"):
        assert w in heads, w
    body = p.locator(".vt-compare").inner_text()
    assert "etter line" in body and "Same game" in body and "The same prop on other books" in body and "Best line" in body
    assert p.locator(".vt-side6 [data-hub=slip-card]").count() > 0
    p.locator(".vt-x").first.click()
    p.wait_for_selector("[data-vt=undo]")
    assert p.locator(".vt-x").count() == 5
    p.locator("[data-vt=undo]").click()
    p.wait_for_function("document.querySelectorAll('.vt-x').length === 6")
    no_h_scroll(p)
    p.locator("[data-vt=clear]").click()
    p.wait_for_selector("text=Nothing to compare yet")
    p.locator("[data-vt=undo]").click()
    p.wait_for_selector(".vt-side6")


def test_a_comparison_is_shared_saved_and_says_what_changed(go, env):
    p = go(size=DESK)
    pick(p, "variant", "standard") if rows(p).count() else None
    for i in range(2):
        p.locator(".vt-sheet .vt-cmp").nth(i).click()
    p.locator(".vt-cmplink").click()
    p.wait_for_selector(".vt-side6")
    p.locator("[data-vt=share]").click()
    link = p.locator(".vt-url input").input_value()
    assert "v3=compare" in link and "c=" in link
    q = go(link.split(env.url)[1], DESK)
    q.wait_for_selector(".vt-side6")
    assert "2 of 2 props are still open" in q.locator(".vt-shared").inner_text()
    q.locator("[data-vt=keep]").click()
    q.wait_for_selector(".vt-x")
    assert q.locator(".vt-x").count() == 2 and "c=" not in q.url
    q.evaluate("(()=>{const k='scout.sports.compare.v1',d=JSON.parse(localStorage[k]);JSON.stringify(d);const l=SportsCompare.list('nba');l[0].l+=1;l[1].o='pp:1';SportsCompare.save('nba',l)})()")
    q.reload()
    q.wait_for_selector("text=Changed since you added them")
    t = q.locator(".vt-list").inner_text()
    assert "The line moved from" in t and "The line has left the board." in t
    q.locator("[data-vt=use]").click()
    q.wait_for_selector(".vt-side6")


def test_with_and_without_a_teammate_in_compare(go):
    p = go(size=DESK)
    rows(p)
    p.locator("#vt-q").fill("brunson")
    p.locator(".vt-sheet .vt-cmp").first.click()
    p.locator(".vt-cmplink").click()
    p.wait_for_selector(".vt-wo summary")
    assert "without" not in p.api.hits                                                       # read when it is opened, not before
    p.locator(".vt-wo summary").first.click()
    p.wait_for_selector(".vt-two")
    assert "All other games" in p.locator(".vt-two").inner_text()


# ------------------------------------------------------------------------------------------------ the player page
@pytest.mark.parametrize("size", [PHONE, SMALL, DESK], ids=["402", "320", "1440"])
def test_the_player_page_has_every_part_of_the_old_one(go, size):
    p = go(PLAYER, size)
    p.wait_for_selector(".vt-hist .vt-b1")
    p.wait_for_function("!document.querySelector('.vt-block .vt-wait')")
    head = p.locator(".vt-body").inner_text()
    for w in ("Jalen Brunson", "New York Knicks", "San Antonio Spurs", "All props in this game", "Points", "Rebounds", "Assists", "PrizePicks", "Underdog", "Over", "Under", "Projection", "Usually", "Books:", "the books on this side", "Compare",
              "Last 5", "Last 10", "Last 20", "Season", "Average", "Middle", "Low to high", "Spread", "Games as a table", "Home, away and other splits", "With and without a teammate", "Matchup", "Minutes and role",
              "Injury report since this projection", "Every book on this prop", "Chances at other lines", "What the projection uses", "Every factor for Points", "Where the numbers come from"):
        assert w in head, w
    assert "without" not in p.api.hits and "features" not in p.api.hits
    p.evaluate("document.querySelectorAll('.vt-c2 details').forEach(d => { d.open = true; })")
    p.wait_for_selector(".vt-two")
    p.wait_for_selector("text=In the projection")
    p.evaluate("document.querySelectorAll('.vt-c2 details').forEach(d => { d.open = true; })")
    deep = p.locator(".vt-c2").inner_text()
    for w in ("Minutes, last", "Teammates on the injury report", "defense against this position", "Past games against", "Projection made", "Counted", "Read from the projection alone", "How the number is made", "Games held", "Record numbers",
              "Regular season", "Home", "Away", "more numbers for this game"):
        assert w in deep, w
    assert "—" not in deep + head
    assert re.findall(r".*\b(?:his|he|proxy|not validated|not yet)\b.*", deep) == []
    no_h_scroll(p)


def test_the_line_the_window_and_the_stat_can_be_changed(go):
    p = go(PLAYER, DESK)
    p.wait_for_selector(".vt-hist .vt-b1")
    assert p.locator(".vt-hist .vt-b1").count() == 10
    p.locator("[data-n='5']").click()
    assert p.locator(".vt-hist .vt-b1").count() == 5
    p.locator("[data-n=season]").click()
    assert p.locator(".vt-hist .vt-b1").count() > 20
    p.locator("[data-key=range]").evaluate("e => { e.value = 7; e.dispatchEvent(new Event('input', {bubbles: true})); e.dispatchEvent(new Event('change', {bubbles: true})); }")
    assert p.locator(".vt-hist .vt-b1").count() == 7
    p.locator(".vt-hist [data-key=line]").fill("10.5")
    p.locator(".vt-hist [data-key=line]").press("Enter")
    p.wait_for_selector("[data-vt=ownoff]")
    assert "at 10.5" in p.locator(".vt-sum").inner_text()
    p.locator("[data-vt=ownoff]").click()
    assert "at 25.5" in p.locator(".vt-sum").inner_text()
    p.locator("[data-d=dist] summary").first.click()
    p.locator("[data-vt=ladder]").first.click()
    p.wait_for_selector("[data-vt=ownoff]")
    p.locator(".vt-stats button", has_text="Rebounds").first.click()
    p.wait_for_function("document.querySelector('.vt-hist h3').textContent.includes('Rebounds')")
    assert "stat=rebounds" in p.url and p.locator("[data-vt=ownoff]").count() == 0
    p.locator(".vt-strip button").nth(1).click()
    assert "q=" in p.url and p.locator(".vt-strip button").nth(1).get_attribute("aria-pressed") == "true"
    p.reload()
    p.wait_for_selector(".vt-hist h3")
    assert "Rebounds" in p.locator(".vt-hist h3").inner_text()


def test_a_player_without_lines_and_a_history_that_does_not_load(go):
    p = go("/#/tools?v3=player&id=nba:player:espn:1&lg=nba")
    p.wait_for_selector("text=This player has no open lines")
    q = go(PLAYER, mode={"history": 500})
    q.wait_for_selector("text=Game history did not load.")
    assert q.locator(".vt-block").count() == 1


# ------------------------------------------------------------------------------------------------ the way in and out
@pytest.mark.parametrize("path, own", [("/#/tools?v3=sheets&lg=nba", ["prizepicks"]), ("/#/tools?v3=compare&lg=nba", []), (PLAYER, ["history", "player"])])
def test_a_page_reads_its_own_answers_once_and_one_board(go, path, own):
    p = go(path)
    p.wait_for_selector("[data-tool] .vt-body > *", state="attached")
    p.wait_for_timeout(4000)
    hits = [h for h in p.api.hits if h != "token"]
    assert sorted(h for h in hits if h != "hub") == own and hits.count("hub") == 1 and p.api.hits.count("token") <= 1, p.api.hits


def test_from_a_card_to_the_player_page_and_back(go):
    p = go("/#/board?sport=nba", DESK)
    p.wait_for_selector("#hub-rows tr.h-row")
    p.evaluate("window.__same = 1")
    p.locator("#hub-rows tr.h-row").first.click()
    p.wait_for_selector("#hub-tab-stats", state="attached")
    p.evaluate("document.querySelector('#hub-tab-stats').click()")
    p.locator(".h-full-research a").first.click()
    p.wait_for_selector(".vt-id h1")
    assert "v3=player" in p.url and p.evaluate("window.__same") == 1
    p.locator("[data-vt=back]").click()
    p.wait_for_selector("#hub-board-section:not([hidden])")
    assert "#/board" in p.url and p.locator("#v3-tool-section").is_hidden() and p.evaluate("window.__same") == 1
    p.wait_for_selector("#hub-card:not([hidden]) .h-full-research a")                        # the card the member came from


def test_more_and_tools_lead_there_without_leaving_the_page(go):
    p = go("/#/tools")
    p.wait_for_selector("#hub-tools-body .h-tool-grid")
    p.evaluate("window.__same = 1")
    p.locator("#hub-tools-body a", has_text="NBA sheets").click()
    rows(p)
    assert p.locator("#hub-tools-body").is_hidden()
    p.locator("[data-v3=more]:visible").first.click()
    p.locator("#sc-v3-more").get_by_text("Compare props").click()
    p.wait_for_selector("text=Nothing to compare yet")
    p.go_back()
    rows(p)
    p.go_back()
    p.wait_for_selector("#hub-tools-body .h-tool-grid", state="visible")
    assert p.locator("#v3-tool-section").is_hidden() and p.evaluate("window.__same") == 1
    p.locator(".sc-v3-tabs [data-v3-nav=board]").click()
    p.wait_for_selector("#hub-board-section:not([hidden])")


@pytest.mark.parametrize("old, new", [("sheets?lg=nba", "v3=sheets&lg=nba"), ("sheets/consistent?lg=nba", "v3=sheets&sheet=consistent&lg=nba"), ("compare?lg=nba", "v3=compare&lg=nba"),
                                      (f"player/{PID}?lg=nba&stat=points", f"v3=player&id={PID}&lg=nba&stat=points")])
def test_an_old_address_opens_the_new_page(go, old, new):
    p = go("/sports?view=classic#/" + old)
    p.wait_for_selector("#v3-tool-section:not([hidden]) .vt-body")
    assert new in p.url and "/sports" not in p.url, p.url


def test_the_switch_brings_the_old_links_back(go, monkeypatch):
    monkeypatch.setenv("SCOUT_TOOLS_NEW", "0")
    p = go("/#/tools")
    p.wait_for_selector("#hub-tools-body .h-tool-grid")
    assert p.locator("#hub-tools-body a[href='/sports?view=classic#/sheets?lg=nba']").count() == 1 and p.locator("a[href*='v3=sheets'], a[href*='v3=compare']").count() == 0
    p.locator("[data-v3=more]:visible").first.click()
    more = p.locator("#sc-v3-more").inner_text()
    assert "Sheets" not in more and "Compare props" not in more


# ------------------------------------------------------------------------------------------------ a page left open (findings of the two reviews)
def _later(p, minutes):
    p.evaluate("m => { window.__skew = (window.__skew || 0) + m * 60000 }", minutes)


def _tab(p, v3):
    """to another place and back with the phone's own Back"""
    p.evaluate("h=>{const a=document.createElement('a');a.href=h;document.getElementById('u-hub').append(a);a.click();a.remove()}", v3)


TOOLS = {"sheets": ("/#/tools?v3=sheets&lg=nba", ".vt-sheet tbody th", "prizepicks"), "compare": ("/#/tools?v3=compare&lg=nba", ".vt-side6", "primary"), "player": (PLAYER, ".vt-block", "player")}


@pytest.mark.parametrize("tool", list(TOOLS))
def test_a_tool_left_open_reads_again_when_the_member_comes_back(go, tool):
    path, seen, own = TOOLS[tool]
    p = go()
    rows(p)
    p.locator("#vt-q").fill("brunson")
    p.locator(".vt-sheet .vt-cmp").first.click()
    p.locator("#vt-q").fill("")
    if tool != "sheets":
        _tab(p, path)
    p.wait_for_selector(seen)
    p.wait_for_function("!document.querySelector('[data-tool]:not([hidden]) .vt-wait')")
    n = p.api.hits.count(own)
    assert n >= 1
    p.evaluate("document.dispatchEvent(new Event('visibilitychange'))")
    p.wait_for_timeout(1200)
    assert p.api.hits.count(own) == n                                                        # a moment later: nothing is asked again
    _later(p, 6)
    p.evaluate("document.dispatchEvent(new Event('visibilitychange'))")                      # back in the app
    p.wait_for_timeout(2500)
    assert p.api.hits.count(own) == n + 1, p.api.hits
    _tab(p, "/#/tools?v3=grader")
    p.wait_for_selector("#c2-player:visible")
    _later(p, 6)
    p.go_back()                                                                              # back from another tool
    p.wait_for_selector(seen)
    p.wait_for_timeout(2500)
    assert p.api.hits.count(own) == n + 2, p.api.hits


def test_a_failed_second_read_keeps_the_sheet_and_the_scroll(go):
    p = go()
    full = rows(p).count()
    p.locator("#vt-q").fill("a")
    some = rows(p).count()
    p.evaluate("document.getElementById('hub-center').scrollTop = 400")
    was = p.evaluate("document.getElementById('hub-center').scrollTop")
    p.api.mode["prizepicks"] = 500
    _later(p, 6)
    p.evaluate("document.dispatchEvent(new Event('visibilitychange'))")
    p.wait_for_selector("text=The update did not load.")
    assert 0 < some <= full and rows(p).count() == some and p.locator("#vt-q").input_value() == "a"
    assert was > 100 and abs(p.evaluate("document.getElementById('hub-center').scrollTop") - was) < 80


def test_a_started_game_leaves_the_sheet(go):
    p = go()
    assert rows(p).count() > 0
    _later(p, 60 * 24 * 9)
    p.api.mode["prizepicks"] = 500                                                           # nothing new comes: the clock alone takes them off
    p.evaluate("document.dispatchEvent(new Event('visibilitychange'))")
    p.wait_for_function("document.querySelectorAll('.vt-sheet tbody th[scope=row]').length === 0")


def test_the_letters_follow_the_board_without_another_read_of_the_sheet(go):
    p = go("/#/tools?v3=sheets&lg=nba&sheet=underdog")
    rows(p)
    was, n = p.locator(".vt-sheet .vt-l").count(), p.api.hits.count("underdog")
    assert was > 0
    for r in p.api.docs["hub"]["records"]:
        if r["scout"].get("grade") in ("A", "B", "C", "D"):
            r["scout"].update(grade="Lean", units=0.5)
    _later(p, 3)
    p.evaluate("GraderBoard.load('nba')")
    p.wait_for_function("document.querySelectorAll('.vt-sheet .vt-l').length === 0")
    assert p.api.hits.count("underdog") == n


def test_a_read_that_never_answers_ends_with_another_try(go):
    p = go(mode={"prizepicks": "hang"})
    p.wait_for_selector("[data-tool=sheets] .vt-body .sc-skel")
    p.wait_for_selector("[data-tool=sheets] .vt-body button", timeout=25000)
    p.api.mode.clear()
    p.locator("[data-tool=sheets] .vt-body button").first.click()
    assert rows(p).count() > 0


def test_a_sportsbook_line_keeps_its_pick_in_compare(go):
    p = go(PLAYER, DESK)
    p.wait_for_selector(".vt-block")
    p.locator(".vt-strip button", has_text="FanDuel").first.click()
    p.wait_for_function("/FanDuel/.test(document.querySelector('.vt-block').innerText) && !document.querySelector('.vt-block .vt-wait')")
    block = p.locator(".vt-block").inner_text()
    assert "Lean Under" in block and "50.2%" in block
    p.locator(".vt-block .vt-cmp").click()
    _tab(p, "/#/tools?v3=compare&lg=nba")
    p.wait_for_selector(".vt-side6")
    p.wait_for_function("!document.querySelector('.vt-side6 .vt-wait')")
    t = p.locator(".vt-side6").inner_text()
    assert "FanDuel" in t and "Lean Under" in t and "50.2%" in t and "49.8%" in t, t


def test_webkit_fits_the_filters_and_the_pick_at_320(env, monkeypatch):
    """Safari's engine lets a long choice of a select push the page sideways; and the pick has to stand beside the line, nothing to slide first."""
    from playwright.sync_api import sync_playwright
    monkeypatch.setenv("SCOUT_UI_V3", "1")
    with sync_playwright() as pw:
        b = pw.webkit.launch()
        try:
            c = context(b, env, SMALL)
            c.add_init_script(CLOCK)
            a = Api()
            c.route("**/api/sports/**", a.handle)
            c.route("**/api/upgrade/board?*", a.handle)
            p = c.new_page()
            p.goto(env.url + "/#/tools?v3=sheets&lg=nba&sheet=underdog")
            rows(p)
            edge = p.evaluate("Math.max(...[...document.querySelectorAll('.vt-sheet tbody .c-pick')].flatMap(e => [...e.querySelectorAll('.vt-l,.vt-side,small')]).filter(e => e.offsetParent).map(e => e.getBoundingClientRect().right))")
            filters(p)
            over = p.evaluate("(()=>{const c=document.getElementById('hub-center');return Math.max(c.scrollWidth-c.clientWidth,document.documentElement.scrollWidth-innerWidth)})()")
        finally:
            b.close()
    assert over <= 1 and 0 < edge <= 309, (over, edge)
