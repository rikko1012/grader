"""notify-1227 in a real browser: the block "Notifications" on Account & tools and on Alerts, switched on and off, in the app's size (402 x 778 at
75 %) dark and light and on a computer; the way there from the bell; nobody sees it who cannot get a message. A fake sender: nothing leaves this
computer. NOTIFY_SHOTS=<folder> keeps the pictures."""
import os
from pathlib import Path

import pytest

import notify
import whop_auth as w
import workspace_alerts as wa
import workspace_api
from tests.test_account_delete_1224_browser import LIVE, browser, engines, held, real, until  # noqa: F401
from tests.test_stay_signed_in_1223 import APP, whop  # noqa: F401
from tests.test_upgrade_browser import env  # noqa: F401

SHOTS = os.environ.get("NOTIFY_SHOTS")
TOOLS, ALERTS = "#hub-tools-body .sc-nt", "#hub-alerts-body .sc-nt"
PUSH = """window.scoutPush = {how: %s, now: 'off', asked: 0, can() { return this.how; }, state() { return Promise.resolve(this.now); },
  on() { this.asked++; this.now = %s; return Promise.resolve(this.now); }, off() { this.now = 'off'; return Promise.resolve('off'); }};"""


@pytest.fixture
def site(real, monkeypatch):  # noqa: F811
    for k, v in {**LIVE, "SCOUT_TOUR": "1", "SCOUT_WB_POLISH": "1", "SCOUT_WB_ALERTS": "1", "SCOUT_NOTIFY": "1", "SCOUT_BACKGROUND_ALERTS": "1", "WHOP_API_KEY": "test",
                 "WHOP_NOTIFICATION_EXPERIENCE_ID": "exp_test"}.items():
        monkeypatch.setenv(k, v)
    monkeypatch.delenv("SCOUT_APP_SCALE", raising=False)
    monkeypatch.setattr(notify, "_devices", lambda: None)
    monkeypatch.setattr(wa, "start", lambda srv: None)
    real.sent = []
    monkeypatch.setattr(wa, "post", lambda user, title, text, **k: real.sent.append((user, title, text)) or ("queued", 0))
    workspace_api._HITS["notify"].clear()
    notify.reset()
    yield real
    notify.reset()


def opened(browser, site, path="/#/tools?v3=account", size=(402, 778), theme="dark", ua=APP, setup="", zone="America/Chicago"):  # noqa: F811
    c = browser.new_context(viewport={"width": size[0], "height": size[1]}, color_scheme=theme, timezone_id=zone, device_scale_factor=2 if ua else 1,
                            **({"user_agent": ua, "is_mobile": True, "has_touch": True} if ua else {}))
    c.route("https://**/*", lambda r: r.abort())
    c.add_cookies([{"name": w.COOKIE, "value": held(), "url": site.url}])
    c.add_init_script("try{localStorage.setItem('scout-theme','%s');localStorage.setItem('scout-tour-v1','seen')}catch(e){}%s" % (theme, setup))
    p = c.new_page()
    p.errors = []
    p.set_default_timeout(20000)
    p.on("pageerror", lambda e: p.errors.append(str(e)) if "ResizeObserver" not in str(e) else None)
    p.goto(site.url + path)
    return c, p


def shot(p, name, sel=None):
    if SHOTS:
        Path(SHOTS).mkdir(parents=True, exist_ok=True)
        if sel:
            p.locator(sel).evaluate("e => scrollTo(0, scrollY + e.getBoundingClientRect().top - 90)")
        p.wait_for_timeout(700)
        p.screenshot(path=str(Path(SHOTS) / f"{name}.png"))


SIZES = """s => { const n = document.querySelector(s), f = e => parseFloat(getComputedStyle(e).fontSize);
  return {text: Math.min(...[...n.querySelectorAll('h2,p:not(:empty),b,small,button:not([role])')].map(f)), rows: Math.min(...[...n.querySelectorAll('.sc-nt__row')].map(e => e.getBoundingClientRect().height)),
    taps: Math.min(...[...n.querySelectorAll('button')].map(e => Math.min(e.offsetHeight, e.offsetWidth))), wide: document.documentElement.scrollWidth <= innerWidth,
    out: [...n.querySelectorAll('*')].some(e => e.getBoundingClientRect().right > n.getBoundingClientRect().right + 1)}; }"""


@pytest.mark.parametrize("name, size, theme, ua", [("phone-dark", (402, 778), "dark", APP), ("phone-light", (402, 778), "light", APP), ("small", (320, 568), "dark", APP), ("computer", (1366, 850), "dark", None)])
def test_switched_on_and_off_again(browser, site, name, size, theme, ua):  # noqa: F811
    c, p = opened(browser, site, size=size, theme=theme, ua=ua)
    try:
        main = p.locator(TOOLS + " [data-nt=main]")
        main.wait_for()
        assert main.get_attribute("aria-checked") == "false" and p.locator(TOOLS + " .sc-nt__row").count() == 0
        shot(p, name + "-off", TOOLS)
        main.click()
        p.locator(TOOLS + " [data-nt=drops][aria-checked=true]").wait_for()
        on = p.eval_on_selector_all(TOOLS + " [role=switch][aria-checked=true]", "l => l.map(e => e.dataset.nt)")
        assert on == ["main", "drops", "starred", "results", "quiet"]
        assert "Whop app" in p.locator(TOOLS + " .sc-nt__top p").inner_text()
        shot(p, name + "-on", TOOLS)
        s = p.evaluate(SIZES, TOOLS)
        assert s["text"] >= 15 and s["wide"] and not s["out"] and s["taps"] >= 44, s
        if ua:
            assert s["rows"] >= 60 and s["taps"] >= 60, s
        p.locator(TOOLS + " [data-nt=potd]").click()
        p.locator(TOOLS + " [data-nt=potd][aria-checked=true]").wait_for()
        until(p, "!document.querySelector('%s .sc-nt__say').textContent" % TOOLS)
        p.wait_for_timeout(500)
        d = notify.settings(workspace_api.data_dir(), workspace_api.member_key("whop:user_1"), "user_1")
        assert d["on"] and d["kinds"]["potd"] and d["tz"] == "America/Chicago"
        p.locator(TOOLS + " [data-nt=test]").click()
        p.locator(TOOLS + " .sc-nt__say", has_text="Sent.").wait_for()
        assert [x[:2] for x in site.sent] == [("user_1", "Notifications are on")]
        shot(p, name + "-test", TOOLS)
        p.reload()
        p.locator(TOOLS + " [data-nt=potd][aria-checked=true]").wait_for()                            # it stayed
        p.locator(TOOLS + " [data-nt=main]").click()
        p.locator(TOOLS + " .sc-nt__row").first.wait_for(state="detached")
        assert p.errors == []
    finally:
        c.close()


def test_the_bell_leads_there_and_asks_once(browser, site):  # noqa: F811
    c, p = opened(browser, site, "/#/board")
    try:
        p.locator("[data-v3-bell]").click()
        p.locator("#sc-bell .sc-nt-hint").wait_for()
        assert p.evaluate("document.documentElement.scrollWidth <= innerWidth") and p.locator("#sc-bell .sc-bell__head").evaluate("e => e.scrollWidth <= e.clientWidth")
        shot(p, "bell-hint")
        p.locator("#sc-bell [data-nt-bell=x]").click()
        p.locator("#sc-bell .sc-nt-hint").wait_for(state="detached")
        p.locator("#sc-bell [data-nt-bell=set]").click()
        p.locator(ALERTS + " [data-nt=main]").wait_for()
        assert p.locator("#hub-alerts-body > :first-child").get_attribute("class") == "sc-nt" and p.locator("#sc-bell").is_hidden()
        assert p.get_by_text("Whop notifications").count() == 0                                       # one switch, not two
        shot(p, "alerts-off")
        p.locator(ALERTS + " [data-nt=main]").click()
        p.locator(ALERTS + " [data-nt=results][aria-checked=true]").wait_for()
        shot(p, "alerts-on")
        p.goto(site.url + "/#/board")
        p.reload()
        p.locator("[data-v3-bell]").click()
        p.locator("#sc-bell [data-nt-bell=set]").wait_for()
        assert p.locator("#sc-bell .sc-nt-hint").count() == 0 and p.errors == []
    finally:
        c.close()


def test_the_news_about_them_is_there_for_who_has_the_switch(browser, site):  # noqa: F811
    c, p = opened(browser, site)
    try:
        p.locator(TOOLS + " [data-nt=main]").wait_for()
        p.evaluate("window.scoutBell.open('news')")
        p.get_by_text("Turn on notifications and hear when").first.wait_for()
        assert p.errors == []
    finally:
        c.close()


@pytest.mark.parametrize("name, size, ua, whop_member", [("guide-phone", (402, 778), APP, True), ("guide-computer", (1366, 850), None, True), ("guide-without", (402, 778), APP, False)])
def test_the_guide_says_how_only_to_who_has_the_switch(browser, site, monkeypatch, name, size, ua, whop_member):  # noqa: F811
    if not whop_member:
        monkeypatch.setattr(w, "session", lambda v: {"user": "apple_1", "name": "Apple member", "ok": True, "billing_provider": "apple"} if v else None)
    c, p = opened(browser, site, "/#/tools?v3=guide", size=size, ua=ua)
    try:
        p.locator("#sc-guide-notify").wait_for()
        text = p.locator("#sc-guide").inner_text()
        assert ("Turn on notifications" in text) is whop_member and ("With notifications on, you also hear about them" in text) is whop_member
        assert not (whop_member and "Nothing is sent when it is closed" in text) and "classic board" not in text
        assert p.evaluate("document.documentElement.scrollWidth <= innerWidth") and p.errors == []
        p.locator("#sc-guide-notify").scroll_into_view_if_needed()                     # the guide scrolls in its own box, not the page
        p.evaluate("document.querySelector('#sc-guide-notify').scrollIntoView({block: 'start'})")
        shot(p, name)
    finally:
        c.close()


def test_turn_on_from_the_bell(browser, site):  # noqa: F811
    c, p = opened(browser, site, "/#/board")
    try:
        p.locator("[data-v3-bell]").click()
        p.locator("#sc-bell [data-nt-bell=on]").click()
        p.locator(ALERTS + " [data-nt=drops][aria-checked=true]").wait_for()
        assert p.errors == []
    finally:
        c.close()


def test_who_cannot_get_messages_sees_nothing(browser, site, monkeypatch):  # noqa: F811
    monkeypatch.setattr(w, "session", lambda v: {"user": "apple_1", "name": "Apple member", "ok": True, "billing_provider": "apple"} if v else None)
    c, p = opened(browser, site)                                                    # also in a browser that could show them
    try:
        p.locator("#hub-tools-body .v3-acct").wait_for()
        p.wait_for_timeout(800)
        assert p.locator(".sc-nt").count() == 0
        p.locator("[data-v3-bell]").click()
        p.locator("#sc-bell .sc-bell__head").wait_for()
        assert p.locator("[data-nt-bell]").count() == 0 and p.errors == []
        p.locator("#sc-bell [data-bell-tab=news]").click()
        p.get_by_text("More ways to Auto-build").first.wait_for()
        assert p.get_by_text("Turn on notifications and hear when").count() == 0      # nor the news about them
    finally:
        c.close()


@pytest.mark.parametrize("bridge, keys, seen", [(False, True, False), (True, False, False), (True, True, True)])
def test_a_member_of_apple_s_in_the_app_sees_only_a_switch_that_works(browser, site, monkeypatch, bridge, keys, seen):  # noqa: F811
    """Versions 1.0 and 1.1 have no push (no bridge, and no Web Push inside an app); a build with push needs Apple's keys on this server."""
    from types import SimpleNamespace
    monkeypatch.setenv("SCOUT_NOTIFY_APPLE", "1")
    monkeypatch.setattr(w, "session", lambda v: {"user": "apple_1", "name": "Apple member", "ok": True, "billing_provider": "apple"} if v else None)
    monkeypatch.setattr(notify, "_devices", lambda: SimpleNamespace(has=lambda root, m: False, configured=lambda: {"web": True, "apns": keys}))
    setup = "delete window.PushManager;" + ("window.pgPushOn=1;window.webkit={messageHandlers:{pgPush:{postMessage(){}}}};" if bridge else "")
    c, p = opened(browser, site, setup=setup)
    try:
        p.wait_for_function("window.scoutNotify && window.scoutPush && document.querySelector('#hub-tools-body > *')")
        if seen:
            p.locator(TOOLS + " [data-nt=main]").wait_for()
        p.wait_for_timeout(1500)
        assert p.evaluate("[scoutPush.can(), scoutNotify.shown()]") == ["app" if bridge else None, seen]
        assert p.locator(TOOLS).count() == int(seen) and p.errors == []
        p.locator("[data-v3-bell]").click()
        p.locator("#sc-bell .sc-bell__head").wait_for()
        assert p.locator("[data-nt-bell=on]").count() == int(seen)
    finally:
        c.close()


@pytest.mark.parametrize("answer, on", [("'on'", True), ("'blocked'", False), ("'off'", False)])
def test_a_phone_that_can_is_asked_only_after_the_tap(browser, site, monkeypatch, answer, on):  # noqa: F811
    from types import SimpleNamespace
    monkeypatch.setenv("SCOUT_NOTIFY_APPLE", "1")
    monkeypatch.setattr(w, "session", lambda v: {"user": "apple_1", "name": "Apple member", "ok": True, "billing_provider": "apple"} if v else None)
    monkeypatch.setattr(notify, "_devices", lambda: SimpleNamespace(has=lambda root, m: True, configured=lambda: {"web": True, "apns": True}))
    c, p = opened(browser, site, setup=PUSH % ("'app'", answer))
    try:
        p.locator(TOOLS + " [data-nt=main]").wait_for()
        assert p.evaluate("scoutPush.asked") == 0
        p.locator(TOOLS + " [data-nt=main]").click()
        if on:
            p.locator(TOOLS + " [data-nt=drops][aria-checked=true]").wait_for()
            assert p.locator(TOOLS + " .sc-nt__top p").inner_text() == "They arrive on this phone."
        else:
            p.locator(TOOLS + " .sc-nt__say.is-bad:not(:empty)").wait_for()
            assert p.locator(TOOLS + " .sc-nt__row").count() == 0
            shot(p, "device-" + answer.strip("'"), TOOLS)
        assert p.evaluate("scoutPush.asked") == 1 and p.errors == []
    finally:
        c.close()


def test_switched_off_the_page_of_before(browser, site, monkeypatch):  # noqa: F811
    monkeypatch.setenv("SCOUT_NOTIFY", "0")
    c, p = opened(browser, site, "/#/alerts")
    try:
        p.get_by_text("Whop notifications").first.wait_for()
        assert p.locator(".sc-nt").count() == 0 and p.errors == []
    finally:
        c.close()


def test_quick_taps_are_all_kept_and_a_failed_save_goes_back(browser, site, monkeypatch):  # noqa: F811
    c, p = opened(browser, site)
    try:
        p.locator(TOOLS + " [data-nt=main]").click()
        p.locator(TOOLS + " [data-nt=drops][aria-checked=true]").wait_for()
        p.evaluate("s => ['potd', 'drops', 'saved', 'quiet'].forEach(k => document.querySelector(s + ' [data-nt=' + k + ']').click())", TOOLS)      # faster than any answer
        p.wait_for_timeout(1500)
        d = notify.settings(workspace_api.data_dir(), workspace_api.member_key("whop:user_1"), "user_1")
        assert d["kinds"] == {"drops": False, "starred": True, "results": True, "saved": True, "potd": True} and d["quiet"] is False
        c.route("**/api/upgrade/notify", lambda r: r.fulfill(status=503, content_type="application/json", body='{"error": "Not saved. Try again in a moment."}'))
        p.locator(TOOLS + " [data-nt=potd]").click()
        p.locator(TOOLS + " .sc-nt__say.is-bad", has_text="Not saved").wait_for()
        assert p.locator(TOOLS + " [data-nt=potd]").get_attribute("aria-checked") == "true" and p.errors == []
    finally:
        c.close()
