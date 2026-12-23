"""The product tour: /tour on the site, and the first screen of the iPhone app (page(srv) and app_page(web_file)).

One page, one request: the fonts, the logos and the first face travel inside it (scripts/build_tour_assets.py), so the first picture
on screen is the finished one. The other faces are one strip that loads after it. Only published facts are used:
- the archived rows, example and saved slips of web/v3/landing-multi3.json, read from the board on iphone_welcome.VERSION
- web/tour/day.json: the same morning's two other examples, the counts of its boards and the replacement the app gave
- the sports and apps that are switched on now (iphone_welcome.catalog)
- the store's rating (seo.WHOP_RATING), the approved quotes (start_v2.QUOTES) and the plans on sale (plans.py)
- Genie's answers, made by the member app's own engine (workspace_genie) from the archived example
No account, session, live board or price API is read here.
"""
from __future__ import annotations

import base64
import json
import os
import re
from functools import lru_cache

import landing_multi3
import iphone_welcome
import plans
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
APP_HEAD = '<meta name="robots" content="noindex,nofollow">\n<meta name="format-detection" content="telephone=no">'


def handles(path: str) -> bool:
    return path == PATH


def app_on() -> bool:
    """The iPhone app opens this tour. SCOUT_APP_TOUR=0 brings the earlier welcome (web/iphone/welcome.*) back."""
    return os.environ.get("SCOUT_APP_TOUR", "1") != "0"


def _plans_payload():
    """The plans on sale. A plan longer than a week also says what it comes to in a week (price x 12 / months / 52)."""
    out = []
    for key in plans.DEFAULT_SHOWN:
        p = plans.get(key)
        row = {"key": p.key, "label": p.label, "price": plans.money(p.price_cents), "period": p.period or "one-time",
               "url": plans.checkout(p.key)}
        if p.months:
            row["weekly"] = plans.money(round(p.price_cents * 12 / p.months / 52))
        out.append(row)
    return out


def _keep(row, keys):
    return {k: row[k] for k in keys.split() if k in row}


def _prop(row, approved, last=0):
    """One archived prop: what the member's row says, every app's own line, and with last=10 its latest values against the line."""
    out = _keep(row, "sport name team opp role stat per app proj")
    out["lines"] = [_keep(r, "app line side p g from") for r in row["lines"] if r["app"] in approved]
    out["hist"] = {k: _keep(t, "n over under") for k, t in row.get("hist", {}).items()}
    if last and row.get("games"):
        out["vals"] = [v for _, v in row["games"][-last:]]
    if row.get("duel"):
        out["duel"] = row["duel"]
    return out if any(r.get("g") for r in out["lines"]) else None


def _board(source, day, sports, approved):
    """The saved board rows, best chance first. The replacement pick is on it too, as it was that morning."""
    rows = [r for sp in ("nfl", "nba", "cs2") if sp in sports for r in source["sets"][sp]["rows"]]
    rows += [day["swap"]] if day["swap"]["sport"] in sports else []
    mine = {id(r): next((x for x in r["lines"] if x["app"] == r["app"] and x.get("g") and x["app"] in approved), None) for r in rows}
    return [_prop(r, approved) for r in sorted((r for r in rows if mine[id(r)]), key=lambda r: -mine[id(r)]["p"])]


def _modes(source, sports, approved):
    out = []
    for b in source.get("builds", []):
        if b["id"] not in landing_multi3.BUILDS or (b.get("app") and b["app"] not in approved):
            continue
        if any(r["sport"] not in sports or r["g"] not in LETTERS for r in b.get("legs", [])):
            continue
        name, description, _, icon = landing_multi3.BUILDS[b["id"]]
        out.append(dict(id=b["id"], name=name, description=description, icon=icon,
                        app=b.get("app"), seen=b.get("seen"), fit=b.get("fit"),
                        legs=[{k: r[k] for k in ("name", "sport", "stat", "line", "side", "g", "p", "per")} for r in b.get("legs", [])],
                        why=[pair["text"] for pair in b.get("pairs", [])]))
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
    """[[question, answer]]: the member app's own answers about the archived example, every sentence number-checked by its engine."""
    import workspace_genie as genie
    if not card or not any(r["app"] == card["app"] for r in card["lines"]):
        return []
    doc, out = genie_doc(card), []
    for q in QUESTIONS:
        said = genie.answer(doc, q, card["side"])
        if said.get("matched"):
            out.append([q, " ".join(said["sentences"])])
    return out


def _uri(data: bytes, kind: str) -> str:
    return "data:" + kind + ";base64," + base64.b64encode(data).decode("ascii")


@lru_cache(maxsize=4)
def _render(sports, apps, files, public: bytes, face: bytes, plans_json: str, app: bool) -> bytes:
    source, files = json.loads(public), dict(files)
    day, approved = json.loads(files["tour/day.json"]), {a[0] for a in apps}
    if iphone_welcome.VERSION not in source["about"] or iphone_welcome.VERSION not in day["about"]:
        raise ValueError("the tour's examples must be checked against their own date")
    first = iphone_welcome.example(source, "nfl", approved)
    props = {"nfl": _prop(first, approved, 10), "nba": _prop(day["nba"], approved, 10), "cs2": _prop(day["cs2"], approved)}
    data = {
        "date": iphone_welcome.VERSION,
        "sports": list(sports),
        "apps": [[a[0], a[1]] for a in apps],
        "logos": list(LOGOS),
        "props": {sp: p for sp, p in props.items() if p and sp in sports},
        "swap": _prop(day["swap"], approved) if day["swap"]["sport"] in sports else None,
        "board": _board(source, day, sports, approved),
        "counts": {sp: c for sp, c in day["counts"].items() if sp in sports},
        "modes": _modes(source, sports, approved),
        "genie": _genie(first) if "nfl" in sports else [],
        "store": list(seo.WHOP_RATING[:2]) if seo.WHOP_RATING else [],
        "quotes": [{"text": q[0], "by": q[1]} for q in start_v2.QUOTES[:3]],
        "plans": json.loads(plans_json),
        "faces": day["faces"], "strip": iphone_welcome.PREFIX + day["strip"], "face": [first["name"], _uri(face, "image/webp")],
    }
    # Page code first, then the pictures, the data last: nothing inside the data is ever read as a placeholder.
    fill = {"/*TOUR_CSS*/": files["tour/tour.css"].decode("utf-8"),
            "/*TOUR_JS*/": "\n".join(files[n].decode("utf-8") for n in ("tour/app.js" if app else "tour/plans.js", "tour/tour.js")),
            "__HEAD__": APP_HEAD if app else SITE_HEAD, "__BAR__": ""}
    html = files["tour/tour.html"].decode("utf-8")
    for mark, text in fill.items():
        html = html.replace(mark, text)
    for mark, (name, kind) in INLINE.items():
        html = html.replace(mark, _uri(files[name], kind))
    left = re.search(r"__[A-Z][A-Z_]+__|/\*TOUR_[A-Z]+\*/", html.replace("__TOUR_DATA__", "", 1))
    if left:
        raise ValueError("unfilled tour template: " + left.group(0))
    text = json.dumps(data, ensure_ascii=True, allow_nan=False, separators=(",", ":"))
    text = text.replace("&", "\\u0026").replace("<", "\\u003c").replace(">", "\\u003e")
    return html.replace("__TOUR_DATA__", text).encode("utf-8")


def _build(web_file, app: bool) -> bytes:
    sports, apps = iphone_welcome.catalog()
    apps = tuple(a for a in apps if a[0] not in landing_multi3.lm.DEAD_FEEDS)       # the landing pages' own list
    names = ["tour/tour.html", "tour/tour.css", "tour/tour.js", "tour/day.json", "tour/app.js" if app else "tour/plans.js"]
    files = tuple((n, web_file(n)) for n in (*names, *(v[0] for v in INLINE.values())))
    face = web_file("iphone/" + iphone_welcome._PORTRAITS[("nfl", "LAC", "Ladd McConkey")])
    plans_json = "[]" if app else json.dumps(_plans_payload(), separators=(",", ":"))
    return _render(sports, apps, files, web_file("v3/landing-multi3.json"), face, plans_json, app)


def page(srv) -> bytes:
    return _build(srv.web_file, False)


def app_page(web_file) -> bytes:
    """The iPhone app's first screen: the same tour with no plan, price or checkout link in it. It ends at the sign-in."""
    return _build(web_file, True)


def handle_get(handler, srv):
    return handler.send_shared(("page", "tour"), 200, page(srv), "text/html; charset=utf-8", keep=600,
                               headers={"Referrer-Policy": "strict-origin-when-cross-origin"})
