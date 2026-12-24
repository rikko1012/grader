"""Ad-to-product journey (2026-11-30): sign-in return targets, the page-navigation 404, and controlled role tests.

- ?next= (and a bare Sign in link's same-host Referer) returns a member to the exact app page they were on - a shared prop link
  /?sport=..&player=..&stat=..&period=.. or a hub route - through the Whop round trip (cs2s_next cookie). Hostile values never set a
  target: other hosts, '//', backslashes, control characters, /admin, /api, /auth, admin tokens, over-long values.
- The callback re-checks the cookie: a forged one returns to /.
- A browser opening a page that is not there gets a small HTML page with a way back; data and owner routes keep their JSON answer.
- Roles: signed out, paid member, lapsed member (a valid cookie whose Whop access ended) and owner, on the member pages, the member
  API, every /admin route (enumerated from the source) and the owner-only workspace routes. Server-side checks only: no route
  trusts the page.
No network: Whop is never called (whop_auth.session / start_login / finish_login are replaced)."""
import base64
import http.client
import json
import re
from pathlib import Path
from urllib.parse import quote

import pytest

import reviews
import server
import whop_auth
from tests.test_upgrade_gate import env, MARK_JS  # noqa: F401

ROOT = Path(server.__file__).parent
SHARE = "/?sport=cs2&player=vargo&stat=hs&period=map1&book=prizepicks&line=7.5"
OWNER = "the-owner"


_CONN = {}


def call(base, method, path, cookie=None, headers=None, body=None):
    """One request, no redirect following; every Set-Cookie header kept (a dict would keep only the last). Reuses one keep-alive
    connection per server (the role sweep sends hundreds of requests; a socket each ran out of local ports on a busy machine)."""
    h = dict(headers or {})
    if cookie:
        h["Cookie"] = cookie
    if body is not None:
        h.setdefault("Content-Type", "application/json")
        h.setdefault("Origin", base)
    for attempt in (0, 1):
        c = _CONN.get(base)
        if c is None:
            host, port = base.split("//")[1].split(":")
            c = _CONN[base] = http.client.HTTPConnection(host, int(port), timeout=20)
        try:
            c.request(method, path, body=body, headers=h)
            r = c.getresponse()
            data = r.read()
        except (http.client.HTTPException, ConnectionError, OSError):
            c.close()
            _CONN.pop(base, None)
            if attempt:
                raise
            continue
        out = {"status": r.status, "body": data, "cookies": [v for k, v in r.getheaders() if k.lower() == "set-cookie"],
               "location": r.getheader("Location"), "type": r.getheader("Content-Type") or ""}
        if r.will_close:
            c.close()
            _CONN.pop(base, None)
        return out


@pytest.fixture(autouse=True)
def _close_connections():
    yield
    for c in _CONN.values():
        c.close()
    _CONN.clear()


def roles(monkeypatch):
    """good-<u> = paid member, lapsed-<u> = signed in, Whop access ended (session ok False), no cookie = signed out."""
    def sess(v):
        if v and v.startswith("good-"):
            return {"user": v[5:], "name": "Tester", "ok": True}
        if v and v.startswith("lapsed-"):
            return {"user": v[7:], "name": "Tester", "ok": False}
        return None
    monkeypatch.setattr(whop_auth, "session", sess)
    monkeypatch.setattr(whop_auth, "cookie_valid", lambda v: sess(v) is not None)
    monkeypatch.setattr(whop_auth, "cookie_user", lambda v: (sess(v) or {}).get("user"))


@pytest.fixture
def auth(env, monkeypatch):
    roles(monkeypatch)
    monkeypatch.delenv("PUBLIC_URL", raising=False)
    monkeypatch.setattr(whop_auth, "start_login", lambda: ("https://whop.invalid/oauth/authorize?x=1", "pkce-value"))
    monkeypatch.setattr(whop_auth, "finish_login", lambda code, state, pkce: ("good-u9", "ok") if code == "c" else (None, "Sign-in expired - please try again"))
    return env


def next_cookie(r):
    vals = [c.split(";")[0].split("=", 1)[1] for c in r["cookies"] if c.startswith(reviews.NEXT_COOKIE + "=")]
    return vals[-1] if vals else None


# ---------------------------------------------------------------- the return target
GOOD = [
    (SHARE, SHARE),
    ("/", "/"),
    ("/lol", "/lol"),
    ("/sports#/board?sport=nba", "/sports#/board?sport=nba"),
    ("/#/board?sport=nba&open=nba%7Cprizepicks%7Cpp%3A7001", "/#/board?sport=nba&open=nba%7Cprizepicks%7Cpp%3A7001"),
    ("/#/slips?tab=build", "/#/slips?tab=build"),
    ("/?sport=nba&player=lebron%20james&stat=pts_reb_ast&period=game", "/?sport=nba&player=lebron%20james&stat=pts_reb_ast&period=game"),
    ("/record", "/record"),
    ("reviews", "/reviews"),
    ("/?sport=cs2&signin_error=expired&player=vargo", "/?sport=cs2&player=vargo"),      # the error code never rides along
]
HOSTILE = [
    "https://evil.example", "//evil.example", "/\\evil.example", "\\\\evil.example", "http:/evil.example", "/admin", "/admin?token=x",
    "/admin/slips.json", "/api/upgrade/board", "/api/board", "/auth/logout", "/auth/login?next=/", "/?token=owner-token",
    "/#/board?token=owner-token", "/?x=1%0d%0aSet-Cookie:a=b", "/?x=%00", "/?x=%5C%5Cevil", "/%2F%2Fevil.example", "/nope",
    "/?a=<script>", "/?a=\"x\"", "/?a=b c", "/#<img>", "/" + "a" * 700, "/?p=" + "x" * 700, "/;evil", "javascript:alert(1)",
    "/reviews/../admin", "/?x=%E0%A4%A", " /", "/\t", "/lol/../admin", "/record?next=//evil.example",
]


@pytest.mark.parametrize("raw,want", GOOD)
def test_safe_next_keeps_the_apps_own_pages(raw, want):
    assert reviews.safe_next(raw) == want
    assert reviews.next_from_cookie(reviews.next_cookie_value(want)) == want      # what the cookie holds comes back unchanged


@pytest.mark.parametrize("raw", HOSTILE)
def test_safe_next_refuses_every_other_value(raw):
    assert reviews.safe_next(raw) is None


def test_sign_in_returns_to_the_shared_prop(auth):
    r = call(auth.base, "GET", "/auth/login?next=" + quote(SHARE, safe=""))
    assert r["status"] == 302 and r["location"].startswith("https://whop.invalid/")
    val = next_cookie(r)
    assert val and val.startswith(reviews.NEXT_PREFIX) and re.fullmatch(r"[A-Za-z0-9._-]+", val)   # cookie-safe characters only
    assert any("HttpOnly" in c and "Max-Age=900" in c for c in r["cookies"] if c.startswith(reviews.NEXT_COOKIE + "="))
    back = call(auth.base, "GET", "/auth/callback?code=c&state=s", f"cs2s_pkce=x; {reviews.NEXT_COOKIE}={val}")
    assert back["status"] == 302 and back["location"] == SHARE
    assert any(c.startswith(f"{whop_auth.COOKIE}=good-u9") for c in back["cookies"])
    assert any(c.startswith(reviews.NEXT_COOKIE + "=;") for c in back["cookies"])            # used once, then cleared
    hub = "/#/board?sport=nba&open=nba%7Cprizepicks%7Cpp%3A7001"
    val = next_cookie(call(auth.base, "GET", "/auth/login?next=" + quote(hub, safe="")))
    assert call(auth.base, "GET", "/auth/callback?code=c&state=s", f"cs2s_pkce=x; {reviews.NEXT_COOKIE}={val}")["location"] == hub


def test_the_reviews_key_is_stored_as_before(auth):
    r = call(auth.base, "GET", "/auth/login?next=reviews")
    assert next_cookie(r) == "reviews"
    assert call(auth.base, "GET", "/auth/callback?code=c&state=s", "cs2s_pkce=x; cs2s_next=reviews")["location"] == "/reviews"


@pytest.mark.parametrize("raw", HOSTILE)
def test_sign_in_next_never_becomes_an_open_redirect(auth, raw):
    r = call(auth.base, "GET", "/auth/login?next=" + quote(raw, safe=""))
    assert r["status"] == 302 and r["location"].startswith("https://whop.invalid/")
    assert next_cookie(r) is None
    forged = reviews.NEXT_PREFIX + base64.urlsafe_b64encode(raw.encode()).decode().rstrip("=")
    for cookie in (forged, quote(raw, safe="")):
        back = call(auth.base, "GET", "/auth/callback?code=c&state=s", f"cs2s_pkce=x; {reviews.NEXT_COOKIE}={cookie}")
        assert back["location"] == "/", (raw, cookie)


def test_a_bare_sign_in_link_returns_to_the_same_host_page(auth):
    host = auth.base.split("//")[1]
    r = call(auth.base, "GET", "/auth/login", headers={"Referer": auth.base + SHARE})
    assert reviews.next_from_cookie(next_cookie(r)) == SHARE
    for ref in ("https://evil.example" + SHARE, "http://" + host + ".evil.example" + SHARE, auth.base + "/?token=owner-token",
                auth.base + "/admin/slips.json", auth.base + "/", "http://user:pw@" + host + SHARE, "not a url"):
        assert next_cookie(call(auth.base, "GET", "/auth/login", headers={"Referer": ref})) is None, ref
    # an explicit ?next= that fails is not replaced by the Referer
    assert next_cookie(call(auth.base, "GET", "/auth/login?next=%2F%2Fevil.example", headers={"Referer": auth.base + SHARE})) is None


def test_a_sign_in_without_a_target_clears_a_stale_one(auth):
    r = call(auth.base, "GET", "/auth/login", f"{reviews.NEXT_COOKIE}=reviews")
    assert any(c.startswith(reviews.NEXT_COOKIE + "=;") and "Max-Age=0" in c for c in r["cookies"])
    assert next_cookie(call(auth.base, "GET", "/auth/login")) is None                 # nothing to clear: no cookie written


def test_a_failed_sign_in_keeps_the_page_and_says_why(auth):
    val = reviews.next_cookie_value(SHARE)
    r = call(auth.base, "GET", "/auth/callback?code=bad&state=s", f"cs2s_pkce=x; {reviews.NEXT_COOKIE}={val}")
    assert r["location"] == SHARE + "&signin_error=expired" and not any(c.startswith(whop_auth.COOKIE + "=") for c in r["cookies"])
    hub = reviews.next_cookie_value("/#/board?sport=nba")
    assert call(auth.base, "GET", "/auth/callback?code=bad&state=s", f"cs2s_pkce=x; {reviews.NEXT_COOKIE}={hub}")["location"] == "/?signin_error=expired#/board?sport=nba"
    assert call(auth.base, "GET", "/auth/callback?code=bad&state=s", "cs2s_pkce=x")["location"] == "/?signin_error=expired"
    assert call(auth.base, "GET", "/auth/callback?code=bad&state=s", "cs2s_pkce=x; cs2s_next=reviews")["location"] == "/?signin_error=expired"
    # the retry from that page (its Referer carries the error code) still returns to the prop, without the code
    again = call(auth.base, "GET", "/auth/login", headers={"Referer": auth.base + SHARE + "&signin_error=expired"})
    assert reviews.next_from_cookie(next_cookie(again)) == SHARE


def test_the_canonical_host_hop_keeps_a_valid_target(auth, monkeypatch):
    monkeypatch.setenv("PUBLIC_URL", "https://cs2-scout.onrender.com")
    r = call(auth.base, "GET", "/auth/login?next=" + quote(SHARE, safe=""), headers={"Host": "propsgrader.com"})
    assert r["location"] == "https://cs2-scout.onrender.com/auth/login?next=" + quote(SHARE, safe="")
    assert [c.partition(";")[0] for c in r["cookies"]] == ["cs2s_home=1"]      # signin-1223: only the note that a sign-in started here
    r = call(auth.base, "GET", "/auth/login", headers={"Host": "propsgrader.com", "Referer": "https://propsgrader.com" + SHARE})
    assert r["location"] == "https://cs2-scout.onrender.com/auth/login?next=" + quote(SHARE, safe="")
    r = call(auth.base, "GET", "/auth/login?next=reviews", headers={"Host": "propsgrader.com"})
    assert r["location"] == "https://cs2-scout.onrender.com/auth/login?next=reviews"
    for bad in ("//evil.example", "/admin", "https://evil.example"):
        r = call(auth.base, "GET", "/auth/login?next=" + quote(bad, safe=""), headers={"Host": "propsgrader.com"})
        assert r["location"] == "https://cs2-scout.onrender.com/auth/login", bad


# ---------------------------------------------------------------- the page-navigation 404
NAV = {"Accept": "text/html,application/xhtml+xml,application/xml;q=0.9,*/*;q=0.8", "Sec-Fetch-Mode": "navigate"}


def test_a_page_that_is_not_there_is_a_page_not_raw_json(auth):
    for path in ("/results", "/nope", "/sports/nothing-here"):
        r = call(auth.base, "GET", path, "cs2s=good-u1", NAV)
        assert r["status"] == 404 and r["type"].startswith("text/html"), path
        assert b'href="/"' in r["body"] and b"This page is not available" in r["body"] and b"{" not in r["body"].split(b"<style>")[0]
    for path, h in (("/results", {}), ("/nope", {"Accept": "*/*"}), ("/api/nope", NAV), ("/admin/nope", NAV), ("/upgrade/nope.js", NAV),
                    ("/nope", dict(NAV, **{"Sec-Fetch-Mode": "cors"}))):
        r = call(auth.base, "GET", path, "cs2s=good-u1", h)
        assert r["status"] in (403, 404) and json.loads(r["body"]) in ({"error": "not found"}, {"error": "forbidden"}), path


# ---------------------------------------------------------------- roles
ROLES = {"signed_out": None, "member": "cs2s=good-u1", "lapsed": "cs2s=lapsed-u1", "owner": f"cs2s=good-{OWNER}"}


@pytest.fixture
def prod(env, monkeypatch):
    """Production-like switches: every default-on flag, the upgraded pages for every member (SCOUT_UPGRADE unset), LoL released."""
    roles(monkeypatch)
    for k in server.DEFAULT_ON:
        monkeypatch.setenv(k, "1")
    for k in ("SCOUT_BOOK_SPLASH", "SCOUT_DFS_SPLASH", "SCOUT_BOOK_EPICK", "SCOUT_DFS_EPICK", "SCOUT_BOOK_HOTSTREAK", "SCOUT_DFS_HOTSTREAK"):   # dfs-2 boards read the network
        monkeypatch.delenv(k, raising=False)
    monkeypatch.delenv("SCOUT_UPGRADE", raising=False)
    monkeypatch.setenv("SPORTS_UI_ALLOW", server.sports_allow_id(OWNER))
    return env


def test_role_matrix_pages_and_member_api(prod):
    b = prod.base
    page = {r: call(b, "GET", "/", c, NAV) for r, c in ROLES.items()}
    assert all(x["status"] == 200 for x in page.values())
    assert MARK_JS not in page["signed_out"]["body"] and MARK_JS not in page["lapsed"]["body"]      # landing / gate: no member bundle
    assert MARK_JS in page["member"]["body"] and MARK_JS in page["owner"]["body"]
    assert page["signed_out"]["body"] != page["lapsed"]["body"]                                     # the landing, not the gate page
    me = {r: json.loads(call(b, "GET", "/auth/me", c)["body"]) for r, c in ROLES.items()}
    assert (me["signed_out"]["signed_in"], me["signed_out"]["member"]) == (False, False)
    assert (me["lapsed"]["signed_in"], me["lapsed"]["member"]) == (True, False)                     # what the hub's session check reads
    assert me["member"]["member"] and me["owner"]["member"]
    for path in ("/api/upgrade/me", "/api/upgrade/board?sport=cs2"):
        for r in ("signed_out", "lapsed"):
            assert call(b, "GET", path, ROLES[r])["status"] == 404, (path, r)                    # pinned: the unknown-route answer
        assert call(b, "GET", path, ROLES["member"])["status"] == 200
    for r in ("signed_out", "lapsed"):
        x = call(b, "GET", "/api/board", ROLES[r])
        assert x["status"] == 401 and json.loads(x["body"])["error"] == "members_only"
        assert call(b, "POST", "/api/upgrade/state", ROLES[r], body=b"{}")["status"] == 403
    for path in ("/api/upgrade/diagnostics", "/api/upgrade/grade-review?sport=cs2"):               # owner-only workspace routes
        for r in ("signed_out", "member", "lapsed"):
            assert call(b, "GET", path, ROLES[r])["status"] == 404, (path, r)
        assert call(b, "GET", path, ROLES["owner"])["status"] == 200, path
        assert call(b, "GET", path, headers={"X-Admin-Token": "owner-token"})["status"] == 200, path


def test_a_lapsed_member_on_a_share_link_gets_the_gate_not_the_prop(prod):
    x = call(prod.base, "GET", SHARE, ROLES["lapsed"], NAV)
    assert x["status"] == 200 and MARK_JS not in x["body"] and b'id="gate"' in x["body"]
    assert call(prod.base, "GET", "/api/upgrade/board?sport=cs2", ROLES["lapsed"])["status"] == 404
    y = call(prod.base, "GET", SHARE, ROLES["member"], NAV)
    assert y["status"] == 200 and MARK_JS in y["body"]


def admin_paths():
    src = "".join((ROOT / f).read_text(encoding="utf-8") for f in ("server.py", "reviews.py", "storage_ops.py"))
    paths = set(re.findall(r'["\'](/admin[A-Za-z0-9_./-]*)["\']', src))
    return sorted({p + "probe" if p.endswith("/") else p for p in paths})          # a prefix route: one path under it


POSTS = ("/admin/closing", "/admin/ud_tail", "/admin/storage/comparison_trim", "/admin/reviews/action", "/admin/lol/rebuild",
         "/admin/lol/release", "/admin/settle_now", "/admin/reopen", "/admin/mark_tests")


def test_every_admin_route_refuses_everyone_but_the_owner(prod, monkeypatch):
    for k in ("PP_OPEN_LINK", "SCOUT_LINE_USUAL", "SCOUT_ADMIN_COVERAGE"):          # flag-gated owner routes exist for the check
        monkeypatch.setenv(k, "1")
    paths = admin_paths()
    assert len(paths) >= 90, len(paths)                                               # the enumeration really found them
    for path in paths:
        for r in ("signed_out", "member", "lapsed"):
            x = call(prod.base, "GET", path, ROLES[r])
            assert x["status"] in (401, 403, 404), (path, r, x["status"])
            # nothing but the refusal: {"error": ...}, or the owner HTML pages' plain "Forbidden"
            assert x["body"] == b"Forbidden" or (len(x["body"]) < 200 and set(json.loads(x["body"])) <= {"error"}), (path, r, x["body"][:120])
    for path in POSTS:
        for r in ("signed_out", "member", "lapsed"):
            x = call(prod.base, "POST", path, ROLES[r], body=b'{"x":1}')
            assert x["status"] in (401, 403, 404), (path, r, x["status"])
    # owner-only routes outside /admin (every self.authed() gate in server.py): the content book (token or its own key, else 404) and
    # the v3 preview switch (owner only: anyone else never gets its cookie)
    for r in ("signed_out", "member", "lapsed"):
        x = call(prod.base, "GET", "/content-book", ROLES[r])
        assert x["status"] == 404 and json.loads(x["body"]) == {"error": "not found"}, r
        x = call(prod.base, "GET", "/content-book?key=guess", ROLES[r])
        assert x["status"] == 404, r
        x = call(prod.base, "GET", "/preview/v3", ROLES[r])
        assert not any(c.startswith("scout_v3=") or "v3" in c.split("=")[0] for c in x["cookies"]), (r, x["cookies"])
    for path in ("/admin/slips.json", "/admin/timings"):                             # positive control: the owner's token opens them
        assert call(prod.base, "GET", path, headers={"X-Admin-Token": "owner-token"})["status"] == 200, path
