"""notify-1227: window.scoutPush (web/v3/notify-device.js) and /sw.js in a real Chromium. The browser's push service and the iPhone app are
stand-ins; the server, the cookie, the worker and the messages the worker shows are real. No network, no real message."""
import json
import re

import pytest

import notify_devices as nd
import server
import whop_auth
import workspace_api
from tests.test_changelog_bell_1220 import srv  # noqa: F401
from tests.test_notify_devices_1227 import RFC, TOKEN, apple, clean  # noqa: F401

pw = pytest.importorskip("playwright.sync_api")
ME = workspace_api.member_key("whop:u1")
JS = (server.Path(server.__file__).parent / "web" / "v3" / "notify-device.js").read_text(encoding="utf-8")
PUSH = """(() => {                                            // the browser's own push service: an address, made for one server key
  const st = window.__push = {subs: 0, asked: 0, gone: 0, get now() { return JSON.parse(localStorage.getItem('sub') || 'null'); }};
  const b64 = b => btoa(String.fromCharCode(...new Uint8Array(b))).replace(/\\+/g, '-').replace(/\\//g, '_').replace(/=/g, '');
  const make = d => d && {endpoint: d.endpoint, options: {applicationServerKey: Uint8Array.from(d.key).buffer}, toJSON: () => ({endpoint: d.endpoint, keys: d.keys}),
    unsubscribe: async () => { st.gone++; localStorage.removeItem('sub'); return true; }};
  PushManager.prototype.getSubscription = async () => make(st.now);
  PushManager.prototype.subscribe = async o => {
    if (Notification.permission !== 'granted') throw new DOMException('no', 'NotAllowedError');
    if (!o.userVisibleOnly) throw new Error('userVisibleOnly');
    st.subs++;
    localStorage.setItem('sub', JSON.stringify({endpoint: 'https://fcm.googleapis.com/fcm/send/dev' + Date.now(), key: [...o.applicationServerKey],
      keys: {p256dh: '%s', auth: '%s'}}));
    return make(st.now);
  };
})();""" % (RFC["theirs"], RFC["auth"])
ASK = """(() => { let p = '%s'; const N = window.Notification;    // the question: answered at once, and only inside a tap
  Object.defineProperty(N, 'permission', {get: () => p, configurable: true});
  N.requestPermission = () => { window.__asked = {active: navigator.userActivation.isActive}; p = '%s'; return Promise.resolve(p); }; })();"""
APP = """(() => { window.pgPushOn = 1; const sent = window.__sent = []; window.__app = {state: '%s', token: '%s', env: 'production'};
  window.webkit = {messageHandlers: {pgPush: {postMessage: m => { sent.push(m.action);
    if (m.action === 'ask') window.__app.state = window.__answer || 'on';
    if (m.action === 'off') window.__app.state = 'off';
    const a = window.__app;
    setTimeout(() => window.pgPush({state: a.state, token: a.state === 'on' ? a.token : null, env: a.env, action: m.action}), 5); }}}}; })();"""


@pytest.fixture(scope="module")
def chromium():
    with pw.sync_playwright() as p:
        b = p.chromium.launch(channel="chromium")            # the full browser: the small headless one has no notifications at all
        yield b
        b.close()


@pytest.fixture
def page(chromium, srv):  # noqa: F811
    made = []

    def go(*scripts, grant=True, frame=False, user="u1"):
        ctx = chromium.new_context(base_url=srv["base"])
        made.append(ctx)
        if grant:
            ctx.grant_permissions(["notifications"])
        ctx.add_cookies([{"name": whop_auth.COOKIE, "value": "good-" + user, "url": srv["base"]}])
        body = f"<!doctype html><title>t</title><button id=b onclick=\"scoutPush.on().then(s => window.__got = s)\">on</button><script>{JS}</script>"
        ctx.route(re.compile(r"/(\?.*)?$"), lambda r: r.fulfill(body=body, content_type="text/html"))
        ctx.route("**/frame", lambda r: r.fulfill(body=f"<iframe src='{srv['base'].replace('127.0.0.1', 'localhost')}/'></iframe>", content_type="text/html"))
        for s in scripts:
            ctx.add_init_script(s)
        p = ctx.new_page()
        p.calls = []
        p.on("request", lambda r: p.calls.append((r.method, r.post_data)) if "notify-device" in r.url else None)
        p.goto("/frame" if frame else "/")
        return p
    yield go
    for c in made:
        c.close()


def tap(p):
    p.click("#b")
    p.wait_for_function("window.__got !== undefined")
    return p.evaluate("window.__got")


def state(p):
    return p.evaluate("scoutPush.state()")


def test_on_off_and_on_again_in_a_browser(page, srv):  # noqa: F811
    p, root = page(PUSH, ASK % ("default", "granted")), srv["dir"]
    assert p.evaluate("scoutPush.can()") == "web" and state(p) == "off" and p.calls == []      # nothing is asked, nothing is sent
    assert tap(p) == "on" and p.evaluate("window.__asked.active") is True
    assert state(p) == "on" and nd.has(root, ME) and p.evaluate("__push.subs") == 1
    assert p.evaluate("scoutPush.off()") == "off" and state(p) == "off" and not nd.has(root, ME) and p.evaluate("__push.now") is None
    p.evaluate("delete window.__got")
    assert tap(p) == "on" and nd.has(root, ME)


@pytest.mark.parametrize("answer, word", [("denied", "blocked"), ("default", "off")])
def test_a_no_is_a_no(page, srv, answer, word):  # noqa: F811
    p = page(PUSH, ASK % ("default", answer))
    assert tap(p) == word == state(p) and p.calls == [] and not nd.has(srv["dir"], ME)


def test_every_start_registers_again_and_a_new_server_key_is_taken(page, srv):  # noqa: F811
    p, root = page(PUSH, ASK % ("granted", "granted")), srv["dir"]
    assert tap(p) == "on"
    first = p.evaluate("__push.now.endpoint")
    p.reload()
    p.calls.clear()
    assert state(p) == "on" and [(m, json.loads(d).get("auto")) for m, d in p.calls] == [("POST", True)]
    assert p.evaluate("__push.now.endpoint") == first
    (root / "notify_vapid.pem").unlink()                                           # the data folder lost its key: a new one
    nd._ST["vapid"].clear()
    p.reload()
    assert state(p) == "on"
    now = p.evaluate("__push.now")
    assert now["endpoint"] != first and nd._b64(bytes(now["key"])) == nd.public_key(root) and nd.has(root, ME)


def test_after_a_sign_out_the_browser_is_off_for_everybody(page, srv):  # noqa: F811
    p, root = page(PUSH, ASK % ("granted", "granted")), srv["dir"]
    tap(p)
    p.evaluate("fetch('/auth/logout', {redirect: 'manual'}).then(() => 1)")
    assert not nd.has(root, ME)
    p.context.add_cookies([{"name": whop_auth.COOKIE, "value": "good-u1", "url": srv["base"]}])
    p.reload()
    assert state(p) == "off" and p.evaluate("__push.now") is None and not nd.has(root, ME)


def test_a_server_that_is_away_changes_nothing_on_a_start_and_is_no_on_after_a_tap(page, srv):  # noqa: F811
    p = page(PUSH, ASK % ("granted", "granted"))
    assert tap(p) == "on"
    p.route("**/notify-device", lambda r: r.fulfill(status=502, body="x"))
    p.reload()
    assert state(p) == "on" and p.evaluate("__push.now") is not None
    p.evaluate("scoutPush.off()")
    assert tap(p) == "off" and state(p) == "off"


def test_no_question_where_none_can_be_shown(page):
    p = page(PUSH, frame=True)                                                     # Whop's frame around the member page
    f = p.frames[1]
    f.wait_for_function("window.scoutPush")
    assert f.evaluate("scoutPush.can()") is None and f.evaluate("scoutPush.on()") == "off"
    p = page("delete window.PushManager;")                                         # Safari on iPhone outside the Home Screen
    assert p.evaluate("scoutPush.can()") is None and state(p) == "off" and p.evaluate("scoutPush.off()") == "off"


# ------------------------------------------------------------------------------------------------------------ the iPhone app
def test_the_app(page, srv, apple):  # noqa: F811
    p, root = page(APP % ("off", TOKEN)), srv["dir"]
    assert p.evaluate("scoutPush.can()") == "app" and state(p) == "off" and p.calls == []
    assert tap(p) == "on" and nd.has(root, ME) and state(p) == "on"
    sent = json.loads(p.calls[0][1])
    assert sent == {"kind": "apns", "address": TOKEN, "env": "production"}
    p.evaluate("window.pgPush({state: 'on', token: 'b2'.repeat(32), env: 'production'})")       # Apple gives the phone a new token
    p.wait_for_function("performance.getEntriesByType('resource').filter(e => /notify-device/.test(e.name)).length > 1")
    assert json.loads(p.calls[-1][1]) == {"kind": "apns", "address": "b2" * 32, "env": "production", "auto": True}
    assert p.evaluate("scoutPush.off()") == "off" and state(p) == "off" and not nd.has(root, ME)


def test_the_apps_start_and_its_no(page, srv, apple):  # noqa: F811
    p, root = page(APP % ("off", TOKEN)), srv["dir"]
    tap(p)
    p.add_init_script("window.__app.state = 'on'")
    p.reload()
    p.calls.clear()
    assert state(p) == "on" and json.loads(p.calls[0][1])["auto"] is True
    p.context.clear_cookies(name=nd.COOKIE)                                        # signed out and in again: only a tap switches on
    p.reload()
    assert state(p) == "off" and "off" in p.evaluate("__sent")
    p = page("window.__answer = 'blocked';", APP % ("off", TOKEN), user="u2")
    assert tap(p) == "blocked" and p.calls == []


def test_an_answer_goes_to_its_own_question(page, srv, apple):  # noqa: F811
    p = page(APP % ("off", TOKEN))
    p.evaluate("""() => { const h = webkit.messageHandlers.pgPush, post = h.postMessage;       // the system's question stands for a while
      h.postMessage = m => { if (m.action === 'ask') window.__later = () => post(m); else post(m); }; }""")
    p.click("#b")
    assert state(p) == "off" and p.evaluate("window.__got") is None
    p.evaluate("window.__later()")
    p.wait_for_function("window.__got")
    assert p.evaluate("window.__got") == "on"


# ------------------------------------------------------------------------------------------------------------ the worker
def test_what_the_worker_shows_and_opens(page, srv):  # noqa: F811
    p = page()
    p.evaluate("navigator.serviceWorker.register('/sw.js', {scope: '/'}).then(() => navigator.serviceWorker.ready).then(() => 1)")
    p.reload()                                                                     # now this page is one the worker may send somewhere
    p.wait_for_function("navigator.serviceWorker.controller")
    [w] = p.context.service_workers
    cdp = p.context.new_cdp_session(p)
    seen = []
    cdp.on("ServiceWorker.workerRegistrationUpdated", lambda e: seen.extend(e["registrations"]))
    cdp.send("ServiceWorker.enable")
    p.wait_for_timeout(200)
    reg = seen[-1]["registrationId"]

    def push(data):
        cdp.send("ServiceWorker.deliverPushMessage", {"origin": srv["base"], "registrationId": reg, "data": data})
        for _ in range(50):
            got = w.evaluate("self.registration.getNotifications().then(l => l.map(n => ({title: n.title, body: n.body, tag: n.tag, path: n.data && n.data.path})))")
            if got:
                return got
            p.wait_for_timeout(50)

    def click():
        w.evaluate("""() => self.registration.getNotifications().then(l => { l.forEach(n => self.dispatchEvent(new NotificationEvent('notificationclick', {notification: n}))); })""")
    m = nd.message({"title": "Pick settled", "body": "Hit.", "path": "/?#/picks", "tag": "r1", "kind": "results"})
    assert push(json.dumps(m)) == [{"title": "Pick settled", "body": "Hit.", "tag": "r1", "path": "/#/picks"}]
    click()
    p.wait_for_url(srv["base"] + "/#/picks")
    assert w.evaluate("self.registration.getNotifications().then(l => l.length)") == 0
    for bad in ("//evil.example/a", "https://evil.example/", "/\\\\evil.example", "javascript:alert(1)"):
        p.goto("/#/tools")
        push(json.dumps(dict(m, path=bad)))
        click()
        p.wait_for_url(srv["base"] + "/")
    assert push("not json")[0]["title"] == "Prop Grader"                            # something is always shown


def test_the_member_page_carries_it_under_the_sites_own_rules(chromium, srv, monkeypatch):  # noqa: F811
    monkeypatch.setenv("SCOUT_CSP", "1")
    monkeypatch.setenv("SCOUT_UI_V3", "1")
    ctx = chromium.new_context(base_url=srv["base"])
    ctx.grant_permissions(["notifications"])
    ctx.add_cookies([{"name": whop_auth.COOKIE, "value": "good-u1", "url": srv["base"]}])
    p = ctx.new_page()
    said = []
    p.on("console", lambda m: said.append(m.text) if "Content Security" in m.text else None)
    r = p.goto("/")
    assert "default-src" in r.headers["content-security-policy"]
    p.wait_for_function("window.scoutPush")
    assert p.evaluate("scoutPush.can()") == "web"
    assert p.evaluate("navigator.serviceWorker.register('/sw.js', {scope: '/'}).then(() => navigator.serviceWorker.ready).then(r => r.active.scriptURL)") == srv["base"] + "/sw.js"
    assert not [s for s in said if "worker" in s.lower() or "sw.js" in s]
    ctx.close()
