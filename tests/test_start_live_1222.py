"""start-live-1222: the ad landing page at /start (start_v2.py, design r12), its pictures and recording (web/start) and its click
counter (landing_funnel.py).

- SCOUT_START_V2=0, ?v=1 or a failed build serves the 2026-12-19 page byte for byte (seo.start_page, untouched);
- ?angle= picks one of a fixed set of headline pairs, printed by the server; the value itself is never printed, never part of a key;
- Join goes to the two real plans, weekly first, as plain links; a plan that is not offered is not shown; the trial plan never;
- the rating is seo.WHOP_RATING wherever it prints, and nowhere when that is None;
- wording: no banned word, no app, team or player name in anything a visitor reads or hears (alt text and labels included);
- a quoted review of this site prints only while it is still published as it was read;
- pictures, recording and fonts: hashed names, kept for a year, byte ranges (iPhone Safari plays video only with them);
- the counter keeps daily totals only, drops Global Privacy Control / Do Not Track, unknown values, other origins and floods,
  survives a corrupt file and a read-only data dir, and never loses a count under 700 at once;
- 700 visitors at once get one body per angle and build nothing."""
import html
import http.client
import json
import re
import threading
import time
from concurrent.futures import ThreadPoolExecutor
from http.server import ThreadingHTTPServer
from pathlib import Path

import pytest

import ai_shield
import landing_funnel
import landing_multi2 as m2
import landing_v3
import legal
import plans
import reviews
import seo
import server
import start_v2
import workspace_api
from tests.test_ad_page_1218 import WORDS
from tests.test_landing_v3 import JOIN, WEEK, get, seed, srv  # noqa: F401

REAL_SCHEDULE = landing_funnel._schedule
ANGLES = ("v4_check", "v4_byhand", "v4_proof")
SITE = {5: "Love the stats n reasons behind each prop.", 10: "Not gonna ever find a tool like this anywhere else."}
# The two site reviews that are quoted, as https://propsgrader.com/api/reviews published them on 2026-12-21.
LIVE = [{"id": 5, "stars": 5, "title": "Best tool on da market",
         "body": "Love the stats n reasons behind each prop. Nothing guaranteed but this da go to when you need a slip im telln ya twin!"},
        {"id": 10, "stars": 5, "title": "Best Thing Ever", "body": "Not gonna ever find a tool like this anywhere else."}]
# Every player, team, match and app that can be read in the pictures of web/start: none may be in the page's words.
IN_PICTURES = ("skizzyee", "navi", "fire flux", "alberkaaa", "omar", "kalm", "modus", "niche", "barrett", "morez", "shead", "collins", "ckanic", "chaos emitters", "depo", "topson",
               "prizepicks", "underdog", "fanduel", "draftkings", "betrivers", "polymarket", "kalshi", "sleeper", "pick6")


class Srv:
    """What the builder reads from the server module: the two checkout links."""
    landing_monthly_url = staticmethod(lambda: JOIN)
    landing_weekly_url = staticmethod(lambda: WEEK)


@pytest.fixture(autouse=True)
def _fresh(monkeypatch, tmp_path):
    monkeypatch.setenv("CS2_DATA_DIR", str(tmp_path))
    for k in ("SCOUT_START_V2", "SCOUT_START_PAGE", "PLANS_SHOW", "PLANS_HIDE", "LANDING_PUBLIC_URL", "SCOUT_WHOP_PIXEL"):
        monkeypatch.delenv(k, raising=False)
    monkeypatch.setenv("SCOUT_SEO", "1")
    monkeypatch.setenv("LANDING_MONTHLY_URL", JOIN)
    monkeypatch.setenv("LANDING_WEEKLY_URL", WEEK)
    for k in ("SCOUT_SOCCER_ENABLED", "SCOUT_TENNIS_ENABLED", "SCOUT_DOTA_ENABLED", *(f"SCOUT_NEWSPORT_MEMBER_{s.upper()}" for s in m2.NEW)):
        monkeypatch.setenv(k, "1")                                      # the member tabs that are on in production
    monkeypatch.setattr(seo, "_CACHE", {})
    monkeypatch.setattr(seo, "_START2_FAIL", [0.0, 0.0])
    monkeypatch.setattr(landing_funnel, "_schedule", lambda: None)      # no timer threads in tests; flush() is called by hand
    landing_funnel.reset()
    yield
    landing_funnel.reset()


def build(angle=None, off=frozenset()):
    return start_v2.build(Srv, start_v2.angle_key(angle), off).decode("utf-8")


def text(s):
    """What a visitor reads or a screen reader says: the text, alt texts and labels."""
    s = re.sub(r"(?s)<(script|style)\b.*?</\1>", " ", s)
    spoken = " ".join(re.findall(r'(?:alt|aria-label|title|content)="([^"]*)"', s))
    return re.sub(r"\s+", " ", html.unescape(re.sub(r"<[^>]+>", " ", s) + " " + spoken))


@pytest.fixture
def live(srv, monkeypatch):  # noqa: F811
    """The real server on a local port, signed-out visitor."""
    monkeypatch.setenv("SCOUT_SEO", "1")
    monkeypatch.setattr(ThreadingHTTPServer, "request_queue_size", 2048)
    monkeypatch.setattr(server, "ADMIN_TOKEN", "admin-token-1221")
    seed(srv, monkeypatch, None, rv=None, recs=False)
    monkeypatch.setattr(reviews, "page_on", lambda: True)
    srv._store_result(("reviews_summary", reviews.GEN[0], str(reviews.db_path())), 200,
                      json.dumps({"summary": {"count": 15, "average": 5.0}}).encode(), 600, 600)      # the page of before reads this
    httpd = ThreadingHTTPServer(("127.0.0.1", 0), server.Handler)
    httpd.daemon_threads = True
    threading.Thread(target=httpd.serve_forever, daemon=True).start()
    yield httpd.server_address[1]
    httpd.shutdown()


def post(port, body, headers=None, path=landing_funnel.PATH):
    c = http.client.HTTPConnection("127.0.0.1", port, timeout=30)
    c.request("POST", path, body=body if isinstance(body, bytes) else json.dumps(body).encode(), headers=headers or {})
    r = c.getresponse()
    out = r.status, r.read()
    c.close()
    return out


def ev(e="view", a="none", pos="", plan="", v="v2"):
    return {"e": e, "v": v, "a": a, "pos": pos, "plan": plan}


def total(event=None):
    t = landing_funnel.admin_view()["totals"]
    return t.get(event, 0) if event else sum(t.values())


# -------------------------------------------------------------------------------------------------- the switch, the page of before

def test_switch_off_or_v1_link_or_a_failed_build_serves_the_page_of_before(live, monkeypatch):
    v1 = seo.start_page(JOIN, (15, 5.0))
    assert b"Which sport do you follow most?" in v1
    st, h, v2 = get(live, "/start")
    assert st == 200 and b"Check the numbers" in v2 and b"/start/a/" in v2 and b"Which sport do you follow most?" not in v2
    assert "noindex" in h.get("x-robots-tag", "") and b'<meta name="robots" content="noindex">' in v2
    for path in ("/start?v=1", "/start?v=1&angle=v4_check", "/start?utm_source=meta&angle=v4_check&v=1"):
        assert get(live, path)[2] == v1, path
    assert get(live, "/start?v=2")[2] == v2 and get(live, "/start?v=")[2] == v2
    pic = start_v2.asset("board-first-poster.webp")
    for off in ("0", "off", "no", "false"):
        monkeypatch.setenv("SCOUT_START_V2", off)
        assert get(live, "/start")[2] == v1 and get(live, "/start?angle=v4_check")[2] == v1, off
        assert get(live, pic)[0] == 200                                  # a page that is still open keeps its pictures
    monkeypatch.delenv("SCOUT_START_V2")
    assert get(live, "/start")[2] == v2
    monkeypatch.setattr(seo, "_CACHE", {})
    tries, real = [], start_v2.build

    def broken(*a, **k):
        tries.append(1)
        raise RuntimeError("template missing")
    monkeypatch.setattr(start_v2, "build", broken)
    st, h, body = get(live, "/start?angle=v4_check")
    assert st == 200 and body == v1 and "noindex" in h.get("x-robots-tag", "") and tries == [1]
    assert get(live, "/start?angle=v4_byhand")[2] == v1 and tries == [1]     # no new try for a few seconds: nothing piles up
    monkeypatch.setattr(start_v2, "build", real)                             # mended: the new page is back after the wait
    assert get(live, "/start")[2] == v1
    monkeypatch.setattr(seo, "_START2_FAIL", [0.0, 0.0])
    assert get(live, "/start")[2] == v2
    monkeypatch.setenv("SCOUT_START_PAGE", "0")                              # the page itself off: the route and its pictures are unknown
    assert not seo.handles("/start") and not seo.handles(pic)


def test_start_is_not_in_the_sitemap():
    assert seo.handles("/start") and "/start" not in seo.public_paths() and "/start" not in seo.sitemap_xml().decode()


# -------------------------------------------------------------------------------------------------------------- the ad angle

@pytest.mark.parametrize("angle", ANGLES + (None, "", "nope", "V4_CHECK", "none", "other", '"><script>alert(1)</script>'))
def test_headline_follows_the_angle_and_the_query_value_is_never_printed(angle):
    s = build(angle)
    a, b = start_v2.ANGLES.get(angle, start_v2.DEFAULT)
    key = start_v2.angle_key(angle)
    assert f'id="h1a">{a}</span>' in s and f'id="h1b">{b}</span>' in s and f"<title>Prop Grader · {a} {b}</title>" in s
    assert f'data-angle="{key}"' in s and key in landing_funnel.ANGLES
    if angle not in ANGLES and angle:
        assert "nope" not in s and "alert(1)" not in s and "V4_CHECK" not in s


def test_the_ad_angles_are_the_present_ads_and_tracking_is_left_in_the_address(live):
    st, h, body = get(live, "/start?utm_source=meta&utm_campaign=zz-camp&utm_content=v4&fbclid=FB123&angle=v4_check")
    assert st == 200 and "location" not in h and b"Stop tailing." in body        # no redirect: the address keeps the ad's parameters
    assert b"zz-camp" not in body and b"FB123" not in body
    assert body == get(live, "/start?angle=v4_check")[2]
    assert body.count(b"t.whop.tw") == seo.start_page(JOIN, None).count(b"t.whop.tw") > 0      # the same pixel, once
    assert body.count(b'whop.track("page")') == 1 and body.index(b"t.whop.tw") < body.index(b"</head>")
    assert b"globalPrivacyControl" in body


def test_pixel_switch(monkeypatch):
    monkeypatch.setenv("SCOUT_WHOP_PIXEL", "0")
    assert b"t.whop.tw" not in start_v2.page(server, "v4_check")[1]


# ------------------------------------------------------------------------------------------------------------- plans and links

def test_join_goes_to_the_real_plans_weekly_first_and_no_placeholder_is_left(monkeypatch):
    monkeypatch.delenv("LANDING_MONTHLY_URL")
    monkeypatch.delenv("LANDING_WEEKLY_URL")
    s = start_v2.build(server, "v4_check").decode()
    joins = re.findall(r'<a [^>]*data-ev="join_click"[^>]*>[^<]*</a>', s)
    got = [(re.search(r'data-pos="(\w+)"', a).group(1), re.search(r'data-plan="(\w+)"', a).group(1), re.search(r'href="([^"]+)"', a).group(1),
            re.search(r">([^<]+)<", a).group(1)) for a in joins]
    w, m = "https://whop.com/checkout/plan_4zOzRl7roBDFf", "https://whop.com/checkout/plan_8d2GVuU7671mD"
    assert [(p, k, u.rstrip("/"), t) for p, k, u, t in got] == [
        ("hero", "weekly", w, "Join for $9.99 a week"), ("plans_weekly", "weekly", w, "Join for $9.99 a week"),
        ("plans_monthly", "monthly", m, "Join for $24.99 a month"), ("close", "weekly", w, "Join for $9.99 a week"),
        ("sticky", "weekly", w, "Join for $9.99 a week")]
    assert {p for p, *_ in got} == set(landing_funnel.POSITIONS)
    assert "plan_llXQ8ebwMzfRd" not in s and "trial" not in s.lower()
    hrefs = set(re.findall(r'<a [^>]*href="([^"]+)"', s))
    assert {h for h in hrefs if h.startswith("#")} <= {"#main", "#top", "#proof"} and "{{" not in s and "asset:" not in s and "assets/" not in s
    for h in hrefs:
        if h.startswith("#"):
            assert f'id="{h[1:]}"' in s, h
    assert {"/reviews", "/auth/login", "/terms", "/privacy", "/contact"} <= hrefs
    assert s.count('data-ev="discord_click"') == 1 and start_v2.DISCORD in hrefs


@pytest.mark.parametrize("hide,left", [("weekly", ["monthly"]), ("monthly", ["weekly"])])
def test_a_plan_that_is_not_offered_is_not_shown(monkeypatch, hide, left):
    monkeypatch.setenv("PLANS_HIDE", hide)
    s = build()
    assert set(re.findall(r'data-plan="(\w+)"', s)) == set(left) and f'id="plans-{hide}"' not in s


def test_no_plan_to_offer_fails_the_build(monkeypatch):
    monkeypatch.setenv("PLANS_SHOW", "yearly")
    with pytest.raises(ValueError):
        build()


# ----------------------------------------------------------------------------------------------------------------- the claims

def test_the_rating_has_one_source(monkeypatch):
    avg, n, read = seo.WHOP_RATING
    for f in ("start2.html", "start2.css", "start2.js"):
        assert avg not in (seo.WEB / f).read_text(encoding="utf-8")
    assert avg not in Path(start_v2.__file__).read_text(encoding="utf-8")
    t = text(build())
    assert f"{avg} · {n} reviews on Whop" in t and f"from {n} reviews on Whop" in t and f"The whole 1Time Esports store, read {read}." in t.replace("\xa0", " ")
    monkeypatch.setattr(seo, "WHOP_RATING", ("4.71", "812", "Jan 3, 2027"))
    t = text(build()).replace("\xa0", " ")
    assert t.count("4.71") == 3 and avg not in t and t.count("812 reviews on Whop") == 2 and "read Jan 3, 2027." in t
    monkeypatch.setattr(seo, "WHOP_RATING", None)
    s = build()
    assert "on Whop" not in re.sub(r"Join on Whop", "", text(s)) and 'id="rate"' not in s and "Join for" in s


def test_wording_no_banned_word_and_no_name_from_the_pictures():
    for angle in ANGLES + (None,):
        t = text(build(angle))
        assert t.count("Gambling problem? Call 1-800-GAMBLER") == 1            # the one line that must say it
        t = t.replace("Gambling problem? Call 1-800-GAMBLER", "")
        assert not WORDS.search(t), WORDS.search(t)
        low = t.lower()
        assert not [w for w in IN_PICTURES if re.search(rf"\b{re.escape(w)}\b", low)]
        assert not re.search(r"\b(ai|roi|winners?|winning|sure thing|beat the|best odds|\+ev|risk.free|free money)\b", low)
        for p in re.findall(r"\d+(?:\.\d+)?%", re.sub(r"70% \(7 of 10\)", "", t)):
            assert re.fullmatch(r"\d\d\.\d%", p), p                            # a chance is printed to 0.1%


def test_sports_named_are_the_ones_whose_tab_is_on(monkeypatch):
    s = build()
    assert "Fourteen sports. " in text(s) and s.count('class="dup"') == 28
    monkeypatch.setenv("SCOUT_TENNIS_ENABLED", "0")
    monkeypatch.setenv("SCOUT_NEWSPORT_MEMBER_NHL", "0")
    t = text(build())
    assert "Twelve sports. " in t and "NBA, NFL, CS2 and 9 more sports." in t and "Fourteen" not in t and "ennis" not in t and "NHL" not in t


# ----------------------------------------------------------------------------------------------------------------- the quotes

def test_the_site_reviews_quoted_are_the_ones_that_were_read_whole():
    rows = {r["id"]: r for r in LIVE}
    site = [(q, s) for q, _b, s in start_v2.QUOTES if s]
    assert [s[0] for _q, s in site] == [5, 10]
    for q, (i, digest) in site:
        assert q == SITE[i] and rows[i]["body"].startswith(q) and start_v2.review_digest(rows[i]) == digest
    assert [q for q, _b, s in start_v2.QUOTES if not s] == ["The best tool in the world", "The best around! Insane value"]
    t = text(build())
    assert all(f"“{q}”" in t for q, _b, _s in start_v2.QUOTES)


def test_a_site_review_is_quoted_only_while_it_is_published_as_it_was_read(srv, monkeypatch):  # noqa: F811
    monkeypatch.setattr(reviews, "page_on", lambda: True)
    assert start_v2.gone(srv) == frozenset()                                    # no review store here (a preview): nothing is taken away
    ids = {}
    for r in LIVE:
        ids[r["id"]] = reviews.upsert(f"u-{r['id']}", "Member", {k: r[k] for k in ("stars", "title", "body")})[0]["id"]
    q = tuple((w, b, s and (ids[s[0]], s[1])) for w, b, s in start_v2.QUOTES)
    monkeypatch.setattr(start_v2, "QUOTES", q)
    assert start_v2.gone(srv) == frozenset()
    reads, real = [], reviews.public_by_ids
    monkeypatch.setattr(reviews, "public_by_ids", lambda i: reads.append(1) or real(i))
    for _ in range(5):
        assert start_v2.gone(srv) == frozenset()
    assert len(reads) <= 1                                                      # one shared read, not one per visitor
    reviews.upsert("u-10", "Member", {"stars": 5, "title": "Best Thing Ever", "body": "Not gonna ever find a tool like this anywhere else. Went 5-0."})
    body = start_v2.page(srv, "v4_check")[1].decode()                           # edited by its member
    assert SITE[10] not in body and SITE[5] in body and "Went 5-0" not in body and 'style="--q:2"' in body
    con = reviews._connect()
    con.execute("UPDATE reviews SET hidden=1 WHERE id=?", (ids[5],))
    con.commit()
    con.close()
    reviews.GEN[0] += 1                                                         # what the moderator's own write does
    body = start_v2.page(srv, "v4_check")[1].decode()
    assert SITE[5] not in body and SITE[10] not in body and "The best around! Insane value" in body and 'style="--q:1"' in body

    def broken(_ids):
        raise OSError("locked")
    monkeypatch.setattr(reviews, "public_by_ids", broken)
    reviews.GEN[0] += 1
    assert start_v2.gone(srv) == frozenset()                                    # a failed read takes nothing away
    monkeypatch.setattr(reviews, "page_on", lambda: False)
    assert len(start_v2.gone(srv)) == 2                                         # the reviews page is off: neither is published


# ------------------------------------------------------------------------------------------------- pictures, recording and fonts

def test_every_file_the_page_names_is_served_hashed_for_a_year_and_nothing_else_is_in_the_folder(live):
    s = get(live, "/start")[2].decode()
    named = set(re.findall(r"/start/a/[a-z0-9.-]+", s))
    assert named == {u for u, *_ in start_v2.assets().values()}                  # no file in web/start that no page asks for
    for u in named:
        st, h, body = get(live, u)
        name = re.sub(r"\.[0-9a-f]{12}(?=\.\w+$)", "", u.rsplit("/", 1)[1])
        assert st == 200 and body == (start_v2.MEDIA / name).read_bytes() and int(h["content-length"]) == len(body), u
        assert h["cache-control"] == "public, max-age=31536000, immutable" and h["accept-ranges"] == "bytes" and h["x-content-type-options"] == "nosniff"
        assert h["content-type"].startswith(start_v2.TYPES[Path(name).suffix]) and "content-encoding" not in h
        assert get(live, u, {"If-None-Match": h["etag"]})[0] == 304
    u = start_v2.asset("board-first.mp4")
    old = re.sub(r"\.[0-9a-f]{12}\.", ".0123456789ab.", u)
    st, h, body = get(live, old)                                                # a page left open across a deploy
    assert st == 200 and h["cache-control"] == "public, max-age=60"
    for bad in ("/start/a/", "/start/a/board-first.mp4", "/start/a/nope.0123456789ab.webp", "/start/a/../start2.html", "/start/a/FONT-LICENSE.0123456789ab.txt",
                "/start/a/%2e%2e%2fseo.0123456789ab.py"):
        assert get(live, bad)[0] == 404, bad


def test_byte_ranges(live):
    u, data = start_v2.asset("board-first.mp4"), (start_v2.MEDIA / "board-first.mp4").read_bytes()
    n = len(data)
    for rng, a, b in (("bytes=0-1", 0, 1), ("bytes=0-", 0, n - 1), (f"bytes={n - 10}-{n + 500}", n - 10, n - 1), ("bytes=-7", n - 7, n - 1), ("bytes=100-199", 100, 199)):
        st, h, body = get(live, u, {"Range": rng})
        assert (st, h["content-range"], body) == (206, f"bytes {a}-{b}/{n}", data[a:b + 1]), rng
        assert int(h["content-length"]) == b - a + 1 and h["accept-ranges"] == "bytes" and "immutable" in h["cache-control"]
    for rng in (f"bytes={n}-", "bytes=-0"):
        st, h, body = get(live, u, {"Range": rng})
        assert (st, h["content-range"], body) == (416, f"bytes */{n}", b""), rng
    for rng in ("bytes=5-2", "bytes=0-1,4-5", "items=0-1", "bytes=-", "junk"):    # not one plain range: the whole file
        assert get(live, u, {"Range": rng})[::2] == (200, data), rng
    etag = get(live, u)[1]["etag"]
    assert get(live, u, {"Range": "bytes=0-1", "If-Range": etag})[0] == 206
    assert get(live, u, {"Range": "bytes=0-1", "If-Range": '"other"'})[0] == 200


def test_the_still_is_preloaded_and_the_first_screen_is_under_900_kb():
    s = build("v4_check")
    pic = start_v2.asset("board-first-poster.webp")
    assert re.search(rf'<link rel="preload" as="image"[^>]*href="{re.escape(pic)}"[^>]*fetchpriority="high"', s) and f'src="{pic}"' in s
    for tag in re.findall(r"<img [^>]*>", s):
        assert re.search(r'\bwidth="\d+"', tag) and re.search(r'\bheight="\d+"', tag), tag        # room is kept: no layout shift
        assert pic in tag or 'loading="lazy"' in tag, tag
    size = {n: len(d) for n, (_u, d, *_r) in start_v2.assets().items()}
    fonts = sum(v for k, v in size.items() if k.endswith(".woff2"))
    phone = len(s.encode()) + fonts + size["board-first-poster.webp"] + size["board-first.mp4"]
    assert phone < 850_000 and phone + size["nba-board.webp"] + size["dota-board.webp"] < 950_000     # before gzip: 913 KB on the wire, desktop


def test_whole_without_its_script():
    s = build()
    body = re.sub(r"(?s)<script>.*?</script>", "", s)
    assert body.count("<h1") == 1 and "Check the numbers" in body and "class=\"js\"" not in s and "<noscript" not in s
    css = re.search(r"(?s)<style>(.*?)</style>", s).group(1)
    assert "prefers-reduced-motion:reduce" in css.replace(" ", "")
    for rule in re.findall(r"([^{}]*)\{([^{}]*)\}", css):                        # nothing waits hidden for the script
        if ".rv" in rule[0]:
            assert "opacity:0" not in rule[1].replace(" ", "") and "visibility" not in rule[1], rule


# ------------------------------------------------------------------------------------------------------------------ capacity

def test_700_visitors_across_the_angles_get_one_body_each_and_build_nothing(live, monkeypatch):
    builds, reads, real = [], [], start_v2.build
    monkeypatch.setattr(start_v2, "build", lambda *a, **k: builds.append(1) or real(*a, **k))
    monkeypatch.setattr(workspace_api, "snapshot", lambda *a, **k: reads.append(1) or {"body": None})
    paths = ["/start", "/start?angle=v4_check", "/start?angle=v4_byhand", "/start?angle=v4_proof", "/start?angle=zzz"]
    want = {}
    for p in paths:
        st, h, want[p] = get(live, p)
        assert st == 200 and "noindex" in h.get("x-robots-tag", "")
    assert len(set(want.values())) == 5 and len(builds) == 5

    def one(i):
        p = paths[i % 5] if i % 7 else f"/start?angle=junk{i}"                   # a spread of made-up values too
        for attempt in range(3):
            try:
                return p, get(live, p)
            except OSError:
                time.sleep(0.2 * (attempt + 1))
        return p, get(live, p)

    t0 = time.time()
    with ThreadPoolExecutor(max_workers=700) as pool:
        out = list(pool.map(one, range(700)))
    took = time.time() - t0
    assert all(st == 200 for _p, (st, _h, _b) in out)
    for p, (_st, _h, body) in out:
        assert body == want[p if p in want else "/start?angle=zzz"], p           # never another visitor's angle
    assert len(builds) == 5 and reads == [] and len(seo._CACHE) <= 6 and took < 60, took
    etag = out[1][1][1].get("etag")
    assert etag and get(live, out[1][0], {"If-None-Match": etag})[0] == 304


def test_700_phones_on_one_address_get_the_recording_and_are_never_put_in_cooldown(live, monkeypatch):
    """One mobile-carrier address in front of 700 phones, with the live service's own defaults (the attack shield among them)."""
    env = {}
    server.apply_default_flags(env)
    assert env["SCOUT_AI_SHIELD"] == "1"
    for k, v in env.items():
        monkeypatch.setenv(k, v)
    ai_shield.reset()
    u, data = start_v2.asset("board-first.mp4"), (start_v2.MEDIA / "board-first.mp4").read_bytes()
    who = {"X-Forwarded-For": "203.0.113.9"}

    def one(i):
        for attempt in range(4):
            try:
                return get(live, u, {**who, "Range": "bytes=0-1" if i % 2 else "bytes=0-65535"})
            except OSError:
                time.sleep(0.2 * (attempt + 1))
        return get(live, u)
    t0 = time.time()
    with ThreadPoolExecutor(max_workers=700) as pool:
        out = list(pool.map(one, range(700)))
    assert all(st == 206 and data.startswith(b) for st, _h, b in out) and time.time() - t0 < 60
    monkeypatch.setenv("SCOUT_START_V2", "0")                                   # switched off with those pages still open
    assert {post(live, ev("view"), who)[0] for _ in range(ai_shield.AUTH_FAIL_LIMIT + 5)} == {204}
    assert get(live, "/start", who)[0] == 200 and get(live, u, who)[0] == 200 and ai_shield.stats()["total_blocks"] == 0
    ai_shield.reset()


def test_frame_and_security_headers_are_the_ones_the_page_of_before_has(live, monkeypatch):
    for csp in ("0", "1"):
        monkeypatch.setenv("SCOUT_CSP", csp)
        skip = {"date", "etag", "content-length", "x-request-id", "server-timing"}
        a = {k: v for k, v in get(live, "/start?v=1")[1].items() if k not in skip}
        b = {k: v for k, v in get(live, "/start")[1].items() if k not in skip}
        assert a == b, csp


# ------------------------------------------------------------------------------------------------------------ the counter

@pytest.mark.parametrize("doc,ok", [
    (ev("view"), True), (ev("view", "other"), True), (ev("discord_click", "v4_proof"), True), (ev("sport_tap", "v4_check"), False),
    (ev("join_click", "v4_byhand", "hero", "weekly"), True), (ev("join_click", "none", "sticky", "monthly"), True),
    (ev("join_click", "none", "plans_weekly", "weekly"), True), (ev("join_click", "none", "plans_monthly", "monthly"), True),
    (ev("join_click", "none", "close", "weekly"), True), (ev("view", v="v1"), False),
    (ev("join_click", "none", "plans_weekly", "monthly"), False), (ev("join_click", "none", "", "weekly"), False),
    (ev("join_click", "none", "hero", ""), False), (ev("join_click", "none", "hero", "yearly"), False),
    (ev("join_click", "none", "header", "weekly"), False), (ev("view", "none", "hero", "weekly"), False),
    (ev("view", "v4_new"), False), (ev("view", "<script>"), False), (ev("purchase"), False), (ev("view", v="v3"), False),
    ({**ev("view"), "ip": "1.2.3.4"}, False), ({**ev("view"), "ua": "x"}, False), ({"e": "view"}, False),
    ({"e": ["view"], "v": "v2", "a": "none"}, False), ({"e": "view", "v": "v2", "a": "none", "pos": 1}, False),
    ([ev("view")], False), ("view", False), (None, False), (7, False)])
def test_only_whitelisted_values_are_counted(doc, ok):
    assert (landing_funnel.clean(doc) is not None) == ok
    assert landing_funnel.record(json.dumps(doc).encode(), "10.0.0.1", {}) == ("ok" if ok else "bad")
    assert total() == (1 if ok else 0)


def test_daily_totals_only_and_privacy_signals_origins_and_junk_are_dropped(tmp_path):
    rec = landing_funnel.record
    for _ in range(3):
        assert rec(json.dumps(ev("view", "v4_check")).encode(), "10.0.0.1", {"Host": "propsgrader.com", "Origin": "https://propsgrader.com"}) == "ok"
    assert rec(json.dumps(ev("join_click", "v4_check", "hero", "weekly")).encode(), "10.0.0.2", {"User-Agent": "UA-secret", "Cookie": "c=secret",
                                                                                                  "Referer": "https://ref.example/secret"}) == "ok"
    assert rec(json.dumps(ev("view")).encode(), "10.0.0.3", {"Sec-GPC": "1"}) == "private"
    assert rec(json.dumps(ev("view")).encode(), "10.0.0.3", {"DNT": "1"}) == "private"
    assert rec(json.dumps(ev("view")).encode(), "10.0.0.3", {"DNT": "0"}) == "ok"
    assert rec(json.dumps(ev("view")).encode(), "10.0.0.3", {"Host": "propsgrader.com", "Origin": "https://evil.example"}) == "origin"
    assert rec(json.dumps(ev("view")).encode(), "10.0.0.3", {"Sec-Fetch-Site": "cross-site"}) == "origin"
    # the same site under its other names is not "another origin": the canonical host, a port-443 or mixed-case Host, a proxy's Host
    for hdr in ({"Host": "cs2-scout.onrender.com", "Origin": "https://propsgrader.com"}, {"Host": "PropsGrader.com:443", "Origin": "https://propsgrader.com"},
                {"Host": "10.2.3.4:10000", "X-Forwarded-Host": "cs2-scout.onrender.com", "Origin": "https://cs2-scout.onrender.com"}):
        assert landing_funnel.same_origin(hdr), hdr
    for hdr in ({"Host": "propsgrader.com", "Origin": "https://propsgrader.com.evil.example"}, {"Host": "propsgrader.com", "Origin": "null"},
                {"Host": "propsgrader.com", "Origin": "https://[bad"}):
        assert not landing_funnel.same_origin(hdr), hdr
    for junk in (b"", b"{", b"\xff\xfe", b"[" * 200, b'{"e":"view","v":"v2","a":"none","pos":"","plan":"","x":"' + b"y" * 100 + b'"}'):
        assert rec(junk, "10.0.0.4", {}) == "bad"
    assert landing_funnel.flush() is True
    raw = (tmp_path / landing_funnel.FILE).read_text(encoding="utf-8")
    day = time.strftime("%Y-%m-%d", time.gmtime())
    assert json.loads(raw)["days"] == {day: {"v2|none|view||": 1, "v2|v4_check|join_click|hero|weekly": 1, "v2|v4_check|view||": 3}}
    for secret in ("10.0.0", "UA-secret", "secret", "ref.example", "propsgrader.com"):
        assert secret not in raw                                         # no address, user agent, cookie, referrer or host
    assert list(tmp_path.glob("*.tmp")) == []                            # the temp file was renamed into place
    view = landing_funnel.admin_view()
    assert view["totals"] == {"view": 4, "join_click": 1} and view["storage"]["pending"] is False and view["storage"]["error"] is None
    [d] = view["days"]
    pg = {(p["variant"], p["angle"]): p for p in d["pages"]}[("v2", "v4_check")]
    assert d["date"] == day and pg["views"] == 3 and pg["join_weekly"] == 1 and pg["join_by_position"] == {"hero": 1}
    assert "10.0.0" not in json.dumps(view)


def test_rate_limit_is_per_address_in_memory_and_resets_each_minute(monkeypatch):
    now = [1_000_000.0]
    monkeypatch.setattr(landing_funnel, "_minute", lambda: int(now[0] // 60))
    body = json.dumps(ev("discord_click")).encode()
    got = [landing_funnel.record(body, "10.9.9.9", {}) for _ in range(landing_funnel.PER_MIN + 25)]
    assert got.count("ok") == landing_funnel.PER_MIN and got[-25:] == ["rate"] * 25
    assert landing_funnel.record(body, "10.9.9.8", {}) == "ok"            # another address is not held back
    now[0] += 61
    assert landing_funnel.record(body, "10.9.9.9", {}) == "ok" and list(landing_funnel._RATE["hits"]) == ["10.9.9.9"]
    assert total() == landing_funnel.PER_MIN + 2
    monkeypatch.setattr(landing_funnel, "RATE_MAX", 3)                    # the address table is bounded
    now[0] += 61
    assert [landing_funnel.record(body, f"10.1.1.{i}", {}) for i in range(5)] == ["ok", "ok", "ok", "rate", "rate"]


def test_corrupt_file_read_only_dir_and_restart(tmp_path, monkeypatch):
    f = tmp_path / landing_funnel.FILE
    body = json.dumps(ev("view")).encode()
    f.write_bytes(b'{"days": {"2026-12-20": {"v2|none|view||": 5')        # cut off mid-write by something else
    assert landing_funnel.record(body, "10.0.0.1", {}) == "ok" and total() == 1
    assert not f.exists() and (tmp_path / (landing_funnel.FILE + ".corrupt")).exists()       # set aside, never fatal
    assert landing_funnel.flush() is True and json.loads(f.read_text())["days"]
    # a tampered file: unknown days, keys and counts are left out when it is read back
    day = time.strftime("%Y-%m-%d", time.gmtime())
    f.write_text(json.dumps({"days": {day: {"v2|none|view||": 4, "v2|<b>|view||": 9, "v2|none|view||x": 2, "v2|none|discord_click||": -3,
                                            "v2|other|view||": "7"}, "yesterday": {"v2|none|view||": 1}, "2026-12-01": "x"}}))
    landing_funnel.reset()                                                # a restart: the file's totals are read back first
    assert landing_funnel.record(body, "10.0.0.1", {}) == "ok"
    assert landing_funnel.admin_view()["days"][0]["rows"] == [{"variant": "v2", "angle": "none", "event": "view", "position": "", "plan": "", "count": 5}]
    # a data dir that cannot be written: counting goes on in memory, the admin answer says so, nothing raises
    real = landing_funnel.os.replace

    def denied(*a, **k):
        raise PermissionError("read-only file system")
    monkeypatch.setattr(landing_funnel.os, "replace", denied)
    assert landing_funnel.flush() is False and landing_funnel.record(body, "10.0.0.1", {}) == "ok"
    view = landing_funnel.admin_view()
    assert view["totals"] == {"view": 6} and view["storage"]["pending"] is True and "PermissionError" in view["storage"]["error"]
    assert list(tmp_path.glob("*.tmp")) == [] and json.loads(f.read_text())["days"][day]["v2|none|view||"] == 4   # the old file is whole
    monkeypatch.setattr(landing_funnel.os, "replace", real)
    assert landing_funnel.flush() is True and json.loads(f.read_text())["days"][day] == {"v2|none|view||": 6}
    # a file that exists but cannot be read is never written over; once it reads again its totals are added, none lost
    landing_funnel.reset()
    read = Path.read_bytes
    monkeypatch.setattr(Path, "read_bytes", lambda self: (_ for _ in ()).throw(PermissionError("denied")))
    assert landing_funnel.record(body, "10.0.0.1", {}) == "ok" and landing_funnel.flush() is False and total() == 1
    monkeypatch.setattr(Path, "read_bytes", read)
    assert json.loads(f.read_text())["days"][day] == {"v2|none|view||": 6}
    assert landing_funnel.flush() is False                               # the read is tried again only after a wait
    landing_funnel._ST["read_after"] = 0.0
    assert landing_funnel.flush() is True and json.loads(f.read_text())["days"][day] == {"v2|none|view||": 7}


def test_the_timer_writes_the_file_once_after_counting(tmp_path, monkeypatch):
    monkeypatch.setattr(landing_funnel, "_schedule", REAL_SCHEDULE)       # the real one-shot timer
    monkeypatch.setattr(landing_funnel, "FLUSH_S", 0.05)
    started = threading.active_count()
    for _ in range(20):
        assert landing_funnel.record(json.dumps(ev("view")).encode(), "10.0.0.1", {}) == "ok"
    assert threading.active_count() <= started + 1                        # one pending write, however many events
    for _ in range(100):
        if (tmp_path / landing_funnel.FILE).exists():
            break
        time.sleep(0.02)
    assert sum(json.loads((tmp_path / landing_funnel.FILE).read_text())["days"].popitem()[1].values()) == 20
    landing_funnel.reset()


def test_a_timer_that_could_not_start_or_never_ran_is_started_again_by_the_next_event(tmp_path, monkeypatch):
    """Before this, one failed Timer.start ('can't start new thread' under a thread spike) left the pending flag set for good:
    no later event scheduled a write, and every count was lost at the next restart."""
    calls = []

    def schedule():
        calls.append(1)
        if len(calls) == 1:
            raise RuntimeError("can't start new thread")
    monkeypatch.setattr(landing_funnel, "_schedule", schedule)
    one = json.dumps(ev("view")).encode()
    assert landing_funnel.record(one, "10.0.0.1", {}) == "ok" and total("view") == 1          # counted, and said so
    assert landing_funnel._ST["timer"] is False and "can't start new thread" in landing_funnel.admin_view()["storage"]["error"]
    assert landing_funnel.record(one, "10.0.0.1", {}) == "ok" and len(calls) == 2              # the next event tries again
    assert landing_funnel._ST["timer"] is True
    for _ in range(5):
        landing_funnel.record(one, "10.0.0.1", {})
    assert len(calls) == 2 and total("view") == 7                                              # one pending write, not one per event
    landing_funnel._timed()                                                                    # the timer fires: the file has them all
    assert sum(json.loads((tmp_path / landing_funnel.FILE).read_text())["days"].popitem()[1].values()) == 7
    assert landing_funnel.admin_view()["storage"]["error"] is None and landing_funnel._ST["timer"] is False
    # a timer that was started but never ran (its thread died): overdue by more than 4 x FLUSH_S, the next event starts another
    landing_funnel.record(one, "10.0.0.1", {})
    assert len(calls) == 3
    landing_funnel.record(one, "10.0.0.1", {})
    assert len(calls) == 3
    landing_funnel._ST["timer_at"] -= 4 * landing_funnel.FLUSH_S + 1
    landing_funnel.record(one, "10.0.0.1", {})
    assert len(calls) == 4 and total("view") == 10


def test_post_route_body_cap_switches_privacy_headers_and_admin_read(live, monkeypatch):
    assert post(live, ev("view", "v4_check")) == (204, b"")
    assert post(live, ev("join_click", "v4_check", "hero", "weekly"), {"Origin": f"http://127.0.0.1:{live}"}) == (204, b"")
    assert total() == 2
    for hdr in ({"Sec-GPC": "1"}, {"DNT": "1"}, {"Origin": "https://evil.example"}, {"X-Load-Test": "admin-token-1221"}):
        assert post(live, ev("view"), hdr) == (204, b"")                 # the same answer, nothing counted
    assert post(live, b"not json") == (204, b"") and post(live, ev("view", "made_up")) == (204, b"") and post(live, b"") == (204, b"")
    assert total() == 2
    st, body = post(live, b"x" * (landing_funnel.MAX_BODY + 1))
    assert st == 413 and total() == 2                                    # over the cap: refused unread
    assert post(live, json.dumps(ev("view")).encode().ljust(landing_funnel.MAX_BODY))[0] == 204 and total() == 3
    # the admin read: the token every /admin route takes; nothing without it
    assert get(live, landing_funnel.ADMIN_PATH)[0] != 200 and get(live, landing_funnel.ADMIN_PATH + "?token=wrong")[0] != 200
    st, _h, body = get(live, landing_funnel.ADMIN_PATH, {"X-Admin-Token": "admin-token-1221"})
    doc = json.loads(body)
    assert st == 200 and doc["totals"] == {"view": 2, "join_click": 1}
    pages = {p["angle"]: p for p in doc["days"][0]["pages"]}
    assert pages["v4_check"]["join_by_position"] == {"hero": 1} and pages["v4_check"]["views"] == 1 and pages["none"]["views"] == 1
    assert "127.0.0.1" not in body.decode()
    # switched off: a page still open gets the same quiet answer (never a 403, which ai_shield counts), nothing is counted
    for k in ("SCOUT_START_V2", "SCOUT_START_PAGE", "SCOUT_SEO"):
        monkeypatch.setenv(k, "0")
        assert post(live, ev("view"))[0] == 204 and total() == 3
        monkeypatch.delenv(k) if k != "SCOUT_SEO" else monkeypatch.setenv(k, "1")
    assert post(live, ev("view"))[0] == 204 and total() == 4


def test_700_posts_at_once_lose_no_count_and_the_page_still_serves(live, tmp_path, monkeypatch):
    positions = [("hero", "weekly"), ("sticky", "weekly"), ("plans_weekly", "weekly"), ("plans_monthly", "monthly"), ("close", "weekly")]

    def one(i):
        doc = ev("join_click", ANGLES[i % 3], *positions[i % 5]) if i % 2 else ev("view", ANGLES[i % 3])
        hdr = {"X-Forwarded-For": f"10.{i // 250}.{i % 250}.7"}           # 700 visitors: the last hop is the address counted
        for attempt in range(3):
            try:
                return post(live, doc, hdr)[0]
            except OSError:
                time.sleep(0.2 * (attempt + 1))
        return post(live, doc, hdr)[0]

    t0 = time.time()
    with ThreadPoolExecutor(max_workers=700) as pool:
        out = list(pool.map(one, range(700)))
    took = time.time() - t0
    assert out == [204] * 700 and took < 60, took
    view = landing_funnel.admin_view()
    assert view["totals"] == {"view": 350, "join_click": 350}             # every one counted once
    assert sum(r["count"] for d in view["days"] for r in d["rows"]) == 700
    assert landing_funnel.flush() is True
    saved = json.loads((tmp_path / landing_funnel.FILE).read_text())["days"]
    assert sum(n for ks in saved.values() for n in ks.values()) == 700 and len(next(iter(saved.values()))) <= 18
    assert get(live, "/start?angle=v4_check")[0] == 200
    # one address flooding is cut off at the limit; everyone else is still counted
    monkeypatch.setattr(landing_funnel, "_minute", lambda: 1)
    flood = [post(live, ev("view"), {"X-Forwarded-For": "10.250.0.1"})[0] for _ in range(landing_funnel.PER_MIN + 10)]
    assert flood == [204] * len(flood) and total() == 700 + landing_funnel.PER_MIN


def test_the_page_and_its_counter_work_under_the_content_security_policy(live, monkeypatch):
    monkeypatch.setenv("SCOUT_CSP", "1")
    st, h, body = get(live, "/start?angle=v4_check")
    policy = h["content-security-policy"]
    s = body.decode("utf-8")
    assert st == 200 and "script-src 'self' 'unsafe-inline'" in policy and "connect-src 'self'" in policy
    assert not re.search(r"<script[^>]+src=", s) and not re.search(r'<link[^>]+rel="stylesheet"', s)   # inline, as the page of before
    assert "sendBeacon('/api/landing_funnel'" in s and landing_funnel.PATH == "/api/landing_funnel"   # same origin: connect-src 'self'
    assert "navigator.globalPrivacyControl||navigator.doNotTrack===" in s.replace(" ", "")              # the Whop Pixel's own rule
    assert all(u == "/favicon-96.png" or u.startswith(("/start/a/", "data:image/webp;base64,")) for u in re.findall(r"url\(([^)]+)\)", s))      # font-src, img-src 'self' data:
    assert post(live, ev("view", "v4_check"))[0] == 204 and total() == 1


def test_privacy_page_says_what_the_counter_keeps():
    t = re.sub(r"\s+", " ", re.sub(r"<[^>]+>", " ", legal.page("/privacy").decode("utf-8")))
    assert "no third-party analytics scripts" in t and "no analytics scripts." not in t   # the old sentence would now be untrue
    assert "Our offer page counts page views and button taps as anonymous daily totals: no IP address, cookie or per-visit record is saved, " \
           "and nothing is counted when your browser sends a Global Privacy Control or Do Not Track signal." in t
