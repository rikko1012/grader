"""Pause the app response before hydration, on first launch and on real history reloads."""
import pytest

import iphone_welcome
from tests.test_app_tour_1223 import APPS, SPORTS, env, get, kit, phone, site  # noqa: F401


def disable(monkeypatch, key):
    sports = tuple(s for s in SPORTS if s != key)
    apps = tuple((*a, "app") for a in APPS if a[0] != key)
    monkeypatch.setattr(iphone_welcome, "catalog", lambda: (sports, apps))


def pause(p, site, reload=False):
    errors, waiting, web = [], [], []
    p.on("pageerror", lambda e: errors.append(str(e)))
    p.on("request", lambda r: web.append(r.url) if r.is_navigation_request() and r.url.startswith(site.base + "/tour") else None)
    raw = get(site)[2].decode()
    cut = raw.index('<script type="application/json"')
    html = raw[:cut] + '<script src="/wait-for-data.js"></script>' + raw[cut:]
    p.route(site.base + "/", lambda r: r.fulfill(content_type="text/html; charset=utf-8", body=html))
    p.route(site.base + "/wait-for-data.js", lambda r: waiting.append(r))
    with p.expect_request(site.base + "/wait-for-data.js"):
        if reload:
            p.reload(wait_until="commit")
        else:
            p.goto(site.base + "/", wait_until="commit")
    p.wait_for_selector("#dock [data-act=start]", state="attached")
    assert waiting and p.evaluate("!window.pgCover && !document.getElementById('pg-tour-data')")

    def finish():
        assert not web
        waiting.pop().fulfill(content_type="text/javascript", body="/* resume */")
        p.wait_for_load_state()
        assert not errors and not web and not p.context.away and p.url == site.base + "/"
        assert not p.locator("[aria-busy=true]").count()
        assert p.locator(".frame").is_visible() and p.locator("#in").is_hidden()
        assert not p.evaluate("__sent.some(e => e[0] === 'buy' || e[0] === 'auth')")
    return finish


@pytest.mark.parametrize("view", ["nfl", "book", "nfl-study", "nba-study", "cs2-study", "more", "no-poster", "no-cs2"])
def test_reload_cannot_open_the_server_player_instead_of_the_saved_view(phone, site, monkeypatch, view):
    make, show = phone
    p = show(make((393, 790), shell="lab"))
    spot = p.locator("#cover .sample").bounding_box()
    if view in ("nfl", "book", "nfl-study"):
        p.locator("#cover [data-id=nfl]").tap()
        if view != "nfl":
            p.locator("#cover .sample").tap()
            p.locator("#cover [data-id=prizepicks]").tap()
        if view == "book":
            p.locator("#cover .return").tap()
            p.wait_for_function("history.state.pgTour.book === 'prizepicks' && !history.state.pgTour.expanded")
    elif view == "more":
        p.locator("#cover .more-players").tap()
        p.locator(".advance").tap()
        name = p.locator(".who-t b").inner_text()
    elif view == "nba-study":
        p.locator("#cover .sample").tap()
    else:
        p.locator("#cover [data-id=cs2]").tap()
        p.locator("#cover .sample").tap()
        p.locator("#cover [data-act=rival][data-id='3']").tap()
        if view != "cs2-study":
            disable(monkeypatch, "nba" if view == "no-poster" else "cs2")
    finish = pause(p, site, reload=True)
    assert p.locator(".frame").is_hidden() and p.locator("#in").is_hidden()
    assert p.locator("#cover .sample").is_hidden() and p.locator("#dock .cta").is_hidden()
    p.touchscreen.tap(spot["x"] + spot["width"] / 2, spot["y"] + spot["height"] / 2)
    assert not p.locator("[aria-busy=true]").count()
    finish()
    assert p.locator("#tour").get_attribute("data-stage") == "door"
    if view in ("nfl", "book"):
        assert p.locator("#cover[data-sport=nfl] .sample").is_visible()
        assert ("5.0" if view == "book" else "5.5") in p.locator("#cover .market").inner_text()
    elif view == "nfl-study":
        assert p.locator("#cover[data-sport=nfl] .lines [aria-pressed=true]").get_attribute("data-id") == "prizepicks"
    elif view == "more":
        assert p.locator(".back-poster").is_visible() and p.locator(".who-t b").inner_text() == name
    elif view == "nba-study":
        assert p.locator("#cover[data-sport=nba] .histogram").is_visible()
    elif view == "cs2-study":
        assert p.locator("#cover[data-sport=cs2] [data-act=rival][data-id='3'][aria-pressed=true]").count() == 1
    elif view == "no-poster":
        assert not p.locator("#cover").count() and p.locator(".advance").is_visible()
    else:
        assert p.locator("#cover[data-sport=nba] .sample").is_visible()
        assert not p.locator("#cover .inspect").count()
        p.evaluate("history.back()")
        p.wait_for_function("!history.state.inside && history.state.pgTour.feature === 'nba'")
        assert p.locator("#cover[data-sport=nba] .sample").is_visible()


@pytest.mark.parametrize("off,cancel", [("nba", False), ("prizepicks", False), ("nba", True)])
def test_first_tap_without_server_cover_stays_in_the_app(phone, site, monkeypatch, off, cancel):
    disable(monkeypatch, off)
    make, _ = phone
    p = make((393, 790), shell="lab").new_page()
    finish = pause(p, site)
    assert not p.locator("#cover").count()
    start = p.locator("#dock [data-act=start]")
    length = p.evaluate("history.length")
    start.tap()
    assert start.get_attribute("aria-busy") == "true"
    if cancel:
        p.evaluate("document.dispatchEvent(new Event('visibilitychange'))")
    finish()
    assert p.locator("#tour").get_attribute("data-scene") == ("door" if cancel else "0")
    assert p.evaluate("history.length") == length + (not cancel)
    if cancel:
        start.tap()
        assert p.locator("#tour").get_attribute("data-scene") == "0"
