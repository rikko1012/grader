"""cards-1223 (owner 2026-12-23, "our cards should look better with better data than this"): the phone board's own card
(web/upgrade-hub.js phoneCard, web/v3/cards-1223.css) in a real browser against the real Handler. The board, books and team prices are
fixture answers in the live shape, so every printed number can be checked: Grader's decision, the edge picture, recent games, the matchup,
every app's line with the best one marked, nothing invented for a missing number. CARDS_1223_SHOTS=<folder> keeps a screenshot of each."""
import json
import os
import re
import time
from datetime import datetime, timedelta, timezone
from pathlib import Path
from urllib.parse import parse_qs, urlsplit

import pytest

import server
import ui_v3
from tests.test_ui_next_mobile_overlap_browser import OVERLAP
from tests.test_upgrade_browser import browser, env, context  # noqa: F401

SHOTS = os.environ.get("CARDS_1223_SHOTS")
CARD = "#hub-rows>tr.pg-card"
EV, BE = "nba:espn:9001", .57735


def tally(over, under, push=0):
    return {"over": over, "under": under, "push": push, "n": over + under + push}


def record(n, name, grade="B", side="over", p=.602, units=.5, line=22.5, stat="points", label="Points", app="prizepicks", past=True, team="BKN",
           opp="SAS", role="G", proj=24.4, **more):
    soon = (datetime.now(timezone.utc) + timedelta(hours=5)).strftime("%Y-%m-%dT%H:%M:%SZ")
    names = {"prizepicks": "PrizePicks", "underdog": "Underdog", "bovada": "Bovada"}
    r = {"sport": "nba", "key": f"nba:{n}", "event": {"id": EV, "id_kind": "canonical", "label": f"{opp} at {team}", "teams": [opp, team], "competition": "NBA",
                                                    "best_of": None, "start_utc": soon, "lock_utc": soon, "status": "scheduled"},
         "player": {"id": f"nba:player:espn:{n}", "key": f"player{n}", "name": name, "team": team, "opponent": opp, "role": role, "team_abbr": team},
         "market": {"stat": stat, "stat_label": label, "period": "full_game", "period_label": "Full game", "line_type": "standard"},
         "offer": {"platform": app, "platform_label": names[app], "offer_id": f"o{n}", "revision": f"d{n}", "revision_kind": "exact", "line": line,
                   "seen_at": datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ"), "over": {"offered": True, "payout": None, "price": None},
                   "under": {"offered": True, "payout": None, "price": None}, "moved_from": None, "moved_at": None},
         "scout": {"side": side, "p_side": p, "p_over": p if side == "over" else 1 - p, "p_under": 1 - p if side == "over" else p, "p_push": 0.0, "grade": grade,
                   "units": units, "projection": proj, "hold": None, "model_version": "sm-1", "read_rev": f"r{n}", "validation": {"kind": "research", "label": "Grader grade", "detail": ""}},
         "history": {"scope": "full_game", "scope_label": "Full game", "recent": None, "avg": 25.1, "l5": tally(4, 1), "l10": tally(7, 3), "l20": tally(12, 8),
                     "h2h": dict(tally(1, 1), opponent=opp), "season": dict(tally(18, 9), season="2027")} if past else {},
         "market_chance": None, "state": {"kind": "ok", "reason": None}, "slip_ok": True, "research_only": False, "manual_track": True,
         "parity": {"be": BE, "be_american": -137, "be_decimal": 1.73, "entry": "PrizePicks Power 2-pick"}}
    for k, v in more.items():
        r[k] = dict(r[k], **v) if isinstance(v, dict) and isinstance(r.get(k), dict) else v
    return r


def board():
    return [
        record(1, "Marlon Reyes"),                                                                          # an easier line on another app
        record(2, "Teo Lindqvist", grade="A", side="under", p=.655, units=1.0, line=6.5, stat="rebounds", label="Rebounds", role="C", proj=4.8),   # its own app is the best
        record(3, "Maximiliano Featherstonehaugh-Okonkwo Jr.", grade="D", p=.512, units=.1, stat="pra", label="Pts+Rebs+Asts in First 5 Minutes"),
        record(4, "Dario Pell", grade="Lean", p=.531, units=.5, scout={"ap": "form"}, slip_ok=False, research_only=True),       # the every-prop layer
        record(5, "Ike Norwood", grade="Lean", side="under", p=.529, units=.5, past=False, proj=None),       # nothing past, no projection
        record(6, "Sam Orly", grade="C", side="over", offer={"over": {"offered": False}, "under": {"offered": True}}),       # Grader's side is not offered
        record(7, "Wes Calder", app="bovada", grade="B", offer={"over": {"offered": True, "payout": 2.15, "price": 2.15}, "under": {"offered": True, "payout": 1.67, "price": 1.67}},
               slip_ok=False, research_only=True),
        record(8, "Noel Baptiste", grade=None, side=None, p=.5, units=None, scout={"p_side": None, "p_over": .521, "p_under": .479}),
    ]


def market():
    prop = lambda n, stat, bk, over, under: (f"{EV}|player{n}|{stat}|full_game", {"ls": [b[:3] for b in bk], "n": len(bk), "bk": bk, "over": over, "under": under})
    best = lambda book, label, short, line, price, needs: {"book": book, "label": label, "short": short, "line": line, "price": price, "needs": needs}
    at = datetime.now(timezone.utc).isoformat()
    q = lambda side, p: {"side": side, "p": p, "edge": p - BE, "books": 3}
    return {"sport": "nba", "as_of": at, "min_books": 2, "gap_min": 1.0, "why": None,
            "rows": {"prizepicks|o1": {"fav": q("over", .561), "be": BE}},
            "props": dict([
                prop(1, "points", [["FanDuel", 21.5, "fanduel", "1.91", "1.83"], ["PrizePicks", 22.5, "prizepicks", "", ""], ["BetRivers", 23.5, "betrivers", "1.95", "1.80"]],
                     best("fanduel", "FanDuel", "FD", 21.5, "1.91", .52356), best("betrivers", "BetRivers", "BR", 23.5, "1.80", .5556)),
                prop(2, "rebounds", [["PrizePicks", 6.5, "prizepicks", "", ""], ["FanDuel", 6.5, "fanduel", "1.80", "1.60"]],
                     best("fanduel", "FanDuel", "FD", 6.5, "1.80", .5556), best("prizepicks", "PrizePicks", "PP", 6.5, "", .57735))])}


def odds():
    now = datetime.now(timezone.utc)
    return {"sport": "nba", "events": {EV: {"teams": ["SAS", "BKN"], "prices": [-150.0, 130.0], "kind": "american", "source": "Book",
                                            "seen_at": (now - timedelta(minutes=2)).isoformat(), "expires_at": (now + timedelta(hours=1)).isoformat()}}}


def answers(sent):
    now = time.time()
    index = {"sport": "nba", "at": now, "source": "ESPN", "days": 120, "unit": "game", "labels": {"points": "Points", "rebounds": "Rebounds"}, "min_games": 5, "min_teams": 4,
             "players": [], "defense": [["SAS", "points", 26.4, 300, 28, 23.9, 4, 30, "", "", "nba:team:espn:24"]] + [
                 [f"T{i:02d}", "points", 24 - i / 10, 300, 28, 23.9, i if i < 4 else i + 1, 30, "", "", f"nba:team:espn:{100 + i}"] for i in range(1, 30)]}
    ok = {"state": "ok", "at": datetime.now(timezone.utc).isoformat(), "error": None}
    docs = {"board": {"sport": "nba", "version": "t1", "board_at": ok["at"], "feeds": {"prizepicks": ok, "underdog": ok}, "records": board(),
                      "platforms": {"prizepicks": {"label": "PrizePicks", "kind": "pickem"}, "underdog": {"label": "Underdog", "kind": "pickem"}, "bovada": {"label": "Bovada", "kind": "sportsbook"}}},
            "market-edge": market(), "team-odds": odds(), "research-index": index}

    def go(route):
        u = urlsplit(route.request.url)
        name = u.path.rsplit("/", 1)[-1]
        if (parse_qs(u.query).get("sport") or [""])[0] != "nba" or name not in docs:
            return route.fallback()
        sent.append(name)
        route.fulfill(status=200, content_type="application/json", body=json.dumps(docs[name]))
    return go


@pytest.fixture
def v3(env, monkeypatch):
    for k in server.DEFAULT_ON:
        monkeypatch.setenv(k, "1")
    for k in list(os.environ):
        if k.startswith(("SCOUT_BOOK_", "SCOUT_DFS_")):                                                       # these read the network
            monkeypatch.delenv(k, raising=False)
    monkeypatch.setenv("SCOUT_UI_V3", "1")
    monkeypatch.setenv("SCOUT_TOUR", "0")
    monkeypatch.delenv("SCOUT_CARDS_1223", raising=False)
    return env


def nba(browser, env, width, height=778, theme="dark", form=False, wait=CARD):
    c = context(browser, env, {"width": width, "height": height})
    c.add_init_script(f"try{{localStorage.setItem('scout-theme','{theme}')}}catch(e){{}}")
    p = c.new_page()
    p.errors, p.sent = [], []
    p.on("pageerror", lambda e: p.errors.append(str(e)))
    c.route("**/api/upgrade/**", answers(p.sent))
    p.goto(env.url + "/sports#/board?sport=nba")
    p.wait_for_selector(wait, timeout=30000)
    p.wait_for_function("!document.querySelector('#hub-rows .h-hit-wait')", timeout=20000)
    if wait == CARD:
        p.wait_for_function("/ win \\d/.test(document.querySelector('#hub-rows').innerText)", timeout=15000)       # the team price has arrived
    p.wait_for_function(f"document.querySelectorAll('#hub-rows>tr[data-record]').length>={len(board())}", timeout=15000)
    if form:
        p.locator("#u-hub .rx-tabs button[data-rid=form]").first.click()
        p.wait_for_selector("tr.pc-form", timeout=15000)
    p.evaluate("document.fonts.ready")
    p.wait_for_timeout(500)
    if SHOTS:
        Path(SHOTS).mkdir(parents=True, exist_ok=True)
        p.screenshot(path=str(Path(SHOTS) / f"cards_{'form' if form else 'board'}_{width}_{theme}.png"))
    return c, p


def card(p, name):
    return p.locator(CARD).filter(has=p.locator(".pc-name", has_text=re.compile("^" + re.escape(name) + "$")))


def clashes(p, scope):
    """text boxes that overlap. The letter's own font box hangs 6 px under its baseline line where a capital has no ink: that pair is not a clash."""
    got = p.evaluate(OVERLAP, scope)
    return got.get("n", 0), [b for b in got["bad"] if not (b[0] == "overlap" and re.fullmatch(r"[ABCD][+-]?", b[2]) and b[4] <= 6)]


def words(card_):
    return re.sub(r"\s+", " ", card_.inner_text())


def test_the_card_says_the_decision_first_and_every_number_is_the_records_own(browser, v3):
    c, p = nba(browser, v3, 402)
    try:
        t = words(card(p, "Marlon Reyes"))
        assert re.match(r"^60\.2% B Stake 0\.5U ", t), t                                        # the decision leads
        for part in ("Over 22.5 Points", "Proj 24.4 +1.9", "4/5 L5", "7/10 L10", "12/20 L20", "1/2 H2H", "18/27 SZN", "+2.5 edge", "Needs 57.7%", "Books 56.1%", "SAS 4th most allowed"):
            assert part in t, (part, t)
        # +130 against -150 with the margin taken out: 42.0%
        assert "BKN win 42.0%" in t, t
        bar = card(p, "Marlon Reyes").locator(".h-c-edge").evaluate("e=>['--us','--be','--bk'].map(k=>parseFloat(e.style.getPropertyValue(k)))")
        assert bar[2] < bar[1] < bar[0], bar                                                      # books' chance, what a pick needs, ours: in that order on one scale
        assert "Under 6.5 Rebounds" in words(card(p, "Teo Lindqvist")) and "1/5 L5" in words(card(p, "Teo Lindqvist"))   # counted on Grader's side
        assert not p.errors
    finally:
        c.close()


def test_letters_leans_and_the_small_stakes_read_as_published(browser, v3):
    c, p = nba(browser, v3, 402)
    try:
        for name, kind, want in (("Teo Lindqvist", "a", "65.5% A Stake 1U"), ("Maximiliano Featherstonehaugh-Okonkwo Jr.", "d", "51.2% D Stake 0.1U"),
                                 ("Dario Pell", "lean", "53.1% Lean Over Stake 0.5U"), ("Ike Norwood", "lean", "52.9% Lean Under Stake 0.5U")):
            x = card(p, name)
            assert f"pc-is-{kind}" in x.get_attribute("class"), (name, x.get_attribute("class"))
            assert re.sub(r"\s+", " ", x.locator(".h-c-scout").inner_text()).startswith(want), (name, x.locator(".h-c-scout").inner_text())
        assert card(p, "Dario Pell").locator("button.h-add").inner_text() == "Info"               # no saved forecast behind it: the card, never the slip
        side = words(card(p, "Sam Orly"))
        assert "Stake" not in side and "edge" not in side, side                                    # Grader's side is not offered: no stake, no edge
    finally:
        c.close()


def test_the_best_price_and_an_easier_line_are_the_servers_answer(browser, v3):
    c, p = nba(browser, v3, 402)
    try:
        easier = card(p, "Marlon Reyes").locator(".pc-books")
        assert re.sub(r"\s+", " ", easier.locator(".is-best").inner_text()) == "21.5 −110 Better line"     # FanDuel 21.5 for an Over 22.5
        assert easier.locator(".is-own .pc-mark").count() == 0 and easier.locator(".is-best").count() == 1
        own = card(p, "Teo Lindqvist").locator(".pc-books")
        assert "is-own" in own.locator(".is-best").get_attribute("class")
        assert re.sub(r"\s+", " ", own.locator(".is-best").inner_text()) == "PP Best"
        assert "Better line" not in own.inner_text()
        assert "3 books" in easier.inner_text() and "2 books" in own.inner_text()
    finally:
        c.close()


def test_a_missing_number_has_no_place_on_the_card(browser, v3):
    c, p = nba(browser, v3, 402)
    try:
        bare = card(p, "Ike Norwood")
        assert bare.locator(".h-c-hits,.pc-proj,.pc-avg").count() == 0, words(bare)
        assert bare.bounding_box()["height"] < card(p, "Marlon Reyes").bounding_box()["height"] - 14             # the card closes the gap
        for t in p.locator(CARD).all_inner_texts():
            assert not re.search(r"(^|\s)[—–-](\s|$)|undefined|NaN|null|\b0/0\b", t), t
        assert p.locator(CARD).count() == len(board())
    finally:
        c.close()


BOX = """()=>{const out=[];for(const t of document.querySelectorAll('tr.pg-card')){const r=t.getBoundingClientRect();
 for(const e of t.querySelectorAll('*')){const s=getComputedStyle(e),q=e.getBoundingClientRect();if(!q.width||!q.height||s.visibility==='hidden'||/inset\\(50%\\)/.test(s.clipPath))continue;
  if(![...e.childNodes].some(n=>n.nodeType===3&&n.textContent.trim()))continue;if(e.closest('.pc-list,[aria-hidden=true]'))continue;
  if(q.right>r.right+1||q.left<r.left-1||q.bottom>r.bottom+1||q.top<r.top-1)out.push(['outside',e.className||e.tagName,e.textContent.slice(0,30),Math.round(q.right-r.right)]);
  const px=parseFloat(s.fontSize);if(px>0&&px<11)out.push(['small',e.className||e.tagName,px,e.textContent.slice(0,30)]);}}return out.slice(0,8);}"""
TAP = """([sel])=>[...document.querySelectorAll(sel)].filter(e=>e.getClientRects().length).slice(0,6).map(e=>{e.scrollIntoView({block:'center'});const b=e.getBoundingClientRect(),x=b.left+b.width/2,y=b.top+b.height/2;
 const hit=(dx,dy)=>{const h=document.elementFromPoint(Math.min(innerWidth-1,x+dx),y+dy);return !!h&&(h===e||e.contains(h));};let w=0,h=0;for(let d=-40;d<=40;d++){if(hit(d,0))w++;if(hit(0,d))h++;}return [e.className,w,h];})"""


@pytest.mark.parametrize("width,theme,form", [(320, "dark", False), (320, "light", True), (390, "light", False), (402, "dark", False), (402, "dark", True), (430, "dark", False), (768, "light", False)])
def test_nothing_overlaps_is_cut_or_too_small(browser, v3, width, theme, form):
    c, p = nba(browser, v3, width, theme=theme, form=form)
    try:
        scope = ".rx-form tbody" if form else "#hub-rows"
        n, bad = clashes(p, scope)
        assert n > 40 and bad == [], (n, bad)
        assert p.evaluate(BOX) == []
        assert p.evaluate("document.documentElement.scrollWidth<=document.documentElement.clientWidth+1")
        for sel in ("tr.pg-card .h-add", "tr.pg-card .pc-books") if not form else ("tr.pg-card .h-add",):
            taps = p.evaluate(TAP, [sel])
            assert taps and all(w >= 44 and h >= 43 for _, w, h in taps), (sel, taps)
        for name in p.locator("tr.pg-card .pc-name").all():
            assert name.evaluate("e=>e.scrollWidth<=e.parentElement.clientWidth+1||getComputedStyle(e).display==='inline'")
        assert not p.errors
    finally:
        c.close()


def test_the_card_is_short_and_two_and_a_half_fit_the_first_screen(browser, v3):
    c, p = nba(browser, v3, 402)
    try:
        full = card(p, "Marlon Reyes").bounding_box()
        assert full["height"] <= 215, full
        first = p.locator(CARD).first.bounding_box()
        assert first["y"] <= 200, first                                                           # it was 375 to 455 before the head was two rows
    finally:
        c.close()


def test_the_two_row_head_keeps_every_control(browser, v3):
    c, p = nba(browser, v3, 402)
    try:
        head = "#hub-board-section "
        for sel in ("#hub-sports button", ".rx-tabs [data-rid=board]", ".rx-tabs [data-rid=form]", ".rx-actions [data-rx=filters]", ".pg-board-tools"):
            assert p.locator(head + sel).first.is_visible(), sel
        inside = ("#hub-platform button", "#hub-sort", ".h-viewmode [data-id=games]", "#hub-filters-toggle", "#hub-views-toggle", ".h-refresh", "#sc-bd-legend")
        for sel in inside:
            assert not p.locator(head + sel).first.is_visible(), sel
        p.locator(".pg-board-tools").click()
        for sel in inside:
            assert p.locator(head + sel).first.is_visible(), sel
        n, bad = clashes(p, "#hub-board-section")
        assert n > 40 and bad == [], (n, bad)
        p.locator(head + "#hub-sort").select_option("start")
        p.wait_for_function("document.querySelector('.pg-board-tools').textContent.includes('Start')")
        p.locator(".pg-board-tools").click()
        assert not p.locator(head + "#hub-sort").is_visible()
    finally:
        c.close()


@pytest.mark.parametrize("width", [320, 344, 360, 375, 390, 402, 414, 430])
def test_the_views_and_buttons_of_the_second_row_are_whole(browser, v3, width):
    """with the Community tab the row was too long: Explore was cut under Build, and the Filters button was an empty square"""
    c, p = nba(browser, v3, width)
    try:
        p.wait_for_selector(".rx-bar[data-community]")
        got = p.evaluate("""()=>{const seen=e=>e.getClientRects().length,t=document.querySelector('.rx-tabs'),a=[...t.children].filter(seen),b=[...document.querySelectorAll('.rx-actions>button,.pg-board-tools')].filter(seen);
          const box=[...a,...b].map(e=>e.getBoundingClientRect());
          return {tabs:a.length,over:t.scrollWidth-t.clientWidth,left:box[0].left,right:innerWidth-box[box.length-1].right,gap:Math.min(...box.slice(1).map((q,i)=>Math.round(q.left-box[i].right))),
           icons:[...document.querySelectorAll('.rx-explore svg,[data-rx=filters] svg,.pg-board-tools svg')].map(e=>e.getBoundingClientRect().width)}}""")
        assert got["tabs"] == 4 and got["over"] <= 0 and got["gap"] >= 0 and got["left"] >= 0 and got["right"] >= 0, got
        assert len(got["icons"]) == 4 and min(got["icons"]) >= 10, got
    finally:
        c.close()


def test_the_filters_in_use_stand_over_the_cards(browser, v3):
    """they stood under the last card, behind the page buttons"""
    c, p = nba(browser, v3, 402)
    try:
        p.locator(".pg-board-tools").click()
        p.locator("#hub-filters-toggle").click()
        p.locator("#hub-side").select_option("over")
        p.keyboard.press("Escape")
        p.locator(".pg-board-tools").click()
        p.wait_for_selector("#hub-chips button")
        chips, clear, first = p.locator("#hub-chips").bounding_box(), p.locator("#hub-clear").bounding_box(), p.locator(CARD).first.bounding_box()
        assert chips["y"] + chips["height"] <= first["y"] and clear["y"] + clear["height"] <= first["y"] + 1, (chips, clear, first)
        assert abs(chips["y"] + chips["height"] / 2 - clear["y"] - clear["height"] / 2) <= 4 and chips["x"] + chips["width"] <= clear["x"], (chips, clear)     # one line
        p.locator("#hub-clear").click()
        p.wait_for_function("!document.querySelector('#hub-chips button')")
        p.locator('.sc-v3-bar [data-v3="search"]').click()
        p.locator("#hub-q").fill("Reyes")
        p.wait_for_function("document.querySelector('#hub-chips [data-id=q]')")
        field, first = p.locator("#hub-q").bounding_box(), p.locator("#hub-rows").bounding_box()
        assert p.locator("#hub-chips").is_hidden() and 0 <= first["y"] - field["y"] - field["height"] <= 24, (field, first)       # the open field says it already
        assert not p.errors
    finally:
        c.close()


@pytest.mark.parametrize("width", [320, 402])
def test_the_star_and_every_tool_take_a_thumb(browser, v3, width):
    """the star was 31 px high under the next row's cell; the line of counts lay over Refresh and took its taps; the tools were 36 px high"""
    c, p = nba(browser, v3, width)
    try:
        star = p.evaluate(TAP, ["tr.pg-card .h-star"])
        assert star and all(w >= 43 and h >= 43 for _, w, h in star), star
        p.locator(".pg-board-tools").click()
        for sel in (".h-refresh", "#hub-filters-toggle", "#hub-views-toggle", "#hub-sort", "#hub-sort-dir", ".h-viewmode>button", "#hub-quick9 .h-q9", ".rx-edge-note>summary"):
            taps = p.evaluate(TAP, ["#hub-board-section " + sel])
            assert taps and all(w >= 35 and h >= 43 for _, w, h in taps), (sel, taps)
        pill = p.locator("#hub-platform>button").first.bounding_box()
        assert pill["width"] >= 44 and pill["height"] >= 44, pill
        strip = p.evaluate("(e=>[e.scrollHeight,e.clientHeight])(document.querySelector('#hub-quick9'))")
        assert strip[0] <= strip[1], strip                                                         # the larger tap area gives the strip nothing to scroll
        sent = p.sent.count("board")
        p.locator("#hub-board-section .h-refresh").click()                                         # its middle, not a script's click
        p.wait_for_timeout(1500)
        assert p.sent.count("board") > sent
    finally:
        c.close()


def test_a_wide_edge_stays_in_its_strip_on_the_narrowest_phone(browser, v3):
    c, p = nba(browser, v3, 320)
    try:
        got = p.evaluate("""()=>{const e=document.querySelector('tr.pg-card .h-edge'),b=e.querySelector('b'),strip=e.closest('td').getBoundingClientRect();b.textContent='+10.0';
          const r=e.getBoundingClientRect();return [r.left-strip.left,strip.right-r.right]}""")
        assert min(got) >= 1, got
    finally:
        c.close()


def test_undo_stands_beside_the_message(browser, v3):
    """a message of three lines ran under its own Undo button"""
    c, p = nba(browser, v3, 402)
    try:
        for name in ("Marlon Reyes", "Teo Lindqvist"):
            card(p, name).locator(".h-add").click()
            p.wait_for_function("document.querySelector('#u-toast.on .u-toast-undo')")
            p.wait_for_timeout(300)
        got = p.evaluate("""()=>{const t=document.getElementById('u-toast'),u=t.querySelector('.u-toast-undo').getBoundingClientRect(),box=t.getBoundingClientRect(),r=document.createRange();
          r.selectNodeContents([...t.childNodes].find(n=>n.nodeType===3&&n.textContent.trim()));const l=[...r.getClientRects()];
          return {lines:l.length,under:l.filter(q=>q.right>u.left+1&&q.bottom>u.top+1&&q.top<u.bottom-1).length,inside:u.top>=box.top&&u.bottom<=box.bottom&&u.right<=box.right,h:u.height}}""")
        assert got["lines"] >= 2 and got["under"] == 0 and got["inside"] and got["h"] >= 44, got
    finally:
        c.close()


def test_search_opens_from_the_top_bar_and_filters_the_cards(browser, v3):
    """Dec 23: the two-row head hid the field, so the top bar's search button did nothing"""
    c, p = nba(browser, v3, 390)
    try:
        assert not p.locator("#hub-q").is_visible()
        p.locator('.sc-v3-bar [data-v3="search"]').click()
        p.wait_for_function("document.activeElement.id==='hub-q'&&document.activeElement.getBoundingClientRect().height>=40", timeout=5000)
        field, first = p.locator("#hub-q").bounding_box(), p.locator(CARD).first.bounding_box()
        assert field["width"] > 300 and field["y"] + field["height"] <= first["y"], (field, first)
        p.locator("#hub-q").fill("Reyes")
        p.wait_for_function("[...document.querySelectorAll('#hub-rows .pc-name')].every(e=>e.textContent==='Marlon Reyes')", timeout=5000)
        assert p.locator(CARD).count() == 1 and p.locator("#hub-q").is_visible()
    finally:
        c.close()


def test_a_new_stake_reaches_the_card_on_the_next_read(browser, v3):
    """the stake is part of the card, so the row has to be drawn again when only the stake changed"""
    c, p = nba(browser, v3, 390)
    try:
        key = p.locator(CARD).filter(has=p.locator(".pc-stake")).first.get_attribute("data-record")
        stake = f"document.querySelector('#hub-rows>tr[data-record=\"{key}\"] .pc-stake')?.textContent"
        assert p.evaluate(stake) != "Stake 0.3U"

        def change(route):                                                                       # the board's next answer: the same lines, one stake changed
            box = []

            class Kept:
                request = route.request

                @staticmethod
                def fulfill(**k):
                    box.append(json.loads(k["body"]))

                @staticmethod
                def fallback():
                    box.append(None)
            answers([])(Kept)
            if not box or box[0] is None:
                return route.fallback()
            for r in box[0]["records"]:
                if "|".join((r["sport"], r["offer"]["platform"], str(r["offer"]["offer_id"]))) == key:
                    r["scout"]["units"] = 0.3
            route.fulfill(status=200, content_type="application/json", body=json.dumps(dict(box[0], version="t2")))
        p.route("**/api/upgrade/board?*", change)
        p.evaluate("document.querySelector('.h-toolbar [data-hub=refresh]').click()")
        p.wait_for_function(stake + "==='Stake 0.3U'", timeout=15000)
    finally:
        c.close()


def test_an_open_sheet_lies_over_the_tools(browser, v3):
    c, p = nba(browser, v3, 390)
    try:
        p.locator(".pg-board-tools").click()
        for sheet, toggle in (("#hub-filter-pop", "#hub-filters-toggle"), ("#hub-views-pop", "#hub-views-toggle")):
            p.locator(toggle).click()
            p.wait_for_selector(sheet, state="visible")
            under = p.evaluate("""s=>{const e=document.querySelector(s),b=e.getBoundingClientRect(),out=[];for(let y=b.top+6;y<b.bottom-6;y+=12)for(let x=b.left+12;x<b.right-12;x+=24){
                const h=document.elementFromPoint(x,y);if(h&&!e.contains(h)&&!h.closest('.h-tabbar,.sc-v3-tabs'))out.push(h.id||String(h.className));}return [...new Set(out)];}""", sheet)
            assert under == [], (sheet, under)
            p.keyboard.press("Escape")
            p.wait_for_selector(sheet, state="hidden")
    finally:
        c.close()


def test_star_add_and_card_keep_their_actions_and_the_shared_reads_stay_shared(browser, v3):
    c, p = nba(browser, v3, 402)
    try:
        x = card(p, "Marlon Reyes")
        x.locator(".h-star").click()
        p.wait_for_function("document.querySelector('#hub-rows .h-star[aria-pressed=true]')")
        x.locator(".h-player").click()
        p.wait_for_selector("#hub-detail:not([hidden])", timeout=10000)
        assert "Marlon Reyes" in p.locator("#hub-detail").inner_text()
        assert p.sent.count("research-index") == 1 and p.sent.count("team-odds") <= 2, p.sent         # once a sport, never once a card
        assert not p.errors
    finally:
        c.close()


def test_the_form_view_opens_with_the_same_decision_and_line(browser, v3):
    c, p = nba(browser, v3, 402, form=True)
    try:
        x = p.locator("tr.pc-form").filter(has_text="Marlon Reyes").first
        t = words(x)
        assert "60.2% B Stake 0.5U" in t and "Over 22.5 Points" in t and "Needs 57.7%" in t and "+2.5 edge" in t, t
        assert x.locator(".rx-rate").count() >= 4
        for r in p.locator("tr.pc-form").all_inner_texts():
            assert not re.search(r"(^|\s)[—–](\s|$)|undefined|NaN", r), r
    finally:
        c.close()


def test_a_wide_window_keeps_the_table_and_the_switch_off_brings_back_the_old_card(browser, v3, monkeypatch):
    rows = "#hub-rows>tr[data-record]"
    c, p = nba(browser, v3, 1280, 900, wait=rows)
    try:
        assert p.locator(CARD).count() == 0 and p.locator(rows + " td.h-c-market").count() == p.locator(rows).count() == len(board())
    finally:
        c.close()
    monkeypatch.setenv("SCOUT_CARDS_1223", "0")
    c, p = nba(browser, v3, 402, wait=rows)
    try:
        assert p.locator("html").get_attribute("data-pg-cards") is None
        assert p.locator(CARD).count() == 0 and p.locator(rows + " td.h-c-market").count() == p.locator(rows).count() == len(board())
        assert p.locator(".rx-form tr.pc-form").count() == 0
    finally:
        c.close()


@pytest.mark.parametrize("raw,on", [(None, True), ("1", True), ("0", False), ("false", False), (" OFF ", False), ("no", False)])
def test_the_switch_adds_one_sheet_and_one_mark(monkeypatch, raw, on):
    monkeypatch.delenv("SCOUT_CARDS_1223", raising=False) if raw is None else monkeypatch.setenv("SCOUT_CARDS_1223", raw)
    assert ui_v3.cards_on() is on
    assert (b"web/v3/cards-1223.css" in ui_v3.bundle("member.css")) is on
    assert (b"dataset.pgCards='1'" in ui_v3.head("cs2")[0]) is on
    for page in ("landing", "record"):
        assert b"pgCards" not in ui_v3.head(page)[0]
