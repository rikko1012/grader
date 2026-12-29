"""Real loopback HTTP, temporary member storage and synthetic credentials. No store calls."""
from collections import OrderedDict, deque
import hashlib
from http.cookies import SimpleCookie
import json
import re
import secrets
import time
from types import SimpleNamespace
from urllib.parse import urlencode

import pytest

import account_delete as deletion
import apple_purchase
import reviewer_account as demo
import reviews
import server
import whop_auth as auth
import workspace_api as api
from tests.test_account_delete_1224 import A, ask, cookie, site, whop  # noqa: F401
from tests.workspace_fixture import Fixture


HOST = "android.example.invalid"
ORIGIN = "https://" + HOST
UA = "Mozilla/5.0 (Linux; Android 15; wv) AppleWebKit/537.36 PropGraderApp/1.0 PropGraderAndroid/1.1"
ME = server.UPGRADE_API + "me"
STATE = server.UPGRADE_API + "state"


@pytest.fixture(scope="module")
def credentials():
    password = secrets.token_urlsafe(32)
    salt = secrets.token_bytes(16)
    document = {"version": 1, "username": "play-review", "salt": salt.hex(),
                "verifier": hashlib.pbkdf2_hmac("sha256", password.encode(), salt, 600000).hex()}
    return password, document


@pytest.fixture
def service(site, credentials, monkeypatch, tmp_path):  # noqa: F811
    path = tmp_path / "review-configuration.json"
    password, document = credentials
    path.write_text(json.dumps(document))
    monkeypatch.setattr(demo, "CONFIG", path)
    monkeypatch.setattr(demo, "_GRANTS", {})
    monkeypatch.setattr(demo, "_FORMS", OrderedDict())
    monkeypatch.setattr(demo, "_TRIES", deque())
    monkeypatch.setattr(demo, "_REVISION", None)
    monkeypatch.setattr(deletion, "_HITS", {})
    for name in ("SCOUT_REVIEWER_ACCOUNT", "SCOUT_UPGRADE", "SCOUT_WORKSPACE_PREVIEW", "SCOUT_STAY_SIGNED_IN"):
        monkeypatch.setenv(name, "1")
    for name in ("SCOUT_NOTIFY", "SCOUT_GENIE_AI"):
        monkeypatch.setenv(name, "0")
    for sport in api.NEW_SPORTS:
        monkeypatch.delenv("SCOUT_NEWSPORT_MEMBER_" + sport.upper(), raising=False)
    monkeypatch.setenv("PUBLIC_URL", ORIGIN)
    monkeypatch.setenv("SPORTS_UI_ALLOW", "")
    monkeypatch.setattr(server, "lol_public", lambda: False)
    clock = SimpleNamespace(now=int(time.time()))
    monkeypatch.setattr(demo, "time", SimpleNamespace(time=lambda: clock.now, monotonic=time.monotonic))
    # The provided site uses only a temporary CS2_DATA_DIR and a loopback server.
    # Reject real HTTP clients in addition to the existing stub membership provider.
    outgoing = []

    def refuse(*args, **kwargs):
        outgoing.append(True)
        raise RuntimeError("external request in local fixture")

    monkeypatch.setattr(auth.requests.sessions.Session, "request", refuse)
    monkeypatch.setattr(deletion.urllib.request, "urlopen", refuse)
    yield SimpleNamespace(site=site, password=password, clock=clock)
    assert not outgoing and site.whop.calls == 0


def request(env, path, jar=None, *, body=None, form=None, **changes):
    headers = {"Host": HOST, "User_Agent": UA, "X_Forwarded_Proto": "https", "Sec_Fetch_Site": "same-origin",
               "Cookie": "; ".join(k + "=" + v for k, v in (jar or {}).items()), "Origin": ORIGIN}
    if form is not None:
        headers["Content_Type"] = "application/x-www-form-urlencoded"
        body = urlencode(form)
    headers.update(changes)
    response = ask(env.site, "POST" if body is not None else "GET", path, body=body, **headers)
    after = dict(jar or {})
    for line in response.cookies:
        for name, part in SimpleCookie(line).items():
            if part["max-age"] == "0":
                after.pop(name, None)
            else:
                after[name] = part.value
    response.jar = after
    return response


def fields(env, form):
    token = re.search(r'name="csrf" value="([^"]+)"', form.text)
    assert token and 'id="pg-demo"' in form.text
    return {"username": "play-review", "password": env.password, "csrf": token.group(1)}


def login(env, jar=None, reauth=False):
    path = demo.REAUTH if reauth else demo.PATH
    form = request(env, path, jar, Origin=None)
    assert form.code == 200 and demo.INSTALL in form.jar
    assert "no-store" in form.headers["Cache-Control"] and "frame-ancestors 'none'" in form.headers["Content-Security-Policy"]
    assert env.password not in form.text and 'action="' + path + '"' in form.text
    signed = request(env, path, form.jar, form=fields(env, form))
    assert signed.code == 302 and signed.headers["Location"] == (deletion.PAGE if reauth else "/#/board")
    assert "no-store" in signed.headers["Cache-Control"]
    assert demo.matches_install(signed.jar[auth.COOKIE], signed.jar[demo.INSTALL])
    assert all("HttpOnly" in line and "Secure" in line and "Domain=" not in line
               for line in signed.cookies if line.startswith((auth.COOKIE + "=", demo.INSTALL + "=")))
    return signed.jar


def member(env, jar):
    who = request(env, ME, jar)
    assert who.code == 200 and who.json["sports"]["cs2"]
    assert who.json["owner"] is False and who.json["scratch"] is False
    return who.json["member"]


def test_form_denies_bad_password_cross_origin_post_replay_and_admin(service):
    first = request(service, demo.PATH, Origin=None, Sec_Fetch_Site="cross-site")
    assert first.code == 200 and auth.COOKIE not in first.jar
    assert 'href="/__pg_android/return"' in first.text
    assert request(service, demo.PATH, X_Admin_Token=server.ADMIN_TOKEN).code == 403
    data = fields(service, first)
    attack = request(service, demo.PATH, first.jar, form=data, Origin="https://unrelated.invalid")
    assert attack.code == 403 and auth.COOKIE not in attack.jar
    invalid = request(service, demo.PATH, first.jar, form={**data, "password": "incorrect-fixture"})
    assert invalid.code == 401 and auth.COOKIE not in invalid.jar
    assert "incorrect-fixture" not in invalid.text
    replay = request(service, demo.PATH, first.jar, form=data)
    assert replay.code == 403 and auth.COOKIE not in replay.jar
    retry = request(service, demo.PATH, invalid.jar, form=fields(service, invalid))
    assert retry.code == 302 and member(service, retry.jar)


def test_demo_me_available_on_member_and_preview_paths(service, monkeypatch, tmp_path):
    monkeypatch.setenv("SCOUT_UI_V3", "1")
    monkeypatch.setenv("SCOUT_CLASSIC_BOARD", "0")
    monkeypatch.setattr(server, "PP_OPEN_LINK", True)
    for name in ("_RESULTS", "_INFLIGHT", "_ENC_LOCKS", "BOARD"):
        monkeypatch.setattr(server, name, {})
    monkeypatch.setattr(server, "_RES_BYTES", [0, 0.0])
    board = Fixture(tmp_path)
    board.install(monkeypatch.setattr)
    jar = login(service)
    uid = auth.cookie_user(jar[auth.COOKIE])
    assert demo.is_user(uid)
    profile = request(service, "/auth/me", jar)
    assert profile.code == 200 and profile.json["signed_in"] and profile.json["member"]
    assert profile.json["name"] == "Prop Grader Demo"
    assert profile.json["reviewer"] is True and profile.json["billing"] == "demo"
    assert not profile.json["plans"] and not {"upgrade","join","join_pay"}.intersection(profile.json)
    assert not profile.json.get("pp_open_link")
    assert uid not in profile.text and service.password not in profile.text
    home = request(service, "/", jar)
    assert home.code == 200 and "/upgrade/" in home.text and 'id="tour"' not in home.text
    assert service.password not in home.text and jar[auth.COOKIE] not in home.text
    expected = api.member_key("whop:" + uid)
    assert member(service, jar) == expected
    for prefix in (server.UPGRADE_API, server.WORKSPACE_API):
        me = request(service, prefix + "me", jar)
        assert me.code == 200 and me.json["member"] == expected
        assert me.json["features"]["community_read_only"] is True
        assert not me.json["features"].get("reviews") and not me.json["features"]["background_alerts"]
        assert not me.json["features"].get("book_links")
    # Research survives the mobile restrictions, including an actual fixture grade.
    lines = request(service, server.UPGRADE_API + "board?sport=cs2", jar)
    assert lines.code == 200
    assert any(r["player"]["name"] == "vargo" and r["scout"].get("grade") for r in lines.json["records"])
    assert board.grades == 0
    for handoff in ("/auth/me", ME):
        plain = request(service, handoff, jar, User_Agent="desktop")
        assert plain.code == 200
        assert not plain.json.get("pp_open_link") and not plain.json.get("features", {}).get("book_links")
    assert request(service, "/admin", jar).code in (403, 404)


def test_missing_or_swapped_install_never_opens_the_member_or_deletion(service):
    a, b = login(service), login(service)
    assert member(service, a) != member(service, b)
    for broken in ({auth.COOKIE: a[auth.COOKIE]}, {demo.INSTALL: a[demo.INSTALL]},
                   {**a, demo.INSTALL: b[demo.INSTALL]}, {**a, auth.COOKIE: a[auth.COOKIE] + "."}):
        who = request(service, "/auth/me", broken)
        assert who.code in (401, 403) or not who.json["member"] and not who.json["signed_in"]
        assert request(service, ME, broken).code in (401, 403, 404)
        assert request(service, STATE, broken).code in (401, 403, 404)
        assert request(service, demo.REAUTH, broken).code in (401, 403, 409)
    assert member(service, a) and member(service, b)


def test_two_demo_profiles_and_a_member_never_mix_saved_state(service):
    a, b, paid = login(service), login(service), {auth.COOKIE: cookie(A)}
    one, two, real = (member(service, session) for session in (a, b, paid))
    assert len({one, two, real}) == 3 and real == api.member_key("whop:" + A)
    for jar, key, label in ((a, one, "demo-a"), (b, two, "demo-b"), (paid, real, "member")):
        saved = request(service, STATE, jar, body={"rev": 0, "prefs": {"note": label}, "watch": [label]},
                        X_Upgrade_Member=key)
        assert saved.code == 200 and saved.json["rev"] == 1
    stale = request(service, STATE, a, body={"rev": 1, "watch": ["other"]}, X_Upgrade_Member=real)
    assert stale.code == 409 and stale.json["error"] == "account_changed"
    for jar, label in ((a, "demo-a"), (b, "demo-b"), (paid, "member")):
        state = request(service, STATE, jar)
        assert state.json["watch"] == [label] and state.json["prefs"]["note"] == label
    assert request(service, demo.PATH, paid).code == 409
    form = request(service, demo.PATH)
    swapped = {**form.jar, **paid}
    no = request(service, demo.PATH, swapped, form=fields(service, form))
    assert no.code == 409 and no.jar[auth.COOKIE] == paid[auth.COOKIE]
    assert request(service, "/auth/me", paid).json["member"]


def test_public_contributions_payments_and_owner_routes_are_not_available(service, monkeypatch):
    jar = login(service)
    touched = []

    def forbidden(*a, **kw):
        touched.append(True)
        raise AssertionError("Demo should not reach a public or billing handler")

    monkeypatch.setattr(reviews, "handle_post", forbidden)
    monkeypatch.setattr(apple_purchase, "handle_post", forbidden)
    for path in ("/pay", "/auth/apple/check", "/auth/apple/status", "/admin"):
        response = request(service, path, jar)
        assert response.code == 403 and response.json["error"] == "demo_restricted"
    for path in ("/api/reviews", "/api/reviews/delete", "/api/reviews/photo", "/api/reviews/photo/delete",
                 "/api/reviews/report", "/auth/apple/purchase", "/api/play/verify"):
        response = request(service, path, jar, body={"fixture": True})
        assert response.code == 403 and response.json["error"] == "demo_restricted"
        assert not response.cookies
    assert not touched


def test_cookie_renewal_logout_and_enabled_switch_do_not_change_other_accounts(service, monkeypatch):
    a, b = login(service), login(service)
    one, two = member(service, a), member(service, b)
    service.clock.now += demo.SESSION_S // 2 + 1
    renewed = request(service, "/auth/me", a)
    assert renewed.json["member"] and renewed.jar[auth.COOKIE] != a[auth.COOKIE]
    bye = request(service, "/auth/logout", renewed.jar)
    assert bye.code == 302 and auth.COOKIE not in bye.jar and bye.jar[demo.INSTALL] == a[demo.INSTALL]
    for old in (a, renewed.jar):
        assert not request(service, "/auth/me", old).json["member"]
        assert request(service, STATE, old).code in (401, 403, 404)
    assert member(service, b) == two and member(service, login(service, bye.jar)) == one
    monkeypatch.setenv("SCOUT_REVIEWER_ACCOUNT", "0")
    assert not request(service, "/auth/me", b).json["member"]
    assert request(service, ME, b).code in (401, 403, 404)
    assert request(service, "/auth/me", {auth.COOKIE: cookie(A)}).json["member"]


def test_fresh_delete_requires_matching_identity_and_revokes_only_this_workspace(service):
    service.clock.now -= deletion.RECENT_S + 30
    a = login(service)
    service.clock.now = int(time.time())
    b = login(service)
    one, two = member(service, a), member(service, b)
    for session, key in ((a, one), (b, two)):
        stored = request(service, STATE, session, body={"rev": 0, "watch": [key]}, X_Upgrade_Member=key)
        assert stored.code == 200
    body = {"word": deletion.WORD, "member": one}
    page = request(service, deletion.PAGE, a)
    assert page.code == 200 and demo.REAUTH in page.text and "Sign in with Whop" not in page.text
    stale = request(service, deletion.ROUTE, a, body=body)
    assert stale.code == 409 and stale.json["error"] == "sign_in_again"
    fresh = login(service, a, reauth=True)
    assert fresh[auth.COOKIE] != a[auth.COOKIE] and member(service, fresh) == one
    assert not request(service, "/auth/me", a).json["member"]
    page = request(service, deletion.PAGE, fresh)
    assert page.code == 200 and "Type DELETE to confirm" in page.text and one in page.text
    assert "Signed in with Whop" not in page.text and "Cancel on Whop" not in page.text
    mismatch = request(service, deletion.ROUTE, fresh, body={**body, "member": two})
    assert mismatch.code == 409 and mismatch.json["error"] == "account_changed"
    wrong = request(service, deletion.ROUTE, {**fresh, demo.INSTALL: b[demo.INSTALL]}, body=body)
    assert wrong.code in (401, 403)
    removed = request(service, deletion.ROUTE, fresh, body=body)
    assert removed.code == 200 and removed.json["ok"] and removed.json["done"]
    assert removed.json["next"] == deletion.LAST
    assert auth.COOKIE not in removed.jar and demo.INSTALL not in removed.jar
    final = request(service, deletion.LAST, removed.jar)
    assert final.code == 200 and "Your account data is deleted." in final.text
    assert "Whop memberships" not in final.text and "Your plan was not cancelled" not in final.text
    assert not request(service, "/auth/me", fresh).json["member"]
    assert not api.store().get_state(one)["watch"]
    assert request(service, STATE, b).json["watch"] == [two]
    assert member(service, b) == two
    assert member(service, login(service, {demo.INSTALL: fresh[demo.INSTALL]})) not in (one, two)


def test_demo_cannot_initiate_another_provider_or_publish_even_with_reviews_enabled(service, monkeypatch):
    jar = login(service)
    monkeypatch.setattr(reviews, "page_on", lambda: True)
    monkeypatch.setattr(reviews, "write_on", lambda: True)
    for path in ("/auth/login", "/auth/callback", "/?pay=1"):
        assert request(service, path, jar).code == 403
    normal = request(service, "/api/reviews/me", {auth.COOKIE: cookie()})
    assert normal.code == 200 and normal.json["can_write"] and "private_preview" not in normal.json
    monkeypatch.setattr(reviews, "_pixel", lambda page: page + b"pixel-sentinel")
    assert "pixel-sentinel" in request(service, "/reviews", {auth.COOKIE: cookie()}).text
    monkeypatch.setattr(reviews, "own_review", lambda *args: pytest.fail("unexpected review lookup"))
    for path in ("/reviews", "/api/reviews/me"):
        status = request(service, path, jar)
        assert status.code == 200 and "no-store" in status.headers["Cache-Control"]
        assert "pixel-sentinel" not in status.text
        if path == "/reviews":
            assert "<body data-private-review>" in status.text
        else:
            assert status.json["signed_in"] and status.json["member"] and status.json["private_preview"]
            assert all(status.json[x] is False for x in ("can_write", "write_on", "photos_on", "can_delete", "report_on"))
            assert not any(k in status.json for k in ("plans", "names", "join", "join_pay", "user", "sign_in"))
    assert request(service, "/api/reviews/me", {auth.COOKIE: jar[auth.COOKIE]}).code == 403
    monkeypatch.setattr(reviews, "page_on", lambda: False)
    assert request(service, "/api/reviews/me", jar).code == 404
    assert request(service, "/reviews", jar).code == 404


def test_wrong_install_sign_out_does_not_revoke_the_real_owner(service):
    first, second = login(service), login(service)
    wrong = {auth.COOKIE: first[auth.COOKIE], demo.INSTALL: second[demo.INSTALL]}
    bye = request(service, "/auth/logout", wrong)
    assert bye.code == 302 and auth.COOKIE not in bye.jar
    assert member(service, first) != member(service, second)


def test_demo_verifier_is_never_served(service):
    expected = json.loads(demo.CONFIG.read_text())
    direct = request(service, "/reviewer_account.json")
    assert direct.code in (401, 403, 404)
    assert expected["verifier"] not in direct.text and expected["salt"] not in direct.text
