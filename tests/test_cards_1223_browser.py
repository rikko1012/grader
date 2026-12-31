"""cards-1223 (owner 2026-12-23, "our cards should look better with better data than this", then "stop making it look vibe coded"): the
phone board's own card (web/upgrade-hub.js phoneCard, web/v3/cards-1223.css) in a real browser against the real Handler. The board, books
and team prices are fixture answers in the live shape, so every printed number can be checked: Grader's decision, its figures, recent
games, the matchup, every app's line with the best one marked, nothing invented for a missing number, one aligned grid on every card.
CARDS_1223_SHOTS=<folder> keeps a screenshot of each."""
import json
import os
import re
import sys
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
    q = lambda side, p: {"side": side, "p": p, "edge": p - BE, "books": ["FanDuel", "BetRivers", "DraftKings"]}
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
    docs = {"board": lambda: {"sport": "nba", "version": "t1", "board_at": ok["at"], "feeds": {"prizepicks": ok, "underdog": ok}, "records": board(),
                      "platforms": {"prizepicks": {"label": "PrizePicks", "kind": "pickem"}, "underdog": {"label": "Underdog", "kind": "pickem"}, "bovada": {"label": "Bovada", "kind": "sportsbook"}}},
            "market-edge": market(), "team-odds": odds(), "research-index": index}

    def go(route):
        u = urlsplit(route.request.url)
        name = u.path.rsplit("/", 1)[-1]
        if (parse_qs(u.query).get("sport") or [""])[0] != "nba" or name not in docs:
            return route.fallback()
        sent.append(name)
        route.fulfill(status=200, content_type="application/json", body=json.dumps(docs[name]() if callable(docs[name]) else docs[name]))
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
        p.wait_for_function("/ win\\s+\\d/.test(document.querySelector('#hub-rows').innerText)", timeout=15000)       # the team price has arrived
    p.wait_for_function(f"document.querySelectorAll('#hub-rows>tr[data-record]').length>={len(board())}", timeout=15000)
    if form:
        p.locator("#u-hub .rx-tabs button[data-rid=form]").first.click()
        p.wait_for_selector(".rx-form tbody tr", timeout=15000)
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


def test_every_number_on_the_card_is_the_records_own(browser, v3):
    c, p = nba(browser, v3, 402)
    try:
        p.wait_for_function("/Books\\s+\\d/.test(document.querySelector('#hub-rows').innerText)", timeout=15000)       # the books' price has arrived: a read of its own
        t = words(card(p, "Marlon Reyes"))
        assert re.match(r"^(?:MR )?Marlon Reyes Over 22\.5 G BKN vs SAS (?:[A-Z][a-z]{2} )?\S+ [AP]M Points 60\.2% B Stake 0\.5U ", t), t        # who and which bet, then Grader's answer
        # +2.5: 60.2% against the 57.7% one pick has to win; 4/5, 7/10 ... counted on Grader's side at this line
        for part in ("Edge +2.5", "Proj 24.4", "L10 avg 25.1", "Books 56.1%", "L5 4/5", "L10 7/10", "L20 12/20", "H2H 1/2", "SZN 18/27", "SAS allow 4th most"):
            assert part in t, (part, t)
        under = words(card(p, "Teo Lindqvist"))
        assert "Under 6.5" in under and "Rebounds" in under and "L5 1/5" in under, under
        assert "BKN win 42.0%" in under, under                                                    # +130 against -150 with the margin taken out
        level = card(p, "Marlon Reyes").locator(".pc-w").evaluate_all("a=>a.map(e=>e.style.getPropertyValue('--p'))")
        assert level == ["80%", "70%", "60%", "50%", "67%"], level                                # the thin line under each count is that count
        assert not p.errors
    finally:
        c.close()


def test_one_flat_card_and_one_grid_for_every_player(browser, v3):
    """owner Dec 23: "those player cards look obnoxious", "stop making it look vibe coded" """
    c, p = nba(browser, v3, 402)
    try:
        look = p.locator(CARD).evaluate_all("""a=>a.map(t=>{const s=getComputedStyle(t),x=e=>Math.round(e.getBoundingClientRect().left-t.getBoundingClientRect().left);
            return {bg:s.backgroundImage,shadow:s.boxShadow,dash:[...t.querySelectorAll('*')].some(e=>/dashed|dotted/.test(getComputedStyle(e).borderStyle)),
                    glow:[...t.querySelectorAll('*')].some(e=>!e.closest('.u-face')&&getComputedStyle(e).boxShadow!=='none'),
                    a:[...t.querySelectorAll('.h-c-scout>.pc-n')].map(x),b:[...t.querySelectorAll('.h-c-hits>.pc-n')].map(x)}})""")
        for card_ in look:
            assert card_["bg"] == "none" and card_["shadow"] == "none" and not card_["dash"] and not card_["glow"], card_
        full = next(x for x in look if len(x["a"]) == 4 and len(x["b"]) == 6)
        assert full["a"] == full["b"][2:], full                                                   # a figure stands over the count of the same column
        for card_ in look:
            assert card_["a"] == full["a"][:len(card_["a"])] and card_["b"] == full["b"][:len(card_["b"])], (card_, full)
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
        assert "Stake" not in side and "Edge" not in side, side                                    # Grader's side is not offered: no stake, no edge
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
        assert re.sub(r"\s+", " ", own.locator(".is-best").inner_text()) == "Best"
        assert "Better line" not in own.inner_text()
        for button in (easier, own):
            assert button.evaluate("""e=>{const a=e.querySelector('.is-best').getBoundingClientRect(), b=e.querySelector('strong').getBoundingClientRect(), r=e.getBoundingClientRect();
                return b.left>=r.left-1 && b.right<=r.right+1 && b.bottom<=r.bottom+1 && (a.right<=b.left || a.bottom<=b.top+1);}""")
        assert "3 books · now" in words(easier) and "2 books · now" in words(own)                 # and when this row's line was last read
    finally:
        c.close()


def test_a_missing_number_has_no_place_on_the_card(browser, v3):
    c, p = nba(browser, v3, 402)
    try:
        bare = card(p, "Ike Norwood")
        assert bare.locator(".h-c-hits").count() == 0 and not re.search(r"Proj|L10|SZN", words(bare)), words(bare)
        assert bare.bounding_box()["height"] < card(p, "Marlon Reyes").bounding_box()["height"] - 14             # the card closes the gap
        for t in p.locator(CARD).all_inner_texts():
            assert not re.search(r"(^|\s)[—–-](\s|$)|undefined|NaN|null|\b0/0\b", t), t
        assert p.locator(CARD).count() == len(board())
    finally:
        c.close()


BOX = """()=>{const out=[];for(const t of document.querySelectorAll('tr.pg-card')){const r=t.getBoundingClientRect();
 for(const e of t.querySelectorAll('*')){const s=getComputedStyle(e),q=e.getBoundingClientRect();if(!q.width||!q.height||s.visibility==='hidden'||/inset\\(50%\\)/.test(s.clipPath))continue;
  if(![...e.childNodes].some(n=>n.nodeType===3&&n.textContent.trim()))continue;if(e.closest('.pc-list,[aria-hidden=true]'))continue;
  if(q.right>r.right+1||q.left<r.left-1||q.bottom>r.bottom+(e.matches('button')?3:1)||q.top<r.top-1)out.push(['outside',e.className||e.tagName,e.textContent.slice(0,30),Math.round(q.right-r.right)]);
  const px=parseFloat(s.fontSize);if(px>0&&px<11)out.push(['small',e.className||e.tagName,px,e.textContent.slice(0,30)]);}}return out.slice(0,8);}"""
TAP = """([sel])=>[...document.querySelectorAll(sel)].filter(e=>e.getClientRects().length).slice(0,6).map(e=>{e.scrollIntoView({block:'center'});const b=e.getBoundingClientRect(),x=b.left+b.width/2,y=b.top+b.height/2;
 const hit=(dx,dy)=>{const h=document.elementFromPoint(Math.min(innerWidth-1,x+dx),y+dy);return !!h&&(h===e||e.contains(h));};let w=0,h=0;for(let d=-40;d<=40;d++){if(hit(d,0))w++;if(hit(0,d))h++;}return [e.className,w,h];})"""


@pytest.mark.parametrize("width,theme", [(320, "dark"), (375, "dark"), (390, "light"), (402, "dark"), (430, "dark"), (768, "light"), (1024, "dark")])
def test_nothing_overlaps_is_cut_or_too_small(browser, v3, width, theme):
    c, p = nba(browser, v3, width, theme=theme)
    try:
        n, bad = clashes(p, "#hub-rows")
        assert n > 40 and bad == [], (n, bad)
        assert p.evaluate(BOX) == []
        assert p.evaluate("document.documentElement.scrollWidth<=document.documentElement.clientWidth+1")
        for sel in ("tr.pg-card .h-add", "tr.pg-card .h-star", "tr.pg-card .pc-books"):
            taps = p.evaluate(TAP, [sel])
            assert taps and all(w >= 44 and h >= 43 for _, w, h in taps), (sel, taps)
        for name in p.locator("tr.pg-card .pc-name").all():
            assert name.evaluate("e=>e.scrollWidth<=e.parentElement.clientWidth+1||getComputedStyle(e).display==='inline'")
        assert not p.errors
    finally:
        c.close()


@pytest.mark.parametrize("width", [320, 360, 402, 768])
def test_a_long_figure_keeps_clear_of_the_next_one(browser, v3, width):
    """a card without H2H and season counts has "#10 of 23" in a narrow column: it read "#10 of 2367.9%" """
    c, p = nba(browser, v3, width)
    try:
        gaps = p.evaluate("""()=>{const n=(a,b)=>`<span class="pc-n"><small>${a}</small><b>${b}</b></span>`,t=document.querySelector('tr.pg-card .h-c-hits');
          while(t.children.length>3)t.lastElementChild.remove();
          t.insertAdjacentHTML('beforeend',n('In match','#10<i> of 23</i>')+n('DET win','67.9%')+`<span class="pc-n pc-n-opp"><small>NYG allow</small><b>14th most</b></span>`);
          const box=e=>{const r=document.createRange();r.selectNodeContents(e);return r.getBoundingClientRect()},a=[...t.children].filter(e=>e.getClientRects().length).map(e=>box(e.querySelector('b,.h-hit')));
          return [...a.slice(1).map((q,i)=>Math.round(q.left-a[i].right)),Math.round(t.closest('tr').getBoundingClientRect().right-a[a.length-1].right)]}""")
        assert len(gaps) == (5 if width == 320 else 6) and all(g >= 5 for g in gaps), gaps
    finally:
        c.close()


@pytest.mark.parametrize("width", [320, 351, 360, 390, 402, 700])
def test_the_stake_is_whole_on_every_phone(browser, v3, width):
    """on phones up to 374 px and on 700 px wide screens a card read "Stake 0..."; the smaller cards of a player's other props are checked too"""
    c, p = nba(browser, v3, width)
    try:
        for sub in (False, True):
            gap = p.evaluate("""sub=>{const t=[...document.querySelectorAll('tr.pg-card')].find(t=>/0\\.5U/.test(t.querySelector('.pc-stake')?.textContent||'')&&!t.matches('.pc-is-lean'));t.classList.toggle('is-sub',sub);
              const s=t.querySelector('.pc-stake'),r=document.createRange();r.selectNodeContents(s);
              return Math.round((t.querySelector('.h-c-scout>.pc-n').getBoundingClientRect().left-r.getBoundingClientRect().right)*10)/10}""", sub)
            assert gap >= 3, (sub, gap)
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


@pytest.mark.parametrize("width", [320, 344, 360, 375, 390, 402, 414, 430, 440, 460])
def test_the_views_and_buttons_of_the_second_row_are_whole(browser, v3, width):
    """with the Community tab the row was too long: Explore was cut under Build, and the Filters button was an empty square"""
    c, p = nba(browser, v3, width)
    try:
        p.wait_for_selector(".rx-bar[data-community]")
        got = p.evaluate("""()=>{const seen=e=>e.getClientRects().length,t=document.querySelector('.rx-tabs'),a=[...t.children].filter(seen),b=[...document.querySelectorAll('.rx-actions>button,.pg-board-tools')].filter(seen);
          const box=[...a,...b].map(e=>e.getBoundingClientRect()),says=e=>[...e.querySelectorAll('svg')].some(q=>q.getBoundingClientRect().width>=10)||parseFloat(getComputedStyle(e).fontSize)>0&&e.innerText.trim();
          return {tabs:a.length,over:t.scrollWidth-t.clientWidth,left:box[0].left,right:innerWidth-box[box.length-1].right,gap:Math.min(...box.slice(1).map((q,i)=>Math.round(q.left-box[i].right))),
           empty:[...a,...b].filter(e=>!says(e)).map(e=>e.className||e.dataset.rx||e.dataset.rid)}}""")
        assert got["tabs"] == 4 and got["over"] <= 0 and got["gap"] >= 0 and got["left"] >= 0 and got["right"] >= 0, got
        assert got["empty"] == [], got
        if width <= 374:
            # The labels need their own air even when all the controls fit.
            gap = p.locator('.rx-tabs [data-rid]').evaluate_all("""buttons => {
              const boxes = buttons.filter(b => b.offsetWidth && ['board','form','community'].includes(b.dataset.rid))
                .map(b => { const range = document.createRange(); range.selectNodeContents(b); return range.getBoundingClientRect(); });
              return boxes.length === 3 ? Math.min(boxes[1].left-boxes[0].right, boxes[2].left-boxes[1].right) : 0;
            }""")
            assert gap >= 7, gap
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
def test_every_tool_takes_a_thumb(browser, v3, width):
    """the line of counts lay over Refresh and took its taps; the tools were 36 px high"""
    c, p = nba(browser, v3, width)
    try:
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


def test_a_new_stake_reaches_the_card_on_the_next_read(browser, v3, monkeypatch):
    """the stake is part of the card, so the row has to be drawn again when only the stake changed"""
    c, p = nba(browser, v3, 390)
    try:
        stake = "document.querySelector('#hub-rows>tr[data-record=\"nba|prizepicks|o1\"] .pc-stake')?.textContent"
        assert p.evaluate(stake) == "Stake 0.5U"
        rows = [dict(r, scout=dict(r["scout"], units=.3)) if r["offer"]["offer_id"] == "o1" else r for r in board()]
        monkeypatch.setattr(sys.modules[__name__], "board", lambda: rows)
        p.evaluate("document.querySelector('.h-toolbar [data-hub=refresh]').click()")
        p.wait_for_function(stake + "==='Stake 0.3U'", timeout=15000)
    finally:
        c.close()


CUT = """names=>{const rows=[...document.querySelectorAll('#hub-rows>tr.pg-card .pc-l2 small')];
 rows.forEach((s,i)=>{s.innerHTML=['FW',names[i%names.length],'Sun 10:30 AM'].map(x=>`<span>${x}</span>`).join('');s.nextElementSibling.textContent='Shots Attempted';});
 return rows.flatMap(s=>[...s.children].map(x=>Math.round(x.getBoundingClientRect().right-s.getBoundingClientRect().right)))}"""


@pytest.mark.parametrize("width", [320, 402, 768])
def test_a_long_match_is_never_cut_in_a_word(browser, v3, width):
    """a 320 px phone read "Everton vs Sunderlar" and "Man United vs Nott'm": the match is wrapped instead"""
    c, p = nba(browser, v3, width)
    try:
        past = p.evaluate(CUT, ["Everton vs Sunderland", "Man United vs Nott\u2019m Forest", "Wanderers vs Newcastle"])
        assert len(past) >= 21 and max(past) <= 1, past
        assert p.evaluate("document.documentElement.scrollWidth<=document.documentElement.clientWidth+1")
    finally:
        c.close()


def test_a_card_drawn_again_is_never_empty_and_keeps_its_photo(browser, v3, monkeypatch):
    """a card whose figures changed was replaced by one with nothing in it for a frame (content-visibility), then showed the initials again"""
    c, p = nba(browser, v3, 402)
    try:
        p.evaluate("""()=>{const row=()=>document.querySelector('#hub-rows>tr[data-record="nba|prizepicks|o1"]');row().dataset.faceId||(row().dataset.faceId='x');
          row().querySelector('.u-face').classList.add('v3f-on');window.__face=row().querySelector('.u-face');window.__seen=[];
          new MutationObserver(l=>{for(const m of l)for(const n of m.addedNodes)if(n.nodeType===1&&n.matches('tr.pg-card'))
            window.__seen.push([n.dataset.record,n.querySelector('.pc-name').checkVisibility({contentVisibilityAuto:true}),n.contains(window.__face)])}).observe(document.getElementById('hub-rows'),{childList:true})}""")
        rows = [dict(r, scout=dict(r["scout"], units=.3)) if r["offer"]["offer_id"] == "o1" else r for r in board()]
        monkeypatch.setattr(sys.modules[__name__], "board", lambda: rows)
        p.evaluate("document.querySelector('.h-toolbar [data-hub=refresh]').click()")
        p.wait_for_function("document.querySelector('#hub-rows>tr[data-record=\"nba|prizepicks|o1\"] .pc-stake')?.textContent==='Stake 0.3U'", timeout=15000)
        seen = p.evaluate("window.__seen")
        assert seen and all(drawn for _, drawn, _ in seen), seen
        assert [face for k, _, face in seen if k == "nba|prizepicks|o1"][0], seen
    finally:
        c.close()


def test_the_form_view_prints_the_boards_stake(browser, v3, monkeypatch):
    """one stake per line: a line the every-prop rule stakes (the model's own stake is 0) read "0U" in the Form view and 0.5U on the board"""
    rows = [dict(r, scout=dict(r["scout"], units_model=0.0)) for r in board()]
    monkeypatch.setattr(sys.modules[__name__], "board", lambda: rows)
    c, p = nba(browser, v3, 402, form=True)
    try:
        texts = [re.sub(r"\s+", " ", t) for t in p.locator(".rx-form tbody tr").all_inner_texts()]
        for name, says in (("Marlon Reyes", "B · 0.5U"), ("Teo Lindqvist", "A · 1U"), ("Maximiliano", "D · 0.1U")):
            assert says in next(t for t in texts if name in t), texts
        assert not any("0U" in t.replace("0.0U", "") and " 0U" in t for t in texts), texts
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


def test_the_form_view_keeps_its_own_cards(browser, v3):
    """the owner's own direction for the cards: this sheet leaves them alone"""
    c, p = nba(browser, v3, 402, form=True)
    try:
        assert p.locator(".rx-form tr.pg-card").count() == 0
        t = words(p.locator(".rx-form tbody tr").filter(has_text="Marlon Reyes").first)
        assert "Over 22.5" in t and "60.2%" in t and "4/5" in t, t
        assert not re.search(r"cards-1223|pg-card", p.locator(".rx-form").first.evaluate("e=>e.outerHTML"))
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


def test_an_opponent_list_that_was_not_built_yet_is_asked_for_again_on_an_untouched_board(browser, v3, monkeypatch):
    """the first minutes after a start: the empty answer stood for 30 minutes on a page nobody touched"""
    made = answers
    asked = []

    def first_empty(sent):
        go = made(sent)

        def route(r):
            if "research-index" in r.request.url:
                asked.append(r)
                if len(asked) == 1:                                # a restart: the first ask is refused, the second meets an empty list
                    return r.fulfill(status=502, body="")
                if len(asked) == 2:
                    return r.fulfill(json={"sport": "nba", "at": None, "players": [], "defense": [], "labels": {}})
            return go(r)
        return route
    monkeypatch.setattr(sys.modules[__name__], "answers", first_empty)

    class Quick:                                                   # the 45 to 60 s wait passes in 2.5 s
        def new_context(self, **kw):
            c = browser.new_context(**kw)
            c.add_init_script("{const st=window.setTimeout;window.setTimeout=(f,t,...a)=>st(f,t>=45000&&t<=60000?2500:t,...a);}")
            return c
    c, p = nba(Quick(), v3, 402)
    try:
        assert len(asked) <= 2 and "allow" not in words(card(p, "Marlon Reyes"))
        p.wait_for_function("/SAS allow/.test(document.querySelector('#hub-rows').innerText)", timeout=10000)
        assert len(asked) == 3 and not p.errors, (len(asked), p.errors)
        p.wait_for_timeout(3500)
        assert len(asked) == 3                                     # a list that is there is not asked again
    finally:
        c.close()


SPANS = """() => [...document.querySelectorAll('#hub-rows>tr[data-record] .h-strip')].map(s => [...s.querySelectorAll('.h-hit')].map(h => {
  const r = document.createRange(); r.selectNodeContents(h);
  const a = [...r.getClientRects()].filter(q => q.width); return [h.textContent, Math.min(...a.map(q => q.left)), Math.max(...a.map(q => q.right))]; }))"""
HEADS = """() => { const mid = n => { const b = n.getBoundingClientRect(); return b.left + b.width / 2; };
  return [[...document.querySelectorAll('.h-strip-th')].map(mid), [...document.querySelector('#hub-rows>tr[data-record] .h-strip').children].map(mid)]; }"""


@pytest.mark.parametrize("width", [1101, 1180, 1181, 1240, 1241, 1280, 1400, 1401, 1920])
def test_a_season_of_160_games_keeps_clear_of_the_h2h_count(browser, v3, monkeypatch, width):
    """afterreview-1225: on the wide board "124/160" stood on the H2H count beside it"""
    real = board

    def long_season():
        rows = [r for r in real() if r["history"]]
        for r in rows:
            r["history"].update(l5=tally(5, 0), l10=tally(10, 0), l20=tally(16, 4), h2h=dict(tally(10, 2), opponent="SAS"), season=dict(tally(124, 36), season="2027"))
        return rows + [r for r in real() if not r["history"]]
    monkeypatch.setitem(globals(), "board", long_season)
    c, p = nba(browser, v3, width, 900, wait="#hub-rows>tr[data-record]")
    try:
        rows = [r for r in p.evaluate(SPANS) if r[-1][0].endswith("/160")]
        assert len(rows) >= 5, rows
        for r in rows:
            gaps = [b[1] - a[2] for a, b in zip(r, r[1:])]
            assert len(r) == 5 and min(gaps) >= 1.5, (r, gaps)
        head, cells = p.evaluate(HEADS)
        # Two elements hidden with display:none also have matching centres.
        assert len(head) == len(cells) == 5 and min(*head, *cells) > 0, (head, cells)
        assert max(abs(a - b) for a, b in zip(head, cells)) < 1, (head, cells)           # each count stays under its own heading
        assert not p.errors
    finally:
        c.close()


OPEN = """i => { const n = [...document.querySelectorAll('#hub-rows>tr[data-record]:not(.is-sub)')][i], d = document.querySelector('#hub-detail');
  return !document.querySelector('#hub-card').hidden && d.dataset.id === n.dataset.record && !!d.querySelector('.h-card-head h3'); }"""
RING = """() => { const n = document.activeElement, s = getComputedStyle(n), r = n.getBoundingClientRect(), o = parseFloat(s.outlineOffset) + parseFloat(s.outlineWidth);
  const card = n.closest('tr').getBoundingClientRect();
  return {on: n.className, row: [...document.querySelectorAll('#hub-rows>tr[data-record]:not(.is-sub)')].indexOf(n.closest('tr')), line: s.outlineStyle, width: s.outlineWidth, inside: r.left - o >= card.left - .5 && r.right + o <= card.right + .5 && r.top - o >= card.top - .5}; }"""


@pytest.mark.parametrize("width", [402, 900])
def test_the_keys_show_which_card_they_are_on(browser, v3, width):
    """afterreview-1225: the card's reset had taken the focus ring off the row a member steps to"""
    c, p = nba(browser, v3, width)
    try:
        p.keyboard.press("Tab")
        for what in (".h-player", ".h-star", ".h-add"):
            p.locator("#hub-rows>tr.pg-card " + what).first.focus()
            s = p.evaluate(RING)
            assert s["line"] == "solid" and s["width"] == "2px" and s["inside"], (what, s)
        p.locator("#hub-rows>tr.pg-card .h-player").first.focus()                # through an open card, one player on with Right
        p.keyboard.press("Enter")
        p.wait_for_function(OPEN, arg=0)
        p.keyboard.press("ArrowRight")
        p.wait_for_function(OPEN, arg=1)
        p.keyboard.press("Escape")
        p.wait_for_function("document.querySelector('#hub-card').hidden")
        p.wait_for_function("document.activeElement.classList.contains('h-player')")
        s = p.evaluate(RING)
        assert s["row"] == 1 and s["line"] == "solid", s                        # the row that was open last has it
        assert not p.errors
    finally:
        c.close()
