"""v3 Moneylines (web/v3/views.js) under slow, failing and signed-out feeds, and the soccer / tennis tables (2026-11-30, findings B
and C). A real browser against the real Handler (SCOUT_UI_V3=1); every feed is a Playwright route the test controls:

- one feed that never answers holds no other sport, and Refresh restarts it (B: a deadline, one retry, the loading state always
  clears); a failed refresh keeps the last prices with their real age until each quote's own limit (B);
- a 401, a source outage, an empty schedule and a pending feed read differently, and the minute re-read stops after a 401 (B);
- soccer columns are home / Draw / away by name with the result scope stated, tennis players keep their own prices whatever order
  the book lists them in, search finds a game by team name, the count line follows the sport and the search (C);
- a background refresh keeps the search, the sport, open details, focus and the reader's place, and does not re-announce the list (C).

Soccer and tennis feeds are built by the real server code (workspace_game_books.moneylines) from production rows (sports expansion
board 2026-11-30, tests/data/v3_moneylines/exp_*.json) moved to now. V3_SHOTS=<folder> keeps a screenshot of each state; every
screenshot here is of fixture data and is named 'fixture-...'."""
import copy
import json
import re
from datetime import datetime, timedelta, timezone
from pathlib import Path
from types import SimpleNamespace
from urllib.parse import parse_qs, urlsplit

import pytest

from tests.test_upgrade_browser import browser, env, context, no_h_scroll  # noqa: F401 (fixtures)
from tests.test_ui_v3_browser import PHONE, DESK
from tests.test_ui_v3_views_browser import payloads, shot

DATA = Path(__file__).parent / "data" / "v3_moneylines"
NOW = lambda: datetime.now(timezone.utc)                                                    # noqa: E731


def expansion_doc(league, monkeypatch=None):
    """/api/moneyline-games?league=soccer|tennis as the server builds it from the production rows (newest row 20 s old)."""
    import workspace_game_books
    import workspace_sports
    board = json.loads((DATA / f"exp_{league}.json").read_text(encoding="utf-8"))
    newest = max(m["observed_at"] for m in board["game_odds"])
    shift = NOW() - timedelta(seconds=20) - datetime.fromisoformat(newest.replace("Z", "+00:00"))
    for m in board["game_odds"]:
        for k in ("start", "observed_at"):
            m[k] = (datetime.fromisoformat(m[k].replace("Z", "+00:00")) + shift).strftime("%Y-%m-%dT%H:%M:%SZ")
    board["built_at"] = (NOW() - timedelta(seconds=10)).strftime("%Y-%m-%dT%H:%M:%SZ")
    real = workspace_sports.call
    workspace_sports.call = lambda *a, **k: (copy.deepcopy(board), None)
    try:
        st, body = workspace_game_books.moneylines(SimpleNamespace(shared=lambda key, compute, ttl: compute()), league)
    finally:
        workspace_sports.call = real
    assert st == 200, body
    return json.loads(body), board


class Feeds:
    """Each feed's next answer: a doc (200), an int status, 'hang' (never answers) or a callable(route). Counts every request."""

    def __init__(self, docs):
        self.docs, self.mode, self.hits, self.hung = docs, {}, {}, []

    def handle(self, route):
        u = urlsplit(route.request.url)
        key = "cs2" if u.path.endswith("/api/moneylines") else parse_qs(u.query)["league"][0]
        self.hits[key] = self.hits.get(key, 0) + 1
        mode = self.mode.get(key, "ok")
        if mode == "hang":
            self.hung.append(route)
            return
        if isinstance(mode, int):
            body = {"error": "members_only", "signed_in": False, "upgrade": "https://whop.com/example",
                    "join": "https://whop.com/checkout/plan_8d2GVuU7671mD"} if mode == 401 else {"error": "off"}
            return route.fulfill(status=mode, json=body)
        doc = mode if isinstance(mode, dict) else self.docs.get(key)
        if doc is None:
            return route.fulfill(status=404, json={"error": "not found"})
        route.fulfill(json=doc, headers={"X-Served-At": NOW().isoformat()})


def open_page(browser, env, monkeypatch, size, theme="dark", docs=None, mode=None, clock=False):
    monkeypatch.setenv("SCOUT_UI_V3", "1")
    c = context(browser, env, size)
    c.add_init_script(f"try{{localStorage.setItem('scout-theme','{theme}')}}catch(e){{}}")
    f = Feeds(docs if docs is not None else payloads())
    f.mode.update(mode or {})
    c.route("**/api/moneyline-games?*", f.handle)
    c.route("**/api/moneylines", f.handle)
    p = c.new_page()
    p.errors = []
    p.on("pageerror", lambda e: p.errors.append(str(e)))
    if clock:
        p.clock.install()
    p.goto(env.url + "/#/tools?v3=moneylines")
    p.wait_for_function("!!window.ScoutV3")
    p.wait_for_selector("#v3-ml-section:not([hidden])", timeout=30000)
    return c, p, f


@pytest.fixture
def old_cards(monkeypatch):
    """The cards as they were before the calm ones (ui_v3.LAUNCH "calmedge"), whose own tests are in test_calmedge_1224_browser.py."""
    monkeypatch.setenv("SCOUT_LAUNCH_OFF", "calmedge")


def section(p, name):
    return p.locator(f".v3x-division[aria-label={name}]")


def wait_hits(p, f, want, timeout=5.0):
    """The route handler counts in Python as the browser's requests arrive: wait (real time) until every count in `want` is reached."""
    import time
    end = time.time() + timeout
    while time.time() < end and any(f.hits.get(k, 0) < n for k, n in want.items()):
        p.wait_for_timeout(50)
    return dict(f.hits)


def busy(p):
    return p.evaluate("!!document.querySelector('[data-v3x=ml-refresh][aria-busy]')")


# ------------------------------------------------------------------ B: deadline, independence, Refresh
@pytest.mark.parametrize("size", [PHONE, DESK], ids=["390", "1280"])
def test_hung_feed_never_blocks_other_sports_and_refresh_restarts_it(browser, env, monkeypatch, size):
    c, p, f = open_page(browser, env, monkeypatch, size, mode={"nfl": "hang"}, clock=True)
    w = size["width"]
    try:
        p.wait_for_selector(".v3x-division[aria-label=NBA] .v3x-ml")                          # NBA did not wait for NFL
        p.wait_for_selector(".v3x-division[aria-label=CS2] .v3x-ml")
        p.locator(".v3x-availability summary").first.click()
        assert "Loading prices" in section(p, "NFL").inner_text() and busy(p)
        assert p.locator("[data-v3x-sport=nfl]").is_hidden()
        shot(p, f"fixture-ml-hung-nfl-{w}-dark-loading")
        p.locator("[data-v3x-sport=all]").click()
        p.clock.run_for(2000)
        wait_hits(p, f, {"nfl": 1, "nba": 1, "cs2": 1})
        n_nfl, n_nba = f.hits["nfl"], f.hits["nba"]
        p.locator("[data-v3x=ml-refresh]").click()                                           # Refresh restarts the waiting feed
        p.clock.run_for(500)
        h = wait_hits(p, f, {"nfl": n_nfl + 1, "nba": n_nba + 1})
        assert h["nfl"] == n_nfl + 1 and h["nba"] == n_nba + 1, h
        # the deadline ends the wait (12 s), one retry after a short wait, then the outage is stated and loading clears
        p.clock.run_for(12500)
        p.clock.run_for(2000)
        assert wait_hits(p, f, {"nfl": n_nfl + 2})["nfl"] == n_nfl + 2, f.hits
        p.clock.run_for(12500)
        p.wait_for_function("!document.querySelector('[data-v3x=ml-refresh][aria-busy]')", timeout=5000)
        nfl = section(p, "NFL").inner_text()
        assert "could not be refreshed" in nfl and "Loading" not in nfl, nfl
        assert section(p, "NBA").locator(".v3x-ml").count() >= 1
        p.wait_for_timeout(300)
        assert f.hits["nfl"] == n_nfl + 2                                                    # one retry, never more
        no_h_scroll(p)
        assert p.locator("[data-v3x-sport=nfl]").is_hidden()
        shot(p, f"fixture-ml-hung-nfl-{w}-dark-outage")
        assert not p.errors, p.errors
    finally:
        c.close()


@pytest.mark.usefixtures("old_cards")
@pytest.mark.parametrize("size", [PHONE, DESK], ids=["390", "1280"])
def test_failed_refresh_keeps_last_prices_with_their_age_until_each_limit(browser, env, monkeypatch, size):
    soccer, _ = expansion_doc("soccer")
    docs = payloads()
    docs["soccer"] = soccer
    c, p, f = open_page(browser, env, monkeypatch, size, "light", docs=docs, clock=True)
    w = size["width"]
    try:
        p.wait_for_selector(".v3x-division[aria-label=Soccer] .v3x-ml")
        p.wait_for_selector(".v3x-division[aria-label=NBA] .v3x-ml")
        p.locator("[data-v3x-sport=soccer]").click()
        n = section(p, "Soccer").locator(".v3x-ml").count()
        assert n == len(soccer["games"]) and n >= 3
        f.mode.update(soccer=503, nba=503, cs2=503)
        p.locator("[data-v3x=ml-refresh]").click()
        p.clock.run_for(2000)                                                                # the one retry, also 503
        p.wait_for_function("!document.querySelector('[data-v3x=ml-refresh][aria-busy]')", timeout=5000)
        s = section(p, "Soccer")
        assert s.locator(".v3x-ml").count() == n                                             # the last good prices stay
        note = s.locator(".v3x-kept").inner_text()
        assert re.search(r"Soccer could not refresh . showing the prices read \d+ s ago", note), note
        assert "Read " in s.locator("tbody th small").first.inner_text()
        no_h_scroll(p)
        shot(p, f"fixture-ml-soccer-{w}-light-kept-after-failed-refresh")
        p.locator("[data-v3x-sport=all]").click()
        assert section(p, "NBA").locator(".v3x-ml").count() >= 1 and section(p, "NBA").locator(".v3x-kept").count() == 1
        assert section(p, "CS2").locator(".v3x-kept").count() == 1
        # each soccer quote leaves at its own 5 min limit (server clock), with no new answer and no price kept past it
        p.clock.fast_forward(300 * 1000)
        p.clock.run_for(6000)
        s = section(p, "Soccer")
        p.wait_for_function("document.querySelectorAll('.v3x-division[aria-label=Soccer] .v3x-ml').length === 0", timeout=5000)
        p.locator(".v3x-availability > summary").click()
        txt = s.inner_text()
        assert "have expired" in txt and "showing the prices" not in txt, txt
        assert section(p, "NBA").locator(".v3x-ml").count() >= 1                              # NBA odds last 30 min
        assert p.locator("[data-v3x-sport=soccer]").is_hidden()
        no_h_scroll(p)
        shot(p, f"fixture-ml-soccer-{w}-light-kept-then-expired")
        assert not p.errors, p.errors
    finally:
        c.close()


@pytest.mark.parametrize("size", [PHONE, DESK], ids=["390", "1280"])
def test_outage_empty_pending_then_signed_out_are_distinct_and_401_stops_polling(browser, env, monkeypatch, size):
    now = NOW().isoformat()
    docs = payloads()
    docs["nfl"] = {"league": "nfl", "observed_at": now, "pending": False, "games": []}
    docs["lol"] = {"league": "lol", "observed_at": now, "pending": True, "games": []}
    c, p, f = open_page(browser, env, monkeypatch, size, docs=docs, mode={"nba": 503}, clock=True)
    try:
        p.clock.run_for(2000)
        p.wait_for_selector(".v3x-division[aria-label=CS2] .v3x-ml")
        p.wait_for_function("!document.querySelector('[data-v3x=ml-refresh][aria-busy]')", timeout=5000)
        p.locator(".v3x-availability > summary").click()
        nba, nfl, lol = (section(p, k).inner_text() for k in ("NBA", "NFL", "LoL"))
        assert "Prices could not be refreshed: the price source is not answering" in nba, nba
        assert "No current pre-game prices." in nfl and "could not" not in nfl, nfl
        assert "Waiting for the first prices." in lol, lol
        assert "Try Refresh" not in p.locator("#v3-ml-section").inner_text()
        shot(p, f"fixture-ml-{size['width']}-dark-outage-empty-pending")
        # the session ends: one sign-in message, no prices, no 'refresh' advice, and no minute re-read while signed out
        for k in ("cs2", "nba", "nfl", "lol", "soccer", "tennis"):
            f.mode[k] = 401
        c.route("**/auth/me", lambda r: r.fulfill(json={"required": True, "signed_in": False, "member": False}))
        p.locator("[data-v3x=ml-refresh]").click()
        p.clock.run_for(500)
        p.wait_for_selector("#v3-ml-section .v3x-auth", timeout=5000)
        body = p.locator("#v3-ml-section .v3x-ml-list").inner_text()
        assert "Your session has ended. Sign in again to load prices." in body and "could not be refreshed" not in body, body
        assert p.locator("#v3-ml-section .v3x-auth a").get_attribute("href") == "/auth/login"
        assert p.locator("#v3-ml-section .v3x-ml").count() == 0
        p.wait_for_timeout(500)
        hits = dict(f.hits)
        p.clock.fast_forward(61000)
        p.clock.run_for(3000)
        p.clock.fast_forward(61000)
        p.clock.run_for(3000)
        p.wait_for_timeout(500)
        assert f.hits == hits, (hits, f.hits)                                                # 401: polling stopped
        no_h_scroll(p)
        shot(p, f"fixture-ml-{size['width']}-dark-signed-out")
        assert not p.errors, p.errors
    finally:
        c.close()


def test_one_refusal_never_tells_a_member_that_the_session_ended(browser, env, monkeypatch):
    """A single 401 said "Your session has ended" to a member who was still signed in. The page asks /auth/me first."""
    c, p, f = open_page(browser, env, monkeypatch, PHONE)
    asked, refused = [], {}
    try:
        p.wait_for_selector(".v3x-division[aria-label=CS2] .v3x-ml")
        c.route("**/auth/me", lambda r: (asked.append(1), r.fulfill(json={"required": True, "signed_in": True, "member": True})))

        def once(key):
            def answer(route):
                refused[key] = refused.get(key, 0) + 1
                f.mode[key] = "ok"
                route.fulfill(status=401, json={"error": "members_only", "signed_in": False})
            return answer
        plain = f.handle

        def handle(route):
            u = urlsplit(route.request.url)
            key = "cs2" if u.path.endswith("/api/moneylines") else parse_qs(u.query)["league"][0]
            return once(key)(route) if key not in refused else plain(route)
        c.route("**/api/moneyline-games?*", handle)
        c.route("**/api/moneylines", handle)
        p.evaluate("window.__said = 0; new MutationObserver(() => { if (document.querySelector('.v3x-auth')) window.__said++; }).observe(document.body, {childList: true, subtree: true})")
        p.locator("[data-v3x=ml-refresh]").click()
        for _ in range(100):
            if len(refused) >= 2:
                break
            p.wait_for_timeout(50)
        p.wait_for_timeout(300)
        p.wait_for_function("!document.querySelector('[data-v3x=ml-refresh][aria-busy]')", timeout=15000)
        assert len(refused) >= 2 and len(asked) == 1, (refused, asked)                         # refused together, asked once
        assert p.evaluate("window.__said") == 0 and p.locator("#v3-ml-section .v3x-auth").count() == 0
        assert p.locator(".v3x-division[aria-label=CS2] .v3x-ml").count() > 0 and not p.errors, p.errors
    finally:
        c.close()


# ------------------------------------------------------------------ C: soccer / tennis tables, search, count line
@pytest.mark.usefixtures("old_cards")
@pytest.mark.parametrize("theme", ["dark", "light"])
@pytest.mark.parametrize("size", [PHONE, DESK], ids=["390", "1280"])
def test_soccer_three_way_and_tennis_columns_follow_the_named_sides(browser, env, monkeypatch, size, theme):
    soccer, sboard = expansion_doc("soccer")
    tennis, tboard = expansion_doc("tennis")
    docs = payloads()
    docs.update(soccer=soccer, tennis=tennis)
    c, p, f = open_page(browser, env, monkeypatch, size, theme, docs=docs)
    try:
        p.wait_for_selector(".v3x-division[aria-label=Soccer] .v3x-ml")
        p.locator("[data-v3x-sport=soccer]").click()
        s = section(p, "Soccer")
        assert "Match result" in s.locator("h2").inner_text()
        assert "90 minutes plus stoppage time" in s.locator(".v3x-sub").inner_text()
        cards = s.locator(".v3x-ml")
        assert cards.count() == len(soccer["games"])
        for i, g in enumerate(soccer["games"]):
            card = cards.nth(i)
            home, away = g["home"], g["away"]
            assert card.locator("h3").inner_text() == f"{home} vs {away}"
            heads = card.locator("thead th").evaluate_all(
                "hs => hs.slice(1).map(h => [h.querySelector('.v3x-nm').textContent, h.querySelector('small')?.textContent || ''])")
            assert heads == [[home, "Home"], ["Draw", ""], [away, "Away"]], heads
            # every price sits under the side the provider's own fields name (never the outcome order)
            for r, q in enumerate(g["quotes"]):
                m = next(m for m in sboard["game_odds"] if m["main"] and m["market_type"] == "Match" and m["teams"] == [home, away]
                         and (m["platform"] == "draftkings") == (q["source"] == "DraftKings"))
                want = []
                for side in ("home", "draw", "away"):
                    o = next(o for o in m["outcomes"] if o.get("selection_id") == side or o.get("type") == {"home": "OT_ONE", "draw": "OT_CROSS", "away": "OT_TWO"}[side])
                    want.append(("+" if o["american"] > 0 else "") + str(o["american"]))
                row = card.locator("tbody tr").nth(r)
                assert row.locator("th").inner_text().startswith(q["source"])
                assert row.locator("td").all_inner_texts() == want, (g["label"], q["source"])
        two_books = [g for g in soccer["games"] if len(g["quotes"]) == 2]
        assert two_books, "a fixture both books list is one card with two rows"
        # search by a team name (the BetRivers outcome labels are '1' / 'X' / '2')
        name = two_books[0]["home"]
        p.locator("#v3-ml-section input[type=search]").fill(name.lower())
        p.wait_for_function(f"document.querySelectorAll('.v3x-division[aria-label=Soccer] .v3x-ml').length === {sum(name in g['label'] for g in soccer['games'])}")
        assert re.match(rf"search: 1 of {len(soccer['games'])} upcoming · Soccer · 1 game with prices", p.locator(".v3x-ml-count").inner_text())
        no_h_scroll(p)
        shot(p, f"fixture-ml-soccer-{size['width']}-{theme}-search")
        p.locator("#v3-ml-section input[type=search]").fill("")
        p.wait_for_function(f"document.querySelectorAll('.v3x-division[aria-label=Soccer] .v3x-ml').length === {len(soccer['games'])}")
        no_h_scroll(p)
        shot(p, f"fixture-ml-soccer-{size['width']}-{theme}", full=True)
        # tennis: each player's price follows that player, also where the book lists the away player first
        p.locator("[data-v3x-sport=tennis]").click()
        t = section(p, "Tennis")
        assert "Match winner" in t.locator("h2").inner_text()
        tc = t.locator(".v3x-ml")
        assert tc.count() == len(tennis["games"])
        reversed_seen = 0
        for i, g in enumerate(tennis["games"]):
            m = next(m for m in tboard["game_odds"] if m["teams"] == g["teams"] and m["main"])
            reversed_seen += m["outcomes"][0]["type"] == "OT_TWO"
            want = [next(("+" if o["american"] > 0 else "") + str(o["american"]) for o in m["outcomes"] if o["participant"] == name)
                    for name in g["teams"]]
            assert tc.nth(i).locator("tbody td").all_inner_texts() == want, g["label"]
            heads = tc.nth(i).locator("thead th").evaluate_all("hs => hs.slice(1).map(h => h.querySelector('.v3x-nm').textContent)")
            assert heads == g["teams"], heads
        assert reversed_seen >= 2
        # a head is never cut: the full name, wrapped inside its column (nothing clipped or spilling), with the name in the title
        bad = p.evaluate("""[...document.querySelectorAll('#v3-ml-section thead th')].slice(0).filter(h => h.querySelector('.v3x-nm'))
            .filter(h => { const n = h.querySelector('.v3x-nm'), r = n.getBoundingClientRect(), c = h.getBoundingClientRect();
                           return h.title !== n.textContent || r.right > c.right + 1 || n.scrollWidth > n.clientWidth + 1 || n.scrollHeight > n.clientHeight + 1; })
            .map(h => h.title)""")
        assert not bad, bad
        no_h_scroll(p)
        shot(p, f"fixture-ml-tennis-{size['width']}-{theme}", full=True)
        assert not p.errors, p.errors
    finally:
        c.close()


@pytest.mark.usefixtures("old_cards")
def test_count_line_follows_the_selected_sport_and_the_search(browser, env, monkeypatch):
    soccer, _ = expansion_doc("soccer")
    docs = payloads()
    docs["soccer"] = soccer
    c, p, f = open_page(browser, env, monkeypatch, DESK, docs=docs)
    try:
        p.wait_for_selector(".v3x-division[aria-label=CS2] .v3x-ml")
        p.wait_for_selector(".v3x-division[aria-label=Soccer] .v3x-ml")
        count = p.locator(".v3x-ml-count")
        total = int(re.match(r"(\d+) upcoming with prices", count.inner_text()).group(1))
        per = dict((k, int(v)) for k, v in re.findall(r"(CS2|NBA|NFL|LoL|Soccer|Tennis) (\d+)", count.inner_text()))
        assert per.get("Soccer") == len(soccer["games"]) and sum(per.values()) == total, count.inner_text()
        for name, sport, unit in (("NBA", "nba", "games?"), ("CS2", "cs2", "match(es)?"), ("Soccer", "soccer", "games?")):
            p.locator(f"[data-v3x-sport={sport}]").click()
            txt = count.inner_text()
            assert re.match(rf"{name} · {per[name]} {unit} with prices", txt), txt
            assert "CS2" not in txt or sport == "cs2", txt
            head = section(p, name).locator("h2 small").inner_text()
            assert re.search(rf"· {per[name]}$", head), head
        # search under one sport counts that sport's matching games; under All every sport's
        p.locator("[data-v3x-sport=nba]").click()
        team = docs["nba"]["games"][0]["teams"][1]
        p.locator("#v3-ml-section input[type=search]").fill(team)
        p.wait_for_function("/^search:/.test(document.querySelector('.v3x-ml-count').textContent)")
        shown = section(p, "NBA").locator(".v3x-ml").count()
        assert re.match(rf"search: {shown} of {per['NBA']} upcoming · NBA · {shown} games? with prices", count.inner_text()), count.inner_text()
        p.locator("[data-v3x-sport=all]").click()
        txt = count.inner_text()
        n = p.locator("#v3-ml-section .v3x-ml").count()
        assert re.match(rf"search: {n} of {total} upcoming · {n} upcoming with prices", txt), (txt, n)
        shot(p, "fixture-ml-1280-dark-count-search")
        assert not p.errors, p.errors
    finally:
        c.close()


# ------------------------------------------------------------------ C: a background refresh keeps the reader's place
@pytest.mark.usefixtures("old_cards")
@pytest.mark.parametrize("size", [PHONE, DESK], ids=["390", "1280"])
def test_background_refresh_keeps_search_sport_details_focus_and_place(browser, env, monkeypatch, size):
    docs = payloads()
    c, p, f = open_page(browser, env, monkeypatch, size, docs=docs, clock=True)
    try:
        p.wait_for_selector(".v3x-division[aria-label=CS2] .v3x-ml")
        p.wait_for_selector(".v3x-division[aria-label=NBA] .v3x-ml")
        p.wait_for_function("!document.querySelector('[data-v3x=ml-refresh][aria-busy]')")     # a feed still landing would repaint under the click
        assert p.locator(".v3x-ml-list").get_attribute("aria-live") is None                  # the list is not re-announced
        card = section(p, "CS2").locator(".v3x-ml").nth(1)
        key = card.get_attribute("data-ml-game")
        card.locator("details[data-k=ctx] > summary").click()
        card.locator("details[data-k=ctx] > summary").focus()
        p.evaluate("k => { const c = [...document.querySelectorAll('[data-ml-game]')].find(e => e.getAttribute('data-ml-game') === k);"
                   " c.scrollIntoView({block: 'start'}); }", key)
        top = p.evaluate("k => [...document.querySelectorAll('[data-ml-game]')].find(e => e.getAttribute('data-ml-game') === k).getBoundingClientRect().top", key)
        # the next answer lists one more NBA game, earlier than the rest: a card appears above the one being read
        nba = copy.deepcopy(docs["nba"])
        g = copy.deepcopy(nba["games"][0])
        g["id"] = "espn:new-earlier"
        g["teams"] = ["Earlier Visitors", "Earlier Hosts"]
        g["start"] = (NOW() + timedelta(minutes=20)).isoformat()
        nba["games"].insert(0, g)
        f.mode["nba"] = nba
        p.clock.fast_forward(61000)                                                          # the minute re-read
        p.clock.run_for(1000)
        p.wait_for_function("[...document.querySelectorAll('.v3x-ml h3')].some(h => h.textContent.includes('Earlier Visitors'))", timeout=5000)
        p.clock.run_for(500)
        after = p.evaluate("k => [...document.querySelectorAll('[data-ml-game]')].find(e => e.getAttribute('data-ml-game') === k).getBoundingClientRect().top", key)
        assert abs(after - top) <= 2, (top, after)
        again = p.locator(f"#v3-ml-section .v3x-ml[data-ml-game='{key}']")
        assert again.locator("details[data-k=ctx]").get_attribute("open") is not None
        assert p.evaluate("k => document.activeElement.tagName === 'SUMMARY' && document.activeElement.closest('[data-ml-game]').getAttribute('data-ml-game') === k", key)
        assert p.locator("[data-v3x-sport=all]").get_attribute("aria-pressed") == "true"
        # the search survives the next re-read too
        p.locator("#v3-ml-section input[type=search]").fill("Earlier Hosts")
        p.wait_for_function("document.querySelectorAll('#v3-ml-section .v3x-ml').length === 1")
        n = f.hits["nba"]
        p.clock.fast_forward(61000)
        p.clock.run_for(1000)
        wait_hits(p, f, {"nba": n + 1})
        p.clock.run_for(500)
        assert p.locator("#v3-ml-section input[type=search]").input_value() == "Earlier Hosts"
        assert p.locator("#v3-ml-section .v3x-ml").count() == 1 and "Earlier Hosts" in p.locator("#v3-ml-section .v3x-ml h3").inner_text()
        assert not p.errors, p.errors
    finally:
        c.close()


def test_classic_tab_lists_the_same_soccer_and_tennis_games_and_prices(browser, env, monkeypatch):
    """Parity (the classic Moneylines tab reads the same /api/moneyline-games): same fixtures, same column order, same prices."""
    soccer, _ = expansion_doc("soccer")
    tennis, _ = expansion_doc("tennis")
    docs = payloads()
    docs.update(soccer=soccer, tennis=tennis)
    c, p, f = open_page(browser, env, monkeypatch, DESK, docs=docs)
    try:
        q = c.new_page()
        q.errors = []
        q.on("pageerror", lambda e: q.errors.append(str(e)))
        q.goto(env.url + "/?view=classic#moneylines")
        for sport, name in (("soccer", "Soccer"), ("tennis", "Tennis")):
            p.locator(f"[data-v3x-sport={sport}]").click()
            p.wait_for_selector(f".v3x-division[aria-label={name}] .v3x-ml")
            v3 = p.evaluate("""[...document.querySelectorAll('#v3-ml-section .v3x-ml')].map(a => [a.querySelector('h3').textContent,
                [...a.querySelectorAll('tbody tr')].map(r => [r.querySelector('th').firstChild.textContent, ...[...r.querySelectorAll('td')].map(t => t.textContent)])])""")
            q.locator(f"[data-mlsport={sport}]").click()
            q.wait_for_selector(".ml-game")
            classic = q.evaluate("""[...document.querySelectorAll('.ml-game')].map(a => [a.querySelector('h4').textContent,
                [...a.querySelectorAll('.ml-compare tbody tr')].map(r => [r.querySelector('th').firstChild.textContent, ...[...r.querySelectorAll('td')].map(t => t.textContent)])])""")
            assert v3 and v3 == classic, (sport, v3[:2], classic[:2])
            assert name in q.locator("#boardout").inner_text()
        assert "Match winner" in q.locator("#boardout h3").first.inner_text()
        assert not p.errors and not q.errors, (p.errors, q.errors)
    finally:
        c.close()


# ------------------------------------------------------------------ C: readable width on wide screens
@pytest.mark.usefixtures("old_cards")
def test_wide_screen_keeps_prices_near_their_book_names(browser, env, monkeypatch):
    """At 1920 px a card ran 1,880 px wide with the first price ~650 px from its book name: the list keeps a 1280 px measure."""
    soccer, _ = expansion_doc("soccer")
    docs = payloads()
    docs["soccer"] = soccer
    c, p, f = open_page(browser, env, monkeypatch, {"width": 1920, "height": 1080}, docs=docs)
    try:
        p.locator("[data-v3x-sport=soccer]").click()
        p.wait_for_selector(".v3x-division[aria-label=Soccer] .v3x-ml")
        w = p.evaluate("""() => ({body: document.querySelector('#v3-ml-section .v3x-ml-body').getBoundingClientRect().width,
            card: Math.max(...[...document.querySelectorAll('#v3-ml-section .v3x-ml')].map(a => a.getBoundingClientRect().width))})""")
        assert w["body"] <= 1280 and w["card"] <= 1280, w
        no_h_scroll(p)
        assert not p.errors, p.errors
    finally:
        c.close()


# ------------------------------------------------------------------ no Grader pick without a factor (v3 + classic)
@pytest.mark.usefixtures("old_cards")
def test_a_pick_with_no_factor_names_no_side_on_v3_and_the_classic_tab(browser, env, monkeypatch):
    """gradecore.winner names a side by alphabetical tie-break when no factor exists: that is not a pick. Both views say no Grader
    pick and why, name no team, show no 'tie-break' and no Why details. A 'Level evidence' pick (factors present) stays. Display only."""
    docs = payloads()
    games = docs["nba"]["games"]
    none_g, level_g = games[1], games[2]
    none_g["pick"] = {"team": min(none_g["teams"]), "basis": "No directional evidence · alphabetical tie-break", "factors": [],
                      "version": "winner-research-1"}
    level_g["pick"] = {"team": min(level_g["teams"]), "basis": "Level evidence · alphabetical tie-break", "version": "winner-research-1",
                       "factors": [{"label": "DraftKings", "team": None, "weight": 1.0}]}
    c, p, f = open_page(browser, env, monkeypatch, DESK, docs=docs)
    try:
        p.locator("[data-v3x-sport=nba]").click()
        p.wait_for_selector(".v3x-division[aria-label=NBA] .v3x-ml")
        nba = section(p, "NBA")
        card = nba.locator(".v3x-ml").filter(has=p.locator("h3", has_text=none_g["teams"][0]))
        head = card.locator(".v3x-ml-pick").inner_text()
        assert "No Grader pick" in head and "No current price or matchup factor points to either side." in head, head
        assert min(none_g["teams"]) not in head and "tie-break" not in card.inner_text()
        assert card.locator("details[data-k=pick]").count() == 0
        lvl = nba.locator(".v3x-ml").filter(has=p.locator("h3", has_text=level_g["teams"][0]))
        assert lvl.locator(".v3x-ml-pick b").inner_text() == min(level_g["teams"])
        q = c.new_page()
        q.errors = []
        q.on("pageerror", lambda e: q.errors.append(str(e)))
        q.goto(env.url + "/?view=classic#moneylines")
        q.locator("[data-mlsport=nba]").click()
        q.wait_for_selector(".ml-game")
        g = q.locator(".ml-game").filter(has=q.locator("h4", has_text=none_g["teams"][0]))
        info = g.locator(".ml-match-info").inner_text()
        assert "No Grader pick: no current price or matchup factor points to either side." in info, info
        assert "tie-break" not in info and g.locator("details.ml-pick").count() == 0
        gl = q.locator(".ml-game").filter(has=q.locator("h4", has_text=level_g["teams"][0]))
        assert min(level_g["teams"]) in gl.locator("details.ml-pick summary").inner_text()
        assert not p.errors and not q.errors, (p.errors, q.errors)
    finally:
        c.close()


def test_exchange_prices_leave_at_the_servers_limit_without_a_refresh_on_both_pages(browser, env, monkeypatch):
    """An exchange source older than moneyline.STALE_AFTER (180 s, on the server's clock) is no longer a current price: the v3 view
    and the classic tab drop its rows and its status entry with no new answer, and still list the same rows as each other."""
    docs = payloads()
    for k in ("polymarket", "kalshi"):
        docs["cs2"]["sources"][k]["age_s"] = 160.0                                         # built 5 s ago: 165 s old on load
    c, p, f = open_page(browser, env, monkeypatch, DESK, docs=docs, clock=True)
    try:
        q = c.new_page()
        q.errors = []
        q.on("pageerror", lambda e: q.errors.append(str(e)))
        q.clock.install()
        q.goto(env.url + "/?view=classic#moneylines")
        p.locator("[data-v3x-sport=cs2]").click()
        p.wait_for_selector("#v3-ml-section .v3x-ml")
        q.locator("[data-mlsport=cs2]").click()
        q.wait_for_selector(".mlrow")
        rows_v3 = """[...document.querySelectorAll('#v3-ml-section .v3x-ml')].map(a => [a.querySelector('h3').textContent,
            [...a.querySelectorAll('tbody tr')].map(r => [r.querySelector('th').firstChild.textContent, ...[...r.querySelectorAll('td')].map(t => t.textContent)])])"""
        rows_classic = """[...document.querySelectorAll('.mlrow')].map(a => [a.querySelector('h4').textContent,
            [...a.querySelectorAll('.ml-compare tbody tr')].map(r => [r.querySelector('th').firstChild.textContent, ...[...r.querySelectorAll('td')].map(t => t.textContent)])])"""
        ex = lambda rows: sum(r[0] in ("Polymarket", "Kalshi") for _, rs in rows for r in rs)        # noqa: E731
        before_v3, before_cl = p.evaluate(rows_v3), q.evaluate(rows_classic)
        assert before_v3 == before_cl and ex(before_v3) > 0
        assert "Polymarket: prices from" in p.locator(".v3x-ml-count").inner_text()
        hits = dict(f.hits)
        p.clock.run_for(20000)                                                              # 185 s old: past the limit
        q.clock.run_for(20000)
        q.locator("[data-mlsport=cs2]").click()                                             # the classic tab re-draws on a click
        after_v3, after_cl = p.evaluate(rows_v3), q.evaluate(rows_classic)
        assert ex(after_v3) == 0 and after_v3 == after_cl, (after_v3[:2], after_cl[:2])
        assert "prices from" not in p.locator(".v3x-ml-count").inner_text() and "prices from" not in q.locator("#bstatus").inner_text()
        assert f.hits.get("cs2") == hits.get("cs2")                                          # no new answer was needed
        assert not p.errors and not q.errors, (p.errors, q.errors)
    finally:
        c.close()
