"""The multi-sport landing, third pass (2026-12-17). SCOUT_LANDING_MULTI3 (on in the running server, server.DEFAULT_ON; Render "0",
a missing examples file or a failed build serves the 2026-12-12 page, landing_multi2.py, byte for byte). The earlier passes' modules,
templates, pictures and saved examples are untouched: this page has its own (web/v3/landing-multi3.*, web/landing/multi3-*.webp).

Rules (the earlier passes', kept):
- every sport, app, sportsbook, prop, count and plan on the page comes from the product's own lists through landing_multi /
  landing_multi2 (sports, props, copy, apps, books, dota_letters, shown) and plans: nothing is typed in twice;
- the saved examples (web/v3/landing-multi3.json) are member rows, cards and Auto-build slips answered on 2026-12-17, after the NFL
  projection fix of 2026-12-16. Each is dated and says lines move. Never a current line, an outcome, a size or a price to enter;
- a row or a price whose app or sportsbook is switched off is not printed;
- device pictures: the member app re-rendered by itself from its own saved answers; parts were removed, nothing was added. Each file
  is hash-pinned in tests/test_landing_multi3.py after being read at full size.
Display only: no board, feed or database read. The request path returns the bytes landing_v3.page() keeps."""
import json
import os
import re
from pathlib import Path

import landing_multi as lm
import landing_multi2 as m2
import home_hero
import landing_1223
import landing_craft
import plans

ROOT = Path(__file__).resolve().parent
TEMPLATE = ROOT / "web" / "v3" / "landing-multi3.html"
ASSETS = {"MULTI3_CSS": ROOT / "web" / "v3" / "landing-multi3.css", "MULTI3_JS": ROOT / "web" / "v3" / "landing-multi3.js"}
DATA = ROOT / "web" / "v3" / "landing-multi3.json"
FLAG = "SCOUT_LANDING_MULTI3"
MOVES = m2.MOVES
CHANCE = "A model estimate is a chance, not a promise."
_CACHE = {}
_num, _side, _grade, _gcls, _list = lm._num, lm._side, lm._grade, lm._gcls, lm._list
_name, _tone, _initials, _app = m2._name, m2._tone, m2._initials, m2._app

# The one-tap builds, as the member's Auto-build page prints them (web/upgrade-hub.js BM_NAME / bmText / BM_ICON and upgrade.css .bm-b;
# tied to those files by tests/test_landing_multi3.py): id -> (name, the app's own line, colour, icon).
BUILDS = {
    "corr": ("Correlated", "Same-game picks that tend to go together.", "#8ea2ff", '<circle cx="8" cy="12" r="4.5"/><circle cx="16" cy="12" r="4.5"/>'),
    "top": ("Top picks", "Grader’s top-ranked picks for your settings.", "#3ccf91", '<path d="M4 19V11M10 19V5M16 19v-6M4 19h16"/>'),
    "game": ("One game", "Every pick from one game you choose.", "#ff7a59", '<rect x="4" y="5" width="16" height="14" rx="3"/><path d="M12 5v14"/>'),
    "around": ("Build around a pick", "Choose one pick. Every slip includes it.", "#f0559a", '<circle cx="12" cy="12" r="2.5"/><path d="M12 3v4M12 17v4M3 12h4M17 12h4"/>'),
    "soon": ("Starting soon", "Only games starting in the next few hours.", "#2bb3e0", '<circle cx="12" cy="12" r="8"/><path d="M12 7.5V12l3 2"/>'),
    "watch": ("My watchlist", "Only players you have starred.", "#8f7bff", '<path d="M12 4l2.5 5 5.5.8-4 3.9.9 5.5-4.9-2.6-4.9 2.6.9-5.5-4-3.9 5.5-.8z"/>'),
    "mixed": ("Mixed sports", "Two or more sports on every slip. PrizePicks.", "#1fc7b6", '<path d="M4 7h4l8 10h4M4 17h4l8-10h4"/>'),
}
LINKED = "Linked picks tend to hit together and miss together."          # the app's own words (upgrade-hub.js .bm-tip)
APP_SETS = "The app sets the payout for same-game picks."                # the app's own words (slip_modes.PAYOUT_NOTE)


def flag_on():
    return lm._flag(FLAG)


# home-proof-1222 (owner 2026-12-22: "We have more than 630 member reviews"): the hero's rating line and the reviews section's head
# print the 1Time Esports store's rating on Whop (seo.WHOP_RATING: one dated constant, the one /start reads) instead of leading with the
# count of reviews left on this site. Two sources, never added or blended: the Whop figure always prints as "reviews on
# Whop", and the page that prints it always carries the day it was read (the reviews section's line, or the footer's when the page
# has no reviews section); the cards stay this site's own reviews and say so; with the proof on, the site's count and average are not printed
# beside it (they are on /reviews). JSON-LD carries no rating either way (a structured rating must be of reviews shown on the page).
# Source: the whole Whop store, account biz_DUcXFafFOEEKqo (1Time Esports), average rating and published review count, read through
# the Whop connector 2026-12-22: 4.83 and 740, as the constant says (owner, same day: "We clearly had 740 reviews"). The one product
# the Join buttons sell (prod_lrOIT837iGaIE) has 670 of them, so the sentence says the rating is the store's and never calls the
# 740 membership reviews. To refresh: read those two fields and change all three parts of seo.WHOP_RATING together.
# Never the "700+" of the Whop description. SCOUT_HOME_WHOP_PROOF=0 (default on, no server.py entry)
# or seo.WHOP_RATING = None: the page of before, byte for byte (tests/test_home_proof_1222.py).
PROOF_FLAG = "SCOUT_HOME_WHOP_PROOF"
PROOF_FOR = "The Whop rating covers the whole 1Time Esports store, which includes Prop Grader."
PROOF_SITE = "The reviews below were left on this site by paying members."
PROOF_ID = "rating-source"                                  # the footer line, on a page with no reviews section
_ARROW = '<svg viewBox="0 0 16 16" aria-hidden="true"><path d="M6 3.5L10.5 8 6 12.5"/></svg>'


def whop_proof(env=None):
    """(average, reviews, day read) from seo.WHOP_RATING, or None: the switch is "0", or the constant is not three plain texts."""
    env = os.environ if env is None else env
    if (env.get(PROOF_FLAG) or "1").strip().lower() in ("0", "false", "off", "no"):
        return None
    try:
        import seo
        w = seo.WHOP_RATING
    except Exception:
        return None
    if isinstance(w, tuple) and len(w) == 3 and all(isinstance(x, str) and x.strip() for x in w):
        return w
    return None


def proof_html(esc, whop, cards):
    """(hero line, reviews-section line, footer line). The figure never prints without the day it was read and whose rating it is:
    that sentence is the reviews section's line when the page has review cards, else the footer's (a page built before the reviews
    are read, a site with no featured review, the reviews page off), and the hero line opens whichever one the page has. The hero
    line says "reviews on Whop" in the text a visitor sees, not only in the sentence read aloud; under
    360 px it breaks before "on Whop": two lines inside the same 44 px."""
    avg, n, day = (esc(x) for x in whop)
    said = f"{n} reviews on Whop"
    inner = (f'<span class="star" aria-hidden="true">★</span><span class="sr-only">Rated {avg} out of 5 from {said}</span>'
             f'<span class="pw-t" aria-hidden="true"><span><b>{avg}</b> · {n} reviews</span> <span>on Whop</span></span>')
    pill = f'<a class="pill pill-w" href="#{"members" if cards else PROOF_ID}">{inner}{_ARROW}</a>'
    line = f'<span class="star" aria-hidden="true">★</span> <b>{avg}</b> out of 5 from {said}, read {day}. {PROOF_FOR}'
    if cards:
        return pill, f'<p class="rv-src">{line} {PROOF_SITE}</p>', ""
    return pill, "", f'<p class="foot-src" id="{PROOF_ID}">{line}</p>'


def data():
    mt = lm._mt(DATA)
    hit = _CACHE.get("data")
    if hit and hit[0] == mt:
        return hit[1]
    try:
        doc = json.loads(DATA.read_text(encoding="utf-8")) if mt is not None else None
    except Exception:
        doc = None
    _CACHE["data"] = (mt, doc)
    return doc


def ready():
    if not flag_on():
        return False
    doc = data()
    return bool(isinstance(doc, dict) and doc.get("sets") and doc.get("cards") and doc.get("builds") and (doc.get("screens") or {}).get("date"))


# The web plan includes 1Time plays. Apple sells access to the Grader separately.
# Keep the Web checkout and Sign in intact. SCOUT_LAUNCH_OFF=store restores the
# original landing HTML, including its original structured FAQ, in one request.
STORE_URL = "https://apps.apple.com/us/app/prop-grader/id6849933534"
_APP = f'<a class="appst" href="{STORE_URL}" target="_blank" rel="noopener">%s</a>'
_STORE_META = '<meta name="apple-itunes-app" content="app-id=6849933534">'
_STORE_SIGN = '<a class="tl" href="/auth/login">Sign in</a>'
_STORE_PHONE = "Prop Grader runs in your browser on phone and desktop. There is nothing to install."
_STORE_FAQ = ("Prop Grader runs in your browser and on iPhone. Download it from the " + _APP % "App Store" +
              ". Already a member? Sign in with your existing account. Apple subscriptions include Prop Grader. "
              "The plans on this page also include 1Time Esports plays.")
STORE = (("Runs in your browser, nothing to install", "Use your membership on the web and on iPhone"),
         ("Every plan opens every sport, app and tool, plus", "Every web plan includes Prop Grader on iPhone and desktop, plus"),
         ("Yes. Membership includes 1Time’s", "Yes. Web membership includes 1Time’s"),
         ("Every plan opens the same Grader and renews", "Each web plan opens the same Grader and renews"),
         (_STORE_PHONE, _STORE_FAQ),
         ('<nav aria-label="Footer">', '<nav aria-label="Footer">' + _APP % "iPhone app"),
         ('<meta charset="utf-8">', '<meta charset="utf-8">' + _STORE_META))
_STORE_ASSETS = tuple(TEMPLATE.with_name(n) for n in ("iphone-download.css", "iphone-download.html", "app-store-us.svg", "iphone-qr.png"))


_SHARE_IMAGE = "/landing/iphone-1227.png"
_SHARE_ALT = "Prop Grader for iPhone. Every player prop. One graded board."


def _iphone_share(text):
    """Launch metadata belongs only to the public homepage with the App Store badge."""
    search = ("Compare player props from {{APP_N}} pick’em apps for {{SPORT_LEAD}}. "
              "See projections and grades on iPhone or the web.")
    share = ("Compare the same prop across apps, see the grade at each line and build a slip on iPhone or the web.")
    for name, value in (('name="description"', search), ('property="og:description"', share),
                        ('name="twitter:description"', share), ('property="og:image:alt"', _SHARE_ALT)):
        text = re.sub(r'(<meta ' + re.escape(name) + r' content=")[^"]*(">)',
                      lambda m: m[1] + value + m[2], text, count=1)
    text = text.replace('{{BASE}}/landing/og.png', '{{BASE}}' + _SHARE_IMAGE)
    return text.replace('<meta name="twitter:image"', f'<meta name="twitter:image:alt" content="{_SHARE_ALT}"><meta name="twitter:image"', 1)


def _ios_header(centred):
    """Self-contained header. No new requests, external QR service, or client script."""
    from base64 import b64encode
    css, snippet, badge, qr = _STORE_ASSETS
    try:
        rules = css.read_text("utf-8").strip()
        if not centred:                    # the previous hero keeps Join visible at every scroll position
            rules = "\n".join(line for line in rules.splitlines() if ".hero-past" not in line)
        bar = snippet.read_text("utf-8").strip().replace("{{STORE}}", STORE_URL)
        for token, asset in (("{{BADGE}}", badge), ("{{QR}}", qr)):
            bar = bar.replace(token, b64encode(asset.read_bytes()).decode("ascii"))
        return bar, rules
    except OSError:
        # A partial asset rollout must never break Sign in or the checkout.
        return _APP % "iPhone app", ".nav-cta .appst{display:inline-flex;align-items:center;min-height:44px}"


def store_on():
    import ui_v3
    return "store" in ui_v3.launch_parts().split()


def mtimes():                                                           # also part of the key landing_v3.page() keeps its page under
    return ("multi3", lm._mt(TEMPLATE)) + tuple(lm._mt(f) for f in ASSETS.values()) + (lm._mt(DATA),) + home_hero.mtimes() + landing_1223.mtimes() + (landing_craft.flag_on(),) + landing_craft.mtimes() + (("store", *(lm._mt(f) for f in _STORE_ASSETS)) if store_on() else ())


# ------------------------------------------------------------------------------------------------------------------ pieces

def _cap(date, tail=""):
    return f"Saved {date}. {MOVES}" + (f" {tail}" if tail else "")


def _sd(side):
    return f'<span class="sd {side}"><i aria-hidden="true">{"▲" if side == "over" else "▼"}</i>{_side(side)}</span>'


def _g(g, side):
    return f'<i class="gr {_gcls(g)}">{_grade(g, side)}</i>'


def _av(esc, r):
    return f'<i class="av" aria-hidden="true">{esc(r.get("mark") or _initials(r["name"]))}</i>'


def _cells(r):
    out = ""
    for k, lab in (("l5", "L5"), ("l10", "L10"), ("l20", "L20"), ("h2h", "H2H"), ("szn", "SZN")):
        h = (r.get("hist") or {}).get(k) or {}
        if h.get("n"):
            v = h[r["side"]]
            out += f'<span><em>{lab}</em><b class="{_tone(v, h["n"])}">{v}</b><small>/{h["n"]}</small></span>'
        else:
            out += f'<span><em>{lab}</em><small>–</small></span>'
    return out


def board(esc, doc, sp, best=False):
    """(tabs, panels): the saved rows of one game per sport, laid out as the member board is. NBA is the open tab; on a phone each
    panel opens with three rows and a button shows the rest (script only: without script every row is there). best: the
    highest chance first."""
    sets = doc.get("sets") or {}
    keys = [s for s in ("nba", "nfl", "cs2") if s in sets and s in sp and sets[s].get("rows")]
    tabs, panels = "", ""
    for i, s in enumerate(keys):
        st, rows = sets[s], ""
        if best:
            st = {**st, "rows": sorted(st["rows"], key=lambda r: -float(r["p"]))}
        tabs += (f'<button type="button" role="tab" id="bd-t-{s}" aria-controls="bd-p-{s}" aria-selected="{"false" if i else "true"}"{" tabindex=-1" if i else ""} data-sp="{s}">{esc(m2.LABEL[s])}</button>')
        for j, r in enumerate(st["rows"]):
            apps = ""
            for x in r.get("lines") or []:
                mv = f'<s>{esc(_num(x["from"]))}</s>' if x.get("from") is not None else ""
                apps += f'<span title="{esc(x["label"])}"{" class=df" if x["line"] != r["line"] else ""}><i>{esc(x.get("short") or m2.SHORT.get(x["app"], x["label"][:2].upper()))}</i>{mv}{esc(_num(x["line"]))}</span>'
            rows += (f'<li class="rw{" xtra" if j > 2 else ""}"><div class="rw-who">{_av(esc, r)}<p><b>{esc(r["name"])}</b><small>{f"<em>{esc(r["role"])}</em>" if r.get("role") else ""}{esc(r["team"])}</small></p></div>'
                     f'<p class="rw-mk"><b>{esc(r["stat"])}</b><small>{esc(r["per"])}</small></p>'
                     f'<p class="rw-ln"><b>{esc(_num(r["line"]))}</b><small>{esc(_app(r))}</small></p><p class="rw-pj"><em>Proj.</em><b>{esc(_num(r["proj"]))}</b></p>'
                     f'<p class="rw-gr">{_sd(r["side"])}<b>{esc(r["p"])}%</b></p><p class="rw-lt">{_g(r["g"], r["side"])}</p>'
                     f'<p class="rw-hs" aria-label="Past games on the Grader’s side at this line">{_cells(r)}</p><p class="rw-ap" aria-label="Line by app">{apps}</p></li>')
        more = len(st["rows"]) - 3
        panels += (f'<div class="bd-p" role="tabpanel" id="bd-p-{s}" aria-labelledby="bd-t-{s}" data-sp="{s}" tabindex="0"{" hidden" if i else ""}>'
                   f'<p class="bd-g"><b>{esc(st["match"])}</b><span>Counts: past games on the Grader’s side at this line</span></p>'
                   '<div class="bd-h" aria-hidden="true"><span>Player</span><span>Prop</span><span>Line</span><span>Proj.</span><span>Grader</span><span></span><span class="h5"><i>L5</i><i>L10</i><i>L20</i><i>H2H</i><i>SZN</i></span><span>By app</span></div>'
                   f'<ul id="bd-r-{s}">{rows}</ul>'
                   + (f'<button type="button" class="bd-more" aria-expanded="false" aria-controls="bd-r-{s}" data-more="Show {more} more rows" data-less="Show fewer rows">Show {more} more rows</button>' if more > 0 else "") + "</div>")
    return tabs, panels


def builds(esc, doc, ap):
    """(buttons, panels) of the Auto-build section: every one-tap build in the app's order, Correlated open. Each panel is a slip
    Auto-build really drafted on the saved day; My watchlist depends on the visitor's own stars, so it explains itself instead."""
    on, label = {a for a, _l in ap}, dict(ap)
    btn, pan, n = "", "", 0
    for b in doc.get("builds") or []:
        if b["id"] not in BUILDS or (b.get("app") and b["app"] not in on):
            continue
        name, text, hue, icon = BUILDS[b["id"]]
        text = text.removesuffix(" PrizePicks.") if b.get("on") else text   # the round's slips name no app
        first = not n
        n += 1
        btn += (f'<button type="button" class="ab-b" data-b="{b["id"]}" style="--h:{hue}" aria-pressed="{"true" if first else "false"}" aria-controls="ab-p-{b["id"]}"><i aria-hidden="true"><svg viewBox="0 0 24 24">{icon}</svg></i>'
                f'<span><b>{esc(name)}</b><small>{esc(text)}</small></span></button>')
        head = f'<div class="ab-ph"><i aria-hidden="true"><svg viewBox="0 0 24 24">{icon}</svg></i><p><b>{esc(name)}</b><small>{{}}</small></p></div>'
        if b.get("shows"):                                                 # landing-1223: a build with no slip to show says what it does
            what, steps = b["shows"]
            body = (head.format(esc(what)) + '<ol class="ab-st">' + "".join(f"<li><b>{esc(a)}</b><span>{esc(c)}</span></li>" for a, c in steps)
                    + f'</ol><p class="ab-no">{LINKED + " " if b["id"] == "corr" else ""}{APP_SETS}</p>')
        elif not b.get("legs"):
            body = (head.format("Your own list of players")
                    + '<ol class="ab-st"><li><b>Star a player</b><span>Tap the star on any board row or player card.</span></li><li><b>Tap My watchlist</b><span>Auto-build looks only at the players you starred.</span></li>'
                      '<li><b>Review the slips</b><span>Open the ones you like. Every pick is rechecked first.</span></li></ol><p class="ab-no">No saved example here: this build is yours.</p>')
        else:
            legs = ""
            for j, x in enumerate(b["legs"]):
                tag = '<u>Your pick</u>' if b.get("anchor") == j else ""
                legs += (f'<li class="leg" data-sp="{x["sport"]}" style="--i:{j}">{_av(esc, x)}<p><b>{esc(x["name"])}{tag}</b><small>{_side(x["side"])} {esc(_num(x["line"]))} {esc(x["stat"])}</small>'
                         f'<small class="leg-m">{esc(m2.LABEL[x["sport"]])}{"" if x["per"] == "Full game" else " · " + esc(x["per"])}{" · " + esc(x["team"]) if x["team"] else ""}</small></p><span>{esc(x["p"])}%</span>{_g(x["g"], x["side"])}</li>')
            pairs = b.get("pairs") or []
            arcs = "".join(f'<i class="arc" data-k="{k}" style="--a:{p["a"]};--b:{p["b"]}"></i>' for k, p in enumerate(pairs))
            why = ("" if not pairs else '<div class="ab-why"><h4>Why these go together</h4><ul>' + "".join(
                f'<li data-k="{k}" data-a="{p["a"]}" data-b="{p["b"]}">{esc(p["text"])}</li>' for k, p in enumerate(pairs)) + f'</ul><p>{LINKED} {APP_SETS}</p></div>')
            sub = {"corr": b["legs"][0]["match"], "game": f'You chose {b.get("pick", "")}', "around": f'You chose {b.get("pick", "")}',
                   "soon": f'Games in the next {b.get("pick", "")}', "top": "Highest ranked for these settings",
                   "mixed": _list([m2.LABEL[s] for s in dict.fromkeys(x["sport"] for x in b["legs"])])}[b["id"]]
            body = (head.format(esc(sub))
                    + f'<ol class="ab-fn"><li><b data-n="{int(b["seen"])}">{int(b["seen"]):,}</b><span>lines read on {esc(b.get("on") or label[b["app"]])}</span></li><li><b data-n="{int(b["fit"])}">{int(b["fit"]):,}</b><span>{esc(b.get("fits") or "graded and eligible")}</span></li>'
                      f'<li><b data-n="{len(b["legs"])}">{len(b["legs"])}</b><span>picks on this slip</span></li></ol>'
                    + f'<div class="ab-lg{" lk" if pairs else ""}">{arcs}<ul>{legs}</ul></div>{why}')
        pan += f'<div class="ab-p" id="ab-p-{b["id"]}" role="group" aria-label="{esc(name)}: saved example" data-b="{b["id"]}" style="--h:{hue}"{"" if first else " hidden"}>{body}</div>'
    return btn, pan


def _odds(r, bk):
    """(player's team odds, opponent odds, source line) of the card's odds banner; the source is named only when the landing may."""
    o = r.get("odds") or {}
    t, p = o.get("teams") or [], o.get("prices") or []
    if len(t) != 2 or len(p) != 2 or (o.get("source") and o["source"] not in bk):
        return "", "", ""
    f = lambda v: f"+{v}" if v > 0 else f"−{abs(v)}"                                 # noqa: E731
    mine = 0 if t[0] == r["team"] else 1
    return f(p[mine]), f(p[1 - mine]), f'{o["source"]} odds' if o.get("source") else "Match odds"


def cards(esc, doc, sp, bk):
    """(tabs, panels) of the player-card section, laid out as the member card is. NBA and NFL: the Results tab with one bar a game.
    CS2: the Head-to-head tab against each of the five opponents, the same role first."""
    tabs, panels, names = "", "", [b for _a, b in bk]
    keys = [s for s in ("nba", "nfl", "cs2") if s in (doc.get("cards") or {}) and s in sp]
    for i, s in enumerate(keys):
        r = doc["cards"][s]
        over, line = r["side"] == "over", float(r["line"])
        opp = r["opp"] or next(t for t in re.split(r" (?:at|vs) ", r["match"]) if t != r["team"])
        a, b, src = _odds(r, names)
        tabs += (f'<button type="button" role="tab" id="cd-t-{s}" aria-controls="cd-p-{s}" aria-selected="{"false" if i else "true"}"{" tabindex=-1" if i else ""} data-sp="{s}">{esc(m2.LABEL[s])}</button>')
        lo, hi = sorted((line, float(r["proj"])))
        pad = (hi - lo) * 0.9 or 1
        pos = lambda v: f"{(v - lo + pad) / (hi - lo + 2 * pad) * 100:.1f}"          # noqa: E731
        top = (f'<div class="cd-top">{_av(esc, r)}<p><b>{esc(r["name"])}</b><small>{esc(r.get("sub") or ", ".join(x for x in (r.get("role"), r["team"]) if x))}</small></p><span class="cd-sp">{esc(m2.LABEL[s])}</span></div>'
               f'<div class="cd-od"><p><b>{esc(r["team"])}</b>{f"<em>{a}</em>" if a else ""}</p><small>{esc(src) or "vs"}</small><p>{f"<em>{b}</em>" if b else ""}<b>{esc(opp)}</b></p></div>')
        est = (f'<div class="cd-est"><div><small>{_side(r["side"])} {esc(_num(line))} {esc(r["stat"])}</small><b><span data-c="{r["p"]}">{r["p"]}</span>%</b><small>model estimate · {esc(_app(r))}</small></div>'
               f'<div class="cd-tr" role="img" aria-label="Projection {esc(_num(r["proj"]))} against the line {esc(_num(line))}"><i class="ln" style="left:{pos(line)}%"><u>Line {esc(_num(line))}</u></i><i class="pj" style="left:{pos(float(r["proj"]))}%"><u>Projection {esc(_num(r["proj"]))}</u></i></div>{_g(r["g"], r["side"])}</div>')
        if r.get("games"):
            g = r["games"]
            mx = max([v for _d, v in g] + [line]) or 1
            bars = "".join(f'<li class="{"pu" if v == line else "on" if (v > line) == over else "off"}" style="--v:{max(0.02, v / mx):.3f};--i:{j}"><b>{esc(_num(v))}</b><i></i><small>{esc(d)}</small></li>' for j, (d, v) in enumerate(g))
            w = ""
            for k, n in (("l5", 5), ("l10", 10), ("l20", 20)):
                h = r["hist"][k]
                w += f'<button type="button" aria-pressed="{"true" if n == 10 else "false"}" data-w="{n}" data-say="{h[r["side"]]} of {h["n"]}">L{n}</button>'
            say = f'{r["hist"]["l10"][r["side"]]} of {r["hist"]["l10"]["n"]}'
            body = (f'<div class="cd-rh"><p>{_side(r["side"])} {esc(_num(line))} in <b class="cd-say">{say}</b></p><div class="cd-ws" role="group" aria-label="Games counted">{w}</div></div>'
                    f'<ol class="cd-bars" data-w="10" style="--ly:{line / mx:.3f}" aria-label="Past games against this line, oldest first">{bars}</ol>'
                    f'<p class="cd-lg"><i class="on"></i>{_side(r["side"])}<i class="off"></i>{"Under" if over else "Over"}<span>dashed line = {esc(_num(line))}</span></p>')
        else:
            d, chips, bl = r["duo"], "", ""
            for j, v in enumerate(d["rivals"]):
                chips += f'<button type="button" aria-pressed="{"false" if j else "true"}" aria-controls="cd-v-{j}" data-v="{j}"><b>{esc(v["name"])}</b><small>{esc(v["role"])}</small></button>'
                same = m2_role(d["role"]) & m2_role(v["role"])
                rows = ""
                for lab, x, y in v["stats"]:
                    m = max(x, y) or 1
                    pc = "%" if lab == "Opening wins" else ""
                    rows += f'<li><b>{esc(x)}{pc}</b><span>{esc(lab)}</span><b>{esc(y)}{pc}</b><i style="--x:{x / m:.3f};--y:{y / m:.3f}" aria-hidden="true"><u></u><u></u></i></li>'
                met = (f'When they met: {v["metk"][0]} and {v["metk"][1]} kills per map over {v["met"]} maps.' if v.get("metk") else "No maps against each other in the last 365 days.")
                bl += (f'<div class="vs" id="cd-v-{j}"{" hidden" if j else ""}><div class="vs-h"><p><small>{esc(d["team"])}</small><b>{esc(r.get("vs") or r["name"])}</b><em>{esc(d["role"])}</em></p>'
                       f'<p class="vs-m"><small>{esc(sorted(same)[0]) + " matchup" if same else "Head-to-head"}</small><b><span>{v["won"]}</span> : <span>{v["met"] - v["won"]}</span></b><small>Map wins, 365 days</small></p>'
                       f'<p><small>{esc(v["team"])}</small><b>{esc(v["name"])}</b><em>{esc(v["role"])}</em></p></div><ul>{rows}</ul><p class="vs-w">{esc(met)} Bars: last {d["days"]} days, all opponents.</p></div>')
            body = f'<div class="cd-rh"><p>Choose the opponent</p></div><div class="vs-c" role="group" aria-label="Opponents">{chips}</div>{bl}'
        panels += (f'<div class="cd" role="tabpanel" id="cd-p-{s}" aria-labelledby="cd-t-{s}" data-sp="{s}" tabindex="0"{" hidden" if i else ""}>{top}{est}<div class="cd-b">{body}</div></div>')
    return tabs, panels


def m2_role(label):
    """The roles in a CS2 role label ('IGL · Support'), as the member's matchup compares them (web/v3/duos.js roles)."""
    s = str(label or "").lower()
    return {n for n, pat in (("IGL", r"\bigl\b"), ("Star", r"\bstar\b"), ("Lurker", "lurk"), ("AWPer", "awp"), ("Entry", "entry|opener"), ("Support", "support"), ("Rifler", "rifl")) if re.search(pat, s)}


def gap(esc, doc):
    """The lines section: one saved prop whose apps list different numbers and whose line moved. {} = no such row left."""
    r = (doc.get("cards") or {}).get("nfl") or {}
    ls = r.get("lines") or []
    vals = sorted({x["line"] for x in ls})
    two = [x for x in ls if x["app"] in ("prizepicks", "underdog") and x.get("side")]
    if len(vals) < 2 or len(two) != 2 or two[0]["line"] == two[1]["line"] or two[0]["side"] != two[1]["side"]:
        return {}
    cols = ""
    for c, v in enumerate(vals):
        items = ""
        for x in (x for x in ls if x["line"] == v):
            fr = x.get("from")
            mv = f' class="mv" style="--d:{vals.index(fr) - c}"' if fr in vals and fr != v else ""
            items += f'<li{mv}><b>{esc(x.get("short") or x["label"])}</b>{f"<small>opened {esc(_num(fr))}</small>" if fr is not None and fr != v else ""}</li>'
        cols += f'<div><h4>{esc(_num(v))}</h4><ul>{items}</ul></div>'
    tiles = "".join(f'<li><span>{esc(x["label"])}</span><b>{_side(x["side"])} {esc(_num(x["line"]))}</b><em>{esc(x["p"])}%</em>{_g(x["g"], x["side"])}</li>' for x in sorted(two, key=lambda x: x["line"]))
    mv = next((x for x in two if x.get("from") is not None), None)
    return {"GAP_WHO": esc(r["name"]), "GAP_STAT": esc(f'{r["stat"]} · {r["match"]}'), "GAP_COLS": cols, "GAP_NC": str(len(vals)), "GAP_TILES": tiles,
            "MOVE": esc(f'Line moved {_num(mv["from"])} → {_num(mv["line"])}') if mv else "", "MOVE_WHO": esc(f'{r.get("moved") or r["name"] + " " + r["stat"].lower() + " on " + mv["label"]}, {doc["date"]}') if mv else ""}


def _template():
    every, new, craft = m2.every_line(), landing_1223.flag_on(), landing_craft.flag_on()
    mt = (mtimes(), home_hero.flag_on(), every, new, craft)
    hit = _CACHE.get("tpl")
    if hit and hit[0] == mt:
        return hit[1]
    text = TEMPLATE.read_text(encoding="utf-8")
    for k, f in ASSETS.items():
        body = re.sub(r"(?s)/\*.*?\*/", "", f.read_text(encoding="utf-8"))
        text = text.replace("{{" + k + "}}", re.sub(r"\n\s*", "\n", body).strip())
    if home_hero.flag_on():                                             # home-hero-1222: the centred hero and spacing; "0" = this page as it was
        text = home_hero.apply(text)
    if every:                                                           # each line is graded: the sentences that said otherwise are put right
        text = landing_1223.facts(text)
    if new:                                                             # landing-1223: tour links, order, plan buttons; "0" = the page without them
        text = landing_1223.apply(text, every)
        if craft:                                                       # landing-craft: matte obsidian editorial layer; "0" = landing-1223 as before
            text = landing_craft.apply(text)
    if store_on():
        for old, now in STORE:
            text = text.replace(old, now)
        if landing_1223.MARK in text:
            text = _iphone_share(text)
        bar, rules = _ios_header(home_hero.MARK in text)
        text = text.replace(_STORE_SIGN, _STORE_SIGN + bar, 1).replace("</style>", rules + "</style>", 1)
    _CACHE["tpl"] = (mt, text)
    return text


def build(srv, join_url, fetch=True):
    """The page bytes. Reads the reviews answer only (as the earlier passes do): no board, no feed. One prebuilt bytes object."""
    import landing_v3 as lv
    esc = lv.esc
    raw = data()
    inp = lv._inputs(srv, fetch, board=False)
    sp = m2.sports(lv.sports_on())
    ap, bk = lm.named_apps(), lm.books()
    _head, rv, nrv, avg = lv.wall(inp["reviews"], stars=True)
    base, date = lv.public_base(), raw["screens"]["date"]
    label = dict(ap + bk)
    cut = lambda r: {**r, "lines": [dict(x, label=label[x["app"]]) for x in r.get("lines") or [] if x["app"] in label]}   # noqa: E731
    doc = {"sets": {k: {**st, "rows": [cut(r) for r in st["rows"]]} for k, st in raw["sets"].items()},
           "cards": {k: cut(r) for k, r in raw["cards"].items()}, "builds": raw["builds"], "date": date}
    every, out = m2.every_line(), _template()
    new = landing_1223.MARK in out                                         # the improvement layer is on this page
    plain = new and not landing_1223.names_on()                            # and its own words name no app, sportsbook, player or team
    if new:
        doc = landing_1223.examples(doc)
    weekly = lv.weekly_url(srv) if any(p.key == "weekly" for p in plans.visible()) else ""
    grid = plans.grid_html({"monthly": join_url, "weekly": lv.weekly_url(srv)}, button=new)
    sp_tabs, sp_panels = m2.sports_tabs(esc, sp, {**lv.PRO_GLYPH, **m2.GLYPH}, every=every)
    graded, est = [s for s in sp if m2.props(s)["graded"]], [s for s in sp if s in m2.NEW]
    rest = [s for s in sp if s not in graded and s not in est]
    app_names, book_names = [b for _a, b in ap], [b for _a, b in bk]
    brands = app_names + book_names
    cs2_apps = [b for a, b in ap if a in dict(lm.BASE_APPS) or "cs2" in lm._provider_sports(a)]
    bd_tabs, bd_panels = board(esc, doc, sp, best=new)
    ab_btn, ab_pan = builds(esc, doc, ap)
    cd_tabs, cd_panels = cards(esc, doc, sp, bk)
    gp = gap(esc, doc)
    cover = f"Grades cover {_list([_name(s) for s in graded])}." if graded else ""
    if rest:
        cover += f" {_list([m2.LONG[s] for s in rest])} {'show' if len(rest) > 1 else 'shows'} each app’s line with player history."
    if est:
        cover += f" {_list([m2.LABEL[s] for s in est])} {'show' if len(est) > 1 else 'shows'} {m2.ESTIMATE}, never a letter grade."
    if every:
        cover = "Every prop on the board has a grade, and boards follow each sport’s season."
    whop = whop_proof()
    w_pill, w_src, w_foot = proof_html(esc, whop, bool(rv)) if whop else ("", "", "")
    if new and w_src:
        w_src = landing_1223.rating_html(esc, whop, PROOF_SITE)
    lead = [_name(s) for s in sp[:3]]
    more = len(sp) - len(lead)
    sport_lead = (", ".join(lead) + f" and {more} more {'sports' if more > 1 else 'sport'}") if more > 0 else _list(lead)
    fill = {
        "JOIN_URL": esc(join_url), "DIRECT_URL": esc(plans.checkout("monthly")), "PRICE_M": esc(lv.PRICE_M), "PLAN_GRID": grid, "PLAN_WORDS": esc(plans.words()),
        "JOIN_M": esc(plans.price_text(plans.get("monthly"))), "JOIN_W": esc(plans.price_text(plans.get("weekly"))), "WEEKLY_URL": esc(weekly), "BASE": esc(base),
        "SPORT_N": str(len(sp)), "APP_N": str(len(ap)), "BOOK_N": str(len(bk)), "PROP_N": str(m2.prop_count(sp)),
        "SPORT_LONG": esc(_list([_name(s) for s in sp])), "SPORT_LEAD": esc(sport_lead), "SPORT_SHORT": esc(", ".join(m2.LABEL[s] for s in sp)),
        "NEW_LIST": esc(_list([m2.LABEL[s] for s in est])), "NEW_LONG": esc(_list([_name(s) for s in est])), "ESTIMATE": esc(m2.ESTIMATE),
        "APP_LIST": esc(_list(app_names)), "APP_COMMA": esc(", ".join(app_names)), "BOOK_LIST": esc(_list(book_names)), "BOOK_COMMA": esc(", ".join(book_names)),
        "BRANDS": esc(landing_1223.NOBODY if plain else _list(brands) if len(brands) < 3 else ", ".join(brands[:-1]) + " or " + brands[-1]),
        "COVER": esc(cover), "CS2_APPS": esc(_list(cs2_apps)), "BD_TABS": bd_tabs, "BD_PANELS": bd_panels, "AB_BTN": ab_btn, "AB_PAN": ab_pan,
        "CD_TABS": cd_tabs, "CD_PANELS": cd_panels, "SP_TABS": sp_tabs, "SP_PANELS": sp_panels, **gp,
        "CAP": esc(_cap(date)), "CAP_C": esc(_cap(date, CHANCE)), "LINKED": LINKED, "APP_SETS": APP_SETS,
        "RV_CARDS": rv, "RV_N": str(nrv), "RV_AVG": f"{avg:.1f}" if avg is not None else "", "WHOP_PILL": w_pill, "WHOP_SRC": w_src, "WHOP_FOOT": w_foot,
    }
    for name, on in (("WEEKLY", bool(weekly)), ("SITEPROOF", not whop), ("WHOP", bool(whop)), ("BASE", bool(base)), ("RATING", avg is not None and nrv > 0), ("RVCARDS", bool(rv)), ("PLANS", bool(grid)), ("BOOKS", bool(bk)),
                     ("BOARD", bool(bd_tabs)), ("BUILDS", bool(ab_btn)), ("CARDS", bool(cd_tabs)), ("GAP", bool(gp)), ("MOVE", bool(gp.get("MOVE"))),
                     ("SPORTS", bool(sp_tabs)), ("NEW", bool(est))):
        out = re.sub(rf"<!--if:{name}-->(.*?)<!--/if:{name}-->", (lambda m: m.group(1)) if on else "", out, flags=re.S)
    out = re.sub(r"\{\{([A-Z_0-9]+)\}\}", lambda m: fill.get(m.group(1), ""), out)
    if "{{" in out or "<!--if:" in out:
        raise ValueError("unfilled landing template")
    return lv._seo(out.encode("utf-8"))
