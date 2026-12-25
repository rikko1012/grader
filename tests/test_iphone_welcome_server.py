"""Signed-out iPhone presentation on the real Handler. All identity and market inputs are local."""
import gzip
import http.client
import json
import re
from http.cookies import SimpleCookie
from urllib.parse import quote, urldefrag, urlsplit

import pytest

import book_providers
import landing_multi
import landing_multi3
import reviews
import server
import ui_v3
import whop_auth
import workspace_api
from tests.test_journey_roles import SHARE, auth  # noqa: F401
from tests.test_landing_multi import NEVER, _flags
from tests.test_landing_v3 import JOIN
from tests.test_landing_words import hits, inline_js, strip_js_comments, words
from tests.test_upgrade_gate import env  # noqa: F401

SAFARI = "Mozilla/5.0 (iPhone; CPU iPhone OS 17_4 like Mac OS X) AppleWebKit/605.1.15 Mobile/15E148 Safari/604.1"
APP = "Mozilla/5.0 (iPhone; CPU iPhone OS 17_4 like Mac OS X) AppleWebKit/605.1.15 PropGraderApp/1.0"
MARK = b'id="pg-examples"'
RETURN = "/#/board?welcome=1&sports=nba,nfl&apps=underdog,prizepicks&focus=form"
MAIN = "nba nfl cs2 lol".split()
NEW = "mlb nhl wnba cbb cfb valorant cod".split()
ALL = MAIN + NEW + ["soccer", "tennis", "dota"]
ASSETS = {
    "field.webp": "image/webp",
    "PGWDisplay-ExtraBold.woff2": "font/woff2",
    "PGWSans-Semibold.woff2": "font/woff2",
    "pgw-OFL.txt": "text/plain",
    "BarlowCondensed-ExtraBold.woff2": "font/woff2",
    "BarlowCondensed-BoldItalic.woff2": "font/woff2",
    "barlowcondensed-OFL.txt": "text/plain",
}


@pytest.fixture
def request_page(auth, monkeypatch):
    for name in ("SCOUT_IPHONE_WELCOME", "SCOUT_RESEARCH_1220"):
        monkeypatch.delenv(name, raising=False)
    monkeypatch.setenv("SCOUT_APP_TOUR", "0")              # this page is what the app opens with when the tour is switched off
    for name in ("SCOUT_UI_V3", "SCOUT_SEO", "SCOUT_UPGRADE", "SCOUT_WHOP_PIXEL"):
        monkeypatch.setenv(name, "1")
    for sport in NEW:
        monkeypatch.setenv("SCOUT_NEWSPORT_MEMBER_" + sport.upper(), "0")
    for sport in ("SOCCER", "TENNIS", "DOTA"):
        monkeypatch.setenv("SCOUT_" + sport + "_ENABLED", "0")
    _flags(monkeypatch, SCOUT_LANDING_MULTI2="1", SCOUT_LANDING_MULTI3="1", SCOUT_MARKET_COLUMN="1", SCOUT_BOOK_HARDROCK="0")
    # The real public page, frozen before requests so there is no background builder or review fetch.
    public = landing_multi3.build(server, JOIN, fetch=False)
    monkeypatch.setattr(server, "landing_v3_page", lambda: public)
    conn = http.client.HTTPConnection("127.0.0.1", urlsplit(auth.base).port, timeout=10)

    def get(path="/", ua=APP, cookie=None, **headers):
        combined = {"Host": "propsgrader.com", "User-Agent": ua, **headers}
        if cookie:
            combined["Cookie"] = f"{whop_auth.COOKIE}={cookie}"
        conn.request("GET", path, headers=combined)
        response = conn.getresponse()
        return response.status, response.headers, response.read()

    try:
        yield get
    finally:
        conn.close()


def examples(body):
    match = re.search(rb'<script type="application/json" id="pg-examples">(.*?)</script>', body, re.S)
    assert match and body.count(MARK) == 1
    return json.loads(match[1])


def test_only_anonymous_app_root_varies_and_cache_never_crosses(request_page):
    get = request_page
    status, web, ordinary = get(ua=SAFARI)
    assert status == 200 and b'<body class="m3">' in ordinary and MARK not in ordinary
    assert b"t.whop.tw" in ordinary and b"checkout" in ordinary
    status, app, welcome = get(**{"If-None-Match": web["ETag"]})
    assert status == 200 and MARK in welcome and app["ETag"] != web["ETag"]
    assert get(ua=SAFARI, **{"If-None-Match": app["ETag"]})[2] == ordinary
    for headers in (web, app):
        assert {"user-agent", "cookie", "accept-encoding"} <= {v.strip().lower() for v in headers["Vary"].split(",")}
    assert app.get_content_type() == "text/html" and "no-store" in app["Cache-Control"]
    assert app.get_all("Referrer-Policy") == ["no-referrer"]
    assert app.get_all("X-Robots-Tag") == ["noindex, nofollow"] and "Set-Cookie" not in app
    status, zipped, wire = get(ua="PropGraderApp/1.0", **{"Accept-Encoding": "gzip"})
    assert status == 200 and zipped["Content-Encoding"] == "gzip" and gzip.decompress(wire) == welcome
    assert get(ua=APP + " Mobile/15E148", cookie="invalid")[2] == welcome
    for ua in ("", SAFARI + " OtherPropGraderApp/1.0", APP + "-spoof", APP + ".1", "PropGraderApp/1.1", "PropGraderApp/"):
        assert get(ua=ua)[2] == ordinary, ua
    for path in (SHARE, "/?view=classic", "/?welcome=1", "/index.html", "/lol", "/sports", "/save50", "/;other"):
        assert get(path)[2] == get(path, ua=SAFARI)[2] != welcome, path


def test_app_marker_never_grants_access_or_replaces_an_account(request_page, monkeypatch):
    get = request_page
    monkeypatch.setenv("SCOUT_APP_SCALE", "1")              # the app's own size (Dec 24) is one number in the head: tests/test_app_size_1224_browser.py
    for feel in ("1", "0"):
        monkeypatch.setenv("SCOUT_APP_FEEL", feel)
        monkeypatch.setenv("SCOUT_ASSET_VERSIONS", "0" if feel == "1" else "1")      # the versioned names in the app's copy: tests/test_app_native_1223.py
        for cookie in ("good-paid", "lapsed-old"):
            status, headers, body = get(cookie=cookie)
            tab = get(ua=SAFARI, cookie=cookie)[2]
            # the app's page is the account's own page with the app's first frame in front (ui_v3._app_copy), nothing else
            assert status == 200 and MARK not in body and body == (ui_v3._app_copy(tab) if feel == "1" else tab)
            assert "Set-Cookie" not in headers
    for cookie in (None, "invalid", "lapsed-old"):
        for path in ("/api/upgrade/me", "/api/upgrade/board?sport=nba", "/upgrade/hub.js", "/api/board"):
            status, _, body = get(path, cookie=cookie)
            assert status in (401, 403, 404) and status == get(path, ua=SAFARI, cookie=cookie)[0], path
            assert MARK not in body
    assert workspace_api._ST["store"] is None


def test_return_after_login_and_exact_error_routes(request_page):
    get = request_page
    welcome = get()[2]
    assert MARK in welcome
    for code in ("expired", "whop", "failed", "no_account"):
        assert get("/?signin_error=" + code)[2] == welcome
    for query in ("signin_error=", "signin_error=unknown", "signin_error=expired&next=/", "signin_error=whop&signin_error=failed",
                  "signin_error=expired%0a", "signin_error=failed&sport=nfl", "signin_error=%3Cscript%3E"):
        assert get("/?" + query)[2] == get(ua=SAFARI)[2], query
    # The app's challenge travels via URLSession without the WKWebView marker.
    status, h, _ = get("/auth/login?next=" + quote(RETURN, safe=""), ua="URLSession")
    assert status == 302 and h["Location"].startswith("https://whop.invalid/")
    jar = SimpleCookie()
    for cookie in h.get_all("Set-Cookie"):
        jar.load(cookie)
    assert set(jar) == {reviews.NEXT_COOKIE, whop_auth.PKCE_COOKIE}
    assert reviews.next_from_cookie(jar[reviews.NEXT_COOKIE].value) == RETURN
    assert all(c["httponly"] and c["secure"] and c["path"] == "/" and not c["domain"] for c in jar.values())
    passed = "; ".join(f"{k}={c.value}" for k, c in jar.items())
    for code, location in (("c", RETURN), ("missing", "/?signin_error=expired" + RETURN[1:])):
        status, h, _ = get(f"/auth/callback?state=fixture&code={code}", Cookie=passed)
        assert status == 302 and h["Location"] == location
        if code == "missing":
            assert get(urldefrag(location).url)[2] == welcome


def test_exact_public_resources_and_no_raw_templates(request_page):
    for name, mime in ASSETS.items():
        status, headers, body = request_page("/iphone/" + name, ua=SAFARI)
        assert status == 200 and headers.get_content_type() == mime and body
        assert body == (server.WEB / "iphone" / name).read_bytes()
        assert "Set-Cookie" not in headers
    for name in ("welcome.js", "welcome.html", "welcome.css", "field.webp.bak", "field.webp/extra",
                 "../v3/landing-multi3.json", "%2e%2e/server.py", "unlisted.woff2"):
        assert request_page("/iphone/" + name)[0] == 404, name


def test_welcome_contains_only_public_saved_examples_and_public_language(request_page, monkeypatch):
    real = server.web_file
    source = json.loads(real("v3/landing-multi3.json"))
    # Unknown fields added to the source must not spill into either the cards or nested lines.
    for obj in (source, source["cards"]["nfl"], source["cards"]["nba"]["lines"][0],
                source["cards"]["cs2"]["duo"]["rivals"][0], source["cards"]["cs2"]["hist"]["l10"]):
        obj["private_marker"] = "do-not-publish"
    monkeypatch.setattr(server, "web_file", lambda name: json.dumps(source).encode() if name == "v3/landing-multi3.json" else real(name))
    _, _, body = request_page()
    data = examples(body)
    import seo
    assert data["store"] == list(seo.WHOP_RATING)
    assert set(data) == {"apps", "sports", "examples", "date", "store"} and data["date"] == "2026-12-17"
    assert set(data["examples"]) == {"nfl", "nba", "cs2"}
    for sport, card in data["examples"].items():
        raw = source["cards"][sport]
        assert card["name"] == raw["name"] and card["line"] == raw["line"]
        assert not {"match", "lock", "odds", "member", "session"} & card.keys()
        assert card["lines"] and all(set(x) <= {"app", "label", "line", "side", "p", "g", "from"} for x in card["lines"])
        if sport != "cs2":
            assert card["games"] == raw["games"][-20:]
    assert b"do-not-publish" not in body and b"__WELCOME_DATA__" not in body
    assert b'lang="en"' in body and b'href="/auth/login?next=%2F%23%2Fboard"' in body
    assert not re.search(rb"t\.whop\.tw|whop\.com|checkout|/api/|Set-Cookie|cs2s_|https?://", body, re.I)
    js = strip_js_comments(inline_js(body))
    assert not re.search(r"fetch\s*\(|localStorage|sessionStorage|sendBeacon|XMLHttpRequest|document\.cookie", js)
    assert hits(words(body)) == hits(js) == []
    # Book labels in the app's preference control are the only additions to
    # the public website's vocabulary. They are absent from product claims.
    labels = {"polymarket": "Polymarket", "hardrockbet": "Hard Rock Bet"}
    for key, title, _ in data["apps"]:
        if key in labels:
            assert title == labels[key]
    assert not NEVER.search(words(re.sub(rb'(<script[^>]+id="pg-examples"[^>]*>).*?</script>', rb'\1</script>', body, flags=re.S)))
    public = dict(data, apps=[[k, label, category] for k, label, category in data["apps"] if k not in labels])
    assert not NEVER.search(json.dumps(public))
    # The initial HTML parser must not interpret a label as another script.
    label = "</script><script>unexpected()</script>&"
    source["cards"]["nba"]["name"] = label
    escaped = request_page()[2]
    assert label.encode() not in escaped and examples(escaped)["examples"]["nba"]["name"] == label


def test_catalog_tracks_real_sport_and_provider_switches(request_page, monkeypatch):
    narrow = examples(request_page()[2])
    assert set(narrow["sports"]) == set(MAIN)
    for sport in NEW:
        monkeypatch.setenv("SCOUT_NEWSPORT_MEMBER_" + sport.upper(), "1")
    for sport in ("SOCCER", "TENNIS", "DOTA"):
        monkeypatch.setenv("SCOUT_" + sport + "_ENABLED", "1")
    full = examples(request_page()[2])
    assert len(full["sports"]) == 14 and set(full["sports"]) == set(ALL)
    expected = [[key, label, "pickem"] for key, label in landing_multi.named_apps()]
    expected += [[key, label, "sportsbook"] for key, label in landing_multi.books()]
    expected += [["thunderpick", "Thunderpick", "sportsbook"],
                 ["kalshi", "Kalshi", "exchange"], ["polymarket", "Polymarket", "exchange"],
                 ["novig", "Novig", "exchange"]]
    assert full["apps"] == expected
    assert {"prizepicks", "underdog", "sleeper", "fanduel"} <= {a[0] for a in expected}
    assert not {"bovada", "oddsapi", "hardrockbet"} & {a[0] for a in expected}
    monkeypatch.setenv("SCOUT_BOOK_HARDROCK", "1")
    extra = examples(request_page()[2])["apps"]
    assert extra == expected[:-4] + [["hardrockbet", "Hard Rock Bet", "sportsbook"]] + expected[-4:]
    monkeypatch.setenv("SCOUT_BOOK_NOVIG", "0")
    assert examples(request_page()[2])["apps"] == extra[:-1]
    monkeypatch.setenv("SCOUT_BOOK_NOVIG", "1")
    monkeypatch.setenv("SCOUT_MARKET_COLUMN", "0")
    assert examples(request_page()[2])["apps"] == extra[:-3]
    for item in book_providers.providers().values():
        monkeypatch.setenv(item["flag"], "0")
    base = examples(request_page()[2])
    assert base["apps"] == [["prizepicks", "PrizePicks", "pickem"], ["underdog", "Underdog", "pickem"]]
    assert all(c["lines"] and all(line["app"] in {"prizepicks", "underdog"} for line in c["lines"])
               for c in base["examples"].values())
    # Neither malformed provider keys nor duplicates may displace a public choice.
    monkeypatch.setattr(landing_multi, "books", lambda: [("bad/id", "Bad"), ("underdog", "Other"), ("a" * 29, "Long")])
    assert examples(request_page()[2])["apps"] == base["apps"]


def test_an_app_without_lines_is_not_offered(request_page):
    dead = set(landing_multi.DEAD_FEEDS)
    assert {"dabble", "epick"} == dead <= {key for key, _label in landing_multi.apps()}         # their switches are still on
    body = request_page()[2]
    assert not dead & {a[0] for a in examples(body)["apps"]}
    assert "sleeper" in {a[0] for a in examples(body)["apps"]}


def test_rollbacks_and_damaged_example_keep_browser_login(request_page, monkeypatch):
    ordinary = request_page(ua=SAFARI)[2]
    assert MARK in request_page()[2] and MARK not in ordinary
    for key in ("SCOUT_IPHONE_WELCOME", "SCOUT_RESEARCH_1220"):
        with monkeypatch.context() as rollback:
            rollback.setenv(key, "0")
            assert request_page()[2] == ordinary
            assert request_page("/?signin_error=expired")[2] == ordinary
    with monkeypatch.context() as classic:
        classic.setenv("SCOUT_UI_V3", "0")
        assert request_page()[2] == request_page(ua=SAFARI)[2]
        assert MARK not in request_page()[2]
    real = server.web_file
    name = "v3/landing-multi3.json"
    changed = json.loads(real(name))
    changed["about"] = changed["about"].replace("2026-12-17", "2026-12-18")
    changed["screens"]["date"] = "Dec 18, 2026"
    for payload in (b"{}", json.dumps(changed).encode()):
        with monkeypatch.context() as broken:
            broken.setattr(server, "web_file", lambda path: payload if path == name else real(path))
            assert request_page()[2] == ordinary and b"/auth/login" in ordinary
    assert MARK in request_page()[2]


def test_book_logos_are_public_static_art_only(request_page):
    names = set("prizepicks underdog sleeper dabble splash epick hotstreak draftkings unibet_au "
                "fanduel betrivers bovada hardrockbet thunderpick kalshi polymarket "
                "novig betmgm caesars fanatics bet365 thescore".split())
    prefix = "/book-logos/v1/"
    assert set(server.BOOK_LOGOS) == {prefix + name for name in names}
    for path, (asset, ct) in server.BOOK_LOGOS.items():
        code, headers, content = request_page(path, ua=SAFARI)
        assert code == 200 and headers.get_content_type() == ct
        assert headers["Cache-Control"] == "public, max-age=604800"
        assert "Set-Cookie" not in headers
        assert (server.WEB / asset).read_bytes() == content
        assert content.startswith({"image/png": b"\x89PNG\r\n\x1a\n", "image/jpeg": b"\xff\xd8\xff"}[ct])
        assert len(content) < 100000
    for other in ("unknown", "fanduel.jpg", "kalshi/extra", "../iphone/welcome.js", "%2e%2e/server.py"):
        assert request_page(prefix + other, ua=SAFARI)[0] == 404


def test_saved_images_are_local_and_bound_to_only_one_archived_identity(request_page):
    import hashlib
    import iphone_welcome as welcome

    # Match the original player images by content to catch a roster swap even
    # if the public paths stay the same.
    expected = {
        "salazar": "9cdc3b4ac460b5fb75dc836988253a075974ff5198036a5bf9b8a6bb98104425",
        "MartinezSa": "1d987d9d76794bd29978904afdbdf00b71acf38f50f04e154e99cc6c6d483e19",
        "susp": "62f03e5ef6c1fbb5a344bf2be8441f50cc3f0b126522df6af182d860c873d962",
        "Chr1zN": "fb26d31b364c59a9d55a6f3ec19e19ecef309c78d6f2b37d982770188903e3a8",
        "nilo": "3a5497fd1566979a34484780c2f0fba76010eb9f0cb78a09d23896965e254ce6",
        "Brollan": "435859da6f7beb4f4a508755b70954910cdc38ff7d7920a03fd338e7052a79f9",
        "Ladd McConkey": "8c4433a22b420e2e1b047574abca1f6abf08c63906934a0fd508293b20eab6e3",
        "LeBron James": "a79a26b12015a46bb9dc5206d422a7a60239405cc254b8bcf2892482853ceb31",
    }
    cards = examples(request_page()[2])["examples"]
    portraits = [*cards.values(), *cards["cs2"]["duo"]["rivals"]]
    assert len(portraits) == len(expected) and set(expected) == {row["name"] for row in portraits}
    for row in portraits:
        file = row["portrait"]
        status, headers, content = request_page("/iphone/" + file, ua=SAFARI)
        assert status == 200 and headers.get_content_type() == "image/webp" and "Set-Cookie" not in headers
        assert hashlib.sha256(content).hexdigest() == expected[row["name"]]
        assert request_page("/iphone/" + file + ".backup")[0] == 404

    for name, team, league in [("susp", "HEROIC", "nba"), ("susp", "BBL", "cs2"),
                               ("Unknown", "HEROIC", "cs2"), ("susp", None, "cs2")]:
        row = {"name": name, "team": team}
        welcome._portrait(row, league)
        assert "portrait" not in row


def test_storekit_readiness_varies_cached_app_html_without_exposing_credentials(request_page, monkeypatch):
    import iphone_welcome
    for ready in (False, True, False):
        monkeypatch.setattr(iphone_welcome, "purchases_ready", lambda: ready)
        code, _, body = request_page()
        assert code == 200
        assert examples(body).get("purchases", False) is ready
        assert b"pg-examples" not in request_page(ua=SAFARI)[2]
