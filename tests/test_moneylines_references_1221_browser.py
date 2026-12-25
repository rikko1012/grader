"""Eight additional Moneylines leagues on v3. Local member fixture, synthetic provider rows,
the real team-odds and research-games serializers, and no real provider calls."""
import json
from copy import deepcopy
from datetime import datetime, timedelta, timezone
from types import SimpleNamespace
from urllib.parse import parse_qs, urlsplit

import pytest

import research_games
import server
import team_odds
import workspace_newsports
from tests.test_ui_v3_moneylines_states_browser import Feeds, expansion_doc
from tests.test_ui_v3_views_browser import payloads, shot
from tests.test_upgrade_browser import browser, context, env, no_h_scroll  # noqa: F401


@pytest.fixture(autouse=True)
def old_cards(monkeypatch):
    """These tests read the first reference cards; the calm ones (ui_v3.LAUNCH "calmedge") show the same games and percentages."""
    monkeypatch.setenv("SCOUT_LAUNCH_OFF", "calmedge")


SPORTS = ("dota", "valorant", "cod", "nhl", "wnba", "mlb", "cbb", "cfb")
PICK = ".v3x-choose"
CARDS = "#v3-ml-section .v3x-reference"
REFRESH = '[data-v3x="ml-refresh"]'
NAMES = [("Montréal", "Toronto"), ("Boston", "Chicago"), ("Calgary", "Seattle"), ("Ottawa", "Vancouver")]


def pill(sport):
    return f'[data-v3x-sport="{sport}"]'


def prices(sport, now, pairs=None):
    """The server inverts a two-sided midpoint to follow the board team's order."""
    fixtures, events = [], {}
    for i, pair in enumerate(pairs or NAMES[:1]):
        start = now + timedelta(hours=3 + i)
        eid = f"pp-{i}" if sport == "dota" else f"{sport}:fixture:{i}"
        events[eid] = (list(pair), start)
        fixtures.append({"markets": [{"id": f"game-{i}", "outcomes": list(reversed(pair)), "closed": False,
                                       "sportsMarketType": "moneyline", "gameStartTime": start.isoformat(),
                                       "bestBid": .36 + .08 * i, "bestAsk": .40 + .08 * i}]})
    raw = team_odds.winners(fixtures, now.timestamp() - 20)
    saved = team_odds.games(sport, events, raw, team_odds.fits(sport, str.casefold), now)
    assert len(saved) == len(events)
    base = {"sport": sport, "events": saved}
    cached = {"sport": sport, "events": {}}
    for eid in saved:
        cached["events"].update(research_games.payload(SimpleNamespace(), sport, base, now, only=eid)["events"])
    assert len(cached["events"]) == len(saved)
    return base, cached


def open_refs(browser, env, monkeypatch, width, theme="dark", *, clock=False, all_sports=True):
    monkeypatch.setenv("SCOUT_UI_V3", "1")
    monkeypatch.setenv("SCOUT_RESEARCH_1220", "1")
    monkeypatch.setenv("SCOUT_TOUR", "0")  # mount without the optional tour's /me getter
    monkeypatch.setenv("SCOUT_WHOP_PIXEL", "0")
    c = context(browser, env, {"width": width, "height": 900 if width > 500 else 844})
    c.route("**/*", lambda r: r.continue_() if r.request.url.startswith(env.url + "/") else r.abort())
    c.add_init_script(f"localStorage.setItem('scout-theme','{theme}')")
    now = datetime.now(timezone.utc)
    sales = SimpleNamespace(now=now, hits=[], reads=[], saved={}, direct={})
    for sport in SPORTS:
        sales.direct[sport], sales.saved[sport] = prices(sport, now, NAMES if sport == "nhl" else None)
    if not all_sports:
        sales.saved = {s: {"sport": s, "events": {}, "pending": True} for s in SPORTS}
    legacy = payloads()
    for sport in ("soccer", "tennis"):
        legacy[sport] = expansion_doc(sport)[0]
    # The archived LoL response has no games. Give the fourteen-league
    # interaction test a priced fixture instead of counting an empty tab.
    legacy["lol"] = {"league": "lol", "observed_at": now.isoformat(), "games": [{
        "id": "lol:demo", "teams": ["Blue", "Red"], "start": (now + timedelta(hours=4)).isoformat(),
        "seen_at": now.isoformat(), "quotes": [{"kind": "midpoint", "source": "Polymarket", "prices": [0.4, 0.6]}]
    }]}
    feeds = Feeds(legacy)
    c.route("**/api/moneyline-games?*", feeds.handle)
    c.route("**/api/moneylines", feeds.handle)

    def serve(route):
        u = urlsplit(route.request.url)
        key = parse_qs(u.query)["sport"][0]
        explicit = u.path.endswith("/team-odds")
        (sales.hits if explicit else sales.reads).append(key)
        doc = (sales.direct if explicit else sales.saved).get(key, 404)
        if callable(doc):
            return doc(route)
        if isinstance(doc, int):
            return route.fulfill(status=doc, json={"error": "off"})
        route.fulfill(json=doc, headers={"X-Served-At": sales.now.isoformat()})

    c.route("**/api/upgrade/team-odds?*", serve)
    c.route("**/api/upgrade/research-games?*", serve)
    p = c.new_page()
    p.errors = []
    p.on("pageerror", lambda e: p.errors.append(str(e)))
    if clock:
        p.clock.install()
    return c, p, sales


def visit(p, env):
    p.goto(env.url + "/#/tools?v3=moneylines")
    p.wait_for_selector("#v3-ml-section:not([hidden])")
    p.wait_for_selector(".v3x-division[aria-label=NBA] .v3x-ml")


def board(p, sport, eid, start, names):
    p.evaluate("""([sport, id, start, teams]) => window.ScoutV3.acceptBoard(sport, [{
      sport, offer:{platform:'prizepicks',offer_id:'a'}, event:{id,teams,start_utc:start,status:'scheduled'},
      player:{key:'test'},market:{stat:'test',period:'test'}
    }])""", [sport, eid, start.isoformat(), list(names)])


@pytest.mark.parametrize(("width", "theme"), [(320, "light"), (390, "dark"), (1280, "light"), (1280, "dark")])
def test_all_fourteen_and_each_reference(browser, env, monkeypatch, width, theme):
    c, p, data = open_refs(browser, env, monkeypatch, width, theme)
    try:
        visit(p, env)
        p.wait_for_function("document.querySelectorAll('.v3x-division').length === 14")
        p.wait_for_function("document.querySelectorAll('.v3x-division .v3x-ml').length && document.querySelectorAll('.v3x-division:has(.v3x-ml)').length===14")
        assert p.locator("[data-v3x-sport]:visible").count() == 15
        assert p.locator(PICK + " optgroup").evaluate_all("xs=>xs.map(x=>x.label)") == ["Sports", "Esports"]
        assert len(data.reads) == 8 and set(data.reads) == set(SPORTS)
        assert not data.hits
        assert p.locator(".v3x-division[aria-label=NHL] .v3x-reference").count() == 3
        p.locator("[data-v3x-more=nhl]").click()
        assert p.locator(".v3x-division[aria-label=NHL] .v3x-reference").count() == 4
        assert p.evaluate("document.activeElement.classList.contains('v3x-reference')")
        assert p.locator(PICK).bounding_box()["height"] >= 44
        assert p.locator(PICK).evaluate("""el => {
          const lum=c=>{const v=c.match(/[0-9.]+/g).slice(0,3).map(x=>x/255).map(x=>x<=.04045?x/12.92:((x+.055)/1.055)**2.4);
            return .2126*v[0]+.7152*v[1]+.0722*v[2]};
          const s=getComputedStyle(el),fg=lum(s.color),bg=lum(s.backgroundColor);
          return (Math.max(fg,bg)+.05)/(Math.min(fg,bg)+.05)>=4.5;
        }""")
        for sport in SPORTS:
            p.locator(PICK).select_option(sport)
            assert p.locator(pill(sport)).get_attribute("aria-pressed") == "true"
            assert p.locator(".v3x-division").count() == 1
            assert p.locator(".v3x-older").count() == 0
            assert not p.locator(".v3x-ml-pick, .v3x-ml-vs, .v3x-mlt .is-best").count()
            assert "reference only" in p.locator(".v3x-division .v3x-sub").inner_text()
            scope = "Series winner" if sport in ("dota", "valorant", "cod") else "Game winner"
            assert scope in p.locator(".v3x-division h2").inner_text()
            first = p.locator(CARDS).first
            assert first.locator("time").count() == 0
            assert first.locator("bdi").all_text_contents() == ["Montréal", "Toronto"]
            assert first.locator("strong").all_text_contents() == ["62.0%", "38.0%"]
            assert "Polymarket" in first.inner_text()
            assert p.locator(pill(sport)).evaluate("""b=>{const x=b.getBoundingClientRect(), y=b.parentElement.getBoundingClientRect();
              return x.height>=44 && x.right<=y.right+1 && x.left>=y.left-1}""")
        p.locator(PICK).select_option("nhl")
        board(p, "nhl", "nhl:fixture:0", data.now + timedelta(hours=3), reversed(NAMES[0]))
        assert p.locator(CARDS + " time").count() == 1
        no_h_scroll(p)
        assert p.locator(CARDS).evaluate_all("xs=>xs.every(x=>x.scrollWidth<=x.clientWidth+1)")
        shot(p, f"references-{width}-{theme}")
        search = p.locator("#v3-ml-section input[type=search]")
        search.fill("montreal")
        p.wait_for_function("document.querySelectorAll('.v3x-reference').length === 1")
        assert "1 of 4" in p.locator(".v3x-ml-count").inner_text()
        p.locator(pill("nba")).click()
        assert p.locator(pill("nba")).get_attribute("aria-pressed") == "true"
        assert not p.errors and not data.hits
    finally:
        c.close()


def test_cold_prices_require_an_explicit_check_and_share_the_refresh_limit(browser, env, monkeypatch):
    c, p, data = open_refs(browser, env, monkeypatch, 390, clock=True, all_sports=False)
    try:
        data.saved["mlb"] = 404
        data.direct["cod"] = {"sport": "cod", "events": {}}
        data.direct["nhl"] = 503
        visit(p, env)
        p.wait_for_selector(".v3x-choose option[value=cfb]", state="attached")
        assert p.locator(PICK + " option[value=mlb]").count() == 0
        assert p.locator("[data-v3x-sport]:visible").count() == 7
        assert p.locator(CARDS).count() == 0
        p.locator(REFRESH).click()
        p.clock.fast_forward(61000)
        p.wait_for_selector(PICK)
        assert not data.hits
        p.locator(PICK).select_option("cod")
        p.wait_for_selector(".v3x-ref-note:text('No current CoD prices')")
        assert p.locator(pill("all")).get_attribute("aria-pressed") == "true"
        assert not p.locator(pill("cod")).is_visible()
        p.locator(PICK).select_option("cod")
        assert "Recently checked" in p.locator(".v3x-ref-note").inner_text()
        p.locator(PICK).select_option("nhl")
        p.wait_for_selector(".v3x-ref-note:text('Could not check NHL prices')")
        p.locator(PICK).select_option("valorant")
        p.wait_for_selector(pill("valorant") + '[aria-pressed=true]')
        assert data.hits == ["cod", "nhl", "valorant"]
        p.locator(REFRESH).click()
        assert "Recently checked" in p.locator(".v3x-ref-note").inner_text()
        p.clock.fast_forward(121000)
        assert data.hits == ["cod", "nhl", "valorant"]
        data.now += timedelta(seconds=182)
        p.locator(REFRESH).click()
        p.wait_for_selector(".v3x-ref-note", state="hidden")
        assert data.hits == ["cod", "nhl", "valorant", "valorant"]
        assert not p.errors
    finally:
        c.close()


def test_clock_deadlines_malformed_quotes_and_untrusted_labels(browser, env, monkeypatch):
    c, p, data = open_refs(browser, env, monkeypatch, 320, clock=True, all_sports=False)
    try:
        now = data.now
        unsafe = '<img src=x onerror="window.untrusted=true">Oak & Bay'
        valid = next(iter(data.direct["nhl"]["events"].values()))
        bad = [{"source": "<script>1</script>"}, {"prices": [0, 1]}, {"prices": {"length": 2}},
               {"prices": ["0.4", .6]}, {"prices": [.51, .6]}, {"kind": "american"}, {"draw": 1},
               {"expires_at": "no"}, {"seen_at": (now + timedelta(seconds=1)).isoformat()},
               {"seen_at": (now - timedelta(seconds=601)).isoformat()}, {"expires_at": now.isoformat()},
               {"teams": ["TORONTO", "toronto"]}, {"teams": ["", "A"]}, {"teams": [1, "A"]},
               {"started": True}, {"closed": True}, {"suspended": True}, {"start": now.isoformat()}]
        blocked = {f"nhl:bad{i}": dict(valid, **v) for i, v in enumerate(bad)}
        blocked.update({"wnba:bad": valid, "nhl:combo:bad": valid, "nhl:null": None})
        blocked["nhl:soon"] = dict(valid, teams=[unsafe, "O’Neill"], expires_at=(now + timedelta(seconds=20)).isoformat())
        blocked["nhl:copy"] = dict(blocked["nhl:soon"], teams=["O’Neill", unsafe], prices=valid["prices"][::-1])
        data.saved["nhl"] = {"sport": "nhl", "events": blocked}
        data.saved["dota"] = {"sport": "nhl", "events": {"pp-1": valid}}
        data.saved["valorant"] = {"sport": "valorant", "events": ["mismatch"]}
        visit(p, env)
        p.locator(pill("nhl")).click()
        assert p.locator(CARDS).count() == 1
        assert p.locator(CARDS + " bdi").first.text_content() == unsafe
        assert p.locator(CARDS + " img").count() == 0 and not p.evaluate("window.untrusted")
        assert not p.locator(pill("dota")).is_visible()
        assert not p.locator(pill("valorant")).is_visible()
        assert p.locator(CARDS).evaluate("x=>x.scrollWidth<=x.clientWidth+1")
        no_h_scroll(p)
        p.clock.fast_forward(21000)
        assert not p.locator(pill("nhl")).is_visible()
        assert p.locator(CARDS).count() == 0
        assert p.locator(pill("all")).get_attribute("aria-pressed") == "true"
        assert "no longer current" in p.locator(".v3x-ml-count").inner_text()
        assert not p.errors and not data.hits
    finally:
        c.close()


def test_live_board_removes_changed_or_started_and_late_responses_do_not_take_focus(browser, env, monkeypatch):
    c, p, data = open_refs(browser, env, monkeypatch, 390, all_sports=False)
    try:
        data.saved["dota"] = deepcopy(data.direct["dota"])
        data.saved["wnba"] = deepcopy(data.direct["wnba"])
        later = []
        data.direct["cfb"] = later.append
        visit(p, env)
        p.wait_for_selector(pill("wnba"))
        p.wait_for_selector(".v3x-choose option[value=cfb]", state="attached")
        assert p.locator(CARDS).count() == 2
        board(p, "dota", "pp-0", data.now - timedelta(seconds=3), NAMES[0])
        board(p, "wnba", "wnba:fixture:0", data.now + timedelta(hours=2), ["Different", "Game"])
        p.evaluate("['dota','wnba'].forEach(s=>window.ScoutV3.acceptBoard(s,null))")
        assert p.locator(CARDS).count() == 0
        p.locator(PICK).select_option("cfb")
        p.wait_for_selector(".v3x-ref-note:text('Checking CFB')")
        p.locator(pill("nba")).click()
        assert len(later) == 1
        later[0].fulfill(json=prices("cfb", data.now)[0], headers={"X-Served-At": data.now.isoformat()})
        p.wait_for_selector(pill("cfb"))
        assert p.locator(pill("nba")).get_attribute("aria-pressed") == "true"
        assert p.locator(pill("nba")).evaluate("b=>b===document.activeElement") or p.evaluate("document.activeElement===document.body")
        assert not p.errors
    finally:
        c.close()


def test_member_directory_uses_licensed_inventory_and_existing_http_cache(browser, env, monkeypatch):
    """Actual route, current UI, and real /me sports list. No new team source read on entry."""
    c, p, data = open_refs(browser, env, monkeypatch, 390)
    try:
        monkeypatch.setenv("SCOUT_TOUR", "1")
        monkeypatch.setenv("SCOUT_TEAM_ODDS", "1")
        monkeypatch.setenv("UI_NEXT", "1")
        monkeypatch.delenv("SCOUT_DOTA_ENABLED", raising=False)
        for sport in SPORTS[1:]:
            monkeypatch.setenv("SCOUT_NEWSPORT_MEMBER_" + sport.upper(), "1")
        monkeypatch.setattr(workspace_newsports, "inventory", lambda *_: ({"nhl", "valorant"}, False))
        for sport in ("nhl", "valorant", "mlb"):
            encoded = json.dumps(data.direct[sport]).encode()
            server.shared(("ws_team_odds", sport), lambda: (200, encoded), ttl=35)
        c.unroute("**/api/upgrade/research-games?*")
        reads = []
        p.on("request", lambda r: reads.append(parse_qs(urlsplit(r.url).query)["sport"][0])
             if "/api/upgrade/research-games?" in r.url else None)
        visit(p, env)
        p.wait_for_selector(pill("nhl"), timeout=7000)
        p.wait_for_selector(pill("valorant"), timeout=7000)
        assert sorted(reads) == ["nhl", "valorant"]
        assert not p.locator(pill("mlb")).is_visible()
        assert not p.locator(PICK + " option[value=mlb]").count()
        assert not data.hits and not p.errors
        p.locator(pill("nhl")).click()
        assert p.locator(CARDS).count() == 4
        shot(p, "moneylines-saved-http-390-dark")
        no_h_scroll(p)
    finally:
        c.close()


def test_session_rejection_discards_prices_and_blocks_further_checks(browser, env, monkeypatch):
    c, p, data = open_refs(browser, env, monkeypatch, 390, clock=True)
    try:
        data.saved["cfb"] = {"sport": "cfb", "events": {}, "pending": True}
        data.direct["cfb"] = 401
        visit(p, env)
        p.wait_for_selector(pill("nhl"))
        p.wait_for_selector(PICK + " option[value=cfb]", state="attached")
        p.locator(PICK).select_option("cfb")
        p.wait_for_selector(PICK, state="hidden", timeout=4000)
        assert not p.locator(CARDS).count()
        seen = len(data.reads)
        p.clock.run_for(62000)
        p.locator(REFRESH).click()
        p.clock.run_for(1000)
        assert not p.locator(CARDS).count() and len(data.reads) == seen and data.hits == ["cfb"]
        assert not p.errors
    finally:
        c.close()


def test_feature_off_preserves_original_six_feeds(browser, env, monkeypatch):
    c, p, data = open_refs(browser, env, monkeypatch, 390)
    try:
        monkeypatch.setenv("SCOUT_RESEARCH_1220", "0")
        visit(p, env)
        p.wait_for_function("document.querySelectorAll('.v3x-division .v3x-ml').length >= 6")
        p.wait_for_selector(".v3x-division[aria-label=Tennis] .v3x-ml")
        p.wait_for_timeout(400)
        assert p.locator("[data-v3x-sport]:visible").count() == 7
        assert p.locator(PICK).is_hidden()
        assert not data.hits and not data.reads and not p.errors
    finally:
        c.close()
