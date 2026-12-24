"""signin-1223 (owner 2026-12-23: "make sure the app stays logged in so people don't have to keep logging into their account"): a sign-in ended 7 days
after it was made however often the member came back, and propsgrader.com never knew a member at all (the cookie lives on the member address).
Real cookies and the real Handler; Whop is a stand-in, nothing leaves this computer. The browser part serves the member address as localhost
and propsgrader.com as 127.0.0.1 over TLS, because WebKit keeps a Secure cookie on https only."""
import shutil
import ssl
import subprocess
import threading
import time
from http.client import HTTPConnection
from http.server import ThreadingHTTPServer
from urllib.parse import quote

import pytest

import server
import whop_auth as w
from tests.test_upgrade_browser import env  # noqa: F401

DAY = 86400
MEMBER, BRAND = "cs2-scout.onrender.com", "propsgrader.com"
APP = "Mozilla/5.0 (iPhone; CPU iPhone OS 26_0 like Mac OS X) AppleWebKit/605.1.15 (KHTML, like Gecko) Mobile/15E148 PropGraderApp/1.0"
SAFARI = "Mozilla/5.0 (iPhone; CPU iPhone OS 26_0 like Mac OS X) AppleWebKit/605.1.15 (KHTML, like Gecko) Version/26.0 Mobile/15E148 Safari/604.1"
REAL = {n: getattr(w, n) for n in ("session", "cookie_valid", "enabled")}
LANDING = b"<html><title>for strangers</title></html>"


class Whop:
    """What Whop answers: a user's memberships, or nothing at all."""
    def __init__(self):
        self.paid, self.down, self.calls, self.hold = {"user_1"}, False, 0, None

    def get(self, url, params=None, headers=None, timeout=None):
        self.calls += 1
        if self.hold:
            self.hold()
        code = 503 if self.down else 200
        user = (params or {}).get("user_id")
        rows = [{"user_id": user, "plan_id": "plan_8d2GVuU7671mD", "status": "active"}] if user in self.paid else []

        class R:
            status_code, text = code, ""

            def json(self):
                return {"error": "down"} if code != 200 else {"data": rows, "has_access": False, "access_level": "no_access"}
        return R()


@pytest.fixture
def whop(monkeypatch):
    for k in ("SCOUT_STAY_SIGNED_IN", "SCOUT_FIND_SIGNIN", "LANDING_PUBLIC_URL"):
        monkeypatch.delenv(k, raising=False)
    for k, v in (("WHOP_CLIENT_ID", "app_x"), ("WHOP_API_KEY", "k"), ("SESSION_SECRET", "only-for-this-test")):
        monkeypatch.setenv(k, v)
    for n, v in (("_ACCESS_CACHE", {}), ("_UNCLEAR", {}), ("_CHECKING", {}), ("_ENDED", {}), ("_DOWN", {"until": 0.0})):
        monkeypatch.setattr(w, n, v)
    it = Whop()
    monkeypatch.setattr(w.requests, "get", it.get)
    return it


def cookie(user="user_1", ok=True, checked=3600, left=6 * DAY):
    """A cookie as the site signed it before this change: no id, 7 days from the sign-in."""
    now = int(time.time())
    return w._sign({"u": user, "n": "m", "ok": ok, "chk": now - checked, "exp": now + left})


# ---------------------------------------------------------------- the cookie itself
def test_an_old_cookie_is_extended_on_the_next_visit_and_then_every_visit(whop, monkeypatch):
    clock = [time.time()]
    monkeypatch.setattr(w.time, "time", lambda: clock[0])
    held = cookie(left=3600)                                    # one hour before the 7 days are over
    for _ in range(4):                                          # a member who comes back every 100 days
        s = w.session(held)
        assert s["ok"] is True
        held, age = s["renew"]
        assert 179 * DAY < age <= 180 * DAY and w._unsign(held)["exp"] - clock[0] == pytest.approx(180 * DAY, abs=2)
        clock[0] += 100 * DAY
    clock[0] += 81 * DAY                                        # away for longer than that: signed out
    assert w.session(held) is None and not w.cookie_valid(held)


def test_only_a_yes_moves_the_end(whop):
    old = cookie()
    end = w._unsign(old)["exp"]
    whop.paid.clear()
    s = w.session(old)                                          # the membership ended: out at the same check as ever
    assert s["ok"] is False and w._unsign(s["renew"][0])["exp"] == end and w._unsign(s["renew"][0])["ok"] is False
    assert w.session(cookie(checked=10))["ok"] is False         # and the other device at once, although its own check is fresh


def test_an_ended_membership_is_refused_as_fast_as_before(whop, monkeypatch):
    clock = [time.time()]
    monkeypatch.setattr(w.time, "time", lambda: clock[0])
    held = w.session(cookie())["renew"][0]
    whop.paid.clear()
    clock[0] += w.PAID_RECHECK_S + 1
    assert w.session(held)["ok"] is False


def test_whop_not_answering_signs_nobody_out(whop, monkeypatch):
    whop.down = True
    clock = [time.time()]
    monkeypatch.setattr(w.time, "time", lambda: clock[0])
    held = cookie(left=1800)
    first = w._unsign(held)
    for _ in range(12):                                         # five days without an answer, looked at twice a day
        s = w.session(held)
        assert s and s["ok"] is True
        held = s.get("renew", (held,))[0]
        clock[0] += 10 * 3600
    assert w._unsign(held)["chk"] == first["chk"]               # nothing was confirmed, so the next answer of Whop still counts
    whop.down, whop.paid = False, set()
    assert w.session(held)["ok"] is False
    whop.down = True
    assert "renew" not in w.session(cookie(user="user_9", ok=False, left=1800))      # somebody without a membership gets no more time


def test_a_sign_in_lasts_long_for_a_member_only(whop, monkeypatch):
    class R:
        status_code, text = 200, ""

        def __init__(self, d):
            self.d = d

        def json(self):
            return self.d
    monkeypatch.setattr(w.requests, "post", lambda *a, **k: R({"access_token": "t"}))
    real = whop.get
    for user, days in (("user_1", 180), ("user_none", 7)):
        monkeypatch.setattr(w.requests, "get", lambda url, **k: R({"sub": user, "preferred_username": "m"}) if url == w.USERINFO else real(url, **k))
        _, pkce = w.start_login()
        value, msg = w.finish_login("code", w._unsign(pkce)["s"], pkce)
        assert msg == ("ok" if days == 180 else "no_access") and w.sign_in_age(value) == pytest.approx(days * DAY, abs=3)


def test_the_switch_gives_back_the_seven_days(whop, monkeypatch):
    monkeypatch.setenv("SCOUT_STAY_SIGNED_IN", "0")
    old = cookie()
    new, age = w.session(old)["renew"]
    was = w._unsign(old)
    assert w._unsign(new) == {**was, "chk": w._unsign(new)["chk"]} and age <= 6 * DAY and w.member_days() == 7
    w.end_session(old)
    assert w.session(old)["ok"]


# ---------------------------------------------------------------- on the server
@pytest.fixture
def site(env, whop, monkeypatch):  # noqa: F811
    for n, f in REAL.items():
        monkeypatch.setattr(w, n, f)
    monkeypatch.setenv("SCOUT_UI_V3", "1")
    monkeypatch.setenv("SCOUT_SEO", "1")
    monkeypatch.setenv("PUBLIC_URL", "https://" + MEMBER)
    monkeypatch.setattr(server, "landing_v3_page", lambda: LANDING)
    port = int(env.url.rsplit(":", 1)[1].strip("/"))

    def ask(path, held=None, host=MEMBER, ua=SAFARI, note=None, method="GET", **headers):
        jar = "; ".join(f"{k}={v}" for k, v in ((w.COOKIE, held), (w.HOME_NOTE, note)) if v is not None)
        c = HTTPConnection("127.0.0.1", port, timeout=30)
        try:
            c.request(method, path, headers={"Host": host, "User-Agent": ua, **({"Cookie": jar} if jar else {}), **headers})
            r = c.getresponse()
            body = r.read()
            sent = {}
            for line in r.headers.get_all("Set-Cookie") or ():
                k, _, v = line.partition("=")
                sent[k] = v
            return type("A", (), {"status": r.status, "to": r.headers["Location"], "cache": r.headers["Cache-Control"], "sent": sent, "body": body, "headers": r.headers})
        finally:
            c.close()
    whop.ask = ask
    return whop


def attributes(line):
    value, *rest = [p.strip() for p in line.split(";")]
    return value, {k.lower(): v for k, _, v in (p.partition("=") for p in rest)}


@pytest.mark.parametrize("path", ["/", "/auth/me", "/api/upgrade/me", "/api/upgrade/state", "/api/upgrade/board?sport=cs2"])
def test_what_an_open_app_asks_for_carries_the_longer_cookie(site, path):
    a = site.ask(path, cookie(), ua=APP)
    assert a.status == 200, (path, a.status, a.body[:200])
    value, had = attributes(a.sent[w.COOKIE])
    # exactly what the iPhone app's Member.swift memberCookie() takes: its own host only (no Domain), path "/", HttpOnly, Secure, not run out
    assert set(had) == {"max-age", "path", "httponly", "secure", "samesite"} and had["path"] == "/" and had["samesite"] == "Lax"
    assert 179 * DAY < int(had["max-age"]) <= 180 * DAY
    assert w.COOKIE not in site.ask(path, value, ua=APP).sent                # one renewal, not one on every answer
    if a.headers["ETag"]:
        again = site.ask(path, cookie(), ua=APP, **{"If-None-Match": a.headers["ETag"]})
        assert again.status == 304 and w.COOKIE in again.sent                # an unchanged board renews it too


def test_no_cookie_travels_on_an_answer_others_can_get(site):
    a = site.ask("/upgrade.js", cookie())
    if a.status == 404:
        a = site.ask(next(iter(server.UPGRADE_ROUTES)), cookie())
    assert a.status == 200 and "public" in a.cache and not a.sent


def test_a_late_answer_does_not_sign_anybody_in_again(site):
    old, asked, go, late = cookie(), threading.Event(), threading.Event(), []
    site.hold = lambda: (asked.set(), go.wait(20))
    t = threading.Thread(target=lambda: late.append(site.ask("/api/upgrade/me", old)))
    t.start()
    assert asked.wait(20)                                       # this answer waits for Whop ...
    out = site.ask("/auth/logout", old)                         # ... while the member signs out
    assert (out.status, out.to) == (302, "/") and attributes(out.sent[w.COOKIE])[1]["max-age"] == "0"
    site.hold = None
    go.set()
    t.join(30)
    assert late and w.COOKIE not in late[0].sent
    # and a copy that was already on its way is worth nothing, renewed or not
    home = site.ask("/", old)
    assert home.body == LANDING and attributes(home.sent[w.COOKIE]) [1]["max-age"] == "0"
    assert not site.ask("/auth/me", old).sent and b'"signed_in": false' in site.ask("/auth/me", old).body
    assert b'"member": true' in site.ask("/auth/me", cookie(left=5 * DAY)).body       # the other phone stays signed in


def test_a_renewed_copy_ends_with_the_sign_out_too(site):
    old = cookie()
    new = attributes(site.ask("/auth/me", old).sent[w.COOKIE])[0]
    site.ask("/auth/logout", new)
    assert w.session(old) is None and w.session(new) is None and w.cookie_user(new) is None and not w.cookie_refused(new)


# ---------------------------------------------------------------- the two addresses
def test_signed_in_already_means_no_second_whop_sign_in(site, monkeypatch):
    monkeypatch.setattr(w, "start_login", lambda: ("https://whop.invalid/oauth", "pkce"))
    first = site.ask("/auth/login?next=" + quote("/#/board", safe=""), host=BRAND)
    assert first.to.startswith(f"https://{MEMBER}/auth/login?next=") and set(first.sent) == {w.HOME_NOTE}
    path = first.to.split(MEMBER, 1)[1]
    a = site.ask(path, cookie())
    assert (a.status, a.to) == (302, "/#/board") and w.COOKIE in a.sent
    assert site.ask("/auth/login?next=https://evil.example", cookie()).to == "/"
    for held in (None, cookie("user_none", ok=False), "x.y"):    # a stranger, "Check again", a forged cookie: through Whop
        assert site.ask(path, held).to == "https://whop.invalid/oauth"


def test_propsgrader_brings_a_member_to_the_board(site):
    """The app opens propsgrader.com when it finds no sign-in; a browser gets there by typing it."""
    home = f"https://{MEMBER}/auth/home"
    assert site.ask("/", host=BRAND, ua=APP).to == home
    assert site.ask("/", host=BRAND, note="1").to == home
    q = "/?sport=nba&player=A&stat=Points"
    a = site.ask(q, host=BRAND, note="1")
    assert a.to == home + "?next=" + quote(q, safe="")
    assert site.ask(a.to.split(MEMBER, 1)[1], cookie()).to == q  # signed in there: the board, at the same line
    # not signed in: back to the page of before, which does not send them round again
    back = site.ask("/auth/home", ua=APP)
    assert back.to == f"https://{BRAND}/auth/home"
    end = site.ask("/auth/home", host=BRAND, ua=APP, note="2")
    note, had = attributes(end.sent[w.HOME_NOTE])
    assert (end.to, note) == ("/", "0") and int(had["max-age"]) <= 600 and "httponly" in had and "secure" in had
    assert site.ask("/", host=BRAND, ua=APP, note="0").status == 200


def test_the_app_opened_again_minutes_after_the_sign_in_finds_its_member(site):
    """The app signs in through the phone's own window, so propsgrader.com keeps saying "looked, nobody there": ten minutes of that was a member
    standing before the page for strangers. In the app the note only has to stop a second round trip."""
    end = site.ask("/auth/home", host=BRAND, ua=APP, note="2")
    note, had = attributes(end.sent[w.HOME_NOTE])
    assert note == "0" and int(had["max-age"]) <= 15
    note, had = attributes(site.ask("/auth/home", host=BRAND, note="2").sent[w.HOME_NOTE])
    assert note == "0" and int(had["max-age"]) == 600           # a browser: as it was
    was = server.STATS.get("app_home_found", 0), server.STATS.get("app_home_out", 0)
    assert site.ask("/auth/home", cookie(), ua=APP).to == "/"
    assert site.ask("/auth/home", ua=APP).to == f"https://{BRAND}/auth/home"
    assert (server.STATS["app_home_found"], server.STATS["app_home_out"]) == (was[0] + 1, was[1] + 1)


@pytest.mark.parametrize("kind", ["visitor", "crawler", "head", "failed", "member address", "off", "no address", "strange host"])
def test_everybody_else_gets_the_page_at_once(site, monkeypatch, kind):
    how = {"path": "/", "host": BRAND, "ua": SAFARI}
    how.update({"crawler": {"ua": "Googlebot/2.1"}, "head": {"method": "HEAD", "ua": APP}, "failed": {"path": "/?signin_error=whop", "ua": APP},
                "member address": {"host": MEMBER, "ua": APP}, "off": {"ua": APP, "note": "1"}, "no address": {"ua": APP},
                "strange host": {"host": "evil.example", "ua": APP, "note": "1"}}.get(kind, {}))
    if kind == "off":
        monkeypatch.setenv("SCOUT_FIND_SIGNIN", "0")
    if kind == "no address":
        monkeypatch.delenv("PUBLIC_URL")
    a = site.ask(**how)
    assert a.status == 200 and not a.sent, kind


@pytest.mark.parametrize("start", ["/", "/?sport=nba"])
@pytest.mark.parametrize("keeps", [True, False])
def test_nobody_is_sent_round_for_ever(site, start, keeps):
    """An app that keeps no cookies went / -> /auth/home -> /auth/home -> / without an end (check of Dec 24)."""
    host, path, note, went = BRAND, start, None, []
    for _ in range(8):
        a = site.ask(path, host=host, ua=APP, note=note if host == BRAND else None)
        if keeps and host == BRAND and w.HOME_NOTE in a.sent:
            note = attributes(a.sent[w.HOME_NOTE])[0]
        if a.status == 200:
            break
        went.append(a.to)
        if a.to.startswith("https://"):
            host, _, path = a.to[8:].partition("/")
            path = "/" + path
        else:
            path = a.to
    assert a.status == 200 and len(went) == 3 and host == BRAND, went
    assert path == (start if keeps else start + ("&" if "?" in start else "?") + "home=asked")


def test_the_step_between_the_addresses_goes_nowhere_else(site):
    for bad in ("https://evil.example", "//evil.example", "/admin", "/api/upgrade/me", "/?token=x"):
        for host in (MEMBER, BRAND):
            for held in (None, cookie()):
                to = site.ask("/auth/home?next=" + quote(bad, safe=""), held, host=host, note="2").to
                assert to in ("/", f"https://{BRAND}/auth/home"), (bad, host, to)


# ---------------------------------------------------------------- a real browser, closed and opened again
@pytest.fixture
def tls(site, tmp_path, monkeypatch):
    tool = shutil.which("openssl")
    if not tool:
        pytest.skip("no openssl to make a certificate")
    pem = tmp_path / "local.pem"
    subprocess.run([tool, "req", "-x509", "-newkey", "rsa:2048", "-nodes", "-keyout", str(pem), "-out", str(tmp_path / "c.pem"), "-days", "2",
                    "-subj", "/CN=localhost"], check=True, capture_output=True)
    ctx = ssl.SSLContext(ssl.PROTOCOL_TLS_SERVER)
    ctx.load_cert_chain(tmp_path / "c.pem", pem)
    httpd = ThreadingHTTPServer(("127.0.0.1", 0), server.Handler)
    httpd.daemon_threads = True
    httpd.socket = ctx.wrap_socket(httpd.socket, server_side=True, do_handshake_on_connect=False)
    port = httpd.server_address[1]
    monkeypatch.setenv("PUBLIC_URL", f"https://localhost:{port}")
    monkeypatch.setenv("LANDING_PUBLIC_URL", f"https://127.0.0.1:{port}")
    threading.Thread(target=httpd.serve_forever, daemon=True).start()
    site.member, site.brand = f"https://localhost:{port}/", f"https://127.0.0.1:{port}/"
    yield site
    httpd.shutdown()
    httpd.server_close()


@pytest.mark.parametrize("engine", ["webkit", "chromium"])
def test_a_browser_keeps_the_sign_in_over_a_restart(tls, tmp_path, engine):
    api = pytest.importorskip("playwright.sync_api")
    with api.sync_playwright() as pw:
        def opened():
            c = getattr(pw, engine).launch_persistent_context(str(tmp_path / "profile"), user_agent=APP, viewport={"width": 402, "height": 778},
                                                              ignore_https_errors=True)
            c.set_default_timeout(30000)
            c.route(lambda u: not u.startswith((tls.member, tls.brand)), lambda r: r.abort())
            return c

        def held(c):
            return next((k for k in c.cookies(tls.member) if k["name"] == w.COOKIE), None)
        try:
            c = opened()
        except Exception as e:                                  # noqa: BLE001
            pytest.skip(f"{engine} is not installed here: {type(e).__name__}")
        old = cookie(left=3600)
        c.add_cookies([{"name": w.COOKIE, "value": old, "url": tls.member, "httpOnly": True, "secure": True, "sameSite": "Lax",
                        "expires": time.time() + 3600}])
        p = c.new_page()
        p.goto(tls.brand + "#/board", wait_until="commit")      # the app opens at the address that knows nobody
        p.wait_for_url(tls.member + "**")
        p.wait_for_load_state("domcontentloaded")
        got = held(c)
        assert got["value"] != old and got["httpOnly"] and got["secure"] and got["domain"] == "localhost"
        assert got["expires"] - time.time() > 179 * DAY and "#/board" in p.url
        c.close()

        c = opened()                                            # the app was closed; the phone starts it again
        assert held(c)["value"] == got["value"]
        p = c.new_page()
        p.goto(tls.brand, wait_until="commit")
        p.wait_for_url(tls.member + "**")
        assert p.evaluate("fetch('/auth/me').then(r => r.json()).then(d => d.member)") is True
        p.goto(tls.member + "auth/logout", wait_until="commit")
        assert held(c) is None
        p.goto(tls.brand, wait_until="domcontentloaded")        # signed out: the first page, at its own address, without going in circles
        assert p.url == tls.brand
        c.close()
