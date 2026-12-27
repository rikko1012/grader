"""The v3 signed-out landing page (Prop Grader, owner brief + DESIGN_RULES.md, Nov 23 2026): web/v3/landing.html filled server-side
with real data. Hero = a browser frame (the member board) + a phone frame (one prop card), then proof strip, how it works, Inside rows,
why table, Slip Studio stage, members, pricing, FAQ, final call to action. No public-record element on any variant (owner
2026-11-30: "get rid of the public record from the landing page"; /record itself is unchanged).

Variants: the story page web/v3/landing-story.html (the default: interactive hero + feature sections, with the 2026-12-01
upgrade pass on top - pro_enabled, SCOUT_LANDING_PRO=0 restores the page as it was), the rollback
web/v3/landing.html (SCOUT_LANDING_STORY=0, described below) and the ad-visitor page web/v3/landing-demo.html (SCOUT_LANDING_AD=1,
OFF until the owner approves; flag off, every other variant's bytes are unchanged).

Served instead of web/landing.html + the v3 overlay when v3 is on (server.py, the two landing send sites). web/landing.html is
untouched: flag-off visitors keep its exact bytes (tests/test_ui_v3_gate.py).

Demos (owner 2026-11-26 hero and 2026-11-30 brief, which supersede the earlier VIEW-ONLY rule): the product pictures are
click-through demos on DATED SAVED EXAMPLES of finished games - rows open a card, the app toggle switches lines, a slip can be
built - labelled "Saved example", never a current line. They make no member API call, no fetch / XHR, store nothing in the
browser, and nothing on the page is read by the grader. The story variant prints no live-board number in its demos (they are
the saved examples in landing-hero.js / landing-features.js); the ad variant (SCOUT_LANDING_AD, build_ad) reads no board at all
and takes every product number from web/v3/landing-demo.json. The SCOUT_LANDING_STORY=0 rollback (web/v3/landing.html) keeps
its static frames, filled from bodies the server already keeps for its own public routes - never typed into the template:
- the browser frame: up to HERO_ROWS rows of the CS2 board snapshot members read (workspace_api.snapshot, the shared 5 s board),
  chosen by a stated rule (frame_pick: one lettered market per player in the neutral rule order - markets both apps list first,
  then line gaps, moved lines, the soonest - with ANY letter, so the frame shows the grader saying no as well as yes and is never a
  list of the board's qualifying plays), each app's line, the pick, the model estimate and the grade. One row is highlighted and
  shown first, chosen by the same neutral order only (critic round 3, access rule): the first two-app market, any letter, never
  because it clears its break-even, and the board row prints no break-even. A live board with fewer than FRAME_MIN rows: the saved
  board (FALLBACK, dated), through the same code;
- the phone frame: the highlighted row's own card lines (match, player, side + line, the chance at the line on its app, the grade,
  the projection, the last 10 at this line, the break-even for the entry, the other app's line); a value the row lacks is left out,
  never shown as 0;
- the line-gap panel: the first eligible row of the LIVE board in rule order (another player than the phone's first) whose two apps list
  different lines (opening lines when known), else no panel;
- the CS2 map bars: one live-board player picked by a fixed rule (pool_subject), his HLTV kills per map (hltv_maps.for_player, the
  member player card's read and cache); no subject or any error drops the panel;
- the Slip Studio stage's one real card: the first frame row in rule order other than the phone's (and the gap panel's when it
  can); the other sports' cards are examples whose values are a lock (no number in the source);
- the reviews: the same shared answer /api/reviews serves (newest first page), member text escaped here, handles left off;
- the frame's "Showing N of M" line: letter-graded CS2 markets on the live member board, printed only from MORE_MIN (a small
  number on a quiet slate would read as an empty product; the final call to action repeats the H1 and prints no count).

Capacity (700 visitors at once): the request path only returns the last built bytes object (send_shared keys its ETag + gzip on
that object's identity). One builder at a time rebuilds it at most every REBUILD_S seconds in a background thread, from cached
bodies only; a missing input is asked for in that thread (single flight through srv.shared), never on a visitor's request. A
missing or failed input drops its block; the page itself never fails over one.
Display only: nothing here is read by the grader, stakes, forecasts or settlement."""
import functools
import html
import json
import os
import re
import threading
import time
from datetime import datetime, timezone
from pathlib import Path

import plans

ROOT = Path(__file__).resolve().parent
TEMPLATE = ROOT / "web" / "v3" / "landing.html"
# A saved CS2 board (real rows from the Nov 22, 17:53 UTC member board, trimmed to the fields the frames read). Shown only when the
# live snapshot has no row to show (the frames then read it exactly as saved).
FALLBACK = ROOT / "web" / "v3" / "landing-fallback.json"
# The page CSS restates the live default-theme values itself (tokens.css is the member pages' file and is not inlined here).
ASSETS = {"PAGE_CSS": ROOT / "web" / "v3" / "landing-page.css", "PAGE_JS": ROOT / "web" / "v3" / "landing-page.js"}
# The owner-approved split hero replaces the presentation only. The prior landing
# remains available for immediate rollback with SCOUT_LANDING_STORY=0.
STORY_TEMPLATE = ROOT / "web" / "v3" / "landing-story.html"
STORY_ASSETS = {"STORY_CSS": ROOT / "web" / "v3" / "landing-story.css",
                "STORY_JS": ROOT / "web" / "v3" / "landing-story.js"}


def story_enabled():
    return os.environ.get("SCOUT_LANDING_STORY", "1").strip().lower() not in ("0", "false", "off")


# The feature sections (one member screen per section, web/v3/landing-features.*) replace the story page's tabbed
# "feature theatre" (see features_enabled for when). The saved examples in landing-features.js are typed in from the
# member board of 2026-11-25 (see that file); nothing is read from the member API for them.
FEAT_ASSETS = {"FEAT_CSS": ROOT / "web" / "v3" / "landing-features.css", "FEAT_JS": ROOT / "web" / "v3" / "landing-features.js"}


# Owner approved publishing on 2026-11-25 ("publish it"). The saved examples are that day's board, and their matches start
# by 2026-11-26 08:30 UTC; the owner then chose to go live at once. On by default; SCOUT_LANDING_FEATURES=0 restores the
# tabbed block.


# The hero (owner 2026-11-26: "the hero must be the true interactive visualization of the product ... no overlap"): one
# member window - board, player card, slip tray - in normal flow, on the same saved examples as the feature sections
# (web/v3/landing-hero.*). Replaces the stacked desktop / phone / grade-card collage. SCOUT_LANDING_HERO=0 restores it.
HERO_ASSETS = {"HERO_CSS": ROOT / "web" / "v3" / "landing-hero.css", "HERO_JS": ROOT / "web" / "v3" / "landing-hero.js"}


def hero_enabled():
    # needs the feature sections: the old tabbed block's script lives with the old hero's
    return features_enabled() and os.environ.get("SCOUT_LANDING_HERO", "1").strip().lower() not in ("0", "false", "off")


# The 2026-12-01 upgrade pass (owner: "Perfect the landing page", with PickFinder / SharpStack / OddsJam as references and
# "use their landing language but make it better and focused on our product"): a centred hero over the same interactive window,
# a fact strip, the feature sections without the repeated board (its points move to the line section), a tools grid, a
# per-sport switcher (PRO_SPORTS below), a by-hand comparison, and the pricing / FAQ copy fixes. Its own stylesheet and script
# (web/v3/landing-pro.*), every rule scoped under body.pro; with SCOUT_LANDING_PRO=0 the page is the prior story page, byte for
# byte (tests/test_landing_pro.py). Needs the hero (and so the feature sections).
PRO_ASSETS = {"PRO_CSS": ROOT / "web" / "v3" / "landing-pro.css", "PRO_JS": ROOT / "web" / "v3" / "landing-pro.js"}


def pro_enabled():
    return hero_enabled() and os.environ.get("SCOUT_LANDING_PRO", "1").strip().lower() not in ("0", "false", "off")


# The 2026-12-10 multi-sport page (owner: "We have more books than just PrizePicks and Underdog ... You're focusing on CS2 instead
# of what the product actually is"): its own template, assets and saved examples (landing_multi.py, web/v3/landing-multi.*).
# SCOUT_LANDING_MULTI on (the running server's default, server.DEFAULT_ON) over the upgrade pass (pro_enabled, so each older
# rollback switch still restores its page); "0" or unset = every other variant's bytes unchanged (tests/test_landing_multi.py).
def multi_enabled():
    if os.environ.get("SCOUT_LANDING_MULTI", "").strip().lower() not in ("1", "true", "on", "yes"):
        return False
    try:
        import landing_multi
        return not ad_enabled() and pro_enabled() and landing_multi.ready()
    except Exception:
        return False


# The 2026-12-12 second pass of that page (owner: "Upgrade/ Update the landing page with the new additions we added and the new
# look"): landing_multi2.py, web/v3/landing-multi2.*, web/landing/multi2-*.webp. It serves only where the 2026-12-10 page would
# (multi_enabled) AND its own switch is on (SCOUT_LANDING_MULTI2, server.DEFAULT_ON) AND every game in its own saved examples and
# pictures has been played (landing_multi2.ready). Otherwise - before that hour, with the switch "0", or if it cannot be built -
# the 2026-12-10 page serves byte for byte (tests/test_landing_multi2.py). _mt() and page() read this on each request, so the
# page changes over at played_by by itself, with no restart.
def multi2_enabled():
    if not multi_enabled():
        return False
    try:
        import landing_multi2
        return landing_multi2.ready()
    except Exception:
        return False


# The third pass (2026-12-17: the app's current look, the one-tap Auto-build builds, saved examples from after the NFL projection
# fix): landing_multi3.py, web/v3/landing-multi3.*, web/landing/multi3-*.webp. It serves only where the 2026-12-12 page would; with
# the switch "0", an unreadable examples file or a failed build that page serves byte for byte (tests/test_landing_multi3.py).
def multi3_enabled():
    if not multi2_enabled():
        return False
    try:
        import landing_multi3
        return landing_multi3.ready()
    except Exception:
        return False


# The sports switcher: what the member board lists per sport. Markets are the stat names on the member boards of 2026-12-01
# (CS2, NBA, NFL, soccer, tennis read that day; LoL's board was between events, its three markets are the ones lol/center/markets.py
# maps: kills, assists, deaths). Only stats whose rows carried a side and a chance that day are listed: the NBA combos, steals, blocks
# and turnovers and the NFL pass attempts / completions / touchdown / combo lines are on the board but not graded, so they are not here. The three card lines per sport were read off one open live card per sport the same day (LoL: the
# history fields workspace_lol.py builds). Facts about the product only - no number, no result, no claim, and none of the
# landing's avoided phrases. A sport that is switched off is left out.
PRO_SPORTS = {
    "cs2": ("Kills and headshots, graded for Maps\u00a01–\u20602 and for single maps when the apps post them.",
            ("Kills", "Headshots"),
            ("Map picker on HLTV history", "Likely veto from each team’s maps", "Results against the opponent’s current players")),
    "lol": ("Pro League of Legends series: kills, assists and deaths.",
            ("Kills", "Assists", "Deaths"),
            ("Last 5, 10 and 20 at the exact line", "The projection beside the line", "Why the model leans Over or Under")),
    "nba": ("The main stats on the nightly slate.",
            ("Points", "Rebounds", "Assists", "3-pointers"),
            ("Last 5, 10 and 20 at the exact line", "Matchup: opponent pace and defense", "Head-to-head against the opponent")),
    "nfl": ("Passing, rushing and receiving props.",
            ("Passing yards", "Rushing yards", "Rush attempts", "Receiving yards", "Receptions"),
            ("Last 5, 10 and 20 at the exact line", "Matchup: yards allowed to the position", "Today’s line beside the usual line")),
    "soccer": ("Shooting, passing and keeper props across the leagues the apps post.",
               ("Shots", "Shots on target", "Saves", "Passes attempted", "Crosses", "Tackles", "Clearances"),
               ("Last 5, 10 and 20 at the exact line", "Team shots and xG, for and against", "The projection beside the line")),
    "tennis": ("Match and first-set props for the tour events the apps post.",
               ("Games played", "Games won", "Sets played", "Sets won", "Tiebreakers", "Break points won"),
               ("Full match and Set 1 lines", "Last 5, 10 and 20 at the exact line", "Why the model leans Over or Under")),
}


# One plain line mark per sport for its panel (original outlines drawn here: a crosshair, a crest, a ball each; no logo, no art
# from a game or a league). Decoration only (aria-hidden), tinted with the sport's own accent by the stylesheet.
PRO_GLYPH = {
    "cs2": '<circle cx="12" cy="12" r="7"/><path d="M12 2v5M12 17v5M2 12h5M17 12h5"/><circle cx="12" cy="12" r="1.2"/>',
    "lol": '<path d="M12 2.5l7.5 4v6.2c0 4.3-3.2 7-7.5 8.8-4.3-1.8-7.5-4.5-7.5-8.8V6.5z"/><path d="M12 7v9M9 10h6M12 16l-1.5 1.5M12 16l1.5 1.5"/>',
    "nba": '<circle cx="12" cy="12" r="9"/><path d="M3 12h18M12 3v18M5.6 5.6c3.2 3.2 3.2 9.6 0 12.8M18.4 5.6c-3.2 3.2-3.2 9.6 0 12.8"/>',
    "nfl": '<path d="M4 20C2.3 12.2 12.2 2.3 20 4c1.7 7.8-8.2 17.700-16 16z"/><path d="M9 15l6-6M10.2 10.8l3 3M12 9l3 3M8.400 12.600l3 3"/>',
    "soccer": '<circle cx="12" cy="12" r="9"/><path d="M12 7.5l4.300 3.100-1.650 5.050h-5.300l-1.650-5.050zM12 3v4.500M3.400 9.300l4.300 1.300M20.600 9.300l-4.300 1.300M6.700 19.300l2.650-3.650M17.300 19.300l-2.650-3.650"/>',
    "tennis": '<circle cx="12" cy="12" r="9"/><path d="M5.300 5.900c3.700 3.200 3.700 9 0 12.200M18.700 5.900c-3.700 3.200-3.700 9 0 12.200"/>',
}


def pro_sports(sp):
    """(tab buttons, panels) for the sports switcher: the sports that are on, in board order, the first one open."""
    tabs, panels = [], []
    for i, s in enumerate(x for x in sp if x in PRO_SPORTS):
        blurb, markets, adds = PRO_SPORTS[s]
        tabs.append(f'<button type="button" role="tab" id="sp-t-{s}" aria-controls="sp-p-{s}" aria-selected="{"true" if not i else "false"}"'
                    f'{"" if not i else " tabindex=-1"} data-sp="{s}"><i aria-hidden="true"></i>'
                    + (f'<span class="lg">{esc(LONG[s])}</span><span class="sh">{esc(LABEL[s])}</span>' if LONG[s] != LABEL[s] else esc(LONG[s])) + '</button>')
        panels.append(f'<div class="sp-panel" role="tabpanel" id="sp-p-{s}" aria-labelledby="sp-t-{s}" data-sp="{s}" tabindex="0"{"" if not i else " hidden"}>'
                      f'<div class="sp-main"><svg class="sp-gl" viewBox="0 0 24 24" aria-hidden="true">{PRO_GLYPH.get(s, "")}</svg><h3>{esc(LONG[s])}</h3><p>{esc(blurb)}</p>'
                      f'<ul class="sp-mk" aria-label="Graded markets">{"".join(f"<li>{esc(m)}</li>" for m in markets)}</ul></div>'
                      f'<div class="sp-side"><p>On the {esc(LONG[s])} card</p><ul>{"".join(f"<li>{esc(a)}</li>" for a in adds)}</ul></div></div>')
    return "".join(tabs), "".join(panels)


# The ad-visitor page (owner brief 2026-11-30, section 11): one headline, one paragraph, the membership CTA + "Try the Grader",
# a click-through board + overlapping phone card + slip on a dated saved example (web/v3/landing-demo.json), the reviews carousel
# right under the hero, the five feature jobs, membership and onboarding. Its own template and assets (web/v3/landing-demo.*), so
# with the flag off every other variant renders byte-identical. OFF until the owner approves: SCOUT_LANDING_AD=1 turns it on.
AD_TEMPLATE = ROOT / "web" / "v3" / "landing-demo.html"
AD_ASSETS = {"TOKENS_CSS": ROOT / "web" / "v3" / "tokens.css", "COMPONENTS_CSS": ROOT / "web" / "v3" / "components.css",
             "AD_CSS": ROOT / "web" / "v3" / "landing-demo.css",
             "AD_JS": ROOT / "web" / "v3" / "landing-demo.js"}
AD_DATA = ROOT / "web" / "v3" / "landing-demo.json"
AD_REVIEWS = 8                     # the carousel's most cards (each review once: never a clone, never a duplicate quote)


def ad_enabled():
    return os.environ.get("SCOUT_LANDING_AD", "").strip().lower() in ("1", "true", "on")


def features_enabled(now=None):
    if not story_enabled():
        return False
    v = os.environ.get("SCOUT_LANDING_FEATURES", "").strip().lower()
    if v in ("1", "true", "on"):
        return True
    if v in ("0", "false", "off"):
        return False
    return True                                       # owner 2026-11-25, after the timed plan: "make it live right now"
STALE_S = 900                      # a page not rebuilt for this long (no visitors) is rebuilt from cached bodies before serving
REBUILD_S = 120                    # the page changes at most this often (frame rows, reviews)
BOARD_READ = True                  # tests switch this off (no feed read from the background builder)
SPORTS = ("cs2", "lol", "nba", "nfl")
LABEL = {"cs2": "CS2", "lol": "LoL", "nba": "NBA", "nfl": "NFL", "soccer": "Soccer", "tennis": "Tennis"}
LONG = {"cs2": "CS2", "lol": "League of Legends", "nba": "NBA", "nfl": "NFL", "soccer": "Soccer", "tennis": "Tennis"}
SHORT = {"underdog": "UD", "prizepicks": "PP"}
APP_ORDER = {"prizepicks": 0, "underdog": 1}     # the frame's "Line by app" cell reads PP first, then UD (the owner mockup)
HERO_ROWS = 6                      # the browser frame shows up to 6 rows (critic round 6: the board reaches the phone's bottom;
                                   # a thinner board is held to a 48 px phone overhang by CSS, .pcol stretch)

# Review featuring rule: the reviews that talk about using the product (stats, reasons, breakdowns, design, navigation...). A review
# with photos (they are slips / calendars) or shouting stays on /reviews only; a sentence with money, result, betting or guarantee talk
# is never quoted (the quote shows an ellipsis where a sentence was left out).
_MONEY = re.compile(r"profit|money|\$|cash|paid|payout|\bwon\b|\bwin|hit big|\bbank|rarely miss|every (single )?day|\bmf\b|"
                    r"\bf+u+c+k|\bshit|\bbitch|\bdamn|guarantee|\blocks?\b|\bbets?\b|\bbetter\b|\bslips?\b|\bparlay|10 ?/ ?10|outta|no cap|\btwin\b", re.I)
_PRODUCT = re.compile(r"stat|breakdown|reason|navigat|design|analy[sz]|matchup|information|\bcards?\b|\bmaps?\b|projection|grader|"
                      r"\bboard\b|explain|\bdata\b|\btools?\b", re.I)
FEATURE_N = 3
# The landing's brand is Prop Grader. A review that names the site's old name (CS2 Scout, 1time, 1T) is never featured on the landing;
# it stays on /reviews word for word. A member's text is never edited.
_OLD_BRAND = re.compile(r"\bscout\b|1time|\b1T\b", re.I)

# Pricing: every price comes from plans.py (read from Whop's own checkout pages on Nov 30). Owner 2026-11-30 ("7 subscription plans
# are not needed 3 tops"): Weekly $9.99/week, Monthly $24.99/month, Yearly $249.99/year, no free trial anywhere; every Join button
# opens the Monthly checkout. These, the plan cards ({{PLAN_GRID}}, plans.grid_html) and the FAQ's plan words ({{PLAN_WORDS}},
# plans.words) are the only prices on the page; the template itself carries no "$" (tests/test_landing_v3.py).
PRICE_M = plans.money(plans.get("monthly").price_cents)
PRICE_W = plans.money(plans.get("weekly").price_cents)
# The Slip Studio stage's other sports: no public sample rows exist for them, so they are labelled examples (owner brief 6b said
# "placeholder"; critic round 2: that word read as an unfinished site) and their value slot is a lock + "Members only" - never
# digits, never a made-up name or stat.
PLACEHOLDERS = (("nba", "NBA guard", "Over 24.5 Points", ""), ("lol", "LoL mid", "Over 7.5 Kills", "Maps 1-2"),
                ("tennis", "Tennis", "Over 21.5 Total games", ""))

_STATE = {"page": None, "built": 0.0, "key": None, "board": (None, None), "last": {}}
_LOCK = threading.RLock()
_TPL = {"mtime": None, "text": ""}


def esc(v):
    return html.escape(str(v if v is not None else ""), quote=True)


def _mt():
    def m(f):
        try:
            return f.stat().st_mtime
        except OSError:
            return None
    if ad_enabled():
        return ("ad", m(AD_TEMPLATE)) + tuple(m(f) for f in AD_ASSETS.values()) + (m(AD_DATA),)
    if multi3_enabled():
        import landing_multi3
        return landing_multi3.mtimes() + landing_multi3.m2.mtimes() + tuple(m(f) for f in {**STORY_ASSETS, **HERO_ASSETS, **PRO_ASSETS}.values())
    if multi2_enabled():
        import landing_multi2
        return landing_multi2.mtimes() + tuple(m(f) for f in {**STORY_ASSETS, **HERO_ASSETS, **PRO_ASSETS}.values())
    if multi_enabled():
        import landing_multi
        return landing_multi.mtimes() + tuple(m(f) for f in {**STORY_ASSETS, **HERO_ASSETS, **PRO_ASSETS}.values())
    story = story_enabled()
    template, assets = (STORY_TEMPLATE, STORY_ASSETS) if story else (TEMPLATE, ASSETS)
    feat, hero, pro = features_enabled(), hero_enabled(), pro_enabled()
    return ((story, feat, hero, template.stat().st_mtime) + tuple(f.stat().st_mtime for f in assets.values())
            + (tuple(m(f) for f in FEAT_ASSETS.values()) if feat else ())
            + (tuple(m(f) for f in HERO_ASSETS.values()) if hero else ()) + (m(FALLBACK),)
            + ((pro,) + tuple(m(f) for f in PRO_ASSETS.values()) if pro else ()))


def _template():
    """The template with the page CSS and JS inlined (one request for the whole first screen). Re-read on change."""
    mt = _mt()
    if _TPL["mtime"] != mt and ad_enabled():
        text = AD_TEMPLATE.read_text(encoding="utf-8")
        for k, f in AD_ASSETS.items():
            body = f.read_text(encoding="utf-8")
            if f.suffix == ".css":
                body = re.sub(r"(?s)/\*.*?\*/", "", body)
            text = text.replace("{{" + k + "}}", body)
        text = text.replace("{{AD_DATA}}", demo_json())
        _TPL.update(mtime=mt, text=text)
    elif _TPL["mtime"] != mt:
        template, assets = (STORY_TEMPLATE, STORY_ASSETS) if story_enabled() else (TEMPLATE, ASSETS)
        text = template.read_text(encoding="utf-8")
        if story_enabled() and features_enabled():
            assets = {**assets, **FEAT_ASSETS}
        if hero_enabled():
            assets = {**assets, **HERO_ASSETS}
        if pro_enabled():
            assets = {**assets, **PRO_ASSETS}
        for k, f in assets.items():
            body = f.read_text(encoding="utf-8")
            if f.suffix == ".css":              # source comments are for the repo, not view-source (tokens.css names the old brand)
                body = re.sub(r"(?s)/\*.*?\*/", "", body)
            text = text.replace("{{" + k + "}}", body)
        _TPL.update(mtime=mt, text=text)
    return _TPL["text"]


def _ts(s):
    if not s:
        return None
    try:
        return datetime.fromisoformat(str(s).replace("Z", "+00:00"))
    except ValueError:
        return None


def _when(dt):
    """'Nov 19, 16:20 UTC'."""
    return f"{dt.strftime('%b')} {dt.day}, {dt.strftime('%H:%M')} UTC" if dt else ""


def _day(s):
    dt = _ts(s + "T00:00:00+00:00") if s and len(s) == 10 else _ts(s)
    return f"{dt.strftime('%b')} {dt.day}" if dt else ""


def _date(dt):
    """'Nov 23, 2026'."""
    return f"{dt.strftime('%b')} {dt.day}, {dt.year}" if dt else ""


def _pct(p):
    try:
        return f"{float(p) * 100:.1f}"
    except (TypeError, ValueError):
        return None


def _num(x):
    try:
        f = float(x)
    except (TypeError, ValueError):
        return ""
    return str(int(f)) if f == int(f) else f"{f:g}"


# ------------------------------------------------------------------------------------------------------------------- inputs

def _peek(srv, key):
    """A shared answer already in the server's results store (any age within its keep), or None. Never computes."""
    try:
        with srv._RG:
            hit = srv._RESULTS.get(key)
        if hit and hit[1] == 200 and isinstance(hit[2], (bytes, str)):
            return hit[2]
    except Exception:
        pass
    return None


def record_key(sport):
    """The /api/record route's own shared key (server.py). Kept for /admin/post_drafts.json (server.py), which reads the record
    through it; the landing page itself never reads the public record (owner 2026-11-30)."""
    return ("public_record", sport, os.environ.get("SCOUT_RECORD_STATUS") == "1", os.environ.get("SCOUT_PUBLIC_RECORD_SLIPS") == "1",
            os.environ.get("SCOUT_RECORD_RELIABILITY") == "1")


def _record_compute(srv, sport):
    def compute():
        import public_record
        try:
            return 200, json.dumps(public_record.read(srv, sport), allow_nan=False).encode()
        except Exception:
            return 503, b'{"error":"record_unavailable"}'
    return compute


def _reviews_key():
    import reviews
    return ("reviews_page", reviews.GEN[0], str(reviews.db_path()), "new", 0)


def _inputs(srv, fetch, board=True):
    """{reviews: doc|None, board: doc|None} (the public record is never read for the landing). fetch=False: cached bodies only (a visitor's request);
    fetch=True: the background builder, which may ask srv.shared for a missing one (single flight, shared with the routes)."""
    out = {"reviews": None, "board": None}
    try:
        import reviews
        if reviews.page_on():
            key = _reviews_key()
            body = _peek(srv, key)
            if body is None and fetch:
                st, body = srv.shared(key, lambda: (200, json.dumps(reviews.public_page("new", 0)).encode()), ttl=300)
                body = body if st == 200 else None
            out["reviews"] = _parse(("rv",), body) or _STATE["last"].get(("rv",))
    except Exception:
        out["reviews"] = _STATE["last"].get(("rv",))
    if not board:                                     # the ad page: a saved example, no board or HLTV read at all
        return out
    try:
        import workspace_api
        snap = workspace_api.snapshot(srv) if fetch and BOARD_READ else (workspace_api._SNAP if workspace_api._SNAP.get("body") is not None else None)
        body = snap and snap.get("body")
        if body is not None:
            if _STATE["board"][0] is not body:              # parse once per board body
                import grade_every                          # std-1: the letters members read, also on the public page
                doc = json.loads(body)
                _STATE["board"] = (body, dict(doc, records=grade_every.for_slips("cs2", doc.get("records") or [])))
            out["board"] = _STATE["board"][1]
    except Exception:
        out["board"] = None
    return out


def _parse(name, body):
    if body is None:
        return None
    hit = _STATE["last"].get(("raw",) + name)
    if hit is not None and hit[0] is body:
        return hit[1]
    try:
        doc = json.loads(body)
    except Exception:
        return None
    _STATE["last"][("raw",) + name] = (body, doc)
    _STATE["last"][name] = doc
    return doc


# ---------------------------------------------------------------------------------------------------------------- the frames

def open_only(board, now=None):
    """The live board with only the rows whose match has not started (lock after now): a shallow copy, records filtered. The hero
    rows, the tool tiles, the by-hand example and the "Move the line" seed all read this, so a board that is hours old never shows a
    line nobody can play any more. The saved board (FALLBACK) is never passed through here: it is shown dated, as a saved sample."""
    if not board:
        return board
    now = now or datetime.now(timezone.utc)
    keep = []
    for r in board.get("records") or []:
        ev = r.get("event") or {}
        t = _ts(ev.get("lock_utc") or ev.get("start_utc"))
        if t is not None and (t if t.tzinfo else t.replace(tzinfo=timezone.utc)) > now:
            keep.append(r)
    return dict(board, records=keep)


def _sold_only(sc):
    """os-l1: the letter of a line sold only on the side our model is against is for members to read, never an example on the free page."""
    return bool(sc.get("grade")) and (sc.get("offer_fact") or {}).get("actionable") is False


def _groups(board):
    """Every eligible market by the stated rule: graded standard CS2 props with a lock after the board's own time, one group per
    player/stat/maps market (every app's line on it), the lettered line first. [(priority, lock, rows, gap, moved)] in rule order:
    line gaps, then moved lines, then the soonest."""
    recs = (board or {}).get("records") or []
    at = _ts((board or {}).get("board_at"))
    groups = {}
    for r in recs:
        sc, mk, ev = r.get("scout") or {}, r.get("market") or {}, r.get("event") or {}
        if mk.get("line_type") != "standard" or not sc.get("side") or sc.get("p_side") is None or (r.get("state") or {}).get("kind") != "ok" or _sold_only(sc):
            continue
        lock = _ts(ev.get("lock_utc") or ev.get("start_utc"))
        if lock is None or (at and lock <= at):
            continue
        k = (ev.get("id"), (r.get("player") or {}).get("key"), mk.get("stat"), mk.get("period"))
        groups.setdefault(k, []).append(r)
    out = []
    for k, rs in groups.items():
        rs.sort(key=lambda r: (0 if (r.get("scout") or {}).get("grade") else 1, 0 if (r.get("offer") or {}).get("platform") == "underdog" else 1))
        if not (rs[0].get("scout") or {}).get("grade"):
            continue                                     # a lettered grade leads every terminal row
        lines = {(r.get("offer") or {}).get("line") for r in rs}
        moved = any((r.get("offer") or {}).get("moved_from") is not None for r in rs)
        gap = len(lines) > 1
        lock = _ts((rs[0].get("event") or {}).get("lock_utc") or (rs[0].get("event") or {}).get("start_utc"))
        out.append((0 if gap else 1 if moved else 2, lock, rs, gap, moved))
    out.sort(key=lambda x: (x[0], x[1]))
    return out


def _rows(board, n=6):
    """Terminal rows by the stated rule (_groups), one per player. Returns (rows, board time, how many letter-graded markets the
    board holds in all)."""
    out = _groups(board)
    seen, pick = set(), []
    for pri, lock, rs, gap, moved in out:
        who = (rs[0].get("player") or {}).get("key")
        if who in seen:
            continue
        seen.add(who)
        pick.append((rs, gap, moved))
        if len(pick) == n:
            break
    return pick, _ts((board or {}).get("board_at")), len(out)


# The frame's rows (critic round 2 replaces round 1's filter): one lettered market per player, any letter, picked in the neutral rule
# order with markets both apps list first (the hero promises PrizePicks AND Underdog), at most HERO_ROWS. Round 1 kept only rows that
# clear their own break-even, which turned the free page into a list of the board's qualifying plays (owner access rule). Round 3:
# the highlight (the phone's row, shown first, tinted) is no longer chosen for clearing its break-even either - it is simply the
# first two-app market in that order (else the first row), any letter, and the board row prints no break-even (the phone's Why list
# keeps it, beside the projection and the last 10). A live board with fewer than FRAME_MIN rows shows the saved board (dated).
TIER = {"A+": 0, "A": 1, "A-": 2, "B+": 3, "B": 4}
FRAME_MIN = 2
MORE_MIN = 25                      # "Showing 4 of N graded props" only from this many (a quiet slate never reads as an empty product)


def _clears(rs):
    lead = rs[0]
    sc, par = lead.get("scout") or {}, lead.get("parity") or {}
    try:
        return sc.get("grade") in TIER and par.get("be") is not None and float(sc.get("p_side")) > float(par.get("be"))
    except (TypeError, ValueError):
        return False


def _apps(rs):
    return {(r.get("offer") or {}).get("platform") for r in rs if (r.get("offer") or {}).get("line") is not None}


def frame_pick(board, n=HERO_ROWS):
    """([(rows, gap, moved)], highlighted) for the browser frame by the rule above; the highlighted row (if any) first."""
    gs = sorted(_groups(board), key=lambda g: 0 if len(_apps(g[2])) > 1 else 1)        # stable: rule order inside each half
    seen, pick = set(), []                           # the highlight = gs[0]: the first two-app market (else the first row)
    for g in gs:
        _pri, _lock, rs, gap, moved = g
        who = (rs[0].get("player") or {}).get("key")
        if who in seen:
            continue
        seen.add(who)
        pick.append((rs, gap, moved))
        if len(pick) == n:
            break
    return pick, bool(pick)


def _l10(r):
    h = ((r.get("history") or {}).get("l10")) or {}
    side = (r.get("scout") or {}).get("side")
    n, over, under = h.get("n"), h.get("over"), h.get("under")
    if not n or over is None:
        return None
    return (over if side == "over" else under), n


def gcls(g):
    """The badge tier: A and B tiers (A+ .. B) cyan outline; B- and below (and a Lean line) gray. Never green."""
    g = str(g or "")
    return "gc" if g[:1] == "A" or g in ("B+", "B") else "gg"


def _grade_text(grade, side):
    """The grade cell's words: the letter, else 'Lean Over' / 'Lean Under' (a line under the B- cut keeps Lean wording, never a dash)."""
    return grade or (f"Lean {side}" if side else "")


def _by_app(rs):
    return sorted(rs, key=lambda r: (APP_ORDER.get((r.get("offer") or {}).get("platform"), 9), str((r.get("offer") or {}).get("platform"))))


def _side(r):
    return "Over" if (r.get("scout") or {}).get("side") == "over" else "Under"


def _tag(r):
    of = r.get("offer") or {}
    return SHORT.get(of.get("platform"), esc(of.get("platform_label") or "")[:2].upper())


def _meter(p):
    """A 0-100% meter (aria-hidden; the number beside it carries the value): transform scaleX, never layout."""
    try:
        v = max(0.0, min(1.0, float(p)))
    except (TypeError, ValueError):
        v = 0.0
    return f'<span class="mt"><i style="transform:scaleX({v:.3f})"></i></span>'


def frame_rows(shown, hl=False):
    """The browser frame's rows (a picture inside an aria-hidden frame): player + prop | each app's line | pick | model estimate +
    meter | grade. Lines print exactly as the member board prints them. No row is tinted or ruled (critic round 7: a highlighted row
    reads as a featured pick; the phone says which row it shows). hl is kept for callers and ignored."""
    out = []
    for rs, _gap, _moved in shown:
        lead = rs[0]
        pl, mk, sc = lead.get("player") or {}, lead.get("market") or {}, lead.get("scout") or {}
        p = _pct(sc.get("p_side"))
        lines = "".join(f'<span>{_tag(r)} {esc(_num((r.get("offer") or {}).get("line")))}</span>' for r in _by_app(rs))
        g = sc.get("grade") or ""
        est = f'<span class="b-p"><b>{esc(p)}%</b>{_meter(sc.get("p_side"))}</span>'
        out.append(f'<div class="br"><span class="b-who"><b>{esc(pl.get("name"))}</b>'
                   f'<small>{esc(mk.get("stat_label"))} · {esc(mk.get("period_label"))}</small></span>'
                   f'<span class="b-ln">{lines}</span><span class="b-pk">{_side(lead)}</span>'
                   f'{est}<span class="b-g"><i class="gb {gcls(g)}">{esc(_grade_text(g, _side(lead)))}</i></span></div>')
    return "".join(out)


def frame_sr(shown):
    """The frame's rows in words, for screen readers (the frame itself is aria-hidden)."""
    parts = []
    for rs, _gap, _moved in shown:
        lead = rs[0]
        pl, mk, sc = lead.get("player") or {}, lead.get("market") or {}, lead.get("scout") or {}
        lines = ", ".join(f'{(r.get("offer") or {}).get("platform_label")} {_num((r.get("offer") or {}).get("line"))}' for r in _by_app(rs))
        parts.append(f'{pl.get("name")}, {mk.get("stat_label")} {mk.get("period_label")}, {lines}, {_side(lead)}, '
                     f'model estimate {_pct(sc.get("p_side"))}%, grade {_grade_text(sc.get("grade") or "", _side(lead))}')
    return esc("Example rows from the member board: " + "; ".join(parts) + ".") if parts else ""


def _entry_short(entry, app):
    """'PrizePicks Power 2-pick' -> 'Power 2-pick' (the row already names its app)."""
    e = str(entry or "")
    return e[len(app):].strip() if app and e.lower().startswith(app.lower() + " ") else e


def phone(shown):
    """The phone frame's fills from the first displayed row ({} = no rows). Each 'Why' line only when the row has its value."""
    if not shown:
        return {}
    rs = shown[0][0]
    lead = rs[0]
    ev, pl, mk, sc, of, par = (lead.get(k) or {} for k in ("event", "player", "market", "scout", "offer", "parity"))
    app, line, side = of.get("platform_label") or "", _num(of.get("line")), _side(lead)
    p, be, l10, proj = _pct(sc.get("p_side")), _pct(par.get("be")), _l10(lead), sc.get("projection")
    why = []
    if isinstance(proj, (int, float)) and not isinstance(proj, bool) and proj > 0:
        why.append(("Projection", f"{float(proj):.1f} vs {line}"))
    if l10 and l10[1]:
        why.append(("Last 10 at this line", f"{l10[0]} / {l10[1]} {side}"))
    if be:
        e = _entry_short(par.get("entry"), app)
        why.append((f"Break-even{', ' + e if e else ''}", f"{be}%"))
    other = next((r for r in rs[1:] if (r.get("offer") or {}).get("platform") != of.get("platform")
                  and (r.get("offer") or {}).get("line") is not None), None)
    if other:
        why.append((f'{(other.get("offer") or {}).get("platform_label") or ""} line', _num((other.get("offer") or {}).get("line"))))
    # The brief's Why list is exactly these four (critic round 6 removed round 5's Stake / Verdict row: a members-only stake on a live
    # row is product given away, access rule 0.4). The other app's line carries class "oa" (hidden in the >=1024 phone, rulebook D21).
    g = sc.get("grade") or ""
    prop = f"{side} {line} {mk.get('stat_label') or ''} · {mk.get('period_label') or ''}"
    sr = (f"Example prop card: {pl.get('name')}, {prop.replace(' · ', ', ')} on {app}, model estimate {p}% at the {line} line, grade "
          f"{_grade_text(g, side)}." + "".join(f" {k}: {v}." for k, v in why))
    return {
        "PH_MATCH": esc(ev.get("label") or ""), "PH_WHO": esc(pl.get("name")),
        "PH_PROP": esc(prop), "PH_APP": esc(app),
        "PH_LINE": esc(line), "PH_P": esc(p), "PH_G": esc(_grade_text(g, side)), "PH_GCLS": gcls(g),
        "PH_METER": _meter(sc.get("p_side")),
        "PH_WHY": "".join(f'<li{" class=oa" if other and i == len(why) - 1 else ""}><span>{esc(k)}</span><b>{esc(v)}</b></li>'
                          for i, (k, v) in enumerate(why)),
        "PH_SR": esc(sr),
    }


def gap_panel(pick, skip=None):
    """The 'apps disagree' panel from the first row in rule order whose two apps list different lines ({} = no panel; never
    chosen for clearing its break-even, critic round 3). skip = the phone's player key: another player's gap leads when there is
    one, so the page never repeats one play in every section (critic round 2)."""
    for rs, gap, _m in sorted(pick, key=lambda x: 1 if skip and (x[0][0].get("player") or {}).get("key") == skip else 0):
        plats = {(r.get("offer") or {}).get("platform") for r in rs}
        if not gap or len(plats) < 2:
            continue
        lead = rs[0]
        mk, pl, of, sc = (lead.get(k) or {} for k in ("market", "player", "offer", "scout"))
        two = _by_app(rs)[:2]
        tiles = []
        for r in two:
            o = r.get("offer") or {}
            mv = o.get("moved_from")
            tiles.append(f'<div class="lt"><span>{esc(o.get("platform_label"))}</span><b>{esc(_num(o.get("line")))}</b>'
                         + (f'<small>Opened {esc(_num(mv))}</small>' if mv is not None else "") + '</div>')
        ls = [float((r.get("offer") or {}).get("line")) for r in two]
        d = f"{abs(ls[0] - ls[1]):.1f}"
        pick_t = f"{_side(lead)} {_num(of.get('line'))} on {of.get('platform_label')}"
        sr = (f"Example: {pl.get('name')}, {mk.get('stat_label')} {mk.get('period_label')}. "
              + ", ".join(f'{(r.get("offer") or {}).get("platform_label")} line {_num((r.get("offer") or {}).get("line"))}' for r in two)
              + f". Line gap {d}. {pick_t}: {_pct(sc.get('p_side'))}% model estimate.")
        return {"GAP_KEY": pl.get("key"), "GAP_WHO": esc(f"{pl.get('name')} · {mk.get('stat_label')} · {mk.get('period_label')}"), "GAP_TILES": "".join(tiles),
                "GAP_D": d, "GAP_PICK": esc(pick_t), "GAP_P": esc(_pct(sc.get("p_side"))), "GAP_METER": _meter(sc.get("p_side")),
                "GAP_SR": esc(sr)}
    return {}


def slip_real(pick, skip=None):
    """The Slip Studio stage's real card: the first lettered frame row in rule order other than the phone's (the first row) and,
    when another exists, other than skip (the gap panel's player) - so the page never repeats one play everywhere. Never chosen by
    grade or estimate (critic round 3: no merit-picked play on the free page)."""
    cands = [rs[0] for rs, _g, _m in (pick[1:] or pick)
             if (rs[0].get("scout") or {}).get("grade") and (rs[0].get("scout") or {}).get("p_side") is not None]
    if not cands:
        return {}
    best = next((r for r in cands if skip is None or (r.get("player") or {}).get("key") != skip), cands[0])
    pl, mk, sc, of = (best.get(k) or {} for k in ("player", "market", "scout", "offer"))
    return {"SS_WHO": esc(pl.get("name")), "SS_PROP": esc(f"{_side(best)} {_num(of.get('line'))} {mk.get('stat_label')}"),
            "SS_PER": esc(mk.get("period_label") or ""), "SS_P": esc(_pct(sc.get("p_side"))), "SS_G": esc(sc.get("grade")),
            "SS_GCLS": gcls(sc.get("grade"))}


ICONS = {"cs2": '<svg viewBox="0 0 16 16" aria-hidden="true"><circle cx="8" cy="8" r="5.25"/><path d="M8 1.5v4M8 10.5v4M1.5 8h4M10.5 8h4"/></svg>',
         "lol": '<svg viewBox="0 0 16 16" aria-hidden="true"><path d="M8 1.75l5.4 3.12v6.26L8 14.25l-5.4-3.12V4.87z"/></svg>',
         "nba": '<svg viewBox="0 0 16 16" aria-hidden="true"><circle cx="8" cy="8" r="6.25"/><path d="M1.75 8h12.5M8 1.75v12.5M3.6 3.6c2.3 2.3 2.3 6.5 0 8.8M12.4 3.6c-2.3 2.3-2.3 6.5 0 8.8"/></svg>',
         "tennis": '<svg viewBox="0 0 16 16" aria-hidden="true"><circle cx="8" cy="8" r="6.25"/><path d="M3.3 3.7c2.5 2.3 2.5 6.3 0 8.6M12.7 3.7c-2.5 2.3-2.5 6.3 0 8.6"/></svg>'}


LOCK = ('<svg class="lk" viewBox="0 0 16 16" aria-hidden="true"><rect x="3" y="7" width="10" height="7" rx="1.5"/>'
        '<path d="M5.5 7V5a2.5 2.5 0 015 0v2"/></svg>')


def slip_cards(real):
    """(board cards, slip slots): the real CS2 card first (its value labelled 'model estimate'), then the examples (the role on the
    name line: 'NBA guard', 'LoL mid', 'Tennis'; the stage's EXAMPLE tag and caption say what they are, critic round 3 cut the
    per-card chips). An example's value slot is a lock only (never a value in the page source) and it carries no meter. Each board
    card sits in a box whose dashed 'Added to slip' outline shows once the card has flown, so the end frame never repeats the four
    cards side by side; each slot holds a copy of its card (the still page shows the final frame: every slot filled)."""
    cards = [f'<span class="si">{ICONS["cs2"]}</span><span class="sw"><b>{real["SS_WHO"]}</b>'
             f'<small>{real["SS_PROP"]}{" · " + real["SS_PER"] if real["SS_PER"] else ""}</small></span>'
             f'<span class="sv"><span class="sp"><span><b>{real["SS_P"]}%</b><i class="gb {real["SS_GCLS"]}">{real["SS_G"]}</i></span>'
             f'<small>model estimate</small></span></span>']
    for sp, who, prop, per in PLACEHOLDERS:
        cards.append(f'<span class="si">{ICONS[sp]}</span><span class="sw"><b>{who}</b>'
                     f'<small>{prop}{" · " + per if per else ""}</small></span>'
                     f'<span class="sv mo">{LOCK}</span>')
    cls = lambda i: "sc" if i == 0 else "sc ph"          # noqa: E731
    # a card that has moved keeps its place under a lighter veil with an "In slip" mark (critic round 7: moved, not missing)
    insl = ('<span class="insl"><svg viewBox="0 0 16 16" aria-hidden="true"><path d="M3 8.5l3.2 3L13 4.5"/></svg>'
            '<span class="insl-t">In slip</span></span>')
    board = "".join(f'<div class="sbx" data-i="{i}"><div class="{cls(i)}">{c}</div>{insl}</div>' for i, c in enumerate(cards))
    slots = "".join(f'<div class="slot" data-i="{i}"><div class="{cls(i)}">{c}</div></div>' for i, c in enumerate(cards))
    return board, slots


def feeds_label(shown):
    """(board subtitle, line column header) from the apps the SHOWN rows list (critic round 2: never "each app's own line" over one
    app): two or more apps -> ('PrizePicks + Underdog, graded at each app's own line', 'Line by app'); one -> ("Graded at
    Underdog's line", 'Line'); none -> ('', 'Line')."""
    have = {}
    for rs, _g, _m in shown:
        for r in rs:
            of = r.get("offer") or {}
            if of.get("platform") and of.get("line") is not None:
                have.setdefault(of.get("platform"), of.get("platform_label") or of.get("platform"))
    names = [have[k] for k in sorted(have, key=lambda k: (APP_ORDER.get(k, 9), k))]
    if len(names) > 1:
        return " + ".join(names) + ", graded at each app’s own line", "Line by app"
    if names:
        return f"Graded at {names[0]}’s line", "Line"
    return "", "Line"


def fallback_board():
    """The saved board (FALLBACK), parsed once per file change; None when missing or unreadable."""
    try:
        mt = FALLBACK.stat().st_mtime
    except OSError:
        return None
    hit = _STATE["last"].get(("fallback",))
    if hit and hit[0] == mt:
        return hit[1]
    try:
        doc = json.loads(FALLBACK.read_text(encoding="utf-8"))
    except Exception:
        return None
    _STATE["last"][("fallback",)] = (mt, doc)
    return doc


# ------------------------------------------------------------------------------------------------------------- the map bars

# The CS2 panel ("Built for CS2, not bolted on."): one real board player's HLTV kills per map, picked by a fixed rule (pool_subject):
#   candidates = the LIVE board's letter-graded standard CS2 Kills Maps 1-2 props that lock after the board's time and after now (never the saved
#   board: its line is not current), one per player per match, the lettered Underdog line first;
#   order = soonest lock, then the player's name (case-insensitive), then the event id;
#   the subject = the first candidate whose HLTV per-map totals (hltv_maps.for_player: exact HLTV id via hltv._player_ids, the
#   same read and 15-min cache the member player card uses) hold >= POOL_MIN_MAPS current-pool maps with >= POOL_MIN_N maps
#   each in the 12-month window; the panel shows the top POOL_SHOW of those by maps played, drawn as thin bars by kills per map
#   (highest first, the top bar cyan, the rest muted).
# HLTV only (owner 2026-11-20), never BO3.gg; a map missing a value is left out, never shown as 0. The current pool is
# hltv_maps.pool_for (the match's HLTV veto pool, else the last 7 days of HLTV vetoes, else Active Duty), as on the player card.
# Reads: the background builder (fetch=True) may ask hltv_maps.for_player for at most POOL_TRIES uncached players per build (its own
# single flight, bounded read slots, failures kept FAIL_TTL), and stops reading at the first failed read; a visitor's request (fetch=False) only peeks at cached answers. No
# subject, a read older than POOL_MAX_AGE_H, or any error: the panel is left out (the page still serves).
POOL_MIN_MAPS = 4
POOL_MIN_N = 8
POOL_SHOW = 7                      # the played pool, up to 7 maps (critic round 6)
POOL_TRIES = 8
POOL_MAX_AGE_H = 24


def _pool_candidates(board):
    """[(lock, record)] by the rule above (lettered Kills Maps 1-2, standard, ok, lock after the board's time), one per player per match."""
    recs = (board or {}).get("records") or []
    at = _ts((board or {}).get("board_at"))
    now = datetime.now(timezone.utc)
    best = {}
    for r in recs:
        sc, mk, ev, pl, of = r.get("scout") or {}, r.get("market") or {}, r.get("event") or {}, r.get("player") or {}, r.get("offer") or {}
        line = of.get("line")
        if (mk.get("stat") != "kills" or mk.get("period") != "maps12" or mk.get("line_type") != "standard" or not sc.get("grade")
                or (r.get("state") or {}).get("kind") != "ok" or _sold_only(sc) or not pl.get("name") or isinstance(line, bool)
                or not isinstance(line, (int, float)) or line <= 0):
            continue
        lock = _ts(ev.get("lock_utc") or ev.get("start_utc"))
        if lock is None or (at and lock <= at) or lock <= now:      # a kept (older) board never shows a match that has locked
            continue
        k = (ev.get("id"), pl.get("key") or pl.get("name"))
        rank = 0 if of.get("platform") == "underdog" else 1
        if k not in best or rank < best[k][0]:
            best[k] = (rank, lock, r)
    out = [(lock, r) for _rk, lock, r in best.values()]
    out.sort(key=lambda x: (x[0], str((x[1].get("player") or {}).get("name")).lower(), str((x[1].get("event") or {}).get("id"))))
    return out


def _pool_maps(doc, pool):
    """The current-pool maps of an HLTV doc with >= POOL_MIN_N maps and real totals: [(key, kills, maps)], most maps first."""
    win = (((doc or {}).get("windows") or {}).get("12m") or {}).get("maps") or {}
    out = []
    for k in pool:
        t = win.get(k) or {}
        n, kills = t.get("maps"), t.get("kills")
        if (isinstance(n, int) and not isinstance(n, bool) and isinstance(kills, int) and not isinstance(kills, bool)
                and n >= POOL_MIN_N and kills > 0):
            out.append((k, kills, n))
    out.sort(key=lambda x: (-x[2], -x[1] / x[2], x[0]))
    return out


def _match_id(r):
    """The board row's own match id (workspace_api's index: the row the member card reads), or None."""
    try:
        import workspace_api
        of = r.get("offer") or {}
        x = (workspace_api._SNAP.get("index") or {}).get((of.get("platform"), str(of.get("offer_id"))))
        return (x or {}).get("match_id")
    except Exception:
        return None


def _read_at(key):
    """When the cached HLTV answer under key was read (aware datetime), or None."""
    try:
        import hltv
        st = hltv.read_status(key) or {}
        return _ts(st.get("as_of")) if st.get("state") != "failed" else None
    except Exception:
        return None


def pool_subject(board, fetch):
    """(record, doc, maps, pool keys, read time) for the module by the rule above, or None. fetch=False: cached answers only."""
    import hltv
    import hltv_maps
    tries = 0
    now = datetime.now(timezone.utc)
    for _lock, r in _pool_candidates(board):
        pl = r.get("player") or {}
        nick, team = pl.get("name"), pl.get("team") or None
        key = hltv_maps._key(nick, team)
        doc = hltv._peek(key)
        memo = _STATE["last"].get(("pool",))
        if doc is hltv.MISS and not fetch and memo and memo[0] == key:
            doc = memo[1]                                # the last subject's answer (hltv's 15-min cache may have lapsed while idle)
        if doc is hltv.MISS:
            if not fetch or tries >= POOL_TRIES:
                continue
            tries += 1
            doc = hltv_maps.for_player(nick, team)
            if not isinstance(doc, dict) or doc.get("state") == "unavailable":
                tries = POOL_TRIES                       # HLTV is failing: no more reads this build (the rest of the page is not held up)
        if not isinstance(doc, dict) or doc.get("state") != "ok" or not doc.get("hltv_id") or doc.get("source") != "HLTV":
            continue
        read = _read_at(key)
        if read is None or (now - read).total_seconds() > POOL_MAX_AGE_H * 3600:
            continue
        pool, _src = hltv_maps.pool_for(_match_id(r))
        maps = _pool_maps(doc, pool)
        if len(maps) >= POOL_MIN_MAPS:
            _STATE["last"][("pool",)] = (key, doc)
            return r, doc, maps[:POOL_SHOW], pool, read
    return None


def pool_module(board, fetch):
    """The fills for the map bars ({} = no panel): kills per map, highest first; bar length = kills per map / the top map's."""
    try:
        got = pool_subject(board, fetch)
        if not got:
            return {}
        import hltv_maps
        r, doc, maps, _pool, _read = got
        pl = r.get("player") or {}
        rows = sorted(((k, kills / n) for k, kills, n in maps), key=lambda x: (-x[1], x[0]))
        top = rows[0][1]
        bars = "".join(f'<li{" class=top" if i == 0 else ""}><span>{esc(hltv_maps.display(k))}</span>'
                       f'<span class="kb"><span><i style="transform:scaleX({v / top:.3f})"></i></span></span><b>{v:.1f}</b></li>'
                       for i, (k, v) in enumerate(rows))
        sr = (f"Example: {pl.get('name')}, HLTV kills per map over the past year: "
              + ", ".join(f"{hltv_maps.display(k)} {v:.1f}" for k, v in rows) + ".")
        return {"POOL_WHO": esc(pl.get("name")), "POOL_BARS": bars, "POOL_SR": esc(sr)}
    except Exception:
        return {}


# ----------------------------------------------------------------------------------------------------------------- the reviews

def _sentences(s):
    return [x.strip() for x in re.split(r"(?<=[.!?])\s+", str(s or "").strip()) if x.strip()]


# critic round 4 (reverses D38): complete reviews first; when fewer than FEATURE_N are complete, an excerpt fills the row. An excerpt
# quotes whole sentences only (5+ words); critic round 6: it carries an ellipsis inside the quote marks on each side where sentences were
# left out (wall), and its caption links the full review on /reviews.


def curly(s):
    """Typographic apostrophes (rulebook 3): a straight ' between two letters becomes a right single quote. Run BEFORE esc() (esc
    turns ' into &#x27;)."""
    return re.sub(r"(?<=\w)'(?=\w)", "’", str(s or ""))


def featured(doc):
    """The flag-off pages' FEATURE_N cards: the first ones of _ranked (rule below)."""
    return _ranked(doc)[:FEATURE_N]


def _ranked(doc):
    """[(review, quote, cut, old)] by the stated rule: reviews that talk about using the product. A review with photos (slips) or
    shouting is not featured; a sentence with money / result / betting / guarantee talk is never quoted (cut = a sentence was left
    out: the quote is one run of consecutive whole sentences, and the card links the full review). Order: complete reviews first
    (the most product talk, then the longest); excerpts only fill the row up to FEATURE_N; fewer candidates = fewer cards. Different dates are preferred when the reviews have them. A review
    that names the site's old brand (_OLD_BRAND) is never featured (it stays on /reviews). old is always False (kept for callers)."""
    out = []
    for r in (doc or {}).get("reviews") or []:
        text = f'{r.get("title") or ""} {r.get("body") or ""}'
        letters = [c for c in text if c.isalpha()]
        shouting = len(letters) > 12 and sum(c.isupper() for c in letters) / len(letters) > .6
        if r.get("photos") or shouting:
            continue
        sents = _sentences(r.get("body"))
        kept, runs = [], []                              # an excerpt is ONE run of consecutive sentences (never two joined over a gap)
        for x in sents:
            if _MONEY.search(x):
                kept = []
            else:
                if not kept:
                    runs.append(kept)
                kept.append(x)
        run = max(runs, key=lambda k: (len(_PRODUCT.findall(" ".join(k))), len(" ".join(k))), default=[])
        quote = " ".join(run)
        cut = len(run) < len(sents)
        hits = len(_PRODUCT.findall(quote))
        if not hits or len(quote.split()) < 5 or _OLD_BRAND.search(f'{text} {r.get("name") or ""}'):
            continue
        out.append((cut, -hits, -len(quote), r, quote))
    out.sort(key=lambda x: x[:3])

    def by_date(xs):                                     # one review per date first (when the dates differ), then the rest in order
        first, rest, days = [], [], set()
        for x in xs:
            d = str(x[3].get("created") or "")[:10]
            (rest if d in days else first).append(x)
            days.add(d)
        return sorted(first + rest, key=lambda x: x[:3]) if len(first) > 1 else xs
    whole = by_date([x for x in out if not x[0]])
    pick = whole + by_date([x for x in out if x[0]])  # complete reviews first; an excerpt only fills the row
    return [(r, q, cut, False) for cut, _h, _n, r, q in pick]


def wall(doc, stars=False):
    """(head html, cards html, review count, average or None). Handles are left off (owner brief: no member names on the sales page);
    each card says 'Paying member, <date>'. The average shows only from 10 reviews. The head links to /reviews. stars (the
    2026-12-01 upgrade pass only): each card leads with that review's own star count - read from the review, never assumed."""
    s = (doc or {}).get("summary") or {}
    n = int(s.get("count") or 0)
    if not n:
        return "", "", 0, None
    avg = s.get("average")
    avg = float(avg) if n >= 10 and avg is not None else None
    cards = []
    for r, quote, cut, _old in featured(doc):
        d = _ts(r.get("created"))
        more = ' <a class="tl" href="/reviews">Full review</a>' if cut else ""
        # an excerpt is always a run of whole sentences, so it prints with no ellipsis (critic round 7: ". …" read as a broken cut);
        # the card's "Full review" link says there is more
        st = ""
        if stars and isinstance(r.get("stars"), int) and 1 <= r["stars"] <= 5:
            st = (f'<p class="rq-st"><span aria-hidden="true">{"★" * r["stars"]}<i>{"★" * (5 - r["stars"])}</i></span>'
                  f'<span class="sr-only">Rated {r["stars"]} out of 5</span></p>')
        cards.append(f'<li><figure class="rq">{st}<blockquote><p>&ldquo;{esc(curly(quote))}&rdquo;</p></blockquote>'
                     f'<figcaption>Paying member, {esc(_date(d))}{more}</figcaption></figure></li>')
    head = (f"from {n} reviews, all published" if avg is not None else "reviews, all published")
    return head, "".join(cards), n, avg


# --------------------------------------------------------------------------------------------------------------------- build

def sports_on():
    try:
        import ui_v3
        return ui_v3.sports_on().split()
    except Exception:
        return list(SPORTS)


def _list(names):
    return names[0] if len(names) < 2 else ", ".join(names[:-1]) + " and " + names[-1]


def _origin(v):
    v = (v or "").strip().rstrip("/")
    return v if re.match(r"^https://[A-Za-z0-9.-]+(:\d+)?$", v) else ""


def public_base():
    """The origin the landing's canonical / og:url / og:image / twitter:image name, never the request's Host header (the page is one
    cached body for everyone): LANDING_PUBLIC_URL (the brand's own domain, e.g. https://propsgrader.com - a landing-only setting, so
    Whop sign-in keeps PUBLIC_URL and its registered callback), else PUBLIC_URL. '' when neither is a valid https origin (the
    absolute-URL tags are then left out). SCOUT_SEO on (seo-1210): LANDING_PUBLIC_URL, else the brand domain (seo.BRAND) - never
    the Render host, so the canonical is right even before the setting exists."""
    if _seo_on():
        import seo
        return seo.base()
    return _origin(os.environ.get("LANDING_PUBLIC_URL")) or _origin(os.environ.get("PUBLIC_URL"))


def _seo_on():
    try:
        import seo
        return seo.on()
    except Exception:
        return False


# The Whop Pixel (owner 2026-12-18 "install it": Whop Ads refuses an ad to propsgrader.com without it). Whop's own snippet
# (docs.whop.com/developer/ads/pixel), scoped to the owner's account, on the public landing page only - never a member page.
# A browser that sends Global Privacy Control or Do Not Track loads nothing. SCOUT_WHOP_PIXEL=0 = the page of before.
WHOP_PIXEL_ACCOUNT = "biz_DUcXFafFOEEKqo"
WHOP_PIXEL_HOST = "https://t.whop.tw"
# The pixel links its visitor to a whop.com page by itself, never to a page of ours. A tap on a plan button that leads to our pay page hands the same
# id over (pay.py takes it from there), so an ad is credited with a sale made there too. The address is as before half a second later.
PIXEL_PAY = ('document.addEventListener("click",function(e){var a=e.target.closest&&e.target.closest(\'a[href^="/pay?"]\'),'
             'm=/(?:^|; )_wuid=(wuid_[A-Za-z0-9_-]{1,128})(?:;|$)/.exec(document.cookie),h=a&&a.getAttribute("href");'
             'if(!h||!m||h.indexOf("wuid=")>0)return;a.setAttribute("href",h+"&wuid="+m[1]);'
             'setTimeout(function(){a.setAttribute("href",h)},500)},true);')
WHOP_PIXEL = ('<script>if(!(navigator.globalPrivacyControl||navigator.doNotTrack==="1"||window.doNotTrack==="1")){'
              '!function(w,d,s,u,n,a,b){if(w[n])return;a=w[n]={q:[],t:+new Date,s:[],o:u,track:function(){a.q.push([+new Date]'
              '.concat([].slice.call(arguments)))},setScope:function(){a.s=[].slice.call(arguments).filter(function(x){return '
              'typeof x==="string"});a.q.push([+new Date,"setScope"].concat(a.s))},scope:function(){var c=[].slice.call(arguments);'
              'return{track:function(){a.q.push([+new Date].concat([].slice.call(arguments)).concat([{__scope:c}]))}}}};'
              'b=d.createElement(s);b.async=1;b.src=u+"/s.js";d.getElementsByTagName(s)[0].parentNode.insertBefore(b,'
              'd.getElementsByTagName(s)[0])}(window,document,"script","%s","whop");'
              'whop.setScope("%s");whop.track("page");%s}</script>' % (WHOP_PIXEL_HOST, WHOP_PIXEL_ACCOUNT, PIXEL_PAY))


def whop_pixel_on(env=None):
    env = os.environ if env is None else env
    return (env.get("SCOUT_WHOP_PIXEL") or "1").strip().lower() not in ("0", "false", "off", "no")


# The pay page lives on PUBLIC_URL, where the sign-in cookie is, so a plan button on the brand domain leads to another address. The first finger or
# pointer on such a button opens that connection early. Only the connection: nothing of ours and nothing of Whop's is loaded ahead.
PAY_WARM = ('<script>(function(o){var n=["pointerover","touchstart","focusin"];if(location.origin===o)return;function f(e){'
            'if(!e.target.closest||!e.target.closest(\'a[href^="/pay?"]\'))return;n.forEach(function(x){removeEventListener(x,f,true)});'
            'var l=document.createElement("link");l.rel="preconnect";l.href=o;document.head.appendChild(l)}'
            'n.forEach(function(x){addEventListener(x,f,{capture:true,passive:true})})})("%s")</script>')


def _warm_pay(out):
    """A page with a button to /pay, with PAY_WARM as the last thing in it; without such a button or without PUBLIC_URL the same bytes."""
    home = _origin(os.environ.get("PUBLIC_URL"))
    if not home or b'href="/pay?' not in out or b"</body>" not in out:
        return out
    head, tail = out.rsplit(b"</body>", 1)
    return head + (PAY_WARM % home).encode("utf-8") + b"</body>" + tail


def _pixel(out):
    """The landing bytes with the Whop Pixel as the last thing in <head> (once); flag off or no </head>: the same bytes."""
    if not whop_pixel_on() or b"</head>" not in out or b"t.whop.tw" in out:
        return out
    return out.replace(b"</head>", WHOP_PIXEL.encode("utf-8") + b"</head>", 1)


@functools.lru_cache(maxsize=32)
def _pixel_page_cached(out):
    head = out.find(b"</head>")
    if head < 0 or b"t.whop.tw" in out:
        return out
    first = out.find(b"<script", 0, head)                  # above the page's other scripts; none in <head> = last thing in it
    i = first if first >= 0 else head
    return out[:i] + WHOP_PIXEL.encode("utf-8") + out[i:]


def pixel_page(out):
    """A public page other than the landing (sport pages, /reviews, /terms, /privacy, /contact) with the Whop Pixel once in <head>,
    above its other scripts (owner 2026-12-18). One bytes object per page body; flag off or no </head>: the same bytes."""
    out = _warm_pay(out)
    return _pixel_page_cached(out) if whop_pixel_on() else out


def _seo(out):
    """SCOUT_SEO on: the built page + JSON-LD, icon links and the footer's sport links (seo.landing_extras); off: the same bytes.
    Every landing build ends here, so the Whop Pixel (flag SCOUT_WHOP_PIXEL) is added here too."""
    out = _pixel(_warm_pay(out))
    if not _seo_on():
        return out
    try:
        import seo
        return seo.landing_extras(out)
    except Exception:
        return out


def weekly_url(srv):
    try:
        return srv.landing_weekly_url()
    except Exception:
        return WEEKLY_URL


WEEKLY_URL = plans.default_checkout(plans.get("weekly"))


def _sport_sub(sp):
    """'CS2, LoL, NBA, NFL, soccer and tennis' (mid-sentence: soccer / tennis lower case)."""
    return _list([LABEL[s] if s in ("cs2", "lol", "nba", "nfl") else LABEL[s].lower() for s in sp])


# -------------------------------------------------------------------------------------------------------------- the ad page

def demo_data():
    """The saved example (web/v3/landing-demo.json) plus the published payout tables Slip Studio uses (payout_reference.py: never
    typed into the file or the script). Only the fields the demo draws; see the file's 'about' for what was left out."""
    d = json.loads(AD_DATA.read_text(encoding="utf-8"))
    d.pop("about", None)
    try:
        import payout_reference as pr
        d["power"] = {str(k): v for k, v in pr.PP_POWER.items()}
        d["flex"] = {str(k): [v.get(0), v.get(1)] for k, v in pr.PP_FLEX.items() if v.get(0) is not None}
    except Exception:
        d["power"], d["flex"] = {}, {}
    return d


def demo_json():
    """The example as an inline JSON script body: '<', '>' and '&' escaped, so no text in it can close the script element."""
    s = json.dumps(demo_data(), ensure_ascii=False, separators=(",", ":"))
    return s.replace("&", "\\u0026").replace("<", "\\u003c").replace(">", "\\u003e")


def ad_reviews(doc):
    """(cards html, review count, average or None) for the carousel: the same featuring rule as the flag-off pages (_ranked), up
    to AD_REVIEWS cards, each review once (by id, and never the same quote twice). Attributed as the landing always does ('Paying
    member, <date>', handles left off: owner brief) with a link to /reviews, where the full review is stored and shown."""
    s = (doc or {}).get("summary") or {}
    n = int(s.get("count") or 0)
    if not n:
        return "", 0, None
    avg = s.get("average")
    avg = float(avg) if n >= 10 and avg is not None else None
    cards, ids, quotes = [], set(), set()
    for r, quote, cut, _old in _ranked(doc):
        key, q = r.get("id"), re.sub(r"\W+", " ", quote).strip().lower()
        if (key is not None and key in ids) or q in quotes:
            continue
        ids.add(key)
        quotes.add(q)
        d = _ts(r.get("created"))
        cards.append(f'<li class="lad-rv"><figure><blockquote><p>&ldquo;{esc(curly(quote))}&rdquo;</p></blockquote>'
                     f'<figcaption><span>Paying member{", " + esc(_date(d)) if d else ""}</span>'
                     f'<a href="/reviews">{"Read the full review" if cut else "On the Reviews page"}</a></figcaption></figure></li>')
        if len(cards) >= AD_REVIEWS:
            break
    return "".join(cards), n, avg


def build_ad(srv, join_url, fetch=True):
    """The ad-visitor page (SCOUT_LANDING_AD). Reads the reviews answer only (no board, no HLTV): every product number on it is
    the dated saved example inlined by _template. Same capacity rule as every variant: one prebuilt bytes object."""
    inp = _inputs(srv, fetch, board=False)
    sp = sports_on()
    cards, nrv, avg = ad_reviews(inp["reviews"])
    base = public_base()
    data = demo_data()
    grid = plans.grid_html({"monthly": join_url, "weekly": weekly_url(srv)})
    fill = {
        "JOIN_URL": esc(join_url),
        "BASE": esc(base),
        "SPORT_PILL": esc(" · ".join(LABEL[s] for s in sp)),
        "SPORT_LONG": esc(_list([LONG[s] if s in ("cs2", "lol", "nba", "nfl") else LONG[s].lower() for s in sp])),
        "SPORT_CHIPS": "".join(f"<li>{esc(LONG[s])}</li>" for s in sp),
        "EX_LABEL": esc(f"Saved example · {data.get('date', '')} · {data.get('scope', '')}"),
        "EX_DATE": esc(data.get("date", "")),
        # the plan cards: plans.py only (the prices read from Whop's checkout pages; Weekly, Monthly, Yearly by default)
        "PLAN_GRID": grid,
        "PLANS_DATE": esc("checked " + _date(_ts(plans.VERIFIED_ON + "T00:00:00Z"))),
        "RV_CARDS": cards, "RV_N": str(nrv),
        # "·&nbsp;": the summary link is a flex box, which drops an ordinary space at the end of its first item ("4.8 ·12", 2026-12-01)
        "RV_SUM": (f'<span aria-hidden="true">★&nbsp;{avg:.1f} ·&nbsp;</span><span class="sr-only">Rated {avg:.1f} out of 5 from </span>'
                   f'{nrv} member reviews, all published' if avg is not None else f"{nrv} member reviews, all published"),
    }
    out = _template()
    for name, on in (("BASE", bool(base)), ("REVIEWS", bool(cards)), ("PLANS", bool(grid))):
        out = re.sub(rf"<!--if:{name}-->(.*?)<!--/if:{name}-->", (lambda m: m.group(1)) if on else "", out, flags=re.S)
    out = re.sub(r"\{\{([A-Z_0-9]+)\}\}", lambda m: fill.get(m.group(1), ""), out)
    return _seo(out.encode("utf-8"))


def build(srv, join_url, fetch=True):
    """The page bytes from the inputs above. Pure assembly: escaping, no computation beyond counting. join_url = the Monthly
    checkout every Join button opens (server.landing_monthly_url; never the free trial, owner 2026-11-30)."""
    if ad_enabled():
        return build_ad(srv, join_url, fetch)
    if multi3_enabled():
        try:
            import landing_multi3
            return landing_multi3.build(srv, join_url, fetch)
        except Exception:                             # the third pass never takes the landing down: the 2026-12-12 page serves
            pass
    if multi2_enabled():
        try:
            import landing_multi2
            return landing_multi2.build(srv, join_url, fetch)
        except Exception:                             # the second pass never takes the landing down: the 2026-12-10 page serves
            pass
    if multi_enabled():
        try:
            import landing_multi
            return landing_multi.build(srv, join_url, fetch)
        except Exception:                             # the new page never takes the landing down: the prior page serves
            pass
    inp = _inputs(srv, fetch)
    sp = sports_on()
    live = open_only(inp["board"])                    # live rows only while their match has not started (never a stale line)
    live_rows, _at, live_n = _rows(live, n=10 ** 6) if live else ([], None, 0)
    board, saved = live, False
    pick, hl = frame_pick(live) if live else ([], False)
    if len(pick) < FRAME_MIN:                         # too few live rows: the saved board (dated), through the same code
        fb = fallback_board()
        fpick, fhl = frame_pick(fb) if fb else ([], False)
        if len(fpick) >= FRAME_MIN or (fpick and not pick):
            board, pick, hl, saved = fb, fpick, fhl, True
    head, cards, nrv, avg = wall(inp["reviews"], stars=True) if pro_enabled() else wall(inp["reviews"])
    shown = pick                                      # frame_pick puts the highlighted (phone) row first
    gap_src = live_rows or (_rows(board, n=10 ** 6)[0] if pick else [])     # the gap panel and map bars read the live board first
    skip = (shown[0][0][0].get("player") or {}).get("key") if shown else None
    ph, gp = phone(shown), gap_panel(gap_src, skip)
    real = slip_real(pick, gp.pop("GAP_KEY", None))
    cards_ss = slip_cards(real) if real else ("", "")
    pm = pool_module(live, fetch) if live_rows else {}  # live board only: the saved board's line is not current
    base = public_base()
    bdate = _date(_ts((board or {}).get("board_at"))) if pick else ""
    more_n = live_n - len(shown) if (pick and not saved and live_n >= MORE_MIN) else 0   # the saved file is not a board: no count
    fsub, flh = feeds_label(shown)
    grid = plans.grid_html({"monthly": join_url, "weekly": weekly_url(srv)})
    pro = pro_enabled()
    pro_tabs, pro_panels = pro_sports(sp) if pro else ("", "")
    fill = {
        "JOIN_URL": esc(join_url),
        "WEEKLY_URL": esc(weekly_url(srv)),
        "PRICE_M": esc(PRICE_M), "PRICE_W": esc(PRICE_W),
        # owner 2026-11-30 ("3 tops"): Weekly, Monthly, Yearly as plain checkout link cards (registry order, escaped)
        "PLAN_GRID": grid, "PLAN_WORDS": esc(plans.words()),
        "SPORT_SUB": esc(_sport_sub(sp)),
        "SPORT_PILL": esc(" · ".join(LABEL[s] for s in sp)),       # the hero pill (brief 2): "CS2 · LoL · NBA · NFL · Soccer · Tennis"
        "SPORT_LONG": esc(_list([LONG[s] if s in ("cs2", "lol", "nba", "nfl") else LONG[s].lower() for s in sp])),
        # the frame's sidebar: the long name, and the short one the 1024-1279 layout shows (a nav label never truncates)
        "SPORT_NAV": "".join(f'<li{" class=on" if s == "cs2" else ""}><span class="lg">{LONG[s]}</span><span class="sh">{LABEL[s]}</span></li>'
                             for s in sp),
        # How it works (critic round 7): a cropped product fragment above each step, built from what the page already shows - the
        # sport tabs (CS2 on), the phone row's grade + model estimate (blurred placeholder glyphs when there is no row), a locked slot
        "HOW_TABS": "".join(f'<i{" class=on" if s == "cs2" else ""}>{LABEL[s]}</i>' for s in sp),
        "HOW_EST": (f'<i class="gb {ph["PH_GCLS"]}">{ph["PH_G"]}</i><b>{ph["PH_P"]}%</b>{ph["PH_METER"]}' if ph else
                    f'{LOCK}<b class="bl">00.0%</b><span class="mt"><i style="transform:scaleX(0)"></i></span>'),
        "FRAME_ROWS": frame_rows(shown, hl), "FRAME_SR": frame_sr(shown),
        "FRAME_SUB": esc(fsub), "FRAME_LN_H": esc(flh),
        "FRAME_MORE": esc(f"{more_n:,} more graded CS2 props on the member board.") if more_n > 0 else "",
        "FRAME_CAP": esc(f"Example rows from the public sample board{', ' + bdate if bdate else ''}. "
                         "A model estimate is a chance, not a promise."),
        # phones show the phone frame only (one prop, no rows): the caption says so (critic round 6); CSS picks one per width
        "FRAME_CAP_PH": esc(f"Example prop from the public sample board{', ' + bdate if bdate else ''}. "
                            "A model estimate is a chance, not a promise."),
        **ph, **gp, **pm,
        "POOL_ROW": "" if pm else " solo",
        "SS_CARDS": cards_ss[0], "SS_SLOTS": cards_ss[1], "SS_WHO": real.get("SS_WHO", ""),
        "RV_HEAD": head, "RV_CARDS": cards, "RV_N": str(nrv),
        "RV_AVG": f"{avg:.1f}" if avg is not None else "",          # proof chips: the rating, shown only with its count
        # the one rating line beside the Members H2 (brief 8); the story card carries the 6-man post only (critic round 5)
        "RV_LINE": (f'<span aria-hidden="true"><span class="star">★</span>&nbsp;{avg:.1f} ·&nbsp;</span><span class="sr-only">Rated {avg:.1f} out of 5 from </span>'
                    f'{nrv} reviews, all published' if avg is not None else f"{nrv} reviews, all published"),
        "RQS_CLS": f" n{cards.count('<li>')}",
        # "in their words" only over members' own words: with no review card the band holds Prop Grader's post alone (critic round 6)
        "RV_H2": "Members, in their words." if cards else "Members.",
        "RV_BIG": (f'<span class="star" aria-hidden="true">★</span>&nbsp;{avg:.1f}' if avg is not None else str(nrv)),
        "RV_BIG_SR": esc(f"{avg:.1f} out of 5" if avg is not None else str(nrv)),
        "RV_PROOF": esc(f"from {nrv} member reviews. Every review is published, whatever its rating." if avg is not None
                        else "member reviews. Every review is published, whatever its rating."),
        "BASE": esc(base),
        # the 2026-12-01 upgrade pass (pro_enabled): the sport count, the hero's sport chips and the sports switcher
        "SPORT_N": str(len(sp)),
        "SPORT_DOTS": "".join(f'<li data-sp="{s}"><i aria-hidden="true"></i>{esc(LABEL[s])}</li>' for s in sp),
        "SP_TABS": pro_tabs, "SP_PANELS": pro_panels,
    }
    out = _template()
    # optional blocks: <!--if:NAME--> ... <!--/if:NAME--> kept only when NAME has content
    for name, on in (("FRAME", bool(pick)), ("PHONE", bool(ph)), ("GAP", bool(gp)), ("POOL", bool(pm)), ("SLIP", bool(real)),
                     ("REVIEWS", bool(nrv)), ("MEMBERS", bool(nrv)), ("RVCARDS", bool(cards)),
                     ("BASE", bool(base)), ("INSIDE", bool(gp or pm)), ("FMORE", bool(more_n > 0)),
                     ("FEAT", features_enabled()), ("OLDFEAT", not features_enabled()),
                     ("PRO", pro), ("NOPRO", not pro), ("SPORTS", bool(pro_tabs)),
                     ("HERO", hero_enabled()), ("OLDHERO", not hero_enabled()), ("RATING", avg is not None and nrv > 0),
                     ("PLANS", bool(grid))):
        out = re.sub(rf"<!--if:{name}-->(.*?)<!--/if:{name}-->", (lambda m: m.group(1)) if on else "", out, flags=re.S)
    out = re.sub(r"\{\{([A-Z_0-9]+)\}\}", lambda m: fill.get(m.group(1), ""), out)
    return _seo(out.encode("utf-8"))


def page(srv, join_url):
    """The current page bytes (one object per build). Request path: never computes; at most one background rebuild runs."""
    key = (join_url, weekly_url(srv), " ".join(sports_on()), _mt(), os.environ.get("PUBLIC_URL"),
           os.environ.get("LANDING_PUBLIC_URL"), ad_enabled(), plans.cache_key()) + ((_seo_on(),) if _seo_on() else ())
    if multi_enabled():                                 # the apps / books / sports the page names follow their own switches
        import landing_multi
        key += ("multi", tuple(landing_multi.apps()), tuple(landing_multi.books()), os.environ.get("SCOUT_DOTA_ENABLED"))
    if multi2_enabled():                                # + the new sport boards' member switches and the Dota 2 letters switch
        import landing_multi2
        key += ("multi2",) + landing_multi2.switches()
    if multi3_enabled():                                # the third pass: the same inputs, its own page + its rating line (home-proof-1222)
        import landing_multi3
        key += ("multi3", landing_multi3.whop_proof(), landing_multi3.home_hero.flag_on(), landing_multi3.landing_1223.flag_on(),
                landing_multi3.landing_1223.names_on())
    pg = _STATE["page"]
    if pg is None or _STATE["key"] != key:
        with _LOCK:
            if _STATE["page"] is None or _STATE["key"] != key:
                _STATE.update(page=build(srv, join_url, fetch=False), built=time.time(), made=time.time(), key=key)
                _kick(srv, join_url)
        return _STATE["page"]
    age = time.time() - _STATE.get("made", 0.0)
    if age > STALE_S and not _BUILDER["busy"]:
        with _LOCK:
            if time.time() - _STATE.get("made", 0.0) > STALE_S:
                new = build(srv, join_url, fetch=False)
                _STATE["page"] = pg = new if new != _STATE["page"] else _STATE["page"]
                _STATE["made"] = time.time()
    if time.time() - _STATE["built"] > REBUILD_S:
        _kick(srv, join_url)
    return _STATE["page"]


_BUILDER = {"busy": False}


def _kick(srv, join_url):
    with _LOCK:
        if _BUILDER["busy"]:
            return
        _BUILDER["busy"] = True
        _STATE["built"] = time.time()                 # no second kick while this one runs

    def run():
        t0 = time.time()
        try:
            new = build(srv, join_url, fetch=True)
            with _LOCK:
                if _STATE.get("made", 0.0) > t0:
                    return                            # a newer page was made meanwhile: never put an older one back
                if new != _STATE["page"]:
                    _STATE["page"] = new              # identical bytes keep the old object (no re-gzip, same ETag)
                _STATE["built"] = _STATE["made"] = time.time()
        except Exception:
            pass
        finally:
            _BUILDER["busy"] = False
    threading.Thread(target=run, daemon=True, name="landing-v3").start()


def reset():
    """Tests: forget the built page and inputs."""
    _STATE.update(page=None, built=0.0, made=0.0, key=None, board=(None, None), last={})
    _TPL.update(mtime=None, text="")
