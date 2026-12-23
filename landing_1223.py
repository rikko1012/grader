"""landing-1223 (owner 2026-12-23: "improve landing page"): one improvement round on / and /start. Structure, hero idea and look stay.

Two parts, both text swaps on landing_multi3's finished template (landing-multi3.html / .css / .js are not edited):

facts(text)   sentences that stopped being true. Every line on the board has a grade now (grade_every), so "never a letter grade", "Also on
              the board" and the question about the boards without letters go. Printed whenever that is so, with no switch of its own:
              SCOUT_GRADE_EVERY=0 brings the careful sentences back together with the boards they describe.
apply(text)   what helps a visitor decide: the free tour (/tour) one tap from the hero, its phone and the last button; the weekly price
              beside the monthly one; reviews and plans up from the end of the page to right after the first look; a button inside each
              plan card; what happens after paying; the ad's utm tags carried on to the checkout; tighter spacing.

SCOUT_LANDING_1223: on unless "0". "0" = the page without apply(), and /start without its new pieces (start_v2 reads the same switch).
A piece that is not where it is expected leaves the whole page as it was: a visitor never gets half of it."""
import os
import re
from pathlib import Path

ROOT = Path(__file__).resolve().parent
V3 = ROOT / "web" / "v3"
FLAG = "SCOUT_LANDING_1223"
PARTS, CSS, JS = V3 / "landing-1223.html", V3 / "landing-1223.css", V3 / "landing-1223.js"
MARK = ' data-l23="1"'
TOUR = "/tour"
STORE_NOTE = "Rating and count are for the whole 1Time Esports store on Whop, read {}."

# ---------------------------------------------------------------------------------------------------------- what stopped being true

_A = lambda n: rf'(?s)(<div class="ap" id="a{n}"><p>).*?(</p></div>)'          # noqa: E731
FACTS = (
    (r'(<meta name="description" content=")[^"]*(">)',
     "{{SPORT_LEAD}}: player props from {{APP_N}} pick’em apps on one board, every line with a side, a chance and a grade."),
    (r'(aria-controls="a1">)[^<]*(<i)', "Which sports are covered?"),
    (_A(1), "{{SPORT_LONG}}. Lines come from {{APP_N}} pick’em apps<!--if:BOOKS-->, with sportsbook prices beside the props those books post"
            "<!--/if:BOOKS-->. {{COVER}}"),
    (_A(2), "All of them. Every line on the board carries a side, a model estimate and a letter grade or Lean. "
            "The Sports section lists the props on each board."),
    (_A(6), "The model has a side, but its estimate falls short of a letter. D means the app offers only one side and the model thinks "
            "that side is less likely than not. Either way you still see the side, the chance and the reasons."),
    (_A(12), "Pick a build, the app and how many picks you want. Auto-build reads that app’s current lines, keeps the graded picks that "
             "fit, and drafts slips for you to review. Each pick is rechecked before a slip opens. You place the entry yourself in the app."),
    (r'(<p class="sp-note">).*?(</p>)', "Not every app posts every sport, and boards follow each sport’s season. Props vary by day."),
)
Q11 = re.compile(r'(?s)\s*<!--if:NEW--><div class="ai"><h3><button type="button" id="q11".*?<!--/if:NEW-->')


def facts(text):
    """The template with those sentences put right, or the same text when one of them is not there exactly once."""
    out = text
    for pat, said in FACTS:
        out, n = re.subn(pat, lambda m, s=said: m.group(1) + s + m.group(2), out)
        if n != 1:
            return text
    out, n = Q11.subn("", out)
    return out if n == 1 else text


# ------------------------------------------------------------------------------------------------------------------ the round itself

def flag_on(env=None):
    env = os.environ if env is None else env
    return (env.get(FLAG) or "1").strip().lower() not in ("0", "false", "off", "no")


def mtimes():
    out = ()
    for f in (PARTS, CSS, JS):
        try:
            out += (f.stat().st_mtime,)
        except OSError:
            out += (None,)
    return out


def rating_html(esc, whop, tail):
    """The reviews section's own rating: the number large, whose rating it is under it."""
    avg, n, day = (esc(x) for x in whop)
    return (f'<p class="rv-big"><b>{avg}</b><span class="dot"> · </span><span>{n} reviews on Whop</span></p>'
            f'<p class="rv-src">{STORE_NOTE.format(day)} {tail}</p>')


def _min(f):
    return re.sub(r"\n\s*", "\n", re.sub(r"(?s)/\*.*?\*/", "", f.read_text(encoding="utf-8"))).strip()


def _cut(text, pat):
    """(the text without the one block, the block); a block that is not there exactly once raises."""
    hits = re.findall(pat, text)
    if len(hits) != 1:
        raise ValueError("landing-1223: not one " + pat[:40])
    return text.replace(hits[0], "", 1), hits[0]


def _put(text, old, new):
    if text.count(old) != 1:
        raise ValueError("landing-1223: not one " + old[:60])
    return text.replace(old, new)


def apply(text, every=True):
    """The home-hero page with this round's pieces, or the same text when it is not that page or a piece is missing."""
    try:
        p = dict(re.findall(r"(?s)<!--part:(\w+)-->(.*?)<!--/part:\1-->", PARTS.read_text(encoding="utf-8")))
        css, js = _min(CSS), _min(JS)
        if "{{" in css + js or 'data-hh="1"' not in text:
            return text
        t = _put(text, 'data-hh="1"', 'data-hh="1"' + MARK)
        t = _put(t, "</head>", f"<style>{css}</style></head>")
        t = _put(t, "</body>", f"<script>{js}</script></body>")
        # the hero: the price on the button, the weekly price beside it, the tour under it and behind the phone
        t, _old = _cut(t, r'(?s)<div class="act" id="hero-cta">.*?</div>\n<p class="micro">.*?</p>\n')
        t = _put(t, '<p id="signin-error"', p["cta"] + '\n<p id="signin-error"')
        t = _put(t, '<i class="ph-shine" aria-hidden="true"></i>\n</div>\n</div>', '<i class="ph-shine" aria-hidden="true"></i>\n</div>\n' + p["open"] + "</div>")
        # the strip's third cell
        if every:
            t, _old = _cut(t, r"<li><b>1</b><em>graded board</em>.*?</li>")
            t = _put(t, "side by side</small></li>\n</ul>", "side by side</small></li><li><b>Every</b><em>line has a grade</em><small>A letter or Lean, with its chance beside it</small></li>\n</ul>")
        # reviews and plans right after the first look
        t, rv = _cut(t, r"(?s)<!--if:RVCARDS-->.*?<!--/if:RVCARDS-->\n*")
        rv, bar = _cut(rv, r'(?s)<div class="rv-m">.*?</div></div>(?=\{\{WHOP_SRC\}\})')
        rv = _put(rv, "</div></section>", '</div><div class="wrap rv-f">' + bar + "</div></section>")
        t = _put(t, "<!--if:BOARD-->", rv + "<!--if:BOARD-->")
        t, plan = _cut(t, r'(?s)<section class="sec pricing" id="pricing".*?</section>\n*')
        plan = _put(plan, '<!--if:PLANS--><div class="plans" id="plans">', p["steps"] + '\n<!--if:PLANS--><div class="plans" id="plans">')
        t = _put(t, "<!--/if:BOARD-->\n", "<!--/if:BOARD-->\n\n" + plan)
        t = _put(t, '<a href="#pricing">Pricing</a>', "")
        t = _put(t, '<a href="#board">Board</a>', '<a href="#board">Board</a><a href="#pricing">Pricing</a>')
        # the last button and the join bar
        t, _old = _cut(t, r'(?s)<div class="fin-act">.*?</div>')
        t = re.sub(r'(?s)(<div class="fin-copy">.*?</div>)', lambda m: m.group(1) + "\n    " + p["last"], t, count=1)
        t, _old = _cut(t, r'(?s)<div class="dock" id="dock">.*?</p></div>\n</div>')
        return _put(t, "</footer>\n", "</footer>\n" + p["dock"])
    except (OSError, KeyError, ValueError):
        return text
