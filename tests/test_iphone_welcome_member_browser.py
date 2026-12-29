"""Member-side handoff from the app's welcome screen, using only the local fixture."""
import os
from pathlib import Path

import pytest

import whop_auth
from tests.test_upgrade_browser import browser, env, no_h_scroll, OWNER  # noqa: F401
from tests.test_ui_v3_board_browser import PROD_FLAGS, ROW
from tests.test_workspace_newsports_1211 import ns  # noqa: F401
from tests.test_workspace_newsports_1211_browser import fixture_board

UA = "Mozilla/5.0 (iPhone; CPU iPhone OS 18_0 like Mac OS X) AppleWebKit/605.1.15 PropGraderApp/1.0"
LINK = "/#/board?welcome=1&sports=nba,nfl,cs2&apps=underdog,prizepicks&focus="
SPORTS = "#hub-sports [data-hub=sport]"
APPS = "#hub-platform [data-hub=book]"
ACTIVE = SPORTS + '[aria-pressed="true"]'


def shot(p, name):
    if os.environ.get("WELCOME_SHOTS"):
        out = Path(os.environ["WELCOME_SHOTS"])
        out.mkdir(exist_ok=True, parents=True)
        p.screenshot(path=str(out / (name + ".png")))


@pytest.fixture
def phone(browser, env, monkeypatch):
    for flag in ("SCOUT_UI_V3", "SCOUT_IPHONE_WELCOME", *PROD_FLAGS):
        monkeypatch.setenv(flag, "1")
    contexts = []

    def create(path, *, ua=UA, width=390, setup=None, enabled=True):
        monkeypatch.setenv("SCOUT_RESEARCH_1220", "1" if enabled else "0")
        ctx = browser.new_context(user_agent=ua, viewport={"width": width, "height": 844}, has_touch=True)
        contexts.append(ctx)
        ctx.route("https://**/*", lambda route: route.abort())
        ctx.add_cookies([{"name": whop_auth.COOKIE, "value": f"good-{OWNER}", "url": env.url}])
        p = ctx.new_page()
        p.errors, p.writes = [], []
        p.on("pageerror", lambda exc: p.errors.append(str(exc)))
        p.on("request", lambda req: p.writes.append(req.url.split("?")[0].removeprefix(env.url))
             if req.method not in {"GET", "HEAD"} else None)
        p.set_default_timeout(7000)
        p.add_init_script("""window.stripped=0;
          const replace=history.replaceState.bind(history);
          history.replaceState=(a,b,c)=>{
            if (String(c)==='#/board'&&location.hash.includes('welcome=')) window.stripped++;
            return replace(a,b,c);
          };""")
        if setup:
            setup(p)
        p.goto(env.url + path)
        p.wait_for_selector(ROW, state="attached", timeout=20000)
        return p

    yield create
    for ctx in contexts:
        ctx.close()


def settled(p, sport, mode="board"):
    p.wait_for_selector(ACTIVE + f'[data-id="{sport}"]')
    p.wait_for_selector(f'#hub-board-section[data-rx-mode="{mode}"]')
    p.wait_for_function("!document.querySelector('#hub-sports [data-reserving]')")
    p.wait_for_timeout(120)
    assert p.locator(ACTIVE).get_attribute("data-id") == sport
    assert p.locator("#hub-board-section").get_attribute("data-rx-mode") == mode
    assert not p.errors
    no_h_scroll(p)


def check_clean(p):
    assert p.evaluate("location.pathname+location.search+location.hash") == "/#/board"
    assert p.evaluate("window.stripped") == 1
    assert not p.writes
    assert not p.evaluate("""[localStorage,sessionStorage].some(store=>
      Object.values(store).some(value=>/welcome=|nba,nfl,cs2|underdog,prizepicks/.test(value)))""")


def test_priorities_are_one_visit_only(phone):
    p = phone(LINK + "board", width=320)
    settled(p, "nba")
    check_clean(p)
    sport_ids = p.locator(SPORTS).evaluate_all("buttons=>buttons.map(b=>b.dataset.id)")
    assert sport_ids[:3] == ["all", "nba", "nfl"]
    assert {"cs2", "lol"} <= set(sport_ids)
    assert p.locator(APPS + "[data-id=all]").get_attribute("aria-pressed") == "true"
    ids = p.locator(APPS + "[data-id]").evaluate_all("buttons=>buttons.sort((a,b)=>a.style.order-b.style.order).map(b=>b.dataset.id)")            # the row itself stands behind Apps, as on the site
    assert ids.index("underdog") < ids.index("prizepicks")
    shot(p, "320-board")
    p.locator(".rx-sport-list").click()
    sheet = p.locator("dialog[open] .rx-sports-menu")
    assert sheet.locator("h3").all_inner_texts() == ["Sports", "Esports"]
    assert sheet.locator("[data-rx=chooseSport]").evaluate_all("buttons=>buttons.map(b=>b.dataset.rid)") == sport_ids
    shot(p, "320-sports")
    sheet.locator("[data-rid=cs2]").click()
    settled(p, "cs2")
    p.locator(".rx-book-list").click()
    books = p.locator("dialog[open] .rx-book-menu [data-rx=book]")
    assert books.evaluate_all("buttons=>buttons.map(b=>b.dataset.rid)")[:3] == ["all", "underdog", "prizepicks"]
    shot(p, "320-apps")
    p.locator("dialog[open] [data-rx=close]").last.click()
    p.locator(SPORTS + "[data-id=all]").click()
    settled(p, "all")
    p.evaluate("location.hash='#/board?welcome=1&sports=cs2&apps=underdog&focus=form'")
    settled(p, "all")
    assert p.evaluate("window.stripped") == 1
    p.evaluate("location.hash='#/board'")
    settled(p, "all")
    # Reload as soon as the selected board has settled. Market reads can still be
    # outstanding, and a real reload must discard visit-only choices then too.
    assert p.evaluate("location.hash") == "#/board"
    p.reload(wait_until="domcontentloaded")
    settled(p, "all")
    assert p.evaluate("window.stripped") == 0
    assert p.locator(APPS + "[data-id=underdog]").evaluate("b=>b.style.order") == ""


@pytest.mark.parametrize("manual", [False, True])
def test_initial_read_does_not_race_user_choice(phone, manual):
    waiting = []
    p = phone(LINK + "form", setup=lambda page: page.route("**/api/upgrade/board?sport=nba", lambda route: waiting.append(route)))
    p.wait_for_selector(SPORTS + "[data-id=cs2]")
    assert len(waiting) == 1
    if manual:
        p.locator(SPORTS + "[data-id=cs2]").click()
    else:
        assert p.locator(ACTIVE).get_attribute("data-id") == "all"
    waiting.pop().continue_()
    p.wait_for_selector(SPORTS + "[data-id=nba]")
    settled(p, "cs2" if manual else "nba", "board" if manual else "form")
    if not manual:
        check_clean(p)


@pytest.mark.parametrize("order,target", [("nba,cs2,nfl", "cs2"), ("nba", "all")])
def test_first_actual_available_sport(phone, order, target):
    def empty(route):
        response = route.fetch()
        data = response.json()
        data["records"] = []
        route.fulfill(response=response, json=data)

    p = phone(LINK.replace("nba,nfl,cs2", order) + "board",
              setup=lambda page: page.route("**/api/upgrade/board?sport=nba", empty))
    settled(p, target)
    check_clean(p)
    assert not p.locator(SPORTS + "[data-id=nba]").count()
    if target == "cs2":
        p.locator(".rx-sport-list").click()
        assert p.locator("dialog[open] .rx-sports-menu h3").all_inner_texts() == ["Esports", "Sports"]


@pytest.mark.parametrize("late,target", [(True, "wnba"), (False, "nba")])
def test_current_inventory_must_confirm_expansion_sport(phone, ns, monkeypatch, tmp_path, late, target):
    import workspace_newsports as wn
    fixture_board(ns, monkeypatch, tmp_path)
    reads = []

    def inventory(*_):
        reads.append(1)
        if len(reads) == 1:
            return {"valorant"}, True
        return ({"valorant", "wnba"} if late else {"valorant"}), False

    monkeypatch.setattr(wn, "inventory", inventory)
    p = phone(LINK.replace("nba,nfl,cs2", "wnba,nba,cs2") + "board")
    settled(p, target)
    check_clean(p)
    assert len(reads) >= 2
    sports = p.locator(SPORTS).evaluate_all("bs=>bs.map(b=>b.dataset.id)")
    assert sports[1] == target
    assert {"all", "nba", "nfl", "cs2", "lol", "valorant"} <= set(sports)
    assert ("wnba" in sports) == late
    if late:
        assert "Jordan Avery" in p.locator("#hub-rows").inner_text()
        p.locator(".rx-sport-list").click()
        shot(p, "390-discovery")


def test_form_needs_history_not_merely_an_available_price_or_grade(phone):
    def without_history(route):
        response = route.fetch()
        data = response.json()
        for row in data["records"]:
            row["history"] = {}
        route.fulfill(response=response, json=data)

    p = phone(LINK + "form", setup=lambda page: page.route("**/api/upgrade/board?sport=nba", without_history))
    settled(p, "nba")
    check_clean(p)
    assert p.locator(ROW).first.is_visible()


@pytest.mark.parametrize("focus", ["form", "gaps"])
def test_focus_requires_current_evidence(phone, focus):
    p = phone(LINK + focus)
    settled(p, "nba", focus)
    check_clean(p)
    pane = p.locator("#hub-board-section .rx-body:visible").first
    assert "No cross-app gaps" not in pane.inner_text()
    assert "Jay Brown" in pane.inner_text()
    shot(p, "390-" + focus)


@pytest.mark.parametrize("hidden_only", [False, True])
def test_saved_app_visibility_and_no_empty_gap(phone, hidden_only):
    def prefs(route):
        response = route.fetch()
        data = response.json()
        data["prefs"] = data.get("prefs") or {}
        data["prefs"].setdefault("researchHub", {})["apps"] = {
            "hide": ["underdog"], "order": ["prizepicks", "underdog"]}
        route.fulfill(response=response, json=data)

    def setup(page):
        page.route("**/api/upgrade/state", prefs)
        if hidden_only:
            def hidden(route):
                response = route.fetch()
                data = response.json()
                data["records"] = [r for r in data["records"] if r["offer"]["platform"] == "underdog"]
                route.fulfill(response=response, json=data)
            page.route("**/api/upgrade/board?sport=nba", hidden)

    p = phone(LINK.replace("nba,nfl,cs2", "nba,cs2") + "gaps", setup=setup)
    settled(p, "cs2" if hidden_only else "nba")
    check_clean(p)
    assert p.locator(APPS + "[data-id=underdog]").is_hidden()
    p.locator(".rx-book-list").click()
    assert p.locator("dialog[open] [data-rx=book][data-rid=underdog]").count() == 0


def test_approved_extra_only_if_tab_has_lines(phone, monkeypatch):
    import book_providers
    for flag in ("UI_NEXT", "SCOUT_WORKSPACE_V2", "SCOUT_BOOK_LINES", "SCOUT_BOOK_DRAFTKINGS"):
        monkeypatch.setenv(flag, "1")
    book_providers.reset()
    try:
        def setup(page):
            page.route("**/api/upgrade/book-lines*", lambda r: r.fulfill(json={
                "books": {"draftkings": {"nba": 1, "cs2": 0}, "unsupported": {"nba": 6}}}))

        p = phone(LINK.replace("underdog,prizepicks", "unsupported,draftkings,underdog") + "board", setup=setup)
        settled(p, "nba")
        check_clean(p)
        p.wait_for_selector(APPS + "[data-id=draftkings]", state="attached")
        p.locator(".rx-book-list").click()
        books = p.locator("dialog[open] .rx-book-menu [data-rx=book]")
        assert books.evaluate_all("buttons=>buttons.map(b=>b.dataset.rid)") == ["all", "draftkings", "underdog", "prizepicks"]
        shot(p, "390-enabled-apps")
        p.locator("dialog[open] [data-rx=close]").last.click()
        p.locator(SPORTS + "[data-id=cs2]").click()
        settled(p, "cs2")
        assert p.locator(APPS + "[data-id=draftkings]").is_hidden()
    finally:
        book_providers.reset()


def test_skipped_setup_preserves_route(phone):
    p = phone("/#/board?sport=nfl")
    settled(p, "nfl")
    assert p.url.endswith("/#/board?sport=nfl")
    assert not p.evaluate("window.stripped")
    assert not p.writes


def test_only_app_me_gets_opt_in_field(phone, env, monkeypatch):
    p = phone("/#/board")

    def features(ua):
        response = p.request.get(env.url + "/api/upgrade/me", headers={"User-Agent": ua})
        assert response.ok
        return response.json()["features"]

    normal, app = features("Test browser"), features(UA)
    assert "iphone_welcome" not in normal
    assert app == {**normal, "iphone_welcome": True}
    assert "iphone_welcome" not in features(UA + "1")
    for flag in ("SCOUT_IPHONE_WELCOME", "SCOUT_RESEARCH_1220"):
        monkeypatch.setenv(flag, "0")
        assert "iphone_welcome" not in features(UA)
        monkeypatch.setenv(flag, "1")


@pytest.mark.parametrize("extra,target", [("", "nba"), ("&sport=cs2&open=madeup", "all")])
def test_late_research_load_cannot_leak_untrusted_parameters(phone, extra, target):
    def late(page):
        # Keep optional views unavailable until the regular board has already routed.
        page.add_init_script("""
          let views, ready=false;
          const dispatch=window.dispatchEvent.bind(window);
          window.dispatchEvent=e=>e.type==='scout:research-ready'&&!ready?true:dispatch(e);
          Object.defineProperty(window,'ScoutResearch',{
            configurable:true,get(){return ready?views:undefined;},set(v){views=v;}
          });
          window.finishViews=()=>{ready=true;window.dispatchEvent(new Event('scout:research-ready'));};
        """)

    p = phone(LINK + "board" + extra, setup=late)
    assert p.locator(ACTIVE).get_attribute("data-id") == "all"
    assert not p.locator(".rx-bar").count()
    check_clean(p)
    p.evaluate("window.finishViews()")
    settled(p, target)
    check_clean(p)


def test_scratch_never_consumes_member_display_choices(phone):
    def scratch(route):
        response = route.fetch()
        data = response.json()
        data["scratch"] = True
        route.fulfill(response=response, json=data)

    p = phone(LINK + "form", setup=lambda page: page.route("**/api/upgrade/me", scratch))
    settled(p, "all")
    assert not p.evaluate("window.stripped")
    assert p.locator(APPS + "[data-id=underdog]").evaluate("b=>b.style.order") == ""
    assert not p.writes


@pytest.mark.parametrize("query", [
    "sports=&apps=&focus=board",
    "sports=unknown&apps=nobook&focus=board",
    "sports=nba,nba&apps=underdog&focus=board",
    "sports=nba&apps=underdog&focus=form&focus=gaps",
    "sports=nba&apps=underdog&focus=board&sport=cs2",
    "sports=nba&apps=underdog&focus=%2F%2Fexample.org",
])
def test_unusable_input_stays_on_all(phone, query):
    p = phone("/#/board?welcome=1&" + query)
    settled(p, "all")
    check_clean(p)
    assert p.locator(APPS + "[data-id=underdog]").evaluate("b=>b.style.order") == ""


@pytest.mark.parametrize("ua,enabled", [(UA.removesuffix(" PropGraderApp/1.0"), True), (UA + "1", True), (UA, False)])
def test_web_and_rollback_keep_original_route(phone, ua, enabled):
    p = phone(LINK + "form", ua=ua, enabled=enabled)
    p.wait_for_selector(ACTIVE + "[data-id=all]")
    p.wait_for_function("!document.querySelector('#hub-sports [data-reserving]')")
    assert p.url.endswith(LINK + "form")
    assert not p.evaluate("window.stripped")
    assert not p.errors and "/api/upgrade/state" not in p.writes


def test_setup_handoff_does_not_open_another_automatic_tour(phone, monkeypatch):
    monkeypatch.setenv("SCOUT_TOUR", "1")
    p = phone(LINK + "board")
    settled(p, "nba")
    p.wait_for_function("window.scoutTour && typeof window.scoutTour.start==='function'")
    p.wait_for_timeout(1900)  # five tour ticks, past the automatic three quiet ticks
    assert not p.locator(".sc-tour__card").count()
    assert p.evaluate("localStorage.getItem(window.scoutTour.key)") is None
    check_clean(p)
    # It is still available from Help / Replay tour and the web keeps its first visit tour.
    p.evaluate("window.scoutTour.start()")
    p.wait_for_selector(".sc-tour__card")
    p.evaluate("window.scoutTour.close()")
    normal = phone("/#/board", ua="Mozilla/5.0 AppleWebKit/605.1 Safari/605.1")
    normal.wait_for_selector(".sc-tour__card")
    assert not normal.errors


@pytest.mark.parametrize("width", [320,390,430])
def test_signed_in_launch_tools(phone,width):
    p = phone(LINK + "board", width=width)
    settled(p,"nba")
    tools = p.locator(".pg-board-tools")
    assert tools.is_visible()
    assert tools.get_attribute("aria-expanded") == "false"
    assert p.locator("#hub-sort").is_hidden()
    tools.click()
    assert p.locator("#hub-sort").is_visible()
    assert p.locator("#sc-bd-legend").is_visible()
    tools.click()
    assert p.locator("#hub-sort").is_hidden()
    # Rows can be painted before the research bar is in: the tools still end up right after the bar, as on every later open.
    order = "()=>document.querySelector('.rx-bar').nextElementSibling===document.querySelector('.pg-board-tools')"
    assert p.evaluate(order)
    p.evaluate("()=>{document.querySelector('.rx-bar').before(document.querySelector('.pg-board-tools'));document.querySelector('#hub-sort').dispatchEvent(new Event('change',{bubbles:true}))}")
    p.wait_for_function(order)
    no_h_scroll(p)
    assert not p.errors


def test_count_updates_do_not_force_sport_layout(phone):
 p=phone(LINK+'board')
 p.wait_for_timeout(750)
 assert p.evaluate("""async()=>{
 let b=document.querySelector('#hub-sports'), count=0;
 let el=b.querySelector('button[aria-pressed="true"] span');
 let get=Object.getOwnPropertyDescriptor(Element.prototype,'clientWidth').get;
 Object.defineProperty(b,'clientWidth',{get(){count++;return get.call(this)},configurable:true});
 for(let i=0;i<30;i++){el.textContent=el.textContent;await Promise.resolve()}
 await new Promise(requestAnimationFrame);delete b.clientWidth;return count}""") <= 2
