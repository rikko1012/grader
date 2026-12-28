"""edge-1224 (the walk of Dec 24, logs/launch_1225/walk/app-main.md): Lines differ and Line moves on the phone, the Board tab, the search
field over open tools, the books of a board card, "Pick your sports", the cards' place while they load, and the word that hides a player's
other props. WebKit with real taps on the app's and Safari's phone size, and a desktop once; the real Handler, the NBA board a fixture answer.
EDGE_SHOTS=<folder> keeps pictures."""
import os
import re
from pathlib import Path

import pytest

import server
import whop_auth
from tests.test_app_frame_1222_browser import APP, SAFARI, webkit  # noqa: F401
from tests.test_cards_1223_browser import answers, record
from tests.test_upgrade_browser import env, OWNER  # noqa: F401

CARD = "#hub-rows>tr.pg-card"
ROW = "#hub-rows>tr[data-record]"
PHONES = [pytest.param((APP, 402, 778), id="app"), pytest.param((SAFARI, 402, 700), id="safari")]
BOOKS = {"prizepicks": "PrizePicks", "underdog": "Underdog", "bovada": "Bovada", "fanduel": "FanDuel", "betrivers": "BetRivers", "draftkings": "DraftKings", "unibet_au": "Unibet (AU)"}
NAMES = ["Kenrich Williams", "Karl-Anthony Towns", "Marlon Reyes", "Teo Lindqvist", "Dario Pell", "Ike Norwood", "Sam Orly", "Wes Calder", "Noel Baptiste", "Ade Farrow",
         "Luka Brandt", "Omar Quill", "Pete Sandoval", "Rui Matos", "Vic Harlan", "Zane Ortiz", "Cole Avery", "Dex Monroe", "Eli Fenn", "Gus Tarrant"]
STATS = (("assists", "Assists", 6.5), ("points", "Points", 22.5), ("rebounds", "Rebounds", 7.5))


def lines():
    """every player has three props; the first six players' assists stand at seven books, on three different lines; two lines moved"""
    out = []
    for n, name in enumerate(NAMES, 1):
        for s, (stat, label, line) in enumerate(STATS):
            for b, (book, said) in enumerate(BOOKS.items()):
                if b and (s or n > 6):
                    continue
                r = record(n, name, stat=stat, label=label, grade="ABCB"[n % 4], p=.7 - n / 200 - s / 50)
                r["offer"].update(platform=book, platform_label=said, offer_id=f"o{n}-{s}-{b}", revision=f"d{n}-{s}-{b}", line=line + (0, -1, 0, 1, -1, 0, 1)[b])
                if b > 1:
                    r["offer"].update(over={"offered": True, "payout": 1.91, "price": 1.91}, under={"offered": True, "payout": 1.83, "price": 1.83})
                    r.update(slip_ok=False, research_only=True)
                if n in (2, 9) and not b and not s:
                    r["offer"]["moved_from"] = line + 1
                out.append(r)
    return out


@pytest.fixture
def phone(webkit, env, monkeypatch):  # noqa: F811
    for k in server.DEFAULT_ON:
        monkeypatch.setenv(k, "1")
    for k in list(os.environ):
        if k.startswith(("SCOUT_BOOK_", "SCOUT_DFS_")):                       # these read the network
            monkeypatch.delenv(k, raising=False)
    for k, v in {"SCOUT_UI_V3": "1", "SCOUT_CLASSIC_BOARD": "0", "SCOUT_MY_SPORTS_ASK": "0", "SCOUT_COMMUNITY_SLIPS": "1", "SCOUT_APP_FEEL": "1", "SCOUT_CARD_LAYOUT": "3", "SCOUT_WORKSPACE_V2": "1"}.items():
        monkeypatch.setenv(k, v)
    monkeypatch.delenv("SCOUT_CARDS_1223", raising=False)
    monkeypatch.setattr("tests.test_cards_1223_browser.board", lines)
    opened = []

    def launch(kind=(APP, 402, 778), path="/#/board?sport=nba", mock=True, setup=None, wait=ROW, tour=False, scale=1, last=""):
        ua, w, h = kind
        ctx = webkit.new_context(user_agent=ua, viewport={"width": w, "height": h}, has_touch=w < 1000, device_scale_factor=scale, reduced_motion="reduce")
        opened.append(ctx)
        ctx.route("https://**/*", lambda route: route.abort())
        ctx.add_cookies([{"name": whop_auth.COOKIE, "value": f"good-{OWNER}", "url": env.url}])
        ctx.add_init_script("try{" + ("" if tour else "localStorage.setItem('scout-tour-v1','seen');") + "" + (f"localStorage.setItem('scout-v3-edge','{last}');" if last else "") + "localStorage.setItem('scout-theme','dark')}catch(e){}")
        p = ctx.new_page()
        p.errors, p.sent = [], []
        p.on("pageerror", lambda e: p.errors.append(str(e)) if "ResizeObserver" not in str(e) else None)
        p.set_default_timeout(9000)
        if mock:
            ctx.route("**/api/upgrade/**", answers(p.sent))
        if setup:
            setup(p)
        p.goto(env.url + path)
        if wait:
            p.wait_for_selector(wait, timeout=30000)
            p.wait_for_function(f"document.querySelectorAll('{wait}').length > 1")
            p.wait_for_timeout(700)
        return p

    yield launch
    for ctx in opened:
        ctx.close()


def tap(p, q, text=None, wait=350):
    """a finger in the middle of the first one that is seen; what lies there must be it"""
    at = p.evaluate("""([q, t]) => { const n = [...document.querySelectorAll(q)].find(e => { const r = e.getBoundingClientRect(); return r.width && r.bottom > (e.closest(".sc-v3-bar") ? 0 : 56) && r.top < innerHeight && (!t || e.textContent.includes(t)); });
      if (!n) return null; const r = n.getBoundingClientRect(), x = r.left + r.width / 2, y = r.top + r.height / 2, on = document.elementFromPoint(x, y);
      return {x, y, on: !!on && (n.contains(on) || on.contains(n)), over: on && on.className}; }""", [q, text])
    assert at and at["on"], (q, text, at)
    p.touchscreen.tap(at["x"], at["y"])
    p.wait_for_timeout(wait)


def shot(p, name):
    if os.environ.get("EDGE_SHOTS"):
        Path(os.environ["EDGE_SHOTS"]).mkdir(parents=True, exist_ok=True)
        p.screenshot(path=str(Path(os.environ["EDGE_SHOTS"]) / f"{name}.png"))


STATE = """() => { const on = q => document.querySelector(q)?.getAttribute('aria-pressed') === 'true', v = q => { const n = document.querySelector(q); return !!n && n.getClientRects().length > 0; };
  return {differ: on('#hub-diff'), moves: on('#hub-movedOnly'), strip: v('.sc-v3-edge'), note: v('#v3x-view-note'), chips: [...document.querySelectorAll('#hub-chips>button')].filter(b => b.getClientRects().length).map(b => b.dataset.id || b.dataset.hub),
    tab: document.querySelector('.sc-v3-tabs [aria-current=page]')?.dataset.v3Nav, view: document.querySelector('#hub-board-section')?.dataset.rxMode, top: Math.round(document.querySelector('#hub-center').scrollTop),
    sport: document.querySelector('#hub-sports [aria-pressed="true"]')?.dataset.id, book: document.querySelector('#hub-platform [aria-pressed="true"]')?.dataset.id, hash: location.hash, card: v('#hub-card')}; }"""
EDGE = ".sc-v3-tabs [data-v3-nav=edge]"
BOARD = ".sc-v3-tabs [data-v3-nav=board]"


def edge(p, tool):
    p.wait_for_selector(EDGE)
    tap(p, EDGE)
    p.locator(f'.sc-v3-edge [data-v3-edge="{tool}"]').scroll_into_view_if_needed()
    tap(p, f'.sc-v3-edge [data-v3-edge="{tool}"]', wait=700)


def state(p, **want):
    """what the page says, once it says what is wanted"""
    try:
        p.wait_for_function("([f, w]) => { const s = eval(f)(); return Object.keys(w).every(k => JSON.stringify(s[k]) === JSON.stringify(w[k])); }", arg=[STATE, want], timeout=6000)
    except Exception:
        got = p.evaluate(STATE)
        raise AssertionError({k: (got[k], v) for k, v in want.items() if got[k] != v}) from None
    return p.evaluate(STATE)


PLAIN = dict(differ=False, moves=False, strip=False, note=False, tab="board", view="board", sport="nba")
DIFFER = dict(differ=True, moves=False, strip=True, note=True, tab="edge", view="board", sport="nba")
HEADS = "[...document.querySelectorAll('#hub-rows>tr.pg-card td.h-c-player')].map(n => Math.round(n.getBoundingClientRect().height))"


def scrolled(p, y=700):
    p.evaluate("y => { document.querySelector('#hub-center').scrollTop = y }", y)
    p.wait_for_timeout(250)
    return p.evaluate("document.querySelector('#hub-center').scrollTop")


# ---------------------------------------------------------------- 1. the books of Lines differ
@pytest.mark.parametrize("kind", PHONES)
def test_lines_differ_is_one_short_line_and_the_head_keeps_its_height(phone, kind):
    p = phone(kind)
    before = p.evaluate(HEADS)
    edge(p, "differ")
    state(p, **DIFFER)
    said = p.evaluate("[...document.querySelectorAll('#hub-rows .v3x-lines')].map(n => [n.textContent.replace(/\\s+/g, ' ').trim(), Math.round(n.getBoundingClientRect().height), !!n.closest('td.h-c-player'), n.scrollWidth <= n.clientWidth])")
    assert said and all(t == "Lines now: 5.5 to 7.5 · 7 books" and h <= 20 and not head and fits for t, h, head, fits in said), said
    assert max(p.evaluate(HEADS)) <= max(before), (before, p.evaluate(HEADS))                # a card's head stands as high as on the plain board
    shot(p, f"differ-{kind[2]}")
    assert p.evaluate("(n => { const r = n.getBoundingClientRect(), y = r.top + r.height / 2; return [-20, 20].every(d => document.elementFromPoint(120, y + d).closest('[data-hub]').dataset.hub === 'books'); })(document.querySelector('#hub-rows .v3x-lines'))")      # 44 px for a finger
    tap(p, "#hub-rows .v3x-lines")                                                            # which book has which line
    p.wait_for_selector("#hub-card:not([hidden])")
    assert not p.errors


def test_the_short_line_counts_no_goblin_or_demon(phone, monkeypatch):
    """PrizePicks 22.5 with its goblin 15.5 and demon 30.5, Underdog 23.5: the two books stand a point apart, not fifteen"""
    def more():
        out = []
        for i, (book, said, line, kind) in enumerate((("prizepicks", "PrizePicks", 22.5, "standard"), ("prizepicks", "PrizePicks", 15.5, "goblin"), ("prizepicks", "PrizePicks", 30.5, "demon"), ("underdog", "Underdog", 23.5, "standard"))):
            r = record(40, "Abel Tran", market={"line_type": kind})
            r["offer"].update(platform=book, platform_label=said, offer_id=f"o40-{i}", revision=f"d40-{i}", line=line)
            out.append(r)
        return out + lines()
    monkeypatch.setattr("tests.test_cards_1223_browser.board", more)
    p = phone()
    edge(p, "differ")
    state(p, **DIFFER)
    said = p.evaluate("[...document.querySelectorAll('#hub-rows>tr[data-record]')].filter(n => n.textContent.includes('Abel Tran')).map(n => n.querySelector('.v3x-lines').textContent)")
    assert said and set(said) == {"Lines now: 22.5 to 23.5 · 2 books"} and not p.errors, said


def test_a_ladder_or_a_goblin_puts_nobody_on_lines_differ(phone, monkeypatch):
    """Five apps on 6.5 with Polymarket's ladder and a goblin do not differ; 18.5 against 19.5 does, and the ladder widens nothing"""
    def more():
        out = []
        for i, (n, who, book, line, kind) in enumerate((
                (41, "Ladder Only", "prizepicks", 6.5, "standard"), (41, "Ladder Only", "underdog", 6.5, "standard"),
                (41, "Ladder Only", "polymarket", 1.5, "standard"), (41, "Ladder Only", "polymarket", 11.5, "standard"),
                (43, "Goblin Only", "prizepicks", 38.5, "standard"), (43, "Goblin Only", "underdog", 38.5, "standard"), (43, "Goblin Only", "prizepicks", 34.5, "goblin"),
                (42, "Truly Apart", "prizepicks", 18.5, "standard"), (42, "Truly Apart", "underdog", 19.5, "standard"),
                (42, "Truly Apart", "polymarket", 9.5, "standard"), (42, "Truly Apart", "polymarket", 29.5, "standard"))):
            r = record(n, who, market={"line_type": kind})
            r["offer"].update(platform=book, platform_label=book.title(), offer_id=f"l{i}", revision=f"m{i}", line=line)
            out.append(r)
        return out + lines()
    monkeypatch.setattr("tests.test_cards_1223_browser.board", more)
    p = phone()
    edge(p, "differ")
    state(p, **DIFFER)
    said = p.evaluate("[...document.querySelectorAll('#hub-rows>tr[data-record]')].map(n => [n.textContent, (n.querySelector('.v3x-lines') || {}).textContent])")
    assert not [t for t, _ in said if "Ladder Only" in t or "Goblin Only" in t], said
    apart = {x for t, x in said if "Truly Apart" in t}
    assert apart == {"Lines now: 18.5 to 19.5 · 2 books"} and not p.errors, said


# ---------------------------------------------------------------- 2. the Board tab
@pytest.mark.parametrize("kind", PHONES)
@pytest.mark.parametrize("tool", ["differ", "moves"])
def test_the_board_tab_is_the_plain_board_and_a_second_tap_its_top(phone, kind, tool):
    p = phone(kind)
    p.evaluate("""() => { const n = document.querySelector('#hub-minGrade'); n.value = 'B'; n.dispatchEvent(new Event('change', {bubbles: true})); }""")       # the member's own
    state(p, chips=["minGrade"])
    edge(p, tool)
    state(p, tab="edge", strip=True, note=True, view="board")
    tap(p, BOARD)
    state(p, **PLAIN, chips=["minGrade"], top=0)
    shot(p, f"board-after-{tool}-{kind[2]}")
    assert scrolled(p) > 100
    tap(p, BOARD)
    state(p, **PLAIN, chips=["minGrade"], top=0)
    tap(p, EDGE)                                                                              # the Edge tab opens its last tool again
    state(p, tab="edge", strip=True, note=True)
    tap(p, BOARD)
    state(p, **PLAIN)
    assert not p.errors


def test_the_board_tab_keeps_the_sport_chosen_in_edge(phone, env):  # noqa: F811
    p = phone(mock=False, path="/#/board?sport=nba")
    edge(p, "differ")
    p.locator('#hub-sports [data-id="nfl"]').evaluate("b => b.click()")
    state(p, sport="nfl", differ=True, tab="edge")
    tap(p, BOARD)
    state(p, **{**PLAIN, "sport": "nfl"})
    assert not p.errors


CARD_UP = "#hub-card:not([hidden])"


@pytest.mark.parametrize("kind", PHONES)
@pytest.mark.parametrize("by", [CARD + " .h-player", "#hub-rows .v3x-lines"], ids=["name", "books"])
def test_the_board_tab_over_a_card_opened_in_edge(phone, kind, by):
    p = phone(kind, last="differ")
    tap(p, ".sc-v3-tabs [data-v3-nav=picks]")
    p.wait_for_selector("#hub-picks-section:not([hidden])")
    tap(p, BOARD)
    scrolled(p)
    tap(p, EDGE)
    state(p, **DIFFER)
    tap(p, by, wait=900)
    p.wait_for_selector(CARD_UP)
    tap(p, BOARD)                                                                             # one tap: no card, no filter, the board at its top
    state(p, **PLAIN, card=False, chips=[], top=0)
    p.wait_for_timeout(1200)
    state(p, **PLAIN, card=False, chips=[], top=0)
    shot(p, f"board-tab-over-card-{kind[2]}")
    p.go_back()                                                                               # neither the card nor Edge left a step behind
    p.wait_for_selector("#hub-picks-section:not([hidden])")
    assert not p.errors


@pytest.mark.parametrize("kind", PHONES)
def test_the_board_tab_over_a_card_keeps_the_place(phone, kind):
    p = phone(kind)
    y = scrolled(p)
    tap(p, CARD + " .h-player", wait=900)
    p.wait_for_selector(CARD_UP)
    tap(p, BOARD)
    state(p, **PLAIN, card=False, top=y)
    p.wait_for_timeout(900)
    state(p, **PLAIN, card=False, top=y)
    tap(p, CARD + " .h-player", wait=900)                                                      # the next card has a Back of its own again
    p.wait_for_selector(CARD_UP)
    p.go_back()
    state(p, **PLAIN, card=False, top=y)
    tap(p, BOARD)
    state(p, **PLAIN, card=False, top=0)
    assert not p.errors


@pytest.mark.parametrize("kind", PHONES)
def test_the_board_tab_over_a_card_that_came_from_the_slip(phone, kind):
    p = phone(kind)
    tap(p, CARD + " .h-add")
    tap(p, ".sc-v3-tabs [data-v3-nav=slips]")
    p.wait_for_selector("#hub-studio-section:not([hidden])")
    p.wait_for_selector("#hub-studio-section [data-hub=slip-card]")
    p.wait_for_timeout(900)                                                                    # the slip draws itself again once its picks are checked
    p.evaluate("document.querySelector('#hub-studio-section [data-hub=slip-card]').scrollIntoView({block: 'center'})")
    tap(p, "#hub-studio-section [data-hub=slip-card]", wait=900)
    p.wait_for_selector(CARD_UP)
    tap(p, BOARD)                                                                             # its own Back leads to the slip, the Board tab to the board
    state(p, **PLAIN, card=False)
    p.wait_for_timeout(600)
    state(p, **PLAIN, card=False)
    p.wait_for_selector("#hub-board-section:not([hidden])")
    assert not p.errors


@pytest.mark.parametrize("kind", PHONES)
@pytest.mark.parametrize("view", ["community", "form"])
def test_the_board_tab_opens_the_props_from_the_boards_other_views(phone, kind, view):
    p = phone(kind)
    tap(p, f".rx-tabs [data-rid={view}]")
    state(p, view=view, tab="board")
    tap(p, BOARD)
    state(p, **PLAIN, top=0)
    assert not p.errors


@pytest.mark.parametrize("kind", PHONES)
def test_the_edge_tab_over_a_card(phone, kind):
    p = phone(kind, last="differ")
    y = scrolled(p)
    tap(p, CARD + " .h-player", wait=900)
    p.wait_for_selector(CARD_UP)
    tap(p, EDGE)
    state(p, **DIFFER, card=False, top=0)
    p.wait_for_timeout(900)
    state(p, **DIFFER, card=False, top=0)
    p.go_back()
    state(p, **PLAIN, card=False, top=y)
    assert not p.errors


# ---------------------------------------------------------------- 3. the filter ends with the view
@pytest.mark.parametrize("kind", PHONES)
@pytest.mark.parametrize("view", ["community", "form"])
def test_the_edge_filter_stays_out_of_the_other_views(phone, kind, view):
    p = phone(kind)
    edge(p, "differ")
    state(p, **DIFFER)
    tap(p, f".rx-tabs [data-rid={view}]")
    state(p, differ=False, moves=False, strip=False, note=False, chips=[], tab="board", view=view)
    shot(p, f"{view}-after-differ-{kind[2]}")
    tap(p, ".rx-tabs [data-rid=board]")
    state(p, **PLAIN, chips=[])
    tap(p, ".rx-tabs [data-rid=form]")
    edge(p, "moves")                                                                          # and from Form it opens on the board
    state(p, moves=True, differ=False, view="board", tab="edge", strip=True)
    assert not p.errors


@pytest.mark.parametrize("view", ["games", "players", "gaps"])
def test_the_edge_filter_stays_out_of_the_views_behind_explore(phone, view):
    p = phone()
    edge(p, "differ")
    state(p, **DIFFER)
    tap(p, ".rx-tabs .rx-explore")
    p.locator(f'dialog[open] [data-rx="pane"][data-rid="{view}"]').tap()
    state(p, differ=False, moves=False, strip=False, note=False, chips=[], view=view)
    assert not p.errors


@pytest.mark.parametrize("kind", PHONES)
def test_back_from_edge_is_what_stood_there_before(phone, kind):
    p = phone(kind, last="differ")
    y = scrolled(p)
    tap(p, EDGE)                                                                              # its last tool
    state(p, **DIFFER, top=0)
    p.locator('.sc-v3-edge [data-v3-edge="moves"]').scroll_into_view_if_needed()
    tap(p, '.sc-v3-edge [data-v3-edge="moves"]')                                               # one step for all of Edge's board tools
    state(p, moves=True, differ=False, tab="edge")
    p.go_back()
    state(p, **PLAIN)
    p.wait_for_function("y => Math.abs(document.querySelector('#hub-center').scrollTop - y) < 3", arg=y)
    p.go_forward()
    state(p, moves=True, tab="edge")
    p.go_back()
    state(p, **PLAIN)
    scrolled(p, 0)
    tap(p, ".rx-tabs [data-rid=form]")
    tap(p, EDGE)
    state(p, tab="edge", view="board", strip=True)
    p.go_back()
    state(p, differ=False, view="form", strip=False, tab="board")
    assert not p.errors


def test_back_goes_through_the_other_pages(phone):
    p = phone()
    scrolled(p)
    edge(p, "ev")
    state(p, tab="edge")
    edge(p, "differ")
    state(p, **DIFFER, top=0)
    p.go_back()
    p.wait_for_selector("#hub-ev-section:not([hidden])")
    p.go_forward()
    state(p, **DIFFER)
    tap(p, ".sc-v3-tabs [data-v3-nav=picks]")
    p.wait_for_selector("#hub-picks-section:not([hidden])")
    tap(p, BOARD)
    state(p, **PLAIN)
    p.go_back()
    p.wait_for_selector("#hub-picks-section:not([hidden])")
    p.go_back()
    state(p, **DIFFER)
    assert not p.errors


def test_lines_differ_from_the_more_sheet_goes_back_too(phone):
    p = phone()
    tap(p, ".sc-v3-tabs [data-v3=more]", wait=600)
    p.locator(".sc-v3-more .sc-more__a", has_text="Lines differ").tap()
    state(p, **DIFFER)
    p.go_back()
    state(p, **PLAIN)
    tap(p, ".sc-v3-tabs [data-v3=more]", wait=600)
    p.go_back()
    p.wait_for_selector(".sc-v3-more", state="hidden")
    state(p, **PLAIN)
    assert not p.errors


def test_a_card_opened_in_edge_closes_onto_edge(phone):
    p = phone(last="differ")
    p.wait_for_selector(EDGE)
    tap(p, EDGE)
    state(p, **DIFFER)
    tap(p, CARD + " .h-player", wait=600)
    p.wait_for_selector("#hub-card:not([hidden])")
    p.go_back()
    state(p, **DIFFER, card=False)
    p.go_back()
    state(p, **PLAIN, card=False)
    assert not p.errors


# ---------------------------------------------------------------- 4. the books of a card
@pytest.mark.parametrize("kind", PHONES)
def test_the_books_open_the_card_at_its_lines(phone, env, kind):  # noqa: F811
    p = phone(kind, mock=False)
    y = scrolled(p, 260)
    at = p.evaluate("(() => { const n = [...document.querySelectorAll('#hub-rows>tr.pg-card .h-compare')].find(e => e.getBoundingClientRect().top > 80); return n.closest('tr').dataset.record; })()")
    tap(p, f'#hub-rows>tr[data-record="{at}"] .h-compare', wait=0)
    p.wait_for_selector("#hub-detail > .v3p-lines")
    p.wait_for_function("document.querySelector('#hub-detail').hasAttribute('data-v3tab')")
    p.wait_for_timeout(2500)                                                                   # the detail and what it moves have come
    place = p.evaluate("""() => { const box = document.querySelector('#hub-detail'), r = box.querySelector(':scope>.v3p-lines').getBoundingClientRect(), h = box.querySelector(':scope>.h-card-head'), b = box.getBoundingClientRect();
      const fold = document.querySelector('#hub-card > .v3p-foldbar.is-on');
      const top = Math.max(fold?.getBoundingClientRect().bottom || 0, getComputedStyle(h).position === 'sticky' ? h.getBoundingClientRect().bottom : b.top);
      return {gap: Math.round(r.top - top), end: box.scrollTop >= box.scrollHeight - box.clientHeight - 2, seen: r.top < innerHeight - 120}; }""")
    shot(p, f"books-tap-{kind[2]}")
    assert place["seen"] and -2 <= place["gap"] and (place["gap"] <= 20 or place["end"]), place
    p.evaluate("document.querySelector('#hub-detail').scrollTop = 0")
    p.go_back()
    state(p, card=False, tab="board")
    assert abs(p.evaluate("document.querySelector('#hub-center').scrollTop") - y) < 3
    # Books is at the foot of a row. At the verified Back position the name can be above the screen.
    p.locator(f'#hub-rows>tr[data-record="{at}"] .h-player').scroll_into_view_if_needed()
    tap(p, f'#hub-rows>tr[data-record="{at}"] .h-player', wait=1500)                            # the player still opens the card at its top
    assert p.evaluate("document.querySelector('#hub-detail').scrollTop") == 0 and not p.errors


@pytest.mark.parametrize("kind", PHONES)
def test_board_genie_reveals_the_question_without_opening_the_keyboard(phone, kind, monkeypatch):
    monkeypatch.setenv("SCOUT_GENIE", "1")
    p = phone(kind, mock=False)
    row = p.locator(CARD + " .h-ask-btn").first.get_attribute("data-id")
    tap(p, CARD + " .h-ask-btn", wait=0)
    p.wait_for_selector('#hub-detail[data-v3tab="ask"] #hub-ask-q')
    p.wait_for_timeout(600)
    assert p.locator("#hub-detail").get_attribute("data-id") == row
    assert p.locator("#hub-ask-q").evaluate("""n => {
      const r = n.getBoundingClientRect(), x = r.left + r.width / 2;
      return document.activeElement !== n && [r.top + 5, r.bottom - 5].every(y => document.elementFromPoint(x, y) === n);
    }""")
    shot(p, f"ask-tap-{kind[2]}")
    p.go_back()
    state(p, card=False, tab="board")
    tap(p, f'#hub-rows .h-player[data-id="{row}"]')
    p.wait_for_selector('#hub-detail[data-v3tab="results"] .v3p-tabs3')
    assert p.locator("#hub-detail").evaluate("n => n.scrollTop") == 0 and not p.errors


@pytest.mark.parametrize("books", ["off", "unavailable"])
def test_board_books_without_the_extra_feed_reveals_the_rows_and_keeps_a_line_switch(phone, books, monkeypatch):
    monkeypatch.setenv("SCOUT_BOOKS_ON_CARDS", "0" if books == "off" else "1")
    p = phone((APP, 390, 778), mock=False)
    if books == "unavailable":
        p.route("**/api/upgrade/card-lines*", lambda r: r.fulfill(status=404, json={"error": "unavailable"}))
    tap(p, CARD + " .h-compare", wait=0)
    lines = '#hub-detail[data-v3tab="lines"] .h-line-shop [data-hub="detail-line"]'
    other = lines + '[aria-pressed="false"]'
    p.wait_for_selector(other)
    p.wait_for_selector("#hub-detail > .v3p-lines", state="detached")
    p.wait_for_timeout(400)
    target = p.locator(other).first.get_attribute("data-id")
    y = p.locator(other).first.bounding_box()["y"]
    tap(p, other)  # a real hit, with no automatic scroll into view
    chosen = p.locator(lines + f'[aria-pressed="true"][data-id="{target}"]')
    chosen.wait_for()
    p.wait_for_timeout(650)
    assert p.locator("#hub-detail").get_attribute("data-id") == target
    assert abs(chosen.bounding_box()["y"] - y) < 3 and not p.errors


def test_scrolling_while_the_books_are_read_cancels_the_shortcut(phone, monkeypatch):
    monkeypatch.setenv("SCOUT_BOOKS_ON_CARDS", "1")
    p = phone(mock=False)
    held = []
    p.route("**/api/upgrade/card-lines*", lambda r: held.append(r))
    tap(p, CARD + " .h-compare")
    p.wait_for_selector('#hub-detail .v3p-lines .bl[aria-busy="true"]')
    detail = p.locator("#hub-detail")
    detail.evaluate("n => n.scrollTop = 120")
    p.wait_for_timeout(120)
    assert detail.evaluate("n => n.scrollTop") == 120
    held[0].continue_()
    p.wait_for_selector("#hub-detail .v3p-lines button.bl-row")
    p.wait_for_timeout(600)
    assert detail.evaluate("n => n.scrollTop") == 120 and not p.errors


# ---------------------------------------------------------------- 5. the search over open tools
@pytest.mark.parametrize("kind", PHONES)
def test_the_magnifier_closes_the_tools_and_the_field_stands_under_the_head(phone, kind):
    p = phone(kind)
    tap(p, ".pg-board-tools")
    assert p.locator(".pg-board-tools").get_attribute("aria-expanded") == "true"
    tap(p, ".sc-v3-bar [data-v3=search]")
    assert p.locator(".pg-board-tools").get_attribute("aria-expanded") == "false"
    a = p.evaluate("[document.activeElement.id, document.querySelector('#hub-q').getBoundingClientRect().top - document.querySelector('.pg-board-tools').getBoundingClientRect().bottom]")
    shot(p, f"search-{kind[2]}")
    assert a[0] == "hub-q" and 0 <= a[1] <= 24, a
    assert not p.errors


def test_a_search_in_edge_stays_in_edge(phone):
    p = phone()
    edge(p, "differ")
    tap(p, ".sc-v3-bar [data-v3=search]")
    p.keyboard.type("Marlon")
    state(p, **DIFFER)
    p.wait_for_function("document.querySelectorAll('#hub-rows>tr[data-record] .h-player').length === 1")
    assert "Marlon Reyes" in p.locator("#hub-rows").inner_text() and not p.errors


# ---------------------------------------------------------------- 6. Pick your sports
ASKED = "() => { const n = document.querySelector('.my-ask'); return !!n && n.getClientRects().length > 0 && getComputedStyle(n).visibility !== 'hidden'; }"


@pytest.mark.parametrize("kind", PHONES)
def test_closing_the_sheet_of_the_question_is_skip(phone, monkeypatch, kind):
    monkeypatch.setenv("SCOUT_MY_SPORTS_ASK", "1")
    p = phone(kind, path="/#/board", mock=False)
    p.wait_for_function(ASKED, timeout=20000)
    tap(p, ".sc-v3-bar [data-v3=search]")                                                      # somebody types: it steps aside
    assert not p.evaluate(ASKED)
    p.evaluate("document.activeElement.blur()")
    p.wait_for_function(ASKED)
    tap(p, '.my-ask [data-a="go"]')
    tap(p, 'dialog.my-sheet [data-my="close"]')
    p.wait_for_function("!document.querySelector('.my-ask') && GraderMySports.get().at > 0 && !GraderMySports.get().v.length")
    p.wait_for_timeout(700)
    tap(p, ".rx-sport-list")                                                                   # and X on the sheet opened from the head changes nothing
    tap(p, ".my-open")
    tap(p, 'dialog.my-sheet [data-my="pick"][data-id="nba"]')
    tap(p, 'dialog.my-sheet [data-my="save"]')
    p.wait_for_function("GraderMySports.get().v.join() === 'nba'")
    p.wait_for_timeout(700)
    tap(p, ".rx-sport-list")
    tap(p, ".my-open")
    tap(p, 'dialog.my-sheet [data-my="close"]')
    assert p.evaluate("GraderMySports.get().v.join()") == "nba" and not p.errors


def test_the_question_waits_for_the_tour_and_is_gone_once_the_member_went_on(phone, monkeypatch):
    monkeypatch.setenv("SCOUT_MY_SPORTS_ASK", "1")
    monkeypatch.setenv("SCOUT_TOUR", "1")
    p = phone(path="/#/board", mock=False, tour=True)
    p.wait_for_function("document.documentElement.classList.contains('sc-tour-on')", timeout=20000)
    p.wait_for_timeout(3500)
    assert p.locator(".my-ask").count() == 0                                                   # it stood under the tour
    p.keyboard.press("Escape")
    p.wait_for_function("!document.documentElement.classList.contains('sc-tour-on')")
    p.wait_for_function(ASKED, timeout=20000)
    tap(p, ".sc-v3-tabs [data-v3-nav=picks]")
    tap(p, BOARD, wait=2500)
    assert p.locator(".my-ask").count() == 0 and not p.errors


# ---------------------------------------------------------------- 7. the cards' place while they load
@pytest.mark.parametrize("kind", PHONES)
def test_while_it_loads_the_cards_place_is_card_shaped(phone, kind):
    held = []

    def hold(p):
        p.route("**/api/upgrade/board-first?*", lambda r: r.fulfill(status=404, json={}))
        p.route("**/api/upgrade/board?sport=nba", lambda r: held.append(r) if len(held) < 1 else r.fallback())
    p = phone(kind, wait=None, setup=hold)
    p.wait_for_selector("#sc-bd-skel")
    p.wait_for_timeout(1200)
    box = "(n => { const r = n.getBoundingClientRect(), s = getComputedStyle(n); return [r.left, r.top, r.width, r.height, parseFloat(s.borderRadius)].map(Math.round); })"
    first = p.evaluate(box + "(document.querySelector('#sc-bd-skel>*'))")
    shot(p, f"loading-{kind[2]}")
    assert p.locator(".sc-skrow").count() == 0 and "Loading" in p.locator("#hub-empty").text_content()
    held[0].fallback()
    p.wait_for_selector(CARD)
    p.wait_for_timeout(300)
    card = p.evaluate(box + f"(document.querySelector('{CARD}'))")
    shot(p, f"loaded-{kind[2]}")
    assert first[0] == card[0] and first[2] == card[2] and first[4] == card[4] and abs(first[1] - card[1]) <= 2 and abs(first[3] - card[3]) <= 12, (first, card)
    assert p.locator("#sc-bd-skel").count() == 0 and not p.errors


def test_a_search_while_it_loads_stands_over_the_same_places(phone):
    """walk/app-main/03-search3.png"""
    def hold(p):
        p.route("**/api/upgrade/board-first?*", lambda r: r.fulfill(status=404, json={}))
        p.route("**/api/upgrade/board?*", lambda r: None)
    p = phone(path="/#/board", wait=None, setup=hold)
    p.wait_for_selector("#sc-bd-skel")
    tap(p, ".sc-v3-bar [data-v3=search]")
    p.keyboard.type("zzqx")
    p.wait_for_timeout(700)
    shot(p, "loading-search")
    assert p.locator(".sc-skrow").count() == 0 and p.locator(".sc-bd-cards .k").count() == 6
    assert 0 <= p.evaluate("document.querySelector('.sc-bd-cards .k').getBoundingClientRect().top - document.querySelector('#hub-q').getBoundingClientRect().bottom") <= 30 and not p.errors


# ---------------------------------------------------------------- 8. the player's other props
@pytest.mark.parametrize("kind", PHONES)
def test_the_open_props_say_hide_props(phone, kind):
    p = phone(kind)
    more = p.locator(CARD + " .h-prop-toggle").first
    said = more.inner_text()
    assert re.fullmatch(r"\+\d+ props", said) and more.get_attribute("aria-expanded") == "false"
    more.tap()
    p.wait_for_selector(CARD + " .h-prop-toggle[aria-expanded=true]")
    row = "(() => { const c = document.querySelector('#hub-rows>tr.pg-card td.h-c-compare'), k = [...c.children].map(n => n.getBoundingClientRect()); return k.every((r, i) => r.right <= c.getBoundingClientRect().right + 1 && (!i || r.left >= k[i - 1].right - 5)); })()"
    assert more.inner_text() == "Hide props" and p.evaluate(row)
    shot(p, f"hide-props-{kind[2]}")
    more.tap()
    p.wait_for_selector(CARD + " .h-prop-toggle[aria-expanded=true]", state="detached")
    assert more.inner_text() == said and not p.errors


# ---------------------------------------------------------------- a desktop
def test_a_wide_window(phone):
    p = phone((SAFARI.replace("iPhone; CPU iPhone OS 18_0 like Mac OS X", "Macintosh; Intel Mac OS X 10_15_7").replace("Mobile/15E148 ", ""), 1440, 900))
    assert p.locator(CARD).count() == 0
    p.evaluate("document.querySelector('.sc-v3-bar [data-v3=more]').click()")
    p.locator(".sc-v3-more .sc-more__a", has_text="Lines differ").click()
    p.wait_for_function("document.querySelector('#hub-diff').getAttribute('aria-pressed') === 'true'")
    p.wait_for_function("(document.querySelector('#hub-rows .v3x-lines')?.textContent || '').endsWith('5.5 to 7.5 · 7 books')")
    assert max(p.evaluate(f"[...document.querySelectorAll('{ROW}')].map(n => n.getBoundingClientRect().height)")) < 130     # it was 178
    shot(p, "desk-differ")
    p.locator(".sc-v3-bar .sc-nav [data-v3-nav=board]").click()
    state(p, differ=False, moves=False, strip=False, note=False, view="board", chips=[], sport="nba")
    more = p.locator(ROW + " .h-prop-toggle").first
    more.click()
    p.wait_for_function("document.querySelector('#hub-rows .h-prop-toggle[aria-expanded=true]')?.innerText === 'Hide props'")
    assert not p.errors


def test_a_card_on_a_wide_window_and_the_board_link(phone):
    p = phone((SAFARI.replace("iPhone; CPU iPhone OS 18_0 like Mac OS X", "Macintosh; Intel Mac OS X 10_15_7").replace("Mobile/15E148 ", ""), 1440, 900))

    def differ():
        p.evaluate("document.querySelector('.sc-v3-bar [data-v3=more]').click()")
        p.locator(".sc-v3-more .sc-more__a", has_text="Lines differ").click()
        state(p, differ=True, strip=True, card=False)
        p.locator(ROW + " .h-player").first.click()
        p.wait_for_selector(CARD_UP)
        p.wait_for_timeout(700)
    differ()
    p.locator(".sc-v3-bar .sc-nav [data-v3-nav=board]").click()
    state(p, differ=False, strip=False, note=False, view="board", chips=[], card=False)
    p.wait_for_timeout(700)
    differ()
    p.locator('#hub-card [data-hub="card-close"]').first.click()                               # closed by its own button, Back still leaves Edge
    state(p, differ=True, strip=True, card=False)
    p.wait_for_timeout(700)
    p.go_back()
    state(p, differ=False, strip=False, note=False, card=False, view="board")
    p.wait_for_timeout(500)
    state(p, differ=False, strip=False, note=False, card=False, view="board")
    assert not p.errors
