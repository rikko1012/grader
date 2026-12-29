"""The exchange picker reads current player contracts on the ordinary member board only."""
from copy import deepcopy
import time

import pytest
import novig_quotes as nv
import supplemental_quotes as sq
from tests.test_workspace_newsports_1211 import ns  # noqa: F401
from tests.test_workspace_newsports_1211_browser import fixture_board
from tests.test_comparison_prices_1221 import quote as price_fixture
from datetime import datetime, timedelta, timezone

from tests.test_upgrade_browser import browser, env, no_h_scroll  # noqa: F401
from tests.test_iphone_welcome_member_browser import APPS, ROW, phone, settled, check_clean, shot  # noqa: F401
from tests.test_research_hub_browser import saved_state
from tests.workspace_other_fixture import iso, quote


def attach(env):
    nba = env.sports.boards["nba"][0]["markets"]
    nba[0]["q"].append(quote("polymarket", "pm1", 20.5, k=[.44, .53]))
    nba[1]["q"].append(quote("kalshi", "ka1", 24.5, k=[.39, None], over=0))
    nfl = env.sports.boards["nfl"][0]["markets"]
    nfl[0]["q"].append(quote("polymarket", "pm2", 264.5, k=[None, .38], under=0))


def choose(p, book):
    p.locator(".rx-book-list").click()
    p.locator(f'dialog[open] .rx-book-menu [data-rid="{book}"]').click()
    p.wait_for_selector(APPS + f'[data-id="{book}"][aria-pressed=true]', state="attached")


def test_one_phone_picker_for_apps_and_exchange_contracts(phone, env):
    attach(env)
    paths = []
    p = phone("/#/board?welcome=1&sports=nba,nfl&apps=polymarket,kalshi,unknown&focus=board",
              width=320, setup=lambda page: page.on("request", lambda req: paths.append(req.url)))
    settled(p, "nba")
    check_clean(p)
    assert p.locator(APPS + "[aria-pressed=true]").get_attribute("data-id") == "all"
    p.locator(".rx-book-list").click()
    menu = p.locator("dialog[open] .rx-book-menu [data-rx=book]")
    assert menu.evaluate_all("bs=>bs.map(b=>b.dataset.rid)")[:5] == [
        "all", "polymarket", "kalshi", "prizepicks", "underdog"]
    assert not p.locator(APPS + "[data-id=unknown]").count()
    menu.locator("strong", has_text="Polymarket").click()
    p.wait_for_selector(ROW + '[data-record^="nba|polymarket|"]')
    rows = p.locator(ROW)
    assert rows.count() == 1 and "Karl Anders" in rows.first.inner_text()
    assert "53¢" in rows.first.text_content() and "56¢" in rows.first.text_content()
    assert rows.locator(".h-add-info").get_attribute("title") == "View only"
    assert not rows.locator(".h-add:not(.h-add-info):not([disabled])").count()
    p.wait_for_selector(ROW + " .sc-seen-px:visible")
    assert "53¢" in rows.first.inner_text() and "56¢" in rows.first.inner_text()
    choose(p, "kalshi")
    assert rows.count() == 1 and "Jay Brown" in rows.first.inner_text()
    assert "61¢" in rows.first.text_content() and "39¢" not in rows.first.text_content()
    assert not any("/book-board?" in u or "/book-page?" in u for u in paths)
    assert not p.errors
    no_h_scroll(p)


def test_exchange_needs_a_current_offered_side_and_research_enabled(phone, env):
    now = datetime.now(timezone.utc)
    m = env.sports.boards["nba"][0]["markets"][0]
    m["q"].extend([
        quote("polymarket", "stale", 21.5, k=[.42, .54], t=iso(now - timedelta(minutes=16))),
        quote("polymarket", "future", 23.5, k=[.4, .55], t=iso(now + timedelta(minutes=2))),
        quote("kalshi", "noask", 22.5, k=[None, .4], over=0),
        quote("kalshi", "invalid", 20.5, k=[0, 1]),
    ])
    p = phone("/#/board?sport=nba")
    settled(p, "nba")
    for book in ("polymarket", "kalshi"):
        assert p.locator(APPS + f"[data-id={book}]").is_hidden()
    p.locator(".rx-book-list").click()
    assert not p.locator('.rx-book-menu :is([data-rid=polymarket],[data-rid=kalshi])').count()
    assert not p.errors
    p = phone("/#/board?sport=nba", enabled=False)
    assert not p.locator(APPS + ':is([data-id=polymarket],[data-id=kalshi])').count()
    assert not p.errors


def test_bad_identity_status_lock_and_expiry_cannot_join_a_contract(phone, env):
    attach(env)

    def edit(route):
        response = route.fetch()
        data = response.json()
        rows = data["records"]
        src = next(r for r in rows if r["offer"]["platform"] == "polymarket")
        past = iso(datetime.now(timezone.utc) - timedelta(minutes=1))
        for field, change in (
            ("market", {"period": "first_half"}), ("market", {"stat": "assists"}),
            ("player", {"id": "nba:player:espn:999"}), ("event", {"id": "nba:espn:2"}),
            ("event", {"lock_utc": past}), ("event", {"status": "live"}),
            ("state", {"kind": "halted"}), ("offer", {"status": "suspended"}),
            ("offer", {"line": 21.5}), ("offer", {"expires_at": past}),
            ("offer", {"revision": ""}), ("offer", {"platform": "novig"}),
        ):
            other = deepcopy(src)
            other["offer"]["offer_id"] = "other-" + str(len(rows))
            other[field].update(change)
            rows.append(other)
        src["offer"]["expires_at"] = iso(datetime.now(timezone.utc) + timedelta(seconds=6))
        route.fulfill(response=response, json=data)

    p = phone("/#/board?sport=nba", setup=lambda page: page.route("**/api/upgrade/board?sport=nba", edit))
    settled(p, "nba")
    assert p.locator(APPS + "[data-id=novig]").is_hidden()
    p.locator(".rx-book-list").click()
    assert p.locator('dialog[open] .rx-book-menu [data-rid="novig"]').count() == 0
    p.keyboard.press("Escape")
    choose(p, "polymarket")
    assert p.locator(ROW).count() == 1
    assert "other-" not in p.locator(ROW).get_attribute("data-record")
    # The compact phone toolbar is collapsed even while a book is active.
    # Wait for the source itself to expire, then check the actual picker.
    p.wait_for_selector(APPS + "[data-id=polymarket][hidden]", state="attached", timeout=10000)
    assert p.locator(APPS + "[aria-pressed=true]").get_attribute("data-id") == "all"
    p.locator(".rx-book-list").click()
    assert p.locator("dialog[open] .rx-book-menu [data-rid=kalshi]").is_visible()
    assert not p.locator("dialog[open] .rx-book-menu [data-rid=polymarket]").count()
    assert not p.errors


def test_exchange_saved_view_and_app_order_round_trip(phone, env):
    attach(env)
    p = phone("/#/board?sport=nba", width=1280)
    settled(p, "nba")
    choose(p, "kalshi")
    p.locator("#hub-views-toggle").click()
    p.locator("[data-hub=save-view]").click()
    p.locator("#hub-save-name").fill("Under contracts")
    p.locator("#hub-save-confirm").click()
    saved_state(p, lambda d: (d.get("prefs") or {}).get("researchHub", {}).get("views", []))
    p.locator(".rx-book-list").click()
    p.locator("dialog[open] [data-rx=manage]").click()
    p.locator('dialog[open] input[name=app][value=polymarket]').uncheck()
    p.locator('dialog[open] [aria-label="Move Kalshi up"]').click()
    p.locator('dialog[open] [aria-label="Move Kalshi up"]').click()
    p.locator("dialog[open] [data-rx=apply]").click()
    state = saved_state(p, lambda d: "polymarket" in (d.get("prefs") or {}).get("researchHub", {}).get("apps", {}).get("hide", []))
    hub = state["prefs"]["researchHub"]
    assert hub["views"][0]["filters"]["book"] == "kalshi"
    assert hub["apps"]["order"][0] == "kalshi"
    assert p.evaluate("""Object.keys(sessionStorage).some(k=>k.startsWith('scout-board-state:')&&
                          JSON.parse(sessionStorage.getItem(k)).book==='kalshi')""")
    # Delay the optional module until the hub's first render, as can happen on a cold phone.
    p.add_init_script("""let views, ready=false;
      const dispatch=window.dispatchEvent.bind(window);
      window.dispatchEvent=e=>e.type==='scout:research-ready'&&!ready?true:dispatch(e);
      Object.defineProperty(window,'ScoutResearch',{
        configurable:true,get(){return ready?views:undefined;},set(v){views=v;}
      });
      window.finishViews=()=>{ready=true;window.dispatchEvent(new Event('scout:research-ready'));};
    """)
    p.reload()
    p.wait_for_selector(ROW)
    p.evaluate("window.finishViews()")
    settled(p, "nba")
    assert p.locator(APPS + "[aria-pressed=true]").get_attribute("data-id") == "kalshi"
    p.locator(".rx-book-list").click()
    menu = p.locator("dialog[open] .rx-book-menu [data-rx=book]")
    assert menu.evaluate_all("bs=>bs.map(b=>b.dataset.rid)")[:2] == ["all", "kalshi"]
    assert not p.locator('.rx-book-menu [data-rid="polymarket"]').count()
    p.locator('.rx-book-menu [data-rid="all"]').click()
    p.locator("#hub-views-toggle").click()
    p.locator("#hub-views").select_option("0")
    p.wait_for_selector(ROW + '[data-record^="nba|kalshi|"]')
    assert p.locator(ROW).count() == 1
    assert not p.errors


def test_exchange_opt_out_server_and_picker(phone, env, monkeypatch):
    import workspace_api

    attach(env)
    monkeypatch.setenv("SCOUT_MARKET_COLUMN", "0")
    p = phone("/#/board?welcome=1&sports=nba&apps=polymarket,kalshi&focus=board")
    settled(p, "nba")

    def features():
        response = p.request.get(env.url + "/api/upgrade/me")
        assert response.ok
        return response.json()["features"]

    assert "exchange_filters" not in features()
    assert not p.locator(APPS + ':is([data-id=polymarket],[data-id=kalshi])').count()
    # Mobile uses the same app picker whether exchange contracts are on or off.
    assert not p.locator(ROW + " .pc-list [data-book=kalshi]").count()
    p.locator(".rx-book-list").click()
    picker = p.locator("dialog[open] .rx-book-menu")
    assert picker.locator("[data-rid=prizepicks]").is_visible()
    assert not picker.locator(":is([data-rid=polymarket],[data-rid=kalshi])").count()
    p.locator("dialog[open] [data-rx=close]").last.click()
    monkeypatch.setenv("SCOUT_MARKET_COLUMN", "1")
    doc = features()
    assert doc.get("exchange_filters") is True
    assert not any(x["id"] in ("polymarket", "kalshi") for x in doc.get("extra_books", []))
    for flag in ("SCOUT_UI_V3", "SCOUT_RESEARCH_1220"):
        monkeypatch.setenv(flag, "0")
        assert "exchange_filters" not in features()
        monkeypatch.setenv(flag, "1")
    for sport in ("nhl", "soccer", "cs2", "cbb", "tennis", "mlb", "cfb", "wnba", "valorant", "cod", "lol", "dota"):
        monkeypatch.setattr(workspace_api, "access", lambda *a: {sport: True})
        assert features().get("exchange_filters") is True
    monkeypatch.setattr(workspace_api, "access", lambda *a: {"cs2": False})
    assert "exchange_filters" not in features()
    assert not p.errors


def test_one_sided_contracts_filter_alongside_sportsbooks(phone, env, monkeypatch):
    attach(env)
    monkeypatch.setenv("SCOUT_BOOK_FANDUEL", "1")

    def setup(p):
        p.route("**/api/upgrade/book-lines*", lambda route: route.fulfill(json={
            "books": {"fanduel": {"nba": 1, "nfl": 2}}}))

    p = phone("/#/board", setup=setup, width=1280)
    settled(p, "all")
    p.wait_for_selector(APPS + "[data-id=fanduel]")
    p.locator(".rx-book-list").click()
    menu = p.locator("dialog[open] .rx-book-menu [data-rx=book]")
    assert {"fanduel", "polymarket", "kalshi", "prizepicks", "underdog"} <= set(
        menu.evaluate_all("bs=>bs.map(b=>b.dataset.rid)"))
    p.locator('.rx-book-menu [data-rid="polymarket"]').click()
    assert p.locator(ROW).count() == 2
    assert "38¢" in p.locator(ROW + '[data-record^="nfl|polymarket|"]').inner_text()
    p.locator("#hub-filters-toggle").click()
    p.locator("#hub-side").select_option("under")
    assert p.locator(ROW).count() == 1
    assert p.locator(ROW).get_attribute("data-record").startswith("nba|polymarket|")
    assert not p.errors


@pytest.mark.parametrize("props,shown,spare", [(9, "kalshi_props", "kalshi"), (0, "kalshi", "kalshi_props")])
def test_two_kalshi_feeds_are_one_button_and_one_row(phone, env, monkeypatch, props, shown, spare):
    """Its exchange asks and its props feed are both called Kalshi: a member sees the fuller one, once."""
    attach(env)
    monkeypatch.setenv("SCOUT_BOOK_KALSHI_PROPS", "1")
    monkeypatch.setenv("SCOUT_DFS_KALSHI_PROPS", "1")

    def setup(p):
        p.route("**/api/upgrade/book-lines*", lambda route: route.fulfill(json={
            "books": {"kalshi_props": {"nba": props, "nfl": 0}}}))

    p = phone("/#/board", setup=setup, width=1280)
    settled(p, "all")
    p.wait_for_selector(APPS + f"[data-id={shown}]:not([hidden])", state="attached")
    assert p.locator(APPS + f"[data-id={spare}]").get_attribute("hidden") is not None
    p.locator(".rx-book-list").click()
    names = p.locator("dialog[open] .rx-book-menu [data-rx=book] strong").all_inner_texts()
    assert [n.strip() for n in names].count("Kalshi") == 1
    assert not p.errors


def supplemental(env):
    m = env.sports.boards["nba"][0]["markets"][1]
    m.update(kn=[quote("kalshi", "kalshi:KXNBAPTS-26DEC21NYKBOS-BOSJBROWN7-25",
                       24.5, v="ladder_rung", k=[.39, None], over=0)], kr=1)


def test_ladder_quote_only_appears_after_explicit_selection(phone, env):
    supplemental(env)
    calls, accepted = [], []

    def board(route):
        response = route.fetch()
        data = response.json()
        accepted.extend(data.get("exchange_rows", []))
        route.fulfill(response=response, json=data)

    def setup(p):
        p.route("**/api/upgrade/board?sport=nba*", board)
        p.on("request", lambda req: calls.append(req.url.split("/api/upgrade/")[-1]))
        p.add_init_script("""window.leaks=[];
          document.addEventListener('scout-board-committed',e=>{
            for(const r of e.detail.records?.values()||[])if(r.exchange_only)window.leaks.push(r.key);
          });""")

    p = phone("/#/board?sport=nba", width=320, setup=setup)
    settled(p, "nba")
    assert accepted and accepted[0]["exchange_only"] is True
    k = "nba|kalshi|" + accepted[0]["offer"]["offer_id"]
    assert not p.locator(f'[data-id="{k}"]').count()
    before = p.locator(ROW).all_text_contents()
    choose(p, "kalshi")
    row = p.locator(ROW + f'[data-record="{k}"]')
    row.wait_for()
    assert all(v in row.inner_text() for v in ("Jay Brown", "Kalshi", "24.5", "61¢", "View only"))
    assert "39¢" not in row.inner_text()
    assert not p.locator(".rx-actions [data-rx=use-view]").count()
    assert not p.locator(ROW + " .h-add:not(.h-add-info)").count()
    assert p.locator(ROW).count() == 1
    for sel in (".h-player", ".h-add-info"):
        row.locator(sel).click()
        sheet = p.locator('dialog[open][data-kind=contract]')
        sheet.wait_for()
        assert "Jay Brown" in sheet.inner_text()
        assert sheet.locator(".rx-exchange>div").count() == 1
        assert sheet.locator(".rx-exchange strong").inner_text() == "61¢"
        assert "Under 24.5" in sheet.inner_text() and "Over 24.5" not in sheet.inner_text()
        assert sheet.locator(".pg-book-logo").get_attribute("data-book") == "kalshi"
        assert not sheet.locator("[data-hub]").count()
        assert not p.locator("#hub-detail").is_visible()
        assert sheet.evaluate("e=>e.scrollWidth<=e.clientWidth+1")
        sheet.locator("[data-rx=close]", has_text="Done").click()
    choose(p, "all")
    assert not p.locator(f'[data-id="{k}"]').count()
    assert p.locator(ROW).all_text_contents() == before
    assert not any(url.startswith(("line?", "player-research?", "book-board?", "book-page?")) for url in calls)
    assert not p.evaluate("window.leaks") and not p.errors and not p.writes
    no_h_scroll(p)


def test_open_ladder_quote_disappears_when_its_ask_expires(phone, env):
    supplemental(env)

    def expire(route):
        response = route.fetch()
        data = response.json()
        original = data["exchange_rows"][0]
        original["offer"]["expires_at"] = iso(datetime.now(timezone.utc) + timedelta(seconds=6))
        for field, changed in (("scout", {"side": "over", "units": 2}),
                               ("offer", {"expires_at": None}), ("market", {"period": "first_half"}),
                               ("offer", {"status": "halted"}), ("offer", {"platform": "polymarket"})):
            other = deepcopy(original)
            other["offer"]["offer_id"] = "s-" + str(len(data["exchange_rows"])).zfill(24)
            other["offer"]["line"] += len(data["exchange_rows"])
            other["key"] = original["key"].removesuffix("24.5") + str(other["offer"]["line"])
            other[field].update(changed)
            data["exchange_rows"].append(other)
        route.fulfill(response=response, json=data)

    p = phone("/#/board?sport=nba", width=1280, setup=lambda page: page.route("**/api/upgrade/board?sport=nba*", expire))
    settled(p, "nba")
    choose(p, "kalshi")
    assert p.locator(ROW).count() == 1
    p.locator(ROW + " .h-player").click()
    sheet = p.locator('dialog[open][data-kind=contract]')
    assert "61¢" in sheet.inner_text()
    sheet.locator("[role=status]").wait_for(timeout=10500)
    assert "61¢" not in sheet.inner_text()
    assert p.locator(APPS + "[data-id=kalshi]").is_hidden()
    assert not p.errors and not p.writes


# Supplemental lines use the same comparison picker and expire independently.
@pytest.fixture
def isolate_prices(monkeypatch):
    monkeypatch.setenv("SCOUT_MARKET_COLUMN", "1")
    monkeypatch.setenv("SCOUT_BOOK_NOVIG", "1")
    monkeypatch.setattr(sq, "CACHE", {})
    monkeypatch.setattr(nv, "SLOTS", {s: {} for s in nv.LEAGUES})


def price(sport, name, teams, start, seen, *, life=165, line=19.5, **kw):
    defaults = dict(sport=sport, player=name, teams=teams, start=start, seen=seen, expires=seen+life,
                    kind="ask", line=line, book="novig", over=.515, under=.505)
    return price_fixture(**dict(defaults, **kw))


def supply(monkeypatch, rows):
    monkeypatch.setattr(sq, "_other", lambda s, t:[x for x in rows if x["sport"] == s])


def nba(env, monkeypatch, life=165):
    stamp = env.sports.boards["nba"][0]["events"]["nba:espn:1"]["start_utc"]
    start = datetime.fromisoformat(stamp.replace("Z","+00:00")).timestamp()
    supply(monkeypatch, [price("nba", "Karl Anders", ["NYK", "BOS"], start, time.time()-1, life=life)])


@pytest.mark.parametrize("width", [320, 390, 1280])
@pytest.mark.usefixtures("isolate_prices")
def test_novig_click_price_sheet_and_no_slip(phone, env, monkeypatch, width):
    nba(env, monkeypatch)
    p = phone("/#/board?sport=nba", width=width)
    settled(p, "nba")
    d = p.request.get(env.url+"/api/upgrade/board?sport=nba", headers={"User-Agent":p.evaluate("navigator.userAgent")}).json()
    assert len(d.get("novig_rows", [])) == 1
    assert all(r["offer"]["platform"] != "novig" for r in d["records"])
    choose(p, "novig")
    rows = p.locator(ROW)
    assert rows.count() == 1 and "Karl Anders" in rows.first.inner_text()
    assert "51.5¢" in rows.first.inner_text() and "50.5¢" in rows.first.inner_text()
    assert not rows.locator(".h-add:not(.h-add-info):not([disabled])").count()
    no_h_scroll(p)
    shot(p,"nv-"+str(width))
    rows.locator(".h-player").first.click()
    dlg = p.locator("dialog[open][data-kind=contract]")
    dlg.wait_for()
    assert "before fees" in dlg.inner_text() and "51.5¢" in dlg.inner_text()
    assert dlg.locator('.pg-book-logo[data-book="novig"]').count()
    assert not dlg.locator("[data-hub=add]").count()
    assert dlg.locator(".rx-exchange").evaluate("""e=>[e.querySelector('h3'),e.querySelector('div span')].every(
          x=>getComputedStyle(x).color===getComputedStyle(e.querySelector('div strong')).color)""")
    shot(p,"quote-"+str(width))
    p.keyboard.press("Escape")
    assert not p.errors


@pytest.mark.usefixtures("isolate_prices")
def test_price_lifetime_expires_while_viewing_sheet(phone, env, monkeypatch):
    nba(env, monkeypatch)

    def expiring(route):
        # The server omits sources with less than MARGIN_S left at build time.
        # Simulate a response that reaches the member close to its deadline.
        res = route.fetch()
        data = res.json()
        data["novig_rows"][0]["offer"]["expires_at"] = iso(datetime.now(timezone.utc) + timedelta(seconds=6))
        route.fulfill(response=res, json=data)

    p = phone("/#/board?sport=nba", setup=lambda page: page.route("**/api/upgrade/board?sport=nba*", expiring))
    settled(p, "nba")
    choose(p, "novig")
    p.locator(ROW+" .h-player").first.click()
    p.locator("dialog[open] .rx-exchange").wait_for()
    assert "51.5¢" in p.locator("dialog[open]").inner_text()
    p.wait_for_selector(APPS+"[data-id=novig][hidden]", state="attached", timeout=13000)
    p.locator("dialog[open] [role=status]").wait_for()
    assert "51.5¢" not in p.locator("dialog[open]").inner_text()
    assert not p.errors


@pytest.mark.parametrize("width", [320, 390, 1280])
@pytest.mark.usefixtures("isolate_prices")
def test_other_league_book_and_player_card_quotes(phone, ns, monkeypatch, tmp_path, width):
    fixture_board(ns, monkeypatch, tmp_path)
    monkeypatch.setenv("SCOUT_BOOK_DABBLE", "1")
    now = time.time()
    args = ("wnba", "Jordan Avery-Holloway", ["AAA", "BBB"], now+21600, now-2)
    supply(monkeypatch, [price(*args, line=15.5), price(*args, line=14.5, kind="raw", book="dabble",
                                                      source_id="two", over=1.71, under=None)])
    p = phone("/#/board?sport=wnba", width=width)
    settled(p, "wnba")
    p.locator(ROW).filter(has_text="Jordan Avery-Holloway").locator(".h-player").first.click()
    p.locator("#hub-tab-lines").click()
    details = p.locator("#hub-card .h-compare-sources")
    details.wait_for()
    body = details.inner_text()
    assert "Novig" in body and "Dabble" in body and "1.71" in body and "51.5¢" in body
    assert details.locator(".h-comparison-row").count()==2
    assert details.locator(".h-side-price").count()==3
    assert details.evaluate("e=>e.scrollWidth<=e.clientWidth+2")
    details.scroll_into_view_if_needed()
    shot(p, "wnba-lines-"+str(width))
    p.locator("#hub-detail [data-hub=card-close]").first.click()
    choose(p,"dabble")
    assert p.locator(ROW).count() == 1 and "1.71" in p.locator(ROW).first.inner_text()
    assert "1.71x" not in p.locator(ROW).first.inner_text()
    choose(p,"novig")
    assert p.locator(ROW).count() == 1 and "51.5¢" in p.locator(ROW).first.inner_text()
    no_h_scroll(p)
    assert not p.errors

@pytest.mark.usefixtures("isolate_prices")
def test_research_only_sport_does_not_get_graded_or_ev_labels_in_coverage(phone, ns, monkeypatch, tmp_path):
    fixture_board(ns, monkeypatch, tmp_path)
    for key in ("SCOUT_BOOK_DABBLE", "SCOUT_BOOK_FANDUEL", "SCOUT_BOOK_LINES", "SCOUT_MARKET_TOOLS"):
        monkeypatch.setenv(key, "1")
    now = time.time()
    args = ("wnba", "Jordan Avery-Holloway", ["AAA", "BBB"], now+21600, now-2)
    supply(monkeypatch, [price(*args, line=15.5), price(*args, line=14.5, kind="raw", book="dabble",
                     source_id="one", over=1.71, under=None),
                     price(*args, line=14.5, kind="decimal", book="fanduel", source_id="two", over=1.8, under=2.1)])
    def setup(p):
        p.emulate_media(color_scheme="dark")
        p.route("**/api/upgrade/book-lines*", lambda x: x.fulfill(json={
            "books": {"dabble":{"nba":0}, "fanduel":{"nba":0, "wnba":1}},
            "about":{"fanduel":{"group":"sportsbook","priced":["nba","nfl"]}}}))
    p = phone("/#/board?sport=wnba", setup=setup)
    settled(p,"wnba")
    # bl-1222: a sportsbook's lines in this league are its own tab, counted by the server for every league it lists
    counts = p.request.get(ns.url+"/api/upgrade/book-lines", headers={"User-Agent":p.evaluate("navigator.userAgent")}).json()["books"]
    assert counts["fanduel"]["wnba"] == 1
    p.evaluate("location.hash='#/books'")
    for book in ("fanduel","dabble","novig"):
        row = p.locator('[data-cov-id="'+book+'"]')
        row.wait_for(timeout=8000)
        label = row.inner_text()
        assert "WNBA" in label and "Research only" in label and "Graded" not in label
        assert "Arbitrage" not in label and "EV" not in label
    shot(p,"comparison-coverage")
    p.locator('[data-cov-id=fanduel] .h-cov-open').click()
    p.wait_for_selector(ROW+'[data-record^="wnba|fanduel|"]',timeout=5000)
    row = p.locator(ROW).first.inner_text()
    assert p.locator(ROW).count() == 1 and "-125" in row and "+110" in row
    assert not p.locator(ROW+" .h-add:not(.h-add-info):not([disabled])").count()        # to read, never a slip leg
    shot(p,"fd-390")
    opened = []
    p.on("response", lambda x: opened.append(x.status) if "/api/upgrade/line?" in x.url else None)
    p.locator(ROW+" .h-player").first.click()
    card = p.locator("#hub-detail")
    card.locator("text=14.5").first.wait_for(timeout=5000)
    p.wait_for_function("()=>!/Research unavailable|Loading/.test(document.getElementById('hub-detail').innerText)", timeout=8000)
    assert opened and set(opened) == {200}
    assert "Jordan Avery-Holloway" in card.inner_text() and "FanDuel" in card.inner_text()
    no_h_scroll(p)
    shot(p,"fd-quote-390")
    assert not p.errors


@pytest.mark.parametrize("width,player,book,expected", [
    (320, "Karl Anders", "polymarket", ["53¢", "56¢"]),
    (1280, "Karl Anders", "polymarket", ["53¢", "56¢"]),
    (320, "Jay Brown", "kalshi", ["Not offered", "61¢"]),
])
def test_lines_table_shows_primary_exchange_contract_asks(phone, env, width, player, book, expected):
    attach(env)
    p = phone("/#/board?sport=nba", width=width)
    settled(p, "nba")
    p.locator(ROW).filter(has_text=player).locator(".h-player").first.click()
    p.locator("#hub-tab-lines").click()
    row = p.locator(f'#hub-card .h-line-shop tbody tr:has([data-id^="nba|{book}|"])')
    row.wait_for()
    assert row.locator("td").all_inner_texts()[1:3] == expected
    no_h_scroll(p)
    assert not p.errors


def test_primary_exchange_asks_expire_on_open_lines_tab(phone, env):
    attach(env)

    def age(route):
        response = route.fetch()
        data = response.json()
        offer = next(r["offer"] for r in data["records"] if r["offer"]["platform"] == "polymarket")
        offer["seen_at"] = iso(datetime.now(timezone.utc) - timedelta(minutes=14, seconds=52))
        route.fulfill(response=response, json=data)

    p = phone("/#/board?sport=nba", setup=lambda page: page.route("**/api/upgrade/board?sport=nba*", age))
    settled(p, "nba")
    p.locator(ROW).filter(has_text="Karl Anders").locator(".h-player").first.click()
    p.locator("#hub-tab-lines").click()
    row = p.locator('#hub-card .h-line-shop tbody tr:has([data-id^="nba|polymarket|"])')
    row.wait_for()
    assert row.locator("td").all_inner_texts()[1:3] == ["53¢", "56¢"]
    # Once the contract expires, even its selector must disappear. Keep the
    # other quotes and the current player's Lines tab in place.
    choices = p.locator('#hub-card .h-line-shop tbody tr [data-hub="detail-line"]')
    ids = lambda: choices.evaluate_all("bs => bs.map(b => b.dataset.id)")
    other = [i for i in ids() if not i.startswith("nba|polymarket|")]
    assert other
    row.wait_for(state="detached", timeout=12000)
    assert ids() == other
    assert choices.first.is_visible()
    assert not p.locator('#hub-card-line option[value*="polymarket"]').count()
    assert not p.errors
