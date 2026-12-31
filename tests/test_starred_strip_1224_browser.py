"""My picks, the starred players (launch 1225 review): one quiet row under the open picks, made only of what the boards already read say.
Nothing is drawn before a board is in or when no starred player has an open standard line, and no sentence says so. A chip is the
player's own board row: the graded standard line, its side, letter or Lean and chance, and the app; never a goblin, demon, alternate, held,
started or hidden-app line. A tap opens the card over My picks and leaves the board's sport and search alone. Chromium and WebKit, the app's
page size and a computer, the real Handler, the NBA board a fixture answer. STAR_SHOTS=<folder> keeps pictures."""
import json
import os
from datetime import datetime, timedelta, timezone
from pathlib import Path
from urllib.parse import parse_qs, urlsplit

import pytest

import server
import whop_auth
from tests.test_app_frame_1222_browser import APP, SAFARI
from tests.test_cards_1223_browser import answers, record
from tests.test_upgrade_browser import env, sync_api, OWNER  # noqa: F401

STRIP = "#hub-picks-section .v3c-starred"
PAGES = [pytest.param((APP, 536, 1037), id="app"), pytest.param((SAFARI, 402, 700), id="phone"), pytest.param((None, 1366, 850), id="computer")]
CHIPS = f"[...document.querySelectorAll('{STRIP} button')].map(b => [...b.querySelectorAll('b,i,em,small')].map(n => n.textContent))"
PAST = (datetime.now(timezone.utc) - timedelta(minutes=9)).strftime("%Y-%m-%dT%H:%M:%SZ")
STD = {"std": {"line": 22.5, "text": "Graded at 22.5"}, "hold": {"short": "Graded at 22.5", "reason": "Grader grades the standard line."}}


@pytest.fixture(scope="module", params=["chromium", "webkit"])
def engine(request):
    with sync_api.sync_playwright() as pw:
        try:
            b = getattr(pw, request.param).launch()
        except sync_api.Error as e:
            pytest.skip(f"{request.param} missing: {e}")
        yield b
        b.close()


def line(n, name, oid, app="prizepicks", **more):
    offer = dict({"offer_id": oid, "revision": "d" + oid}, **more.pop("offer", {}))
    return record(n, name, app=app, offer=offer, **more)


def mine(member="x"):
    def pick(i, status, slip):
        return {"id": f"r{i}", "slip_id": slip, "status": status, "sport": "nba", "platform": "prizepicks", "platform_label": "PrizePicks", "player": f"Pick {i}", "nick": f"pick{i}", "team": "BKN",
                "side": "over", "scout_side": "over", "line": 10.5, "stat_label": "Points", "period_label": "Full game", "line_type": "standard", "matchup": "SAS at BKN", "grade": "B",
                "displayed_p": .55, "projection": 12.0, "units": .5, "tracked_at": PAST, "timeline": []}
    slip = lambda i, c: {"slip_id": i, "platform": "prizepicks", "entry_type": "power", "tracked_at": PAST, "counts": c}
    return {"member": member, "rev": 1, "as_of": PAST, "next_before": None, "by_sport": [], "by_platform": [], "by_version": [], "receipts": [pick(1, "pending", "s1"), pick(2, "hit", "s2")],
            "slips": [slip("s1", {"pending": 1}), slip("s2", {"hit": 1})],
            "record": {"hit": 1, "miss": 0, "push": 0, "void": 0, "pending": 1, "decided": 1, "hit_rate": 1.0, "picks": 2, "matches": 2, "dupes": 0, "label": "", "rule": "", "scope": ""}}


@pytest.fixture
def open_page(engine, env, monkeypatch):  # noqa: F811
    for k in server.DEFAULT_ON:
        monkeypatch.setenv(k, "1")
    for k in list(os.environ):
        if k.startswith(("SCOUT_BOOK_", "SCOUT_DFS_")):                       # these read the network
            monkeypatch.delenv(k, raising=False)
    for k, v in {"SCOUT_UI_V3": "1", "SCOUT_CLASSIC_BOARD": "0", "SCOUT_MY_SPORTS_ASK": "0", "SCOUT_APP_FEEL": "1", "SCOUT_CARD_LAYOUT": "3", "SCOUT_WORKSPACE_V2": "1"}.items():
        monkeypatch.setenv(k, v)
    monkeypatch.delenv("SCOUT_CARDS_1223", raising=False)
    opened = []

    def go(records, stars, kind=(APP, 536, 1037), path="/#/picks", hide=(), tracked=False, hold=False, theme="dark"):
        monkeypatch.setattr("tests.test_cards_1223_browser.board", lambda: records)
        ua, w, h = kind
        ctx = engine.new_context(viewport={"width": w, "height": h}, has_touch=w < 1000, reduced_motion="reduce", **({"user_agent": ua} if ua else {}))
        opened.append(ctx)
        ctx.route("https://**/*", lambda route: route.abort())
        ctx.add_cookies([{"name": whop_auth.COOKIE, "value": f"good-{OWNER}", "url": env.url}])
        ctx.add_init_script("try{localStorage.setItem('scout-tour-v1','seen');localStorage.setItem('scout-theme','" + theme + "')}catch(e){}")
        p = ctx.new_page()
        p.errors, p.sent, p.held, p.reads = [], [], [], []
        p.on("pageerror", lambda e: p.errors.append(str(e)) if "ResizeObserver" not in str(e) else None)
        p.on("request", lambda q: p.reads.append(q.url.split("/api/upgrade/")[-1]) if "/api/upgrade/" in q.url else None)
        p.set_default_timeout(15000)
        nba = answers(p.sent)

        def free():
            p.freed = True
            for r in p.held:
                nba(r) if hold == "nba" else r.continue_()
        p.freed, p.free = False, free

        def api(route):
            u = route.request.url.split("/api/upgrade/")[-1]
            # A chip and its detail must read the same fixture. The separate local
            # sports server has no offers by these IDs and correctly replies 404.
            if u.startswith("line?"):
                q = parse_qs(urlsplit(route.request.url).query)
                matches = [r for r in records if q.get("sport") == [r["sport"]] and q.get("book") == [r["offer"]["platform"]]
                           and q.get("id") == [r["offer"]["offer_id"]]]
                if len(matches) != 1:
                    return route.fulfill(status=404, json={"error": "not found"})
                return route.fulfill(json={"record": matches[0], "books": [], "history": {}})
            if hold and not p.freed and u.startswith("board") and (u + "&").startswith("board?sport=nba&") == (hold == "nba") and (hold == "nba" or "sport=" not in u):
                p.held.append(route)
            else:
                nba(route)

        def state(route):
            if route.request.method != "GET":
                return route.fulfill(status=200, content_type="application/json", body='{"rev":2}')
            route.fulfill(status=200, content_type="application/json", body=json.dumps({"rev": 1, "slip": None, "views": None, "watch": None, "studio": None,
                          "prefs": {"researchHub": {"watch": list(stars), "apps": {"order": [], "hide": list(hide)}}}}))
        ctx.route("**/api/upgrade/**", api)
        ctx.route("**/api/upgrade/state", state)
        if tracked:
            def picks(route):
                doc = route.fetch().json()
                route.fulfill(status=200, content_type="application/json", body=json.dumps(mine(doc["member"])))
            ctx.route("**/api/upgrade/mine*", picks)
        p.goto(env.url + path)
        p.wait_for_function("window.GraderBell && GraderBell().watch.length === " + str(len(stars)))
        return p

    yield go
    for ctx in opened:
        ctx.close()


def read(p, sport="nba"):
    """that sport's board is in, and the page has had time to draw what follows from it"""
    p.wait_for_function(f"GraderBell().records.some(r => r.sport === '{sport}')")
    p.wait_for_function("document.querySelector('#hub-picks-body .h-empty, #hub-picks-body .u-pick')")
    p.wait_for_timeout(300)


def to(p, section):
    p.evaluate("s => document.querySelector(`#u-hub [data-hub=section][data-id=${s}]`).click()", section)
    p.wait_for_function("s => !document.querySelector(`#hub-${s}-section`).hidden", arg=section)
    p.wait_for_timeout(300)


def silent(p):
    assert p.locator(STRIP).count() == 0
    said = p.locator("#hub-picks-section").inner_text()
    assert "Starred" not in said and "open lines" not in said, said


@pytest.mark.parametrize("kind", PAGES)
def test_cold_start_draws_nothing_until_the_board_is_in(open_page, kind):
    p = open_page([line(1, "Marlon Reyes", "a", p=.602)], ["nba|player1", "nba|player77"], kind, hold="nba")
    p.wait_for_selector("#hub-picks-body .h-empty")
    p.wait_for_timeout(900)
    assert p.held, "the NBA board was asked for and has not answered"
    silent(p)
    asked = [u for u in p.reads if u.startswith("board")]
    p.free()
    p.wait_for_selector(STRIP)
    assert p.evaluate(CHIPS) == [["Marlon Reyes", "B", "60.2%", "Over 22.5 Points · PrizePicks"]]          # the other star has no line: no chip, no word
    assert [u for u in p.reads if u.startswith("board")] == asked, "the row asks the server for nothing"
    assert p.errors == []


def test_a_sport_not_read_yet_shows_nothing_and_comes_with_its_board(open_page, env):  # noqa: F811
    p = open_page([line(1, "Marlon Reyes", "a", p=.602)], ["cs2|vargo"], path="/#/board?sport=nba", hold="cs2")
    p.wait_for_selector("#hub-rows>tr[data-record]")
    p.wait_for_timeout(600)
    to(p, "picks")
    read(p)
    assert not p.evaluate("GraderBell().records.some(r => r.sport === 'cs2')"), "CS2 has not answered this visit"
    silent(p)
    to(p, "board")
    p.evaluate("document.querySelector('#hub-sports [data-hub=sport][data-id=cs2]').click()")
    p.wait_for_timeout(300)
    assert p.held
    to(p, "picks")
    silent(p)
    p.free()                                                                       # the page stands on My picks while the board comes in
    p.wait_for_selector(STRIP)
    p.wait_for_function("GraderBell().records.some(r => r.sport === 'cs2')")
    chips = p.evaluate(CHIPS)
    row = p.evaluate("""() => { const k = document.querySelector('.v3c-star-chip').dataset.star, r = GraderBell().records.find(r => GraderBell().key(r) === k);
      return [r.player.key, r.scout.side, r.offer.line, r.offer.platform_label, r.market.line_type, !!r.scout.hold]; }""")
    assert len(chips) == 1 and row[0] == "vargo" and row[4:] == ["standard", False]
    assert f"{row[1].title()} {row[2]:g} " in chips[0][-1] and chips[0][-1].endswith(row[3]), (chips, row)


def test_the_standard_line_of_the_board_row_never_a_side_line(open_page):
    """player 1: a standard line and three side lines with higher chances. Player 2 has a letter and a better Lean. Player 3 has a push share."""
    rows = [line(1, "Marlon Reyes", "std", p=.544, grade="C"),
            line(1, "Marlon Reyes", "alt", app="bovada", line=16.5, p=.915, grade=None, market={"line_type": "alternate"}, scout=STD),
            line(1, "Marlon Reyes", "gob", line=17.5, p=.822, grade=None, market={"line_type": "goblin"}, scout=STD),
            line(1, "Marlon Reyes", "poly", app="underdog", line=18.5, p=.787, grade=None, scout=STD),
            line(1, "Marlon Reyes", "scorcher", app="underdog", line=30.5, p=.7, grade="D", market={"line_type": "over only"}, offer={"under": {"offered": False}}),
            line(2, "Teo Lindqvist", "book", app="bovada", line=6.5, p=.7, grade="A", stat="rebounds", label="Rebounds"),
            line(2, "Teo Lindqvist", "lean", line=8.5, p=.58, grade="Lean", side="under", stat="assists", label="Assists"),
            line(3, "Dario Pell", "push", line=20, p=.5, grade="Lean", scout={"shown": {"basis": "excl_push", "p_side": .5349, "p_over": .5349, "p_under": .4651, "p_push": .065}})]
    p = open_page(rows, ["nba|player1", "nba|player2", "nba|player3"])
    p.wait_for_selector(STRIP)
    assert p.evaluate(CHIPS) == [["Marlon Reyes", "C", "54.4%", "Over 22.5 Points · PrizePicks"],
                                 ["Teo Lindqvist", "58.0%", "Lean Under 8.5 Assists · PrizePicks"],          # the app's own line before a sportsbook's
                                 ["Dario Pell", "53.5%", "Lean Over 20 Points · PrizePicks"]]                 # the chance the row prints on a whole line
    assert p.errors == []


@pytest.mark.parametrize("kind", PAGES)
def test_the_chip_is_the_players_best_letter_and_its_card_is_that_same_line(open_page, kind):
    """small-next-1225. The board's first row of a player follows the sort the member chose (the edge, the chance, the start); the chip does not:
    the best letter, then the higher chance (upgrade-hub.js starLines). So the two can name different props, and the opened card is the chip's."""
    rows = [line(1, "Marlon Reyes", "pts", p=.581, grade="Lean"), line(1, "Marlon Reyes", "reb", line=6.5, p=.556, grade="B", side="under", stat="rebounds", label="Rebounds"),
            line(1, "Marlon Reyes", "ast", app="underdog", line=4.5, p=.552, grade="B-", stat="assists", label="Assists"),
            line(2, "Teo Lindqvist", "tpts", p=.571, grade="Lean"), line(2, "Teo Lindqvist", "treb", app="underdog", line=8.5, p=.61, grade="B", stat="rebounds", label="Rebounds")]
    p = open_page(rows, ["nba|player1", "nba|player2"], kind, path="/#/board?sport=nba")
    p.wait_for_selector("#hub-rows>tr[data-record]")
    p.wait_for_timeout(500)
    first = lambda: p.evaluate("""() => { const G = GraderBell(), k = [...document.querySelectorAll('#hub-rows>tr[data-record]')].map(t => t.dataset.id), r = k.map(x => G.records.find(r => G.key(r) === x)).find(r => r.player.name === 'Marlon Reyes');
      return r.market.stat; }""")
    lead = {}
    for sort in ("chance", "grade"):
        p.evaluate("s => { const e = document.querySelector('#hub-sort'); e.value = s; e.dispatchEvent(new Event('change', {bubbles: true})); }", sort)
        p.wait_for_timeout(400)
        lead[sort] = first()
        to(p, "picks")
        p.wait_for_selector(STRIP)
        assert p.evaluate(CHIPS) == [["Marlon Reyes", "B", "55.6%", "Under 6.5 Rebounds \u00b7 PrizePicks"], ["Teo Lindqvist", "B", "61.0%", "Over 8.5 Rebounds \u00b7 Underdog"]], sort
        for n, (name, prop, side, pct, app) in enumerate([("Marlon Reyes", "Rebounds", "Under 6.5", "55.6%", "PrizePicks"), ("Teo Lindqvist", "Rebounds", "Over 8.5", "61.0%", "Underdog")]):
            chip = p.locator(STRIP + " button").nth(n)
            key = chip.get_attribute("data-star")
            chip.click()
            # Wait for the confirmed card. The first paint can still be the board preview.
            p.wait_for_function("""id => {
                const r = document.querySelector('#hub-detail .h-card-head')?.__v3Card?.doc?.record;
                return r && [r.sport,r.offer.platform,r.offer.offer_id].join('|') === id;
            }""", arg=key)
            p.wait_for_selector("#hub-detail>#hub-decision.v3p-line")
            head, pick = p.locator("#hub-card-title").inner_text(), p.locator("#hub-decision").inner_text()
            assert p.evaluate("document.querySelector('#hub-detail').dataset.id") == key
            assert name in head and prop in head and side in pick and pct in pick and app in pick, (sort, head, pick)
            if n == 0 and sort == "chance" and os.environ.get("STAR_SHOTS"):
                Path(os.environ["STAR_SHOTS"]).mkdir(parents=True, exist_ok=True)
                p.wait_for_timeout(600)
                p.screenshot(path=str(Path(os.environ["STAR_SHOTS"]) / f"5-card-of-the-chip-{kind[1]}.png"))
            p.evaluate("document.querySelector('#hub-detail [data-hub=card-close]').click()")
            p.wait_for_function("document.querySelector('#hub-card').hidden")
            p.wait_for_timeout(300)
            if n == 0 and sort == "chance" and os.environ.get("STAR_SHOTS"):
                p.screenshot(path=str(Path(os.environ["STAR_SHOTS"]) / f"5-chips-{kind[1]}.png"))
        to(p, "board")
    assert lead == {"chance": "points", "grade": "rebounds"} and p.errors == []


@pytest.mark.parametrize("failure, warning", [("missing", "could not be verified"), ("changed", "line changed")])
def test_starred_chip_drops_the_preview_after_failed_verification(open_page, failure, warning):
    r = line(1, "Marlon Reyes", "reb", line=6.5, p=.556, grade="B", side="under", stat="rebounds", label="Rebounds")
    p = open_page([r], ["nba|player1"])
    p.wait_for_selector(STRIP)

    def disagree(route):
        if failure == "missing":
            return route.fulfill(status=404, json={"error": "not found"})
        changed = dict(r, offer=dict(r["offer"], revision="new", line=7.5))
        return route.fulfill(json={"record": changed, "history": {}, "books": []})

    p.route("**/api/upgrade/line?*", disagree)
    p.locator(STRIP + " button").first.click()
    p.wait_for_function("""msg => document.querySelector('#hub-detail .h-research-warning')?.innerText.includes(msg)""", arg=warning)
    assert not p.locator("#hub-decision").inner_text().strip()
    assert not p.locator('#hub-card [data-hub=detail-add]:visible, #hub-card [data-v3p=add]:visible').count()
    assert p.errors == []


def test_a_star_on_either_app_id_of_one_athlete_lights_the_card_and_one_tap_clears_it(open_page):
    """PC-02: two apps' ids the server proved to be one athlete are one card; the stars saved before that stay on it and come off together."""
    rows = [line(1, "Marlon Reyes", "pp", p=.602, player={"group": "nba:one"}),
            line(2, "Marlon Reyes", "ud", app="underdog", line=23.5, p=.55, grade="C", player={"group": "nba:one"}), line(3, "Dario Pell", "x", p=.54)]
    star = "[...document.querySelectorAll('#hub-rows [data-hub=watch]')].map(b => [b.getAttribute('aria-label').includes('Reyes'), b.getAttribute('aria-pressed')])"
    p = open_page(rows, ["nba|player2"], path="/#/board?sport=nba")
    p.wait_for_selector("#hub-rows [data-hub=watch]")
    p.wait_for_timeout(500)
    assert [s for s in p.evaluate(star) if s[0]] == [[True, "true"]], p.evaluate(star)            # one card, lit by the other app's star
    tap = "[...document.querySelectorAll('#hub-rows [data-hub=watch]')].find(b => b.getAttribute('aria-label').includes('Reyes')).click()"
    p.evaluate(tap)
    assert p.evaluate("GraderBell().watch") == [] and [s for s in p.evaluate(star) if s[0]] == [[True, "false"]]
    p.evaluate(tap)
    assert sorted(p.evaluate("GraderBell().watch")) == ["nba|player1", "nba|player2"]
    to(p, "picks")
    p.wait_for_selector(STRIP)
    assert p.evaluate(CHIPS) == [["Marlon Reyes", "B", "60.2%", "Over 22.5 Points \u00b7 PrizePicks"]] and p.errors == []         # one athlete, one chip


def test_held_started_withheld_not_offered_and_hidden_lines_make_no_row(open_page):
    out = {"hold": {"short": "Ruled out", "reason": "Ruled out"}}
    rows = [line(1, "Marlon Reyes", "held", scout=out), line(2, "Teo Lindqvist", "none", scout={"chance_withheld": True}),
            line(3, "Dario Pell", "gone", event={"start_utc": PAST, "lock_utc": PAST, "status": "in"}),
            line(4, "Ike Norwood", "side", offer={"over": {"offered": False}}), line(5, "Sam Orly", "hid", app="underdog"),
            line(6, "Wes Calder", "open")]                                                                                                           # open, but not starred
    p = open_page(rows, [f"nba|player{n}" for n in (1, 2, 3, 4, 5, 77)], hide=["underdog"])
    read(p)
    silent(p)
    p = open_page(rows, ["nba|player1", "nba|player5"])
    p.wait_for_selector(STRIP)
    assert p.evaluate(CHIPS) == [["Sam Orly", "B", "60.2%", "Over 22.5 Points · Underdog"]], "the same line with no app hidden"


def test_a_line_without_a_chance_prints_none(open_page):
    p = open_page([line(1, "Marlon Reyes", "a", grade=None, scout={"p_side": None, "p_over": None, "p_under": None})], ["nba|player1"])
    read(p)
    assert p.evaluate(CHIPS) in ([], [["Marlon Reyes", "Lean Over 22.5 Points · PrizePicks"]])
    assert "0.0%" not in p.locator("#hub-picks-section").inner_text() and "NaN" not in p.locator("#hub-picks-section").inner_text()


@pytest.mark.parametrize("kind", PAGES)
def test_a_tap_opens_the_card_over_my_picks_and_the_board_keeps_its_filters(open_page, kind):
    rows = [line(1, "Marlon Reyes", "a", p=.602), line(2, "Teo Lindqvist", "b", p=.55), line(2, "Teo Lindqvist", "c", stat="rebounds", label="Rebounds", line=6.5, p=.541)]
    p = open_page(rows, ["nba|player1"], kind, path="/#/board?sport=nba")
    p.wait_for_selector("#hub-rows>tr[data-record]")
    p.evaluate("(q => { q.value = 'lindqvist'; q.dispatchEvent(new Event('input', {bubbles: true})); })(document.querySelector('#hub-q'))")
    p.wait_for_function("!document.querySelector('#hub-rows').innerText.includes('Reyes')")
    to(p, "picks")
    p.wait_for_selector(STRIP)
    keys = kind[1] > 1000                                                          # Safari gives a pressed button no focus, so the way back is asked of the keyboard
    if keys:
        p.locator(STRIP + " button").first.press("Enter")
    else:
        p.locator(STRIP + " button").first.click()
    p.wait_for_function("!document.querySelector('#hub-card').hidden && document.querySelector('#hub-detail').innerText.includes('Marlon Reyes')")
    assert p.evaluate("[document.querySelector('#hub-picks-section').hidden, document.querySelector('#hub-board-section').hidden]") == [False, True]
    p.keyboard.press("Escape")
    p.wait_for_function("document.querySelector('#hub-card').hidden")
    p.wait_for_timeout(300)
    assert p.evaluate("location.hash") == "#/picks" and (not keys or p.evaluate("document.activeElement.className") == "v3c-star-chip")
    p.evaluate("(() => { const b = document.querySelector('#hub-picks-body'); b.innerHTML = b.querySelector('.h-empty').outerHTML; })()")           # the hub writes its list anew
    p.wait_for_function(f"document.querySelector('{STRIP}')" + (" && document.activeElement.className === 'v3c-star-chip'" if keys else ""))
    to(p, "board")
    now = p.locator("#hub-rows").inner_text()
    assert "Lindqvist" in now and "Reyes" not in now and p.evaluate("document.querySelector('#hub-q').value") == "lindqvist"
    assert "sport=nba" in p.evaluate("location.hash") and p.errors == []


@pytest.mark.parametrize("theme", ["dark", "light"])
@pytest.mark.parametrize("kind", PAGES)
def test_one_small_row_under_the_open_picks(open_page, kind, theme):
    rows = [line(n, name, f"l{n}", p=.6 - n / 100, grade="BCB"[n % 3]) for n, name in enumerate(["Marlon Reyes", "Teo Lindqvist", "Maximiliano Featherstonehaugh-Okonkwo Jr.", "Dario Pell", "Ike Norwood", "Sam Orly", "Wes Calder"], 1)]
    p = open_page(rows, [f"nba|player{n}" for n in range(1, 8)], kind, tracked=True, theme=theme)
    p.wait_for_selector(STRIP)
    at = p.evaluate("""() => { const box = e => { const r = e.getBoundingClientRect(); return {x: r.left, y: r.top, w: r.width, h: r.height, r: r.right}; }, s = document.querySelector('.v3c-starred');
      return {heads: [...document.querySelectorAll('#hub-picks-body .h-picks-part>h3')].map(e => [e.firstChild.textContent.trim(), Math.round(e.getBoundingClientRect().left), getComputedStyle(e).font]),
        chips: [...s.querySelectorAll('button')].map(box), strip: box(s), small: Math.min(...[...s.querySelectorAll('*')].map(e => parseFloat(getComputedStyle(e).fontSize))),
        row: [s.lastChild.scrollWidth > s.lastChild.clientWidth, getComputedStyle(s).backgroundColor], page: document.documentElement.scrollWidth - innerWidth}; }""")
    assert [h[0] for h in at["heads"]] == ["Pending", "Starred players", "Settled"]
    assert len({(h[1], h[2]) for h in at["heads"]}) == 1, at["heads"]                       # in line with, and set like, the page's other headings
    assert len(at["chips"]) == 7 and len({round(c["y"]) for c in at["chips"]}) == 1 and at["row"][0]                  # one row that scrolls sideways
    assert abs(at["chips"][0]["x"] - at["heads"][0][1]) <= 1 and all(44 <= c["h"] <= 56 and c["w"] <= 301 for c in at["chips"])
    assert at["strip"]["h"] <= 100 and at["small"] >= 11 and at["page"] <= 0 and at["row"][1] == "rgba(0, 0, 0, 0)"          # no box round the row
    p.evaluate("new Promise(ok => { const l = document.querySelector('.v3c-star-list'); l.addEventListener('scroll', () => ok(1), {once: true}); l.scrollLeft = 120; })")
    assert p.evaluate("(() => { const b = document.querySelector('#hub-picks-body .u-pick > button'); b.click(); return true; })()")                # the hub draws its list again
    p.wait_for_timeout(500)
    assert p.locator(STRIP).count() == 1 and abs(p.evaluate("document.querySelector('.v3c-star-list').scrollLeft") - 120) <= 1
    assert p.errors == []
    if os.environ.get("STAR_SHOTS"):
        Path(os.environ["STAR_SHOTS"]).mkdir(parents=True, exist_ok=True)
        p.screenshot(path=str(Path(os.environ["STAR_SHOTS"]) / f"star_{kind[1]}_{theme}.png"))


def test_the_row_is_read_from_events_the_page_already_sends():
    src = (Path(__file__).resolve().parents[1] / "web" / "v3" / "picks.js").read_text(encoding="utf-8")
    own = src[src.index("var stars = null"):src.index("function decoratePicks")]
    assert "No open lines" not in src and "setInterval" not in src and "fetch(" not in own and "scout-board-committed" in src
