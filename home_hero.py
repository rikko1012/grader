"""The home page's hero and page spacing of 2026-12-22 (home-hero-1222). Owner, on the page of before: "the landing page spacing is
terrible why don't the hero in the middle", "The devices look too fake", "It looks boring and won't convert cold traffic", "The hero
should start on the main page of the ui not player card then it clicks a prop and show the grade information etc".

What it changes on landing_multi3's page, and nothing else:
- the hero: one centred column (rating line, the same headline, one sentence, one Join button, the terms), then a phone built to a
  real phone's measurements that plays a recording of the member app: the board, one tap on a line, its grade card, its chart, back.
  From 1180 px the same saved board lies behind it at computer width. The three drawn devices and their tour are gone;
- the strip under it: sports and apps, counted by the product's own lists; no count that is typed by hand (prop types) or that leaves
  a name out (sportsbooks);
- two sentences that printed the hand-typed prop count;
- spacing: one gutter, centred section heads, even gaps (web/v3/home-hero.css, printed after the page's own sheet).
Every other section, word, link and saved example is landing_multi3's own.

How: apply() swaps pieces of the finished template text. landing-multi3.html / .css / .js are not edited, so the switch "0" builds
the page of before byte for byte. If a piece is not where it is expected, or a file here cannot be read, the page of before serves too.
SCOUT_HOME_HERO: on unless "0". The recording is shared with the ad page (web/start, landing_media.py). Its pictures were drawn by
the member app itself from answers saved read-only on 2026-12-22; nothing in them was typed or changed."""
import os
import re
from pathlib import Path

ROOT = Path(__file__).resolve().parent
V3 = ROOT / "web" / "v3"
FLAG = "SCOUT_HOME_HERO"
PARTS = V3 / "home-hero.html"
CSS = (V3 / "board-phone.css", V3 / "home-hero.css")
JS = (V3 / "board-phone.js", V3 / "home-hero.js")
MARK = ' data-hh="1"'
HERO = re.compile(r'(?s)<section class="hero" id="experience">.*?</section>')
STRIP = re.compile(r'(?s)<section class="pf" .*?</section>')
# the prop count is a hand-kept list's length, so the two sentences that print it go without the number
SAY = (("<p>{{PROP_N}} prop types across {{SPORT_N}} sports and esports. Pick one to see what is on its board.</p>",
        "<p>{{SPORT_N}} sports and esports. Pick one to see what is on its board.</p>"),
       ("<p>{{PROP_N}} prop types are on the boards. The Sports section lists", "<p>The Sports section lists"))


def flag_on(env=None):
    env = os.environ if env is None else env
    return (env.get(FLAG) or "1").strip().lower() not in ("0", "false", "off", "no")


def _mt(f):
    try:
        return f.stat().st_mtime
    except OSError:
        return None


def mtimes():
    return tuple(_mt(f) for f in (PARTS, *CSS, *JS))


def _min(f):
    return re.sub(r"\n\s*", "\n", re.sub(r"(?s)/\*.*?\*/", "", f.read_text(encoding="utf-8"))).strip()


def apply(text):
    """The page template with the new hero, strip and sheets, or the same text when anything is missing."""
    try:
        parts = dict(re.findall(r"(?s)<!--part:(\w+)-->(.*?)<!--/part:\1-->", PARTS.read_text(encoding="utf-8")))
        css, js = "\n".join(map(_min, CSS)), "\n".join(map(_min, JS))
    except OSError:
        return text
    swaps = [("</head>", f"<style>{css}</style></head>"), ("</body>", f"<script>{js}</script></body>"),
             ('data-v3-page="landing"', 'data-v3-page="landing"' + MARK), *SAY]
    if not (parts.get("hero") and parts.get("strip") and css and js) or "{{" in css + js:
        return text
    if any(text.count(a) != 1 for a, _b in swaps) or any(len(p.findall(text)) != 1 for p in (HERO, STRIP)):
        return text
    out = STRIP.sub(lambda _m: parts["strip"], HERO.sub(lambda _m: parts["hero"], text))
    for a, b in swaps:
        out = out.replace(a, b)
    return out
