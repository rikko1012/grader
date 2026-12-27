"""seo-1210 (owner 2026-12-10: "Now improve our SEO for propsgrader.com"). Search setup for the public pages the esports server
serves on BOTH https://propsgrader.com (the brand domain) and https://cs2-scout.onrender.com (the Render host: Whop sign-in
callback and members keep using it, so it is never redirected).

SCOUT_SEO (server.DEFAULT_ON: on for the running server; Render "0" is the rollback). Off = every route and header below is
exactly as before (the new paths give the unknown-route answer, no X-Robots-Tag is sent, the landing bytes are unchanged).

- canonical base: LANDING_PUBLIC_URL when it is a valid https origin, else https://propsgrader.com (never the Render host and
  never PUBLIC_URL, which stays the Whop sign-in origin);
- X-Robots-Tag (one choke point, server.Handler._write_response): a public page (the signed-out landing at '/', the sport pages,
  /reviews) is indexable on the canonical host only and sends 'noindex' on any other Host; every other answer written through
  _write_response (member board, app pages, /admin, /api, /auth/me, previews, share links, errors) sends 'noindex' on every
  host; static files send nothing. Redirects (Handler.redirect, e.g. /auth/login and the Whop callback's 302) do not pass the
  hook and carry no tag: a 302 is never indexed and robots.txt disallows /auth/, so the callback stays byte-for-byte main's;
- /robots.txt, /sitemap.xml (the public pages on the canonical host, stable lastmod), /favicon.ico, /apple-touch-icon.png,
  /icon-192.png, /icon-512.png, /site.webmanifest (the site icon set in web/icons, favicon-1210);
- the landing gets JSON-LD (Organization, WebSite, SoftwareApplication, FAQPage from its own visible FAQ), icon links and a
  footer row linking the sport pages - added to the built bytes, the template is untouched;
- one public page per sport that is on (/cs2-props ... /tennis-props): what Prop Grader shows for that sport's PrizePicks and
  Underdog props, the markets the member board grades (landing_v3.PRO_SPORTS, the same facts the landing's sports switcher
  prints) and the player card's extras. No live grade, chance, pick or result: those stay members-only.

Capacity: every body is built once per input key and kept (one bytes object; send_shared keys its ETag and gzip on it), so the
request path never computes. Display only: nothing here is read by the grader, stakes, forecasts or settlement."""
import html
import json
import os
import re
import sys
import threading
import time
from pathlib import Path
from urllib.parse import parse_qs, urlsplit

import landing_v3
import plans

ROOT = Path(__file__).resolve().parent
WEB = ROOT / "web" / "seo"
BRAND = "https://propsgrader.com"
# The day the public pages' copy last changed (the sitemap's lastmod): a fixed date, never "now". Bump it with the copy
# (tests/test_seo_1210.py pins a fingerprint of the sport pages' sources to this date: a copy change without a bump fails).
CONTENT_DATE = "2026-12-23"
HOME_DATE = "2026-12-23"                         # the same for the home page alone

# sport key -> path, in the board's order (landing_v3.SPORTS + the expansion sports). Dota has no public page while its letters
# are not live.
SPORT_PATHS = {"cs2": "/cs2-props", "lol": "/lol-props", "nba": "/nba-props", "nfl": "/nfl-props",
               "soccer": "/soccer-props", "tennis": "/tennis-props"}

# The 1Time Esports accounts the owner's vault names (00-Inbox/1Time Handoff 2026-10-22.md: website, X @1timeesports, TikTok
# @1timeesportss) and the Whop store the plans are sold on. Prop Grader is "by 1Time Esports" (the landing footer), so they sit on
# the parent organisation, never as Prop Grader's own profiles.
PARENT = {"name": "1Time Esports", "url": "https://1timeesports.com",
          "sameAs": ["https://x.com/1timeesports", "https://www.tiktok.com/@1timeesportss", "https://whop.com/1timeesports/"]}

ICONS = {"/favicon.ico": ("favicon.ico", "image/x-icon"), "/apple-touch-icon.png": ("apple-touch-icon.png", "image/png"),
         "/apple-touch-icon-precomposed.png": ("apple-touch-icon.png", "image/png"),
         "/icon-192.png": ("icon-192.png", "image/png"), "/icon-512.png": ("icon-512.png", "image/png")}
TEXT_ROUTES = ("/robots.txt", "/sitemap.xml", "/site.webmanifest", "/llms.txt")
# legal-1210: the legal pages (legal.py serves them on every host, with or without this module) and the day their copy last changed
LEGAL_PATHS = ("/terms", "/privacy", "/contact")
LEGAL_DATE = "2026-12-10"

# Each sport page's own words. Facts only: the markets and card lines come from landing_v3.PRO_SPORTS (read off the member boards);
# no number, no result, no claim. Wording rules: "model estimate", "letter grade or Lean", none of the landing's banned words.
COPY = {
    "cs2": {"title": "CS2 Player Props: Kills and Headshots, Graded · Prop Grader",
            "desc": "CS2 kills and headshots props from PrizePicks and Underdog, each with a projection, a model estimate and a letter "
                    "grade or Lean, plus the reason in plain English.",
            "h1": ("CS2 player props,", "graded at the exact line"), "crumb": "CS2 props", "kicker": "Counter-Strike 2 props",
            "lead": "Prop Grader reads the CS2 kills and headshots lines PrizePicks and Underdog post and shows the projection, the "
                    "model estimate at that line and a letter grade or Lean, with the reason behind it.",
            "mh": "Kills and headshots, map by map",
            "about": "Kills and headshots lines are graded for Maps 1–2, and for single maps when the apps post them. The CS2 card "
                     "reads each player’s HLTV history, so the maps in play and the opponent shape the projection you see.",
            "lines": "A CS2 kills line can sit at one number on PrizePicks and another on Underdog."},
    "lol": {"title": "LoL Player Props: Kills, Assists and Deaths, Graded · Prop Grader",
            "desc": "League of Legends kills, assists and deaths props from PrizePicks and Underdog, each with a projection, a model "
                    "estimate and a letter grade or Lean, plus the reason.",
            "h1": ("League of Legends props,", "graded at the exact line"), "crumb": "LoL props", "kicker": "League of Legends props",
            "lead": "Prop Grader reads the pro League of Legends kills, assists and deaths lines PrizePicks and Underdog post and shows "
                    "the projection, the model estimate at that line and a letter grade or Lean, with the reason behind it.",
            "mh": "Kills, assists and deaths for pro series",
            "about": "Pro League of Legends series get kills, assists and deaths lines. The LoL card lays the player’s last 5, 10 "
                     "and 20 results at the exact line beside the projection and says why the model leans Over or Under.",
            "lines": "The same LoL player can carry a different kills or assists line on each app."},
    "nba": {"title": "NBA Player Props: Points, Rebounds, Assists, Graded · Prop Grader",
            "desc": "NBA points, rebounds, assists and 3-pointers props from PrizePicks and Underdog, each with a projection, a model "
                    "estimate and a letter grade or Lean, plus the reason.",
            "h1": ("NBA player props,", "graded at the exact line"), "crumb": "NBA props", "kicker": "NBA props",
            "lead": "Prop Grader reads the NBA points, rebounds, assists and 3-pointers lines PrizePicks and Underdog post and shows "
                    "the projection, the model estimate at that line and a letter grade or Lean, with the reason behind it.",
            "mh": "The main stats on the nightly slate",
            "about": "Points, rebounds, assists and 3-pointers are graded on the nightly slate. The NBA card adds the matchup, with the "
                     "opponent’s pace and defense, and the player’s results against that opponent.",
            "lines": "An NBA points line can sit at one number on PrizePicks and another on Underdog."},
    "nfl": {"title": "NFL Player Props: Yards and Receptions, Graded · Prop Grader",
            "desc": "NFL passing, rushing and receiving yards, rush attempts and receptions props from PrizePicks and Underdog, each "
                    "with a model estimate and a letter grade or Lean.",
            "h1": ("NFL player props,", "graded at the exact line"), "crumb": "NFL props", "kicker": "NFL props",
            "lead": "Prop Grader reads the NFL passing, rushing and receiving lines PrizePicks and Underdog post and shows the "
                    "projection, the model estimate at that line and a letter grade or Lean, with the reason behind it.",
            "mh": "Passing, rushing and receiving",
            "about": "Passing yards, rushing yards, rush attempts, receiving yards and receptions are graded each week. The NFL card "
                     "adds the matchup, with the yards the opponent allows to the position, and puts today’s line beside the "
                     "player’s usual line.",
            "lines": "An NFL yardage line can sit at one number on PrizePicks and another on Underdog."},
    "soccer": {"title": "Soccer Player Props: Shots, Saves and Passes, Graded · Prop Grader",
               "desc": "Soccer shots, shots on target, saves, passes, crosses, tackles and clearances props from PrizePicks and "
                       "Underdog, each with a model estimate and a letter grade or Lean.",
               "h1": ("Soccer player props,", "graded at the exact line"), "crumb": "Soccer props", "kicker": "Soccer props",
               "lead": "Prop Grader reads the soccer shooting, passing and keeper lines PrizePicks and Underdog post and shows the "
                       "projection, the model estimate at that line and a letter grade or Lean, with the reason behind it.",
               "mh": "Shooting, passing and keeper props",
               "about": "Shots, shots on target, saves, passes attempted, crosses, tackles and clearances are graded across the "
                        "leagues the apps post. The soccer card adds each team’s shots and xG, for and against.",
               "lines": "A shots or saves line can differ between PrizePicks and Underdog for the same match."},
    "tennis": {"title": "Tennis Props: Games, Sets and Tiebreakers, Graded · Prop Grader",
               "desc": "Tennis games, sets, tiebreakers and break points props from PrizePicks and Underdog, full match and Set 1, "
                       "each with a model estimate and a letter grade or Lean.",
               "h1": ("Tennis player props,", "graded at the exact line"), "crumb": "Tennis props", "kicker": "Tennis props",
               "lead": "Prop Grader reads the tennis games, sets and tiebreaker lines PrizePicks and Underdog post and shows the "
                       "projection, the model estimate at that line and a letter grade or Lean, with the reason behind it.",
               "mh": "Match and first-set props",
               "about": "Games played, games won, sets played, sets won, tiebreakers and break points won are graded for the tour "
                        "events the apps post, with full match and Set 1 lines.",
               "lines": "A games line for the same match can sit at different numbers on the two apps."},
}
# the short card blurb on the "More sports" cards
CARD_BLURB = {"cs2": "Kills and headshots, Maps 1–2 and single maps.", "lol": "Kills, assists and deaths for pro series.",
              "nba": "Points, rebounds, assists and 3-pointers.", "nfl": "Passing, rushing and receiving props.",
              "soccer": "Shots, saves, passes and more.", "tennis": "Games, sets and tiebreakers."}

_CACHE = {}
_LOCK = threading.RLock()            # re-entrant: a page build reads the cached template under it


def on():
    return os.environ.get("SCOUT_SEO", "").strip().lower() in ("1", "true", "on", "yes")


def base():
    """The canonical origin: LANDING_PUBLIC_URL (a valid https origin) else the brand domain."""
    return landing_v3._origin(os.environ.get("LANDING_PUBLIC_URL")) or BRAND


def _host(h):
    h = (h or "").strip().lower().rstrip(".")
    return h[:-4] if h.endswith(":443") else h


def canonical_host(host):
    """True when the request's Host header is the canonical origin's host (case, a trailing dot and :443 ignored)."""
    return bool(host) and _host(host) == _host(urlsplit(base()).netloc)


def sports():
    """The sports that have a public page: the ones the landing names (landing_v3.sports_on), in board order."""
    on_ = set(landing_v3.sports_on())
    return [s for s in SPORT_PATHS if s in on_ and s in landing_v3.PRO_SPORTS]


def sport_for(path):
    for s in sports():
        if SPORT_PATHS[s] == path:
            return s
    return None


def public_paths():
    """Paths that are public pages by path alone (the landing at '/' is marked by its send site: '/' is also the member board)."""
    return ({SPORT_PATHS[s] for s in sports()} | ({"/reviews"} if _reviews_on() else set())
            | set(LEGAL_PATHS))                     # legal-1210: /terms /privacy /contact are always public pages


def _reviews_on():
    try:
        import reviews
        return reviews.page_on()
    except Exception:
        return False


def reviews_page(body):
    """The /reviews page bytes + a canonical to the brand-domain address (SCOUT_SEO on), so the Render host copy (noindex) and
    any query variant name one URL. A page without </head> is returned as it is."""
    def make():
        i = body.find(b"</head>")
        if i < 0:
            return body
        return body[:i] + f'<link rel="canonical" href="{html.escape(base() + "/reviews")}">'.encode("utf-8") + body[i:]
    return _cached(("reviews", base(), body), make)


# The ad destination (owner 2026-12-18, "try 1"): Whop Ads held every ad that pointed at the home page. One plain page that describes
# the product as what it is, a player-stat research tool, in the site's own look (sport.css). Not in the sitemap, noindex, and the
# home page stays as it is. SCOUT_AD_PAGE=0 = unknown route.
AD_PATH = "/research"


def ad_page_on():
    return (os.environ.get("SCOUT_AD_PAGE") or "1").strip().lower() not in ("0", "false", "off", "no")


def ad_page(join_url):
    import landing_multi2 as m2
    key = ("adpage", base(), join_url, tuple(m2.sports(landing_v3.sports_on())), m2.switches(), _mt(WEB / "tool.html"),
           _mt(WEB / "sport.css"), plans.cache_key(), landing_v3.whop_pixel_on())
    return _cached(key, lambda: landing_v3.pixel_page(_build_ad_page(join_url)))


def _build_ad_page(join_url):
    _tpl_sport, css = _tpl()
    esc = landing_v3.esc
    import landing_multi2 as m2                          # the landing's own list: every sport on the board, and which carry letters
    sp = m2.sports(landing_v3.sports_on())
    names = [m2._name(x) for x in sp]
    graded = [m2._name(x) for x in sp if m2.props(x)["graded"]]
    line = m2._list(names) + ". Letter grades are on " + m2._list(graded)
    title = "Prop Grader · Player stat projections and line research"
    desc = "A research tool for player stat lines: a projection, a model estimate and a letter grade for each graded line, with the reasons."
    fill = {"TITLE": esc(title), "DESC": esc(desc), "URL": esc(base() + AD_PATH), "BASE": esc(base()), "CSS": css,
            "JOIN_URL": esc(join_url), "PRICE_M": esc(landing_v3.PRICE_M), "N_SPORTS": str(len(names)),
            "CHIPS": "".join(f"<li>{esc(n)}</li>" for n in names), "SPORT_LINE": esc(line + ".")}
    tpl = (WEB / "tool.html").read_text(encoding="utf-8")
    return re.sub(r"\{\{([A-Z_0-9]+)\}\}", lambda m: fill.get(m.group(1), ""), tpl).encode("utf-8")


# /start serves start_v2.py's page since 2026-12-22 (start2_on, below). What follows is the page of before, kept as its off-switch:
# The ad-entry page (owner 2026-12-19, landing research): one job, no section nav. First screen asks which sport, then shows that sport's
# rows from the member board (the landing's saved examples, dated), price and terms beside the button, what happens after joining,
# a sticky Join bar on phones. Player names, teams and matchups are left off (the ad rules: no real athletes on ad pages); app and book names are left off
# (ad copy stays research-tool wording). Rows in groups the live model holds at Lean (sel-1: NBA points, NFL yards, CS2 kills) are left
# out, so no saved letter disagrees with today's board. ?sp=<sport> opens that sport (one link per ad creative). Not in the sitemap,
# noindex, Join stays a plain checkout link. SCOUT_START_PAGE=0 = unknown route.
START_PATH = "/start"
START_SPORTS = ("nba", "nfl", "cs2")
START_HELD = {("nba", "Points"), ("nfl", "Receiving yards"), ("nfl", "Rush yards"), ("nfl", "Rush attempts"), ("cs2", "Kills")}   # = sel-1 (test ties them)
DISCORD_MEMBERS = "4,600+"                                          # Discord API, 2026-12-19: ~4,684 members
# The Whop rating of the whole 1Time Esports store, which sells Prop Grader (owner 2026-12-22: "We clearly had 740 reviews"), read 2026-12-22:
# (average, published reviews, the day it was read). No code path reads Whop for it, so it is a dated constant: refresh all three
# together. None = the page shows the site's own rating only.
WHOP_RATING = ("4.83", "740", "Dec 22, 2026")
ROLE = {"C": "Center", "PF": "Power forward", "SF": "Small forward", "PG": "Point guard", "SG": "Shooting guard", "G": "Guard", "F": "Forward",
        "WR": "Wide receiver", "RB": "Running back", "FB": "Fullback", "TE": "Tight end", "QB": "Quarterback"}


def start_page_on():
    return (os.environ.get("SCOUT_START_PAGE") or "1").strip().lower() not in ("0", "false", "off", "no")


def start_page(join_url, rv=None):
    """rv = (count, average) of published reviews, or None."""
    import landing_multi2 as m2
    import landing_multi3 as m3
    key = ("startpage", base(), join_url, rv, tuple(m2.sports(landing_v3.sports_on())), _mt(WEB / "start.html"), _mt(WEB / "start.css"),
           _mt(m3.DATA), plans.cache_key(), landing_v3.whop_pixel_on())
    return _cached(key, lambda: landing_v3.pixel_page(_build_start(join_url, rv)))


def start_rows(doc, sport):
    """The saved rows of one sport that the page shows: none in a group the live model holds at Lean."""
    st = ((doc or {}).get("sets") or {}).get(sport) or {}
    return [r for r in st.get("rows") or [] if (sport, r.get("stat")) not in START_HELD]


def _start_row(esc, r):
    """One saved row as the member board's phone card: role, stat, the model's side and chance, the line, the projection, the grade
    or Lean, and the last 5 / 10 / 20 games on the model's side. No player, team, matchup or app."""
    import landing_multi as lm
    import landing_multi2 as m2
    side = "over" if str(r.get("side")).lower() == "over" else "under"
    role = ROLE.get(r.get("role"), r.get("role") or "")
    cells = ""
    for k, lab in (("l5", "L5"), ("l10", "L10"), ("l20", "L20")):
        h = (r.get("hist") or {}).get(k) or {}
        if h.get("n"):
            v = h.get(side, 0)
            cells += f'<span>{lab}<b class="{m2._tone(v, h["n"])}">{v}<small>/{h["n"]}</small></b></span>'
    return (f'<li class="r"><div class="r-t"><div><p class="who"><em>{esc(m2.LABEL.get(r.get("sport"), ""))}</em>{esc(role)}</p>'
            f'<p class="mk">{esc(r.get("stat", ""))} · {esc(r.get("per", ""))}</p></div>'
            f'<p class="est"><small class="{side}">{lm._side(side)}</small><b>{esc(r.get("p"))}%</b></p></div>'
            f'<div class="r-m"><p class="ln"><b>{esc(lm._num(r.get("line")))}</b><span>Proj. <b>{esc(lm._num(r.get("proj")))}</b></span></p>'
            f'<i class="gr {lm._gcls(r.get("g"))}">{esc(lm._grade(r.get("g"), side))}</i></div>'
            + (f'<p class="hs" aria-label="Recent games on the model’s side of this line">{cells}</p>' if cells else "") + "</li>")


def _build_start(join_url, rv=None):
    import landing_multi2 as m2
    import landing_multi3 as m3
    css = re.sub(r"\n\s*", "", re.sub(r"(?s)/\*.*?\*/", "", (WEB / "start.css").read_text(encoding="utf-8")))
    esc = landing_v3.esc
    doc = m3.data() or {}
    sp = m2.sports(landing_v3.sports_on())
    names = [m2._name(x) for x in sp]
    graded = [m2._name(x) for x in sp if m2.props(x)["graded"]]
    color = {"nba": "#ff9b54", "nfl": "#4fd18b", "cs2": "#39d0bb"}
    keys = [s for s in START_SPORTS if s in sp and start_rows(doc, s)]
    tabs = panels = ""
    for i, s in enumerate(keys):
        tabs += (f'<button type="button" role="tab" id="st-t-{s}" aria-controls="st-p-{s}" aria-selected="{"false" if i else "true"}"'
                 f'{" tabindex=-1" if i else ""} data-sp="{s}" style="--c:{color[s]}"><i aria-hidden="true"></i>{esc(m2.LABEL[s])}</button>')
        rs = start_rows(doc, s)
        rows = "".join(_start_row(esc, r) for r in rs)
        more = (f'<button type="button" class="all-b" aria-expanded="false" aria-controls="st-r-{s}">Show {len(rs) - 3} more</button>'
                if len(rs) > 3 else "")                 # three rows first; script only (without script every row is there)
        panels += (f'<div role="tabpanel" id="st-p-{s}" aria-labelledby="st-t-{s}"{" hidden" if i else ""}>'
                   f'<ul class="rows{"" if i else " in"}" id="st-r-{s}">{rows}</ul>{more}</div>')
    other = [m2._name(x) for x in sp if x not in keys]
    rated = bool(rv and rv[0] and rv[1] is not None)
    title = "Prop Grader · Player stat lines, projected and graded"
    desc = "A research tool for player stat lines: a projection, a model estimate and a letter grade or Lean on each graded line."
    fill = {"TITLE": esc(title), "DESC": esc(desc), "URL": esc(base() + START_PATH), "BASE": esc(base()), "CSS": css,
            "JOIN_URL": esc(join_url), "PRICE_M": esc(landing_v3.PRICE_M), "N_SPORTS": str(len(names)), "GRADED_N": str(len(graded)), "FIRST": keys[0] if keys else "cs2",
            "TABS": tabs, "PANELS": panels, "OTHER": esc(m2._list(other)) if other else "", "DISCORD_N": DISCORD_MEMBERS,
            "RV_AVG": f"{rv[1]:.1f}" if rated else "", "RV_N": str(rv[0]) if rated else "",
            "DATE": esc(((doc.get("screens") or {}).get("date")) or ""),
            "SPORT_LINE": esc(m2._list(names) + ". Letter grades are on " + m2._list(graded) + ".")}
    out = (WEB / "start.html").read_text(encoding="utf-8")
    for name, on in (("RATING", rated), ("DEMO", bool(keys))):
        out = re.sub(rf"<!--if:{name}-->(.*?)<!--/if:{name}-->", (lambda m: m.group(1)) if on else "", out, flags=re.S)
    out = re.sub(r"\{\{([A-Z_0-9]+)\}\}", lambda m: fill.get(m.group(1), ""), out)
    if "{{" in out or "<!--if:" in out:
        raise ValueError("unfilled start page template")
    return out.encode("utf-8")


START2_RETRY_S = 5                                  # after a failed build the page of before serves this long before another try
_START2_FAIL = [0.0, 0.0]                           # when the failure was last logged, when the build last failed


def start2_on():
    """SCOUT_START_V2 (default on): /start serves the 2026-12-22 ad landing page (start_v2.py). "0", or ?v=1 on the link, serves the
    2026-12-19 page above byte for byte; so does any failure while building the new one."""
    return (os.environ.get("SCOUT_START_V2") or "1").strip().lower() not in ("0", "false", "off", "no")


def start2_asset(path):
    """The new page's pictures, recording and fonts (web/start) under their hashed addresses. Served with the switch off too: a page
    that was open when it was turned off keeps its pictures."""
    return path.startswith(START_PATH + "/a/") and start_page_on()


def _start2(h, srv):
    """(shared-response key, body) of the new page for this request, or None = serve the page of before."""
    q = parse_qs(urlsplit(h.path).query)
    if not start2_on() or (q.get("v") or [""])[0] == "1" or time.time() - _START2_FAIL[1] < START2_RETRY_S:
        return None
    try:
        import start_v2
        return start_v2.page(srv, (q.get("angle") or [None])[0])
    except Exception as e:
        _START2_FAIL[1] = time.time()                   # 700 visitors do not each retry a build that just failed
        if time.time() - _START2_FAIL[0] > 60:          # one log line a minute, however many visitors
            _START2_FAIL[0] = time.time()
            sys.stderr.write(f"  start v2 not built, serving the page of before: {type(e).__name__}: {str(e)[:200]}\n")
        return None


def handles(path):
    return (path in ICONS or path in TEXT_ROUTES or sport_for(path) is not None or (path == AD_PATH and ad_page_on())
            or (path == START_PATH and start_page_on()) or start2_asset(path))


# ------------------------------------------------------------------------------------------------------------- X-Robots-Tag

STATIC_EXT = (".css", ".js", ".mjs", ".png", ".webp", ".jpg", ".jpeg", ".gif", ".svg", ".ico", ".avif", ".woff", ".woff2", ".ttf",
              ".txt", ".xml", ".webmanifest", ".mp4", ".webm", ".map")


# Never a static-file exemption under these prefixes, whatever the extension (a future /admin/x.xml or /api/x.png keeps noindex).
PRIVATE_PREFIXES = ("/admin", "/api/", "/auth/", "/preview/")


def robots_header(path, host, code, landing=False):
    """The X-Robots-Tag value for one answer, or None for none. landing: the signed-out landing was sent for this request."""
    public = code < 400 and (landing or path in public_paths())
    if public:
        return None if canonical_host(host) else "noindex"
    if (code < 400 and not path.startswith(PRIVATE_PREFIXES)
            and (path.endswith(STATIC_EXT) or path in ICONS or path.startswith("/landing/"))):
        return None
    return "noindex"


# ------------------------------------------------------------------------------------------------------------------ files

def _cached(key, make):
    hit = _CACHE.get(key)
    if hit is not None:
        return hit
    with _LOCK:
        hit = _CACHE.get(key)
        if hit is None:
            if len(_CACHE) > 64:
                _CACHE.clear()
            hit = _CACHE[key] = make()
    return hit


def _mt(f):
    try:
        return f.stat().st_mtime
    except OSError:
        return None


ICON_DIR = ROOT / "web" / "icons"   # favicon-1210 (main): the Prop Grader meter mark; one icon set for the whole site


def icon(path):
    name, ctype = ICONS[path]
    f = ICON_DIR / name
    return _cached(("icon", name, _mt(f)), f.read_bytes), ctype


def robots_txt():
    def make():
        lines = ["User-agent: *", "Allow: /",
                 # the public reviews page fills its list from /api/reviews?sort=..&page=.. in the browser: crawlers may fetch
                 # exactly that read (the longer rule wins over Disallow: /api/), never /api/reviews/me or any other /api/ path
                 "Allow: /api/reviews$", "Allow: /api/reviews?",
                 # member app, sign-in, admin, API and preview paths (their 200s also say noindex; redirects carry no tag and
                 # are never indexed). The duplicate landing
                 # addresses (/lol, /sports, /index.html) are NOT blocked: a crawler has to fetch them to read their noindex and
                 # canonical (a blocked address can still be indexed as a bare link)
                 "Disallow: /api/", "Disallow: /admin", "Disallow: /auth/", "Disallow: /preview/", "Disallow: /alerts/",
                 "Disallow: /content-book", "Disallow: /upgrade/", "Disallow: /sports/", "Disallow: /*?*token=", "",
                 f"Sitemap: {base()}/sitemap.xml", ""]
        return "\n".join(lines).encode("utf-8")
    return _cached(("robots", base()), make)


def llms_txt():
    def make():
        b = base()
        lines = [
            "# Prop Grader",
            "",
            "> Player prop research and grading across major sports and esports (CS2, LoL, Dota 2, NBA, NFL, Soccer, Tennis) from PrizePicks, Underdog, and major sportsbooks.",
            "",
            "## Public Pages",
            f"- [Home]({b}/): Product overview, supported sports, and member plans.",
            f"- [Member Reviews]({b}/reviews): Unfiltered reviews written by paying Prop Grader members.",
        ]
        for s in active_sports():
            c = COPY.get(s)
            if c and s in SPORT_PATHS:
                lines.append(f"- [{c['crumb']}]({b}{SPORT_PATHS[s]}): {c['desc']}")
        lines += [
            "",
            "## Legal",
            f"- [Privacy Policy]({b}/privacy): How Prop Grader handles member data and privacy.",
            f"- [Terms of Service]({b}/terms): Membership terms, billing, and cancellation rules.",
            f"- [Support]({b}/contact): How to contact Prop Grader support.",
            "",
        ]
        return "\n".join(lines).encode("utf-8")
    return _cached(("llms", base(), tuple(active_sports())), make)


def sitemap_urls():
    """(path, lastmod, priority) for every public indexable page: the landing, the sport pages that are on, the reviews page,
    the Terms and Privacy pages (legal-1210)."""
    out = [("/", HOME_DATE, "1.0")]
    out += [(SPORT_PATHS[s], CONTENT_DATE, "0.8") for s in sports()]
    if _reviews_on():                                # REVIEWS_PAGE off: /reviews is not a page, so it is not listed
        out.append(("/reviews", CONTENT_DATE, "0.5"))
    out += [(p, LEGAL_DATE, "0.3") for p in ("/terms", "/privacy")]   # legal-1210
    return out


def sitemap_xml():
    def make():
        b = base()
        rows = "".join(f"<url><loc>{html.escape(b + p)}</loc><lastmod>{d}</lastmod><priority>{pr}</priority></url>"
                       for p, d, pr in sitemap_urls())
        return ('<?xml version="1.0" encoding="UTF-8"?>\n<urlset xmlns="http://www.sitemaps.org/schemas/sitemap/0.9">'
                + rows + "</urlset>\n").encode("utf-8")
    return _cached(("sitemap", base(), tuple(sports()), _reviews_on()), make)


def manifest():
    def make():
        return json.dumps({"name": "Prop Grader", "short_name": "Prop Grader", "start_url": "/", "scope": "/",
                           "display": "browser", "background_color": "#080B13", "theme_color": "#080B13",
                           "icons": [{"src": "/icon-192.png", "sizes": "192x192", "type": "image/png"},
                                     {"src": "/icon-512.png", "sizes": "512x512", "type": "image/png"}]},
                          separators=(",", ":")).encode("utf-8")
    return _cached(("manifest",), make)


# ---------------------------------------------------------------------------------------------------------------- JSON-LD

def ld_json(obj):
    """JSON for a <script type="application/ld+json"> body: '<', '>' and '&' escaped so no text closes the element."""
    s = json.dumps(obj, ensure_ascii=False, separators=(",", ":"))
    return s.replace("&", "\\u0026").replace("<", "\\u003c").replace(">", "\\u003e")


def _text(fragment):
    # An inline link can end a sentence. Don't turn 'App Store</a>.' into 'App Store .'.
    fragment = re.sub(r"</a>(?=[.,!?])", "", fragment)
    return re.sub(r"\s+", " ", html.unescape(re.sub(r"<[^>]+>", " ", fragment))).strip()


def faq_pairs(page):
    """The landing's visible FAQ as (question, answer) text, read from the built page itself (so the JSON-LD always says what
    the accordion says, whatever variant or plan list built it)."""
    out = []
    for m in re.finditer(r'(?s)<button type="button" id="q(\d+)"[^>]*>(.*?)<i[^>]*></i></button>.*?<div class="ap" id="a\1">(.*?)</div>',
                         page):
        q, a = _text(m.group(2)), _text(m.group(3))
        if q and a:
            out.append((q, a))
    return out


def _org(b):
    return {"@type": "Organization", "@id": b + "/#organization", "name": "Prop Grader", "url": b + "/",
            "logo": {"@type": "ImageObject", "url": b + "/icon-512.png", "width": 512, "height": 512},
            "parentOrganization": {"@type": "Organization", **PARENT}}


# a plan's billing period (plans.Plan.period) -> (UN/CEFACT unit code, how many): the price is per that period, as the plan card
# prints it ("$9.99 a week"); a one-time plan (period None) has no unit price
PERIOD_UNIT = {"week": ("WEE", 1), "month": ("MON", 1), "3 months": ("MON", 3), "6 months": ("MON", 6), "year": ("ANN", 1)}


def _offer(p):
    price = f"{p.price_cents / 100:.2f}"
    o = {"@type": "Offer", "name": p.label, "price": price, "priceCurrency": "USD", "url": plans.checkout(p.key)}
    unit = PERIOD_UNIT.get(p.period)
    if unit:                                         # a subscription: the price is per billing period, never a one-time price
        o["priceSpecification"] = {"@type": "UnitPriceSpecification", "price": price, "priceCurrency": "USD",
                                   "referenceQuantity": {"@type": "QuantitativeValue", "value": unit[1], "unitCode": unit[0]}}
    return o


def landing_ld(page):
    b = base()
    m = re.search(r'<meta name="description" content="([^"]*)"', page)
    desc = html.unescape(m.group(1)) if m else ""
    app = {"@type": "SoftwareApplication", "@id": b + "/#app", "name": "Prop Grader", "url": b + "/",
           "applicationCategory": "SportsApplication", "operatingSystem": "Web", "description": desc,
           "publisher": {"@id": b + "/#organization"}}
    if '<ul class="pk"' in page:                     # the page prints the plan cards: the same plans and prices as offers
        app["offers"] = [_offer(p) for p in plans.visible() if not p.trial_days]
    site = {"@type": "WebSite", "@id": b + "/#website", "url": b + "/", "name": "Prop Grader", "inLanguage": "en",
            "publisher": {"@id": b + "/#organization"}}
    # The iPhone download and the website membership are sold separately.
    # Keep Whop prices and ratings off the mobile app. Require both visible and machine-readable links.
    if '<meta name="apple-itunes-app"' in page:
        import landing_multi3 as storefront
        if storefront._STORE_META in page and f'href="{storefront.STORE_URL}"' in page:
            site["about"] = [
                {"@id": app["@id"]},
                {"@type": "MobileApplication", "@id": b + "/#iphone", "name": app["name"],
                 "operatingSystem": "iOS", "applicationCategory": app["applicationCategory"],
                 "installUrl": storefront.STORE_URL},
            ]
    graph = [_org(b), site, app]
    faq = faq_pairs(page)
    if faq:
        graph.append({"@type": "FAQPage", "@id": b + "/#faq", "mainEntity": [
            {"@type": "Question", "name": q, "acceptedAnswer": {"@type": "Answer", "text": a}} for q, a in faq]})
    return {"@context": "https://schema.org", "@graph": graph}


FOOT_CSS = (".foot nav.foot-sp{flex-basis:100%;margin-left:0;display:flex;flex-wrap:wrap;gap:0 20px;font-size:13px}"
            "@media (max-width:767px){.foot nav.foot-sp{gap:0 16px}}")


def foot_links():
    return "".join(f'<a href="{SPORT_PATHS[s]}">{html.escape(COPY[s]["crumb"])}</a>' for s in sports())


def head_links(page=""):
    """Icon links for a page that has none (the landing templates link the icons themselves since favicon-1210)."""
    if 'rel="icon"' in page:
        return ""
    return ('<link rel="icon" href="/favicon.ico" sizes="any"><link rel="apple-touch-icon" href="/apple-touch-icon.png">'
            '<link rel="manifest" href="/site.webmanifest">')


# siteverify-1210: Search Console / Bing Webmaster ownership tags on the landing, from env only (unset = nothing added).
# The owner pastes the code each site gives (the bare code or the whole <meta> tag) into the Render env of the esports service.
VERIFY_ENV = (("SCOUT_GSC_VERIFY", "google-site-verification"), ("SCOUT_BING_VERIFY", "msvalidate.01"))
_VERIFY_TOKEN = re.compile(r"[A-Za-z0-9_\-]{8,128}")


def verify_meta():
    out = ""
    for env, name in VERIFY_ENV:
        v = (os.environ.get(env) or "").strip()
        m = re.search(r"content=[\"']([^\"']+)", v)
        if m:
            v = m.group(1).strip()
        if _VERIFY_TOKEN.fullmatch(v):
            out += f'<meta name="{name}" content="{v}">'
    return out


def landing_extras(out):
    """The built landing bytes + JSON-LD, the icon links and the footer's sport links (SCOUT_SEO on). Pure text insertion: a page
    without the expected marks is returned with what could be added."""
    page = out.decode("utf-8")
    extra = verify_meta() + head_links(page) + f'<script type="application/ld+json">{ld_json(landing_ld(page))}</script><style>{FOOT_CSS}</style>'
    i = page.find("</head>")
    if i >= 0:
        page = page[:i] + extra + page[i:]
    links = foot_links()
    if links:
        page = re.sub(r'(<nav aria-label="Footer">.*?</nav>)', lambda m: m.group(1) + f'<nav class="foot-sp" aria-label="Sports">{links}</nav>',
                      page, count=1, flags=re.S)
    return page.encode("utf-8")


# ------------------------------------------------------------------------------------------------------------ sport pages

def _tpl():
    t, c = WEB / "sport.html", WEB / "sport.css"

    def make():
        css = re.sub(r"(?s)/\*.*?\*/", "", c.read_text(encoding="utf-8"))
        css = re.sub(r"\n\s*", "", css)
        return t.read_text(encoding="utf-8"), css
    return _cached(("tpl", _mt(t), _mt(c)), make)


def sport_page(sport, join_url):
    """The public page for one sport (bytes, one object per input key)."""
    key = ("sport", sport, base(), join_url, tuple(sports()), _mt(WEB / "sport.html"), _mt(WEB / "sport.css"), plans.cache_key(),
           landing_v3.whop_pixel_on())
    return _cached(key, lambda: landing_v3.pixel_page(_build_sport(sport, join_url)))


def _glyph(s):
    return landing_v3.PRO_GLYPH.get(s, "")


def _build_sport(s, join_url):
    tpl, css = _tpl()
    c, b = COPY[s], base()
    esc = landing_v3.esc
    _blurb, markets, adds = landing_v3.PRO_SPORTS[s]
    long_ = landing_v3.LONG[s] if s in ("cs2", "lol", "nba", "nfl") else landing_v3.LONG[s].lower()   # mid-sentence, as the landing
    url = b + SPORT_PATHS[s]
    others = "".join(
        f'<li><a class="sp-card" data-c="{o}" href="{SPORT_PATHS[o]}"><svg class="gl" viewBox="0 0 24 24" aria-hidden="true">{_glyph(o)}</svg>'
        f'<span class="sp-t">{esc(landing_v3.LONG[o])} props</span><span class="sp-d">{esc(CARD_BLURB[o])}</span>'
        f'<svg class="go" viewBox="0 0 16 16" aria-hidden="true"><path d="M6 3.5L10.5 8 6 12.5"/></svg></a></li>'
        for o in sports() if o != s)
    ld = {"@context": "https://schema.org", "@graph": [
        {"@type": "BreadcrumbList", "itemListElement": [
            {"@type": "ListItem", "position": 1, "name": "Prop Grader", "item": b + "/"},
            {"@type": "ListItem", "position": 2, "name": c["crumb"], "item": url}]},
        {"@type": "WebPage", "@id": url + "#page", "url": url, "name": c["title"], "description": c["desc"], "inLanguage": "en",
         "isPartOf": {"@type": "WebSite", "@id": b + "/#website", "url": b + "/", "name": "Prop Grader"},
         "about": {"@type": "SoftwareApplication", "@id": b + "/#app", "name": "Prop Grader"}}]}
    fill = {
        "TITLE": esc(c["title"]), "DESC": esc(c["desc"]), "URL": esc(url), "BASE": esc(b), "LD": ld_json(ld), "CSS": css, "SP": s,
        "JOIN_URL": esc(join_url), "CRUMB": esc(c["crumb"]), "GLYPH": _glyph(s), "KICKER": esc(c["kicker"]),
        "H1_A": esc(c["h1"][0]), "H1_B": esc(c["h1"][1]), "LEAD": esc(c["lead"]), "PRICE_M": esc(landing_v3.PRICE_M),
        "LONG": esc(long_), "CHIPS": "".join(f"<li>{esc(m)}</li>" for m in markets), "MARKETS_H": esc(c["mh"]),
        "ABOUT": esc(c["about"]), "CARD": "".join(f"<li>{esc(a)}</li>" for a in adds), "LINES": esc(c["lines"]),
        "OTHERS": others, "FOOT_SP": foot_links(),
    }
    return re.sub(r"\{\{([A-Z_0-9]+)\}\}", lambda m: fill.get(m.group(1), ""), tpl).encode("utf-8")


# ----------------------------------------------------------------------------------------------------------------- routes

def handle_get(h, srv, path):
    """Answer one of this module's routes (handles(path) is True and on() is True)."""
    if path in ICONS:
        body, ctype = icon(path)
        return h.send(200, body, ctype, {"Cache-Control": "public, max-age=86400"})
    if path == "/robots.txt":
        return h.send(200, robots_txt(), "text/plain; charset=utf-8", {"Cache-Control": "public, max-age=3600"})
    if path == "/llms.txt":
        return h.send(200, llms_txt(), "text/plain; charset=utf-8", {"Cache-Control": "public, max-age=3600"})
    if path == "/sitemap.xml":
        return h.send(200, sitemap_xml(), "application/xml; charset=utf-8", {"Cache-Control": "public, max-age=3600"})
    if path == "/site.webmanifest":
        return h.send(200, manifest(), "application/manifest+json", {"Cache-Control": "public, max-age=86400"})
    if path == AD_PATH:                                 # the ad destination: public, never indexed (h._seo_index stays False)
        return h.send_shared(("seo", "adpage"), 200, ad_page(srv.landing_monthly_url()), "text/html; charset=utf-8", keep=600)
    if start2_asset(path):
        import start_v2
        return start_v2.serve(h, path)
    if path == START_PATH:                              # the ad-entry page: public, never indexed
        new = _start2(h, srv)
        if new:
            return h.send_shared(new[0], 200, new[1], "text/html; charset=utf-8", keep=600)
        rv = None
        try:
            import reviews
            if reviews.page_on():
                _k, st, body = reviews.cached_summary(srv)  # the landing's shared entry: one read per 5 min, single flight
                sm = (json.loads(body).get("summary") or {}) if st == 200 else {}
                rv = (int(sm.get("count") or 0), sm.get("average"))
        except Exception:
            rv = None
        return h.send_shared(("seo", "startpage", rv), 200, start_page(srv.landing_monthly_url(), rv), "text/html; charset=utf-8", keep=600)
    s = sport_for(path)
    h._seo_index = True
    return h.send_shared(("seo", "sport", s), 200, sport_page(s, srv.landing_monthly_url()), "text/html; charset=utf-8", keep=600)
