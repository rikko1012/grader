"""The ad-visitor landing (owner brief 2026-11-30, section 11) behind SCOUT_LANDING_AD (default OFF): web/v3/landing-demo.html +
landing-demo.css / .js / .json, built by landing_v3.build_ad.

- flag off: every other variant is unchanged (its source files are pinned at the R1 commit, and the flag-off page is the same
  with the flag unset or 0 and carries nothing of the ad page);
- flag on: one H1, one paragraph, the membership CTA + "Try the Grader", the demo on the dated saved example, the reviews carousel
  right under the hero, the five feature jobs, membership and onboarding; no public record, no price digits that were not read
  from the checkout, no network or storage call from the page, the site's wording rules;
- the builder reads no board and no HLTV on the ad page, and the page is one prebuilt bytes object (700 visitors at once);
- the saved example is sanitized and agrees with the capture the live hero shows; payouts come from payout_reference."""
import hashlib
import json
import re
import threading
from http.server import ThreadingHTTPServer

import pytest

import landing_v3
import payout_reference
import server
from tests.test_landing_v3 import srv, seed, board, JOIN, get, wait_builder, review, REVIEWS  # noqa: F401
from tests.test_landing_no_record import hits

ROOT = landing_v3.ROOT

# sha256[:16] of each flag-off source at R1 (5dd70148; web/landing.html at the later R1 fix that dropped the settled-results slip picture; hero board + card pictures replaced Nov 30),
# line endings normalised: the ad page lives in its own files. A branch that edits one of these on purpose updates its hash here.
# 2026-11-30 plans-1130: landing-story.html/.css, v3/landing.html, landing-page.css and web/landing.html carry the plan cards (owner:
# "add more subscription options").
# 2026-11-30 plans3-1130 (owner: "7 subscription plans are not needed 3 tops"): landing-story.html/.css/.js, landing-hero.css,
# landing-features.js, v3/landing.html, landing-page.css/.js drop the free trial and show Weekly / Monthly / Yearly.
# 2026-12-01 words-1201 (owner landing rule: no stake / units wording): landing-story.html (#f-board lead + noscript, Lean FAQ),
# landing-features.js / .css (the board rows' and card's size cells removed, the card's first row two tiles).
# 2026-12-01 picksfaq-1201 (owner: "Landing page says not a picks group but it is?"): landing-story.html (included list + FAQ q1),
# v3/landing.html (FAQ q1) say membership includes 1Time's daily esports picks and community; landing-story.html/.js headlines
# rewritten in bettor voice (owner: use PickFinder-style language, focused on our product).
# 2026-12-01 carousel-1201 (owner brief: no duplicate cards): landing-story.js stops cloning the review cards to loop; each
# published review appears once, the carousel stops at the last card and its controls hide when every card fits.
# 2026-12-01 landing-pro: landing-story.html gained the <!--if:PRO--> / <!--if:NOPRO--> blocks of the upgrade pass; with
# SCOUT_LANDING_PRO=0 its page is the prior one byte for byte (tests/test_landing_pro.py pins that page's hash).
# 2026-12-10 no-hitrate-1210 (owner rule: never "hit rate" on member pages or the landing): landing-story.js (the
# history demo's note and the model-view step say "past results") and web/landing.html (hero alt, the rows lead, the card note).
# 2026-12-10 audit repairs: exact app offer selection and PRO-only sport research disclosures.
# The separate PRO-disabled template hash remains unchanged in test_landing_pro.py.
# 2026-12-10 legal-1210 (launch blocker: no Terms / Privacy): landing-story.html, v3/landing.html and web/landing.html footers link
# /terms, /privacy and /contact (landing-page.css: their 44 px tap height). The story footer sits outside the PRO / NOPRO blocks, so the PRO-disabled page gains the same
# links and test_landing_pro.PRIOR_TEMPLATE is re-pinned with it.
# 2026-12-20 neutral-words-1220 (owner rule: no he / him / his / she / her / hers in member text): landing-story.html / .js,
# landing-features.js and web/landing.html copy in neutral words; PRIOR_TEMPLATE re-pinned with it.
# 2026-12-24 glow (owner: "I like the glow"): landing-story.css gains soft light behind sections and under the Monthly plan; no colour of a plan or button changes.
PINNED = {
    "web/v3/landing-story.html": "92384f10d938b97e", "web/v3/landing-story.css": "d8afe943da9f4c1c",
    "web/v3/landing-story.js": "e2589f551e0db136", "web/v3/landing-hero.css": "8765f7580d1ce67a",
    "web/v3/landing-hero.js": "eda617faf02ddbe1", "web/v3/landing-features.css": "3341429c2d1f17e0",
    "web/v3/landing-features.js": "1a77843f51c4bec6", "web/v3/landing.html": "c1ef16f8b42bf435",
    "web/v3/landing-page.css": "a9c92f813e339b50", "web/v3/landing-page.js": "62f116f87fbd7bde",
    "web/v3/landing-fallback.json": "e0d34723c2a983e8", "web/landing.html": "6bbe7ab45e216656",
}
HEDGE = re.compile(r"\b(may|might|likely|probably|perhaps|possibly|could be|tonight)\b", re.I)


def ad(monkeypatch, on=True):
    if on:
        monkeypatch.setenv("SCOUT_LANDING_AD", "1")
    else:
        monkeypatch.delenv("SCOUT_LANDING_AD", raising=False)
    landing_v3.reset()


def render(srv, monkeypatch, rv=REVIEWS):
    seed(srv, monkeypatch, board(), rv=rv)
    ad(monkeypatch)
    return landing_v3.build(srv, JOIN, fetch=False).decode("utf-8")


def visible(s):
    s = re.sub(r"(?s)<(script|style)\b.*?</\1>", " ", s)
    return re.sub(r"\s+", " ", re.sub(r"<[^>]+>", " ", s))


def inline_js(s):
    return "\n".join(re.findall(r"(?s)<script>(.*?)</script>", s))


# ------------------------------------------------------------------------------------------------------------------ flag off
def test_flag_off_sources_are_the_r1_bytes():
    for rel, want in PINNED.items():
        got = hashlib.sha256((ROOT / rel).read_bytes().replace(b"\r\n", b"\n")).hexdigest()[:16]
        assert got == want, rel


@pytest.mark.parametrize("story", ["1", "0"])
@pytest.mark.parametrize("off", [None, "0", "false", "off", ""])
def test_flag_off_page_is_the_story_page_untouched(srv, monkeypatch, off, story):
    seed(srv, monkeypatch, board())
    monkeypatch.setenv("SCOUT_LANDING_STORY", story)
    monkeypatch.delenv("SCOUT_LANDING_AD", raising=False)
    landing_v3.reset()
    base = landing_v3.build(srv, JOIN, fetch=False)
    if off is not None:
        monkeypatch.setenv("SCOUT_LANDING_AD", off)
    landing_v3.reset()
    s = landing_v3.build(srv, JOIN, fetch=False)
    assert s == base and (b'class="hx-page' in s) == (story == "1")
    assert b"lad-" not in s and b"lad-data" not in s and b"Try the Grader" not in s
    assert not landing_v3.ad_enabled()


def test_the_flag_flips_the_served_page_both_ways(srv, monkeypatch):
    seed(srv, monkeypatch, board())
    monkeypatch.setattr(landing_v3, "_kick", lambda *a: None)
    monkeypatch.setenv("SCOUT_LANDING_STORY", "1")
    ad(monkeypatch, on=False)
    off1 = landing_v3.page(srv, JOIN)
    monkeypatch.setenv("SCOUT_LANDING_AD", "1")
    on = landing_v3.page(srv, JOIN)
    assert b'<body class="lad">' in on and b"hx-page" not in on
    assert landing_v3.page(srv, JOIN) is on                        # one bytes object per build (ETag + gzip reuse)
    monkeypatch.delenv("SCOUT_LANDING_AD")
    off2 = landing_v3.page(srv, JOIN)
    assert off2 == off1


# ------------------------------------------------------------------------------------------------------------------- flag on
def test_ad_page_hero_is_one_headline_one_paragraph_two_ctas(srv, monkeypatch):
    s = render(srv, monkeypatch)
    hero = s[s.index('<section class="lad-hero"'):s.index('id="demo"')]
    assert hero.count("<h1") == 1 and s.count("<h1") == 1
    assert hero.count('<p class="lad-lead">') == 1
    trial = 'href="https://whop.com/checkout/plan_8d2GVuU7671mD/?a=1&amp;b=2"'
    assert f'<a class="lad-btn lad-btn-lg" {trial}>Join Prop Grader</a>' in hero
    assert '<a class="lad-btn2 lad-btn-lg" href="#demo" data-try>Try the Grader</a>' in hero
    # one CTA wording everywhere, every one to the checkout; existing members to /auth/login
    joins = re.findall(r'<a [^>]*href="([^"]+)"[^>]*>Join Prop Grader</a>', s)
    assert len(joins) == 4 and set(joins) == {"https://whop.com/checkout/plan_8d2GVuU7671mD/?a=1&amp;b=2"}
    assert s.count('href="/auth/login"') >= 3 and "Sign in with Whop" in s
    assert "{{" not in s and "<!--if:" not in s


def test_ad_page_order_reviews_right_under_the_hero(srv, monkeypatch):
    s = render(srv, monkeypatch)
    order = ['class="lad-hero"', 'id="demo"', 'id="reviews"', 'id="features"', 'id="membership"', 'id="faq"', 'class="lad-final"', 'class="lad-foot"']
    idx = [s.index(k) for k in order]
    assert idx == sorted(idx)
    ids = set(re.findall(r'\bid="([^"]+)"', s))
    assert all(h in ids for h in re.findall(r'href="#([^"]+)"', s))
    for job in ("find", "understand", "build", "compare", "save"):
        assert f'id="jt-{job}"' in s and f'id="jp-{job}"' in s and f'data-demo="{job}"' in s


def test_ad_page_shares_no_preview_image(srv, monkeypatch):
    """The ad page links no preview art (it was left out while /landing/og.png printed a trial term; since 2026-11-30 the image
    prints none - the free trial is offered nowhere - and the ad page still links none: unchanged behaviour)."""
    monkeypatch.setenv("LANDING_PUBLIC_URL", "https://propsgrader.com/")
    s = render(srv, monkeypatch)
    assert '<link rel="canonical" href="https://propsgrader.com/">' in s
    assert "og.png" not in s and "og:image" not in s and "twitter:image" not in s


@pytest.mark.parametrize("seo_flag", ["0", "1"])         # SCOUT_SEO: "1" is what ships (server.DEFAULT_ON), "0" the rollback
def test_ad_page_has_no_record_only_registry_prices_and_no_network_or_storage(srv, monkeypatch, seo_flag):
    monkeypatch.setenv("SCOUT_SEO", seo_flag)
    s = render(srv, monkeypatch)
    assert hits(s) == [], hits(s)
    # 2026-11-30 (r3): the plan cards are plans.grid_html (prices read from Whop's checkout pages); no other price, no per-month figure
    import plans
    allowed = {plans.money(p.price_cents) for p in plans.PLANS}
    shown = re.findall(r"\$[\d,]+(?:\.\d+)?", visible(s))
    assert shown and set(shown) <= allowed, shown
    assert len(re.findall(r"\$[\d,]+(?:\.\d+)?", s)) == len(shown)           # no price hidden in a script, style or attribute
    assert plans.grid_html({"monthly": JOIN, "weekly": landing_v3.weekly_url(srv)}) in s
    assert 'class="pk-m"' not in s and "per month" not in s.lower() and "a month)" not in s     # no derived per-month figure
    assert "current price and terms before you pay" in s and "trial" not in visible(s).lower()
    js = inline_js(s)
    for bad in ("fetch(", "XMLHttpRequest", "localStorage", "sessionStorage", "document.cookie", "indexedDB", "sendBeacon", "WebSocket"):
        assert bad not in js, bad
    assert not re.search(r'<script[^>]+src=', s)                     # everything inline; no third-party script host
    hosts = set(re.findall(r'(?:href|src)="https://([^/"]+)', s))
    # SCOUT_SEO on: the page's own canonical names the brand domain (a <link rel="canonical">, never a request the page makes)
    own = {"propsgrader.com"} if seo_flag == "1" else set()
    assert hosts <= {"fonts.googleapis.com", "fonts.gstatic.com", "whop.com"} | own, hosts
    assert re.findall(r'(?:href|src)="https://propsgrader\.com[^"]*"', s) == (['href="https://propsgrader.com/"'] if own else [])
    assert (s.count('<link rel="canonical" href="https://propsgrader.com/">') == 1) == bool(own)
    assert "discord" not in s.lower()                                 # no Discord claim: not verified for this membership


def test_ad_page_wording_rules(srv, monkeypatch):
    s = render(srv, monkeypatch)
    t = visible(s)
    assert not HEDGE.search(t), HEDGE.search(t)
    js = inline_js(s)
    assert not HEDGE.search(re.sub(r"(?s)/\*.*?\*/", "", js)), HEDGE.search(js)
    for bad in ("No bet", ">More<", ">Less<", "guarantee", "profit", "accuracy", "win rate", "hit rate of", "Results"):
        assert bad not in s, bad
    assert "Lean ${esc(o.side)}" in js and "Lean ' + " in js           # Lean Over / Lean Under, never a bare Lean
    assert not re.search(r"\b(he|she|his|her)\b", t, re.I)
    assert "Saved example · Nov 25, 2026 · CS2 Kills, Maps 1–2" in t and "Finished games, not current picks." in t


def test_reviews_carousel_each_review_once_escaped_attributed(srv, monkeypatch):
    rv = {"summary": {"count": 12, "average": 4.8}, "reviews": [
        review(1, "longform", "The cards explain every lean and the map numbers are easy to read. <script>x</script>"),
        review(2, "dupe", "The cards explain every lean and the map numbers are easy to read. <script>x</script>"),
        review(1, "longform", "The cards explain every lean and the map numbers are easy to read. <script>x</script>"),
        review(4, "maps", "Love the stats and the breakdown on every player card."),
        review(5, "money", "Paid me big, money every day."),
    ] + [review(10 + i, f"m{i}", f"The board design and the stats breakdown {i} are clear on my phone.") for i in range(5)]}
    s = render(srv, monkeypatch, rv=rv)
    sec = s[s.index('id="reviews"'):s.index('id="features"')]
    quotes = re.findall(r"<blockquote><p>&ldquo;(.*?)&rdquo;</p></blockquote>", sec)
    assert len(quotes) == 7 and len(quotes) == len(set(quotes))      # 1 + maps + 5; the duplicate id and duplicate text dropped
    assert "<script>x" not in sec and "&lt;script&gt;x&lt;/script&gt;" in sec
    assert "money" not in sec.lower() and "longform" not in sec and "dupe" not in sec
    assert sec.count("Paying member, Nov 16, 2026") == len(quotes) and 'href="/reviews"' in sec
    assert "Rated 4.8 out of 5 from </span>12 member reviews, all published" in sec
    assert "They are not results." in sec
    many = {"summary": {"count": 30}, "reviews": [review(100 + i, f"n{i}", f"The stats breakdown number {i} on the board is clear.") for i in range(30)]}
    landing_v3.reset()
    s2 = render(srv, monkeypatch, rv=many)
    assert s2.count('<li class="lad-rv">') == landing_v3.AD_REVIEWS
    assert 'aria-hidden="true"' not in sec.split('<ul class="lad-rv-track">')[1]        # no hidden clone cards


def test_no_reviews_no_carousel(srv, monkeypatch):
    s = render(srv, monkeypatch, rv={"summary": {"count": 0}, "reviews": []})
    assert 'id="reviews"' not in s and "member reviews" not in s and 'class="lad-hero"' in s


def test_ad_builder_reads_no_board_and_no_hltv(srv, monkeypatch):
    import workspace_api
    seed(srv, monkeypatch, None)
    ad(monkeypatch)
    monkeypatch.setattr(workspace_api, "snapshot", lambda *a, **k: pytest.fail("board read on the ad page"))
    try:
        import hltv_maps
        monkeypatch.setattr(hltv_maps, "for_player", lambda *a, **k: pytest.fail("HLTV read on the ad page"))
    except ImportError:
        pass
    calls = []
    real = srv.shared
    monkeypatch.setattr(srv, "shared", lambda key, *a, **k: (calls.append(key), real(key, *a, **k))[1])
    s = landing_v3.build(srv, JOIN, fetch=True)
    assert b'<body class="lad">' in s
    assert all(k[0] == "reviews_page" for k in calls), calls


def test_700_visitors_get_one_prebuilt_object(srv, monkeypatch):
    seed(srv, monkeypatch, board())
    ad(monkeypatch)
    monkeypatch.setattr(landing_v3, "_kick", lambda *a: None)
    first = landing_v3.page(srv, JOIN)
    out, errs = [], []

    def hit():
        try:
            out.append(landing_v3.page(srv, JOIN))
        except Exception as e:                                       # pragma: no cover
            errs.append(e)
    ts = [threading.Thread(target=hit) for _ in range(700)]
    [t.start() for t in ts]
    [t.join() for t in ts]
    assert not errs and len(out) == 700 and all(p is first for p in out)
    assert len(first) < 200_000, len(first)


def test_served_through_the_real_route(srv, monkeypatch):
    seed(srv, monkeypatch, board())
    ad(monkeypatch)
    httpd = ThreadingHTTPServer(("127.0.0.1", 0), server.Handler)
    httpd.daemon_threads = True
    threading.Thread(target=httpd.serve_forever, daemon=True).start()
    try:
        st, h, body = get(httpd.server_port, "/")
        assert st == 200 and b'<body class="lad">' in body and hits(body) == []
        st, _h, _b = get(httpd.server_port, "/record")
        assert st == 200                                              # the record route itself is untouched
    finally:
        httpd.shutdown()
        wait_builder()


# ------------------------------------------------------------------------------------------------------------- the example
def _data():
    return json.loads((ROOT / "web" / "v3" / "landing-demo.json").read_text(encoding="utf-8"))


def _keys(o, out):
    if isinstance(o, dict):
        for k, v in o.items():
            out.add(k)
            _keys(v, out)
    elif isinstance(o, list):
        for v in o:
            _keys(v, out)
    return out


def test_example_is_sanitized_dated_and_finished():
    d = _data()
    keys = _keys(d, set())
    for bad in ("url", "offer_id", "offer", "forecast", "forecast_id", "member", "user", "user_id", "slip_id", "stake", "units", "u",
                "token", "email", "admin", "edge"):
        assert bad not in keys, bad
    assert not re.search(r"https?://|whop|@", json.dumps({k: v for k, v in d.items() if k != "about"}))
    assert d["saved_at"] == "2026-11-25T18:32:00Z" and d["date"] == "Nov 25, 2026" and d["played_by"] < "2026-11-30"
    grades = {"A+", "A", "A-", "B+", "B", "B-", "C+", "C", None}
    for r in d["rows"]:
        for app in ("pp", "ud"):
            o = r.get(app)
            if o:
                assert 0 < o["p"] < 100 and o["g"] in grades and o["side"] in ("Over", "Under")
                assert round(o["p"], 1) == o["p"]
    assert len(d["card"]["last20"]) == 20 and d["card"]["id"] in {r["id"] for r in d["rows"]}
    assert not any(HEDGE.search(f[0]) or re.search(r"\b(he|his)\b", f[0], re.I) for f in d["card"]["factors"])


def test_example_agrees_with_the_capture_the_live_hero_shows():
    """Same saved board as web/v3/landing-hero.js / landing-features.js (2026-11-25 18:32 UTC): every CS2 line, side, estimate and
    letter matches, and the card's series is the features file's LAST20."""
    hero = (ROOT / "web" / "v3" / "landing-hero.js").read_text(encoding="utf-8")
    feat = (ROOT / "web" / "v3" / "landing-features.js").read_text(encoding="utf-8")
    d = _data()
    for r in d["rows"]:
        if r["sport"] != "cs2":
            m = re.search(re.escape(r["name"]) + r"'.*?side: '(\w+)', line: ([\d.]+).*?p: ([\d.]+), g: '([AB][+-]?)'", feat)
            assert m and (m.group(1), float(m.group(2)), float(m.group(3)), m.group(4)) == (
                r["pp"]["side"], r["pp"]["line"], r["pp"]["p"], r["pp"]["g"]), r["name"]
            continue
        row = re.search(r"\{id: '" + r["id"] + r"', name: '([^']+)'.*?proj: ([\d.]+),\s*ud: \{(.*?)\}, pp: \{(.*?)\}\}", hero, re.S)
        assert row and row.group(1) == r["name"] and float(row.group(2)) == r["proj"], r["id"]
        for app, body in (("ud", row.group(3)), ("pp", row.group(4))):
            line = float(re.search(r"line: ([\d.]+)", body).group(1))
            p = float(re.search(r"p: ([\d.]+)", body).group(1))
            g = re.search(r"g: (null|'[^']+')", body).group(1).strip("'")
            assert (line, p, None if g == "null" else g) == (r[app]["line"], r[app]["p"], r[app]["g"]), (r["id"], app)
    last20 = [int(x) for x in re.search(r"LAST20 = \[([^\]]+)\]", feat).group(1).split(",")]
    assert last20 == d["card"]["last20"]


def test_inline_example_carries_the_payout_tables_and_cannot_close_its_script(monkeypatch):
    monkeypatch.setenv("SCOUT_LANDING_AD", "1")
    d = landing_v3.demo_data()
    assert d["power"] == {str(k): v for k, v in payout_reference.PP_POWER.items()}
    assert d["flex"]["3"] == [payout_reference.PP_FLEX[3][0], payout_reference.PP_FLEX[3][1]]
    monkeypatch.setattr(landing_v3, "demo_data", lambda: {"x": "</script><script>alert(1)</script>&"})
    j = landing_v3.demo_json()
    assert "<" not in j and ">" not in j and "&" not in j and json.loads(j)["x"].startswith("</script>")


def test_700_http_visitors_share_one_body_and_etag(srv, monkeypatch):
    """Through the real handler with gzip: 700 requests, one body, one ETag, a 304 on revalidation, no rebuild on a request."""
    import gzip
    import time
    from concurrent.futures import ThreadPoolExecutor
    seed(srv, monkeypatch, board())
    ad(monkeypatch)
    monkeypatch.setattr(landing_v3, "_kick", lambda *a: None)
    first = landing_v3.page(srv, JOIN)
    monkeypatch.setattr(landing_v3, "build", lambda *a, **k: pytest.fail("rebuild on request"))
    # the production backlog (server.py main sets 2048); the default 5 reset connections under 48 workers on Windows (2026-11-30)
    monkeypatch.setattr(ThreadingHTTPServer, "request_queue_size", 2048)
    httpd = ThreadingHTTPServer(("127.0.0.1", 0), server.Handler)
    httpd.daemon_threads = True
    threading.Thread(target=httpd.serve_forever, daemon=True).start()
    try:
        t0 = time.time()
        with ThreadPoolExecutor(max_workers=48) as pool:
            replies = list(pool.map(lambda _: get(httpd.server_port, "/", {"Accept-Encoding": "gzip"}), range(700)))
        took = time.time() - t0
        assert all(st == 200 for st, _, _ in replies)
        assert len({h.get("etag") for _, h, _ in replies}) == 1
        sizes = {len(b) for _, _, b in replies}
        for _, h, body in replies:
            assert (gzip.decompress(body) if h.get("content-encoding") == "gzip" else body) == first
        assert get(httpd.server_port, "/", {"If-None-Match": replies[0][1]["etag"]})[0] == 304
        print(f"700 ad-page requests in {took:.2f}s, wire bytes {sorted(sizes)}")
    finally:
        httpd.shutdown()


def test_the_card_series_agrees_with_the_saved_last_10_counts():
    """The demo re-counts the card's saved series; at each app's saved line the L10 equals the saved last-10 count."""
    d = _data()
    r = next(x for x in d["rows"] if x["id"] == d["card"]["id"])
    for app in ("pp", "ud"):
        o = r[app]
        xs = d["card"]["last20"][:10]
        hit = sum(1 for v in xs if (v < o["line"] if o["side"] == "Under" else v > o["line"]))
        assert hit == o["hit"], app


# ----------------------------------------------------------------------------------------------------- r3 (2026-11-30) additions
def test_r3_period_example_is_dated_finished_and_recounts_its_own_series():
    """The Map 1 example: its own saved board and date (Nov 23, games Nov 24), and each card count equals the saved series."""
    d = _data()
    pe = d["period"]
    assert pe["date"] == "Nov 23, 2026" and pe["saved_at"] < "2026-11-24" and "Map 1" in pe["scope"]
    ids = [r["id"] for r in pe["rows"]]
    assert len(ids) == len(set(ids)) and not set(ids) & {r["id"] for r in d["rows"]}
    assert all(r["per"] == "Map 1" and r["sport"] == "cs2" for r in pe["rows"])
    c = pe["card"]
    r = next(x for x in pe["rows"] if x["id"] == c["id"])
    assert len(c["last20"]) == 20
    for app in ("pp", "ud"):
        o = r.get(app)
        if o:
            xs = c["last20"][:10]
            assert o["hit"] == sum(1 for v in xs if (v < o["line"] if o["side"] == "Under" else v > o["line"])), app
    assert not any(HEDGE.search(f[0]) for f in c["factors"])


def test_r3_autobuild_pool_matches_the_member_leg_rules():
    """Pool rows: PrizePicks, CS2 graded B or better (the member rule for CS2 legs), no hero row repeated, one id each."""
    d = _data()
    ids = [r["id"] for r in d["pool"]]
    assert len(ids) == len(set(ids)) and not set(ids) & {r["id"] for r in d["rows"]}
    keys = {(r["name"], r["stat"], r["per"]) for r in d["rows"]}
    for r in d["pool"]:
        assert r["sport"] == "cs2" and r["pp"]["g"] in ("A+", "A", "A-", "B+", "B") and (r["name"], r["stat"], r["per"]) not in keys
    # enough saved matches for a 6-leg slip, one leg per match (the hero rows add NBA and NFL)
    assert len({r["match"] for r in d["pool"] + d["rows"]}) >= 6


def test_r3_price_example_marks_only_an_exact_line_best_price():
    d = _data()
    blob = json.dumps(d).lower()
    for bad in ("bovada", "unibet", "polymarket", "+ev"):
        assert bad not in blob, bad
    a, b = d["prices"]
    books = [q for q in a["quotes"] if q["kind"] == "book"]
    assert len(books) >= 2 and max(books, key=lambda q: q["dec"])["book"] == "FanDuel" and books[0]["price"] == "−118"
    assert len([q for q in b["quotes"] if q["kind"] == "book"]) == 1        # one priced book: the page marks nothing
    for x in (a, b):
        for q in x["quotes"]:
            if q["kind"] == "book":
                dec = q["dec"]
                am = round((dec - 1) * 100) if dec >= 2 else -round(100 / (dec - 1))
                assert q["price"] == ("+" if am > 0 else "−") + str(abs(am))
            else:
                assert q["price"] is None


def test_r3_ad_page_banned_landing_words_absent(srv, monkeypatch):
    s = render(srv, monkeypatch)
    t = visible(s)
    data = re.search(r'<script type="application/json" id="lad-data">(.*?)</script>', s, re.S).group(1)
    for bad in ("stake", "units", "+EV", "Bovada", "record"):
        assert bad.lower() not in t.lower(), bad
        assert bad.lower() not in data.lower(), bad


def test_r3_plans_hide_applies_on_the_ad_page(srv, monkeypatch):
    monkeypatch.setenv("PLANS_HIDE", "yearly,weekly")
    s = render(srv, monkeypatch)
    assert "$249.99" not in s and "$9.99" not in s and "$24.99" in s and 'id="plans"' in s and "$500.00" not in s


# ------------------------------------------------------------------------------------------------ review fixes (2026-11-30, r3 fix)
def test_pickem_quotes_and_rows_from_the_same_capture_agree():
    """A pick'em app the price table lists at the exact line has that line on the hero row too (Miller's Underdog 3.5 was missing,
    so the board marked the row 'PrizePicks' under the Underdog pill while the table listed Underdog). The NBA / NFL Underdog lines
    carry the same side, estimate and letter as PrizePicks at the same line (one forecast per line in the capture)."""
    d = _data()
    rows = {r["name"]: r for r in d["rows"]}
    app = {"PrizePicks": "pp", "Underdog": "ud"}
    seen = 0
    for x in d["prices"]:
        r = rows.get(x["name"])
        if not r:
            continue
        for q in x["quotes"]:
            if q["kind"] == "pickem":
                o = r.get(app[q["book"]])
                assert o and o["line"] == x["line"] and o["side"] == x["side"] and o["p"] == x["p"] and o["g"] == x["g"], (x["name"], q["book"])
                seen += 1
    assert seen >= 2
    for rid in ("mil", "atw"):
        r = next(x for x in d["rows"] if x["id"] == rid)
        assert {k: r["ud"][k] for k in ("line", "side", "p", "g")} == {k: r["pp"][k] for k in ("line", "side", "p", "g")}, rid


def test_history_notes_describe_the_chart_order():
    """last20 is stored newest first (the L5 / L10 / L20 counts read its head); the charts draw it oldest on the left, and the
    note printed under them says that, not 'newest first'."""
    d = _data()
    js = (ROOT / "web" / "v3" / "landing-demo.js").read_text(encoding="utf-8")
    assert js.count("last20.slice().reverse()") == 2                             # both charts reverse the stored order
    for c in (d["card"], d["period"]["card"]):
        assert "oldest on the left" in c["last20_note"] and "newest first" not in c["last20_note"]


def test_a_shared_prop_link_opens_the_ad_page_and_its_sign_in_links_stay_bare(srv, monkeypatch):
    """Deep links that survive sign-in (brief line 68): a member's shared prop link /?sport=..&player=..&stat=..&period=.. opened
    signed out gets the ad page, and every Sign in link on it is the bare /auth/login, so the server returns the member to that
    prop through the same-host Referer (reviews.next_from_referer; the round trip is pinned in tests/test_journey_roles.py). An
    explicit ?next= on these links would switch the Referer return off."""
    import reviews
    seed(srv, monkeypatch, board())
    ad(monkeypatch)
    share = "/?sport=cs2&player=twistzz&stat=kills&period=maps12&book=prizepicks&line=30.5"
    httpd = ThreadingHTTPServer(("127.0.0.1", 0), server.Handler)
    httpd.daemon_threads = True
    threading.Thread(target=httpd.serve_forever, daemon=True).start()
    try:
        st, _h, body = get(httpd.server_port, share)
        s = body.decode("utf-8")
        assert st == 200 and '<body class="lad">' in s
        signin = re.findall(r'href="(/auth/[^"]*)"', s)
        assert signin and set(signin) == {"/auth/login"}, signin
        host = f"127.0.0.1:{httpd.server_port}"
        assert reviews.next_from_referer(f"http://{host}{share}", host) == share
    finally:
        httpd.shutdown()
        wait_builder()
