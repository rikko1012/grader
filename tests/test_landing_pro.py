"""The 2026-12-01 landing upgrade pass (landing_v3.pro_enabled, owner: "Perfect the landing page"; references PickFinder, SharpStack,
OddsJam): a centred hero over the same interactive window, a fact strip, the feature sections without the repeated board, a tools
grid, a per-sport switcher, a by-hand comparison, pricing and FAQ copy fixes.

- on by default with the hero; SCOUT_LANDING_PRO=0 serves the prior story page: the template with the upgrade's blocks taken out
  is the prior template byte for byte (its pinned hash), and the page then carries none of the upgrade's markup, styles or script;
- one self-contained response (nothing fetched, no image), unique ids, every in-page link has its section, every Join button opens
  the Monthly checkout, no placeholder left;
- copy: none of the landing's banned words or avoided phrases ("hit rate", "guarantee", ...), no result / income / user-count
  claim, no free trial, no sportsbook or competitor name;
- the sports switcher lists only the sports that are on; the rating chip and fact appear only with a published average;
- in a real browser at 320 / 390 / 768 / 1440: no horizontal scroll, no page error, no request beyond the page itself, the tabs work
  by click and keyboard, reduced motion shows everything at once, the line section carries the full board;
- round 2 (owner: "premium animations to help them understand what the product offers, how it works and what it can do"): a
  three-step "how it works" whose scenes play in turn and a bento tools grid whose tiles each show what they do. Every scene is
  aria-hidden decoration on the dated saved examples (its numbers are checked against the demo scripts' own data), is complete
  without script and without motion, and never hides or cuts its content at any width;
- round 7 (third review): a scene waits empty until it plays (never finished, blank, replay), the steps take turns under a
  resting pointer and follow the layout across 1100 and 760 px, keyboard focus keeps its step, the device pictures pan to
  their end without a blank strip, the hero tour starts again once its window is whole."""
import hashlib
import re

import pytest

import landing_v3
from tests.test_landing_story import Structure, render
from tests.test_landing_v3 import JOIN, REVIEWS, board, seed, srv, wait_builder  # noqa: F401
from tests.test_landing_words import hits, inline_js, strip_js_comments, words

ROOT = landing_v3.ROOT
PRIOR_TEMPLATE = "cf1620c4ae274693"       # web/v3/landing-story.html before the upgrade pass (tests/test_landing_demo.py pinned it)
SECTIONS = ("experience", "how", "inside", "f-card", "f-maps", "f-lines", "f-slip", "tools", "sports", "why", "members", "pricing", "plans",
            "faq", "final")
# what the references print and this page never does: results, income, user counts, trials, sportsbooks, rivals
CLAIMS = re.compile(r"\bwin(s|ning|ners?)\b|you(.ll| will) win|\bprofit|guarantee|\$\s?\d+\s?k\b|\b\d[\d,]*\+\s*(?:bettors|members|users|books|leagues|sports|wins)|accura|\bhit rate of\b|free trial|\btrial\b|\bwin[- ]rate|\bincome\b|\bmoney\b|\bROI\b|"
                    r"\b\d[\d,.]*\s*k?\+?\s*(?:bettors|members|users|subscribers)\b|\b(?:thousands|hundreds) of\b|\bdays? free\b|\bfree for\b|\bemail\b|bet365|betmgm|caesars|pinnacle|outlier|"
                    r"\bdiscord\b|fanduel|draftkings|betrivers|pickfinder|oddsjam|sharpstack|competitor|sportsbook|arbitrage|\bmiddles?\b", re.I)


@pytest.fixture
def page(srv, monkeypatch):
    monkeypatch.setenv("SCOUT_LANDING_STORY", "1")
    for k in ("SCOUT_LANDING_FEATURES", "SCOUT_LANDING_HERO", "SCOUT_LANDING_PRO", "SCOUT_LANDING_AD"):
        monkeypatch.delenv(k, raising=False)
    monkeypatch.setenv("SCOUT_SOCCER_ENABLED", "1")              # the page that ships lists six sports
    monkeypatch.setenv("SCOUT_TENNIS_ENABLED", "1")
    seed(srv, monkeypatch, board())
    landing_v3.reset()
    yield srv
    wait_builder()
    landing_v3.reset()


def visible(s):
    s = re.sub(r"(?s)<(script|style)\b.*?</\1>", " ", s)
    return re.sub(r"\s+", " ", re.sub(r"<[^>]+>", " ", s))


def test_on_by_default_and_needs_the_hero(monkeypatch):
    monkeypatch.setenv("SCOUT_LANDING_STORY", "1")
    for k in ("SCOUT_LANDING_FEATURES", "SCOUT_LANDING_HERO", "SCOUT_LANDING_PRO"):
        monkeypatch.delenv(k, raising=False)
    assert landing_v3.pro_enabled()
    for off in ("0", "false", "off"):
        monkeypatch.setenv("SCOUT_LANDING_PRO", off)
        assert not landing_v3.pro_enabled()
    monkeypatch.delenv("SCOUT_LANDING_PRO", raising=False)
    monkeypatch.setenv("SCOUT_LANDING_HERO", "0")
    assert not landing_v3.pro_enabled()                    # the centred head is the hero's: no hero, no upgrade pass
    monkeypatch.delenv("SCOUT_LANDING_HERO", raising=False)
    monkeypatch.setenv("SCOUT_LANDING_STORY", "0")
    assert not landing_v3.pro_enabled()


def test_the_template_without_the_upgrade_blocks_is_the_prior_template():
    s = (ROOT / "web/v3/landing-story.html").read_bytes().replace(b"\r\n", b"\n").decode("utf-8")
    s = re.sub(r"(?s)<!--if:PRO-->.*?<!--/if:PRO-->", "", s)
    s = re.sub(r"(?s)<!--if:NOPRO-->(.*?)<!--/if:NOPRO-->", r"\1", s)
    assert hashlib.sha256(s.encode("utf-8")).hexdigest()[:16] == PRIOR_TEMPLATE


def test_off_serves_the_prior_page(page, monkeypatch):
    monkeypatch.setenv("SCOUT_LANDING_PRO", "0")
    landing_v3.reset()
    s = render(page); doc = Structure(); doc.feed(s)
    assert 'class="hx-page"' in s and "Every player prop.<br><span>One board.</span>" in s and "f-board" in doc.ids
    assert "body.pro" not in s and "pro-" not in s and 'id="sp"' not in s and 'id="tools"' not in s and 'id="why"' not in s
    assert "One plan. Every sport." in s and "Five tools. One board." in s
    assert "{{" not in s and "<!--if:" not in s and "<!--/if:" not in s


def test_structure_is_one_complete_response(page):
    s = render(page); doc = Structure(); doc.feed(s)
    assert 'class="hx-page pro"' in s
    assert len(doc.ids) == len(set(doc.ids))
    assert all(i in doc.ids for i in SECTIONS + ("hx", "signin-error", "fx-card", "fx-maps", "fx-lines", "fx-slip", "hw", "sp", "acc"))
    assert "f-board" not in doc.ids and "fx-board" not in doc.ids          # the hero is the board; the line section shows it in full
    assert not doc.scripts                                                 # no script fetched; the only pictures are the device hero's
    assert [i.get("src") for i in doc.images] == ["/landing/pro-laptop.webp", "/landing/pro-tablet.webp", "/landing/pro-phone.webp"]
    assert all(i.get("loading") == "lazy" and i.get("width") and i.get("height") and len(i.get("alt") or "") > 20 for i in doc.images)
    assert all(h[1:] in doc.ids for h in doc.links if h.startswith("#")), [h for h in doc.links if h.startswith("#") and h[1:] not in doc.ids]
    assert "{{" not in s and "<!--if:" not in s and "<!--/if:" not in s
    # nav, hero, the slip section, the comparison, final, dock + the demo's own data-join: all the Monthly checkout
    assert s.count(JOIN.replace("&", "&amp;")) >= 8
    assert s.count("<h1") == 1 and "Every player prop, graded" in s and "before you lock it in." in s
    assert "One membership. Every sport." in s and "One plan." not in s
    assert "Frequently asked questions" in s and "By hand, or on one board." in s and "Your sports. One membership." in s
    # a Lean row has no letter: neither the description nor the copy says every line gets one
    assert '<meta name="description" content="PrizePicks and Underdog player props with a projection, a model estimate and a letter grade or Lean' in s
    assert "gets a letter grade" not in s and "estimate and letter." not in s


def test_copy_has_no_banned_word_and_no_claim(page):
    b = landing_v3.build(page, JOIN, fetch=False)
    assert hits(words(b)) == []
    assert hits(strip_js_comments(inline_js(b))) == []
    t = visible(b.decode("utf-8"))
    # the member reviews are members' own words (their own filter: landing_v3._MONEY); everything else is the page's copy
    own = t.replace(visible(re.search(r'(?s)<ul class="review-track">.*?</ul>', b.decode("utf-8")).group(0)), " ")
    assert not CLAIMS.search(own), CLAIMS.search(own)
    # the phrases the story page has always kept out of its own copy (tests/test_landing_hero.py, test_landing_features.py)
    assert not re.search(r"hit rate|guarantee|lock of|sure thing|most accurate", own, re.I)
    # a Lean row has no letter: the page never says every line gets one
    assert "letter grade or Lean" in own and not re.search(r"every (line|prop) gets[^.]*letter", own, re.I)
    js = (ROOT / "web/v3/landing-pro.js").read_text(encoding="utf-8")
    css = (ROOT / "web/v3/landing-pro.css").read_text(encoding="utf-8")
    assert not re.search(r"\bfetch\(|XMLHttpRequest|/api/|localStorage|sessionStorage|document\.cookie", js)
    assert "prefers-reduced-motion" in js and "prefers-reduced-motion" in css
    # every rule of the sheet is scoped to the upgraded page (keyframes and their steps aside)
    rules = re.sub(r"(?s)/\*.*?\*/", "", css)
    rules = re.sub(r"(?s)@keyframes[^{]*\{(?:[^{}]*\{[^{}]*\})*[^{}]*\}", "", rules)
    sels = [x.strip() for x in re.findall(r"(?:^|[{}])\s*([^{}@]+?)\s*\{", rules)]
    assert sels and all("body.pro" in part for sel in sels for part in sel.split(",")), [s for s in sels if "body.pro" not in s][:5]


def test_sports_switcher_lists_only_the_sports_that_are_on(page, monkeypatch):
    monkeypatch.setattr(landing_v3, "sports_on", lambda: ["cs2", "nba"])
    landing_v3.reset()
    s = render(page)
    assert re.findall(r'id="sp-t-([a-z0-9]+)"', s) == ["cs2", "nba"] and re.findall(r'id="sp-p-([a-z0-9]+)"', s) == ["cs2", "nba"]
    assert len(re.findall(r'id="sp-t-[a-z0-9]+"[^>]*aria-selected="true"', s)) == 1 and 'id="sp-t-cs2" aria-controls="sp-p-cs2" aria-selected="true"' in s
    assert 'id="sp-p-nba" aria-labelledby="sp-t-nba" data-sp="nba" tabindex="0" hidden' in s
    assert "<span>Covering</span><b>2</b>" in s and "One membership covers CS2 and NBA." in s
    assert "Tennis" not in visible(re.search(r'(?s)<section class="pro-sec pro-sp".*?</section>', s).group(0))
    # every sport that can be switched on has its facts, and they are facts only: no digit beyond a map / set number or a stat name
    for key, (blurb, markets, adds) in landing_v3.PRO_SPORTS.items():
        assert key in landing_v3.LONG and markets and len(adds) == 3
        assert not re.search(r"\d\s?%|\$", " ".join((blurb,) + markets + adds))


def test_rating_shows_only_with_a_published_average(page, monkeypatch):
    s = render(page)
    assert 'class="pro-pill"' in s and "<span>Rated</span>" in s and "4.8" in s
    few = dict(REVIEWS, summary=dict(REVIEWS["summary"], count=4))          # under ten reviews: no average is shown anywhere
    seed(page, monkeypatch, board(), rv=few)
    landing_v3.reset()
    s = render(page)
    assert 'class="pro-pill"' not in s and "<span>Rated</span>" not in s
    assert s.count("<li><span>") == 3                                       # the fact strip keeps its three product facts


def test_scene_numbers_are_the_saved_examples(page):
    """Nothing in the animated scenes is typed in fresh: each number is one the demos already show from the member board of
    2026-11-25 (web/v3/landing-hero.js rows, web/v3/landing-features.js card and slip data, the published Power multiples)."""
    s = render(page)
    hero = (ROOT / "web/v3/landing-hero.js").read_text(encoding="utf-8")
    feat = (ROOT / "web/v3/landing-features.js").read_text(encoding="utf-8")
    # how it works: the PrizePicks rows of the hero, FL1T's card, the three-leg slip
    for frag in ("pp: {line: 30.5, side: 'Under', p: 58.8, g: 'B', hit: 7}", "pp: {line: 30, side: 'Under', p: 58.6, g: 'B', hit: 5}",
                 "pp: {line: 30, side: 'Under', p: 63.1, g: 'B+', hit: 6}", "proj: 27.5", "pp: {line: 24.5, side: 'Over', p: 57.6, g: 'B', hit: 7}",
                 "ud: {line: 29.5, side: 'Under', p: 53.8, g: null, hit: 7}", "POWER = {2: 3, 3: 6, 4: 10}"):
        assert frag in hero, frag
    how = s[s.index('<ol class="hw" id="hw">'):s.index("</ol>", s.index('<ol class="hw" id="hw">'))]
    for shown in ("58.8%", "58.6%", "63.1%", "Under 30.5", "Under 30", "Projection <b>27.5</b>", "Line <b>30</b>", "6<small>/10</small>",
                  "Over 24.5", '<i class="x2">3×</i><i class="x3">6×</i>', "2 picks", "3 picks"):
        assert shown in how, shown
    assert set(re.findall(r"\d+(?:\.\d+)?%", how)) == {"58.8%", "58.6%", "63.1%"}
    # tools: Twistzz's last ten against the PrizePicks line, oldest first, the bars coloured by the side they landed on
    last20 = [int(x) for x in re.search(r"const LAST20 = \[([^\]]+)\]", feat).group(1).split(",")]
    bars = re.findall(r'<i class="([uo])" style="--h:(\d+)%"><em>(\d+)</em></i>', s)
    assert [int(v) for _c, _h, v in bars] == last20[:10][::-1]
    assert [c for c, _h, _v in bars] == ["u" if v < 30.5 else "o" for v in last20[:10][::-1]]
    assert all(int(h) == round(int(v) / 50 * 100) for _c, h, v in bars)
    for n in (5, 10, 20):
        assert f"<b>{sum(v < 30.5 for v in last20[:n])}</b>/{n}<small>L{n}</small>" in s
    assert "ud: {line: 29.5, from: 30.5, side: 'Under', p: 53.8" in feat and "Against HEROIC’s current core: <b>28, 23, 25</b>" in feat
    for frag in ("name: 'EmiliaQAQ', sub: 'Lynn Vision vs PARIVISION', side: 'Over', line: 24.5, stat: 'Kills', per: 'Maps 1-2', p: 57.6, g: 'B'",
                 "name: 'Brandon Miller', sub: 'CHI at CHA', side: 'Under', line: 3.5, stat: 'Assists', per: 'Full game', p: 65.4, g: 'A'",
                 "name: 'Tutu Atwell', sub: 'GB at LAR', side: 'Under', line: 23.5, stat: 'Receiving yards', per: 'Full game', p: 70.7, g: 'A'"):
        assert frag in feat, frag
    tools = s[s.index('<ul class="tl-grid">'):s.index("</ul>", s.index('<ul class="tl-grid">'))]
    assert set(re.findall(r"\d+(?:\.\d+)?%", visible(tools))) == {"58.8%", "53.8%", "58.6%", "63.1%"}
    # every tile, value by value, against the saved rows (a Lean row never takes a letter)
    rows = {m.group(1): m for m in re.finditer(r"\{name: '([^']+)', role: '[^']*', team: '[^']*', match: '[^']*', proj: ([\d.]+),\s*"
                                               r"ud: \{line: ([\d.]+)(?:, from: ([\d.]+))?, side: '(\w+)', p: ([\d.]+), g: (null|'[^']+')[^}]*\}, "
                                               r"pp: \{line: ([\d.]+)(?:, from: [\d.]+)?, side: '(\w+)', p: ([\d.]+), g: (null|'[^']+')", feat)}
    assert {"Twistzz", "JBOEN", "FL1T"} <= set(rows)

    def letter(g, side):
        return f"Lean {side}" if g == "null" else g.strip("'").replace("-", "−")
    tw = rows["Twistzz"]
    cmp_ = re.search(r'<div class="vz vz-cmp".*?</div></div>', tools, re.S).group(0)
    assert f'<small>PrizePicks</small><b>{tw.group(8)}</b><span>{tw.group(9)} {float(tw.group(10)):.1f}%</span><i class="hw-g">{letter(tw.group(11), tw.group(9))}</i>' in cmp_
    assert f'<small>Underdog</small><b>{tw.group(3)}</b><span>{tw.group(5)} {float(tw.group(6)):.1f}%</span><i class="hw-g lean">{letter(tw.group(7), tw.group(5))}</i>' in cmp_
    assert tw.group(7) == "null" and 'class="hw-g lean">Lean Under' in cmp_          # the Underdog line is a Lean: no letter
    assert f'<small>Opened</small><b>{tw.group(4)}</b>' in tools and f'<small>Now</small><b>{tw.group(3)}</b>' in tools
    assert f'<em class="mv-tag">Line moved from {tw.group(4)}</em>' in tools and float(tw.group(4)) > float(tw.group(3))
    h2h = [int(x) for x in re.findall(r"<span><b>(\d+)</b><i>Under</i></span>", tools)]
    assert h2h == [28, 23, 25] and all(v < float(tw.group(8)) for v in h2h) and f"line {tw.group(8)}" in tools
    res = re.search(r'<div class="fl-res">(.*?)</div>', tools, re.S).group(1)
    for name in ("Twistzz", "JBOEN", "FL1T"):               # the filter's result: Underdog, Under, lines that differ between the apps
        r = rows[name]
        assert r.group(5) == "Under" and r.group(3) != r.group(8)
        cls = "hw-g lean" if r.group(7) == "null" else "hw-g"
        assert f'<span><b>{name}</b> Under {r.group(3)}<i class="{cls}">{letter(r.group(7), "Under")}</i></span>' in res, name
    assert res.count("<span>") == 3
    for nm, sd, ln, g in (("EmiliaQAQ", "Over", "24.5", "B"), ("Brandon Miller", "Under", "3.5", "A"), ("Tutu Atwell", "Under", "23.5", "A")):
        assert f"<b>{nm}</b> {sd} {ln}<i class=\"hw-g{' a' if g == 'A' else ''}\">{g}</i>" in tools, nm
    assert "<small>All-hit payout</small><b>6×</b>" in tools and "<span>3 picks</span>" in tools          # Power, three picks
    assert f"<b>Twistzz · Under {tw.group(8)}</b>" in tools and f"Line <b>{tw.group(8)}</b>" in tools and f"Estimate <b>{float(tw.group(10)):.1f}%</b>" in tools
    for name in ("Twistzz", "JBOEN", "FL1T"):               # the device scene repeats the hero's PrizePicks rows
        r = rows[name]
        assert f"<span><b>{name}</b>Under {r.group(8)}<em>{float(r.group(10)):.1f}%</em><i class=\"hw-g\">{letter(r.group(11), 'Under')}</i></span>" in tools, name
    # both blocks say what they are, and each scene is decoration beside words that carry the meaning
    assert s.count("Saved examples from the member board, Nov 25, 2026. Not current lines. A model estimate is a chance, not a promise.") == 1
    assert s.count("Saved example rows from the member board, Nov 25, 2026. Not current lines.") == 1
    scenes = re.findall(r'<div class="(?:hw-v|vz) [^"]*"([^>]*)>', s)
    assert len(scenes) == 11 and all('aria-hidden="true"' in a for a in scenes)
    assert tools.count("<h3>") == 8 and how.count("<h3>") == 3 and how.count("<p>") == 3


def test_new_scripts_and_styles_stay_inside_the_rules():
    js = (ROOT / "web/v3/landing-pro.js").read_text(encoding="utf-8")
    css = (ROOT / "web/v3/landing-pro.css").read_text(encoding="utf-8")
    assert not re.search(r"\bfetch\(|XMLHttpRequest|/api/|localStorage|sessionStorage|document\.cookie|innerHTML", js)
    assert "document.hidden" in js and "prefers-reduced-motion" in js and "IntersectionObserver" in js
    # every animation is under .motion (set only when the visitor has not asked for reduced motion) and animates no layout box
    anim = re.findall(r"(?m)^([^{}@\n][^{}]*)\{[^{}]*\banimation:", re.sub(r"(?s)/\*.*?\*/", "", css))
    assert anim and all(".motion " in part for sel in anim for part in sel.split(",")), [a for a in anim if ".motion " not in a][:3]
    frames = "".join(re.findall(r"(?s)@keyframes[^{]*\{((?:[^{}]*\{[^{}]*\})*)", css))
    assert not re.search(r"\b(width|height|margin|padding|font-size)\s*:", frames)



def test_each_review_card_shows_that_reviews_own_stars(page, monkeypatch):
    """The stars on a card are read from the review it quotes - never a fixed five."""
    s = render(page)
    cards = re.findall(r'<li><figure class="rq">(.*?)</figure></li>', s, re.S)
    assert cards and all('<p class="rq-st">' in c for c in cards)
    assert all('<span aria-hidden="true">★★★★★<i></i></span><span class="sr-only">Rated 5 out of 5</span>' in c for c in cards)   # the fixture's are all five
    four = dict(REVIEWS, reviews=[dict(r, stars=4) if r["id"] == 7 else r for r in REVIEWS["reviews"]])
    seed(page, monkeypatch, board(), rv=four)
    landing_v3.reset()
    s = render(page)
    card = next(c for c in re.findall(r'<li><figure class="rq">(.*?)</figure></li>', s, re.S) if "Reasons behind each prop" in c)
    assert '<span aria-hidden="true">★★★★<i>★</i></span><span class="sr-only">Rated 4 out of 5</span>' in card
    monkeypatch.setenv("SCOUT_LANDING_PRO", "0")            # the prior page prints no stars on its cards
    landing_v3.reset()
    assert "rq-st" not in render(page)


def test_request_path_serves_one_built_object(page, monkeypatch):
    monkeypatch.setattr(landing_v3, "_kick", lambda *a: None)
    a = landing_v3.page(page, JOIN)
    assert landing_v3.page(page, JOIN) is a and b'class="hx-page pro"' in a


def test_700_signed_out_visitors_get_one_body_and_one_etag(page, monkeypatch):
    """The upgraded page keeps the capacity rule: one prebuilt body, one ETag, gzip once, a 304 for a repeat visit."""
    import threading
    import time
    from concurrent.futures import ThreadPoolExecutor
    from http.server import ThreadingHTTPServer

    import server
    from tests.test_landing_v3 import get
    monkeypatch.setattr(ThreadingHTTPServer, "request_queue_size", 2048)
    httpd = ThreadingHTTPServer(("127.0.0.1", 0), server.Handler)
    httpd.daemon_threads = True
    threading.Thread(target=httpd.serve_forever, daemon=True).start()
    port = httpd.server_address[1]
    try:
        want = get(port, "/")[2]
        assert b'class="hx-page pro"' in want and b'id="sports"' in want
        wait_builder()

        def one(_):
            for attempt in range(3):
                try:
                    return get(port, "/", {"Accept-Encoding": "gzip"})
                except OSError:
                    time.sleep(0.2 * (attempt + 1))
            return get(port, "/", {"Accept-Encoding": "gzip"})

        with ThreadPoolExecutor(max_workers=700) as pool:
            out = list(pool.map(one, range(700)))
        assert all(st == 200 for st, _h, _b in out)
        assert len({b for _s, _h, b in out}) == 1 and len({h["etag"] for _s, h, _b in out}) == 1
        assert out[0][1].get("content-encoding") == "gzip" and len(out[0][2]) < 110_000       # the whole page, compressed
        st, _h, _b = get(port, "/", {"If-None-Match": out[0][1]["etag"], "Accept-Encoding": "gzip"})
        assert st == 304
    finally:
        httpd.shutdown(); httpd.server_close()


# ---- in a real browser ----
# The browser fixture is made here, lazily, so the tests above run in the offline job too (importing it from
# tests/test_upgrade_browser.py skips this whole file when Playwright is not installed).
@pytest.fixture(scope="module")
def browser():
    sync_api = pytest.importorskip("playwright.sync_api")
    with sync_api.sync_playwright() as pw:
        try:
            b = pw.chromium.launch()
        except sync_api.Error as e:
            pytest.skip(f"chromium missing: {e}")
        yield b
        b.close()


@pytest.fixture
def live(page):
    import threading
    from http.server import ThreadingHTTPServer
    import server
    httpd = ThreadingHTTPServer(("127.0.0.1", 0), server.Handler)
    httpd.daemon_threads = True
    threading.Thread(target=httpd.serve_forever, daemon=True).start()
    yield f"http://127.0.0.1:{httpd.server_address[1]}/"
    httpd.shutdown(); httpd.server_close()


def open_(browser, url, size, motion="reduce"):
    c = browser.new_context(viewport={"width": size[0], "height": size[1]}, reduced_motion=motion, color_scheme="dark")
    c.route("https://fonts.*/**", lambda r: r.abort())
    p = c.new_page()
    p.errs, p.reqs = [], []
    p.on("pageerror", lambda e: p.errs.append(str(e)))
    p.on("console", lambda m: p.errs.append(m.text) if m.type == "error" and "ERR_FAILED" not in m.text else None)
    p.on("request", lambda r: p.reqs.append((r.resource_type, r.url)))
    p.goto(url, wait_until="load")
    # reduced motion paints every stage's finished frame at once; with motion a stage plays when it scrolls into view
    # (attached, not visible: the hero window is hidden at 980 px and under, where the three devices stand in for it)
    p.wait_for_selector("#fx-slip .fx-legs li" if motion == "reduce" else "#hx .hx-row", state="attached")
    return c, p


@pytest.mark.parametrize("size", [(320, 640), (390, 844), (601, 900), (620, 900), (700, 900), (768, 1024), (880, 900), (1440, 900)], ids=lambda s: str(s[0]))
def test_page_fits_and_every_new_block_shows(browser, live, size):
    c, p = open_(browser, live, size)
    try:
        assert p.evaluate("document.documentElement.scrollWidth") <= size[0]
        assert p.evaluate("document.body.classList.contains('pro')")
        # nothing but the page itself is requested (fonts are blocked here; in production they are the one stylesheet link)
        assert [r for r in p.reqs if r[0] in ("fetch", "xhr", "script")] == []
        pics = [r[1].split("/landing/")[-1] for r in p.reqs if r[0] == "image"]
        # the device hero's three real screens load where it shows (980 px and under) and nowhere else
        assert sorted(pics) == (["pro-laptop.webp", "pro-phone.webp", "pro-tablet.webp"] if size[0] <= 980 else []), pics
        # reduced motion: every revealed block is fully shown
        assert p.evaluate("""[...document.querySelectorAll('.pro-rv, .tl-grid > li')].every(e => { const cs = getComputedStyle(e);
            return cs.opacity === '1' && (cs.transform === 'none' || cs.transform === 'matrix(1, 0, 0, 1, 0, 0)'); })""")
        # the head: one centred statement, the Join button on the first screen, the product window after it
        h1 = p.locator("h1").bounding_box(); go = p.locator(".real-actions .hx-go").bounding_box()
        win = p.locator("#hx" if size[0] > 980 else "#dv3").bounding_box()
        assert abs((h1["x"] + h1["width"] / 2) - size[0] / 2) < 3
        assert go["y"] + go["height"] < size[1] and go["height"] >= 48 and win["y"] > go["y"] + go["height"]
        # no text is cut off sideways in the new blocks, and no two tool tiles overlap
        assert p.evaluate("""[...document.querySelectorAll('.pro-facts li, .tl-grid li, .sp-panel:not([hidden]) *, .why-t th, .why-t td, .pro-hd *')]
            .every(e => e.scrollWidth <= e.clientWidth + 1 || getComputedStyle(e).display === 'inline')""")
        boxes = p.evaluate("[...document.querySelectorAll('.tl-grid li')].map(e => { const r = e.getBoundingClientRect(); return [r.left, r.top, r.right, r.bottom]; })")
        assert len(boxes) == 8
        for i, a in enumerate(boxes):
            for b in boxes[i + 1:]:
                assert a[2] <= b[0] + 1 or b[2] <= a[0] + 1 or a[3] <= b[1] + 1 or b[3] <= a[1] + 1, (a, b)
        # the comparison keeps all eight rows readable, the Prop Grader answer visible in each
        assert p.locator(".why-t tbody tr").count() == 8
        assert p.evaluate("[...document.querySelectorAll('.why-t td.pg')].every(e => e.getBoundingClientRect().width > 120 && e.innerText.trim().length > 8)")
        # plans: three link cards, tall enough to tap
        cards = p.locator("#plans a.pk-c")
        assert cards.count() == 3 and all(cards.nth(i).bounding_box()["height"] >= 44 for i in range(3))
        # each plan card stays inside its list and no two overlap (601-760 px used to push the Yearly card off the page)
        pk = p.evaluate("(() => { const u = document.querySelector('#plans .pk').getBoundingClientRect(); return [[u.left, u.right], [...document.querySelectorAll('#plans a.pk-c')].map(e => { const r = e.getBoundingClientRect(); return [r.left, r.top, r.right, r.bottom]; })]; })()")
        assert all(b[0] >= pk[0][0] - 1 and b[2] <= pk[0][1] + 1 for b in pk[1]), pk
        for i, a in enumerate(pk[1]):
            for b in pk[1][i + 1:]:
                assert a[2] <= b[0] + 1 or b[2] <= a[0] + 1 or a[3] <= b[1] + 1 or b[3] <= a[1] + 1, (a, b)
        assert not p.errs, p.errs
    finally:
        c.close()


@pytest.mark.parametrize("size", [(320, 640), (390, 844), (768, 1024), (1024, 768), (1440, 900)], ids=lambda s: str(s[0]))
def test_new_blocks_survive_a_wide_fallback_font(browser, live, size):
    """When the web font does not load the page falls back to whatever the device has; on Linux that is a much wider face (the
    first CI run cut "L5 · L10 · L20" in the fact strip at 320, 390 and 768). Every glyph forced to monospace - wider than any
    fallback - still leaves no text cut off in the new blocks and no horizontal scroll."""
    c, p = open_(browser, live, size)
    try:
        p.add_style_tag(content="*{font-family:monospace!important}")
        p.wait_for_timeout(300)
        for tab in p.locator("#sp [role=tab]").all():
            tab.click()
            cut = p.evaluate("""sel => [...document.querySelectorAll(sel)]
                .filter(e => e.scrollWidth > e.clientWidth + 1 && getComputedStyle(e).display !== 'inline' && !e.classList.contains('sr-only') && getComputedStyle(e).visibility !== 'hidden')
                .map(e => [e.tagName, String(e.className).slice(0, 20), e.textContent.trim().slice(0, 30), e.scrollWidth, e.clientWidth])""",
                             ".pro-facts li, .pro-facts li *, .tl-grid li, .tl-grid li *, .sp-panel:not([hidden]) *, .why-t th, .why-t td, "
                             ".pro-hd *, .pk-c, .pk-c *, .pro-pill, .pro-pill *, .faq-hd *, .real-heading > *, .fx-k, .why-cta *, .plan *, "
                             ".hw-c *, .hw-apps, .hw-row, .hw-top, .hw-track, .hw-l10, .hw-pay, .tl-c *, .vz-tal, .vc, .h2h span, .au-set span, .vp-saved")
            assert cut == [], cut
            assert p.evaluate("document.documentElement.scrollWidth") <= size[0]
        assert not p.errs, p.errs
    finally:
        c.close()


@pytest.mark.parametrize("size", [(390, 844), (1440, 900)], ids=lambda s: str(s[0]))
def test_sports_tabs_work_by_click_and_keyboard(browser, live, size):
    c, p = open_(browser, live, size)
    try:
        tabs = p.locator("#sp [role=tab]")
        n = tabs.count()
        assert n == 6 and p.locator("#sp [role=tabpanel]:not([hidden])").count() == 1
        assert p.evaluate("[...document.querySelectorAll('#sp [role=tabpanel]')].filter(e => getComputedStyle(e).visibility === 'visible' && e.offsetParent !== null).length") == 1
        assert p.evaluate("getComputedStyle(document.getElementById('sp').querySelector('[role=tablist]')).overflowX") == "visible"   # all six tabs on screen, no sideways strip
        tb = p.evaluate("[...document.querySelectorAll('#sp [role=tab]')].map(e => { const r = e.getBoundingClientRect(); return [r.left, r.right]; })")
        assert all(l >= 0 and r <= size[0] for l, r in tb), tb
        for i in range(n):
            tabs.nth(i).click()
            key = tabs.nth(i).get_attribute("data-sp")
            assert tabs.nth(i).get_attribute("aria-selected") == "true" and p.locator("#sp [aria-selected=true]").count() == 1
            shown = p.locator("#sp [role=tabpanel]:not([hidden])")
            assert shown.count() == 1 and shown.get_attribute("id") == f"sp-p-{key}"
            assert shown.locator(".sp-mk li").count() >= 2 and shown.locator(".sp-side li").count() == 3
            assert tabs.nth(i).bounding_box()["height"] >= 40
            assert p.evaluate("document.documentElement.scrollWidth") <= size[0]
        tabs.nth(n - 1).focus()
        p.keyboard.press("ArrowRight")                                      # wraps to the first, focus follows the selection
        assert p.evaluate("document.activeElement.id") == tabs.nth(0).get_attribute("id")
        assert tabs.nth(0).get_attribute("aria-selected") == "true" and tabs.nth(n - 1).get_attribute("tabindex") == "-1"
        p.keyboard.press("End")
        assert tabs.nth(n - 1).get_attribute("aria-selected") == "true"
        p.keyboard.press("Home")
        assert tabs.nth(0).get_attribute("aria-selected") == "true"
        assert not p.errs, p.errs
    finally:
        c.close()


@pytest.mark.parametrize("size", [(390, 844), (1440, 900)], ids=lambda s: str(s[0]))
def test_demos_still_work_without_the_board_section(browser, live, size):
    """The feature script mounts each stage by id: with section 01 gone the other four still render their finished frames and
    answer clicks, and the line section is the full board (all six saved rows before a view is chosen)."""
    c, p = open_(browser, live, size)
    try:
        assert p.locator("#fx-board").count() == 0 and p.locator(".fx-sec").count() == 4
        assert p.locator("#fx-slip .fx-legs li[data-id]").count() == 3 and "6×" in p.inner_text("#fx-slip .fx-pay")
        assert p.locator("#fx-maps .fx-map[aria-pressed=true]").count() == 2 and "14.84" in p.inner_text("#fx-maps .fx-comb")
        p.click("#fx-card [data-tab=lines]"); p.click("#fx-card [data-book=ud]")
        assert "53.8%" in p.inner_text("#fx-card .fx-dp")
        assert p.locator("#fx-lines .fx-row:not([hidden])").count() == 5    # reduced motion ends on the "Lines differ" view
        p.click("#fx-lines .fx-vbtn"); p.click("#fx-lines [data-view=all]")
        assert p.locator("#fx-lines .fx-row:not([hidden])").count() == 6
        p.click("#fx-lines [data-app=pp]")
        assert "58.8%" in p.inner_text("#fx-lines .fx-row >> nth=0")
        if size[0] > 980:                                                   # the hero window is the board: a row opens its card
            p.click("#hx .hx-pick >> nth=1")
            assert "JBOEN" in p.inner_text("#hx")
        else:                                                               # phones and tablets: the three devices stand in for it
            assert not p.locator("#hx").is_visible() and p.locator("#dv3").is_visible()
        assert p.evaluate("document.documentElement.scrollWidth") <= size[0]
        assert not p.errs, p.errs
    finally:
        c.close()


def test_motion_reveals_finish_and_nothing_stays_hidden(browser, live):
    c, p = open_(browser, live, (1440, 900), motion="no-preference")
    try:
        h = p.evaluate("document.documentElement.scrollHeight")
        for y in range(0, h, 500):
            p.evaluate(f"window.scrollTo(0, {y})"); p.wait_for_timeout(60)
        p.wait_for_timeout(1500)
        assert p.evaluate("[...document.querySelectorAll('.pro-rv')].every(e => e.classList.contains('seen'))")
        assert p.evaluate("[...document.querySelectorAll('.pro-rv, .tl-grid > li')].every(e => getComputedStyle(e).opacity === '1')")
        assert not p.errs, p.errs
    finally:
        c.close()


def test_how_it_works_steps_take_turns_and_a_pointer_holds_one(browser, live):
    c, p = open_(browser, live, (1440, 900), motion="no-preference")
    try:
        p.locator("#how").scroll_into_view_if_needed()
        p.wait_for_selector("#hw.live .hw-s.on")
        first = p.evaluate("document.querySelector('#hw .hw-s.on').dataset.step")
        seen = {first}
        for _ in range(60):                                                 # two more turns within about nine seconds
            p.wait_for_timeout(150)
            assert p.locator("#hw .hw-s.on").count() == 1                   # never two at once, never none
            seen.add(p.evaluate("document.querySelector('#hw .hw-s.on').dataset.step"))
            if seen == {"1", "2", "3"}:
                break
        assert seen == {"1", "2", "3"}, seen
        # the active scene is animating, the others rest in their finished frame
        assert p.evaluate("document.querySelector('#hw .hw-s.on').getAnimations({subtree: true}).length") > 0
        assert p.evaluate("[...document.querySelectorAll('#hw .hw-s:not(.on)')].every(s => s.getAnimations({subtree: true}).filter(a => a.animationName).length === 0)")
        # a pointer on a step plays it and keeps it while it stays there
        point(p, '#hw .hw-s[data-step="2"]')                               # a mouse that moved there (a card scrolled under a resting one is not held)
        p.wait_for_timeout(300)
        assert p.evaluate("document.querySelector('#hw .hw-s.on').dataset.step") == "2"
        p.wait_for_timeout(4600)
        assert p.evaluate("document.querySelector('#hw .hw-s.on').dataset.step") == "2"
        # the finished frame of every scene is complete: nothing left hidden
        p.mouse.move(5, 5)
        p.wait_for_timeout(3200)
        assert p.evaluate("""[...document.querySelectorAll('#hw .hw-s:not(.on) .hw-row, #hw .hw-s:not(.on) .leg, #hw .hw-s:not(.on) .hw-g, #hw .hw-s:not(.on) .x3, #hw .hw-s:not(.on) .hw-chk')]
            .every(e => getComputedStyle(e).opacity === '1')""")
        assert not p.errs, p.errs
    finally:
        c.close()


def test_how_it_works_is_a_swipe_row_on_a_phone(browser, live):
    c, p = open_(browser, live, (390, 844), motion="no-preference")
    try:
        p.locator("#how").scroll_into_view_if_needed()
        p.wait_for_timeout(600)
        box = p.evaluate("(() => { const h = document.getElementById('hw'); return [h.scrollWidth, h.clientWidth, document.documentElement.scrollWidth]; })()")
        assert box[0] > box[1] and box[2] <= 390                          # the row scrolls sideways; the page does not
        cards = p.evaluate("[...document.querySelectorAll('#hw .hw-s')].map(e => { const r = e.getBoundingClientRect(); return [r.left, r.right]; })")
        assert cards[0][0] >= 0 and cards[0][1] < 390 and cards[1][0] < 390    # the first card whole, the second one peeking in
        p.locator("#hw").evaluate("h => h.scrollTo({left: h.scrollWidth, behavior: 'instant'})")
        p.wait_for_function("document.querySelector('#hw .hw-s.on') && document.querySelector('#hw .hw-s.on').dataset.step === '3'", timeout=5000)
        assert p.locator("#hw .hw-s.on").count() == 1
        assert not p.errs, p.errs
    finally:
        c.close()


@pytest.mark.parametrize("size", [(390, 844), (1440, 900)], ids=lambda s: str(s[0]))
def test_tool_tiles_play_in_view_and_end_complete(browser, live, size):
    c, p = open_(browser, live, size, motion="no-preference")
    try:
        assert p.locator(".tl-grid li.play").count() == 0                   # nothing plays before it is seen
        # each tile is brought into view and waited for (the page above is still settling on a slow machine: its demo stages
        # draw as they are reached, so a walk by pixel offsets measured up front can stop short of the last row)
        for i in range(8):
            p.evaluate("i => document.querySelectorAll('.tl-grid li')[i].scrollIntoView({block: 'center', behavior: 'instant'})", i)
            p.wait_for_function("i => document.querySelectorAll('.tl-grid li')[i].classList.contains('play')", arg=i, timeout=8000)
        assert p.locator(".tl-grid li.play").count() == 8
        p.wait_for_timeout(4200)                                            # the longest scene (the two lines trading the ring) has ended
        assert p.evaluate("""[...document.querySelectorAll('.vz-bars i.u, .vz-line, .vz-tal span, .vc, .mv, .mv-dot, .mv-tag, .h2h span, .fl-chips span, .au-set span, .au-legs span, .au-pay, .vp-saved, .dv')]
            .filter(e => getComputedStyle(e.closest('.vz')).display !== 'none').every(e => getComputedStyle(e).opacity === '1')""")
        assert p.evaluate("[...document.querySelectorAll('.tl-grid li')].every(t => t.getAnimations({subtree: true}).every(a => a.playState === 'finished'))")
        assert p.evaluate("document.documentElement.scrollWidth") <= size[0]
        assert not p.errs, p.errs
    finally:
        c.close()


@pytest.mark.parametrize("size", [(390, 844), (1440, 900)], ids=lambda s: str(s[0]))
def test_reduced_motion_runs_no_scene(browser, live, size):
    c, p = open_(browser, live, size)                                      # reduced motion
    try:
        h = p.evaluate("document.documentElement.scrollHeight")
        for y in range(0, h, 700):
            p.evaluate(f"window.scrollTo(0, {y})"); p.wait_for_timeout(40)
        assert p.locator("#hw .hw-s.on").count() == 0 and not p.evaluate("document.getElementById('hw').classList.contains('live')")
        assert p.locator(".tl-grid li.play").count() == 0
        assert p.evaluate("[...document.querySelectorAll('#how, #tools, #sports, #why')].every(s => s.getAnimations({subtree: true}).length === 0)")
        assert p.evaluate("""[...document.querySelectorAll('#hw .hw-row, #hw .leg, #hw .x3, #hw .hw-chk, .h2h span, .vp-saved, .dv, .au-legs span, .vz-tal span')]
            .filter(e => getComputedStyle(e.closest('.vz, .hw-v')).display !== 'none').every(e => getComputedStyle(e).opacity === '1')""")
        assert not p.errs, p.errs
    finally:
        c.close()


def test_without_script_every_new_block_is_there(browser, live):
    c = browser.new_context(viewport={"width": 1440, "height": 900}, java_script_enabled=False)
    c.route("https://fonts.*/**", lambda r: r.abort())
    p = c.new_page()
    try:
        p.goto(live, wait_until="load")
        for sel in (".pro-facts ul", "#hw", ".tl-grid", "#sp", ".why-t", ".why-cta"):
            assert p.locator(sel).is_visible(), sel
        vis = p.evaluate("""() => { const q = s => [...document.querySelectorAll(s)];
            return {steps: q('#hw .hw-s').filter(e => getComputedStyle(e).opacity === '1').length, tiles: q('.tl-grid li').filter(e => getComputedStyle(e).opacity === '1').length,
                    panels: q('#sp [role=tabpanel]').filter(e => e.offsetParent !== null && getComputedStyle(e).visibility === 'visible').length, rows: q('.why-t tbody tr').length, legs: q('#hw .leg').filter(e => getComputedStyle(e).opacity === '1').length}; }""")
        # scripts off: the tabs cannot work, so every sport's panel is shown, one under the other
        assert vis == {"steps": 3, "tiles": 8, "panels": 6, "rows": 8, "legs": 3}, vis
        assert not p.locator("#sp [role=tablist]").is_visible() and p.evaluate("document.documentElement.scrollWidth") <= 1440
    finally:
        c.close()


# ---- the prior page's hero checks, run on the upgraded page too (the hero window is the same script; its page is not) ----
@pytest.mark.parametrize("size", [(1024, 768), (1280, 720), (1440, 900)], ids=lambda s: str(s[0]))      # the window shows from 981 px
def test_hero_window_controls_work_and_no_text_overlaps_on_the_upgraded_page(browser, live, size):
    import tests.test_landing_hero as H
    H.test_hero_controls_work_and_no_text_overlaps(browser, live, size)


def test_a_visitor_click_takes_over_from_the_tour_on_the_upgraded_page(browser, live):
    """The hero's tour starts when 35% of its window is in view. On the upgraded page the window sits under a centred head, so
    in a wide fallback font the first screen can show less than that: the window is scrolled into view first, as a visitor
    would. From there the prior page's rule holds: a real click takes over and Replay starts the tour again."""
    c, p = open_(browser, live, (1440, 900), motion="no-preference")
    try:
        p.evaluate("document.getElementById('hx').scrollIntoView({block: 'center', behavior: 'instant'})")
        p.wait_for_function("document.getElementById('hx').classList.contains('hx-auto')", timeout=15000)
        p.wait_for_timeout(1500)
        p.click("#hx .hx-row[data-id=jbo] .hx-pick")
        p.wait_for_timeout(3000)
        assert p.evaluate("document.querySelector('#hx .hx-row.on').dataset.id") == "jbo"
        assert not p.evaluate("document.getElementById('hx').classList.contains('hx-auto')")
        p.click("#hx .hx-replay"); p.wait_for_timeout(300)
        assert p.evaluate("document.getElementById('hx').classList.contains('hx-auto')")
        # the window lies flat: no tilt that a resting pointer could switch on and off
        assert p.evaluate("getComputedStyle(document.querySelector('#hx .hx-win')).transform") in ("none", "matrix(1, 0, 0, 1, 0, 0)")
        assert not p.errs, p.errs
    finally:
        c.close()


def test_footer_compliance_line_is_untouched_by_the_scenes(browser, live):
    """The footer's compliance line shares a short class name with nothing in the new blocks (a first draft's scene class did)."""
    c, p = open_(browser, live, (1440, 900))
    try:
        f = p.locator("footer .cmp")
        assert f.count() == 1 and "Not affiliated with PrizePicks or Underdog." in f.inner_text() and "1-800-GAMBLER" in f.inner_text()
        st = p.evaluate("(() => { const cs = getComputedStyle(document.querySelector('footer .cmp')); return [cs.display, cs.borderTopWidth, cs.backgroundColor]; })()")
        assert st[0] in ("block", "flex") and st[1] == "0px" and st[2] in ("rgba(0, 0, 0, 0)", "transparent"), st
        assert not p.errs, p.errs
    finally:
        c.close()


# ---- phones at standard zoom, and panes narrower than a phone (owner: "make it look good on mobile too in 100 page zoom") ----
NARROW_JS = """() => { const out = []; const W = innerWidth;
  for (const e of document.querySelectorAll('main *, .nav *, footer *')) {
    const cs = getComputedStyle(e);
    if (cs.display === 'inline' || e.closest('svg') || cs.visibility === 'hidden' || e.classList.contains('sr-only') || e.classList.contains('pk-h') || e.closest('[hidden]')) continue;
    const r = e.getBoundingClientRect(); if (!r.width) continue;
    const txt = [...e.childNodes].filter(n => n.nodeType === 3).map(n => n.textContent.trim()).join(' ').trim(); if (!txt) continue;
    if (e.closest('.acc') || e.closest('#dv3 .dv3-st')) continue;                                  /* the FAQ buttons carry their icon in the same box (the prior page's own) */
    const row = e.closest('.hw, .fx-rail, .review-window');           /* the three sideways rows scroll on purpose */
    if (e.scrollWidth > e.clientWidth + 1) out.push(['cut', String(e.className || e.tagName).slice(0, 16), txt.slice(0, 24), e.scrollWidth, e.clientWidth]);
    else if (!row && (r.right > W + 1 || r.left < -1)) out.push(['off screen', String(e.className || e.tagName).slice(0, 16), txt.slice(0, 24)]);
    else { const f = e.closest('.fx-frame, .hx-win, .hw-s, .tl-grid li, .sp-panel, .pk-c'); if (f && r.right > f.getBoundingClientRect().right + 1) out.push(['outside its card', String(e.className || e.tagName).slice(0, 16), txt.slice(0, 24)]); }
  }
  return out; }"""


@pytest.mark.parametrize("size", [(268, 700), (300, 700), (320, 640), (340, 720), (360, 780), (390, 844), (430, 932)], ids=lambda s: str(s[0]))
def test_narrow_panes_keep_every_name_whole(browser, live, size):
    """At 100% zoom the page is read in boxes from a 430 px phone down to a 268 px pane. At every one of them no text is cut,
    runs off the screen or leaves its card - in the new blocks and in the product demos alike - the nav stays on one line and
    the page never scrolls sideways."""
    c, p = open_(browser, live, size)
    try:
        assert p.evaluate("document.documentElement.scrollWidth") <= size[0]
        bad = p.evaluate(NARROW_JS)
        assert bad == [], bad[:8]
        nav = p.evaluate("""(() => { const q = s => document.querySelector(s).getBoundingClientRect(); const b = q('.nav .brand'), s = q('.nav-cta .tl'), j = q('.nav .btn-nav');
            return [b.height, s.height, b.right <= s.left + 1, s.right <= j.left + 1, j.right <= innerWidth]; })()""")
        assert nav[0] <= 46 and nav[1] <= 46 and nav[2] and nav[3] and nav[4], nav      # brand and Sign in on one line each, nothing touching
        # the three short facts keep a big number; the long one is whole
        facts = p.evaluate("[...document.querySelectorAll('.pro-facts li b')].map(e => [parseFloat(getComputedStyle(e).fontSize), e.scrollWidth <= e.clientWidth + 1])")
        assert all(ok for _f, ok in facts) and facts[0][0] >= 26 and facts[1][0] >= 26, facts
        # nothing a visitor has to read in the scenes is smaller than 9 px
        small = p.evaluate("""[...document.querySelectorAll('.hw-v *, .vz *')].filter(e => e.childNodes.length && [...e.childNodes].some(n => n.nodeType === 3 && n.textContent.trim())
            && getComputedStyle(e.closest('.vz, .hw-v')).display !== 'none' && parseFloat(getComputedStyle(e).fontSize) < 9).map(e => [e.textContent.trim().slice(0, 20), getComputedStyle(e).fontSize])""")
        assert small == [], small[:5]
        # and in a much wider fallback face the page still does not scroll sideways (CI run 46694269617: the footer's brand line,
        # kept on one line by a rule meant for the nav's, was 23 px too wide at 268 px on Linux)
        p.add_style_tag(content="*{font-family:monospace!important}")
        p.wait_for_timeout(300)
        wide = p.evaluate("""(() => { const W = innerWidth; return [document.documentElement.scrollWidth, [...document.querySelectorAll('body *')].filter(e => { const r = e.getBoundingClientRect();
            if (!r.width || r.right <= W + 1) return false; let a = e.parentElement; while (a && a !== document.body) { if (/(auto|scroll|hidden|clip)/.test(getComputedStyle(a).overflowX)) return false; a = a.parentElement; } return true; })
            .map(e => [e.tagName, String(e.className).slice(0, 20), e.textContent.trim().slice(0, 24)]).slice(0, 4)]; })()""")
        assert wide[0] <= size[0], wide
        assert not p.errs, p.errs
    finally:
        c.close()


def test_swipe_row_dots_follow_the_card_in_view(browser, live):
    c, p = open_(browser, live, (390, 844))
    try:
        dots = p.locator(".hw-dots i")
        assert dots.count() == 3 and p.locator(".hw-dots").is_visible() and p.locator(".hw-dots").get_attribute("aria-hidden") == "true"
        assert p.evaluate("[...document.querySelectorAll('.hw-dots i')].map(e => e.classList.contains('on'))") == [True, False, False]
        p.locator("#hw").evaluate("h => h.scrollTo({left: h.scrollWidth, behavior: 'instant'})")
        p.wait_for_function("document.querySelectorAll('.hw-dots i')[2].classList.contains('on')", timeout=4000)
        assert p.evaluate("[...document.querySelectorAll('.hw-dots i')].filter(e => e.classList.contains('on')).length") == 1
        assert not p.errs, p.errs
    finally:
        c.close()
    c, p = open_(browser, live, (1440, 900))
    try:
        assert not p.locator(".hw-dots").is_visible()                       # side by side on wide screens: no dots
    finally:
        c.close()


# ---- the three-device hero (owner, on the phone preview: "make it a Phone, table and laptop view like this but better") ----
# The three pictures are real member screens: the CS2 board at 1120 px and at 390 px and one player card at 820 px, saved
# read-only (GET only, the test identity) on 2026-12-01 at 17:12 UTC with the board sorted by start time, so every row shown
# is from matches that started at 18:00 UTC that day (BAKS vs Spectre Esports; the card is Norwi's). Removed from the
# pictures before saving, nothing added: the stake labels and the Record tab (the owner's landing rules), the two view-only
# app chips, the long edge note, the phone's column legend; and from the laptop picture (round 7) the nine empty "Books"
# labels and the second game's row-less header, so that picture ends on the last row of the first game (1500 x 1590). Its
# app bar is as captured, EV / Arbitrage / Sportsbooks tabs included (owner, 2026-12-01: "No keep those tabs in there":
# the product's own menu is not edited out of a real screen). Pixels are invisible to
# every text check here, so each file is pinned: a branch that swaps one checks the new picture by eye for the landing's
# banned words and for games that have not started yet, measures the pan again (the pan test below), then updates its hash.
CHECKED_PRO_PICTURES = {"web/landing/pro-laptop.webp": "4f756bc786d71854", "web/landing/pro-tablet.webp": "a508b55a757a8364",
                        "web/landing/pro-phone.webp": "e3d3c99095094472"}


@pytest.mark.parametrize("rel", list(CHECKED_PRO_PICTURES))
def test_device_hero_pictures_are_the_checked_ones(rel):
    assert hashlib.sha256((ROOT / rel).read_bytes()).hexdigest()[:16] == CHECKED_PRO_PICTURES[rel], rel
    assert (ROOT / rel).stat().st_size < 160_000                           # three pictures, about 270 KB together, phones and tablets only


def test_device_hero_markup_and_serving(page):
    import server
    s = render(page)
    blk = s[s.index('<div class="dv3" id="dv3"'):s.index('<p class="dv3-cap">')]
    assert re.findall(r'<img[^>]*src="([^"]+)"', blk) == ["/landing/pro-laptop.webp", "/landing/pro-tablet.webp", "/landing/pro-phone.webp"]
    assert blk.count('loading="lazy"') == 3 and blk.count('decoding="async"') == 3 and blk.count(" alt=\"") == 3
    assert '<p class="dv3-cap"><span>Real member screens, saved Dec 1, 2026.</span> <span>Not current picks.</span></p>' in s
    assert 'width="1500" height="1590"' in blk                           # the laptop frame is reserved at the checked picture's shape
    assert "each line with its projection, side, model estimate and letter grade or Lean." in blk      # most rows shown are Leans: no letter
    assert all("/" + rel[4:] in server.LANDING_IMAGES for rel in CHECKED_PRO_PICTURES)     # served as public, cacheable landing images
    monkey_off = dict(SCOUT_LANDING_PRO="0")
    import os
    old = os.environ.get("SCOUT_LANDING_PRO")
    os.environ.update(monkey_off)
    try:
        landing_v3.reset()
        assert "pro-laptop.webp" not in render(page) and "<img" not in render(page)          # the prior page has no picture at all
    finally:
        if old is None:
            os.environ.pop("SCOUT_LANDING_PRO", None)
        else:
            os.environ["SCOUT_LANDING_PRO"] = old
        landing_v3.reset()


def test_device_hero_pictures_are_served(page):
    import threading
    from http.server import ThreadingHTTPServer

    import server
    from tests.test_landing_v3 import get
    httpd = ThreadingHTTPServer(("127.0.0.1", 0), server.Handler)
    httpd.daemon_threads = True
    threading.Thread(target=httpd.serve_forever, daemon=True).start()
    try:
        for rel in CHECKED_PRO_PICTURES:
            st, h, body = get(httpd.server_address[1], "/" + rel[4:])
            assert st == 200 and h["content-type"] == "image/webp" and "max-age=86400" in h["cache-control"] and body[:4] == b"RIFF", rel
            assert hashlib.sha256(body).hexdigest()[:16] == CHECKED_PRO_PICTURES[rel]
    finally:
        httpd.shutdown(); httpd.server_close()


@pytest.mark.parametrize("size", [(268, 700), (320, 640), (390, 844), (768, 1024), (980, 900)], ids=lambda s: str(s[0]))
def test_three_device_hero_on_phones_and_tablets(browser, live, size):
    c, p = open_(browser, live, size)
    try:
        assert p.locator("#dv3").is_visible() and not p.locator("#hx").is_visible()
        assert p.evaluate("document.documentElement.scrollWidth") <= size[0]
        boxes = p.evaluate("[...document.querySelectorAll('#dv3 .dv3-scr')].map(e => { const r = e.getBoundingClientRect(); return [r.left, r.top, r.right, r.bottom]; })")
        st = p.evaluate("(() => { const r = document.querySelector('#dv3 .dv3-st').getBoundingClientRect(); return [r.left, r.top, r.right, r.bottom]; })()")
        assert len(boxes) == 3
        for b in boxes:                                                    # every screen whole: on the page and inside the stage
            assert b[0] >= 0 and b[2] <= size[0] and b[1] >= st[1] - 2 and b[3] <= st[3] + 2, (b, st)
        lap, tab, ph = boxes
        assert lap[2] - lap[0] > tab[2] - tab[0] > ph[2] - ph[0]           # a laptop, a tablet, a phone
        assert ph[0] < lap[0] and tab[2] > lap[2] - 4 and tab[1] > lap[1] and ph[1] > lap[1]
        # the caption sits clear under the group; the stage does not run into the next section
        cap = p.locator(".dv3-cap").bounding_box(); facts = p.locator(".pro-facts").bounding_box()
        assert cap["y"] >= st[3] - 1 and cap["y"] + cap["height"] <= facts["y"] + 1
        # reduced motion: a still picture, complete
        assert p.evaluate("document.getElementById('dv3').getAnimations({subtree: true}).length") == 0
        # the real screens have loaded and fill their frames
        p.wait_for_function("[...document.querySelectorAll('#dv3 img')].every(i => i.complete && i.naturalWidth > 0)", timeout=10000)
        assert p.evaluate("[...document.querySelectorAll('#dv3 img')].every(i => Math.abs(i.offsetWidth - i.parentElement.clientWidth) < 2 && i.offsetHeight >= i.parentElement.clientHeight - 1)")
        assert not p.errs, p.errs
    finally:
        c.close()


def test_three_device_hero_plays_only_while_on_screen(browser, live):
    c, p = open_390 = open_(browser, live, (390, 844), motion="no-preference")
    try:
        p.evaluate("document.getElementById('dv3').scrollIntoView({block: 'center', behavior: 'instant'})")
        p.wait_for_function("document.getElementById('dv3').classList.contains('run')", timeout=8000)
        assert p.evaluate("document.getElementById('dv3').getAnimations({subtree: true}).filter(a => a.playState === 'running').length") >= 5    # three drifts, two slow scrolls
        # nothing in the loop animates a layout property, and the group does not move the page
        assert p.evaluate("document.documentElement.scrollWidth") <= 390
        p.evaluate("window.scrollTo(0, document.documentElement.scrollHeight)")
        p.wait_for_function("!document.getElementById('dv3').classList.contains('run')", timeout=8000)
        assert p.evaluate("document.getElementById('dv3').getAnimations({subtree: true}).filter(a => a.playState === 'running').length") == 0
        assert not p.errs, p.errs
    finally:
        c.close()


@pytest.mark.parametrize("size", [(1024, 768), (1440, 900)], ids=lambda s: str(s[0]))
def test_wide_screens_keep_the_interactive_window(browser, live, size):
    c, p = open_(browser, live, size)
    try:
        assert p.locator("#hx").is_visible() and not p.locator("#dv3").is_visible()
        assert not p.errs, p.errs
    finally:
        c.close()


@pytest.mark.parametrize("size", [(390, 844), (1440, 900)], ids=lambda s: str(s[0]))
def test_nothing_shows_around_the_floating_nav(browser, live, size):
    """The nav bar floats; behind it a solid-to-clear backdrop spans the full width, so page content scrolled under it never
    shows above or beside the bar (the owner's phone screenshot showed rows of the board around it)."""
    c, p = open_(browser, live, size)
    try:
        p.evaluate("window.scrollTo(0, 900)"); p.wait_for_timeout(200)
        info = p.evaluate("""(() => { const n = document.querySelector('.nav'), b = getComputedStyle(n, '::before'), r = n.getBoundingClientRect(), i = document.querySelector('.nav-in').getBoundingClientRect();
            return {pos: getComputedStyle(n).position, top: r.top, left: r.left, right: r.right, bg: b.backgroundImage, bInset: [b.left, b.right, b.top], inTop: i.top, inBg: getComputedStyle(document.querySelector('.nav-in')).backgroundColor}; })()""")
        assert info["pos"] == "sticky" and info["top"] == 0 and info["left"] == 0 and info["right"] >= size[0] - 1
        assert "linear-gradient" in info["bg"] and "rgb(8, 11, 19)" in info["bg"] and info["bInset"] == ["0px", "0px", "0px"]
        assert info["inBg"] == "rgb(11, 16, 28)"                           # the bar itself is opaque
        assert not p.errs, p.errs
    finally:
        c.close()


# ---- round 7 (third review): checks that fail when the motion they name is broken ----
# What a keyframe may animate besides transform and opacity. Paint only, except two 12 px dots that are absolutely placed and
# slide along their own track (nothing else moves with them). A new keyframe that animates anything else must be added here
# on purpose.
KEYFRAME_EXTRAS = {
    "hw-pick": {"background", "box-shadow"}, "hw-arc": {"stroke-dashoffset"}, "vz-ring-a": {"border-color", "box-shadow"},
    "vz-ring-b": {"border-color", "box-shadow"}, "vz-wipe": {"clip-path"}, "vz-chip": {"border-color", "background", "color"},
    "vz-bm": {"fill"}, "hw-dot": {"left"}, "vz-dot": {"left", "top"},
}


def test_every_animation_rule_is_gated_and_keyframes_animate_only_what_is_listed():
    css = re.sub(r"(?s)/\*.*?\*/", "", (ROOT / "web/v3/landing-pro.css").read_text(encoding="utf-8"))
    block = r"@keyframes\s+([\w-]+)\s*\{((?:[^{}]*\{[^{}]*\})*)\s*\}"
    frames = {}
    for name, body in re.findall(block, css):
        while re.search(r"\([^()]*\)", body):                                # drop values in brackets: calc(), inset(), rgba()
            body = re.sub(r"\([^()]*\)", "", body)
        frames[name] = set(re.findall(r"([a-z-]+)\s*:", body))
    assert len(frames) >= 20 and {"pro-in", "hw-leg", "vz-up", "dv3-float"} <= set(frames), sorted(frames)
    for name, props in frames.items():
        extra = props - {"transform", "opacity"} - KEYFRAME_EXTRAS.get(name, set())
        assert not extra, (name, sorted(extra))                              # no width / height / margin / inset / left / top ...
    assert all(k in frames for k in KEYFRAME_EXTRAS), sorted(set(KEYFRAME_EXTRAS) - set(frames))
    # every rule that starts an animation is under .motion: each rule on its own, wherever it sits on a line or in a media block
    rules = re.findall(r"([^{}]+)\{([^{}]*)\}", re.sub(block, "", css))
    anim = [sel.strip() for sel, decl in rules if re.search(r"(?:^|;)\s*animation(?:-name)?\s*:\s*(?!none\b)", decl)]
    assert len(anim) >= 30, len(anim)
    loose = [part.strip() for sel in anim for part in sel.split(",") if not part.strip().startswith(".motion ")]
    assert not loose, loose[:5]
    # a scene is hidden only under .motion and only once the script has armed its block (.arm): never without script
    hide = [sel.strip() for sel, decl in rules if re.search(r"visibility\s*:\s*hidden|opacity\s*:\s*0(?![.\d])", decl) and (".vz>" in sel or ".hw-v>" in sel)]
    assert len(hide) == 1 and ".vz>*" in hide[0] and ".hw-v>*" in hide[0], hide
    assert all(part.strip().startswith(".motion ") and ".arm " in part for part in hide[0].split(",")), hide


def point(p, sel):
    """Move the mouse onto an element the way a visitor does: there, and then a little further. A step is held (and a tile
    replayed) only by a mouse that itself moved; a card that scrolls under a resting pointer gets pointer events too."""
    p.locator(sel).hover()
    b = p.locator(sel).bounding_box()
    p.mouse.move(b["x"] + b["width"] / 2 + 4, b["y"] + b["height"] / 2 + 3)
    p.mouse.move(b["x"] + b["width"] / 2 + 6, b["y"] + b["height"] / 2 + 5)


def test_the_scene_that_is_playing_ends_on_its_finished_frame(browser, live):
    """The turn-taking test reads only the steps that are NOT on, and those carry no animation. This one holds each step on
    with the pointer, waits for its own animations to end and reads the scene that just played."""
    c, p = open_(browser, live, (1440, 900), motion="no-preference")
    try:
        p.locator("#how").scroll_into_view_if_needed()
        p.wait_for_selector("#hw.live .hw-s.on")
        for step in ("1", "2", "3"):
            point(p, f'#hw .hw-s[data-step="{step}"] .hw-c')                    # a pointer holds the step: it stays on
            p.wait_for_function("s => { const on = document.querySelector('#hw.held .hw-s.on'); return on && on.dataset.step === s; }", arg=step, timeout=4000)
            p.wait_for_function("""s => { const a = document.querySelector('#hw .hw-s[data-step="' + s + '"] .hw-v').getAnimations({subtree: true}).filter(x => x.animationName);
                return a.length > 0 && a.every(x => x.playState === 'finished'); }""", arg=step, timeout=9000)
            got = p.evaluate("""() => { const on = document.querySelector('#hw .hw-s.on'), sc = on.querySelector('.hw-v');
                const all = [...sc.querySelectorAll('*')].filter(e => !e.closest('svg') && !e.matches('.hw-cur, .x2, .n2'));   // these three end hidden by design
                const bad = all.filter(e => { let o = 1; for (let n = e; n !== sc.parentElement; n = n.parentElement) { const cs = getComputedStyle(n); o *= cs.visibility === 'visible' ? +cs.opacity : 0; }
                    const r = e.getBoundingClientRect(); return o < 0.99 || r.width < 1 || r.height < 1; });
                return {step: on.dataset.step, n: all.length, bad: bad.map(e => (e.className.toString() || e.tagName) + ':' + e.textContent.trim().slice(0, 14)),
                        arc: getComputedStyle(sc.querySelector('.arc') || sc).strokeDashoffset}; }""")
            assert got["step"] == step and got["n"] >= 8 and got["bad"] == [], got
            if step == "2":
                assert got["arc"] in ("36.9", "36.9px"), got                    # the ring ends at the model estimate, 63.1%
        # step 1: the cursor taps the row it picks (it sits inside that row), and the row lights only after the press
        cur = p.evaluate("""() => { const c = document.querySelector('#hw .hw-cur'), r = c.parentElement.getBoundingClientRect(), b = c.getBoundingClientRect();
            return [c.parentElement.className, b.left + b.width / 2 - r.left, r.right - (b.left + b.width / 2), b.top + b.height / 2 - r.top, r.bottom - (b.top + b.height / 2)]; }""")
        assert cur[0] == "hw-row pick" and min(cur[1:]) > 8, cur
        assert not p.errs, p.errs
    finally:
        c.close()


def scene_hidden(p, sel):
    return p.evaluate("s => [...document.querySelectorAll(s)].map(e => getComputedStyle(e).visibility === 'hidden')", sel)


def test_a_scene_waits_empty_until_it_plays(browser, live):
    """No finished frame first, then a blank, then the replay: once the script has armed a block, a scene that has not played
    yet shows nothing, and a scene that plays ends complete (the test above and the tile test check the ends)."""
    c, p = open_(browser, live, (1440, 900), motion="no-preference")
    try:
        p.wait_for_selector(".tl-grid.arm", state="attached", timeout=4000)
        p.wait_for_selector("#hw.arm", state="attached", timeout=4000)
        assert p.locator(".tl-grid li.play").count() == 0 and p.locator("#hw .hw-s.on").count() == 0
        assert all(scene_hidden(p, ".tl-grid li .vz > *"))
        # side by side step 1 plays first, so it waits empty; steps 2 and 3 keep their finished frame until their turn
        assert scene_hidden(p, "#hw .hw-s .hw-v > :first-child") == [True, False, False]
        p.evaluate("document.querySelector('.tl-grid li').scrollIntoView({block: 'center', behavior: 'instant'})")
        p.wait_for_selector(".tl-grid li.t-hist.play")
        assert not any(scene_hidden(p, ".tl-grid li.play .vz > *"))
        p.locator("#how").scroll_into_view_if_needed()
        p.wait_for_selector('#hw.live .hw-s[data-step="1"].on')
        assert not any(scene_hidden(p, "#hw .hw-s .hw-v > :first-child"))
        assert not p.errs, p.errs
    finally:
        c.close()
    c, p = open_(browser, live, (390, 844), motion="no-preference")                # the swipe row: every card waits for its own turn
    try:
        p.wait_for_selector("#hw.arm", state="attached", timeout=4000)
        assert scene_hidden(p, "#hw .hw-s .hw-v > :first-child") == [True, True, True]
        p.locator("#how").scroll_into_view_if_needed()
        p.wait_for_selector('#hw .hw-s[data-step="1"].on')
        assert scene_hidden(p, "#hw .hw-s .hw-v > :first-child") == [False, True, True]
        p.locator("#hw").evaluate("h => h.scrollTo({left: h.querySelectorAll('.hw-s')[1].offsetLeft - 20, behavior: 'instant'})")
        p.wait_for_selector('#hw .hw-s[data-step="2"].on')
        assert scene_hidden(p, "#hw .hw-s .hw-v > :first-child") == [False, False, True]      # a card that has played rests finished
        assert p.locator("#hw .hw-s.on").count() == 1 and not p.errs, p.errs
    finally:
        c.close()


# what a visitor would see wrong while scrolling at reading speed, sampled every frame: a scene drawn in its finished frame
# before it has played (the frame that would then go blank and replay). Steps that rest finished on purpose (.was) aside.
FLASH_JS = """() => { window.__flash = {}; const tiles = [...document.querySelectorAll('.tl-grid li')], steps = [...document.querySelectorAll('#hw .hw-s')], hw = document.getElementById('hw');
  const drawn = (el, stop) => { let o = 1; for (let e = el; e && e !== stop.parentElement; e = e.parentElement) { const cs = getComputedStyle(e); if (cs.visibility !== 'visible') return 0; o *= +cs.opacity; } return o; };
  const share = r => r.height ? Math.max(0, Math.min(r.bottom, innerHeight) - Math.max(r.top, 0)) / r.height * Math.max(0, Math.min(r.right, innerWidth) - Math.max(r.left, 0)) / r.width : 0;
  const hit = k => { window.__flash[k] = (window.__flash[k] || 0) + 1; };
  (function f() {
    tiles.forEach((t, i) => { const vz = t.querySelector('.vz'); if (!vz || getComputedStyle(vz).display === 'none' || t.classList.contains('play')) return;
      if (share(vz.getBoundingClientRect()) >= 0.1 && +getComputedStyle(t).opacity >= 0.5 && drawn(vz.firstElementChild, vz) >= 0.9) hit('tile ' + (i + 1)); });
    steps.forEach((s, i) => { if (s.classList.contains('on') || s.classList.contains('was')) return; const v = s.querySelector('.hw-v');
      if (share(v.getBoundingClientRect()) >= 0.1 && +getComputedStyle(hw).opacity >= 0.5 && drawn(v.firstElementChild, v) >= 0.9) hit('step ' + (i + 1)); });
    requestAnimationFrame(f); })(); }"""
GLIDE_JS = """([to, ms]) => new Promise(res => { const from = scrollY, t0 = performance.now(); document.documentElement.style.scrollBehavior = 'auto';
  (function step(t) { const k = Math.min(1, (t - t0) / ms); scrollTo(0, from + (to - from) * k); k < 1 ? requestAnimationFrame(step) : res(); })(t0); })"""


@pytest.mark.parametrize("size", [(390, 844), (820, 1180), (1440, 900)], ids=lambda s: str(s[0]))
def test_no_scene_is_seen_finished_before_it_plays(browser, live, size):
    """Tool tiles and steps, phone swipe row, tablet column and desktop: scrolled through at reading speed, no scene is on
    screen in its finished frame before its own play starts, every tile plays, and nothing is left hidden afterwards."""
    c, p = open_(browser, live, size, motion="no-preference")
    try:
        span = """s => { const r = document.getElementById(s).getBoundingClientRect(); return [r.top + scrollY - innerHeight - 40, r.bottom + scrollY - innerHeight + 40]; }"""
        for sec in ("how", "tools"):
            p.evaluate("y => { document.documentElement.style.scrollBehavior = 'auto'; scrollTo(0, y); }", p.evaluate(span, sec)[0])
            p.wait_for_timeout(500)                                          # the demo above draws when it is reached and moves what follows
            if sec == "how":
                p.evaluate(FLASH_JS)
            top, end = p.evaluate("scrollY"), p.evaluate(span, sec)[1]
            p.evaluate(GLIDE_JS, [end, (end - top) / 0.3])                   # 300 px a second
        p.evaluate("document.querySelector('.tl-grid li:last-child').scrollIntoView({block: 'end', behavior: 'instant'})")
        p.wait_for_function("document.querySelectorAll('.tl-grid li.play').length === 8", timeout=12000)
        assert p.evaluate("window.__flash") == {}
        p.wait_for_timeout(4200)
        left = p.evaluate("""[...document.querySelectorAll('.tl-grid li .vz > *')].filter(e => getComputedStyle(e.parentElement).display !== 'none')
            .filter(e => getComputedStyle(e).visibility !== 'visible' || getComputedStyle(e).opacity !== '1').map(e => String(e.className.baseVal != null ? 'svg' : e.className))""")
        assert left == [], left
        # the steps a visitor has reached have played: side by side and in the column all three, in the swipe row the first
        p.locator("#hw").scroll_into_view_if_needed()
        if size[0] > 760:
            p.wait_for_function("[...document.querySelectorAll('#hw .hw-s')].every(s => s.classList.contains('was'))", timeout=12000)
            assert not any(scene_hidden(p, "#hw .hw-s .hw-v > :first-child"))
        else:
            assert scene_hidden(p, "#hw .hw-s .hw-v > :first-child")[0] is False
        assert p.evaluate("document.documentElement.scrollWidth") <= size[0] and not p.errs, p.errs
    finally:
        c.close()


def test_steps_keep_taking_turns_under_a_resting_pointer(browser, live):
    """A card that scrolls under a mouse that is not moving is not a visitor pointing at it: the three steps still take
    turns (the first build froze on step 2 here). A mouse that then moves onto a step holds it, as before."""
    c, p = open_(browser, live, (1440, 900), motion="no-preference")
    try:
        p.mouse.move(720, 500)                                                  # parked before anything is scrolled
        p.wait_for_timeout(600)
        for _ in range(60):
            top = p.evaluate("document.getElementById('hw').getBoundingClientRect().top")
            if top <= 270:
                break
            p.mouse.wheel(0, min(100, top - 265)); p.wait_for_timeout(60)
        p.wait_for_selector("#hw.live .hw-s.on", timeout=6000)
        assert p.evaluate("(() => { const e = document.elementFromPoint(720, 500); return !!(e && e.closest('.hw-s')); })()")     # the pointer does rest on a card
        seen, order = set(), []
        for _ in range(90):                                                     # up to 13.5 s: three turns are 11.4 s
            p.wait_for_timeout(150)
            on = p.evaluate("[...document.querySelectorAll('#hw .hw-s.on')].map(s => s.dataset.step)")
            assert len(on) == 1, on
            if not order or order[-1] != on[0]:
                order.append(on[0])
            seen.add(on[0])
            if seen == {"1", "2", "3"} and len(order) >= 4:
                break
        assert seen == {"1", "2", "3"} and len(order) >= 4, order
        assert all(int(b) == int(a) % 3 + 1 for a, b in zip(order, order[1:])), order      # 1, 2, 3, 1: each in its turn
        assert not p.evaluate("document.getElementById('hw').classList.contains('held')")
        p.mouse.move(724, 504); p.mouse.move(728, 508)                         # the mouse itself moves: that step is held
        held = p.evaluate("document.elementFromPoint(728, 508).closest('.hw-s').dataset.step")
        p.wait_for_function("s => { const on = document.querySelector('#hw.held .hw-s.on'); return on && on.dataset.step === s; }", arg=held, timeout=3000)
        p.wait_for_timeout(4600)
        assert p.evaluate("document.querySelector('#hw .hw-s.on').dataset.step") == held
        assert not p.errs, p.errs
    finally:
        c.close()


def test_keyboard_focus_keeps_a_step_when_the_mouse_leaves(browser, live):
    c, p = open_(browser, live, (1440, 900), motion="no-preference")
    try:
        p.locator("#how").scroll_into_view_if_needed()
        p.wait_for_selector("#hw.live .hw-s.on")
        p.evaluate("document.querySelector('#hw .hw-s[data-step=\"1\"]').focus()")
        p.keyboard.press("Tab")                                                 # a real key press: the focus moves on to step 2
        p.wait_for_function("document.activeElement.dataset.step === '2' && document.querySelector('#hw .hw-s.on').dataset.step === '2'", timeout=3000)
        point(p, '#hw .hw-s[data-step="2"] .hw-c')
        p.mouse.move(5, 5)
        p.wait_for_timeout(4600)                                                # longer than one turn (3.8 s)
        assert p.evaluate("document.querySelector('#hw .hw-s.on').dataset.step + document.activeElement.dataset.step") == "22"
        point(p, '#hw .hw-s[data-step="1"] .hw-c')                              # the mouse on another step shows that one ...
        p.wait_for_function("document.querySelector('#hw .hw-s.on').dataset.step === '1'", timeout=3000)
        p.mouse.move(5, 5)                                                      # ... and gives the step back to the keyboard
        p.wait_for_function("document.querySelector('#hw .hw-s.on').dataset.step === '2'", timeout=3000)
        p.evaluate("document.activeElement.blur()")                             # the focus leaves the block: the turns go on
        p.wait_for_function("document.querySelector('#hw .hw-s.on').dataset.step !== '2'", timeout=6000)
        # a mouse click focuses a step as well, but must not keep it once the mouse has left
        p.locator('#hw .hw-s[data-step="1"] .hw-c').click()
        p.mouse.move(5, 5)
        p.wait_for_function("document.querySelector('#hw .hw-s.on').dataset.step !== '1'", timeout=6000)
        assert not p.errs, p.errs
    finally:
        c.close()


def test_steps_follow_the_layout_when_the_window_crosses_1100_and_760(browser, live):
    lit = "[...document.querySelectorAll('#hw .hw-s.on')].map(s => s.dataset.step).join('')"
    c, p = open_(browser, live, (1180, 820), motion="no-preference")           # a tablet on its side: steps side by side, taking turns
    try:
        p.locator("#hw").scroll_into_view_if_needed()
        p.wait_for_selector("#hw.live .hw-s.on")
        p.set_viewport_size({"width": 820, "height": 1180})                     # turned upright: a column, nothing dimmed, no timer, no bar
        p.wait_for_function("!document.getElementById('hw').classList.contains('live')", timeout=3000)
        p.locator("#hw").scroll_into_view_if_needed()
        p.wait_for_function(lit + ".length >= 2", timeout=6000)                 # the cards on screen light up and stay lit
        p.wait_for_timeout(800)
        assert p.evaluate("[...document.querySelectorAll('#hw .hw-v')].every(v => getComputedStyle(v).opacity === '1')")
        assert p.evaluate("[...document.querySelectorAll('#hw .hw-prog')].every(b => b.getAnimations().length === 0)")
        p.set_viewport_size({"width": 700, "height": 1000})                     # narrower still: the swipe row, one card on
        p.locator("#hw").scroll_into_view_if_needed()
        p.wait_for_function(lit + ".length === 1", timeout=4000)
        p.locator("#hw").evaluate("h => h.scrollTo({left: h.scrollWidth, behavior: 'instant'})")
        p.wait_for_function(lit + " === '3'", timeout=5000)
        p.set_viewport_size({"width": 820, "height": 1180})                     # back to the column: cards light as they are reached, again
        p.locator("#hw").scroll_into_view_if_needed()
        p.wait_for_function(lit + ".length >= 2", timeout=6000)
        assert not p.evaluate("document.getElementById('hw').classList.contains('live')")
        p.set_viewport_size({"width": 1180, "height": 820})                     # and wide again: one step on, the turns start again
        p.locator("#hw").scroll_into_view_if_needed()
        p.wait_for_selector("#hw.live .hw-s.on", timeout=4000)
        p.wait_for_function(lit + ".length === 1", timeout=3000)
        first = p.evaluate(lit)
        p.wait_for_function("s => { const on = document.querySelectorAll('#hw .hw-s.on'); return on.length === 1 && on[0].dataset.step !== s; }", arg=first, timeout=6000)
        assert not any(scene_hidden(p, "#hw .hw-s .hw-v > :first-child")) and not p.errs, p.errs
    finally:
        c.close()


PAN_JS = """() => { const out = {}; for (const [k, sel] of [['laptop', '.dv3-lap'], ['phone', '.dv3-ph']]) {
  const scr = document.querySelector('#dv3 ' + sel + ' .dv3-scr'), img = scr.querySelector('img'), cs = getComputedStyle(scr);
  const inner = parseFloat(cs.height) - parseFloat(cs.borderTopWidth) - parseFloat(cs.borderBottomWidth), ih = parseFloat(getComputedStyle(img).height);
  const a = img.getAnimations().find(x => /^dv3-pan/.test(x.animationName)); if (!a) { out[k] = null; continue; }
  a.pause(); a.currentTime = a.effect.getComputedTiming().duration - 1;            // the end of the pan (it holds there, then turns back)
  out[k] = ih + new DOMMatrix(getComputedStyle(img).transform).m42 - inner; a.currentTime = 0; }
  return out; }"""


def test_device_pictures_pan_to_their_end_without_a_blank_strip(browser, live):
    """The laptop and the phone picture scroll inside their frames. At the end of the pan the picture's bottom edge sits 1 to
    4 px below the screen's inner edge at every width the hero is checked at: never a blank strip under the picture (the phone
    showed 4 to 14 px of one), never more of the picture cut than that. Measured in the frame's own layout numbers, since the
    group is rotated. The percentages in dv3-pan-l / dv3-pan-p belong to these pictures: a new picture needs them measured again."""
    c, p = open_(browser, live, (390, 844), motion="no-preference")
    try:
        p.wait_for_function("[...document.querySelectorAll('#dv3 img')].every(i => i.complete && i.naturalWidth > 0)", timeout=10000)
        # each frame is reserved at its picture's own shape (width / height attributes): the pan's share depends on it
        assert p.evaluate("[...document.querySelectorAll('#dv3 img')].every(i => Math.abs(i.naturalHeight / i.naturalWidth - i.getAttribute('height') / i.getAttribute('width')) < 0.002)")
        for w in (268, 320, 360, 390, 430, 600, 768, 980):
            p.set_viewport_size({"width": w, "height": 900})
            p.wait_for_timeout(150)
            gap = p.evaluate(PAN_JS)
            assert gap["laptop"] is not None and gap["phone"] is not None, (w, gap)
            assert 1 <= gap["laptop"] <= 4 and 1 <= gap["phone"] <= 4, (w, gap)
        assert not p.errs, p.errs
    finally:
        c.close()


def test_hero_tour_plays_again_once_its_window_is_whole(browser, live):
    """Under the centred head the hero window starts low: its tour (which starts at 35% in view) builds the slip below the
    first screen. When the visitor scrolls and nearly the whole window is on screen, the tour starts again from its first
    tap, once, and every tap of that run is on screen. A visitor who has touched the demo is left alone (test_a_visitor_who_touched_the_demo_gets_no_second_tour)."""
    c, p = open_(browser, live, (1440, 900), motion="no-preference")
    try:
        p.evaluate("""() => { window.__acts = []; const hx = document.getElementById('hx');
            hx.addEventListener('hx-act', e => { const t = e.target, r = t.getBoundingClientRect(), row = t.closest('.hx-row');
                window.__acts.push([(t.dataset.app || t.dataset.act || '') + (row ? ':' + row.dataset.id : ''), r.top >= 0 && r.bottom <= innerHeight]); }, true); }""")
        # part of the window on screen (more than the 35% that starts the tour, its lower part and the slip tray still below the fold)
        p.evaluate("(() => { const r = document.getElementById('hx').getBoundingClientRect(); document.documentElement.style.scrollBehavior = 'auto'; scrollTo(0, Math.max(12, r.top + scrollY - 500)); })()")
        p.wait_for_function("document.getElementById('hx').classList.contains('hx-auto')", timeout=15000)
        p.wait_for_function("window.__acts.length >= 2", timeout=15000)
        assert p.evaluate("document.getElementById('hx').getBoundingClientRect().bottom > innerHeight + 100")
        n = p.evaluate("window.__acts.length")
        assert p.evaluate("window.__acts.filter(a => a[0] === 'pick:twi').length") == 1
        p.evaluate("document.getElementById('hx').scrollIntoView({block: 'center', behavior: 'instant'})")          # the whole window on screen
        p.wait_for_function("window.__acts.filter(a => a[0] === 'pick:twi').length === 2", timeout=8000)               # from the first tap again
        p.wait_for_function("!document.getElementById('hx').classList.contains('hx-auto')", timeout=30000)             # ... to the end
        acts = p.evaluate("window.__acts")
        again = acts[[i for i, a in enumerate(acts) if a[0] == "pick:twi"][1]:]
        assert len(again) == 7 and all(seen for _what, seen in again), again                                            # every tap of the second run on screen
        assert [a[0] for a in acts].count("pick:twi") == 2 and len(acts) >= n + 7
        assert p.locator("#hx .hx-tray .hx-leg").count() == 3 and "6×" in p.inner_text("#hx .hx-tray")                 # the slip it built, on screen
        tray = p.evaluate("(() => { const r = document.querySelector('#hx .hx-tray').getBoundingClientRect(); return r.top >= 0 && r.bottom <= innerHeight; })()")
        assert tray and not p.errs, p.errs
    finally:
        c.close()


def test_round7_layout_fixes(browser, live):
    """Small fixes of the third review, each measured where it was broken."""
    c, p = open_(browser, live, (640, 900))                                 # 601-760: the section chips start inside the page and scroll from their start
    try:
        rail = p.evaluate("(() => { const r = document.querySelector('.fx-rail'), a = r.querySelector('a').getBoundingClientRect(); r.scrollLeft = 0; return [a.left, r.scrollLeft, r.scrollWidth > r.clientWidth]; })()")
        assert rail[0] >= 0 and rail[1] == 0, rail
        p.set_viewport_size({"width": 768, "height": 1024})                 # narrow three-column plan cards: the plan's name alone, no arrow running into it
        assert p.evaluate("[...document.querySelectorAll('#plans a.pk-c')].map(e => getComputedStyle(e, '::after').backgroundImage)") == ["none"] * 3
        p.set_viewport_size({"width": 1200, "height": 800})                 # the floating nav is centred at every width (it sat 16 px left at 1200)
        gaps = p.evaluate("(() => { const r = document.querySelector('.nav-in').getBoundingClientRect(); return [r.left, document.documentElement.clientWidth - r.right]; })()")
        assert abs(gaps[0] - gaps[1]) < 1 and gaps[0] >= 16, gaps
        p.set_viewport_size({"width": 1440, "height": 900})                 # the hero's held height is released once the page script has run
        assert p.evaluate("document.getElementById('hx').classList.contains('hx-ready')")
        tops = p.evaluate("[...document.querySelectorAll('.tl-grid .t-h2h h3, .tl-grid .t-filt h3, .tl-grid .t-auto h3')].map(e => Math.round(e.getBoundingClientRect().top))")
        assert len(tops) == 3 and max(tops) - min(tops) <= 1, tops           # the second row of tool tiles: three titles on one line
        assert not p.errs, p.errs
    finally:
        c.close()
    c = browser.new_context(viewport={"width": 390, "height": 844}, reduced_motion="reduce", color_scheme="dark", has_touch=True, is_mobile=True)
    c.route("https://fonts.*/**", lambda r: r.abort())
    p = c.new_page()
    try:
        p.goto(live, wait_until="load")
        # touch height: what a finger reaches around each target, probed point by point
        reach = """sel => [...document.querySelectorAll(sel)].map(e => { e.scrollIntoView({block: 'center', behavior: 'instant'}); const r = e.getBoundingClientRect(), x = r.left + r.width / 2; let n = 0;
            for (let y = r.top - 12; y <= r.bottom + 12; y += 0.5) { const t = document.elementFromPoint(x, y); if (t && (t === e || e.contains(t))) n += 0.5; } return n; })"""
        for sel in ("#sp [role=tab]", ".fx-rail a", ".pro-pill"):
            got = p.evaluate(reach, sel)
            assert got and min(got) >= 43.5, (sel, got)
    finally:
        c.close()


# ---- round 7b: what the independent checkers found the round-7 tests could not see
@pytest.mark.parametrize("size", [(1440, 700), (1280, 680)], ids=lambda s: f"{s[0]}x{s[1]}")
def test_first_step_plays_after_the_heros_own_link_on_a_short_window(browser, live, size):
    """"See how it works" in the hero jumps to #how. On a window about 700 px high the three scenes are then whole on screen
    while under 59% of the block is: the first card must not stay an empty box."""
    c, p = open_(browser, live, size, motion="no-preference")
    try:
        p.click('a.hero-secondary[href="#how"]')
        p.wait_for_function("(() => { const v = document.querySelector('#hw .hw-v').getBoundingClientRect(); return v.top >= 0 && v.bottom <= innerHeight + 26; })()", timeout=6000)
        p.wait_for_selector('#hw .hw-s[data-step="1"].on', timeout=6000)
        assert not any(scene_hidden(p, "#hw .hw-s .hw-v > :first-child")) and not p.errs, p.errs
    finally:
        c.close()


@pytest.mark.parametrize("size", [(268, 700), (390, 844), (820, 1180)], ids=lambda s: str(s[0]))
def test_a_step_plays_once_its_scene_is_whole_on_screen(browser, live, size):
    c, p = open_(browser, live, size, motion="no-preference")
    try:
        p.wait_for_selector("#hw.arm", state="attached", timeout=4000)
        p.evaluate("(() => { document.documentElement.style.scrollBehavior = 'auto'; scrollTo(0, document.querySelector('#how').getBoundingClientRect().top + scrollY - innerHeight); })()")
        p.wait_for_timeout(600)                                              # what is above has drawn and moved what follows
        p.evaluate("(() => { const v = document.querySelector('#hw .hw-v').getBoundingClientRect(); scrollTo(0, v.bottom + scrollY - innerHeight + 6); })()")
        p.wait_for_selector('#hw .hw-s[data-step="1"].on', timeout=5000)
        assert scene_hidden(p, "#hw .hw-s .hw-v > :first-child")[0] is False and not p.errs, p.errs
    finally:
        c.close()


def test_a_pointer_event_without_movement_does_not_hold_a_step(browser, live):
    """Some browsers send pointermove to a card that scrolls under a resting mouse (same coordinates as the last real move)."""
    c, p = open_(browser, live, (1440, 900), motion="no-preference")
    try:
        p.mouse.move(720, 500)
        p.wait_for_timeout(600)
        p.evaluate("document.getElementById('hw').scrollIntoView({block: 'center', behavior: 'instant'})")
        p.wait_for_selector("#hw.live .hw-s.on", timeout=6000)
        same = """([x, y]) => { const s = document.elementFromPoint(x, y).closest('.hw-s'); s.dispatchEvent(new PointerEvent('pointermove', {bubbles: true, pointerType: 'mouse', clientX: 720, clientY: 500})); return s.dataset.step; }"""
        assert p.evaluate(same, [720, 500]) in ("1", "2", "3")
        p.wait_for_timeout(200)
        assert not p.evaluate("document.getElementById('hw').classList.contains('held')")
        assert not p.errs, p.errs
    finally:
        c.close()


def test_a_visitor_who_touched_the_demo_gets_no_second_tour(browser, live):
    c, p = open_(browser, live, (1440, 900), motion="no-preference")
    try:
        p.evaluate("(() => { const r = document.getElementById('hx').getBoundingClientRect(); document.documentElement.style.scrollBehavior = 'auto'; scrollTo(0, Math.max(12, r.top + scrollY - 500)); })()")
        p.wait_for_function("document.getElementById('hx').classList.contains('hx-auto')", timeout=15000)
        p.click("#hx .hx-row[data-id=jbo] .hx-pick")                          # a real click, while the window is only partly on screen
        p.wait_for_function("!document.getElementById('hx').classList.contains('hx-auto')", timeout=3000)
        p.evaluate("document.getElementById('hx').scrollIntoView({block: 'center', behavior: 'instant'})")          # now the whole window
        p.wait_for_timeout(2500)
        assert not p.evaluate("document.getElementById('hx').classList.contains('hx-auto')")
        assert p.evaluate("document.querySelector('#hx .hx-row.on').dataset.id") == "jbo" and not p.errs, p.errs
    finally:
        c.close()


def test_every_container_unit_size_has_a_floor_for_engines_without_them():
    """Engines without container units drop every cq declaration. Each one needs a plain value for the same selector and
    property: earlier in its own rule, in another rule of the sheet, or in the `@supports not (width:1cqw)` block at the end."""
    css = re.sub(r"(?s)/\*.*?\*/", "", (ROOT / "web/v3/landing-pro.css").read_text(encoding="utf-8"))
    cut = css.index("@supports not (width:1cqw){")
    assert not re.search(r"\dcq[whib]", css[cut:].replace("@supports not (width:1cqw)", ""))
    plain, sized = set(), []
    for sel, decl in re.findall(r"([^{}]+)\{([^{}]*)\}", css):
        for d in decl.split(";"):
            if ":" not in d:
                continue
            prop = d.split(":")[0].strip()
            for part in sel.split(","):
                if re.search(r"\dcq[whib]", d):
                    sized.append((part.strip(), prop))
                else:
                    plain.add((part.strip(), prop))
    twin = {"font": "font-size", "font-size": "font"}
    missing = sorted({(part, prop) for part, prop in sized if (part, prop) not in plain and (part, twin.get(prop)) not in plain})
    assert len(sized) >= 60 and not missing, missing[:6]


def test_round7_fixes_that_no_other_test_reads(browser, live):
    """Each of these round-7 fixes could be reverted with every other test still green."""
    c, p = open_(browser, live, (1440, 900), motion="no-preference")
    try:
        # step 1: the cursor taps between the name and the side chip of the row it picks, on the row's middle line
        got = p.evaluate("""() => { const row = document.querySelector('#hw .hw-row.pick'), q = s => row.querySelector(s).getBoundingClientRect(), c = q('.hw-cur'), r = row.getBoundingClientRect();
            const name = document.createRange(); name.selectNodeContents(row.querySelector('.hw-who b'));
            const x = c.left + c.width / 2, y = c.top + c.height / 2; return [x > name.getBoundingClientRect().right, x < q('.hw-sd').left, Math.abs(y - (r.top + r.height / 2)) <= 2]; }""")
        assert got == [True, True, True], got
        # step 3: "3x" has gone before "6x" comes in; step 1: the row lights once the cursor is on it (from 55% of the cursor's run)
        tm = p.evaluate("""() => { document.querySelectorAll('#hw .hw-s').forEach(s => s.classList.add('on'));
            const t = (sel, name) => { const a = document.querySelector('#hw ' + sel).getAnimations().find(x => x.animationName === name), c = a.effect.getComputedTiming(); return [c.delay, c.delay + c.duration]; };
            return {x2: t('.hw-pay .x2', 'hw-out'), x3: t('.hw-pay .x3', 'hw-on'), pick: t('.hw-row.pick', 'hw-pick'), cur: t('.hw-cur', 'hw-cur')}; }""")
        assert tm["x3"][0] >= tm["x2"][1] - 1, tm
        assert tm["pick"][0] >= tm["cur"][0] + 0.55 * (tm["cur"][1] - tm["cur"][0]) - 1, tm
        # tools: a tile's scene starts only after the grid's own fade-in has had half a second
        p.evaluate("""() => { window.__t = {seen: 0, play: []}; const g = document.querySelector('.tl-grid');
            new MutationObserver(() => { if (!window.__t.seen && g.classList.contains('seen')) window.__t.seen = performance.now();
                g.querySelectorAll('li.play').forEach(li => { if (!li.dataset.t) { li.dataset.t = '1'; window.__t.play.push(performance.now()); } }); }).observe(g, {attributes: true, subtree: true, attributeFilter: ['class']});
            document.querySelector('.tl-grid li').scrollIntoView({block: 'center', behavior: 'instant'}); }""")
        p.wait_for_function("window.__t.play.length >= 1", timeout=8000)
        t = p.evaluate("window.__t")
        assert t["seen"] and min(t["play"]) - t["seen"] >= 450, t
        assert not p.errs, p.errs
    finally:
        c.close()
    c, p = open_(browser, live, (1440, 900))                                  # reduced motion: the finished frame, three legs in the tray
    try:
        h3 = p.evaluate("document.getElementById('hx').offsetHeight")
        assert p.locator("#hx .hx-tray .hx-leg").count() == 3
        for _ in range(3):
            p.click("#hx .hx-tray [data-act=drop]")
        assert p.locator("#hx .hx-tray .hx-leg").count() == 0
        assert p.evaluate("document.getElementById('hx').offsetHeight") == h3      # an emptied slip (a tour cut short) moves nothing below it
        # the height held for the hero is released once the page script has run, also when the hero script drew nothing
        assert p.evaluate("(() => { const hx = document.getElementById('hx'); hx.querySelector('.hx-win').remove(); return getComputedStyle(hx).minHeight; })()") in ("0px", "auto")
        assert not p.errs, p.errs
    finally:
        c.close()
