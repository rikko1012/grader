"""v3 interface ("precision instrument", owner-approved 2026-11-19/20), behind a server-side flag that is OFF by default.

Display only: nothing here reads grades, APIs or member data. server.py asks two questions per request and, when the answer is no,
sends exactly what it sent before (same bytes, same cache key, same unknown-route answer):

  ui_v3_default()          v3 for everyone unless SCOUT_UI_V3=0 (read per request, so a Render env change applies without a deploy).
  preview_ok(cookie)       the owner's preview cookie (set by /preview/v3 for the owner only; an HMAC of ADMIN_TOKEN, HttpOnly),
                           so a member can neither forge nor copy-paste a value that turns it on. No ADMIN_TOKEN = no preview.

page(body, name) adds the v3 head (theme before paint, one stylesheet) and one deferred script to a page's bytes; the page files on
disk are never edited (web/UI_V3.md). Bundles concatenate web/v3/<part> files in a fixed order, so page groups edit only their own
files and never this module or server.py. Memoised per body object / file versions with a single-flight lock (700 members on a cold
page build it once; send_shared keys its ETag + gzip by body identity)."""
import hashlib
import hmac
import json
import os
import re
import threading
from pathlib import Path

import scout_flags

WEB = Path(__file__).resolve().parent / "web"
V3 = WEB / "v3"
COOKIE = "scout_v3"
PREVIEW = "/preview/v3"                      # owner only: ?off=1 clears; /preview/v3/landing = the signed-out page in v3

# Bundles: served at /v3/<name>. Order matters (tokens, then components, then the shell, then the page groups).
BUNDLES = {
    "member.css": ("tokens.css", "typography.css", "components.css", "shell.css", "board.css", "slips.css", "picks.css", "player.css", "player3.css", "line-inspector.css", "account.css", "views.css", "faces.css", "duos.css", "matchup.css", "matchup-card.css", "matchup-record.css", "splits.css", "pricing.css", "research-book-logos.css", "research.css", "research-community.css", "line-replay.css", "research-tape.css", "research-updates.css", "research-tickets.css", "research-room.css", "research-calls.css", "player-study.css", "tour.css"),
    "member.js": ("shell.js", "board.js", "slips.js", "picks.js", "art.js", "line-inspector.js", "duos.js", "duo-card.js", "player.js", "account.js", "views.js", "faces.js", "research-prices.js", "research-consensus.js", "research-metrics.js", "research-games.js", "research-defense.js", "splits.js", "pricing.js", "research-build.js", "research-updates.js", "research-tickets.js", "research-room.js", "research-calls.js", "research-focus.js", "research-community.js", "research.js", "line-replay.js", "research-card.js", "research-tape.js", "player-study.js", "tour.js"),
    "record.css": ("tokens.css", "typography.css", "components.css", "shell.css", "record.css", "matchup.css", "matchup-record.css"),
    "record.js": ("shell.js", "record.js"),
    # tools-new-1224: Sheets, Compare and the player page (NBA / NFL). Asked for by tools-new.js when one is opened, never with the board
    # tools-new.js is part of the first load, so its notes stand here: open() replaces the tools page's own step on the way; Back opens the
    # card the member came from again; app-like.js waits (due) until a tool that a reload or link asked for is drawn
    "nba-tools.css": ("tools-base.css", "sheets-tool.css"),
    "nba-tools.js": ("../sports/stats.js", "../sports/labels.js", "../sports/table.js", "../sports/sheets.js", "../sports/compare.js", "../sports/without.js",
                     "sheets-tool.js", "compare-tool.js", "player-tool.js"),
    # tools-new-1224: the CS2 prop grader, slate and matches. Asked for by tools-new.js when one is opened, never with the board
    "cs2-tools.css": ("tools-base.css", "cs2-tools.css"),
    "cs2-tools.js": ("cs2-tools.js",),
    "market-desk.css": ("tools-base.css", "desk.css", "desk-dfs.css", "desk-pickem.css", "desk-live.css"),
    "market-desk.js": ("market-calc.js", "desk-pickem.js", "dfs-score.js", "dfs-rules.js", "dfs-custom.js", "dfs-solver.js",
                       "desk-data.js", "dfs-market.js", "desk-games.js", "desk-watch.js", "desk-ui.js", "desk-gaps.js", "desk-differences.js", "desk-markets.js",
                       "dfs-csv.js", "dfs-dk-entries.js", "dfs-fd-entries.js", "dfs-import.js", "dfs-instant.js", "dfs-handoff.js", "dfs-set.js", "desk-dfs.js", "desk-live-pairs.js", "desk-live.js", "desk.js"),
    "dfs-solver.js": ("dfs-solver.js",),
    "landing.css": ("tokens.css", "components.css", "shell.css", "landing.css"),
    "landing.js": ("shell.js", "landing.js"),
}
CTYPE = {".css": "text/css; charset=utf-8", ".js": "text/javascript; charset=utf-8", ".svg": "image/svg+xml", ".woff2": "font/woff2", ".webp": "image/webp"}
# Pages: name -> (bundle stem, default sport accent). The names are the ones server.py passes (upgrade_page's names + two public pages).
PAGES = {"cs2": ("member", "cs2"), "lol": ("member", "lol"), "sports": ("member", "nba"), "sports-results": ("member", "nba"),
         "record": ("record", "cs2"), "landing": ("landing", "cs2")}
ART = frozenset(("dust2", "mirage", "inferno", "nuke", "ancient", "anubis", "train", "overpass", "cache", "nba", "nba-home", "nfl", "soccer",
                 "tennis-hard", "tennis-clay", "tennis-grass", "tennis-indoor", "rift-blue", "rift-red"))
# cl-1 (2026-12-03): the player card's two self-hosted fonts (web/v3/font, SIL OFL 1.1, LICENSE.txt beside them). Fixed names only.
FONT = frozenset(("inter-latin", "inter-latin-ext", "manrope-latin", "manrope-latin-ext", "board-display"))
# cl-4 (2026-12-03): CS2 map photos on the card's map tiles (web/v3/photo, manifest.json beside them records source and basis).
PHOTO = frozenset(f"map-{m}-{w}" for m in ("dust2", "mirage", "inferno", "nuke", "ancient", "anubis", "train", "overpass", "cache", "vertigo")
                  for w in (320, 640))
# cl-6: official champion squares (Riot Data Dragon) and Dota hero images (Valve), small local WebP, listed in photo/art-manifest.json.
def _art_names():
    try:
        m = json.loads((V3 / "photo" / "art-manifest.json").read_text(encoding="utf-8"))
        return frozenset([f"champ-{k}" for k in m["lol"]["items"]] + [f"hero-{k}" for k in m["dota"]["items"]])
    except Exception:                                  # no manifest: no art routes, the cards show names alone
        return frozenset()


PHOTO = PHOTO | _art_names()
ROUTE = re.compile(r"^/v3/(?:(member|record|landing|nba-tools|cs2-tools|market-desk|dfs-solver)\.(css|js)|art/([a-z0-9-]{1,24})\.svg|font/([a-z0-9-]{1,24})\.woff2|photo/([a-z0-9-]{1,32})\.webp)$")
NEXT_SWITCH = b"const ck=document.cookie,NEXT="          # the UI_NEXT head script (server.upgrade_page): v3 pages never take the redesign

_LOCK = threading.Lock()
_FILES = {}                                  # path -> (mtime, bytes)
_BUNDLE = {}                                 # name -> ((parts, mtimes), bytes)
_PAGE = {}                                   # (id(body), name) -> (body, out)


def ui_v3_default():
    # ON for everyone since Nov 20 2026 (owner: v3 live). SCOUT_UI_V3=0 (Render env, read per request, no deploy) restores
    # today's classic pages for everyone at once.
    return os.environ.get("SCOUT_UI_V3", "1").strip().lower() not in ("0", "false", "off", "no")


def preview_value(admin_token):
    """The owner's preview cookie value: HMAC-SHA256(ADMIN_TOKEN, purpose), never the token itself. None without a token."""
    if not admin_token:
        return None
    return hmac.new(admin_token.encode("utf-8"), b"scout-ui-v3-preview-1", hashlib.sha256).hexdigest()[:40]


def preview_ok(cookie_value, admin_token):
    want = preview_value(admin_token)
    return bool(want and cookie_value) and hmac.compare_digest(cookie_value.encode("utf-8", "replace"), want.encode("utf-8"))


def _file(path):
    mt = path.stat().st_mtime
    hit = _FILES.get(path)
    if hit and hit[0] == mt:
        return hit[1]
    data = path.read_bytes()
    _FILES[path] = (mt, data)
    return data


def route(path):
    """-> (bytes, content type, cache key) for a fixed v3 asset path, or None (the caller's unknown-route answer).
    Fixed names only: a request path never reaches the filesystem except as one of these names."""
    m = ROUTE.match(path)
    if not m:
        return None
    if m.group(3):
        name = m.group(3)
        if name not in ART:
            return None
        return _file(V3 / "art" / (name + ".svg")), CTYPE[".svg"], ("v3", "art", name)
    if m.group(5):
        name = m.group(5)
        if name not in PHOTO:
            return None
        return _file(V3 / "photo" / (name + ".webp")), CTYPE[".webp"], ("v3", "photo", name)
    if m.group(4):
        name = m.group(4)
        if name not in FONT:
            return None
        if name == "board-display":
            # Static 790 cut of our own Manrope. Keep all board faces on the
            # same font route so a client can disable them as a group.
            return _file(V3.parent / "iphone" / "PGWDisplay-ExtraBold.woff2"), CTYPE[".woff2"], ("v3", "font", name)
        return _file(V3 / "font" / (name + ".woff2")), CTYPE[".woff2"], ("v3", "font", name)
    name = f"{m.group(1)}.{m.group(2)}"
    if name not in BUNDLES:
        return None
    return bundle(name), CTYPE["." + m.group(2)], ("v3", name)


# tour-1220 (owner 2026-11-20 / 2026-12-20: "make a walk through for the grader"): the walkthrough + "What everything does" guide are the
# last part of the member bundles (web/v3/tour.js, tour.css), so they need no route, request or page tag of their own and are cached and
# versioned exactly as the rest of the bundle. SCOUT_TOUR=0 (read per request, no deploy) leaves them out: the member bundles are then the
# earlier bytes, and the pages never carried a tag for them.
TOUR_PARTS = ("tour.css", "tour.js")


def tour_on():
    """The walkthrough and guide for members: ON unless SCOUT_TOUR=0 / false / off / no."""
    return os.environ.get("SCOUT_TOUR", "1").strip().lower() not in ("0", "false", "off", "no")


# changelog-bell-1220 (WAVE_B_SPEC S22, bell_feed.py): the bell, What's new, Share to Discord (bell.*) and the per-page tours on the
# walkthrough engine (page-tours.js, after tour.js) - appended to the member bundles only while SCOUT_WB_POLISH=1 (server DEFAULT_ON;
# Render "0" = the bundles' earlier bytes). Kept out of BUNDLES so that table stays one line per bundle for the other tracks.
POLISH_PARTS = {"member.css": ("bell.css",), "member.js": ("bell.js", "page-tours.js")}
# notify-1227 (notify.py, SCOUT_NOTIFY, on in the running server): the notification settings on Account & tools and on Alerts. "0" = the earlier bytes.
NOTIFY_PARTS = {"member.css": ("notify.css",), "member.js": ("notify.js",)}

# distinct-1220 (distinct_api.py): the slip check, Explain this slip, tracked-pick updates, My picks review and share card are the
# member bundles' own parts (web/v3/distinct.css, distinct.js), so they need no route or page tag. With every SCOUT_WB_* flag of
# that track at "0" the member bundles are the earlier bytes.
DISTINCT_PARTS = ("distinct.css", "distinct.js")

# cards-1223 (owner 2026-12-23: "our cards should look better with better data than this our form cards are in the right direction"): the
# phone board's own card (web/upgrade-hub.js phoneCard), its sheet and the compact phone head. The page's head script marks the page, the
# hub draws the card only on a marked page, and the sheet is the member bundle's own part. SCOUT_CARDS_1223=0 (read per request, no
# deploy) sends neither: the page, both bundles and every card are then the earlier ones.
CARDS_PART = "cards-1223.css"


def cards_on():
    """The phone board's card of 2026-12-23: ON unless SCOUT_CARDS_1223=0 / false / off / no."""
    return os.environ.get("SCOUT_CARDS_1223", "1").strip().lower() not in ("0", "false", "off", "no")


def switch_on():
    """cardswitch-1223 (owner 2026-12-23: "make sure player cards don't refresh after switching a different prop so people can check maps
    easily"): the open card stays one card from prop to prop; the page's head marks it (data-pg-switch), web/upgrade-hub.js and
    web/v3/player.js do the rest. ON unless SCOUT_CARD_SWITCH=0 / false / off / no (read per request, no deploy)."""
    return os.environ.get("SCOUT_CARD_SWITCH", "1").strip().lower() not in ("0", "false", "off", "no")


def qol_on():
    """qol-1223: the small helps on the board, the slip and My picks (features.qol for upgrade.js and the hub, web/v3/qol-1223.* for the rest):
    ON unless SCOUT_QOL_1223=0 / false / off / no (read per request, no deploy). Off = the pages work as before; the repairs in upgrade.js, upgrade-hub.js
    and scout-build.js stay, the two in web/v3/qol-1223.* (Back closes a sheet, the place of the ended sign-in notice) go with it."""
    return os.environ.get("SCOUT_QOL_1223", "1").strip().lower() not in ("0", "false", "off", "no")


def my_sports_on():
    """my-sports-1223 (owner 2026-12-23: members "can choose what sports they want to see first"): the sheet to pick and order sports, the row
    that shows only those, the page that opens on the first one (features.my_sports for the hub, server.MY_SPORTS_HEAD, web/v3/my-sports.*):
    ON unless SCOUT_MY_SPORTS=0 / false / off / no (read per request, no deploy). Off = every row and picker as before; a saved choice stays saved."""
    return os.environ.get("SCOUT_MY_SPORTS", "1").strip().lower() not in ("0", "false", "off", "no")


def my_sports_ask_on():
    """The one small question on a member's first plain visit ("Pick your sports"): ON unless SCOUT_MY_SPORTS_ASK=0."""
    return my_sports_on() and os.environ.get("SCOUT_MY_SPORTS_ASK", "1").strip().lower() not in ("0", "false", "off", "no")


# app-feel-1222 (owner 2026-12-22: "our app feels and act's like a site fix this issue also"): the installed iPhone app (and the page
# opened from the home screen) gets its own touch, never its own look (owner 2026-12-23: "keep this header and style"): app-feel.* = screens
# that slide, sheets that follow the finger, nothing that bounces, selects or flashes; app-live.* = the last place, no connection, fresh lines. Everything is under html[data-app-feel], a mark the
# head sets before the first paint, so a browser tab is untouched. SCOUT_APP_FEEL=0 (read per request) leaves the parts and the mark out.
APP_PARTS = {"member.css": ("app-feel.css", "app-live.css"), "member.js": ("app-open.js", "app-feel.js", "app-live.js")}
# applike-1223 (owner 2026-12-23: "make sure the app behaves like a app and not like a site"): back where it was after the phone loaded the page again,
# no zoom, our own pages stay in the app. SCOUT_APP_LIKE=0 (read per request) leaves these two out.
APP_LIKE = {"member.css": "app-like.css", "member.js": "app-like.js"}
APP_MARK = (b"if(/(?:^|\\s)PropGraderApp\\/1\\.0(?:\\s|$)/.test(navigator.userAgent)){r.setAttribute('data-pg-iphone','');r.setAttribute('data-app-feel','')}"
            b"else if(navigator.standalone===true)r.setAttribute('data-app-feel','');")


# app-native-1223: the iPhone app names itself in every request (iphone_welcome.APP_UA), so its member page can be its own copy (page(app=True)):
#   the last sport, app and tab are in the address before the page asks for a board (app-open.js, first in the head), and
#   the first frame (app-first.html: the brand bar, the head of the page that opens, the bottom bar) is painted without waiting for a style sheet, a script or an answer.
# Every other request gets the same bytes and cache key as before; SCOUT_APP_FEEL=0 sends the app those too.
APP_UA = re.compile(r"(?:^|\s)PropGraderApp/1\.0(?=\s|$)")
_SHEET = re.compile(rb'<link\b[^>]*\brel="stylesheet"[^>]*>')
_OWN = re.compile(rb'\bhref="(/[^"/][^"]*)"')
_ON = b"this.onload=this.onerror=null;this.media='all'"
# the three sheets server.upgrade_page's script adds to the head: they wait beside the page too, and still answer scoutStylesReady
UPGRADE_LINK = b"link.onload=link.onerror=resolve;"
UPGRADE_LATE = b"link.media='print';link.dataset.afCss='';link.onload=link.onerror=()=>{link.onload=link.onerror=null;link.media='all';resolve();};"
PLAIN_OPEN = b"<script>(function(){\nif(location.pathname!=='/'||location.search||"           # how server.MY_SPORTS_HEAD begins
UPGRADE_SHEETS = (b"/upgrade/upgrade.css", b"/upgrade/hub.css", b"/upgrade/hub-plus.css")


def community_on():
    """The Community tab is in the member bundles (community-1223, bundle())."""
    return os.environ.get("SCOUT_RESEARCH_1220") != "0" and os.environ.get("SCOUT_COMMUNITY_SLIPS", "1").strip() != "0"


def tools_new_on():
    """tools-new-1224 (owner 2026-12-24: "upgrade sheets etc also"): the tools that stood on the old pages are sections of the board's own page
    (features.tools_new for the hub's links, web/v3/tools-new.js, server.TOOLS_NEW_HEAD): ON unless SCOUT_TOOLS_NEW=0 / false / off / no
    (read per request, no deploy). Off = the links lead to the old pages, which stay as they are."""
    return os.environ.get("SCOUT_TOOLS_NEW", "1").strip().lower() not in ("0", "false", "off", "no")


def delete_on():
    """delacct-1224 (account_delete.py): the row "Delete account" on the account card and under the sign-in gate (web/v3/account-delete.*):
    ON unless SCOUT_DELETE_ACCOUNT=0 (read per request, no deploy). Off = both bundles are the earlier bytes."""
    return scout_flags.unless_off("SCOUT_DELETE_ACCOUNT")


def app_feel_on():
    # on again since apphead-1223: the app's own header is out of it, its signed-in pages are the site's phone pages
    return os.environ.get("SCOUT_APP_FEEL", "1").strip().lower() not in ("0", "false", "off", "no")


def app_parts(name):
    parts = APP_PARTS[name]
    if os.environ.get("SCOUT_APP_LIKE", "1").strip().lower() in ("0", "false", "off", "no"):
        return parts
    return parts[:-1] + (APP_LIKE[name], parts[-1])               # app-live.js stays the last one: it takes the first frame away


def for_app(name, user_agent):
    return name == "cs2" and app_feel_on() and isinstance(user_agent, str) and len(user_agent) <= 1024 and bool(APP_UA.search(user_agent))


def _script(part):
    """one of our own script parts as an inline script: without the comment at its top"""
    js = _file(V3 / part)
    return b"<script>" + js[js.index(b"*/") + 2:].strip().replace(b"</", b"<\\/") + b"</script>"


APP_VIEW = re.compile(rb'<meta name="viewport"[^>]*>')


def app_scale():
    """app-size-1224 (owner 2026-12-24, with a picture of the site in Safari at 75 %: "Make the in app feel & look like this"): how large the
    iPhone app shows its page. 0.75 = a page a third wider on the same glass, so more of the board and the phone layout of 536 px. Read per
    request, no deploy: SCOUT_APP_SCALE=1 (or 0, off, no, false) is the size before, 0.74 to 1 in between (below that the largest iPhone, 440 wide, passes
    600 px and leaves the phone layout). The site itself never changes."""
    say = os.environ.get("SCOUT_APP_SCALE", "0.75").strip().lower()
    if say in ("off", "no", "false"):
        return 1.0
    try:
        v = round(float(say), 3)
    except ValueError:
        return 0.75
    return v if 0.74 <= v <= 1 else 1.0


def _app_size(out):
    v = app_scale()
    if v == 1:
        return out
    s = b"%g" % v
    # shell.js and app-like.js leave a page alone that says both maximum-scale and user-scalable
    return APP_VIEW.sub(b'<meta name="viewport" content="width=device-width, initial-scale=' + s + b', minimum-scale=' + s + b', maximum-scale=' + s + b', user-scalable=no">', out, count=1)


def _app_copy(out):
    """The page as the iPhone app gets it. No style sheet holds up the first paint: each is fetched at once (preload) and switched on when it is
    in (the same place in the head, so the same order of rules); app-first.html stands in front until they and the scripts are ready."""
    i, j = out.find(b"<link"), out.find(b"</head>")
    mine = out.find(PLAIN_OPEN, 0, max(i, 0))                    # server.MY_SPORTS_HEAD comes after the app's own last place, which looks at the address first
    i = mine if mine > 0 else i
    k = out.find(b">", out.find(b"<body", j)) + 1
    if not 0 < i < j < k:
        return out
    own = []

    def late(m):
        ours = _OWN.search(m.group(0))
        if ours:
            own.append(ours.group(1))
        return m.group(0)[:-1] + b' media="print" onload="' + _ON + b'"' + (b' onerror="' + _ON + b'" data-af-css>' if ours else b">")
    head = _SHEET.sub(late, out[i:j])
    if UPGRADE_LINK in head:
        head = head.replace(UPGRADE_LINK, UPGRADE_LATE, 1)
        own += UPGRADE_SHEETS
    first = _file(V3 / "app-first.html")
    if community_on():                       # the row of views the page will draw has Community in it
        first = first.replace(b'<div class="a-vw">', b'<div class="a-vw a-cm">', 1)
    # my-sports-1223: app-open.js runs before anything else here, server.MY_SPORTS_HEAD included, so it is told the switch
    return (out[:i] + (b"<script>window.scoutMySports=true</script>" if my_sports_on() else b"") + _script("app-open.js") + b"".join(b'<link rel="preload" href="' + h + b'" as="style">' for h in own)
            + b'<link rel="preload" href="/v3/font/board-display.woff2" as="font" type="font/woff2" crossorigin>'
            + head + out[j:k] + first[first.index(b"-->") + 3:].strip() + out[k:])


def _distinct_on():
    import distinct_api
    return distinct_api.any_on()


def bundle(name):
    parts = BUNDLES[name]
    if name.startswith("member."):                                              # distinct-1220
        parts = (parts + ((DISTINCT_PARTS[0],) if name.endswith(".css") else (DISTINCT_PARTS[1],))) if _distinct_on() else parts
    if name.startswith("member.") and os.environ.get("SCOUT_CS2_COMPARE") == "0":
        parts = tuple(p for p in parts if p not in ("duos.css", "duos.js", "duo-card.js"))
    if name.startswith("member.") and os.environ.get("SCOUT_RESEARCH_1220") == "0":
        parts = tuple(p for p in parts if not p.startswith(("research", "splits.", "pricing.", "line-replay.")))
    if name.startswith("member.") and os.environ.get("SCOUT_COMMUNITY_SLIPS", "1").strip() == "0":          # community-1223
        parts = tuple(p for p in parts if not p.startswith("research-community."))
    if name.startswith("member.") and (os.environ.get("SCOUT_RESEARCH_TICKETS") == "0"
                                       or os.environ.get("SCOUT_TEAM_ODDS", "1").strip().lower() in ("0", "false", "off", "no")):
        parts = tuple(p for p in parts if not p.startswith("research-tickets."))
    if not tour_on():
        parts = tuple(p for p in parts if p not in TOUR_PARTS)
    if name.startswith("member."):                      # bl-1222 (SCOUT_BOOKS_ON_CARDS, card_books.py): every book's line on the card
        import card_books
        parts = tuple(parts) + (("book-lines" + name[6:],) if card_books.on() else ())
        if qol_on():
            parts += ("qol-1223" + name[6:],)
        if my_sports_on():
            parts += ("my-sports" + name[6:],)
        if tools_new_on():
            parts += ("tools-new" + name[6:],)
        if delete_on():
            parts += ("account-delete" + name[6:],)
        if name == "member.js" and scout_flags.unless_off("SCOUT_NOTIFY"):      # notify-1227: window.scoutPush, before notify.js that uses it
            parts += ("notify-device.js",)
    if name == "member.css" and cards_on():            # cards-1223
        parts = tuple(parts) + (CARDS_PART,)
    # --- changelog-bell-1220 (SCOUT_WB_POLISH, server DEFAULT_ON): bell + What's new + Share to Discord + page tours, last ---
    if name in POLISH_PARTS and os.environ.get("SCOUT_WB_POLISH", "").strip() == "1":
        parts = tuple(parts) + POLISH_PARTS[name]
    # --- /changelog-bell-1220 ---
    if name in NOTIFY_PARTS and os.environ.get("SCOUT_NOTIFY", "").strip() == "1":
        parts = tuple(parts) + NOTIFY_PARTS[name]
    if name in GENIE_PARTS and "genieall" in launch_parts().split():
        parts = tuple(parts) + tuple(p for p in GENIE_PARTS[name] if (V3 / p).exists())
    if name in APP_PARTS and app_feel_on():                                     # app-feel-1222, last: it only rearranges what is there
        parts = tuple(parts) + app_parts(name)
    key = (tuple(parts), tuple((V3 / p).stat().st_mtime for p in parts))      # the names too: a fresh checkout can give all files one time
    hit = _BUNDLE.get(name)
    if hit and hit[0] == key:
        return hit[1]
    with _LOCK:                              # single flight
        hit = _BUNDLE.get(name)
        if hit and hit[0] == key:
            return hit[1]
        sep = b"\n;\n" if name.endswith(".js") else b"\n"
        out = sep.join(b"/* ---- web/v3/" + p.encode() + b" */\n" + _file(V3 / p) for p in parts)
        _BUNDLE[name] = (key, out)
        return out


def card_layout():
    """The player card layout members get by default (owner 2026-12-04 "Deploy the update"): 3 = selection rail + one research
    view. Rollback SCOUT_CARD_LAYOUT=1 (the earlier card, byte-identical head). A browser's own ?card=N choice still wins."""
    v = (os.environ.get("SCOUT_CARD_LAYOUT") or "3").strip()
    return v if v in ("1", "2", "3") else "3"


# launch-1225 (owner 2026-12-24: "get the app ready by tomorrow"): one mark on the member page's <html>, data-launch="crest evidence ...", names
# the parts that are on; the scripts only read it. LAUNCH_WAIT parts change the look of an approved page, so they stay off until the owner has
# seen pictures. SCOUT_LAUNCH_ON=why,tour5 turns waiting parts on, SCOUT_LAUNCH_OFF=slide takes parts out (both read per request).
# Dec 24, 2026, owner: "Turn it all on", "In app too": calmedge, evline, evtop, folding, tour5 and why are on. Dec 27 (UTC): the App Store page is up, so "store" is on.
LAUNCH = ("app", "ask", "bar", "calmedge", "cancel", "crest", "empty", "ev", "evidence", "evline", "evtop", "failed", "folding", "games", "genieall", "matchup",
          "more", "offered", "place", "pointer", "share", "slide", "slip", "slippic", "store", "theme", "throw", "tour5", "why", "windows")
LAUNCH_WAIT = ("facts", "oneprop", "repeats", "slipcolor", "sortsheet", "when")


# genieall (launch part): the typed request on the board and in Auto-build. Only while the part is on, last before the app's own parts
GENIE_PARTS = {"member.css": ("genie-board.css", "genie-build.css"), "member.js": ("genie-build.js",)}


def launch_parts():
    def named(env):
        return set(re.split(r"[\s,]+", (os.environ.get(env) or "").lower()))
    on, off = named("SCOUT_LAUNCH_ON"), named("SCOUT_LAUNCH_OFF")
    return " ".join(sorted(p for p in LAUNCH + LAUNCH_WAIT if (p in LAUNCH or p in on) and p not in off and "all" not in off))


def head(name):
    stem, sport = PAGES[name]
    lay = card_layout()
    return (b'<script>(function(){var r=document.documentElement,t=null;window.scoutV3=true;'
            # Generic board scripts run before the member bundle. Advertise the
            # first-board route here, then publish line helpers when available.
            + (b"window.scoutCardUI={firstBoard:true};" if stem == "member" else b"")
            + (b"window.scoutCardDefault='" + lay.encode() + b"';" if lay != "1" else b"")
            + (b"r.dataset.pgCards='1';" if stem == "member" and cards_on() else b"")
            + (b"r.dataset.pgSwitch='1';" if stem == "member" and switch_on() else b"") +
            b"try{t=localStorage.getItem('scout-theme');}catch(e){}if(t==='light'||t==='dark')r.dataset.theme=t;"
            + (b"r.dataset.launch='" + launch_parts().encode() + b"';" if stem == "member" else b"")
            + (APP_MARK if stem == "member" and app_feel_on() else b"") + b"})();</script>"
            b'<link rel="stylesheet" href="/v3/' + stem.encode() + b'.css">'
            # ct-1204 (card speed): the layout-3 card's two fonts load with the page, not on the first card open (a late swap re-flows it)
            + (b'<link rel="preload" href="/v3/font/manrope-latin.woff2" as="font" type="font/woff2" crossorigin>'
               b'<link rel="preload" href="/v3/font/inter-latin.woff2" as="font" type="font/woff2" crossorigin>'
               if stem == "member" and lay == "3" else b"")), sport, stem


def sports_on():
    """The sports the signed-out pages name (landing copy, its sport count): the four always on, plus soccer / tennis when their
    expansion switch is on (the same SCOUT_<SPORT>_ENABLED the sports service reads). Display only."""
    out = ["cs2", "lol", "nba", "nfl"]
    for sp in ("soccer", "tennis"):
        if os.environ.get(f"SCOUT_{sp.upper()}_ENABLED") == "1":
            out.append(sp)
    return " ".join(out)


def page(body, name, app=False):
    """The v3 copy of a page's bytes (already upgraded or not). Memoised per body OBJECT, as upgrade_page is (and per sport list on
    the landing page, two env reads). app = the iPhone app's own copy (for_app)."""
    sp = sports_on() if name == "landing" else ""
    key = (id(body), name, sp, card_layout(), cards_on(), switch_on(), launch_parts(), app_feel_on(), app and my_sports_on(), app and community_on(), app and app_scale(), tools_new_on())
    hit = _PAGE.get(key)
    if hit is not None and hit[0] is body:
        return hit[1]
    with _LOCK:
        hit = _PAGE.get(key)
        if hit is not None and hit[0] is body:
            return hit[1]
        out = _build(body, name)
        if sp:                               # the landing's sport list, on the <html> mark _build added
            out = out.replace(b'<html data-ui-v3="1"', b'<html data-v3-sports="' + sp.encode() + b'" data-ui-v3="1"', 1)
        if app:
            out = _app_size(_app_copy(out))
        if len(_PAGE) > 24:                  # a handful of pages x variants; old versions drop when a file changes
            _PAGE.clear()
        _PAGE[key] = (body, out)
        return out


def _build(body, name):
    i, j = body.rfind(b"</head>"), body.rfind(b"</body>")
    if not 0 <= i < j:                       # a page without its markers goes out as it is
        return body
    h, sport, stem = head(name)
    if b"family=Outfit" not in body:         # Outfit 400 / 500 / 600 only (the record page loads no Outfit of its own)
        h = b'<link rel="stylesheet" href="https://fonts.googleapis.com/css2?family=Outfit:wght@400;500;600&display=swap">' + h
    tail = b'<script src="/v3/' + stem.encode() + b'.js" defer></script>'
    out = body[:i] + h + body[i:j] + tail + body[j:]
    out = out.replace(NEXT_SWITCH, b"const ck=document.cookie,NEXT=false,_v3next=", 1)
    mark = b'<html data-ui-v3="1" data-v3-page="' + name.encode() + b'" data-sc-sport="' + sport.encode() + b'"' + (b' data-tools-new="1"' if stem != "landing" and tools_new_on() else b"")   # shell.js: More without a hub
    k = out.find(b"<html")
    if k >= 0 and out[k + 5:k + 6] in (b" ", b">"):
        out = out[:k] + mark + out[k + 5:]
    return out
