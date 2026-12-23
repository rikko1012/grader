"""Owner standing rule for the landing pages (story, its feature sections and hero, the SCOUT_LANDING_STORY=0 rollback, the classic
web/landing.html and its UI_NEXT copy, the v3 overlay on the classic page, the ad page): no "stake", "units" (or the 0.5U / 0U unit
abbreviation), "+EV", "Bovada" or "record" wording - in visible copy, alt / title / aria-label, meta / OG, JSON-LD and noscript - and
no script that writes one at run time. Units are still shown to members inside the product; this is the landing pages only.

These checks need no browser: the served bytes of every variant (text, attributes, noscript, JSON blocks) and the landing scripts'
own source with comments removed (the demos build rows in script, which is how "Stake 0.5U" reached live 26c91813 while the byte
checks only looked for "+EV"). tests/test_landing_words_browser.py reads the rendered pages, every demo state clicked through."""
import hashlib
import html
import re

import pytest

import landing_v3
import server
import ui_v3
from tests.test_landing_v3 import srv, seed, board, JOIN, wait_builder  # noqa: F401

ROOT = landing_v3.ROOT
BANNED = ((r"\bstak(?:e|es|ed|ing)\b", re.I), (r"\bunits?\b", re.I), (r"\b\d+(?:\.\d+)?\s?U\b", 0), (r"\+\s?EV\b", re.I),
          (r"bovada", re.I), (r"\brecords?\b", re.I))
# a script that appends the unit letter to a number: `${x}U`, x + 'U', "U" as its own string
JS_UNIT = (r"\}U\b", r"\+\s*['\"]U['\"]", r"['\"]\s*U\s*['\"]")
LANDING_JS = ("web/v3/landing-features.js", "web/v3/landing-hero.js", "web/v3/landing-story.js", "web/v3/landing-page.js",
              "web/v3/landing-pro.js", "web/v3/landing-multi.js", "web/v3/landing-multi2.js", "web/v3/landing-multi3.js", "web/v3/home-hero.js", "web/v3/board-phone.js",
              "web/v3/landing-demo.js", "web/v3/landing.js")
STORY = {  # (SCOUT_LANDING_STORY, SCOUT_LANDING_FEATURES, SCOUT_LANDING_HERO[, SCOUT_LANDING_PRO]); "story" is the default page
    # (the 2026-12-01 upgrade pass on), "story-prior" the same page with SCOUT_LANDING_PRO=0
    "story": ("1", "1", "1"), "story-prior": ("1", "1", "1", "0"), "story-nohero": ("1", "1", "0"), "story-theatre-hero": ("1", "0", "1"), "story-theatre": ("1", "0", "0"),
    "rollback": ("0", "1", "1")}


def hits(text):
    return sorted({m.group(0) for p, f in BANNED for m in re.finditer(p, text, f)})


def words(page):
    """Everything a visitor or a screen reader is given: text outside script/style (noscript and template copy included), the
    attributes browsers and readers show, and JSON blocks (JSON-LD, saved examples), entities decoded."""
    s = page.decode("utf-8") if isinstance(page, bytes) else page
    json_blocks = re.findall(r'(?is)<script[^>]*type="application/(?:ld\+)?json"[^>]*>(.*?)</script>', s)
    attrs = re.findall(r'(?i)\s(?:alt|title|aria-label|aria-description|aria-roledescription|placeholder|content|data-tip)="([^"]*)"', s)
    body = re.sub(r"(?is)<(script|style)\b.*?</\1>", " ", s)
    body = re.sub(r"<[^>]+>", " ", body)
    return html.unescape(" ".join([body, *attrs, *json_blocks]))


def strip_js_comments(src):
    src = re.sub(r"(?s)/\*.*?\*/", "", src)
    return re.sub(r"(?m)(^|[^:\\'\"`])//.*$", r"\1", src)


def inline_js(page):
    s = page.decode("utf-8") if isinstance(page, bytes) else page
    return "\n".join(re.findall(r"(?is)<script(?![^>]*type=\"application/(?:ld\+)?json\")[^>]*>(.*?)</script>", s))


def _set(monkeypatch, story, feat, hero, pro=None, ad=False):
    monkeypatch.setenv("LANDING_PUBLIC_URL", "https://grader.example")     # the canonical / OG image block (alt text) renders too
    monkeypatch.setenv("SCOUT_LANDING_STORY", story)
    monkeypatch.setenv("SCOUT_LANDING_FEATURES", feat)
    monkeypatch.setenv("SCOUT_LANDING_HERO", hero)
    if pro is None:
        monkeypatch.delenv("SCOUT_LANDING_PRO", raising=False)
    else:
        monkeypatch.setenv("SCOUT_LANDING_PRO", pro)
    if ad:
        monkeypatch.setenv("SCOUT_LANDING_AD", "1")
    else:
        monkeypatch.delenv("SCOUT_LANDING_AD", raising=False)
    landing_v3.reset()


@pytest.mark.parametrize("variant", list(STORY) + ["ad"])
def test_every_v3_landing_variant_says_none_of_the_banned_words(srv, monkeypatch, variant):
    seed(srv, monkeypatch, board())
    _set(monkeypatch, *(STORY.get(variant) or ("1", "1", "1")), ad=variant == "ad")
    s = landing_v3.build(srv, JOIN, fetch=False)
    assert b"https://grader.example/" in s                  # the BASE-only head tags (canonical, OG image + its alt) are in
    assert hits(words(s)) == [], (variant, hits(words(s)))
    js = strip_js_comments(inline_js(s))
    assert hits(js) == [] and not [p for p in JS_UNIT if re.search(p, js)], variant
    wait_builder(); landing_v3.reset()


@pytest.mark.parametrize("next_ui", ["0", "1"])
def test_classic_landing_and_its_v3_overlay_say_none_of_the_banned_words(srv, monkeypatch, next_ui):
    monkeypatch.setenv("UI_NEXT", next_ui)
    monkeypatch.setenv("LANDING_PUBLIC_URL", "https://grader.example")
    server._LANDING.update(raw=None, data=b"", next=None)
    s = server.landing_page()
    assert b"whop.com" in s
    assert hits(words(s)) == [] and hits(strip_js_comments(inline_js(s))) == [], next_ui
    # landing_v3_page's exception fallback: the classic page + the v3 "landing" bundle (web/v3/landing.js draws an example card)
    v3 = ui_v3.page(s, "landing")
    assert hits(words(v3)) == [], next_ui


@pytest.mark.parametrize("rel", LANDING_JS)
def test_landing_scripts_write_none_of_the_banned_words(rel):
    """The demos build their rows and cards in script: their strings (comments aside) carry none of the words or a unit letter."""
    js = strip_js_comments((ROOT / rel).read_text(encoding="utf-8"))
    assert hits(js) == [], (rel, hits(js))
    assert not [p for p in JS_UNIT if re.search(p, js)], rel


def test_story_copy_explains_lean_without_a_size():
    s = (ROOT / "web/v3/landing-story.html").read_text(encoding="utf-8")
    a7 = re.search(r'id="a7"><p>(.*?)</p>', s).group(1)
    assert "Lean Over or Lean Under" in a7 and "letter grade" in a7 and not hits(a7)
    lead = "a model estimate at that exact line and a letter grade."
    assert s.count(lead) == 2                         # the #f-board lead and its noscript copy say the same


# The classic page's hero pictures are screenshots of the member board and card, and pixels are invisible to every text check here.
# 2026-12-01 words-1201: the "Stake 1U" / "Stake 0.5U" labels were painted out of the existing pictures (same size, rest of the
# screenshot untouched; checked by eye at 3x). A branch that swaps either picture updates its hash here after checking the new one
# by eye for the banned words.
CHECKED_PICTURES = {"web/landing/board.webp": "ace23490f100127a", "web/landing/card.webp": "1be0334d7fe00f10"}


@pytest.mark.parametrize("rel", list(CHECKED_PICTURES))
def test_classic_landing_pictures_are_the_checked_ones(rel):
    assert hashlib.sha256((ROOT / rel).read_bytes()).hexdigest()[:16] == CHECKED_PICTURES[rel], rel
    s = (ROOT / "web/landing.html").read_text(encoding="utf-8")
    assert f'src="/{rel[4:]}"' in s                   # the page still shows this picture: the pin guards what visitors see
