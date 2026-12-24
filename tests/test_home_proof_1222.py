"""home-proof-1222 (owner 2026-12-22: "We have more than 630 member reviews"): the home page (landing_multi3) leads with the
1Time Esports store's rating on Whop (740 reviews: owner, same day), not with the count of reviews left on this site.

- one dated constant (seo.WHOP_RATING, the one /start reads on start-v2-1221): average, published reviews, the day it was read;
- the hero line and the reviews section's head print it as "reviews on Whop" (never the bare count); the day it was
  read and whose rating it is are on every page that prints the figure: in the section's line, or in the footer's when the page
  has no reviews section (no featured review, the reviews page off, the first page built after a restart);
- two sources, never added or blended: with the proof on, the site's count and average are not printed in either place, and the
  cards are named as reviews left on this site;
- JSON-LD carries no rating at all (a structured rating must be of reviews shown on the page);
- SCOUT_HOME_WHOP_PROOF=0, or no constant: the page of before, byte for byte (the template with this change taken out is
  origin/main's of 2026-12-22, hash-pinned);
- the pages the landing switches fall back to (2026-12-12 and earlier) do not read the switch.
No network: fixture reviews only."""
import copy
import hashlib
import json
import re
from datetime import datetime

import pytest

import landing_multi2
import landing_multi3
import landing_v3
import reviews
import seo
import server
from tests.test_landing_multi3 import NEW3, OLD2, build, everything_on, page  # noqa: F401
from tests.test_landing_v3 import JOIN, REVIEWS, seed, srv, wait_builder  # noqa: F401
from tests.test_landing_words import words

FLAG = "SCOUT_HOME_WHOP_PROOF"
# web/v3/landing-multi3.html on origin/main a8f308fb9 (2026-12-22) with std-1's one sentence (Dec 23) and the plan links to our pay page (Dec 24), LF line ends:
# what the switch "0" must still build from
MAIN_TEMPLATE_SHA = "775995f17a501836deaba0512fe14683a27449330622fea90785f2b8c6f42eaa"
# the two lines of before, as origin/main printed them for 15 reviews averaging 5.0
OLD_PILL = ('<a class="pill" href="/reviews"><span class="star" aria-hidden="true">★</span><span class="sr-only">Rated </span><b>5.0</b>'
            '<span class="sr-only"> out of 5 </span><span>from 15 member reviews</span>')
OLD_HEAD = '<a class="tl" href="/reviews"><span class="star" aria-hidden="true">★</span> 5.0 · All 15 reviews</a>'


def rv(n, avg, cards=True):
    d = copy.deepcopy(REVIEWS)
    d["summary"]["count"], d["summary"]["average"] = n, avg
    if not cards:
        d["reviews"] = []
    return d


def text(srv, monkeypatch, doc=None, flag=None):  # noqa: F811
    if doc is not None:
        seed(srv, monkeypatch, None, rv=doc, recs=False)
    if flag is None:
        monkeypatch.delenv(FLAG, raising=False)
    else:
        monkeypatch.setenv(FLAG, flag)
    return build(srv).decode("utf-8")


def hero(s):
    return re.search(r'<div class="hero-t">(.*?)<h1>', s, re.S).group(1)


def head(s):
    m = re.search(r'<div class="wrap rv-h">(.*?)<div class="review-window"', s, re.S)
    return m.group(1) if m else ""


def foot(s):
    return re.search(r'<footer class="foot" id="foot">(.*?)</footer>', s, re.S).group(1)


def seen(h):
    """The text a visitor sees: tags and the read-aloud spans taken out."""
    return re.sub(r"\s+", " ", re.sub(r"<[^>]+>", " ", re.sub(r'<span class="sr-only">.*?</span>', "", h))).strip()


def before(template):
    """The template with this change taken out: the Whop blocks and placeholders removed, the earlier markup's markers unwrapped."""
    t = re.sub(r"<!--if:WHOP-->.*?<!--/if:WHOP-->", "", template, flags=re.S)
    for x in ("<!--if:SITEPROOF-->", "<!--/if:SITEPROOF-->", "{{WHOP_PILL}}", "{{WHOP_SRC}}", "{{WHOP_FOOT}}"):
        t = t.replace(x, "")
    return t


# ------------------------------------------------------------------------------------------------------------------ the constant

def test_one_dated_constant_with_its_source():
    avg, n, day = seo.WHOP_RATING
    assert re.fullmatch(r"[1-5]\.\d\d", avg) and 1 <= float(avg) <= 5 and re.fullmatch(r"[1-9]\d*", n)
    assert datetime.strptime(day, "%b %d, %Y").year >= 2026
    src = (landing_v3.ROOT / "landing_multi3.py").read_text(encoding="utf-8")
    assert "biz_DUcXFafFOEEKqo" in src and "never calls the" in src   # where to read it again, and whose rating it is
    # one constant only: no page or module types the figure in again
    for f in ("landing_multi3.py", "landing_v3.py", "web/v3/landing-multi3.html", "web/v3/landing-multi3.js", "web/v3/landing-multi3.css"):
        body = (landing_v3.ROOT / f).read_text(encoding="utf-8")
        code = "\n".join(x for x in body.splitlines() if not x.lstrip().startswith("#"))
        assert f'"{n}"' not in code and f">{n}<" not in code and f"{n} reviews" not in code and f"{n} membership" not in code, f


def test_default_on_without_a_server_entry_and_zero_wins(monkeypatch):
    assert landing_multi3.PROOF_FLAG == FLAG and FLAG not in server.DEFAULT_ON
    assert landing_multi3.whop_proof({}) == seo.WHOP_RATING and landing_multi3.whop_proof({FLAG: ""}) == seo.WHOP_RATING
    assert landing_multi3.whop_proof({FLAG: "1"}) == seo.WHOP_RATING
    for off in ("0", "false", "off", "no", " OFF "):
        assert landing_multi3.whop_proof({FLAG: off}) is None, off
    for bad in (None, (), ("4.83", "670"), ("4.83", "", "Dec 21, 2026"), (4.83, 670, "Dec 21, 2026"), "4.83"):
        monkeypatch.setattr(seo, "WHOP_RATING", bad)
        assert landing_multi3.whop_proof({}) is None, bad


# ------------------------------------------------------------------------------------------------------------------ the page

def test_hero_line_is_the_whop_rating_not_the_site_count(page, monkeypatch):  # noqa: F811
    avg, n, day = seo.WHOP_RATING
    s = text(page, monkeypatch, rv(15, 5.0))
    h = hero(s)
    assert h.startswith('<a class="pill pill-w" href="#members">') and h.count("<a ") == 1 and 'id="members"' in s
    assert f'<span class="sr-only">Rated {avg} out of 5 from {n} reviews on Whop</span>' in h        # read aloud as one sentence
    assert f'<span class="pw-t" aria-hidden="true"><span><b>{avg}</b> · {n} reviews</span> <span>on Whop</span></span>' in h
    assert seen(h) == f"★ {avg} · {n} reviews on Whop"           # the visible line says where the reviews are
    assert bare(s, n) == [] and "membership reviews" not in s            # never the bare figure, never called the membership's
    assert not re.search(r"\b15\b|\b5\.0\b", seen(h)) and "member reviews" not in h
    assert "from 15 member reviews" not in s and "15 member reviews" not in words(s.encode()) and "All 15 reviews" not in s
    # the section: the Whop figure with its day, whose rating it is, and whose reviews the cards are
    hd = re.sub(r"\s+", " ", re.sub(r"<[^>]+>", " ", head(s)))
    assert f"{avg} out of 5 from {n} reviews on Whop, read {day}." in hd
    assert landing_multi3.PROOF_FOR in hd and landing_multi3.PROOF_SITE in hd and "left on this site" in landing_multi3.PROOF_SITE
    assert '<a class="tl" href="/reviews">All site reviews</a>' in head(s) and not re.search(r"\b15\b|\b5\.0\b", hd.replace(day, ""))
    assert s.count("Paying member, ") >= 1                             # the site's own review cards stay
    assert s.count(f"read {day}.") == 1 and "foot-src" not in s.split("</head>")[1] and landing_multi3.PROOF_ID not in s   # said once, in the section


def bare(s, n):
    """Every print of the Whop count that is not followed by "on Whop" (tags dropped, spaces folded)."""
    w = re.sub(r"\s+", " ", re.sub(r"<[^>]+>", " ", s.split("</head>")[-1]))
    return re.findall(rf"\b{n} reviews(?! on Whop)", w)


def sourced(s):
    """The rule for every page: where the Whop figure prints, the day it was read and whose rating it is print too, the hero line
    opens the part of this page that says so, and the count is never bare."""
    avg, n, day = seo.WHOP_RATING
    body = s.split("</head>")[1]
    w = re.sub(r"\s+", " ", re.sub(r"<[^>]+>", " ", body))
    assert "reviews on Whop" in w and bare(s, n) == []
    line = f"{avg} out of 5 from {n} reviews on Whop, read {day}. {landing_multi3.PROOF_FOR}"
    assert w.count(line) == 1 and w.count(f"read {day}") == 1 and w.count(f"{n} reviews on Whop") == 3
    h = hero(s)
    assert seen(h) == f"★ {avg} · {n} reviews on Whop" and h.count("<a ") == 1 and not re.search(r"<p\b", h)
    to = re.match(r'<a class="pill pill-w" href="#([a-z-]+)">', h).group(1)
    assert body.count(f'id="{to}"') == 1                                # the line it opens is on this page
    part = re.search(rf'<(section|p)\b[^>]*\bid="{to}"[^>]*>(.*?)</\1>', body, re.S).group(2)
    assert f"read {day}." in re.sub(r"<[^>]+>", " ", part)
    if 'id="members"' in body:                                          # review cards: the section's line, which also names the cards
        assert to == "members" and line in re.sub(r"\s+", " ", re.sub(r"<[^>]+>", " ", head(s))) and landing_multi3.PROOF_SITE in w
        assert "foot-src" not in body
    else:                                                               # no section: the footer's line, and no "reviews below"
        assert to == landing_multi3.PROOF_ID and "rv-src" not in body and landing_multi3.PROOF_SITE not in w
        f = foot(s)
        assert f.count(f'<p class="foot-src" id="{to}">') == 1 and line in re.sub(r"\s+", " ", re.sub(r"<[^>]+>", " ", f))
        assert not re.search(r"\b15\b|\b5\.0\b", re.sub(r"<[^>]+>", " ", re.search(r'<p class="foot-src".*?</p>', f, re.S).group(0)).replace(day, ""))


def test_figure_never_prints_without_its_day_and_source(page, monkeypatch):  # noqa: F811
    s = text(page, monkeypatch, rv(15, 5.0))                            # the live shape: featured review cards
    sourced(s)
    assert 'id="members"' in s
    s = text(page, monkeypatch, rv(9, 5.0))                             # under 10 site reviews: the Whop line does not wait for them
    sourced(s)
    assert 'id="members"' in s
    for doc in (rv(15, 5.0, cards=False), rv(0, None, cards=False)):    # reviews with none featured; no review yet
        s = text(page, monkeypatch, doc)
        sourced(s)
        assert 'id="members"' not in s and "member reviews" not in hero(s)
    page._RESULTS.pop(landing_v3._reviews_key(), None)               # the first page after a restart: the reviews are not read yet
    monkeypatch.delenv(FLAG, raising=False)
    landing_v3.reset()
    first = landing_v3.page(page, JOIN).decode("utf-8")                 # what the request path serves
    wait_builder()
    sourced(first)
    assert 'id="members"' not in first
    monkeypatch.setattr(reviews, "page_on", lambda: False)              # the reviews page is off
    s = text(page, monkeypatch)
    sourced(s)
    assert 'id="members"' not in s


@pytest.mark.parametrize("name", ("rv15", "rv12", "rv9", "nocards", "norv", "seo", "all"))
def test_every_shape_carries_the_day_where_it_carries_the_figure(page, monkeypatch, name):  # noqa: F811
    shape(page, monkeypatch, name)
    monkeypatch.delenv(FLAG, raising=False)
    sourced(build(page).decode("utf-8"))


def test_two_sources_are_never_added_or_blended(page, monkeypatch):  # noqa: F811
    avg, n, _day = seo.WHOP_RATING
    for count, mean in ((15, 5.0), (12, 4.8), (37, 4.6)):
        s = text(page, monkeypatch, rv(count, mean))
        w = words(s.encode())
        proof = re.sub(r"\s+", " ", re.sub(r"<[^>]+>", " ", hero(s) + " " + head(s)))
        # every print of the Whop count is the Whop sentence, and nothing else in the proof lines is a rating
        assert len(re.findall(rf"\b{n}\b", proof)) == 3
        assert len(re.findall(rf"\b{n} reviews on Whop\b", proof)) == 3
        assert set(re.findall(r"\b\d\.\d+\b", proof)) == {avg}
        assert sorted(re.findall(r"\b\d+\b", re.sub(r"\b\d\.\d+\b|[A-Z][a-z]{2} \d{1,2}, \d{4}", "", proof))) == sorted([n] * 3 + ["5"] * 2)
        # the site's own figures are not beside it, and the sum is nowhere (a pooled mean would be a second decimal above)
        total = str(int(n) + count)
        assert total not in proof and not re.search(rf"\b{total} (?:member |membership |site )?reviews", w)
        assert not re.search(rf"\b{count} (?:member |site )?reviews", w) and f"from {count}" not in proof
        assert "on Whop" not in s.split('<ul class="review-track">')[1].split("</ul>")[0]      # a card is never given the Whop name


def test_json_ld_carries_no_rating(page, monkeypatch):  # noqa: F811
    avg, n, _day = seo.WHOP_RATING
    monkeypatch.setenv("SCOUT_SEO", "1")
    monkeypatch.setenv("LANDING_PUBLIC_URL", "https://grader.example")
    for flag in (None, "0"):
        s = text(page, monkeypatch, rv(15, 5.0), flag)
        ld = re.search(r'<script type="application/ld\+json">(.*?)</script>', s, re.S).group(1)
        low = ld.lower()
        assert "aggregaterating" not in low and '"review' not in low and "ratingvalue" not in low and "reviewcount" not in low
        assert avg not in ld and f'"{n}"' not in ld and f" {n} " not in ld and "on Whop" not in ld
        assert {g["@type"] for g in json.loads(ld)["@graph"]} >= {"Organization", "WebSite", "SoftwareApplication"}


# ------------------------------------------------------------------------------------------------------------------ the switch

SHAPES = ("rv15", "rv12", "rv9", "nocards", "norv", "seo", "all")


def shape(srv, monkeypatch, name):  # noqa: F811
    if name in ("rv15", "rv9", "nocards"):
        seed(srv, monkeypatch, None, rv={"rv15": rv(15, 5.0), "rv9": rv(9, 5.0), "nocards": rv(15, 5.0, cards=False)}[name], recs=False)
    elif name == "norv":
        monkeypatch.setattr(reviews, "page_on", lambda: False)
    elif name == "seo":
        monkeypatch.setenv("SCOUT_SEO", "1")
        monkeypatch.setenv("LANDING_PUBLIC_URL", "https://grader.example")
    elif name == "all":
        monkeypatch.setenv("SCOUT_SEO", "1")
        monkeypatch.setenv("SCOUT_WHOP_PIXEL", "1")
        everything_on(monkeypatch)


def test_the_template_of_before_is_origin_mains():
    t = before(landing_multi3.TEMPLATE.read_text(encoding="utf-8"))
    assert hashlib.sha256(t.encode("utf-8")).hexdigest() == MAIN_TEMPLATE_SHA, \
        "the multi3 template outside the Whop-proof blocks changed: if that is on purpose, pin the new hash (the switch '0' then builds that page)"
    assert "WHOP" not in t and "SITEPROOF" not in t and "Whop rating" not in t and "pill-w" not in t and "rv-src" not in t and "foot-src" not in t
    # the shared stylesheet and script are in every build, so this change keeps its two rules in its own block
    for f in landing_multi3.ASSETS.values():
        assert not any(x in f.read_text(encoding="utf-8") for x in ("pill-w", "pw-t", "rv-src", "foot-src"))


@pytest.mark.parametrize("name", SHAPES)
def test_off_or_no_constant_is_the_page_of_before_byte_for_byte(page, monkeypatch, tmp_path, name):  # noqa: F811
    shape(page, monkeypatch, name)
    monkeypatch.delenv(FLAG, raising=False)
    new = build(page)
    assert NEW3.encode() in new and b"reviews on Whop" in new
    monkeypatch.setenv(FLAG, "0")
    off = build(page)
    assert off != new and NEW3.encode() in off
    for marks in (b"reviews on Whop", b"pill-w", b"pw-t", b"rv-src", b"foot-src", b"rating-source", b"Whop rating", b"All site reviews", b"SITEPROOF",
                  b"WHOP_"):
        assert marks not in off, marks
    for v in ("off", "false", "no"):
        monkeypatch.setenv(FLAG, v)
        assert build(page) == off, v
    monkeypatch.setenv(FLAG, "1")
    with monkeypatch.context() as m:                                    # no constant: the same page as the switch "0"
        m.setattr(seo, "WHOP_RATING", None)
        assert build(page) == off
    # origin/main's template (test_the_template_of_before_is_origin_mains) builds exactly these bytes, switch on or off
    f = tmp_path / "landing-multi3.html"
    f.write_text(before(landing_multi3.TEMPLATE.read_text(encoding="utf-8")), encoding="utf-8", newline="\n")
    with monkeypatch.context() as m:
        m.setattr(landing_multi3, "TEMPLATE", f)
        for v in ("1", "0"):
            m.setenv(FLAG, v)
            landing_multi3._CACHE.clear()
            assert build(page) == off, v
    landing_multi3._CACHE.clear()
    if name == "rv15":                                                  # and the two lines read as they did
        s = off.decode("utf-8")
        assert OLD_PILL in hero(s) and OLD_HEAD in head(s)


def test_request_path_follows_the_switch(page, monkeypatch):  # noqa: F811
    monkeypatch.setenv(FLAG, "0")
    landing_v3.reset()
    a = landing_v3.page(page, JOIN)
    wait_builder()
    assert landing_v3.page(page, JOIN) is a and b"reviews on Whop" not in a and b"member reviews</span>" in a
    monkeypatch.delenv(FLAG)
    b = landing_v3.page(page, JOIN)
    wait_builder()
    assert landing_v3.page(page, JOIN) is b and b"reviews on Whop" in b and b"member reviews</span>" not in b
    monkeypatch.setattr(seo, "WHOP_RATING", ("4.84", "671", "Jan 5, 2027"))     # a refreshed constant is a new page, not a stale one
    c = landing_v3.page(page, JOIN)
    wait_builder()
    assert "671 reviews on Whop" in c.decode("utf-8") and bare(c.decode("utf-8"), "671") == [] and "read Jan 5, 2027." in c.decode("utf-8") and b"740" not in hero(c.decode("utf-8")).encode()


def test_fallback_pages_do_not_read_the_switch(page, monkeypatch):  # noqa: F811
    seed(page, monkeypatch, None, rv=rv(15, 5.0), recs=False)
    for env in ({"SCOUT_LANDING_MULTI3": "0"}, {"SCOUT_LANDING_MULTI3": "0", "SCOUT_LANDING_MULTI2": "0"}):
        for k, v in env.items():
            monkeypatch.setenv(k, v)
        monkeypatch.setenv(FLAG, "0")
        off = build(page)
        monkeypatch.setenv(FLAG, "1")
        on = build(page)
        assert on == off and NEW3.encode() not in on and b"reviews on Whop" not in on, env
    monkeypatch.setenv("SCOUT_LANDING_MULTI2", "1")
    assert OLD2.encode() in build(page) and build(page) == landing_multi2.build(page, JOIN, fetch=False)
