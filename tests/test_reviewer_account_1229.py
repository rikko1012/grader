"""Local provider fixtures only. No personal accounts or outbound requests."""
import hashlib
import io
import json
import re
from collections import OrderedDict, deque
from email.message import Message
from http.cookies import SimpleCookie
from types import SimpleNamespace
from urllib.parse import urlencode

import pytest

import account_delete
import reviewer_account as demo
import smoke_ns
import whop_auth as auth


SITE = "https://demo.example.invalid"
TEST_INPUT = "test fixture only"
SALT = bytes(range(16))


@pytest.fixture(scope="module")
def fixture_config():
    return {"version": 1, "username": "play-review", "salt": SALT.hex(),
            "verifier": hashlib.pbkdf2_hmac("sha256", TEST_INPUT.encode(), SALT, 600000).hex()}


@pytest.fixture(autouse=True)
def isolated(monkeypatch, tmp_path, fixture_config):
    config = tmp_path / "test-verifier.json"
    config.write_text(json.dumps(fixture_config))
    monkeypatch.setattr(demo, "CONFIG", config)
    monkeypatch.setenv("SCOUT_REVIEWER_ACCOUNT", "1")
    monkeypatch.setenv("PUBLIC_URL", SITE)
    monkeypatch.setenv("SESSION_SECRET", "disconnected-test-session")
    monkeypatch.setenv("SCOUT_STAY_SIGNED_IN", "1")
    monkeypatch.setattr(auth, "enabled", lambda: True)
    monkeypatch.setattr(demo, "_FORMS", OrderedDict())
    monkeypatch.setattr(demo, "_GRANTS", {})
    monkeypatch.setattr(demo, "_REVISION", None)
    monkeypatch.setattr(demo, "_TRIES", deque())
    monkeypatch.setattr(account_delete, "was_deleted", lambda user: False)
    monkeypatch.setattr(auth, "account_gone", lambda *a: False)
    monkeypatch.setattr(auth.requests, "get", lambda *a, **kw: pytest.fail("unexpected GET"))
    monkeypatch.setattr(auth.requests, "post", lambda *a, **kw: pytest.fail("unexpected POST"))
    clock = SimpleNamespace(now=1800000000)
    monkeypatch.setattr(demo, "time", SimpleNamespace(time=lambda: clock.now, monotonic=lambda: clock.now))
    return clock


class Request:
    def __init__(self, path=demo.PATH, cookies=None, *, data=None, origin=SITE, headers=None, flags=None):
        self.path = path
        self.headers = Message()
        self.headers["Host"] = SITE[8:]
        self.headers["User-Agent"] = "PropGraderApp/1.0 PropGraderAndroid/1.1"
        self.cookies = dict(cookies or {})
        self.sent = []
        self.flags = set(flags or ())
        if data is not None:
            if origin:
                self.headers["Origin"] = origin
            body = data if isinstance(data, bytes) else urlencode(data).encode()
            self.headers["Content-Type"] = "application/x-www-form-urlencoded"
            self.headers["Content-Length"] = str(len(body))
            self.n, self.rfile = len(body), io.BytesIO(body)
        for k, v in (headers or {}).items():
            if k in self.headers:
                del self.headers[k]
            self.headers[k] = v

    def run(self):
        if hasattr(self, "n"):
            demo.handle_post(self, self.n)
        else:
            demo.handle_get(self)
        for value in self.sent:
            for k, v in SimpleCookie(value).items():
                self.cookies[k] = v.value
        return self

    def cookie(self, name):
        return self.cookies.get(name)

    def client_ip(self):
        return "192.0.2.16"

    def authed(self, value):
        return "admin" in self.flags

    def load_test(self):
        return "load" in self.flags

    def send(self, code, body, ctype, headers):
        self.code, self.text, self.reply = code, body.decode(), headers
        if "Set-Cookie" in headers:
            self.sent.append(headers["Set-Cookie"])

    def redirect(self, target, cookies):
        self.code, self.target, self.sent = 302, target, cookies

    def fields(self):
        csrf = re.search(r'name="csrf" value="([^"]+)"', self.text).group(1)
        return {"csrf": csrf, "username": "play-review", "password": TEST_INPUT}

    def submit(self, **changes):
        return Request(self.path, self.cookies, data={**self.fields(), **changes}).run()


def login():
    result = Request().run().submit()
    assert result.code == 302 and result.target == "/#/board"
    return result


def test_form_is_branded_private_and_does_not_disclose_provisioning(fixture_config):
    form = Request().run()
    assert form.code == 200 and 'id="pg-demo"' in form.text
    assert 'method="post" action="/account/demo"' in form.text and 'type="password"' in form.text
    assert 'href="/__pg_android/return"' in form.text
    assert "Prop Grader" in form.text and "Demo sign-in" in form.text
    assert "private, no-store" in form.reply["Cache-Control"]
    assert "form-action 'self'" in form.reply["Content-Security-Policy"]
    assert "frame-ancestors 'none'" in form.reply["Content-Security-Policy"]
    assert "<script" not in form.text and "https://" not in form.text
    assert list(form.cookies) == [demo.INSTALL]
    assert "HttpOnly" in form.sent[0] and "Secure" in form.sent[0] and "Domain=" not in form.sent[0]
    for word in [TEST_INPUT, fixture_config["salt"], fixture_config["username"], fixture_config["verifier"]]:
        assert word not in form.text + str(form.sent)
    assert not auth.cookie_valid(form.cookie(demo.INSTALL))


def test_success_is_a_member_only_and_does_not_call_whop():
    signed = login()
    value = signed.cookie(auth.COOKIE)
    assert demo.is_cookie(value) and demo.matches_install(value, signed.cookie(demo.INSTALL))
    assert "HttpOnly" in signed.sent[0] and "Secure" in signed.sent[0] and "SameSite=Lax" in signed.sent[0]
    assert "Domain" not in signed.sent[0]
    user = auth.cookie_user(value)
    assert demo.is_user(user) and auth.cookie_valid(value) and not auth.cookie_refused(value)
    assert auth.session(value) == {"user": user, "name": "Prop Grader Demo", "ok": True,
                                   "billing_provider": "demo", "reviewer": True}
    assert auth.signed_in_at(value) > 0
    assert not auth.has_access(user) and not auth.plan_access(user)
    assert auth.checkout_status(value, user) is None and auth.ask_now(user) is None
    assert not auth.session(value[5:]) and not auth.cookie_valid(value[5:])
    assert not auth.session("apple." + value[5:])
    assert not auth.session("demo." + auth._sign({"u": user, "ok": True, "exp": 2100000000}))
    assert not auth.session(auth._sign({"u": user, "ok": True, "exp": 2100000000}))


@pytest.mark.parametrize("foreign", ["user_abc", "apple_123", "demo_", "demo_" + "A"*32, "demo_" + "1"*33, None, 1])
def test_non_demo_ids(foreign):
    assert not demo.is_user(foreign)


def test_distinct_installations_and_reauthentication():
    a, b = login(), login()
    va, vb = a.cookie(auth.COOKIE), b.cookie(auth.COOKIE)
    ua, ub = auth.cookie_user(va), auth.cookie_user(vb)
    assert ua != ub and not demo.matches_install(va, b.cookie(demo.INSTALL))
    assert Request(cookies=a.cookies).run().code == 409
    assert Request(demo.REAUTH, {**b.cookies, auth.COOKIE: va}).run().code == 409
    confirm = Request(demo.REAUTH, a.cookies).run()
    assert 'href="/?account=delete"' in confirm.text
    out = confirm.submit()
    assert out.code == 302 and out.target == "/?account=delete"
    assert auth.cookie_user(out.cookie(auth.COOKIE)) == ua
    assert not auth.cookie_valid(va) and auth.cookie_user(vb) == ub
    auth.end_session(va)
    assert auth.cookie_user(out.cookie(auth.COOKIE)) == ua


def test_signed_out_installation_alone_is_not_authorization():
    a = login()
    value = a.cookie(auth.COOKIE)
    user = auth.cookie_user(value)
    auth.end_session(value)
    assert auth.session_ended(value) and not auth.session(value)
    form = Request(cookies={demo.INSTALL: a.cookie(demo.INSTALL)}).run()
    assert not form.cookie(auth.COOKIE)
    assert auth.cookie_user(form.submit().cookie(auth.COOKIE)) == user
    assert not auth.cookie_valid(value)
    assert "Max-Age=0" in demo.forget_install()


def test_renewal_is_bounded_and_logout_revokes_all_copies(isolated):
    a = login()
    value = a.cookie(auth.COOKIE)
    start = isolated.now
    isolated.now += demo.SESSION_S//2+1
    renewed, duration = auth.session(value)["renew"]
    assert duration == demo.SESSION_S and auth.signed_in_at(renewed) == start
    assert auth.cookie_user(renewed) == auth.cookie_user(value)
    auth.end_session(value)
    assert auth.session_ended(renewed) and not auth.cookie_user(renewed)
    assert auth.cookie_refused(renewed) and not auth.cookie_valid(value)


def test_absolute_expiry_is_exact(isolated):
    value = login().cookie(auth.COOKIE)
    start = isolated.now
    for i in range(20):
        s = auth.session(value)
        assert s and s["ok"]
        value = s.get("renew", (value,))[0]
        assert demo.content(value)["exp"] <= start+demo.MAX_S
        if demo.content(value)["exp"] == start+demo.MAX_S:
            break
        isolated.now += demo.SESSION_S//2+2
    isolated.now = start+demo.MAX_S-1
    assert "renew" not in auth.session(value)
    isolated.now += 1
    assert auth.session(value) is None and auth.session_ended(value)


@pytest.mark.parametrize("reason", ["restart", "disabled", "rotated", "invalid", "gone", "unclear", "auth-off"])
def test_revocation_and_account_status(reason, fixture_config, monkeypatch):
    value = login().cookie(auth.COOKIE)
    if reason == "restart":
        demo._GRANTS.clear()
    elif reason == "disabled":
        monkeypatch.setenv("SCOUT_REVIEWER_ACCOUNT", "0")
    elif reason == "rotated":
        demo.CONFIG.write_text(json.dumps({**fixture_config, "salt": "a"*32}))
    elif reason == "invalid":
        demo.CONFIG.write_text("{")
    elif reason == "auth-off":
        monkeypatch.setattr(auth, "enabled", lambda: False)
    else:
        monkeypatch.setattr(account_delete, "was_deleted", lambda u: True if reason == "gone" else None)
    assert auth.cookie_user(value) is None and not auth.cookie_valid(value)
    assert auth.session(value) is None and auth.session_ended(value)


@pytest.mark.parametrize("foreign", ["apple.opaque", "play.opaque", "regular.member", "other"])
def test_no_account_overwrite(foreign):
    form = Request().run()
    jar = {**form.cookies, auth.COOKIE: foreign}
    for page in (Request(cookies=jar).run(), Request(cookies=jar, data=form.fields()).run(),
                 Request(demo.REAUTH, jar).run()):
        assert page.code == 409 and not page.sent and "<form" not in page.text
        assert page.cookie(auth.COOKIE) == foreign


@pytest.mark.parametrize("flag", ["load", "admin", "smoke"])
def test_no_privileged_context(flag, monkeypatch):
    monkeypatch.setattr(smoke_ns, "active", lambda: flag == "smoke")
    assert Request(flags=[flag]).run().code == 403
    assert Request(flags=[flag], data={}).run().code == 403


@pytest.mark.parametrize("origin", [None, "null", SITE+".evil", "http://demo.example.invalid", "https://appassets.androidplatform.net"])
def test_same_origin_post_required(origin):
    form = Request().run()
    page = Request(cookies=form.cookies, data=form.fields(), origin=origin).run()
    assert page.code == 403 and not page.sent


@pytest.mark.parametrize("headers", [{"Host":"unrelated.invalid"}, {"X-Forwarded-Proto":"http"},
                                   {"X-Admin-Token":"anything"}, {"Sec-Fetch-Site":"cross-site"}])
def test_web_context(headers):
    form = Request().run()
    assert Request(cookies=form.cookies, data=form.fields(), headers=headers).run().code == 403


def test_csrf_is_bound_to_installation_session_path_and_time(isolated):
    a, b = Request().run(), Request().run()
    assert Request(cookies=a.cookies, data=b.fields()).run().code == 403
    assert b.submit().code == 403
    assert Request(demo.REAUTH, a.cookies, data=a.fields()).run().code == 409
    assert Request(data=a.fields()).run().code == 403
    assert Request(cookies={demo.INSTALL: "tampered"}, data=a.fields()).run().code == 403
    isolated.now += demo.FORM_S
    denied = a.submit()
    assert denied.code == 403 and "expired" in denied.text and denied.fields() != a.fields()


@pytest.mark.parametrize("headers", [{"Content-Type":"text/plain"},{"Transfer-Encoding":"chunked"},{"Content-Length":"0"}])
def test_bad_post_framing(headers):
    form = Request().run()
    bad = Request(cookies=form.cookies, data=form.fields(), headers=headers).run()
    assert bad.code == 400 and bad.close_connection and auth.COOKIE not in bad.cookies


def test_failed_credentials_are_generic_and_recoverable():
    form = Request().run()
    invalid = form.submit(username="fixture-unknown")
    assert invalid.code == 401 and auth.COOKIE not in invalid.cookies
    assert "fixture-unknown" not in invalid.text and TEST_INPUT not in invalid.text
    assert form.submit().code == 403
    wrong = invalid.submit(password="wrong")
    assert wrong.code == 401 and wrong.fields() != invalid.fields()
    assert wrong.submit().code == 302
    assert wrong.submit().code == 403


def test_unknown_or_duplicate_fields_refused_and_no_external_redirect():
    form = Request().run()
    fields = form.fields()
    assert form.submit(next="https://example.invalid").code == 400
    assert Request(cookies=form.cookies, data=list(fields.items())+[("password","wrong")]).run().code == 400
    assert Request(cookies=form.cookies, data=b"x"*2048).run().code == 400
    assert Request(demo.PATH+"?next=https://example.invalid").run().code == 403


def test_throttle_still_shows_a_retry_form(isolated, monkeypatch):
    monkeypatch.setattr(demo, "_check", lambda *args: False)
    page = Request().run()
    for _ in range(6):
        page = page.submit()
        assert page.code == 401
    page = page.submit()
    assert page.code == 429 and page.reply["Retry-After"] == "60" and page.fields()
    isolated.now += 60
    assert page.submit().code == 401


@pytest.mark.parametrize("change", [{"version":2},{"version":True},{"verifier":"wrong"},{"salt":"wrong"},
                                   {"username":"owner"},{"extra":"invalid"}])
def test_absent_or_invalid_config_cannot_issue_a_form(fixture_config, change):
    demo.CONFIG.write_text(json.dumps({**fixture_config, **change}))
    assert not demo.enabled() and Request().run().code == 503 and not Request().run().sent
    demo.CONFIG.unlink()
    assert not demo.enabled() and Request().run().code == 503


def test_rolling_back_does_not_revive_old_sessions_or_forms(monkeypatch):
    a, b = login(), login()
    form = Request().run()
    monkeypatch.setenv("SCOUT_REVIEWER_ACCOUNT", "off")
    assert not demo.enabled()
    monkeypatch.setenv("SCOUT_REVIEWER_ACCOUNT", "1")
    assert demo.enabled() and not auth.session(a.cookie(auth.COOKIE)) and not auth.session(b.cookie(auth.COOKIE))
    assert form.submit().code == 403


def test_valid_signins_share_an_ip_without_penalty(monkeypatch):
    monkeypatch.setattr(demo, "_check", lambda name, password, settings: password == TEST_INPUT)
    for _ in range(8):
        login()
    page = Request().run()
    for _ in range(6):
        page = page.submit(password="wrong")
        assert page.code == 401
    assert page.submit().code == 429


def test_no_expensive_work_while_busy(monkeypatch):
    monkeypatch.setattr(demo, "_check", lambda *a: pytest.fail("second credential check"))
    with demo._CPU:
        page = Request().run().submit()
    assert page.code == 429 and not demo._TRIES


def test_logout_during_renewed_identity_check_refuses_the_new_cookie(monkeypatch):
    a = login()
    form = Request(demo.REAUTH, a.cookies).run()
    def pause(*args):
        auth.end_session(a.cookie(auth.COOKIE))
        return True
    monkeypatch.setattr(demo, "_check", pause)
    result = form.submit()
    assert result.code == 409 and not result.sent and not auth.session(a.cookie(auth.COOKIE))


def test_verifier_change_during_signin_never_issues_access(monkeypatch):
    def pause(*args):
        monkeypatch.setenv("SCOUT_REVIEWER_ACCOUNT", "off")
        return True
    monkeypatch.setattr(demo, "_check", pause)
    result = Request().run().submit()
    assert result.code == 409 and not result.sent and not demo._GRANTS


def test_stolen_or_expired_claims_do_not_open_with_unrelated_install(isolated):
    a, b = login(), login()
    value = a.cookie(auth.COOKIE)
    assert not demo.matches_install(value, b.cookie(demo.INSTALL))
    assert not demo.matches_install(value, None)
    assert not demo.matches_install(value, a.cookie(demo.INSTALL) + ".")
    isolated.now += demo.SESSION_S
    assert not auth.cookie_valid(value)
    isolated.now += demo.INSTALL_S
    assert not demo.matches_install(value, a.cookie(demo.INSTALL))


def test_tampering_with_either_signed_envelope_fails():
    page = login()
    value, install = page.cookie(auth.COOKIE), page.cookie(demo.INSTALL)
    assert not auth.session(value+".") and not auth.session("demo."+install)
    assert not auth.session("demo."+value) and not demo.matches_install(install, value)
    assert not auth.cookie_valid(value.removeprefix("demo."))
    assert not auth.session("demo." + auth._sign({"review_session": {"u":"user_real"}}))
    assert not auth.session("demo." + auth._sign({"review_session": {"u":auth.cookie_user(value)}}))
