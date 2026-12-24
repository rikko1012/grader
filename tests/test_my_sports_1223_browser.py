"""my-sports-1223 (owner 2026-12-23: "make sure that they can choose what sports they want to see first instead of having to keep swiping
left on a cluttered space to get to a sport"): web/upgrade-hub.js H.my, web/v3/my-sports.js, server.MY_SPORTS_HEAD. The real Handler over
the local fixture, on the owner's phone size; nothing leaves this computer. MY_SHOTS=<folder> keeps pictures."""
import json
import os
from pathlib import Path

import pytest

import server
import ui_v3
import whop_auth
import workspace_api
from tests.test_ui_v3_board_browser import PROD_FLAGS, ROW
from tests.test_upgrade_browser import env, sync_api, OWNER  # noqa: F401

IPHONE = "Mozilla/5.0 (iPhone; CPU iPhone OS 18_0 like Mac OS X) AppleWebKit/605.1.15 (KHTML, like Gecko) Mobile/15E148 PropGraderApp/1.0"
SAFARI = IPHONE.replace(" PropGraderApp/1.0", " Version/18.0 Safari/604.1")
MORE = {"mlb": "MLB", "nhl": "NHL", "wnba": "WNBA", "cbb": "CBB", "cfb": "CFB", "valorant": "Valorant"}
ME = workspace_api.member_key("whop:" + OWNER)
SEEN = """() => [...document.querySelectorAll('#hub-sports button[data-id]')].filter(b => b.getClientRects().length).map(b => b.dataset.id)"""
ALL = "() => [...document.querySelectorAll('#hub-sports button[data-id]')].map(b => b.dataset.id)"
ON = "() => document.querySelector('#hub-sports [aria-pressed=\"true\"]')?.dataset.id"
# every sport that is drawn stands whole inside the row, without a swipe
FITS = """() => { const s = document.querySelector('#hub-sports'), r = s.getBoundingClientRect(), edge = Math.min(r.right, innerWidth);
  return s.scrollWidth <= s.clientWidth + 1 && [...s.querySelectorAll('button')].filter(b => b.getClientRects().length).every(b => b.getBoundingClientRect().right <= edge + 1); }"""
KEPT = "JSON.parse(localStorage.getItem('scout-my-sports') || 'null')"


@pytest.fixture(scope="module", params=["webkit", "chromium"])
def engine(request):
    with sync_api.sync_playwright() as pw:
        try:
            b = getattr(pw, request.param).launch()
        except sync_api.Error as e:
            pytest.skip(f"{request.param} missing: {e}")
        yield b
        b.close()


@pytest.fixture
def phone(engine, env, monkeypatch):  # noqa: F811
    for flag in ("SCOUT_UI_V3", "SCOUT_WORKSPACE_V2", "SCOUT_RESEARCH_1220", "SCOUT_WB_POLISH", *PROD_FLAGS):
        monkeypatch.setenv(flag, "1")
    monkeypatch.setenv("SCOUT_CARD_LAYOUT", "3")
    monkeypatch.setenv("SCOUT_APP_FEEL", "1")                                # as the live service runs: the app opens where it was left (app-open.js)
    opened = []

    def launch(path="/", kept=None, mine=None, w=402, h=778, empty=(), broken=(), more=True, ago=0, wait=ROW, ua=IPHONE, **stored):
        state = kept or {"cookies": [], "origins": []}
        if mine is not None:
            at = "Date.now()-%d" % ago
            stored_js = f"if(!sessionStorage.getItem('t'))localStorage.setItem('scout-my-sports', JSON.stringify(Object.assign({json.dumps({"m": ME, "v": mine, "at": 5, **stored})}, {{t: {at}}})));sessionStorage.setItem('t','1');"
        else:
            stored_js = ""
        ctx = engine.new_context(user_agent=ua, viewport={"width": w, "height": h}, has_touch=True, storage_state=state)
        opened.append(ctx)
        ctx.route("https://**/*", lambda route: route.abort())
        ctx.add_cookies([{"name": whop_auth.COOKIE, "value": f"good-{OWNER}", "url": env.url}])
        ctx.add_init_script("try{localStorage.setItem('scout-tour-v1','seen');" + stored_js + "}catch(e){}")

        def me(route):                                                       # a full day: six more sports have lines
            r = route.fetch()
            d = r.json()
            if more and d.get("features"):
                d["sports"].update({k: True for k in MORE})
                d["features"]["new_sports"] = {**d["features"].get("new_sports", {}), **MORE}
            route.fulfill(response=r, json=d)

        def lines(route):
            sport = route.request.url.split("sport=")[1].split("&")[0]
            if sport in MORE or sport in empty:
                return route.fulfill(json={"sport": sport, "books": [] if sport in empty else ["prizepicks"], "warming": False})
            return route.continue_()

        def board(route):
            sport = route.request.url.split("sport=")[1].split("&")[0]
            if sport in broken:
                return route.fulfill(status=503, json={"error": "The board could not be read."})
            if sport in empty:
                r = route.fetch()
                d = r.json()
                d["records"] = []
                return route.fulfill(response=r, json=d)
            return route.continue_()
        p = ctx.new_page()
        p.errors, p.asked = [], []
        p.route("**/api/upgrade/me", me)
        p.route("**/api/upgrade/sport-lines?*", lines)
        p.route("**/api/upgrade/board?sport=*", board)
        p.on("pageerror", lambda exc: p.errors.append(str(exc)) if "ResizeObserver" not in str(exc) else None)
        p.on("request", lambda r: p.asked.append(r.url.split("/api/upgrade/")[1]) if "/api/upgrade/" in r.url else None)
        p.set_default_timeout(12000)
        p.goto(env.url + path)
        if wait:
            p.wait_for_selector(wait, timeout=25000)
            if wait == ROW:
                p.wait_for_function("!document.querySelector('#hub-sports [data-reserving]')")
        return p

    yield launch
    for ctx in opened:
        ctx.close()


def shot(p, name):
    if os.environ.get("MY_SHOTS"):
        p.wait_for_timeout(500)
        p.screenshot(path=str(Path(os.environ["MY_SHOTS"]) / f"{name}.png"))


def account(p):
    return p.evaluate("async () => (await (await fetch('/api/upgrade/state')).json()).prefs?.researchHub?.sports || null")


def saved(p, ids):
    for _ in range(40):
        got = account(p)
        if got and got["v"] == ids:
            return got
        p.wait_for_timeout(150)
    raise AssertionError(got)


def choose(p, *ids):
    p.locator(".rx-sport-list").click()
    p.locator("dialog[open] .my-open").click()
    for s in ids:
        p.locator(f'dialog.my-sheet [data-my="pick"][data-id="{s}"]').click()


def test_a_member_picks_sports_and_the_row_shows_only_those(phone):
    p = phone()
    p.wait_for_function(f"({ALL})().length >= 9")
    assert not p.evaluate(FITS)                                              # the fault: the row runs off the screen
    everything = p.evaluate(ALL)
    shot(p, "1-before")
    p.locator(".rx-sport-list").click()
    shot(p, "2-sports")
    p.keyboard.press("Escape")
    choose(p, "nba", "mlb", "cs2")
    p.locator('dialog.my-sheet [data-my="up"][data-id="mlb"]').click()       # MLB before NBA
    p.locator('dialog.my-sheet [data-my="pick"][data-id="lol"]').click()
    p.locator('dialog.my-sheet [data-my="pick"][data-id="lol"]').click()     # a second tap takes it out again
    small = p.evaluate("[...document.querySelectorAll('dialog.my-sheet button')].filter(b=>b.getClientRects().length&&!b.closest('.rx-x')).filter(b=>{const r=b.getBoundingClientRect();return r.height<44||r.width<44}).length")
    assert small == 0
    shot(p, "3-choose")
    p.locator('dialog.my-sheet [data-my="save"]').click()
    p.wait_for_function(f"JSON.stringify(({SEEN})()) === JSON.stringify(['all','mlb','nba','cs2'])")
    assert p.evaluate(FITS)
    assert sorted(p.evaluate(ALL)) == sorted(everything)                     # nothing is gone: the sheet still has them all
    p.locator(".rx-sport-list").click()
    assert sorted(p.locator("dialog[open] [data-rx=chooseSport]").evaluate_all("n=>n.map(b=>b.dataset.rid)")) == sorted(everything)
    p.locator('dialog[open] [data-rid="nfl"]').click()                       # another sport: open, and seen in the row while it is
    p.wait_for_function(f"({ON})() === 'nfl'")
    assert p.evaluate(SEEN) == ["mlb", "nba", "cs2", "nfl"] and p.evaluate(FITS)       # four: "All" makes room, it heads the sheet
    p.wait_for_selector(ROW)
    shot(p, "4-after")
    assert p.locator("#hub-generation-sports input").evaluate_all("n=>n.map(i=>i.value)")[:3] == ["mlb", "nba", "cs2"]     # Auto-build, every sport
    assert p.locator("#hub-pick-sport option").evaluate_all("n=>n.map(i=>i.value)")[:4] == ["all", "mlb", "nba", "cs2"]
    assert p.locator('.v3x-pills [data-v3x-sport]').evaluate_all("n=>n.map(i=>i.dataset.v3xSport)")[:4] == ["all", "mlb", "nba", "cs2"]
    saved(p, ["mlb", "nba", "cs2"])
    assert not p.errors


@pytest.mark.parametrize("ua", [IPHONE, SAFARI], ids=["app", "safari"])
def test_the_page_opens_on_the_first_sport_at_once(phone, ua):
    p = phone(mine=["nba", "cs2"], ago=0, ua=ua)
    assert p.evaluate(ON) == "nba" and p.evaluate("location.hash") == "#/board?sport=nba"
    assert [a for a in p.asked if a.startswith("board")][0] == "board?sport=nba"
    assert p.evaluate(SEEN) == ["all", "nba", "cs2"] and not p.errors


@pytest.mark.parametrize("minutes,want", [(5, "nfl"), (45, "nba")])
def test_back_within_half_an_hour_is_the_same_visit(phone, minutes, want):
    p = phone(mine=["nba", "cs2"], last="nfl", ago=minutes * 60000)
    assert p.evaluate(ON) == want and not p.errors


def test_leaving_keeps_the_sport_being_read(phone):
    p = phone(mine=["nba", "nfl"])
    p.locator('#hub-sports [data-id="nfl"]').click()
    p.wait_for_function(f"({ON})() === 'nfl'")
    p.goto("about:blank")                                                    # the phone put the page away
    kept = p.context.storage_state()["origins"]
    entry = [x["value"] for o in kept for x in o["localStorage"] if x["name"] == "scout-my-sports"]
    assert json.loads(entry[0])["last"] == "nfl"


def test_an_address_with_its_own_sport_wins(phone):
    p = phone("/#/board?sport=nfl", mine=["nba", "cs2"])
    assert p.evaluate(ON) == "nfl" and [s for s in p.evaluate(SEEN) if s != "all"] == ["nba", "cs2", "nfl"] and not p.errors


def test_a_first_sport_without_lines_gives_way_and_stays_chosen(phone):
    p = phone(mine=["nba", "nfl", "cs2"], empty=("nba",))
    p.wait_for_function(f"({ON})() === 'nfl'")
    p.wait_for_selector(ROW)
    p.wait_for_function(f"JSON.stringify(({SEEN})()) === JSON.stringify(['all','nfl','cs2'])")
    choose(p)
    assert p.locator("dialog.my-sheet ol .my-pick").evaluate_all("n=>n.map(b=>b.dataset.id)") == ["nba", "nfl", "cs2"]
    assert p.locator('dialog.my-sheet .my-pick[data-id="nba"] small').inner_text() == "No lines right now"
    assert not p.errors


@pytest.mark.parametrize("width", [320, 402, 430])
def test_many_sports_never_need_a_swipe(phone, width):
    p = phone(mine=["nba", "nfl", "mlb", "valorant", "nhl", "cs2", "lol", "wnba"], w=width)
    p.wait_for_function(f"({FITS})()")
    row = p.evaluate(SEEN)
    assert row[:2] == ["nba", "nfl"] and len(row) < 9 and len(p.evaluate(ALL)) >= 9
    p.locator(".rx-sport-list").click()
    p.locator('dialog[open] [data-rid="lol"]').click()                       # one that did not fit
    p.wait_for_function(f"({ON})() === 'lol'")
    assert "lol" in p.evaluate(SEEN) and p.evaluate(FITS) and not p.errors


def test_the_choice_follows_the_account_to_another_phone(phone):
    p = phone()
    choose(p, "nfl", "nba")
    p.locator('dialog.my-sheet [data-my="save"]').click()
    first = saved(p, ["nfl", "nba"])
    # another preference saved afterwards does not wipe it
    p.evaluate("async at => { const s = await (await fetch('/api/upgrade/state')).json(); window.__rev = s.rev; }", first["at"])
    q = phone()
    q.wait_for_function(f"({ON})() === 'nfl'")
    q.wait_for_function(f"JSON.stringify(({SEEN})()) === JSON.stringify(['all','nfl','nba'])")
    q.locator("#hub-rows .h-star, #hub-rows [data-hub='watch']").first.evaluate("b => b.click()")
    q.wait_for_timeout(1200)
    assert account(q) == first and not q.errors


def test_the_question_comes_once_and_skip_is_for_good(phone, monkeypatch):
    monkeypatch.setenv("SCOUT_MY_SPORTS_ASK", "1")
    p = phone()
    p.wait_for_selector(".my-ask", timeout=20000)
    shot(p, "5-question")
    box = p.locator(".my-ask").bounding_box()
    assert box["height"] <= 72 and box["y"] > 600 and box["x"] >= 0 and box["x"] + box["width"] <= 402
    p.locator('.my-ask [data-a="skip"]').click()
    assert p.locator(".my-ask").count() == 0
    saved(p, [])
    assert len(p.evaluate(SEEN)) >= 9                                        # skipped: the row as it was
    q = phone()                                                              # another device of the same member
    q.wait_for_timeout(4000)
    assert q.locator(".my-ask").count() == 0 and not p.errors + q.errors


def test_the_question_leads_to_the_sheet_and_never_covers_a_link(phone, monkeypatch):
    monkeypatch.setenv("SCOUT_MY_SPORTS_ASK", "1")
    p = phone("/#/board?sport=nba")
    p.wait_for_timeout(4500)
    assert p.locator(".my-ask").count() == 0
    q = phone()
    q.locator('.my-ask [data-a="go"]').click()
    q.locator('dialog.my-sheet [data-my="pick"][data-id="nba"]').click()
    q.locator('dialog.my-sheet [data-my="save"]').click()
    q.wait_for_function(f"({ON})() === 'nba'")
    assert q.locator(".my-ask").count() == 0 and not p.errors + q.errors


def test_off_is_the_page_as_it_was(phone, monkeypatch):
    monkeypatch.setenv("SCOUT_MY_SPORTS", "0")
    monkeypatch.setenv("SCOUT_MY_SPORTS_ASK", "1")
    p = phone(mine=["nba", "cs2"])
    assert p.evaluate(ON) == "cs2" and len(p.evaluate(SEEN)) >= 9
    p.locator(".rx-sport-list").click()
    p.wait_for_timeout(300)
    assert p.locator(".my-open").count() == 0 and p.evaluate("window.GraderMySports === undefined") and not p.errors


# ---------------------------------------------------------------- the iPhone app of a member who used it before
def place(env, **more):  # noqa: F811
    """what their phone keeps of the last visit (app-live.js)"""
    keys = {"scout-app-place": json.dumps({"at": "board", "sport": "lol", "book": "all", **more.pop("place", {})}), **more}
    return {"cookies": [], "origins": [{"origin": env.url, "localStorage": [{"name": k, "value": v} for k, v in keys.items()]}]}


def test_the_app_asks_a_member_who_used_it_before(phone, env, monkeypatch):  # noqa: F811
    monkeypatch.setenv("SCOUT_MY_SPORTS_ASK", "1")
    p = phone(kept=place(env))
    assert p.evaluate(ON) == "lol"                                           # still where they left it
    p.wait_for_selector(".my-ask", timeout=20000)
    shot(p, "6-question-app")
    assert not p.errors


def test_a_choice_made_elsewhere_leads_the_apps_next_opening(phone, env):  # noqa: F811
    p = phone(ua=SAFARI)
    choose(p, "nfl", "nba")
    p.locator('dialog.my-sheet [data-my="save"]').click()
    saved(p, ["nfl", "nba"])
    q = phone(kept=place(env))
    q.wait_for_function(f"({ON})() === 'nfl'")
    q.wait_for_function(f"JSON.stringify(({SEEN})()) === JSON.stringify(['all','nfl','nba'])")
    r = phone(kept=place(env, place={"at": "slips", "sub": "build"}), wait="#hub-studio-section:not([hidden])")      # they left it on Slips: Slips it is
    r.wait_for_function(f"{KEPT}?.v?.length === 2")
    r.wait_for_timeout(500)
    assert r.locator("#hub-studio-section").is_visible() and not p.errors + q.errors + r.errors


def test_off_in_the_app_is_the_last_sport_again(phone, env, monkeypatch):  # noqa: F811
    monkeypatch.setenv("SCOUT_MY_SPORTS", "0")
    p = phone(kept=place(env, place={"sport": "nfl"}), mine=["nba", "cs2"])
    assert p.evaluate(ON) == "nfl" and not p.errors


@pytest.mark.parametrize("ua", [IPHONE, SAFARI], ids=["app", "safari"])
def test_another_members_choice_on_this_phone_is_not_theirs(phone, env, monkeypatch, ua):  # noqa: F811
    monkeypatch.setenv("SCOUT_MY_SPORTS_ASK", "1")
    p = phone(kept=place(env, **{"scout-my-sports-asked:somebody": "1"}), mine=["nba", "nfl"], m="somebody", ua=ua)
    p.wait_for_function(f"({ON})() === 'cs2'")                               # the page as it opens for everybody
    assert p.evaluate("location.hash").find("nba") < 0 and p.evaluate(KEPT) is None
    p.wait_for_function(f"({ALL})().length >= 9")
    p.wait_for_selector(".my-ask", timeout=20000)                            # and they are asked themselves
    assert account(p) is None and not p.errors


def test_a_short_message_and_the_question_never_lie_over_each_other(phone, monkeypatch):
    monkeypatch.setenv("SCOUT_MY_SPORTS_ASK", "1")
    p = phone()
    p.wait_for_selector(".my-ask", timeout=20000)
    p.evaluate("GraderMySports.say('Added to your slip')")
    p.wait_for_selector("#u-toast.on")
    assert not p.locator(".my-ask").is_visible()
    p.wait_for_selector(".my-ask", timeout=9000)                             # back when the message is gone
    assert p.locator("#u-toast.on").count() == 0 and not p.errors


def test_the_open_first_sport_stays_lit_when_its_board_fails(phone):
    p = phone(mine=["mlb", "nba"], broken=("mlb",), wait="#u-hub")
    p.wait_for_function(f"({SEEN})().includes('nba')")
    p.wait_for_timeout(2500)
    assert p.evaluate(ON) == "mlb" and p.evaluate(SEEN)[:3] == ["all", "mlb", "nba"] and not p.errors


def test_the_switch_is_on_by_default_and_the_head_follows_it(monkeypatch):
    monkeypatch.delenv("SCOUT_MY_SPORTS", raising=False)
    monkeypatch.delenv("SCOUT_MY_SPORTS_ASK", raising=False)
    monkeypatch.setenv("SCOUT_FAST_PAGES", "1")
    body = b"<html lang=en><head></head><body></body></html>"
    on = server.upgrade_page(body, "cs2")
    assert ui_v3.my_sports_on() and ui_v3.my_sports_ask_on() and on.index(server.MY_SPORTS_HEAD) < on.index(server.FAST_HEAD)
    assert server.MY_SPORTS_HEAD not in server.upgrade_page(body, "lol")
    monkeypatch.setenv("SCOUT_MY_SPORTS", "0")
    assert server.MY_SPORTS_HEAD not in server.upgrade_page(body, "cs2") and not ui_v3.my_sports_ask_on()
    assert b"web/v3/my-sports.js" not in ui_v3.bundle("member.js")


@pytest.mark.parametrize("mine", [None, ["nba"]])
def test_an_app_member_who_was_here_before_is_asked_too(phone, env, monkeypatch, mine):  # noqa: F811
    """app-open.js puts the last sport into the address; the page took that for a link and never asked (found Dec 24, nearly every app member)"""
    monkeypatch.setenv("SCOUT_MY_SPORTS_ASK", "1")
    monkeypatch.setenv("SCOUT_APP_FEEL", "1")
    place = {"at": "board", "sport": "cs2", "book": "all", "key": ""}
    p = phone(kept={"cookies": [], "origins": [{"origin": env.url, "localStorage": [{"name": "scout-app-place", "value": json.dumps(place)}]}]}, mine=mine)
    assert p.evaluate("window.scoutPlainOpen") is True and ("sport=" + ("nba" if mine else "cs2")) in p.url
    if mine:
        p.wait_for_timeout(3000)
        assert p.locator(".my-ask").count() == 0                             # chosen already: no question
    else:
        p.wait_for_selector(".my-ask", timeout=20000)
    assert not p.errors
