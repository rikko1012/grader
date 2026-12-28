"""seo-1210 (owner 2026-12-10: "Now improve our SEO for propsgrader.com"): seo.py + its hooks in server.py and landing_v3.py.

- SCOUT_SEO on (server.DEFAULT_ON): canonical / og:url / og:image name https://propsgrader.com unless LANDING_PUBLIC_URL says
  otherwise (never PUBLIC_URL, the Whop sign-in origin); the landing carries JSON-LD (Organization, WebSite, SoftwareApplication,
  FAQPage = its own visible FAQ), icon links and footer links to the sport pages; /robots.txt, /sitemap.xml, the icons, the
  manifest and one public page per sport that is on;
- X-Robots-Tag: public pages are indexable on the canonical host only (noindex on the Render host); member board, app, admin,
  api, auth (/auth/me) and preview answers are noindex on every host; static files carry none; a 304 carries the same header;
  redirects (/auth/login, the Whop callback's 302) carry no tag (never indexed; /auth/ is disallowed in robots.txt);
- HEAD answers the public pages without a body (crawlers); since qa-1210 tools-14 every page answers HEAD as its GET with no body
  and the sign-in steps (/auth/...) answer 405;
- SCOUT_SEO off: the new paths give the unknown-route answer, no X-Robots-Tag anywhere (HEAD included), the landing has none of it;
- the sport pages: unique title / description / H1, canonical, BreadcrumbList, internal links, the Monthly checkout, no live
  number (no chance, no grade, no pick) and none of the landing's banned words or claims."""
import html
import http.client
import json
import re
import threading
from http.server import ThreadingHTTPServer

import pytest

import landing_v3
import plans
import seo
import server
import whop_auth
from tests.test_landing_pro import CLAIMS
from tests.test_landing_v3 import JOIN, board, seed, srv, wait_builder  # noqa: F401
from tests.test_landing_words import hits, words

RENDER = "cs2-scout.onrender.com"
BRAND = "propsgrader.com"
SPORT_PATHS = ("/cs2-props", "/lol-props", "/nba-props", "/nfl-props", "/soccer-props", "/tennis-props")
NEW_PATHS = SPORT_PATHS + ("/robots.txt", "/sitemap.xml", "/favicon.ico", "/apple-touch-icon.png", "/icon-192.png", "/icon-512.png",
                           "/site.webmanifest")


@pytest.fixture
def site(srv, monkeypatch):
    """The page that ships: the story landing with the upgrade pass, six sports, SCOUT_SEO on."""
    monkeypatch.setenv("SCOUT_LANDING_STORY", "1")
    for k in ("SCOUT_LANDING_FEATURES", "SCOUT_LANDING_HERO", "SCOUT_LANDING_PRO", "SCOUT_LANDING_AD", "LANDING_PUBLIC_URL"):
        monkeypatch.delenv(k, raising=False)
    monkeypatch.setenv("SCOUT_SOCCER_ENABLED", "1")
    monkeypatch.setenv("SCOUT_TENNIS_ENABLED", "1")
    monkeypatch.setenv("PUBLIC_URL", "https://" + RENDER)
    monkeypatch.setenv("SCOUT_SEO", "1")
    monkeypatch.setattr(seo, "_CACHE", {})
    seed(srv, monkeypatch, board())
    landing_v3.reset()
    yield srv
    wait_builder()
    landing_v3.reset()


@pytest.fixture
def live(site):
    httpd = ThreadingHTTPServer(("127.0.0.1", 0), server.Handler)
    httpd.daemon_threads = True
    threading.Thread(target=httpd.serve_forever, daemon=True).start()
    yield httpd.server_address[1]
    httpd.shutdown()


def req(port, path, host=BRAND, method="GET", headers=None):
    c = http.client.HTTPConnection("127.0.0.1", port, timeout=30)
    c.request(method, path, headers={"Host": host, **(headers or {})})
    r = c.getresponse()
    body = r.read()
    c.close()
    return r.status, {k.lower(): v for k, v in r.getheaders()}, body


def ld(page):
    s = page.decode("utf-8") if isinstance(page, bytes) else page
    return [json.loads(x) for x in re.findall(r'(?s)<script type="application/ld\+json">(.*?)</script>', s)]


def visible(s):
    s = re.sub(r"(?s)<(script|style)\b.*?</\1>", " ", s)
    return re.sub(r"\s+", " ", html.unescape(re.sub(r"<[^>]+>", " ", s)))


# ------------------------------------------------------------------------------------------------------------------ flag

def test_default_on_for_the_running_server_and_render_zero_wins():
    assert "SCOUT_SEO" in server.DEFAULT_ON
    env = {"SCOUT_SEO": "0"}
    server.apply_default_flags(env)
    assert env["SCOUT_SEO"] == "0"
    env = {}
    server.apply_default_flags(env)
    assert env["SCOUT_SEO"] == "1"


def test_flag_off_new_paths_are_the_unknown_route_answer_and_no_header_anywhere(site, monkeypatch):
    monkeypatch.setenv("SCOUT_SEO", "0")
    landing_v3.reset()
    httpd = ThreadingHTTPServer(("127.0.0.1", 0), server.Handler)
    httpd.daemon_threads = True
    threading.Thread(target=httpd.serve_forever, daemon=True).start()
    port = httpd.server_address[1]
    try:
        unknown = req(port, "/no-such-page-1210")
        drop = {"date", "x-scout-build"}
        for p in NEW_PATHS:
            if p in server.SITE_ICONS:                  # favicon-1210 serves the icon set on main whatever SCOUT_SEO says
                continue
            st, h, body = req(port, p)
            assert (st, body) == (unknown[0], unknown[2]), p
            assert {k: v for k, v in h.items() if k not in drop} == {k: v for k, v in unknown[1].items() if k not in drop}, p
        for p in ("/", "/reviews", "/api/board", "/auth/me", "/no-such-page-1210", "/landing/og.png"):
            for host in (BRAND, RENDER):
                assert "x-robots-tag" not in req(port, p, host)[1], (p, host)
        page = req(port, "/")[2]
        assert b"ld+json" not in page and b"foot-sp" not in page          # icon links come from the templates on main (favicon-1210)
        assert b'<link rel="canonical" href="https://cs2-scout.onrender.com/">' in page           # main's rule: PUBLIC_URL
        st, h, body = req(port, "/", method="HEAD")
        assert st == 200 and body == b"" and "x-robots-tag" not in h      # tools-14: HEAD works whatever SCOUT_SEO says
    finally:
        httpd.shutdown()


def test_flag_off_landing_bytes_and_cache_key_are_mains(site, monkeypatch):
    on = landing_v3.build(site, JOIN, fetch=False)
    monkeypatch.setenv("SCOUT_SEO", "0")
    off = landing_v3.build(site, JOIN, fetch=False)
    # the flag-off page is the flag-on page with exactly the seo additions taken out and main's canonical base
    stripped = on.decode()
    stripped = stripped.replace(seo.head_links(), "")
    stripped = re.sub(r'<script type="application/ld\+json">.*?</script><style>' + re.escape(seo.FOOT_CSS) + "</style>", "", stripped, flags=re.S)
    stripped = re.sub(r'<nav class="foot-sp" aria-label="Sports">.*?</nav>', "", stripped, flags=re.S)
    stripped = stripped.replace("https://propsgrader.com", "https://" + RENDER)
    assert stripped.encode() == off
    landing_v3.reset()
    landing_v3.page(site, JOIN)
    assert len(landing_v3._STATE["key"]) == 8                  # main's key tuple: nothing appended with the flag off


# -------------------------------------------------------------------------------------------------------- canonical base

def test_canonical_defaults_to_the_brand_domain_and_the_setting_overrides(site, monkeypatch):
    s = landing_v3.build(site, JOIN, fetch=False).decode()
    for tag in ('<link rel="canonical" href="https://propsgrader.com/">', '<meta property="og:url" content="https://propsgrader.com/">',
                '<meta property="og:image" content="https://propsgrader.com/landing/og.png">'):
        assert tag in s, tag
    assert RENDER not in s.split("</head>")[0]
    monkeypatch.setenv("LANDING_PUBLIC_URL", "https://grader.example/")
    s = landing_v3.build(site, JOIN, fetch=False).decode()
    assert '<link rel="canonical" href="https://grader.example/">' in s and "propsgrader.com" not in s.split("</head>")[0]
    monkeypatch.setenv("LANDING_PUBLIC_URL", "javascript:alert(1)")            # not an https origin: the brand domain
    assert '<link rel="canonical" href="https://propsgrader.com/">' in landing_v3.build(site, JOIN, fetch=False).decode()


def test_a_changed_flag_rebuilds_the_cached_landing(site, monkeypatch):
    a = landing_v3.page(site, JOIN)
    monkeypatch.setenv("SCOUT_SEO", "0")
    b = landing_v3.page(site, JOIN)
    assert b"ld+json" in a and b"ld+json" not in b


# ------------------------------------------------------------------------------------------------------------- JSON-LD

def test_landing_json_ld_is_true_to_the_page(site):
    s = landing_v3.build(site, JOIN, fetch=False).decode()
    (doc,) = ld(s)
    g = {x["@type"]: x for x in doc["@graph"]}
    assert set(g) == {"Organization", "WebSite", "SoftwareApplication", "FAQPage"}
    org, app = g["Organization"], g["SoftwareApplication"]
    assert org["name"] == "Prop Grader" and org["url"] == "https://propsgrader.com/" and org["logo"]["url"] == "https://propsgrader.com/icon-512.png"
    assert org["parentOrganization"]["sameAs"] == ["https://x.com/1timeesports", "https://www.tiktok.com/@1timeesportss", "https://whop.com/1timeesports/"]
    assert app["applicationCategory"] == "SportsApplication" and app["operatingSystem"] == "Web"
    assert "aggregateRating" not in json.dumps(doc) and '"review' not in json.dumps(doc).lower()   # never invented ratings or reviews
    # offers = the plan cards the page prints, at their printed prices
    printed = re.findall(r'<span class="pk-p"><b>(\$[\d.,]+)</b>', s)
    assert [("$" + o["price"]) for o in app["offers"]] == printed and len(printed) == len(plans.visible())
    # each subscription is a price per billing period (as the card prints "a week" / "a month" / "a year"), never a one-time price
    unit = {"week": ("WEE", 1), "month": ("MON", 1), "year": ("ANN", 1)}
    for o, p in zip(app["offers"], [p for p in plans.visible() if not p.trial_days]):
        ps = o["priceSpecification"]
        assert ps["@type"] == "UnitPriceSpecification" and (ps["price"], ps["priceCurrency"]) == (o["price"], "USD"), o
        assert (ps["referenceQuantity"]["unitCode"], ps["referenceQuantity"]["value"]) == unit[p.period], o
    assert "priceSpecification" not in seo._offer(plans.get("lifetime"))          # a one-time plan has no per-period price
    assert seo._offer(plans.get("3months"))["priceSpecification"]["referenceQuantity"] == {
        "@type": "QuantitativeValue", "value": 3, "unitCode": "MON"}
    # FAQPage = the visible accordion, question for question, word for word
    vis = [(visible(q), visible(a)) for _n, q, a in re.findall(r'(?s)<button type="button" id="q(\d+)"[^>]*>(.*?)<i[^>]*></i></button>.*?<div class="ap" id="a\1">(.*?)</div>', s)]
    faq = [(q["name"], q["acceptedAnswer"]["text"]) for q in g["FAQPage"]["mainEntity"]]
    assert len(faq) == len(vis) >= 5 and all(fq == vq.strip() and fa == va.strip() for (fq, fa), (vq, va) in zip(faq, vis))
    assert "</script" not in re.search(r'(?s)<script type="application/ld\+json">(.*?)</script>', s).group(1).lower()


def test_landing_extras_icons_and_footer_links(site):
    s = landing_v3.build(site, JOIN, fetch=False).decode()
    head = s.split("</head>")[0]
    assert '<link rel="icon" href="/favicon.ico"' in head and 'rel="apple-touch-icon"' in head and 'rel="manifest"' in head
    foot = re.search(r'(?s)<footer class="foot">.*?</footer>', s).group(0)
    assert re.findall(r'<nav class="foot-sp" aria-label="Sports">(.*?)</nav>', foot) and all(f'href="{p}"' in foot for p in SPORT_PATHS)
    assert s.count("<h1") == 1


def test_landing_with_the_flag_on_keeps_the_landing_word_rules(site):
    b = landing_v3.build(site, JOIN, fetch=False)
    assert hits(words(b)) == []
    assert not re.search(r"hit rate|\bunits?\b|unconfirmed|\bbeta\b|coming soon", words(b), re.I)


# ---------------------------------------------------------------------------------------------------------- sport pages

def test_sport_pages_are_unique_and_complete(live):
    titles, descs, h1s = set(), set(), set()
    for p in SPORT_PATHS:
        st, h, body = req(live, p)
        assert st == 200 and h["content-type"] == "text/html; charset=utf-8" and "x-robots-tag" not in h, p
        s = body.decode()
        t = html.unescape(re.search(r"<title>(.*?)</title>", s).group(1))
        d = html.unescape(re.search(r'<meta name="description" content="([^"]*)"', s).group(1))
        h1 = visible(re.search(r"(?s)<h1[^>]*>(.*?)</h1>", s).group(1)).strip()
        titles.add(t), descs.add(d), h1s.add(h1)
        assert s.count("<h1") == 1 and len(t) <= 70 and 110 <= len(d) <= 170, (p, len(t), len(d))
        assert f'<link rel="canonical" href="https://propsgrader.com{p}">' in s and f'<meta property="og:url" content="https://propsgrader.com{p}">' in s
        assert '<meta property="og:image" content="https://propsgrader.com/landing/og.png">' in s
        (doc,) = ld(s)
        crumbs = next(x for x in doc["@graph"] if x["@type"] == "BreadcrumbList")["itemListElement"]
        assert [c["item"] for c in crumbs] == ["https://propsgrader.com/", "https://propsgrader.com" + p]
        links = set(re.findall(r'href="([^"]+)"', s))
        assert set(SPORT_PATHS) <= links and "/" in links and "/reviews" in links and JOIN.replace("&", "&amp;") in links
        assert "{{" not in s and "<script src" not in s and "<img" not in s
        text = visible(s)
        assert "letter grade or Lean" in text and "model estimate" in text and "PrizePicks" in text and "Underdog" in text
        # members-only data never reaches a public page: no chance, no letter on a row, no pick
        assert not re.search(r"\d+(\.\d+)?\s?%", text) and not re.search(r"\b(Over|Under) \d", text)
        assert hits(words(body)) == [] and not CLAIMS.search(text), (p, hits(words(body)), CLAIMS.search(text))
        assert not re.search(r"hit rate|guarantee|lock of|sure thing|unconfirmed|\bbeta\b|coming soon|betting advice|\bodds\b|\bjust\b|\bvery\b", text, re.I)
        # the markets printed are the board's graded markets (the landing's sports switcher facts)
        sp = p[1:].split("-")[0]
        assert all(f"<li>{html.escape(m)}</li>" in s for m in landing_v3.PRO_SPORTS[sp][1])
    assert len(titles) == len(descs) == len(h1s) == len(SPORT_PATHS)


def test_a_sport_that_is_off_has_no_page_link_or_sitemap_entry(live, monkeypatch):
    monkeypatch.delenv("SCOUT_TENNIS_ENABLED")
    unknown = req(live, "/no-such-page-1210")
    st, _h, body = req(live, "/tennis-props")
    assert (st, body) == (unknown[0], unknown[2])
    assert b"/tennis-props" not in req(live, "/sitemap.xml")[2] and b"/tennis-props" not in req(live, "/cs2-props")[2]
    assert req(live, "/dota-props")[0] == unknown[0]                              # Dota letters are not live: no page


# ------------------------------------------------------------------------------------------------------- robots + files

def test_robots_txt(live):
    st, h, body = req(live, "/robots.txt", RENDER)
    s = body.decode()
    assert st == 200 and h["content-type"] == "text/plain; charset=utf-8" and "x-robots-tag" not in h
    assert s.startswith("User-agent: *\n") and "Sitemap: https://propsgrader.com/sitemap.xml" in s
    rules = [ln.split(": ", 1)[1] for ln in s.splitlines() if ln.startswith("Disallow: ")]
    allows = [ln.split(": ", 1)[1] for ln in s.splitlines() if ln.startswith("Allow: ")]
    for need in ("/api/", "/admin", "/auth/", "/preview/", "/sports/"):
        assert need in rules, need
    assert "/" not in rules                                    # the Render host stays crawlable, so crawlers read its noindex
    # the duplicate landing addresses are crawlable, so crawlers read their noindex + canonical (a blocked URL is never read)
    for dup in ("/lol$", "/sports$", "/index.html", "/lol", "/sports"):
        assert dup not in rules, dup

    def match(r, path):                                        # Google's matching: prefix, '*' any run, '$' end
        return re.match(re.escape(r).replace(r"\*", ".*").replace(r"\$", "$"), path)

    def blocked(path):                                         # the longest matching rule wins; a tie goes to Allow
        d = max((len(r) for r in rules if match(r, path)), default=-1)
        a = max((len(r) for r in allows if match(r, path)), default=-1)
        return d > a
    for p in ("/",) + SPORT_PATHS + ("/reviews", "/landing/og.png", "/favicon.ico", "/sitemap.xml", "/lol", "/sports",
                                     "/index.html", "/record", "/api/reviews", "/api/reviews?sort=new&page=0",
                                     "/api/reviews?sort=high&page=3"):
        assert not blocked(p), p
    for p in ("/api/board", "/api/reviews/me", "/api/reviews/summary", "/api/reviewsx", "/admin/reviews", "/auth/login",
              "/preview/v3/landing", "/sports/nba/board", "/?share=1&token=abc"):
        assert blocked(p), p
    # the reviews page's only data read is the allowed one (reviews.js): a renderer sees the list, not an empty shell
    import reviews  # noqa: F401
    js = (server.WEB / "reviews.js").read_text(encoding="utf-8")
    assert '"/api/reviews?sort="' in js and not blocked("/api/reviews?sort=new&page=0")


def test_sitemap_lists_only_public_pages_on_the_brand_domain(live):
    st, h, body = req(live, "/sitemap.xml", RENDER)
    assert st == 200 and h["content-type"] == "application/xml; charset=utf-8"
    s = body.decode()
    locs = re.findall(r"<loc>(.*?)</loc>", s)
    assert locs == (["https://propsgrader.com/"] + ["https://propsgrader.com" + p for p in SPORT_PATHS] + ["https://propsgrader.com/reviews"]
                    + ["https://propsgrader.com/terms", "https://propsgrader.com/privacy"])          # legal-1210
    assert re.findall(r"<lastmod>(.*?)</lastmod>", s) == [seo.HOME_DATE] + [seo.CONTENT_DATE] * (len(locs) - 3) + [seo.LEGAL_DATE] * 2
    assert all(re.fullmatch(r"\d{4}-\d{2}-\d{2}", d) for d in (seo.HOME_DATE, seo.CONTENT_DATE))
    assert req(live, "/sitemap.xml")[2] == body                # stable: never 'now'


# The sport pages' sources as of seo.CONTENT_DATE (seo copy, the landing's PRO_SPORTS markets / card lines and sport names, the
# template and style). A change moves the fingerprint: bump seo.CONTENT_DATE to the day of the change and re-pin both here, so
# the sport pages' lastmod never goes stale silently. (The landing's and /reviews' entries share the date but are not pinned:
# the landing template changes with other releases.)
CONTENT_PIN = ("2026-12-23", "b79a2609bc13cc81")   # std-2: the grade is for the prop's standard line


def _sport_sources_fingerprint():
    import hashlib
    pro = {s: landing_v3.PRO_SPORTS[s] for s in seo.SPORT_PATHS}     # the market chips and card lines the sport pages print
    parts = [json.dumps(x, sort_keys=True, ensure_ascii=False) for x in (seo.COPY, seo.CARD_BLURB, pro, landing_v3.LONG)]
    parts += [(seo.WEB / n).read_text(encoding="utf-8").replace("\r\n", "\n") for n in ("sport.html", "sport.css")]
    return hashlib.sha256("\x00".join(parts).encode("utf-8")).hexdigest()[:16]


def test_sitemap_lastmod_moves_with_the_sport_page_copy():
    assert (seo.CONTENT_DATE, _sport_sources_fingerprint()) == CONTENT_PIN, (
        "the sport pages' copy changed: set seo.CONTENT_DATE to today and re-pin CONTENT_PIN")



def test_reviews_page_names_its_canonical_and_flag_off_is_mains_bytes(live, monkeypatch):
    raw = server.web_file("reviews.html")
    for host in (BRAND, RENDER):
        st, h, body = req(live, "/reviews", host)
        assert st == 200 and body.count(b'rel="canonical"') == 1, host
        assert body == raw.replace(b"</head>", b'<link rel="canonical" href="https://propsgrader.com/reviews"></head>', 1), host
    monkeypatch.setenv("LANDING_PUBLIC_URL", "https://grader.example")
    assert b'<link rel="canonical" href="https://grader.example/reviews">' in req(live, "/reviews")[2]
    monkeypatch.setenv("SCOUT_SEO", "0")
    st, h, body = req(live, "/reviews")
    assert st == 200 and body == raw and "x-robots-tag" not in h


def test_reviews_page_off_leaves_the_sitemap_and_is_noindex(live, monkeypatch):
    import reviews
    monkeypatch.setattr(reviews, "page_on", lambda: False)
    assert b"/reviews" not in req(live, "/sitemap.xml")[2]
    assert "/reviews" not in seo.public_paths() and seo.robots_header("/reviews", BRAND, 200) == "noindex"


def test_icons_and_manifest(live):
    for p, ctype, magic in (("/favicon.ico", "image/x-icon", b"\x00\x00\x01\x00"), ("/apple-touch-icon.png", "image/png", b"\x89PNG"),
                            ("/icon-192.png", "image/png", b"\x89PNG"), ("/icon-512.png", "image/png", b"\x89PNG")):
        st, h, body = req(live, p)
        assert st == 200 and h["content-type"] == ctype and body.startswith(magic) and "max-age=86400" in h["cache-control"], p
        assert "x-robots-tag" not in h
    import pyvips as vips
    from tests.image_samples import size
    assert size(vips.Image.pngload_buffer(req(live, "/icon-512.png")[2])) == (512, 512)
    assert size(vips.Image.pngload_buffer(req(live, "/apple-touch-icon.png")[2])) == (180, 180)
    m = json.loads(req(live, "/site.webmanifest")[2])
    assert m["name"] == "Prop Grader" and [i["src"] for i in m["icons"]] == ["/icon-192.png", "/icon-512.png"]


# -------------------------------------------------------------------------------------------------------- X-Robots-Tag

def test_x_robots_tag_by_host_and_page(live, monkeypatch):
    for p in ("/",) + SPORT_PATHS + ("/reviews",):                # public pages: indexable on the brand domain only
        assert "x-robots-tag" not in req(live, p, BRAND)[1], p
        assert "x-robots-tag" not in req(live, p, "PropsGrader.com:443")[1], p
        assert req(live, p, RENDER)[1].get("x-robots-tag") == "noindex", p
    for p in ("/api/board", "/api/reviews", "/auth/me", "/admin/reviews.json", "/lol", "/index.html", "/preview/v3/landing",
              "/no-such-page-1210", "/alerts/unsubscribe"):
        for host in (BRAND, RENDER):
            assert req(live, p, host)[1].get("x-robots-tag") == "noindex", (p, host)
    for p in ("/landing/og.png", "/robots.txt", "/sitemap.xml", "/favicon.ico"):
        assert "x-robots-tag" not in req(live, p, RENDER)[1], p
    # a static-looking name never exempts an admin / api / auth / preview answer (prefix first, then the extension)
    for p in ("/admin/x.xml", "/admin/reviews.json", "/api/x.png", "/api/reviews.txt", "/auth/x.js", "/preview/v3/x.css"):
        for host in (BRAND, RENDER):
            assert seo.robots_header(p, host, 200) == "noindex", (p, host)
    for p in ("/record.js", "/scout-ui.css", "/reviews.js", "/img/p.webp"):
        assert seo.robots_header(p, BRAND, 200) is None, p
    # a 304 says the same as its 200
    st, h, _b = req(live, "/cs2-props", RENDER)
    st2, h2, _ = req(live, "/cs2-props", RENDER, headers={"If-None-Match": h["etag"]})
    assert st2 == 304 and h2.get("x-robots-tag") == "noindex"
    # '/' signed in is the member board: noindex on every host
    monkeypatch.setattr(whop_auth, "cookie_valid", lambda v: bool(v and v.startswith("good-")))
    for host in (BRAND, RENDER):
        st, h, body = req(live, "/", host, headers={"Cookie": f"{whop_auth.COOKIE}=good-m1"})
        assert b'data-v3-page="landing"' not in body[:3000] and h.get("x-robots-tag") == "noindex", host


def test_head_answers_every_page_without_a_body(live):
    for p in ("/",) + SPORT_PATHS + ("/robots.txt", "/sitemap.xml", "/favicon.ico", "/reviews", "/landing/og.png"):
        c = http.client.HTTPConnection("127.0.0.1", live, timeout=30)
        c.request("HEAD", p, headers={"Host": BRAND})
        r = c.getresponse()
        body = r.read()
        assert r.status == 200 and body == b"" and int(r.getheader("Content-Length")) > 0, p
        c.close()
    # tools-14: every other page answers HEAD with its GET's status and no body; the sign-in steps and admin routes answer 405
    for p in ("/api/board", "/no-such-page-1210"):
        gst = req(live, p)[0]
        st, h, body = req(live, p, method="HEAD")
        assert st == gst and st != 501 and body == b"", (p, st, gst)
    for p in ("/auth/login", "/auth/callback?code=abc&state=x", "/admin/reviews.json", "/admin/settle_now?token=x"):
        st, h, body = req(live, p, method="HEAD")
        assert st == 405 and body == b"" and h.get("allow") == "GET", p
    # a kept-alive connection still works after a HEAD (no stray body bytes on the wire)
    c = http.client.HTTPConnection("127.0.0.1", live, timeout=30)
    c.request("HEAD", "/cs2-props", headers={"Host": BRAND})
    r = c.getresponse()
    r.read()
    c.request("GET", "/robots.txt", headers={"Host": BRAND})
    r = c.getresponse()
    assert r.status == 200 and r.read().startswith(b"User-agent")
    c.close()


def test_sport_page_bytes_are_built_once_per_input(site, monkeypatch):
    calls = []
    real = seo._build_sport
    monkeypatch.setattr(seo, "_build_sport", lambda *a: calls.append(a) or real(*a))
    a = seo.sport_page("cs2", JOIN)
    assert seo.sport_page("cs2", JOIN) is a and len(calls) == 1
    monkeypatch.setenv("LANDING_PUBLIC_URL", "https://grader.example")
    b = seo.sport_page("cs2", JOIN)
    assert b is not a and b'href="https://grader.example/cs2-props"' in b and len(calls) == 2


def test_site_verification_tags_come_only_from_env(site, monkeypatch):
    monkeypatch.delenv("SCOUT_GSC_VERIFY", raising=False)
    monkeypatch.delenv("SCOUT_BING_VERIFY", raising=False)
    base_ = landing_v3.build(site, JOIN, fetch=False)
    assert b"google-site-verification" not in base_ and b"msvalidate.01" not in base_
    monkeypatch.setenv("SCOUT_GSC_VERIFY", '<meta name="google-site-verification" content="AbC-123_xyzVERIFY" />')
    monkeypatch.setenv("SCOUT_BING_VERIFY", "0123456789ABCDEF0123456789ABCDEF")
    s = landing_v3.build(site, JOIN, fetch=False).decode()
    head = s.split("</head>")[0]
    assert '<meta name="google-site-verification" content="AbC-123_xyzVERIFY">' in head
    assert '<meta name="msvalidate.01" content="0123456789ABCDEF0123456789ABCDEF">' in head
    monkeypatch.setenv("SCOUT_GSC_VERIFY", '"><script>alert(1)</script>')
    monkeypatch.delenv("SCOUT_BING_VERIFY")
    s = landing_v3.build(site, JOIN, fetch=False).decode()
    assert "google-site-verification" not in s and "<script>alert" not in s
    monkeypatch.setenv("SCOUT_SEO", "0")
    monkeypatch.setenv("SCOUT_GSC_VERIFY", "AbC-123_xyzVERIFY")
    assert b"google-site-verification" not in landing_v3.build(site, JOIN, fetch=False)
