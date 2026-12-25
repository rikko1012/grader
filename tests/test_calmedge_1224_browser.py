"""launch-1225, two looks that are on since Dec 24, 2026 (ui_v3.LAUNCH). "calmedge": Moneylines as the board's own flat cards - three games
and more on a phone screen, no gradient, the best price clear, and every fact of today's cards still there one tap below. "evtop": the EV
page opens with its picks. SCOUT_LAUNCH_OFF gives both pages as they were."""
import copy
from datetime import timedelta

import pytest

from tests.test_edge_truth_1224_browser import READ
from tests.test_pickem_ev_browser import ev_on  # noqa: F401 (fixture)
from tests.test_ui_v3_moneylines_states_browser import NOW, open_page as ml_page, payloads, section
from tests.test_upgrade_browser import browser, env, no_h_scroll  # noqa: F401 (fixtures)

PHONES = {"402x778": (402, 778), "402x700": (402, 700), "390x763": (390, 763), "320x568": (320, 568)}
ALL = {**PHONES, "1440x900": (1440, 900)}


def view(name):
    w, h = ALL[name]
    return {"width": w, "height": h}


def docs():
    """The fixture feeds, plus five NBA games of today's shape: two at two books, one 3 h old, long names, a pick or none."""
    d = payloads()
    base = next(g for g in d["nba"]["games"] if g.get("pick"))
    names = [("San Antonio Spurs", "New York Knicks"), ("Miami Heat", "Boston Celtics"), ("Philadelphia 76ers", "Los Angeles Lakers"),
             ("Oklahoma City Thunder", "Minnesota Timberwolves"), ("Denver Nuggets", "Golden State Warriors")]
    out = []
    for i, (a, b) in enumerate(names):
        g = copy.deepcopy(base)
        read = (NOW() - timedelta(minutes=5 if i != 1 else 180)).isoformat()
        q = {**copy.deepcopy(base["quotes"][0]), "kind": "american"}
        q.pop("seen_at", None)
        qs = [{**q, "source": "DraftKings", "prices": [-177, 148]}]
        if i in (0, 3):
            qs.append({**copy.deepcopy(q), "source": "FanDuel", "prices": [-165, 140]})
        g.update(id=f"espn:calm{i}", label=f"{a} at {b}", teams=[a, b], start=(NOW() + timedelta(hours=3 + i)).isoformat(), seen_at=read, quotes=qs)
        g["pick"] = None if i == 4 else {**copy.deepcopy(base["pick"]), "team": a}
        out.append(g)
    d["nba"].update(observed_at=NOW().isoformat(), games=out)
    return d


def open_ml(browser, env, monkeypatch, size, theme="dark", on="calmedge", feeds=None):  # noqa: F811
    monkeypatch.setenv("SCOUT_LAUNCH_OFF", ",".join({"calmedge", "evline", "evtop", "folding", "tour5", "why"} - set(on.split(","))))
    c, p, f = ml_page(browser, env, monkeypatch, view(size), theme=theme, docs=feeds or docs())
    p.wait_for_selector(".v3x-division[aria-label=NBA] .v3x-ml")
    p.wait_for_selector(".v3x-division[aria-label=CS2] .v3x-ml")
    p.wait_for_function("!document.querySelector('[data-v3x=ml-refresh][aria-busy]')")
    return c, p


GRADIENTS = """root => [...document.querySelectorAll(root + ',' + root + ' *')].flatMap(e => [null, '::before', '::after'].map(x => [e, x]))
  .filter(([e, x]) => e.getClientRects().length && !e.closest('.v3x-pills') && (!x || getComputedStyle(e, x).content !== 'none') && getComputedStyle(e, x).backgroundImage.includes('gradient'))
  .map(([e, x]) => e.tagName + '.' + e.className + (x || ''))"""
TAPS = """root => [...document.querySelectorAll(root + ' :is(button,select,input:not([type=checkbox]),summary)')].filter(e => e.getClientRects().length && getComputedStyle(e).visibility !== 'hidden')
  .map(e => { const r = e.getBoundingClientRect(), a = getComputedStyle(e, '::after'); return [e.className || e.textContent.slice(0, 20), Math.round(Math.max(r.height, a.content !== 'none' && a.position === 'absolute' ? parseFloat(a.height) || 0 : 0))]; })
  .filter(x => x[1] < 44)"""


@pytest.mark.parametrize("theme", ["dark", "light"])
@pytest.mark.parametrize("size", list(ALL))
def test_calm_cards_are_flat_readable_and_three_games_fit(browser, env, monkeypatch, size, theme):  # noqa: F811
    c, p = open_ml(browser, env, monkeypatch, size, theme)
    try:
        nba = section(p, "NBA").locator(".v3x-c")
        assert nba.count() >= 3
        bar = p.evaluate("(() => { const t = document.querySelector('.sc-v3-tabs'); const r = t && t.getBoundingClientRect(); return r && r.height ? r.top : innerHeight; })()")
        # one read for all cards: a reference feed landing late swaps the list between two reads
        boxes = p.evaluate("[...document.querySelectorAll('.v3x-division[aria-label=NBA] .v3x-c')].map(e => { const r = e.getBoundingClientRect(); return [r.top, r.bottom]; })")
        whole = [b for b in boxes if b[0] >= 0 and b[1] <= bar]
        need = {"402x778": 3, "390x763": 3, "402x700": 2, "320x568": 1, "1440x900": 3}[size]
        assert len(whole) >= need, (bar, boxes)
        assert p.evaluate(GRADIENTS, "#v3-ml-section") == []
        no_h_scroll(p)
        first = nba.first
        x, y = p.evaluate("(() => { const r = document.querySelector('.v3x-division[aria-label=NBA] .v3x-c .v3x-c__sides b').getBoundingClientRect(); return [r.left + 5, (r.top + r.bottom) / 2]; })()")
        p.mouse.click(x, y)                 # anywhere on the card opens the reasons
        assert first.locator("details[data-k=more]").evaluate("d => d.open")
        assert first.locator("tbody tr").count() == 2 and first.locator(".v3x-factors").is_visible()
        no_h_scroll(p)
        for d in p.locator("#v3-ml-section details").all():
            d.evaluate("d => { d.open = true; }")
        no_h_scroll(p)
        seen, bad = p.evaluate(READ, "#v3-ml-section")
        assert seen > 60 and not bad, bad
        assert p.evaluate(TAPS, "#v3-ml-section") == []
        assert not p.errors, p.errors
    finally:
        c.close()


FACTS = """() => Object.fromEntries([...document.querySelectorAll('#v3-ml-section .v3x-ml')].map(c => [c.dataset.mlGame, [c.classList.contains('is-older'),
  ...['h3', 'tbody', 'thead', '.v3x-ml-vs', '.v3x-best-note', '.v3x-factors-wrap', '.v3x-ctx-grid'].map(s => [...c.querySelectorAll(s)].map(e => e.textContent.replace(/\\d+ s ago|just now/g, 'now').trim())),
  [...c.querySelectorAll('td.is-best')].map(e => e.textContent)]]))"""


def test_nothing_on_todays_cards_is_lost(browser, env, monkeypatch):  # noqa: F811
    got = {}
    feeds = docs()
    for on in ("", "calmedge"):
        c, p = open_ml(browser, env, monkeypatch, "402x778", on=on, feeds=copy.deepcopy(feeds))
        try:
            while p.locator("[data-v3x-more]").count():
                p.locator("[data-v3x-more]").first.click()
            got[on] = p.evaluate(FACTS)
            page = p.locator("#v3-ml-section").inner_text()
            assert "Compare game and series winners by team, source and start time." in page
            assert p.locator("#v3-ml-section .v3x-ml-count").inner_text().strip() and p.locator("[data-v3x=ml-refresh]").count() == 1
            assert (p.locator(".v3x-c").count() > 0) == bool(on) and (p.locator("#v3-ml-section .sc-lit").count() > 0) == (not on)
            assert not p.errors, p.errors
        finally:
            c.close()
    assert len(got[""]) >= 8 and list(got[""]) == list(got["calmedge"])
    for k, was in got[""].items():
        assert got["calmedge"][k] == was, k


def test_a_card_names_each_prices_own_book_and_the_older_age(browser, env, monkeypatch):  # noqa: F811
    d = docs()
    games, q = d["nba"]["games"][:4], copy.deepcopy(d["nba"]["games"][0]["quotes"][0])

    def quote(book, prices, minutes, **k):
        return {**q, "source": book, "prices": prices, "seen_at": (NOW() - timedelta(minutes=minutes)).isoformat(), **k}
    for g, qs in zip(games, ([quote("DraftKings", [-150, 130], 1), quote("FanDuel", [-145, 120], 40), quote("BetMGM", [-155, 140], 65)],
                             [quote("DraftKings", [-150, None], 1), quote("FanDuel", [None, 130], 50)],
                             [quote("DraftKings", [-150, 130], 1), quote("FanDuel", [-150, 135], 50)],
                             [quote("DraftKings", [-150, 130], 2), quote("Polymarket", [.6, .4], 50, kind="midpoint")])):
        g.update(quotes=qs, seen_at=NOW().isoformat())
    d["nba"]["games"] = games
    c, p = open_ml(browser, env, monkeypatch, "402x778", feeds=d)
    try:
        p.locator("[data-v3x-sport=nba]").click()
        want = [("Best of 3 books · 65 min ago", [["FanDuel", "-145"], ["BetMGM", "+140"]]), ("2 books · 50 min ago", [["DraftKings", "-150"], ["FanDuel", "+130"]]),
                ("Best of 2 books · 50 min ago", [["DraftKings", "-150"], ["FanDuel", "+135"]]), ("DraftKings · 2 min ago", None)]
        for i, (head, sides) in enumerate(want):
            card = section(p, "NBA").locator(f".v3x-ml[data-ml-game*='espn:calm{i}']")
            assert card.locator(".v3x-c__top").first.locator("span").last.inner_text() == head
            rows = [li.inner_text().split("\n") for li in card.locator(".v3x-c__sides li").all()]
            assert [r[-2:] for r in rows] == sides if sides else card.locator(".v3x-c__sides small").count() == 0, rows
        # a long name beside its book stays on one line
        assert p.evaluate("document.querySelector('.v3x-division[aria-label=NBA] .v3x-c__sides li').getBoundingClientRect().height") <= 32
        assert not p.errors, p.errors
    finally:
        c.close()


def test_the_apps_own_crests_stand_on_the_cards_and_letters_where_there_is_none(browser, env, monkeypatch):  # noqa: F811
    import base64
    dot = base64.b64decode("iVBORw0KGgoAAAANSUhEUgAAAAEAAAABCAQAAAC1HAwCAAAAC0lEQVR42mNkYPhfDwAChwGA60e6kgAAAABJRU5ErkJggg==")

    def index(route):                      # the feed writes NY for New York and has no San Antonio
        nba = "/index/nba.json" in route.request.url
        route.fulfill(json={"p": {"x": ["", "", ""]}, "n": {"x": "x"}, "tn": {"NY": "/img/t/nba/ny.webp?v=1"} if nba else {}})
    monkeypatch.delenv("SCOUT_LAUNCH_OFF", raising=False)
    c, p, _ = ml_page(browser, env, monkeypatch, view("402x778"), docs=docs())
    try:
        p.route("**/img/index/*.json", index)
        p.route("**/img/t/**", lambda r: r.fulfill(body=dot, content_type="image/png"))
        p.reload()
        p.wait_for_selector(".v3x-crest .has-picture img", timeout=30000)
        got = p.evaluate("[...document.querySelectorAll('.v3x-division[aria-label=NBA] .v3x-crest')].slice(0, 2).map(e => [e.firstChild.data, !!e.querySelector('.has-picture')])")
        assert got == [["SAS", False], ["NYK", True]], got
        assert not p.errors, p.errors
    finally:
        c.close()


@pytest.mark.parametrize("on,hint", [("calmedge", "Search"), ("", "Search by team or event")])
def test_only_the_calm_page_shortens_the_search_hint_on_the_smallest_phone(browser, env, monkeypatch, on, hint):  # noqa: F811
    c, p = open_ml(browser, env, monkeypatch, "320x568", on=on)
    try:
        box = p.locator("#v3-ml-section input[type=search]")
        assert box.get_attribute("placeholder") == hint and box.get_attribute("aria-label") == "Search moneylines by team or event"
    finally:
        c.close()


def test_percentages_are_told_as_the_markets(browser, env, monkeypatch):  # noqa: F811
    c, p = open_ml(browser, env, monkeypatch, "402x778")
    try:
        assert "market chances" in section(p, "CS2").locator("h2").inner_text()
        assert "market chances" not in section(p, "NBA").locator("h2").inner_text()
    finally:
        c.close()


def test_best_price_older_quote_and_pick_stand_on_the_closed_card(browser, env, monkeypatch):  # noqa: F811
    c, p = open_ml(browser, env, monkeypatch, "402x778")
    try:
        card = lambda i: section(p, "NBA").locator(f".v3x-ml[data-ml-game*='espn:calm{i}']")  # noqa: E731
        two = card(0).inner_text()
        rows = [li.inner_text().split("\n") for li in card(0).locator(".v3x-c__sides li").all()]
        assert [r[-2:] for r in rows] == [["FanDuel", "-165"], ["DraftKings", "+148"]], rows
        assert "Best of 2 books · 5 min ago" in two and "Grader pick San Antonio Spurs" in two.replace("\n", " "), two
        old = card(1)
        assert "Older quote · DraftKings · 3 h ago" in old.inner_text() and "is-older" in old.get_attribute("class")
        assert old.locator(".v3x-c__sides small").count() == 0 and "Pick at that quote" in old.inner_text()
        p.locator("[data-v3x-more=nba]").click()
        assert "No Grader pick" in card(4).locator("summary").first.inner_text()
        # the opened reasons stay open, and the keyboard stays on them, when the page repaints
        s = card(0).locator("summary").first
        s.focus()
        p.keyboard.press("Enter")
        p.locator("[data-v3x=ml-refresh]").evaluate("b => b.click()")
        p.wait_for_timeout(600)
        assert card(0).locator("details[data-k=more]").evaluate("d => d.open") and p.evaluate("document.activeElement.tagName") == "SUMMARY"
        # soccer: three prices, the draw between the sides
        assert section(p, "Soccer").count() == 0 or section(p, "Soccer").locator(".v3x-c__sides").first.locator("li").count() == 3
        assert not p.errors, p.errors
    finally:
        c.close()


@pytest.mark.parametrize("path,root", [("/#/ev", "#hub-ev-section"), ("/#/arb", "#hub-arb-section")])
def test_ev_and_arbitrage_stand_on_the_flat_page(browser, env, monkeypatch, path, root):  # noqa: F811
    from tests.test_edge_truth_1224_browser import edge_page
    for on in ("", "calmedge"):
        monkeypatch.setenv("SCOUT_LAUNCH_OFF", ",".join({"calmedge", "evline", "evtop", "folding", "tour5", "why"} - set(on.split(","))))
        c, p = edge_page(browser, env, monkeypatch, view("402x778"), path)
        try:
            p.wait_for_selector(root + ":not([hidden])", timeout=30000)
            s = p.evaluate("""r => { const e = document.querySelector(r), a = getComputedStyle(e, '::before'), b = getComputedStyle(e.parentElement, '::before');
              return [a.content !== 'none' && a.backgroundImage === 'none' && parseFloat(a.height) >= parseFloat(b.height), a.backgroundColor === getComputedStyle(e.parentElement).backgroundColor]; }""", root)
            assert s[0] == bool(on) and (not on or s[1]), s
            if on:
                p.wait_for_selector(root + " #hub-market-results .h-pc-section", timeout=30000)
                assert p.evaluate(GRADIENTS, root) == []
            no_h_scroll(p)
            assert not p.errors, p.errors
        finally:
            c.close()


@pytest.mark.parametrize("size", ["402x778", "320x568", "1440x900"])
def test_the_ev_page_opens_with_its_picks_when_evtop_is_on(browser, env, ev_on, monkeypatch, size):  # noqa: F811
    from tests.test_edge_truth_1224_browser import edge_page
    order = {}
    for on in ("", "evtop"):
        monkeypatch.setenv("SCOUT_LAUNCH_OFF", ",".join({"calmedge", "evline", "evtop", "folding", "tour5", "why"} - set(on.split(","))))
        c, p = edge_page(browser, env, monkeypatch, view(size), "/#/ev")
        try:
            p.wait_for_selector("#hub-ev-body #ev-entry", timeout=30000)
            p.locator('[data-ev="app"][data-id="underdog"]').click()
            p.wait_for_selector("#hub-ev-body .ev-row", timeout=30000)
            if on:
                p.evaluate("scrollTo(0, 0)")
                y = p.locator("#hub-ev-body .ev-row").first.bounding_box()["y"]
                assert y < 500, y
                assert p.evaluate(TAPS, "#hub-ev-body") == []
            for d in p.locator("#hub-ev-body details").all():
                d.evaluate("d => { d.open = true; }")
            p.wait_for_timeout(200)
            no_h_scroll(p)
            ids = p.evaluate("[...document.querySelectorAll('#hub-ev-body [data-ev],#hub-ev-body [id]')].map(e => e.id || e.dataset.ev + ':' + (e.dataset.id || '')).sort()")
            text = p.locator("#hub-ev-body").inner_text()
            order[on] = (ids, text)
            assert not p.errors, p.errors
        finally:
            c.close()
    assert order[""][0] == order["evtop"][0]                    # the same buttons, fields and links
    for part in ("Pick'em legs whose chance from the books beats", "Check the final payout in the app", "plays hidden:", "Generate EV slips", "No book price", "How this works"):
        assert part in order[""][1] and part in order["evtop"][1], part
    a, b = order[""][1], order["evtop"][1]
    assert a.index("Generate EV slips") < a.index("Market priced") and b.index("Market priced") < b.index("Generate EV slips")


@pytest.mark.parametrize("size", ["402x778", "1440x900"])
def test_a_refresh_leaves_the_opened_card_the_search_and_the_place(browser, env, monkeypatch, size):  # noqa: F811
    d = docs()
    c, p, f = ml_page(browser, env, monkeypatch, view(size), docs=d, clock=True)
    try:
        p.wait_for_selector(".v3x-division[aria-label=NBA] .v3x-c")
        p.wait_for_selector(".v3x-division[aria-label=CS2] .v3x-c")
        p.wait_for_function("!document.querySelector('[data-v3x=ml-refresh][aria-busy]')")
        p.locator("[data-v3x-sport=nba]").click()
        card = section(p, "NBA").locator(".v3x-c").nth(2)
        key = card.get_attribute("data-ml-game")
        card.locator("details[data-k=more] > summary").click()
        card.locator("details[data-k=more] > summary").focus()
        find = "[...document.querySelectorAll('[data-ml-game]')].find(e => e.getAttribute('data-ml-game') === k)"
        p.evaluate(f"k => {find}.scrollIntoView({{block: 'center'}})", key)
        top = p.evaluate(f"k => {find}.getBoundingClientRect().top", key)
        more = copy.deepcopy(d["nba"])                                     # the next answer has two more games, before the one being read
        for i in (1, 2):
            g = copy.deepcopy(more["games"][0])
            g.update(id=f"espn:new-{i}", label=f"Earlier Visitors {i} at Earlier Hosts {i}", teams=[f"Earlier Visitors {i}", f"Earlier Hosts {i}"], start=(NOW() + timedelta(minutes=10 + i)).isoformat())
            more["games"].insert(0, g)
        f.mode["nba"] = more
        p.clock.fast_forward(61000)
        p.clock.run_for(1000)
        p.wait_for_function("[...document.querySelectorAll('.v3x-c h3')].some(h => h.textContent.includes('Earlier Visitors 2'))", timeout=5000)
        p.clock.run_for(500)
        moved = p.evaluate(f"k => {find}.getBoundingClientRect().top", key) - top
        if size == "402x778":                                              # a computer shows every game at once: there is nothing to scroll back
            assert abs(moved) <= 2, moved
        assert p.evaluate(f"k => {find}.querySelector('details[data-k=more]').open && {find}.contains(document.activeElement)", key)
        p.locator("#v3-ml-section input[type=search]").fill("Earlier Hosts 2")
        p.wait_for_function("document.querySelectorAll('#v3-ml-section .v3x-c').length === 1")
        p.clock.fast_forward(61000)
        p.clock.run_for(1500)
        assert p.locator("#v3-ml-section input[type=search]").input_value() == "Earlier Hosts 2" and p.locator("#v3-ml-section .v3x-c").count() == 1
        assert not p.errors, p.errors
    finally:
        c.close()


def test_a_failed_refresh_says_how_old_the_kept_prices_are(browser, env, monkeypatch):  # noqa: F811
    c, p, f = ml_page(browser, env, monkeypatch, view("402x778"), docs=docs(), clock=True)
    try:
        p.wait_for_selector(".v3x-division[aria-label=NBA] .v3x-c")
        n = section(p, "NBA").locator(".v3x-c").count()
        f.mode.update(nba=503)
        p.locator("[data-v3x=ml-refresh]").click()
        p.clock.run_for(2000)
        p.wait_for_function("!document.querySelector('[data-v3x=ml-refresh][aria-busy]')", timeout=5000)
        s = section(p, "NBA")
        assert s.locator(".v3x-c").count() == n and "showing the prices read" in s.locator(".v3x-kept").inner_text()
        assert " ago" in s.locator(".v3x-c .v3x-c__top").first.inner_text()          # and each closed card says its own age
        no_h_scroll(p)
        assert not p.errors, p.errors
    finally:
        c.close()


def test_a_game_no_factor_points_to_names_no_side(browser, env, monkeypatch):  # noqa: F811
    d = docs()
    g = next(g for g in d["nba"]["games"] if g.get("pick"))
    g["pick"] = {"team": min(g["teams"]), "basis": "No directional evidence \u00b7 alphabetical tie-break", "factors": [], "version": "winner-research-1"}
    c, p, _ = ml_page(browser, env, monkeypatch, view("402x778"), docs=d)
    try:
        p.wait_for_selector(".v3x-division[aria-label=NBA] .v3x-c")
        card = section(p, "NBA").locator(".v3x-c").filter(has=p.locator("h3", has_text=g["teams"][0])).first
        assert card.locator(".v3x-c__pick").inner_text() == "No Grader pick"
        card.locator("details[data-k=more] > summary").click()
        assert "No current price or matchup factor points to either side." in card.inner_text() and "tie-break" not in card.inner_text()
        assert not p.errors, p.errors
    finally:
        c.close()
