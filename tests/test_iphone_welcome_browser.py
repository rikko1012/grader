"""Public iPhone tour, served by the real Handler. No cookies, member pages or remote requests."""
import json
from urllib.parse import parse_qs, urlsplit

import pytest

import iphone_welcome
import reviews
import server
from tests.test_iphone_welcome_server import ALL, APP, NEW, RETURN
from tests.test_landing_multi import _flags
from tests.test_upgrade_browser import browser  # noqa: F401
from tests.test_upgrade_gate import env  # noqa: F401

# Usable portrait viewport inside the app, after reserving the top and bottom insets.
HEIGHT = {320: 568, 390: 844 - 47 - 34, 430: 932 - 59 - 34}
DEFAULT = "/#/board?welcome=1&sports=&apps=&focus=board"
CARDS = json.loads((server.WEB / "v3" / "landing-multi3.json").read_text(encoding="utf-8"))["cards"]


@pytest.fixture
def phone(browser, env, monkeypatch):
    _flags(monkeypatch, SCOUT_LANDING_MULTI2="1", SCOUT_LANDING_MULTI3="1", SCOUT_BOOK_HARDROCK="1", SCOUT_MARKET_COLUMN="1")
    for flag in ("SCOUT_UI_V3", "SCOUT_IPHONE_WELCOME", "SCOUT_RESEARCH_1220", "SCOUT_UPGRADE",
                 "SCOUT_SOCCER_ENABLED", "SCOUT_TENNIS_ENABLED", "SCOUT_DOTA_ENABLED"):
        monkeypatch.setenv(flag, "1")
    monkeypatch.setenv("SCOUT_APP_TOUR", "0")              # this page is what the app opens with when the tour is switched off
    for sport in NEW:
        monkeypatch.setenv("SCOUT_NEWSPORT_MEMBER_" + sport.upper(), "1")
    # An accidental fallback should fail locally, without starting the ordinary landing builder.
    monkeypatch.setattr(server, "landing_v3_page", lambda: b"ordinary landing")
    contexts, errors = [], []

    def local(route):
        req = route.request
        path = urlsplit(req.url).path
        if (req.url.startswith(env.base + "/") and req.method == "GET"
                and (path in ("/", "/favicon-96.png", "/favicon.ico", "/icon-192.png")
                     or path in server.BOOK_LOGOS or path.startswith(("/iphone/", "/landing/", "/v3/font/")))):
            return route.continue_()
        errors.append((req.method, path))
        route.abort()

    def open_phone(width=390, path="/"):
        ctx = browser.new_context(user_agent=APP, viewport={"width": width, "height": HEIGHT[width]},
                                  is_mobile=True, has_touch=True, reduced_motion="reduce", service_workers="block")
        contexts.append(ctx)
        ctx.route("**/*", local)
        p = ctx.new_page()
        p.set_default_timeout(5000)
        p.on("pageerror", lambda exc: errors.append(str(exc)))
        p.on("response", lambda r: errors.append((r.status, urlsplit(r.url).path)) if r.status >= 400 else None)
        assert p.goto(env.base + path).status == 200
        p.wait_for_selector("#welcome h1[tabindex]")
        p.evaluate("document.fonts.ready")
        assert not ctx.cookies()
        return p

    yield open_phone
    for ctx in contexts:
        ctx.close()
    assert not errors


def control(p, action, key=None):
    return p.locator(f'[data-do="{action}"]' + (f'[data-id="{key}"]' if key is not None else ""))


def tap(p, action, key=None):
    control(p, action, key).first.tap()


def destination(p, selector="#top .login"):
    parsed = urlsplit(p.locator(selector).get_attribute("href"))
    assert not parsed.scheme and not parsed.netloc and parsed.path == "/auth/login" and not parsed.fragment
    query = parse_qs(parsed.query, strict_parsing=True)
    assert list(query) == ["next"] and len(query["next"]) == 1
    return query["next"][0]


def layout(p, page):
    assert p.locator("#welcome").get_attribute("data-page") == page
    # The stage may scroll vertically. The fixed actions must never cover its content.
    # Dense chart bars have a separate 44px previous/next control on the detail view.
    assert p.evaluate("""() => {
      const rect = el => el.getBoundingClientRect();
      const stage = document.getElementById('stage'), footer = document.getElementById('actions');
      const top = document.getElementById('top'), bad = [];
      if (document.documentElement.scrollWidth > innerWidth+1 || stage.scrollWidth > stage.clientWidth+1)
        bad.push('horizontal scroll');
      if (rect(top).bottom > rect(stage).top+1 || rect(stage).bottom > rect(footer).top+1 ||
          rect(footer).bottom > innerHeight+1 || rect(stage).height < 100) bad.push('covered content');
      for (const el of document.querySelectorAll('button:not(.bucket),a')) {
        if (!el.getClientRects().length) continue;
        const b = rect(el), x = Math.round(b.left+b.width/2), y = Math.round(b.top+b.height/2);
        if (b.width < 43.5 || b.height < 43.5 || b.left < -1 || b.right > innerWidth+1 ||
            el.scrollWidth > el.clientWidth+1) bad.push([el.dataset.do || el.innerText,b.width,b.height]);
        // WebKit rounds hit-test coordinates. A partly scrolled row can have
        // its center on the first footer pixel. Check it again after scrolling.
        const hit = document.elementFromPoint(x,y);
        if ((!stage.contains(el) || (y >= Math.ceil(rect(stage).top) && y < Math.floor(rect(stage).bottom))) &&
            !el.contains(hit)) bad.push(['obscured',el.dataset.do,el.dataset.id,hit?.id,hit?.className]);
      }
      return bad;
    }""") == []


def chart(p, sport, n, line):
    games = CARDS[sport]["games"][-n:]
    bars = control(p, "bar")
    assert [int(x) for x in bars.all_text_contents()] == [v for _, v in games]
    for i, (date, value) in enumerate(games):
        where = "on the line" if value == line else "above the line" if value > line else "below the line"
        assert bars.nth(i).get_attribute("aria-label") == f"{date}, {value:g} {CARDS[sport]['stat'].lower()}, {where}"
    assert p.locator(".axis span").inner_text() == f"{line:.1f}"
    # A compact phone once drew the dashed line through both 4s on the NFL chart.
    assert p.evaluate("""() => {
      const line = document.querySelector('.axis').getBoundingClientRect().top;
      return [...document.querySelectorAll('.bucket .bar b')].filter(el=>{
        const b=el.getBoundingClientRect(); return b.top < line && b.bottom > line;
      }).map(el=>el.textContent);
    }""") == []


@pytest.mark.parametrize("width", HEIGHT)
def test_first_screen_and_two_reception_lines(phone, width):
    p = phone(width)
    layout(p, "home")
    assert destination(p) == "/#/board"
    assert "saved example" not in p.locator("body").inner_text().lower()
    assert p.locator(".hero p").is_visible() and p.locator(".eyeline").is_visible()
    assert p.locator("#lead").evaluate("el=>el.getBoundingClientRect().bottom<=document.getElementById('stage').getBoundingClientRect().bottom+1")
    assert CARDS["nfl"]["name"] in p.locator(".featured").inner_text()
    assert p.locator(".compare-grade").count() == 2
    assert "9.5" in p.locator(".hero p").text_content()
    assert p.locator(".pivot").count() == 2
    for key, app, line, hits, ties, grade, chance in (
        ("underdog", "Underdog", 5.5, 8, 0, "A", "60.4%"),
        ("prizepicks", "PrizePicks", 5.0, 6, 2, "Lean", "50.9%"),
    ):
        button = p.get_by_role("button", name=f"{app} Under {line:.1f}", exact=True)
        if key == "prizepicks":
            button.tap()
            assert button.evaluate("el=>el===document.activeElement")
            assert "2 on the line" in p.locator("#point-note").inner_text()
        assert button.get_attribute("aria-pressed") == "true"
        assert ("right on this line" if ties else "below this line") in p.locator(".insight").inner_text()
        assert grade in button.inner_text() and chance in button.inner_text()
        chart(p, "nfl", 10, line)
        assert p.locator(".bucket.hit").count() == hits and p.locator(".bucket.tie").count() == ties
        assert p.locator(".rating b").inner_text() == grade and p.locator(".readout b").inner_text() == chance
    tap(p, "bar", 3)
    assert "Oct 4" in p.locator("#point-note").inner_text() and "0 receptions" in p.locator("#point-note").inner_text()
    tap(p, "detail", "nfl")
    layout(p, "detail")
    assert "DEC 17, 2026" in p.locator(".kicker").inner_text().upper()
    assert "2 tied" in p.locator(".key").inner_text()
    assert p.locator(".numbers b").all_text_contents() == ["Under 5.0", "3.6", "50.9%"]
    assert p.locator("tr.chosen td").all_text_contents() == ["5.0", "6/10", "2"]
    tap(p, "line", "underdog")
    assert p.locator(".numbers b").all_text_contents() == ["Under 5.5", "4.7", "60.4%"]
    assert p.locator("tr.chosen td").all_text_contents() == ["4.5 → 5.5", "8/10", "0"]
    tap(p, "back")
    assert control(p, "line", "underdog").get_attribute("aria-pressed") == "true"


@pytest.mark.parametrize("width", HEIGHT)
def test_nba_windows_point_selection_and_large_tap_alternative(phone, width):
    p = phone(width)
    tap(p, "library")
    layout(p, "library")
    assert p.locator(".catalog-sport").count() == len(ALL) == 14
    assert control(p, "detail").count() == 3
    tap(p, "detail", "nba")
    assert p.locator(".numbers b").all_text_contents() == ["Over 5.5", "5.8", "56.8%"]
    assert CARDS["nba"]["name"] in p.locator(".who").inner_text()
    assert p.locator("#point-note").get_attribute("aria-live") == "polite"
    for n, hits in ((5, 2), (10, 6), (20, 11)):
        tab = p.get_by_role("button", name=f"Last {n} games", exact=True)
        tab.tap()
        assert tab.get_attribute("aria-pressed") == "true"
        layout(p, "detail")
        chart(p, "nba", n, 5.5)
        assert p.locator(".bucket.hit").count() == hits
        assert p.locator(".bucket[aria-pressed=true]").count() == 0
        bars = control(p, "bar")
        games = CARDS["nba"]["games"][-n:]
        for label, idx in (("Previous game", n - 1), ("Next game", 0), ("Next game", 1)):
            p.get_by_role("button", name=label, exact=True).tap()
            assert bars.nth(idx).get_attribute("aria-pressed") == "true"
            date, value = games[idx]
            assert p.locator("#point-note").inner_text() == f"{date} · {value:g} assists"
        bars.nth(2).tap()
        assert bars.nth(2).get_attribute("aria-pressed") == "true"
        bars.nth(2).press("ArrowRight")
        assert bars.nth(3).get_attribute("aria-pressed") == "true"
        assert bars.nth(3).evaluate("el=>document.activeElement===el")
        bars.nth(3).press("ArrowLeft")
        assert bars.nth(2).get_attribute("aria-pressed") == "true"
    p.keyboard.press("Escape")
    layout(p, "library")


@pytest.mark.parametrize("width", [320, 390])
def test_all_five_cs2_comparisons_keep_teams_windows_and_scores_separate(phone, width):
    p = phone(width)
    tap(p, "library")
    tap(p, "detail", "cs2")
    card = CARDS["cs2"]
    assert control(p, "rival").count() == len(card["duo"]["rivals"]) == 5
    portraits = p.locator(".rivals .avatar img")
    assert portraits.count() == 5
    assert portraits.evaluate_all("""async imgs => {
        await Promise.all(imgs.map(img=>img.decode()));
        return new Set(imgs.map(img=>img.getAttribute('src'))).size===5 &&
          imgs.every(img=>img.getAttribute('src').startsWith('/iphone/sample-cs2-') &&
              img.naturalWidth===160 && img.clientWidth*2<=img.naturalWidth);
    }""")
    for i in (1, 2, 3, 4, 0):
        other = card["duo"]["rivals"][i]
        tap(p, "rival", i)
        layout(p, "detail")
        assert control(p, "rival", i).get_attribute("aria-pressed") == "true"
        assert p.locator(".rivals [aria-pressed=true]").count() == 1
        assert p.locator(".versus b").all_text_contents() == [card["name"], other["name"]]
        assert p.locator(".versus .avatar img").count() == 2
        hero = p.locator(".versus:last-child img")
        assert hero.get_attribute("src") == portraits.nth(i).get_attribute("src")
        assert hero.get_attribute("src").startswith("/iphone/sample-cs2-" + other["name"].lower() + "-")
        assert hero.evaluate("async img=>{await img.decode();return img.naturalWidth >= img.clientWidth*2}")
        assert p.locator(".versus small").all_text_contents() == [card["team"], other["team"]]
        assert p.locator(".duel-body h2 small").inner_text() == card["opp"] == "HEROIC"
        assert "365 days" in p.locator(".duo").inner_text()
        assert p.locator(".duo strong").inner_text() == f"{other['won']} : {other['met']-other['won']}"
        assert "90 days" in p.locator(".form-title").inner_text()
        assert p.locator(".map-sample span").inner_text() == f"{other['maps']} maps"
        for j, (label, left, right) in enumerate(other["stats"]):
            metric = p.locator(".metric").nth(j)
            assert metric.locator("span").inner_text() == label
            assert [float(s.rstrip("%")) for s in metric.locator("b").all_text_contents()] == [left, right]
        assert other["name"] in p.locator("#announce").text_content()
    tap(p, "back")
    tap(p, "back")
    layout(p, "home")


@pytest.mark.parametrize("width", [320, 390, 430])
def test_choose_edit_cancel_preview_and_reset(phone, width):
    p = phone(width)
    tap(p, "start")
    layout(p, "goals")
    assert control(p, "focus", "board").get_attribute("aria-pressed") == "true"
    tap(p, "focus", "form")
    assert destination(p).endswith("&focus=form")
    tap(p, "continue")
    layout(p, "sports")
    assert sorted(control(p, "sport").evaluate_all("all=>all.map(el=>el.dataset.id)")) == sorted(ALL)
    assert "CS2" in control(p, "sport", "cs2").get_attribute("aria-label")
    tap(p, "sport", "nba")
    tap(p, "sport", "nfl")
    assert p.locator("#picked").inner_text() == "2 selected"
    assert "sports=nba,nfl" in destination(p)
    tap(p, "continue")
    layout(p, "apps")
    # The server suite tests which providers are approved. This view must
    # expose every enabled app exactly once, even as the catalog grows.
    expected = [[key, title] for key, title, _ in iphone_welcome.catalog()[1]]
    assert {"prizepicks", "underdog", "sleeper", "fanduel"} <= {key for key, _ in expected}
    assert len(expected) == len(set(key for key, _ in expected))
    assert control(p, "app").evaluate_all(
        "all=>all.map(el=>[el.dataset.id,el.querySelector('b').textContent])"
    ) == expected
    tap(p, "app", "underdog")
    tap(p, "app", "prizepicks")
    assert destination(p) == RETURN
    tap(p, "continue")
    layout(p, "ready")
    assert destination(p, "#enter") == RETURN
    assert p.locator(".summary-row b").all_text_contents() == ["Recent form", "NBA · NFL", "Underdog · PrizePicks"]
    tap(p, "detail", "nba")
    assert destination(p) == RETURN
    p.locator("#actions [data-do=back]").tap()
    tap(p, "edit", "sports")
    tap(p, "clear")
    assert p.locator("#reset").is_hidden() and p.locator("#picked").inner_text() == "All sports"
    tap(p, "sport", "cs2")
    assert "sports=cs2" in destination(p)
    tap(p, "back")  # Cancel the draft, including its selection order.
    assert destination(p, "#enter") == RETURN
    tap(p, "edit", "apps")
    tap(p, "app", "underdog")
    tap(p, "continue")
    assert destination(p, "#enter") == RETURN.replace("underdog,", "")
    tap(p, "home")
    assert destination(p) == "/#/board"
    tap(p, "start")
    assert control(p, "focus", "board").get_attribute("aria-pressed") == "true"
    for kind in ("sports", "apps"):
        tap(p, "continue")
        assert p.locator("#picked").inner_text() == "All " + kind
        assert not p.locator(".choice[aria-pressed=true]").count()
    tap(p, "continue")
    assert destination(p, "#enter") == DEFAULT
    assert p.evaluate("localStorage.length + sessionStorage.length") == 0


def test_longest_setup_fits_and_survives_the_login_target_check(phone):
    p = phone(320)
    sports, providers = iphone_welcome.catalog()
    apps = [key for key, _, _ in providers]
    tap(p, "start")
    tap(p, "focus", "gaps")
    for action, choices in (("sport", sports), ("app", apps)):
        tap(p, "continue")
        for key in choices:
            tap(p, action, key)
        assert p.locator("#picked").inner_text() == f"{len(choices)} selected"
        assert p.locator(".choice[aria-pressed=true]").count() == len(choices)
    tap(p, "continue")
    layout(p, "ready")
    assert control(p, "edit", "apps").locator("b").text_content() == " · ".join(title for _, title, _ in providers)
    target = destination(p, "#enter")
    assert target == f"/#/board?welcome=1&sports={','.join(sports)}&apps={','.join(apps)}&focus=gaps"
    assert reviews.safe_next(target) == target
    # The many-line app summary extends below the fold on the smallest phone.
    control(p, "edit", "apps").scroll_into_view_if_needed()
    layout(p, "ready")
    tap(p, "edit", "apps")
    assert p.locator(".choice[aria-pressed=true]").count() == len(apps)
    tap(p, "back")
    assert destination(p, "#enter") == target


@pytest.mark.parametrize("code,fragment,expected", [
    ("expired", RETURN[1:], RETURN),
    ("no_account", DEFAULT[1:], DEFAULT),
    ("whop", "#/board?welcome=1&sports=nba,nba&apps=underdog&focus=form", "/#/board"),
    ("failed", "#/board?welcome=1&sports=nba&apps=unknown&focus=board", "/#/board"),
    ("no_account", RETURN[1:] + "&open=anything", "/#/board"),
])
def test_error_retry_keeps_only_an_exact_setup(phone, env, code, fragment, expected):
    p = phone(320, "/?signin_error=" + code + fragment)
    layout(p, "error")
    assert ("expired" in p.locator("h1").inner_text().lower()) == (code == "expired")
    assert destination(p) == destination(p, "#actions .primary") == expected
    # Capture the actual tap at the local sign-in boundary. No OAuth request or cookie.
    target = env.base + "/auth/login?*"
    p.route(target, lambda route: route.fulfill(status=204))
    with p.expect_request(target) as attempt:
        p.locator("#actions .primary").tap()
    assert parse_qs(urlsplit(attempt.value.url).query) == {"next": [expected]}
    assert not p.context.cookies()


def test_large_text_on_compact_phone_keeps_chart_values_and_rivals_readable(phone):
    p = phone(320)
    p.evaluate("document.documentElement.style.fontSize='125%'")
    p.evaluate("document.fonts.ready")
    layout(p, "home")
    # Text can wrap and the stage can scroll at larger sizes. Require the
    # action to stay clear of the estimate and its arrow inside the button.
    assert p.locator(".featured").evaluate("""card=>{
        const rect = q=>card.querySelector(q).getBoundingClientRect();
        return rect('.readout div').right<=rect('.inline').left &&
          rect('.inline svg').right<=rect('.inline').right+1 &&
          rect('.inline').height>=44 && card.scrollWidth<=card.clientWidth+1;
    }""")
    chart(p, "nfl", 10, 5.5)
    tap(p, "library")
    tap(p, "detail", "nba")
    tap(p, "sample", 20)
    layout(p, "detail")
    chart(p, "nba", 20, 5.5)
    assert control(p, "bar").evaluate_all("bars=>bars.every(b=>b.scrollWidth<=b.clientWidth+1)")
    tap(p, "back")
    tap(p, "detail", "cs2")
    layout(p, "detail")
    assert p.locator(".versus b").evaluate_all("names=>names.every(n=>n.scrollWidth<=n.clientWidth+1)")


@pytest.mark.parametrize("width", [320, 390])
def test_replay_compares_the_same_games_and_highlights_only_changes(phone, width):
    p = phone(width)
    tap(p, "detail", "nfl")
    layout(p, "detail")
    def changed(sample):
        return [(i, date, v) for i, (date, v) in enumerate(CARDS["nfl"]["games"][-sample:]) if v == 5]
    for n in [10, 5, 20]:
        if n != 10:
            tap(p, "sample", n)
        rows = changed(n)
        if n == 10:
            assert len(rows) == 2
        assert p.locator("#inspect.isolate-on").count() == 0
        assert p.locator(".bucket.pivot").count() == len(rows)
        if not rows:
            assert control(p, "replay").count() == 0
            continue
        tap(p, "replay")
        assert control(p, "replay").get_attribute("aria-expanded") == "true"
        assert p.locator("#inspect.isolate-on .bucket.pivot").count() == len(rows)
        assert p.locator("#deltas .delta:visible").count() == len(rows)
        for i, date, v in rows:
            delta = control(p, "delta", i)
            assert delta.locator("span").all_text_contents() == [f"{date} · {v:g}", "Tied", "Under"]
        i, date, _ = rows[0]
        tap(p, "delta", i)
        assert date in p.locator("#point-note").inner_text()
        assert control(p, "bar", i).get_attribute("aria-pressed") == "true"
        tap(p, "replay")
        assert not p.locator("#deltas").is_visible()
        assert p.locator("#inspect.isolate-on").count() == 0
    assert destination(p) == "/#/board"


def test_preview_changes_immediately_and_provider_artwork_and_priorities_survive_editing(phone):
    p = phone(320)
    tap(p, "start")
    preview = p.locator("#goal-sample")
    assert preview.locator(".mini-line").count() == 1 and preview.locator(".avatar img").count() == 1
    tap(p, "focus", "gaps")
    assert preview.locator(".sample-sides b").all_text_contents() == ["5.0", "5.5"]
    assert "2 games change" in preview.inner_text()
    tap(p, "focus", "form")
    assert preview.locator(".formbars i").count() == 10
    assert CARDS["nba"]["name"] in preview.inner_text()
    tap(p, "continue")
    tap(p, "sport", "cs2")
    tap(p, "sport", "nba")
    assert control(p, "sport", "nba").get_attribute("aria-label").endswith("priority 2")
    tap(p, "continue")
    choices = p.locator(".applist .choice")
    images = choices.locator(".brand img")
    assert choices.count() == images.count() == 15
    assert not p.locator('.applist [data-id="epick"]').count()
    assert images.evaluate_all("""async imgs => {
        await Promise.all(imgs.map(img => img.decode()));
        return imgs.every(img => img.naturalWidth > 20 && img.alt === "" &&
           img.getAttribute('src')==='/book-logos/v1/'+img.closest('button').dataset.id);
    }""")
    for key in ("polymarket", "draftkings", "kalshi"):
        tap(p, "app", key)
    tap(p, "app", "draftkings")
    assert control(p, "app", "kalshi").get_attribute("aria-label") == "Kalshi, priority 2"
    tap(p, "continue")
    layout(p, "ready")
    assert p.locator(".summary-row .appstrip .brand img").evaluate_all(
        "nodes=>nodes.map(n=>n.src.split('/').pop())") == ["polymarket", "kalshi"]
    assert p.locator(".summary-row .appstrip .emblem").count() == 2
    tap(p, "edit", "apps")
    tap(p, "clear")
    assert not p.locator(".applist [aria-pressed=true]").count()
    assert control(p, "app", "kalshi").get_attribute("aria-label") == "Kalshi"
    tap(p, "back")
    assert p.locator(".summary-row .appstrip .brand img").count() == 2


@pytest.mark.parametrize("width,sport,saved,line,counts,changed", [
    (320, "nfl", "5.0", "5.5", [8, 0, 2], [0, 6]),
    (390, "nba", "5.5", "6.0", [4, 4, 2], [0, 1, 4, 9]),
])
def test_manual_replay_only_changes_the_example(phone, width, sport, saved, line, counts, changed):
    p = phone(width)
    tap(p, "start")
    tap(p, "continue")
    tap(p, "sport", sport)
    tap(p, "continue")
    tap(p, "app", "underdog")
    tap(p, "app", "kalshi")
    expected = destination(p)
    assert control(p, "app", "novig").count() == 1
    assert control(p, "app", "novig").get_attribute("aria-pressed") == "false"
    tap(p, "experiment")
    layout(p, "experiment")
    assert CARDS[sport]["name"] in p.locator(".lab-panel").inner_text()
    assert p.locator(".trial-caption b").inner_text() == saved
    assert p.locator("#trial-input").input_value() == ""
    sources = control(p, "source")
    assert sources.evaluate_all("a=>a.map(e=>e.dataset.id)") == [
        "novig", "betmgm", "caesars", "fanatics", "bet365", "thescore"]
    logos = sources.locator("img")
    assert logos.count() == 6
    assert logos.evaluate_all("""async a => {
      await Promise.all(a.map(img=>img.decode()));
      return a.every(img=>img.naturalWidth>20 && img.alt==='' &&
          img.getAttribute('src')==='/book-logos/v1/'+img.closest('button').dataset.id);
    }""")
    tap(p, "source", "novig")
    assert p.locator("#trial-source").inner_text().endswith("Novig")
    assert not p.locator("#trial-input").input_value()
    tap(p, "increase")
    assert p.locator("#trial-input").input_value() == line
    assert p.locator(".trial-caption b").inner_text() == saved
    assert "Novig" not in p.locator(".trial-caption").inner_text()
    scores = p.locator(".trial-scores span")
    assert scores.evaluate_all("a=>a.map(e=>Number(e.textContent))") == [g[1] for g in CARDS[sport]["games"][-10:]]
    assert scores.evaluate_all("a=>a.flatMap((e,i)=>e.classList.contains('diff')?[i]:[])") == changed
    assert p.locator(".trial-scoreline span").all_text_contents() == [
        f"{counts[0]} Under", f"{counts[1]} tied", f"{counts[2]} Over"]
    assert p.locator(".trial-note").inner_text() == f"{len(changed)} of 10 games change at {line}"
    assert destination(p) == expected
    tap(p, "source", "betmgm")
    assert control(p, "source", "novig").get_attribute("aria-pressed") == "false"
    assert p.locator("#trial-input").input_value() == line
    tap(p, "source", "betmgm")
    assert not p.locator("#trial-source").inner_text()
    tap(p, "decrease")
    assert p.locator("#trial-input").input_value() == saved and not p.locator(".trial-scores .diff").count()
    tap(p, "back")
    layout(p, "apps")
    assert destination(p) == expected
    tap(p, "continue")
    assert destination(p, "#enter") == expected
    assert not p.context.cookies()


def test_manual_replay_validates_without_changing_signin_or_losing_edits(phone):
    p = phone(390)
    tap(p, "start")
    for _ in range(3):
        tap(p, "continue")
    tap(p, "edit", "apps")
    tap(p, "app", "polymarket")
    expected = destination(p)
    tap(p, "experiment")
    tap(p, "source", "novig")
    field = p.locator("#trial-input")
    field.fill("5,5")
    assert p.locator(".trial-scores .diff").count() == 2
    for value in ["-1", "1e3", ".5.5", "3.1234", "9999999", "NaN"]:
        field.fill(value)
        assert field.get_attribute("aria-invalid") == "true"
        assert p.locator("#trial-error").inner_text() and not p.locator("#trial-output").inner_text()
        assert control(p, "decrease").is_disabled() and control(p, "increase").is_disabled()
    field.fill("0")
    assert not p.locator("#trial-error").inner_text()
    assert control(p, "decrease").is_disabled()
    assert p.locator(".trial-scoreline span").all_text_contents() == ["0 Under", "1 tied", "9 Over"]
    field.fill("999999.999")
    assert control(p, "increase").is_disabled()
    layout(p, "experiment")
    field.fill(".5")
    field.press("Enter")
    tap(p, "decrease")
    assert field.input_value() == "0.0"
    field.press("Escape")
    assert control(p, "continue").inner_text().strip() == "Done"
    assert destination(p) == expected
    tap(p, "experiment")
    assert not field.input_value() and not p.locator("#trial-source").inner_text()
    p.locator("#actions [data-do=back]").tap()
    tap(p, "continue")
    assert destination(p, "#enter") == expected
    assert not p.evaluate("localStorage.length + sessionStorage.length")


@pytest.mark.parametrize("width", HEIGHT)
def test_native_line_lab_uses_current_saved_selection_without_creating_a_share_link(phone, width):
    p = phone(width)
    assert control(p, "lab").count() == 0  # No bridge, no unresponsive action.
    p.add_init_script("""window.labCalls=[];
        Object.defineProperty(window,'webkit',{value:{messageHandlers:{propGraderResearch:{
            postMessage: payload=>window.labCalls.push(payload)
        }}}, configurable:true})""")
    p.reload()
    p.wait_for_selector("#welcome h1[tabindex]")
    p.evaluate("document.fonts.ready")
    layout(p, "home")
    lab = p.get_by_role("button", name="Line Lab", exact=True)
    assert lab.count() == 1 and lab.is_visible()
    assert p.locator("#top").evaluate("""el=> {
        const blocks = [el.querySelector('.wordmark'), el.querySelector('[data-do="lab"]'), el.querySelector('.login')];
        const rects = blocks.map(n=>n.getBoundingClientRect());
        return rects[0].right <= rects[1].left && rects[1].right <= rects[2].left;
    }""")
    p.evaluate("document.documentElement.style.fontSize='125%'")
    layout(p, "home")
    assert p.locator('#top').evaluate("el=>el.scrollWidth<=el.clientWidth+1")
    p.evaluate("document.documentElement.style.fontSize=''")
    lab.evaluate("el=>el.click()")
    assert p.evaluate("window.labCalls") == []
    for app, line in (("Underdog",5.5), ("PrizePicks",5.0)):
        p.get_by_role("button", name=f"{app} Under {line:.1f}", exact=True).tap()
        lab.tap()
        msg = p.evaluate("window.labCalls.pop()")
        assert msg["action"] == "lab"
        doc = msg["study"]
        assert doc["target"] == line
        assert app in doc["subtitle"] and "replay" in doc["historyNote"]
        assert "Dec 17, 2026" in doc["historyNote"]
        assert doc["title"] == CARDS["nfl"]["name"]
        assert doc["samples"] == [{"label": d, "value": v} for d,v in CARDS["nfl"]["games"][-10:]]
        assert set(doc) == {"title","subtitle","target","samples","historyNote"}
        assert destination(p) == "/#/board"
    tap(p, "start")
    assert not lab.count()
    tap(p, "back")
    assert lab.count() == 1
    lab.tap()
    assert p.evaluate("window.labCalls.pop().study.target") == 5.0
    p.evaluate("delete window.webkit")
    lab.tap()
    assert not lab.is_visible()
    assert destination(p) == "/#/board"
    assert p.evaluate("window.labCalls") == []
    layout(p, "home")


@pytest.mark.parametrize("sport", ["nba", "cs2"])
def test_home_research_shortcuts(phone, sport):
    p = phone()
    tap(p, "detail", sport)
    layout(p, "detail")
    assert CARDS[sport]["name"] in p.locator("#inspect").inner_text()
    tap(p, "back")
    layout(p, "home")

@pytest.mark.parametrize("goal,sport,choice", [
    ("form", "nba", "5"), ("gaps", "nfl", "prizepicks"), ("board", "cs2", "2")
])
def test_setup_replay_tracks_selection_and_keeps_login(phone, goal, sport, choice):
    p = phone(320)
    tap(p, "start")
    assert "1Time Esports store" in p.locator(".store-proof").inner_text()
    tap(p, "focus", goal)
    tap(p, "continue")
    tap(p, "sport", sport)
    tap(p, "continue")
    tap(p, "app", "underdog")
    tap(p, "continue")
    layout(p, "ready")
    before = destination(p, "#enter")
    tap(p, "preview", choice)
    assert control(p, "preview", choice).get_attribute("aria-pressed") == "true"
    assert destination(p, "#enter") == before
    tap(p, "detail", sport)
    if sport == "nba":
        assert control(p, "bar").count() == 5
    elif sport == "nfl":
        assert control(p, "line", choice).get_attribute("aria-pressed") == "true"
    else:
        assert control(p, "rival", choice).get_attribute("aria-pressed") == "true"
    tap(p, "back")
    assert control(p, "preview", choice).get_attribute("aria-pressed") == "true"
    assert destination(p, "#enter") == before

def test_welcome_swipe_changes_line_only_on_horizontal_motion(phone):
    p = phone()
    def sweep(x, y):
        p.locator(".featured").evaluate("""(card, point)=>{
            const fire=(type,x,y)=>{
                const touch=new Touch({identifier:1,target:card,clientX:x,clientY:y});
                card.dispatchEvent(new TouchEvent(type,{bubbles:true,cancelable:true,
                    touches:type==='touchstart'?[touch]:[],changedTouches:[touch]}));
            };
            fire('touchstart',200,160);
            fire('touchend',point[0],point[1]);
        }""", [x, y])
    for x, y, expected in [(175, 60, "underdog"), (90, 160, "prizepicks"), (295, 170, "underdog")]:
        sweep(x, y)
        assert control(p, "line", expected).get_attribute("aria-pressed") == "true"


@pytest.mark.parametrize("width", HEIGHT)
def test_apple_subscribe_and_restore_preserve_setup_and_do_not_require_whop(phone, width, monkeypatch):
    monkeypatch.setattr(iphone_welcome, "purchases_ready", lambda: True)
    p = phone(width)
    assert control(p, "subscribe").count() == control(p, "restore").count() == 0
    assert destination(p) == "/#/board"
    # The real app exposes both handlers to the first-party main frame.
    p.add_init_script("""window.purchaseCalls=[];
        Object.defineProperty(window,'webkit',{value:{messageHandlers:{
            propGraderResearch:{postMessage: ()=>{}},
            pgPurchase:{postMessage: payload=>window.purchaseCalls.push(payload)}
        }}, configurable:true})""")
    p.reload()
    p.wait_for_selector("#welcome h1[tabindex]")
    p.evaluate("document.fonts.ready")
    layout(p, "home")
    assert destination(p) == "/#/board"
    assert p.locator("#top").evaluate("el=>el.scrollWidth<=el.clientWidth+1")
    assert p.locator("#lead").evaluate("el=>el.getBoundingClientRect().bottom<=document.getElementById('stage').getBoundingClientRect().bottom+1")
    assert not p.evaluate("window.purchaseCalls.length")
    for action in ("subscribe", "restore"):
        control(p, action).evaluate("el=>el.click()")
    assert p.evaluate("window.purchaseCalls") == []
    tap(p, "subscribe")
    tap(p, "restore")
    first = [{"action": action, "next": "/#/board"} for action in ("subscribe", "restore")]
    assert p.evaluate("window.purchaseCalls") == first
    tap(p, "start")
    tap(p, "focus", "form")
    tap(p, "continue")
    tap(p, "sport", "nba")
    tap(p, "sport", "nfl")
    tap(p, "continue")
    tap(p, "app", "underdog")
    tap(p, "app", "prizepicks")
    tap(p, "continue")
    layout(p, "ready")
    assert destination(p, "#enter") == RETURN
    assert "Whop sign-in" in p.locator("#enter").inner_text()
    assert "Use your Prop Grader account on Whop" not in p.locator("body").inner_text()
    tap(p, "subscribe")
    tap(p, "restore")
    expected = first + [{"action": action, "next": RETURN} for action in ("subscribe", "restore")]
    assert p.evaluate("window.purchaseCalls") == expected
    p.evaluate("document.documentElement.style.fontSize='125%'")
    layout(p, "ready")
    p.evaluate("delete window.webkit.messageHandlers.pgPurchase")
    tap(p, "restore")
    assert p.locator(".access-alert").is_visible()
    assert p.evaluate("window.purchaseCalls") == expected
    assert destination(p, "#enter") == RETURN


def test_native_bridge_without_server_readiness_keeps_existing_sign_in(phone, monkeypatch):
    monkeypatch.setattr(iphone_welcome, "purchases_ready", lambda: False)
    p = phone()
    p.add_init_script("window.webkit={messageHandlers:{pgPurchase:{postMessage:()=>{throw Error('disabled')}}}}")
    p.reload()
    p.wait_for_selector("#welcome h1[tabindex]")
    assert destination(p) == "/#/board"
    assert control(p, "subscribe").count() == control(p, "restore").count() == 0
    tap(p, "start")
    for _ in range(3):
        tap(p, "continue")
    assert destination(p, "#enter") == DEFAULT
    assert control(p, "subscribe").count() == control(p, "restore").count() == 0
