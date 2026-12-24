"""landing-1223 (owner 2026-12-23: "improve landing page"): one improvement round on / and /start. Structure, hero idea and look stay.

Two parts, both text swaps on landing_multi3's finished template (landing-multi3.html / .css / .js are not edited):

facts(text)   sentences that stopped being true. Every prop on the board has a grade now (grade_every; std-1), so "never a letter grade", "Also on
              the board" and the question about the boards without letters go. Printed whenever that is so, with no switch of its own:
              SCOUT_GRADE_EVERY=0 brings the careful sentences back together with the boards they describe.
apply(text)   what helps a visitor decide: the free tour (/tour) one tap from the hero, its phone and the last button; the weekly price
              beside the monthly one; reviews and plans up from the end of the page to right after the first look; a button inside each
              plan card; what happens after paying; the ad's utm tags carried on to the checkout; tighter spacing.

examples(doc) the saved examples of the home page as they may stand in our own words: no app, sportsbook, player or team is named (the
              recording and the captures show the real board as it is), and no slip holds a pick Auto-build no longer takes.

SCOUT_LANDING_1223: on unless "0". "0" = the page without apply() and examples(), and /start without its new pieces (start_v2 reads the
same switch). SCOUT_LANDING_NAMES=1 = the round with the names back in the examples, nothing else changes.
A piece that is not where it is expected leaves the whole page as it was: a visitor never gets half of it."""
import json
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
     "{{SPORT_LEAD}}: player props from {{APP_N}} pick’em apps on one board, every prop with a side, a chance and a grade."),
    (r'(aria-controls="a1">)[^<]*(<i)', "Which sports are covered?"),
    (_A(1), "{{SPORT_LONG}}. Lines come from {{APP_N}} pick’em apps<!--if:BOOKS-->, with sportsbook prices beside the props those books post"
            "<!--/if:BOOKS-->. {{COVER}}"),
    (_A(2), "All of them. Every prop on the board carries a side, a model estimate and a letter grade or Lean. "
            "The Sports section lists the main props on each board."),
    (_A(5), "From our own projection, sportsbook prices with the fees taken out, past results or what the line pays. The card says which ones "
            "a line uses. Together they give the chance of that side at the exact line, and the letter sums it up. It is a chance, not a promise."),
    (_A(6), "The model has a side, but its estimate falls short of a letter. D means the app offers only one side and the model thinks "
            "that side is less likely than not. Either way you still see the side, the chance and the reasons."),
    (_A(12), "Pick a build, the app and how many picks you want. Auto-build reads that app’s current lines, keeps the graded picks that "
             "fit, and drafts slips for you to review. Each pick is rechecked before a slip opens. You place the entry yourself in the app."),
    (r'(<span>)Every factor behind the grade(</span>)', "What the grade is based on"),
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


# ------------------------------------------------------------------------------------------------- the saved examples, in our own words

NAMES = "SCOUT_LANDING_NAMES"
SOON = ROOT / "web" / "tour" / "day.json"                    # the same morning's Starting soon slip without CS2 kills: the tour shows it too
HELD = (("cs2", "Kills"),)                                   # Auto-build takes no CS2 kills since Dec 18 (letter_containment.SEL_STATS)
APP, BOOK = "Pick’em app", "Sportsbook"
FITS = "fit this build"                                      # under the second counter: every line read has a grade, these also fit the build's rules
APPS = ("prizepicks", "underdog", "sleeper", "splash", "hotstreak", "dabble", "epick")
NOBODY = "any pick’em app, sportsbook, league or team"       # the footer's "Not affiliated with"
POS = {"PG": "Point guard", "SG": "Shooting guard", "SF": "Small forward", "PF": "Power forward", "C": "Center", "QB": "Quarterback",
       "RB": "Running back", "FB": "Fullback", "WR": "Wide receiver", "TE": "Tight end"}
CS2_MARK = {"IGL": "IGL", "AWPer": "AWP", "Rifler": "RF", "Star rifler": "SR", "Entry": "EN", "Support": "SP", "Lurker": "LK"}
SPORT = {"nba": "NBA", "nfl": "NFL", "cs2": "CS2"}
GAME = {"nba": "One NBA game", "nfl": "One NFL game", "cs2": "One CS2 match"}
# the two builds with no slip to show: (what they are, three steps, the closing line)
SHOWS = {
    "corr": ("Picks that move together", (("Pick an app", "Auto-build reads the lines that app has now."),
                                          ("It looks inside each game", "Picks that tend to rise or fall together go on one slip."),
                                          ("Read why", "Every slip says why its picks go together."))),
    "game": ("One game, your choice", (("Choose a game", "Any game on that app’s board."),
                                       ("Auto-build reads its lines", "It keeps the graded picks of that game and nothing else."),
                                       ("Review the slips", "Open the ones you like. Every pick is rechecked first."))),
}


def names_on(env=None):
    env = os.environ if env is None else env
    return (env.get(NAMES) or "0").strip().lower() in ("1", "true", "on", "yes")


def _who(r):
    """(what stands where the name stood, the mark in the circle): the position or role the board prints for that player."""
    role, sp = (r.get("role") or "").strip(), SPORT[r["sport"]]
    if role in POS:
        return POS[role], role
    return (role, CS2_MARK.get(role.split(" · ")[0], sp)) if role else (f"{sp} player", sp)


def _lines(r):
    """The row's lines with the kind of source in place of its name; sources with the same number (and the same move) stand together."""
    out = []
    for x in sorted(r.get("lines") or [], key=lambda x: x["app"] != r["app"]):           # the row's own app first: it gives the row its label
        kind = APP if x["app"] in APPS else BOOK
        same = next((o for o in out if (o["label"], o["line"], o.get("from")) == (kind, x["line"], x.get("from"))), None)
        if same:
            same["n"] += 1
        else:
            out.append({**x, "label": kind, "n": 1})
    for o in out:
        word = "App" if o["label"] == APP else "Book"
        o["short"] = word if o["n"] == 1 else f"{o['n']} {word.lower()}s"
    return sorted(out, key=lambda o: o["label"] != APP)


def _row(r):
    name, mark = _who(r)
    home = r["match"].split(" at ")[-1] if " at " in r["match"] else ""
    return {**r, "name": name, "mark": mark, "role": "", "lines": _lines(r),
            "team": f"{SPORT[r['sport']]} player" if not home else "Home team" if r["team"] == home else "Away team"}


def _card(r):
    name, mark = _who(r)
    at_home = " at " in r["match"] and r["match"].split(" at ")[-1] == r["team"]
    own, other = (("Home", "Away") if at_home else ("Away", "Home")) if " at " in r["match"] else ("Team 1", "Team 2")
    out = {**r, "name": name, "mark": mark, "role": "", "sub": f"{own} team" if " at " in r["match"] else own, "vs": "This player", "team": own,
           "opp": other, "match": GAME[r["sport"]].replace("One", "one"), "moved": f"{r['stat']} on one pick’em app",
           "lines": [{**x, "label": APP if x["app"] in APPS else BOOK, "short": "App" if x["app"] in APPS else "Book"} for x in r["lines"]]}
    if r.get("odds"):
        out["odds"] = {"teams": [own if t == r["team"] else other for t in r["odds"]["teams"]], "prices": r["odds"]["prices"]}
    if r.get("duo"):
        out["duo"] = {**r["duo"], "team": own, "rivals": [{**v, "name": f"Player {i}", "team": other} for i, v in enumerate(r["duo"]["rivals"], 1)]}
    return out


def _slip(b):
    if not b.get("legs"):
        return b
    who, legs = [_who(x) for x in b["legs"]], []
    said, games = [name for name, _mark in who], list(dict.fromkeys(x["match"] for x in b["legs"]))
    for x, (name, mark) in zip(b["legs"], who):
        if said.count(name) > 1:                                        # two picks under one label are two players: the slip says of which game
            name += f", {'match' if x['sport'] == 'cs2' else 'game'} {games.index(x['match']) + 1}"
        legs.append({**x, "name": name, "mark": mark, "team": ""})
    return {**b, "legs": legs, "on": "one app", **({"pick": " ".join(b["pick"].split()[-3:])} if "anchor" in b else {})}


def examples(doc):
    """The page's saved examples as this round prints them. Every number, side, chance and grade stays exactly as it was saved."""
    held = lambda b: any((x["sport"], x["stat"]) in HELD for x in b.get("legs") or [])          # noqa: E731
    builds = []
    for b in doc["builds"]:
        if held(b):
            try:
                b = {**b, **json.loads(SOON.read_text(encoding="utf-8"))["soon"]} if b["id"] == "soon" else {"id": b["id"], "shows": SHOWS[b["id"]]}
            except (OSError, KeyError, ValueError):
                continue                                                                        # nothing true to show: the build is left out
        builds.append({**b, "fits": FITS})
    builds.sort(key=lambda b: b["id"] != "top")                                                 # a real slip is open first
    doc = {**doc, "builds": builds}
    if names_on():
        return doc
    return {**doc, "sets": {s: {**st, "match": GAME[s], "rows": [_row(r) for r in st["rows"]]} for s, st in doc["sets"].items()},
            "cards": {s: _card(r) for s, r in doc["cards"].items()}, "builds": [_slip(b) for b in builds]}


# ------------------------------------------------------------------------------------------------------------------ the round itself

def flag_on(env=None):
    env = os.environ if env is None else env
    return (env.get(FLAG) or "1").strip().lower() not in ("0", "false", "off", "no")


def mtimes():
    out = ()
    for f in (PARTS, CSS, JS, SOON):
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


HEADS = ((">One tap. A whole slip.</h2>", ">Auto-build drafts the slip for you.</h2>"),
         (">Tap a player. See&nbsp;the&nbsp;whole&nbsp;case.</h2>", ">See why a line got its grade.</h2>"),
         (">Your sports. One membership.</h2>", ">See what each board covers.</h2>"),
         (">Questions, answered.</h2>", ">Before you join.</h2>"),
         ("two players whose kills both tend to drop", "two players whose headshots both tend to drop"))      # Auto-build takes no CS2 kills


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
            t = _put(t, "side by side</small></li>\n</ul>", "side by side</small></li><li><b>Every</b><em>prop has a grade</em><small>A letter or Lean, with its chance beside it</small></li>\n</ul>")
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
        # headings that say what the section shows
        for old, said in HEADS:
            t = _put(t, old, said)
        # Auto-build opens on Top picks, so its button is the wide one
        t = t.replace("[data-b=corr]", "[data-b=top]")
        # the last button and the join bar
        t, _old = _cut(t, r'(?s)<div class="fin-act">.*?</div>')
        t = re.sub(r'(?s)(<div class="fin-copy">.*?</div>)', lambda m: m.group(1) + "\n    " + p["last"], t, count=1)
        t, _old = _cut(t, r'(?s)<div class="dock" id="dock">.*?</p></div>\n</div>')
        return _put(t, "</footer>\n", "</footer>\n" + p["dock"])
    except (OSError, KeyError, ValueError):
        return text
