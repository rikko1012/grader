"""The ordinary signed-in app across leagues. No live feeds or member records."""
import time
from urllib.parse import parse_qs, urlsplit

import pytest

import whop_auth
import workspace_newsports as expansion
from tests.test_board_first_1222 import board_of, line, stamp
from tests.test_upgrade_browser import PHONE, browser, context, env  # noqa: F401

SPORTS = {"nba", "nfl", "cs2", "lol", "dota", "soccer", "tennis", *expansion.NEW_SPORTS}
DFS = {"nba", "nfl", "nhl", "cfb", "cbb"}
PICK = ".pgd-header [data-field=sport]"
ROW = ".pgd-market-row [data-desk=row]"
TOOLS = "#hub-tools-body .h-tool-grid"


@pytest.fixture
def member(env, browser, monkeypatch):  # noqa: F811
    for flag in ("SCOUT_UI_V3", "SCOUT_TOOLS_NEW", "SCOUT_SOCCER_ENABLED", "SCOUT_TENNIS_ENABLED", "SCOUT_DOTA_ENABLED"):
        monkeypatch.setenv(flag, "1")
    monkeypatch.setenv("SCOUT_BOARD_FIRST", "0")
    for sport in expansion.NEW_SPORTS:
        monkeypatch.setenv(expansion.switch_name(sport), "1")
    monkeypatch.setattr(expansion, "inventory", lambda srv, names, budget=1.5, again=None: (set(names), False))
    now = int(time.time())
    calls, errors = [], []
    mode = {}
    boards = {s: board_of([line(i, now, sport=s, player=s.upper(), offer__revision="v1",
                                 game=f"{s}:espn:71", event__teams=["ATL", "BOS"], event__label="ATL @ BOS",
                                 event__id_kind="canonical", player__team="ATL", player__opponent="BOS")],
                         sport=s, board_at=stamp(now)) for i, s in enumerate(sorted(SPORTS), 1)}

    def local(route):
        req = route.request
        if not req.url.startswith(env.url + "/"):
            return route.abort()
        u = urlsplit(req.url)
        sport = parse_qs(u.query).get("sport", ["cs2" if u.path == "/api/upgrade/board" else ""])[0]
        if mode.get("deny") == u.path:
            del mode["deny"]
            return route.fulfill(status=403, json={"error": "temporarily_unavailable"})
        if u.path == "/api/upgrade/board" and sport in boards:
            return route.fulfill(body=mode.get("test_board", {}).get(sport, boards[sport]), content_type="application/json")
        if u.path == "/api/upgrade/desk-prices":
            return route.fulfill(json={"v": 1, "sport": sport, "groups": []})
        if u.path == "/api/upgrade/game-books":
            book = {"id": "draftkings", "label": "DraftKings",
                    "markets": {"money-line": {"awayOdds": 112, "homeOdds": -125}}}
            game = {"id": "espn:71", "league": "nba", "away": "ATL", "home": "BOS", "seen_at": stamp(now),
                    "start_utc": stamp(now + 7200), "books": {"draftkings": book}}
            return route.fulfill(json={"source": "ESPN", "league": "nba", "observed_at": stamp(now), "events": [game]})
        if u.path == "/api/upgrade/desk":
            calls.append((sport, bool(req.headers.get("x-upgrade-member"))))
            if mode.get("ended"):
                return route.fulfill(status=401, json={"error": "unauthorized"})
        if u.path == "/auth/me" and "ended" in mode:
            active = not mode["ended"]
            return route.fulfill(json={"required": True, "member": active, "signed_in": active})
        return route.continue_()

    c = context(browser, env, PHONE)
    try:
        c.route("**/*", local)
        c.add_init_script("""try {
            localStorage.setItem('scout-tour-v1','seen');
            localStorage.setItem('pgdesk.v1.refresh','0');
        } catch {}""")
        p = c.new_page()
        p.set_default_timeout(8000)
        p.on("pageerror", lambda exc: errors.append(str(exc)))
        yield p, env.url, calls, mode
        assert not errors
        assert calls and all(s in SPORTS and signed for s, signed in calls)
    finally:
        c.close()


def ready(p, sport):
    p.locator(ROW, has_text=f"Player {sport.upper()}").wait_for()
    assert p.locator(PICK).input_value() == sport
    assert p.locator(ROW).count() == 1


def options(p):
    return p.locator(PICK).evaluate("s=>[...s.options].map(o=>o.value)")


def test_cold_tools_load_once_and_follow_member_leagues(member):
    p, url, calls, _ = member
    p.goto(url + "/#/tools")
    p.locator(TOOLS).wait_for()
    bundle = p.locator("script[src^='/v3/market-desk.js']")
    assert not calls and not bundle.count()
    p.locator(TOOLS + " a[href='/#/tools?v3=markets']").click()
    p.locator(ROW).wait_for()
    assert set(options(p)) == SPORTS
    for sport in sorted(SPORTS):
        if p.locator(PICK).input_value() != sport:
            p.locator(PICK).select_option(sport)
        ready(p, sport)
    assert len(calls) <= len(SPORTS) + 1
    previous = p.locator(PICK).input_value()
    p.locator(".pgd-nav [data-tab=dfs]").click()
    p.locator(".pgd-dfs-head").wait_for()
    assert set(options(p)) == DFS and p.locator(PICK).input_value() in DFS
    p.go_back()
    ready(p, previous)
    assert bundle.count() == 1
    p.locator("[data-v3-nav=board]:visible").first.click()
    p.locator("#hub-board-section").wait_for()
    p.locator(".pgd").wait_for(state="detached")


def test_from_board_and_back_with_a_price_drawer(member):
    p, url, _, _ = member
    p.goto(url + "/#/board")
    p.locator("#hub-sports [data-hub=sport][data-id=nfl]").click()
    p.locator("#hub-sports [data-id=nfl][aria-pressed=true]").wait_for()
    p.locator("[data-v3=more]:visible").first.click()
    p.locator("#sc-v3-more [data-v3-more-key=markets]").click()
    ready(p, "nfl")
    assert parse_qs(urlsplit(p.url).fragment.split("?", 1)[1]).get("lg") == ["nfl"]
    p.locator(PICK).select_option("soccer")
    ready(p, "soccer")
    p.locator(ROW).click()
    p.locator(".pgd-overlay[role=dialog]").wait_for()
    p.go_back()
    ready(p, "nfl")
    assert not p.locator(".pgd-overlay").count()
    p.go_back()
    p.locator("#hub-board-section").wait_for()
    p.locator(".pgd").wait_for(state="detached")


def test_cold_game_link_back_and_rescheduled_match(member):
    p, url, _, _ = member
    p.goto(url + "/#/tools?v3=markets&lg=nba&scope=games")
    link = p.locator(".pgd-game a[href*='event=']")
    href = link.get_attribute("href")
    query = parse_qs(urlsplit(href).fragment.split("?", 1)[1])
    assert query["lg"] == ["nba"] and query["event"] == ["nba:espn:71"]
    link.click()
    ready(p, "nba")
    assert "ATL @ BOS" in p.locator(".pgd-event").inner_text()
    p.go_back()
    link.wait_for()
    original = query["start"][0]
    p.goto(url + href.replace(original, str(int(original) + 1000)))
    p.locator("[data-desk=all-lines]").wait_for()
    assert not p.locator(ROW).count()
    p.locator("[data-desk=all-lines]").click()
    ready(p, "nba")


@pytest.mark.parametrize("route", ["desk", "desk-prices"])
def test_one_denied_refresh_cannot_permanently_blank_a_valid_session(member, route):
    p, url, _, mode = member
    p.goto(url + "/#/tools?v3=markets&lg=nba")
    ready(p, "nba")
    mode.update(ended=False, deny="/api/upgrade/" + route)
    with p.expect_response(lambda r: urlsplit(r.url).path == "/auth/me"):
        p.locator(".pgd-header [data-desk=refresh]").click()
    p.locator(".pgd-header [data-desk=refresh]:enabled").wait_for()
    assert not p.locator("#u-session, #u-account-changed").count()
    with p.expect_response(lambda r: urlsplit(r.url).path == "/api/upgrade/" + route and r.status == 200):
        p.locator(".pgd-header [data-desk=refresh]").click()
    ready(p, "nba")


@pytest.mark.parametrize("ended", [True, False], ids=["ended-session", "different-account"])
def test_member_boundary_clears_open_drawer(member, ended):
    p, url, calls, mode = member
    p.goto(url + "/#/tools?v3=markets&lg=soccer")
    ready(p, "soccer")
    p.locator(ROW).click()
    p.locator(".pgd-overlay[role=dialog]").wait_for()
    if ended:
        mode["ended"] = True
    else:
        p.context.add_cookies([{"name": whop_auth.COOKIE, "value": "good-another-fixture", "url": url}])
    with p.expect_response(lambda r: "/api/upgrade/desk?sport=soccer" in r.url) as reply:
        p.evaluate("GraderBoard.deskRules('soccer').catch(()=>null)")
    assert reply.value.status == (401 if ended else 409)
    p.locator("#u-session" if ended else "#u-account-changed").wait_for()
    p.locator(".pgd").wait_for(state="detached")
    n = len(calls)
    p.evaluate("ScoutV3.tools.sync()")
    assert not p.locator(".pgd,.pgd-overlay").count() and len(calls) == n


def test_pickem_render_matches_cs2_record_and_soccer_excluding_push(member):
    from workspace_api import record_of

    p, url, _, mode = member
    now = int(time.time())
    cs = record_of(dict(nick="OneSide", player_id=123, team="A", opponent="B", match_id="cs-game",
                        book="prizepicks", id="c1", grade="B+", over_available=True, under_available=True,
                        start=stamp(now + 7200), seen_at=now - 5, units=0, prop="kills", line=20.5,
                        side="Less", p=.612, proj=19.3))
    sc = line(1, now, "soccer", player="Midfielder", book="prizepicks", ln=3, stat="shots",
              offer__revision="s-v1", scout__p_push=.1, scout__units=0)
    mode["test_board"] = {s: board_of([r], sport=s, board_at=stamp(now)) for s, r in (("cs2", cs), ("soccer", sc))}
    for s, label, prob in (("cs2", "Under", "61.2%"), ("soccer", "Over", "60.0%")):
        p.goto(url + f"/#/tools?v3=markets&panel=pickem&lg={s}")
        row = p.locator(".pgd-pickem " + ROW)
        # Hash navigation can resolve before the previous league leaves the screen.
        row.filter(has_text="OneSide" if s == "cs2" else "Midfielder").wait_for()
        assert p.locator(PICK).input_value() == s
        assert row.count() == 1
        text = row.inner_text()
        assert label in text and prob in text and "0U" in text, text
        row.click()
        drawer = p.locator(".pgd-overlay")
        drawer.wait_for()
        assert prob in drawer.inner_text() and drawer.locator("[data-desk=add]").count() == 0
        if s == "cs2":
            assert "38.8%" not in drawer.inner_text()
        else:
            assert "10.0% push" in drawer.inner_text()
        drawer.locator(".pgd-sheet-top [data-desk=hide]").click()
        drawer.wait_for(state="detached")
