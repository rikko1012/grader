"""Signed-out iPhone welcome. The app marker selects presentation only.

This module reads the same published examples and league/platform switches as
the site. No account, paid endpoint, price API or member snapshot is read.
"""

import json
import os
import re
from functools import lru_cache

APP_UA = re.compile(r"(?:^|\s)PropGraderApp/1\.0(?=\s|$)")
PREFIX = "/iphone/"
# Original 160px portraits from the same 17 Dec board captures as the
# examples. Only these versioned local files are public. Never import a path
# from a row or request the live member image index for a guest.
_PORTRAITS = {
    ("cs2", "BBL", "salazar"): "sample-cs2-salazar-e09f982325.webp",
    ("cs2", "HEROIC", "MartinezSa"): "sample-cs2-martinezsa-c567b66ed8.webp",
    ("cs2", "HEROIC", "susp"): "sample-cs2-susp-43618c82a1.webp",
    ("cs2", "HEROIC", "Chr1zN"): "sample-cs2-chr1zn-0573184a1c.webp",
    ("cs2", "HEROIC", "nilo"): "sample-cs2-nilo-96a36f85c0.webp",
    ("cs2", "HEROIC", "Brollan"): "sample-cs2-brollan-a06c1077ed.webp",
    ("nfl", "LAC", "Ladd McConkey"): "sample-nfl-mcconkey-f39f4eaf2d.webp",
    ("nba", "PHI", "LeBron James"): "sample-nba-james-2b344f870c.webp",
}
ASSETS = {
    **{name: "image/webp" for name in _PORTRAITS.values()},
    "field.webp": "image/webp",
    "replay-kyrie-6442.webp": "image/webp",
    "replay-ladd-4612826.webp": "image/webp",
    "replay-nilo-20119.webp": "image/webp",
    "replay-nba-daniels-b2335e9de5.webp": "image/webp",
    "replay-cs2-ammar-e78f4c652f.webp": "image/webp",
    "tour-faces-5c47908492.webp": "image/webp",             # the tour's other players (web/tour/day.json says who)
    "tour-logos-26dd03b7db.webp": "image/webp",
    "Archivo-854d.woff2": "font/woff2",
    "archivo-OFL.txt": "text/plain",
    "PGWDisplay-ExtraBold.woff2": "font/woff2",
    "PGWSans-Semibold.woff2": "font/woff2",
    "pgw-OFL.txt": "text/plain; charset=utf-8",
    "BarlowCondensed-ExtraBold.woff2": "font/woff2",
    "BarlowCondensed-BoldItalic.woff2": "font/woff2",
    "barlowcondensed-OFL.txt": "text/plain; charset=utf-8",
}
SPORT_ORDER = ("nba", "nfl", "mlb", "nhl", "wnba", "cbb", "cfb", "soccer", "tennis",
               "cs2", "lol", "dota", "valorant", "cod")
VERSION = "2026-12-17"


def eligible(path, query, ua):
    valid_query = not query or bool(re.fullmatch("signin_error=(expired|no_account|whop|failed)", query))
    return (path == "/" and valid_query and os.environ.get("SCOUT_IPHONE_WELCOME", "1") != "0"
            and os.environ.get("SCOUT_RESEARCH_1220", "1") != "0"
            and APP_UA.search(ua or "") is not None)


def catalog():
    """Supported interests, including off-season sports. Live tabs stay source-driven."""
    import landing_multi as first
    import workspace_newsports
    import ui_v3
    have = set(first.sports(ui_v3.sports_on().split())) | set(workspace_newsports.enabled())
    sports = tuple(s for s in SPORT_ORDER if s in have)
    approved = {}
    for kind, items in (("pickem", first.apps()), ("sportsbook", first.books())):
        for key, title in items:
            if re.fullmatch("[a-z0-9_]{1,28}", key) and title and key not in approved:
                approved[key] = (key, title, kind)
    # The app picker is a preference control. Only include providers served by
    # the board, even when the marketing page highlights a smaller selection.
    import book_providers as books
    import market_column
    # EPICK confirmed legacy withdrawals only on 2026-12-22. Do not
    # invite a selection while the old integration remains configured.
    approved.pop("epick", None)
    for key in ("hardrockbet", "thunderpick"):
        if books.enabled(key) and set(books.providers()[key]["sports"]).intersection(sports):
            approved[key] = (key, books.providers()[key]["label"], "sportsbook")
    if sports and market_column.enabled():
        for key, label in (("kalshi", "Kalshi"), ("polymarket", "Polymarket")):
            if key in market_column.EXCHANGES:
                approved[key] = (key, label, "exchange")
        import novig_quotes
        if novig_quotes.enabled():
            approved["novig"] = ("novig", "Novig", "exchange")
    return sports, tuple(approved.values())


def _pick(obj, keys):
    return {key: obj[key] for key in keys.split() if key in obj}


def _portrait(row, sport):
    key = (sport, row.get("team"), row.get("name"))
    if all(isinstance(v, str) for v in key):
        asset = _PORTRAITS.get(key)
        if asset:
            row["portrait"] = asset


def example(source, sport, approved):
    """Project only the fields the published examples actually use."""
    c = source["cards"][sport]
    card = _pick(c, "sport name team opp role stat per app line side p g proj")
    if card.get("sport") == sport:
        _portrait(card, sport)
    card["lines"] = [_pick(r, "app label line side p g from") for r in c["lines"] if r["app"] in approved]
    card["hist"] = {k: _pick(t, "n over under") for k, t in c["hist"].items()
                    if k in ("l5", "l10", "l20", "h2h", "szn")}
    if sport == "cs2":
        duo = c["duo"]
        card["duo"] = _pick(duo, "role team days maps")
        card["duo"]["rivals"] = []
        for r in duo["rivals"]:
            row = _pick(r, "name role team maps met won series")
            if card.get("sport") == sport and row.get("team") == card.get("opp"):
                _portrait(row, sport)
            row["stats"] = [[label, a, b] for label, a, b in r["stats"]]
            card["duo"]["rivals"].append(row)
    else:
        card["games"] = [[date, value] for date, value in c["games"][-20:]]
    return card


@lru_cache(maxsize=4)
def _html(sports, apps, template, css, js, public, purchases):
    source = json.loads(public)
    if VERSION not in source["about"]:
        raise ValueError("the interactive example must be checked against its source date")
    approved = {key for key, _, _ in apps}
    examples = {s: example(source, s, approved) for s in ("nfl", "nba", "cs2") if s in sports}
    from seo import WHOP_RATING
    data = {"store": WHOP_RATING, "sports": sports, "apps": apps, "examples": examples, "date": VERSION}
    if purchases:
        data["purchases"] = True
    payload = json.dumps(data, ensure_ascii=True, allow_nan=False, separators=(",", ":"))
    payload = payload.replace("&", "\\u0026").replace("<", "\\u003c").replace(">", "\\u003e")
    return (template.replace(b"/*WELCOME_CSS*/", css).replace(b"/*WELCOME_JS*/", js)
            .replace(b"__WELCOME_DATA__", payload.encode("ascii")))


def purchases_ready():
    # Expose one capability bit only. An incomplete deployment must never
    # solicit transactions that the server cannot verify or disrupt Whop login.
    try:
        import apple_purchase
        return apple_purchase.offered() is True
    except (ImportError, OSError, ValueError, RuntimeError):
        return False


def page(web_file):
    return _html(*catalog(), web_file("iphone/welcome.html"), web_file("iphone/welcome.css"),
                 web_file("iphone/welcome.js"), web_file("v3/landing-multi3.json"), purchases_ready())
