"""The product tour: /tour on the site (page(srv)), and what the iPhone app opens with for someone who is not signed in (app_page):
an opening screen, the way in for people who have a membership already, the same tour, and a plan step of its own.

The tour ships its text, controls, logos and primary evidence in the page.
The app also preloads its lead portrait and display type. Only published facts are used:
- the archived rows, example and saved slips of web/v3/landing-multi3.json, read from the board on iphone_welcome.VERSION
- web/tour/day.json: the same morning's two other examples, the counts of its boards, the replacement and one more saved slip; and the
  other sports' boards with the day they were read (boards). The board step shows every sport there is a saved board of, each with its day
- the sports and apps that are switched on now (iphone_welcome.catalog)
- the store's rating (seo.WHOP_RATING), the approved quotes (start_v2.QUOTES) and the plans on sale (plans.py)
- Genie's answers, made by the member app's own engine (workspace_genie) from the archived example
No account, session, live board or price API is read here: every visitor gets the same bytes.
"""
from __future__ import annotations

import base64
import importlib.util
import json
import math
import os
import re
import threading
import time
from functools import lru_cache
from html import escape

import iphone_welcome
import landing_multi2
import landing_multi3
import legal
import plans
import scout_flags
import seo
import start_v2

PATH = "/tour"
LETTERS = ("A+", "A", "A-", "B+", "B", "B-")
# The order of the logos in web/tour/logos.webp (scripts/build_tour_assets.py ORDER): new ones go at the end of both.
LOGOS = ("prizepicks", "underdog", "sleeper", "splash", "hotstreak", "draftkings", "unibet_au", "fanduel", "betrivers",
         "hardrockbet", "thunderpick", "kalshi", "polymarket", "novig", "betmgm", "caesars", "fanatics", "bet365", "thescore", "dabble")
INLINE = {"__FONT_HEAD__": ("tour/font-head.woff2", "font/woff2"), "__FONT_BODY__": ("tour/font-body.woff2", "font/woff2"),
          "__LOGOS__": ("tour/logos.webp", "image/webp"), "__GRAIN__": ("tour/grain.png", "image/png"),
          "__MARK__": ("tour/mark.webp", "image/webp")}
QUESTIONS = ("What is the projection?", "How often did this line hit?", "Is there a better line elsewhere?", "Did this line move?")
SITE_HEAD = ('<meta name="description" content="Call a real prop Over or Under, then see how Prop Grader grades it, '
             'what another app does to it, and the slip it builds.">\n<link rel="canonical" href="https://propsgrader.com/tour">\n<meta property="og:type" content="website">\n'
             '<meta property="og:title" content="Make the call. Then see the grade.">\n<meta property="og:description" content="Call a real prop '
             'Over or Under, then see how Prop Grader grades it. No account needed.">\n<meta property="og:url" content="https://propsgrader.com/tour">\n'
             '<meta property="og:image" content="https://propsgrader.com/landing/og.png">\n<meta name="twitter:card" content="summary_large_image">')
# The app's page decides before its first picture which of its screens that is: the one this phone was on (its own history entry), the way in
# (a sign-in that came back, or a phone someone signed in on before), or the opening screen. No code or address text is ever printed.
# "Someone signed in here before" is a yes and a day (web/tour/app.js writes it, a year keeps it), or the mark the board's own tour leaves.
APP_HEAD = ('<meta name="robots" content="noindex,nofollow">\n<meta name="format-detection" content="telephone=no">\n<script>(function(d){try{'
            "var s=(history.state||{}).pgTour,L=localStorage,k=JSON.parse(L.getItem('pgDoor')||'null');"
            "if(k&&k.in===1&&Date.now()-Date.parse(k.on)<316e8||L.getItem('scout-tour-v1'))d.known=''"
            '}catch(e){}'
            # Only the default NBA cover matches the first frame sent by the server.
            "var other=s&&(s.players||s.expanded||s.feature&&s.feature!=='nba');"
            "d.open=s?s.in?'in':s.step<0&&!other?'':'tour':'account' in d||'known' in d||/^\\?signin_error=/.test(location.search)?'in':''"
            '})(document.documentElement.dataset)</script>')
SCREEN = {False: 'data-scene="0"', True: 'data-app data-scene="door" data-stage="door"'}
PARTS = ("title", "words", "who", "dock", "in")            # web/tour/app.html: what the opening screen and the way in say, there before any script
# The opening screen's own lines: none of the three calls of the tour, both sides of the line, and one that is only a Lean.
DOOR = (("nba", "VJ Edgecombe"), ("cs2", "IceBerg"), ("nba", "LeBron James"), ("nfl", "Christian McCaffrey"), ("nfl", "Kyle Juszczyk"),
        ("nba", "Joel Embiid"))
# Builds whose saved slip holds CS2 kills. Auto-build takes no CS2 kills since Dec 18, so the tour says what these two do and shows no slip.
NO_SLIP = ("corr", "game")


# Someone signed in without a board: no membership, a payment on Whop that failed, an Apple subscription that ended or could not be charged.
ACCOUNTS = ("none", "due", "apple-ended", "apple-due", "apple-back")


def handles(path: str) -> bool:
    return path == PATH


def app_on() -> bool:
    """The iPhone app opens this tour. SCOUT_APP_TOUR=0 brings the earlier welcome (web/iphone/welcome.*) back."""
    return os.environ.get("SCOUT_APP_TOUR", "1") != "0"


def more_boards() -> bool:
    """The board step's sports beside NFL, NBA and CS2 (day.json "boards"). SCOUT_TOUR_SPORTS=0 leaves the three of Dec 17."""
    return os.environ.get("SCOUT_TOUR_SPORTS", "1") != "0"


def craft_on() -> bool:
    """Matte editorial polish on /tour and the iPhone app tour/plans. SCOUT_TOUR_CRAFT=0 restores the prior sheets byte for byte."""
    return scout_flags.unless_off("SCOUT_TOUR_CRAFT")


@lru_cache(maxsize=1)
def _has_pay() -> bool:
    return importlib.util.find_spec("pay") is not None


def pay_on() -> bool:
    """The page /pay is there and switched on for the app (pay.py says so itself). The app's plan step offers it only then."""
    if not _has_pay():
        return False
    import pay
    return bool(pay.on_in_app())


def apple_on(account=False) -> bool:
    """Apple subscriptions can be bought: SCOUT_APPLE_IAP=1, its keys and Apple's library are there, SCOUT_APPLE_OFFER is not 0. Never offered to
    someone whose running plan only waits for a payment, on Whop ("due") or with Apple ("apple-due"): a second plan would charge them twice."""
    if account in ("due", "apple-due"):
        return False
    try:
        import apple_purchase
        return apple_purchase.offered()
    except Exception:
        return False


def direct_on() -> bool:
    """The app's plan step takes the answers of an app that goes straight to Apple's payment sheet (window.pgPurchase, web/tour/app.js).
    SCOUT_APPLE_DIRECT=0: that function is not on the page, and the app opens its own purchase sheet first, as builds 6 and 7 do."""
    return scout_flags.unless_off("SCOUT_APPLE_DIRECT")


# What Apple charges in the United States, the only country the app is sold in (owner, Dec 25). The plan step shows it at once with a button that works;
# the App Store's own answer corrects it the moment it comes, and Apple's sheet always names the price before anybody confirms. Changed in App Store
# Connect: change it here on the same day. Sold in a second country: SCOUT_APPLE_LISTED=0 until this knows the country.
APPLE_PRICES = (("monthly", "$19.99"), ("yearly", "$199.99"))


def listed_on() -> bool:
    """SCOUT_APPLE_LISTED=0: the plan step waits for the App Store's answer before it shows a price, and after five seconds puts Whop first."""
    return scout_flags.unless_off("SCOUT_APPLE_LISTED")


def restore_on() -> bool:
    """Someone who has subscribed with Apple can come back: also while nothing new is sold (SCOUT_APPLE_OFFER=0), and for every account."""
    try:
        import apple_purchase
        return apple_purchase.enabled()
    except Exception:
        return False


def _plans_payload():
    """The plans on sale, in the registry's own words (plans.py): never a price Whop does not show."""
    rows = [p for p in plans.visible() if p.key in plans.DEFAULT_SHOWN] or [plans.get(k) for k in plans.DEFAULT_SHOWN]
    return [{"key": p.key, "label": p.label, "price": plans.money(p.price_cents), "text": plans.price_text(p), "terms": plans.terms(p),
             "url": plans.checkout(p.key), "pay": plans.pay_url(p.key)} for p in rows]


def _keep(row, keys):
    return {k: row[k] for k in keys.split() if k in row}


def _prop(row, approved, last=0):
    """One archived prop: what the member's row says, every app's own line, and with last=10 its latest values against the line."""
    out = _keep(row, "sport name team opp role stat per app proj only less")
    out["lines"] = [_keep(r, "app line side p g from") for r in row["lines"] if r["app"] in approved]
    out["hist"] = {k: _keep(t, "n over under") for k, t in row.get("hist", {}).items()}
    if last and row.get("games"):
        out["vals"] = [v for _, v in row["games"][-last:]]
        out["days"] = [d for d, _ in row["games"][-last:]]
    if row.get("duel"):
        out["duel"] = row["duel"]
    return out if any(r.get("g") for r in out["lines"]) else None


def _board(source, day, sports, approved):
    """The saved board rows, best chance first. The replacement pick is on it too, as it was that morning."""
    rows = [r for sp in ("nfl", "nba", "cs2") if sp in sports for r in source["sets"][sp]["rows"]]
    rows += [day["swap"]] if day["swap"]["sport"] in sports else []
    rows += [r for sp, b in day.get("boards", {}).items() if sp in sports for r in b["rows"]]
    mine = {id(r): next((x for x in r["lines"] if x["app"] == r["app"] and x.get("g") and x["app"] in approved), None) for r in rows}
    return [_prop(r, approved) for r in sorted((r for r in rows if mine[id(r)]), key=lambda r: -mine[id(r)]["p"])]


def _door(board):
    """The opening screen's lines, in the order they come up: from the saved board, each with a full count of its last ten games. A saved
    row counts its own side only, so the line must be a half: then every other game went the other way, none landed on it."""
    half = lambda p: next(r["line"] for r in p["lines"] if r["app"] == p["app"]) % 1 == .5      # noqa: E731
    have = {(p["sport"], p["name"]): p for p in board if (p["hist"].get("l10") or {}).get("n") == 10 and half(p)}
    return [have[k] for k in DOOR if k in have]


def _modes(source, day, sports, approved, *, app=False):
    fields = ("name", "sport", "stat", "line", "side", "g", "p", "per")
    detail = ("team", "match", "role") if app else ()
    out = []
    for b in source.get("builds", []):
        if b["id"] not in landing_multi3.BUILDS or (b.get("app") and b["app"] not in approved):
            continue
        b = {**b, **day["soon"]} if b["id"] == "soon" else {"id": b["id"]} if b["id"] in NO_SLIP else b
        if any(r["sport"] not in sports or r["g"] not in LETTERS for r in b.get("legs", [])):
            continue
        name, description, _, icon = landing_multi3.BUILDS[b["id"]]
        out.append(dict(id=b["id"], name=name, description=description, icon=icon,
                        app=b.get("app"), seen=b.get("seen"), fit=b.get("fit"),
                        legs=[{**{k: r[k] for k in fields}, **{k: r[k] for k in detail if r.get(k)}} for r in b.get("legs", [])],
                        why=[pair["text"] for pair in b.get("pairs", [])]))
        if app and b["id"] == "around":
            # Carry the recorded selection with the leg. Its position can change
            # between views, and the highest grade need not be the chosen pick.
            legs, index = out[-1]["legs"], b.get("anchor")
            if type(index) is int and 0 <= index < len(legs):
                leg = legs[index]
                pick = f'{leg["name"]} {leg["side"].title()} {leg["line"]:g} {leg["stat"]}'
                if b.get("pick") == pick:
                    leg["anchor"] = True
    return out


def genie_doc(card):
    """The archived card in the shape the member app hands to Genie (workspace_genie.answer reads nothing else)."""
    mine = next(r for r in card["lines"] if r["app"] == card["app"])
    line, last = card["line"], [v for _, v in (card.get("games") or [])[-10:]]
    tally = {"n": len(last), "under": sum(v < line for v in last), "over": sum(v > line for v in last), "push": sum(v == line for v in last)}
    return {
        "record": {
            "scout": {"side": card["side"], "p_" + card["side"]: card["p"] / 100, "projection": card["proj"], "grade": card["g"]},
            "offer": {"platform": mine["app"], "platform_label": mine["label"], "offer_id": "0", "line": line,
                      **({"moved_from": mine["from"]} if mine.get("from") else {})},
            "market": {"stat_label": card["stat"].lower(), "period_label": "" if card["per"] == "Full game" else card["per"]},
            "player": {"name": card["name"]}},
        "history": {"tally": tally, "avg": sum(last) / len(last)} if last else {},
        "books": [{"platform": r["app"], "platform_label": r["label"], "line": r["line"], "row_id": str(i)}
                  for i, r in enumerate(card["lines"], 1) if r is not mine]}


def _genie(card):
    """[[question, answer]]: the member app's own answers about the archived example, every sentence number-checked by its engine.
    The example holds five of that morning's lines, so "no other book" would be more than it knows (Polymarket had 8.5): it says "of these"."""
    import workspace_genie as genie
    if not card or not any(r["app"] == card["app"] for r in card["lines"]):
        return []
    doc, out = genie_doc(card), []
    for q in QUESTIONS:
        said = genie.answer(doc, q, card["side"])
        if said.get("matched"):
            out.append([q, " ".join(said["sentences"]).replace("No other book lists", "None of these lists")])
    return out


def _uri(data: bytes, kind: str) -> str:
    return "data:" + kind + ";base64," + base64.b64encode(data).decode("ascii")


def _poster(template, data):
    """The first app frame must be complete before the replay JSON and scripts arrive."""
    props, photos = data["props"], data["covers"]

    def number(v):
        return type(v) in (int, float) and math.isfinite(v)

    def offer(sport, book):
        return next((l for l in props.get(sport, {}).get("lines", ()) if l.get("app") == book and l.get("g")
                     and number(l.get("p")) and 0 < l["p"] < 100 and number(l.get("line")) and l["line"] > 0), None)

    def ten(p):
        values = p.get("vals") or ()
        return len(values) == 10 and all(number(v) and v >= 0 and int(v) == v for v in values)

    p, leg = props.get("nba", {}), offer("nba", "prizepicks")
    if not ("nba" in photos and p.get("stat") == "3-pointers made" and leg and leg["g"] == "B" and
            leg.get("side") == "under" and number(p.get("proj")) and p["proj"] < leg["line"] and ten(p)):
        return ""
    streak = 0
    for value in reversed(p["vals"]):
        if value >= leg["line"]:
            break
        streak += 1
    if streak < 5:
        return ""
    chapters = ["nba"]
    nfl, hi, lo = props.get("nfl", {}), offer("nfl", "underdog"), offer("nfl", "prizepicks")
    if ("nfl" in photos and nfl.get("stat") == "Receptions" and hi and lo and hi.get("side") == lo.get("side") == "under"
            and hi["line"] - lo["line"] == .5 and hi["g"] != lo["g"] and number(nfl.get("proj"))
            and ten(nfl) and lo["line"] in nfl["vals"]):
        chapters.append("nfl")
    cs = props.get("cs2", {})
    duel = cs.get("duel") or {}
    rivals = duel.get("rivals") or ()
    if ("cs2" in photos and cs.get("stat") == "Headshots" and offer("cs2", "prizepicks")
            and number(duel.get("me")) and duel["me"] > 0 and len(rivals) == 5
            and all(len(r) >= 3 and number(r[2]) and r[2] >= 0 for r in rivals)):
        chapters.append("cs2")
    icons = {
        "nba": '<circle cx="12" cy="12" r="9.5"/><path d="m5.3 18.7 13.4-13.4M5.3 5.3l13.4 13.4M3 9a8.3 8.3 0 0 1 12 12M9 3a8.3 8.3 0 0 0 12 12"/>',
        "nfl": '<path d="M20.6 3.4C8.7 1.9 1.9 8.7 3.4 20.6 15.3 22.1 22.1 15.3 20.6 3.4ZM9 15l6-6m-6 3 3 3m0-6 3 3M4 14l6 6m4-16 6 6"/>',
        "cs2": '<circle cx="12" cy="12" r="8"/><path d="M12 1v6m0 10v6M1 12h6m10 0h6M11 12h2"/>',
    }
    run = ("Five", "Six", "Seven", "Eight", "Nine", "Ten")[streak - 5]
    full_slip = any(m["id"] == "top" and m["legs"] for m in data.get("modes", ()))
    return template.format(
        name=escape(p["name"]), title=" ".join(f"<b>{escape(w)}</b>" for w in p["name"].split()),
        kicker=escape(" · ".join(filter(None, ["NBA", p.get("role")]))),
        match=escape(p["team"] + " vs " + p["opp"]), photo=escape(photos["nba"]),
        line=f'{leg["line"]:.1f}', projection=f'{p["proj"]:.1f}', chance=f'{leg["p"]:.1f}',
        app=data["logos"].index(leg["app"]), run=run,
        lead="Every player prop." if full_slip else run + " straight unders.",
        question="One board." if full_slip else "Why a B?",
        arrow='<svg viewBox="0 0 24 24" aria-hidden="true"><path d="m9 6 6 6-6 6"/></svg>',
        chapters="".join(f'<button type="button" data-act="edition" data-id="{s}" aria-pressed="{str(s == "nba").lower()}"><svg viewBox="0 0 24 24" aria-hidden="true">{icons[s]}</svg>{s.upper()}</button>'
                         for s in chapters))


@lru_cache(maxsize=8)
def _render(sports, apps, files, public: bytes, face: bytes, plans_json: str, app: bool, account, pay: bool, apple: bool = False,
            restore: bool = False, more: bool = True, direct: bool = False, listed: tuple = ()) -> bytes:
    source, files = json.loads(public), dict(files)
    day, approved = json.loads(files["tour/day.json"]), {a[0] for a in apps}
    if iphone_welcome.VERSION not in source["about"] or iphone_welcome.VERSION not in day["about"]:
        raise ValueError("the tour's examples must be checked against their own date")
    if not more:
        day.pop("boards", None)
    boards = {**{sp: {"counts": c, "date": iphone_welcome.VERSION} for sp, c in day["counts"].items()}, **day.get("boards", {})}
    first = iphone_welcome.example(source, "nfl", approved)
    props = {"nfl": _prop(first, approved, 10), "nba": _prop(day["nba"], approved, 10), "cs2": _prop(day["cs2"], approved)}
    data = {
        "date": iphone_welcome.VERSION,
        "sports": list(sports),
        "apps": [[a[0], a[1]] for a in apps],
        "logos": list(LOGOS),
        "props": {sp: p for sp, p in props.items() if p and sp in sports},
        "swap": _prop(day["swap"], approved) if day["swap"]["sport"] in sports else None,
        "board": (board := _board(source, day, sports, approved)),
        "counts": {sp: b["counts"] for sp, b in boards.items() if sp in sports},
        "days": {sp: b["date"] for sp, b in boards.items() if sp in sports},           # the US day each board was read on
        "modes": _modes(source, day, sports, approved, app=app),
        "genie": _genie(first) if "nfl" in sports else [],
        "store": list(seo.WHOP_RATING) if seo.WHOP_RATING else [],
        "quote": next(({"text": q, "by": by} for q, by, site in reversed(start_v2.QUOTES) if not site), None),      # left on Whop itself
        "plans": json.loads(plans_json),
        "faces": day["faces"], "strip": iphone_welcome.PREFIX + day["strip"], "face": {first["name"]: _uri(face, "image/webp")},
    }
    if not data["props"] or app and not _door(board):
        raise ValueError("no saved prop is left for the tour: its sports or apps are switched off")
    parts = dict.fromkeys(PARTS, "")
    bar, full_slip = "", False
    early_nav = poster = ""
    if app:
        data.update(door=_door(board), pay=pay, pick=plans.FEATURED)
        if apple:
            data["purchases"] = True                        # web/tour/app.js offers it only if the installed app can sell as well
            if listed:
                data["listed"] = dict(listed)
        if restore:
            data["restore"] = True
        if direct:
            data["direct"] = True
        data["face"][DOOR[0][1]] = _uri(files["tour/door-face.webp"], "image/webp")
        # Additional portraits are lazy requests only when these exact replay
        # players appear in a builder ticket. Never send a name to a provider.
        data["replay_faces"] = {
            "cs2:ammar": iphone_welcome.PREFIX + "replay-cs2-ammar-e78f4c652f.webp",
            "nba:Dyson Daniels": iphone_welcome.PREFIX + "replay-nba-daniels-b2335e9de5.webp",
        }
        data["covers"] = {key: iphone_welcome.PREFIX + src for key, name, src in (
            ("nba", "Kyrie Irving", "replay-kyrie-6442.webp"),
            ("nfl", "Ladd McConkey", "replay-ladd-4612826.webp"),
            ("cs2", "nilo", "replay-nilo-20119.webp"),
        ) if data["props"].get(key, {}).get("name") == name}
        parts = dict(re.findall(r"<!--part:([a-z]+)-->\s*(.*?)\s*(?=<!--part:|\Z)", files["tour/app.html"].decode("utf-8"), re.S))
        icon = _uri(files["tour/door-mark.webp"], "image/webp")
        poster = _poster(parts["poster"], data)
        full_slip = bool(poster and any(m["id"] == "top" and m["legs"] for m in data["modes"]))
        # Only use reviewed public Whop quotes here. Site reviews require the
        # current author's publication consent, which a cached replay cannot check.
        data["whop_quotes"] = [{"text": q, "by": by} for q, by, site in start_v2.QUOTES if not site]
        bar = parts["ask"]
        review_link = ""
        if data["whop_quotes"] or data["store"]:
            label = '<span aria-hidden="true">★</span> ' + escape(str(data["store"][0])) + ' · ' if data["store"] else ''
            review_link = ('<button type="button" class="member-reviews" data-act="reviews" aria-haspopup="dialog">'
                           + label + 'Whop store reviews</button>')
        parts["dock"] = parts["dock"].replace("__WHOP_REVIEWS__", review_link)
        if not any(m["legs"] for m in data["modes"]):
            parts["dock"] = parts["dock"].replace('data-act="auto"', 'data-act="auto" hidden')
        early_nav = "<script>" + files["tour/early-app.js"].decode("utf-8") + "</script>"
        parts = {k: parts[k].replace("__AGE__", legal.PLAY_NOTICE).replace("__ICON__", icon) for k in PARTS}
    # Page code first, then the pictures, the data last: nothing inside the data is ever read as a placeholder.
    def code(*names):
        body = "\n".join(files[n].decode("utf-8") for n in names if n in files)
        if app:
            # Only the source includes these stand-alone development notes.
            if names[0].endswith(".css"):
                body = re.sub(r"/\*.*?\*/", " ", body, flags=re.S)
            else:
                body = re.sub(r"(?m)^[ \t]*//[^\n]*$", "", body)
        return body

    fill = {"/*TOUR_CSS*/": code("tour/tour.css", "tour/craft-tour.css", "tour/app.css", "tour/app-replay.css", "tour/compare-app.css", "tour/receipt-app.css", "tour/cover-app.css", "tour/study-app.css", "tour/studio-app.css", "tour/genie-app.css", "tour/membership-app.css", "tour/flow-app.css", "tour/craft-app.css"),
            "/*TOUR_JS*/": code("tour/plans.js", "tour/app.js", "tour/app-replay.js", "tour/compare-app.js", "tour/receipt-app.js", "tour/cover-app.js", "tour/ask-replay.js", "tour/genie-app.js", "tour/flow-app.js", "tour/tour.js"),
            "__HEAD__": APP_HEAD + early_nav if app else SITE_HEAD, "__BAR__": bar,
            "__SCREEN__": SCREEN[app] + (" data-cover" if poster else "") + (" data-full-slip" if full_slip else ""),
            **{"__" + k.upper() + "__": v for k, v in parts.items()}}
    html = files["tour/tour.html"].decode("utf-8")
    if app:
        html = html.replace('<div id="head">', '<div class="tour-scroll"><div id="head">', 1)
        html = html.replace('<footer id="dock">', '</div><footer id="dock">', 1)
    for mark, text in fill.items():
        html = html.replace(mark, text)
    if app:                                                 # its first screens are written out above: nothing to hide without a script
        early = '<link rel="preload" href="/iphone/PGWDisplay-ExtraBold.woff2" as="font" type="font/woff2" crossorigin>'
        if poster and not account:
            early += '<link rel="preload" href="/iphone/Archivo-854d.woff2" as="font" type="font/woff2" crossorigin>'
            early += '<link rel="preload" href="' + data["covers"]["nba"] + '" as="image">'
        # Reuse the iPhone asset cache on return visits. Send one sprite for every
        # platform instead of embedding 42 KB of base64 in every private page.
        logos = iphone_welcome.PREFIX + "tour-logos-26dd03b7db.webp"
        early += '<link rel="preload" href="' + logos + '" as="image">'
        html = html.replace("__LOGOS__", logos)
        html = html.replace("<style>", early + "<style>", 1)
        html = html.replace("__FONT_HEAD__", iphone_welcome.PREFIX + "PGWDisplay-ExtraBold.woff2")
        html = re.sub(r"<noscript>.*?</noscript>\s*", "", html, flags=re.S)
    if not str(account).startswith("apple-"):               # what only an Apple subscriber reads is on their page alone
        html = re.sub(r'[ \t]*<(button|p)\b[^>]*class="(?:cta )?a(?:end|due|back)"[^>]*>.*?</\1>\s*?\n|<span class="(?:aend|adue|aback|ap)">.*?</span>', "", html)
    if not restore or account == "apple-back":              # there the first button is the restore
        html = re.sub(r'[ \t]*<button\b[^>]*class="have rest"[^>]*>.*?</button>\s*?\n', "", html)
    if account:                                             # someone signed in with a Whop account that has no membership, or a payment that failed
        html, told = re.subn(r'<html lang="en"(?=[ >])', f'<html lang="en" data-account="{account if account in ACCOUNTS else "none"}"', html, count=1)
        if not told:                                        # Dec 24: a style on this tag hid the mark for a day, and nobody was told anything
            raise ValueError("the tour's first tag cannot carry the account")
    for mark, (name, kind) in INLINE.items():
        if mark in html:
            html = html.replace(mark, _uri(files[name], kind))
    left = re.search(r"__[A-Z][A-Z_]+__|/\*TOUR_[A-Z]+\*/", html.replace("__TOUR_DATA__", "", 1))
    if left:
        raise ValueError("unfilled tour template: " + left.group(0))
    text = json.dumps(data, ensure_ascii=True, allow_nan=False, separators=(",", ":"))
    text = text.replace("&", "\\u0026").replace("<", "\\u003c").replace(">", "\\u003e")
    html = html.replace("__TOUR_DATA__", text)
    if poster:
        html = html.replace('<footer id="dock">', poster + '<footer id="dock">', 1)
    return html.encode("utf-8")


_LOCK = threading.Lock()
_FAILED = {}                                               # what a page could not be built from -> when it may be tried again
RETRY_S = 30


def _build(web_file, app: bool, account=False) -> bytes:
    sports, apps = iphone_welcome.catalog()
    sports = tuple(s for s in sports if s in landing_multi2.PROPS)     # the sports the home page names, so both say the same number
    apps = tuple(a for a in apps if a[0] not in landing_multi3.lm.DEAD_FEEDS)       # the landing pages' own list
    names = ["tour/tour.html", "tour/tour.css", "tour/tour.js", "tour/plans.js", "tour/day.json"]
    if craft_on():
        names.append("tour/craft-tour.css")
    names += ["tour/app.html", "tour/early-app.js", "tour/app.css", "tour/app.js", "tour/app-replay.css", "tour/app-replay.js",
              "tour/compare-app.css", "tour/compare-app.js", "tour/receipt-app.css", "tour/receipt-app.js",
              "tour/cover-app.css", "tour/study-app.css", "tour/cover-app.js", "tour/studio-app.css", "tour/door-face.webp", "tour/door-mark.webp",
              "tour/ask-replay.js", "tour/genie-app.js", "tour/genie-app.css", "tour/membership-app.css",
              "tour/flow-app.css", "tour/flow-app.js", *(["tour/craft-app.css"] if craft_on() else [])] if app else []
    files = tuple((n, web_file(n)) for n in (*names, *(v[0] for v in INLINE.values())))
    face = web_file("iphone/" + iphone_welcome._PORTRAITS[("nfl", "LAC", "Ladd McConkey")])
    args = (sports, apps, files, web_file("v3/landing-multi3.json"), face, json.dumps(_plans_payload(), separators=(",", ":")),
            app, account, app and pay_on(), app and apple_on(account), app and restore_on(), more_boards(), app and restore_on() and direct_on(),
            APPLE_PRICES if app and listed_on() else ())
    with _LOCK:                                             # a crowd at a cold start waits for one build; after that this is a lookup
        if _FAILED.get(args, 0) > time.monotonic():         # and one that failed is not tried again by every visitor
            raise ValueError("the tour could not be built from these files a moment ago")
        try:
            return _render(*args)
        except Exception:
            if len(_FAILED) >= 8:
                _FAILED.clear()
            _FAILED[args] = time.monotonic() + RETRY_S
            raise


def page(srv) -> bytes:
    return _build(srv.web_file, False)


def app_page(web_file, account=False) -> bytes:
    """The iPhone app for someone without a board: opening screen, sign-in, the tour and the plans. account: they are signed in with a
    Whop account that has no membership ("none") or whose last payment failed ("due"), or their Apple subscription ended ("apple-ended",
    "apple-due": Apple could not charge), so it opens on the sign-in screen and says so."""
    return _build(web_file, True, account)


def handle_get(handler, srv):
    return handler.send_shared(("page", "tour"), 200, page(srv), "text/html; charset=utf-8", keep=600,
                               headers={"Referrer-Policy": "strict-origin-when-cross-origin"})
