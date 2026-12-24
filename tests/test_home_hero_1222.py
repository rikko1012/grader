"""home-hero-1222 (owner 2026-12-22: "the landing page spacing is terrible why don't the hero in the middle", "The devices look too
fake", "The hero should start on the main page of the ui not player card then it clicks a prop and show the grade information"):
the home page's centred hero, the phone that plays a recording of the member app, and the page's spacing (home_hero.py).

- SCOUT_HOME_HERO: on unless "0"; "0", a missing file or a moved anchor = the page of before, byte for byte;
- only the hero, the strip under it, two sentences and the sheets change: every other section is landing_multi3's own;
- one Join button in the hero, the present sign-in, the store's rating from seo.WHOP_RATING;
- counts come from the product's own lists; the hand-typed prop count and the short sportsbook count are gone;
- the recording is the ad page's, one copy, and is served with byte ranges (an iPhone plays no video without them).
No network: fixture reviews only."""
import hashlib
import http.client
import re
import threading
from concurrent.futures import ThreadPoolExecutor
from http.server import ThreadingHTTPServer

import pytest

import home_hero
import landing_media
import landing_multi
import landing_multi2
import landing_multi3
import landing_v3
import seo
import server
from tests.test_landing_multi import NEVER
from tests.test_landing_multi3 import SAID, build, everything_on, page  # noqa: F401
from tests.test_landing_v3 import srv  # noqa: F401
from tests.test_landing_words import hits, inline_js, strip_js_comments, words

ROOT = landing_v3.ROOT
FLAG = "SCOUT_HOME_HERO"
MARK = 'data-hh="1"'
MEDIA = {   # read at full size before pinning: one CS2 board and card of Dec 22, 2026, drawn by the member app itself
    "/landing/board-first.mp4": "fe6f951d50e2dfc9",
    "/landing/board-first.webm": "8f200165f379a2aa",
    "/landing/board-first-poster.webp": "b97fc6dd42465cdd",
    "/landing/board-first-poster-564.webp": "95e1331dc93843b7",      # the poster above, 564 px wide
    "/landing/home-board-1180.webp": "b24e536b776e5f69",
    "/landing/home-board-2360.webp": "29bc8e9b8c5c6899"}


@pytest.fixture
def on(page, monkeypatch):  # noqa: F811
    monkeypatch.delenv(FLAG, raising=False)
    landing_multi3._CACHE.clear()
    yield page
    landing_multi3._CACHE.clear()


def text(srv):  # noqa: F811
    return build(srv).decode("utf-8")


def off(srv, monkeypatch):  # noqa: F811
    monkeypatch.setenv(FLAG, "0")
    s = text(srv)
    monkeypatch.delenv(FLAG)
    return s


def section(s, start):
    i = s.index(start)
    return s[i:s.index("</section>", i) + 10]


def sections(s):
    """{id or class: markup} of the page's sections."""
    return {re.search(r'(?:id|class)="([^"]+)"', m[0].split(">")[0].replace('class="sec"', ""))[1]: m[0]
            for m in re.finditer(r"(?s)<section\b.*?</section>", s)}


# ------------------------------------------------------------------------------------------------------------------ the switch

def test_on_unless_zero(monkeypatch):
    assert home_hero.flag_on({}) and home_hero.flag_on({FLAG: ""}) and home_hero.flag_on({FLAG: "1"})
    for v in ("0", "false", "off", "no", " OFF "):
        assert not home_hero.flag_on({FLAG: v}), v


def test_zero_builds_from_the_untouched_template(on, monkeypatch):
    """The three files of the page of before are not edited (the template is hash-pinned in test_home_proof_1222), and with "0" the
    built text is exactly what they give: nothing of this change is in it."""
    s = off(on, monkeypatch)
    monkeypatch.setattr(home_hero, "apply", lambda t: pytest.fail("the switch is off"))
    assert off(on, monkeypatch) == s
    assert MARK not in s and "board-first" not in s and "hero-past" not in s and 'id="tour"' in s
    assert all("home_hero" not in (ROOT / "web/v3" / f"landing-multi3.{x}").read_text(encoding="utf-8") for x in ("html", "css", "js"))


def test_a_missing_file_or_a_moved_anchor_is_the_page_of_before(on, monkeypatch, tmp_path):
    before = off(on, monkeypatch)
    assert text(on) != before
    for name, bad in (("PARTS", tmp_path / "no.html"), ("CSS", (tmp_path / "no.css",)), ("JS", (tmp_path / "no.js",))):
        with monkeypatch.context() as m:
            m.setattr(home_hero, name, bad)
            landing_multi3._CACHE.clear()
            assert text(on) == before, name
    raw = (ROOT / "web/v3/landing-multi3.html").read_text(encoding="utf-8")
    assert home_hero.apply(raw) != raw
    for a in ('<section class="hero" id="experience">', "</head>", home_hero.SAY[0][0], home_hero.SAY[1][0]):
        assert home_hero.apply(raw.replace(a, "<!-- moved -->")) == raw.replace(a, "<!-- moved -->"), a


def test_the_served_page_follows_the_switch_with_no_restart(on, monkeypatch):
    landing_v3.reset()
    assert MARK.encode() in landing_v3.page(on, "https://whop.com/checkout/x")
    monkeypatch.setenv(FLAG, "0")
    got = b""
    for _ in range(40):                                                  # a changed key is rebuilt by the page's own builder
        got = landing_v3.page(on, "https://whop.com/checkout/x")
        if MARK.encode() not in got:
            break
        threading.Event().wait(0.25)
    assert MARK.encode() not in got and b'id="tour"' in got


# ----------------------------------------------------------------------------------------------------------------- what changes

def test_only_the_hero_the_strip_and_two_sentences_change(on, monkeypatch):
    everything_on(monkeypatch)
    new, old = sections(text(on)), sections(off(on, monkeypatch))
    assert list(new) == list(old) and len(new) >= 9
    for k in new:
        if k in ("hero", "pf"):
            continue
        a, b = new[k], old[k]
        if k in ("sec sp-sec", "sec faq"):
            b = re.sub(r"\b\d+ prop types across (\d+ sports)", r"\1", b)
            b = re.sub(r"<p>\d+ prop types are on the boards\. ", "<p>", b)
            assert b != old[k], k
        assert a == b, k


def test_hero_has_one_join_button_the_rating_and_the_sign_in(on):
    s = text(on)
    h = section(s, '<section class="hero"')
    avg, n, _day = seo.WHOP_RATING
    assert h.count('class="btn') == 1 and re.search(r'<div class="act" id="hero-cta"><a class="btn btn-lg" href="https://whop\.com/[^"]+">Join Prop Grader</a></div>', h)
    assert re.sub(r"<[^>]+>", "", re.search(r"(?s)<h1>(.*?)</h1>", h)[1]) == "Every player prop. Every app. One graded board."
    assert h.count(f"Rated {avg} out of 5 from {n} reviews on Whop") == 1 and "member reviews" not in h
    assert 'id="signin-error"' in h and "Cancel anytime" in h
    nav = s[s.index("<header"):s.index("</header>")]
    assert "Sign in" in nav and nav.count('class="btn btn-nav"') == 1    # in the markup for the /save50 link and with no script
    raw = (ROOT / "web/v3/home-hero.html").read_text(encoding="utf-8")
    assert n not in raw and avg not in raw                               # the figure is read from seo.py, never typed here


def test_the_drawn_devices_and_their_tour_are_gone(on):
    s = text(on)
    assert 'class="dv' not in s and 'id="tour"' not in s and "/landing/multi3-" not in s and "Player card on" not in s


def test_counts_are_the_products_own(on, monkeypatch):
    for more in (False, True):
        if more:
            everything_on(monkeypatch)
        s = text(on)
        sp = landing_multi2.sports(landing_v3.sports_on())
        strip = section(s, '<section class="pf"')
        assert re.findall(r"<b>(\d+)</b>", strip) == [str(len(sp)), str(len(landing_multi.named_apps())), "1"]
        h = section(s, '<section class="hero"')
        assert f"NBA, NFL, CS2 and {len(sp) - 3} more sports." in h
        assert "prop types" not in strip + h and "sportsbooks" not in strip and not re.search(r"\d+ prop types", words(s))


def test_words_owner_rules(on, monkeypatch):
    everything_on(monkeypatch)
    s = text(on)
    said = words(s)
    rest = said
    for x in SAID:                                                       # the page's three allowed sentences (test_landing_multi3)
        rest = rest.replace(x, "")
    assert hits(said) == [] and NEVER.findall(rest) == [] and "{{" not in s and "<!--part" not in s and "<!--if" not in s
    assert hits(strip_js_comments(inline_js(s))) == []
    mine = words(section(s, '<section class="hero"') + section(s, '<section class="pf"'))
    assert not re.search(r"prizepicks|underdog|sleeper|dabble|splash|epick|hotstreak|outlier|pickfinder|win rate|won \d|\bhe\b|\bshe\b|\bhis\b|\bher\b", mine, re.I)
    assert "—" not in mine and "–" not in mine
    dated = re.sub(r"Paying member, [A-Z][a-z]+ \d+, 2026", "", said).replace(f"on Whop, read {seo.WHOP_RATING[2]}.", "")
    assert set(re.findall(r"(?i)\b(?:dec|nov) \d{1,2}, 2026", dated)) == {"Dec 17, 2026", "Dec 22, 2026"}
    assert len(re.findall(r"(?i)saved Dec 22, 2026", mine)) == 2         # the still and the recording, dated for whoever is read them


def test_no_script_still_and_video_markup(on):
    s = text(on)
    v = re.search(r"<video .*?</video>", s, re.S)[0]
    assert " muted " in v and " playsinline " in v and 'preload="none"' in v and "autoplay" not in v     # fetched by script, after the page
    assert [m for m in re.findall(r'src="([^"]+)"', v)] == ["/landing/board-first.mp4", "/landing/board-first.webm"]
    assert re.search(r'<img class="vid-still" src="/landing/board-first-poster\.webp" width="804" height="1592"', s)
    js = (ROOT / "web/v3/board-phone.js").read_text(encoding="utf-8")
    assert "prefers-reduced-motion: reduce" in js and "saveData" in js
    css = (ROOT / "web/v3/board-phone.css").read_text(encoding="utf-8")
    assert "@media (prefers-reduced-motion:reduce){.vid-v,.tap{display:none}}" in css and "html:not(.js) .vid-v{display:none}" in css


# ------------------------------------------------------------------------------------------------------------------ the recording

def test_pictures_are_the_checked_ones_and_small():
    assert set(landing_media.FILES) == set(MEDIA)
    size = {}
    for url, (name, _t) in landing_media.FILES.items():
        b = (ROOT / "web" / name).read_bytes()
        assert hashlib.sha256(b).hexdigest()[:16] == MEDIA[url], url
        size[url] = len(b)
    first = size["/landing/board-first-poster.webp"] + max(size["/landing/board-first.mp4"], size["/landing/board-first.webm"])
    assert first < 720_000 and first + size["/landing/home-board-1180.webp"] < 780_000       # + page 38 KB and fonts 71 KB: under 900 KB


def test_span():
    f = landing_media.span
    assert f("bytes=0-1", 10) == (0, 1) and f("bytes=0-", 10) == (0, 9) and f("bytes=4-99", 10) == (4, 9) and f("bytes=-3", 10) == (7, 9)
    assert f("bytes=-99", 10) == (0, 9) and f("BYTES = 2-3", 10) == (2, 3)
    for whole in (None, "", "bytes=", "bytes=-", "bytes=5-2", "bytes=0-1,4-5", "items=0-1", "bytes=a-b"):
        assert f(whole, 10) is None, whole
    for gone in ("bytes=10-", "bytes=10-20", "bytes=-0"):
        assert f(gone, 10) == (), gone


@pytest.fixture(scope="module")
def port():
    s = ThreadingHTTPServer(("127.0.0.1", 0), server.Handler)
    s.daemon_threads = True
    threading.Thread(target=s.serve_forever, daemon=True).start()
    yield s.server_address[1]
    s.shutdown()


def ask(port, path, method="GET", **head):
    c = http.client.HTTPConnection("127.0.0.1", port, timeout=30)
    c.request(method, path, headers={k.replace("_", "-"): v for k, v in head.items()})
    r = c.getresponse()
    out = r.status, {k.lower(): v for k, v in r.getheaders()}, r.read()
    c.close()
    return out


@pytest.mark.parametrize("url", list(MEDIA))
def test_served_to_everyone_whole_and_revalidated(port, url):
    name, ctype = landing_media.FILES[url]
    body = (ROOT / "web" / name).read_bytes()
    st, h, b = ask(port, url)
    assert (st, h["content-type"], b) == (200, ctype, body) and h["cache-control"] == "public, max-age=86400" and "set-cookie" not in h
    assert h["accept-ranges"] == "bytes" and int(h["content-length"]) == len(body)
    st, h2, b = ask(port, url, If_None_Match=h["etag"])
    assert st == 304 and b == b"" and h2["etag"] == h["etag"]
    st, h3, b = ask(port, url, "HEAD")
    assert st == 200 and b == b"" and int(h3["content-length"]) == len(body)


@pytest.mark.parametrize("url", [u for u in MEDIA if u.endswith((".mp4", ".webm"))])
def test_video_answers_byte_ranges(port, url):
    body = (ROOT / "web" / landing_media.FILES[url][0]).read_bytes()
    n = len(body)
    for rng, a, b in (("bytes=0-1", 0, 1), ("bytes=1000-", 1000, n - 1), ("bytes=-500", n - 500, n - 1), (f"bytes=5-{n + 9}", 5, n - 1)):
        st, h, got = ask(port, url, Range=rng)
        assert (st, h["content-range"], got) == (206, f"bytes {a}-{b}/{n}", body[a:b + 1]), rng
        assert int(h["content-length"]) == b - a + 1 and "content-encoding" not in h
    st, h, got = ask(port, url, Range=f"bytes={n}-")
    assert st == 416 and h["content-range"] == f"bytes */{n}" and got == b""
    tag = ask(port, url, "HEAD")[1]["etag"]
    assert ask(port, url, Range="bytes=0-1", If_Range=tag)[0] == 206
    assert ask(port, url, Range="bytes=0-1", If_Range='"older"')[0] == 200    # the file changed: the whole new one


def test_700_visitors_fetch_the_recording_at_once(monkeypatch):
    """Each browser asks "bytes=0-" for it: every one gets the whole file from the one copy in memory. The visitors read and drop it."""
    monkeypatch.setattr(ThreadingHTTPServer, "request_queue_size", 2048)
    url = "/landing/board-first.mp4"
    body = (ROOT / "web" / landing_media.FILES[url][0]).read_bytes()
    assert body[0:len(body)] is body                                     # a range from the first byte to the last copies nothing
    s = ThreadingHTTPServer(("127.0.0.1", 0), server.Handler)
    s.daemon_threads = True
    threading.Thread(target=s.serve_forever, daemon=True).start()

    def one(_):
        for attempt in range(4):
            try:
                c = http.client.HTTPConnection("127.0.0.1", s.server_address[1], timeout=90)
                c.request("GET", url, headers={"Range": "bytes=0-"})
                r = c.getresponse()
                n, h = 0, hashlib.sha256()
                while chunk := r.read(65536):
                    n += len(chunk)
                    h.update(chunk)
                c.close()
                return r.status, n, h.hexdigest()
            except OSError:
                threading.Event().wait(0.3 * (attempt + 1))
        return 0, 0, ""
    try:
        with ThreadPoolExecutor(max_workers=700) as pool:
            out = set(pool.map(one, range(700)))
    finally:
        s.shutdown()
    assert out == {(206, len(body), hashlib.sha256(body).hexdigest())}


def test_no_other_file_is_served_by_the_media_route():
    for p in ("/landing/../server.py", "/landing/board-first.mov", "/start/board-first.mp4", "/landing/", "/landing/board-first.mp4/"):
        assert not landing_media.handles(p), p
