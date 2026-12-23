"""Interactive mobile-first Product Tour -> Purchase (/tour).

Built cleanly beside /start and /iphone/ (zero collision with existing routes/tests).
Uses only real public data:
- Real archived examples & portraits from web/v3/landing-multi3.json + /iphone/sample-*.webp
- Real enabled sports & books/apps from iphone_welcome.catalog()
- Real Whop rating from seo.WHOP_RATING and approved quotes from start_v2.QUOTES
- Real checkout URLs & prices from plans.py (Weekly / Monthly / Yearly)
"""
from __future__ import annotations

import json
from functools import lru_cache

import landing_multi3
import iphone_welcome
import plans
import seo
import start_v2

PATH = "/tour"


def handles(path: str) -> bool:
    return path == PATH


def _plans_payload():
    out = []
    for key in plans.DEFAULT_SHOWN:
        p = plans.get(key)
        out.append({
            "key": p.key,
            "label": p.label,
            "price": plans.money(p.price_cents),
            "period": p.period or "one-time",
            "url": plans.checkout(p.key),
        })
    return out


def _tour_slips(source, sports, approved):
    """Replay the member selector on public historical legs only. No session, writes or live pool."""
    import slip_builder as builder
    from itertools import combinations

    result = {}
    for app in ("prizepicks", "underdog"):
        if app not in approved:
            continue
        pool = []
        for b in source.get("builds", []):
            if b.get("app") != app:
                continue
            for r in b.get("legs", []):
                if (r.get("sport") not in sports or r.get("g") not in ("A+", "A", "A-", "B+", "B", "B-")
                        or r.get("side") not in ("under", "over") or not 50 < (r.get("p") or 0) < 100):
                    continue
                pool.append(builder._Leg(dict(
                    id=len(pool), book=app, player=r["name"], team_name=r["team"],
                    prop=r["stat"], scope=r["per"], match_id=r["match"], side=r["side"],
                    line=r["line"], p=r["p"]/100, sport=r["sport"], grade=r["g"])))
        if not pool:
            continue
        legs = [dict(name=l.row["player"], sport=l.row["sport"], stat=l.row["prop"],
                     per=l.row["scope"], line=l.row["line"], side=l.side, match=l.row["match_id"],
                     grade=l.row["grade"], p=round(l.p*100, 1)) for l in pool]
        options = {}
        available = sorted({r["sport"] for r in legs})
        for count in range(1, len(available)+1):
            for subset in combinations(available, count):
                candidates = [l for l in pool if l.row["sport"] in subset]
                for size in (2, 3):
                    usage = builder._Usage()
                    for _ in range(12):
                        chosen, _, capped = builder._fill(size, candidates, usage, {"player": 1, "match": 1})
                        if capped or not chosen:
                            break
                        usage.slip_sets.add(frozenset(l.uid for l in chosen))
                        options.setdefault(",".join(subset)+"/"+str(size), []).append([l.row["id"] for l in chosen])
        if options:
            result[app] = dict(legs=legs, options=options)
    return result


@lru_cache(maxsize=4)
def _render(sports, apps, tpl: bytes, css: bytes, js: bytes, public: bytes, plans_json: str) -> bytes:
    source = json.loads(public)
    approved = {a[0] for a in apps}
    examples = {}
    for sp in ("nfl", "nba", "cs2"):
        if sp in source.get("cards", {}):
            examples[sp] = iphone_welcome.example(source, sp, approved)
    quotes = [{"text": q[0], "by": q[1]} for q in start_v2.QUOTES[:3]]
    live_sports = list(sports)
    modes = []
    for b in source.get("builds", []):
        if b["id"] not in landing_multi3.BUILDS or (b.get("app") and b["app"] not in approved):
            continue
        if any(r["sport"] not in sports or r["g"] not in ("A+", "A", "A-", "B+", "B", "B-") for r in b.get("legs", [])):
            continue
        name, description, _, icon = landing_multi3.BUILDS[b["id"]]
        modes.append(dict(id=b["id"], name=name, description=description, icon=icon,
                          app=b.get("app"), seen=b.get("seen"), fit=b.get("fit"),
                          legs=[{k:r[k] for k in ("name","sport","stat","line","side","g","p","per")} for r in b.get("legs", [])],
                          why=[pair["text"] for pair in b.get("pairs", [])]))
    payload = {
        "modes": modes,
        "shots": {"dota": start_v2.asset("board-dota-rows-780.webp")} if "dota" in sports else {},
        "sports": live_sports,
        "builds": _tour_slips(source, sports, approved),
        "apps": [list(a) for a in apps],
        "examples": examples,
        "store": list(seo.WHOP_RATING) if seo.WHOP_RATING else [],
        "quotes": quotes,
        "plans": json.loads(plans_json),
        "date": iphone_welcome.VERSION,
    }
    safe_json = json.dumps(payload, separators=(",", ":")).replace("<", "\\u003c")
    html_text = tpl.decode("utf-8")
    html_text = html_text.replace("/*TOUR_CSS*/", css.decode("utf-8"))
    html_text = html_text.replace("__TOUR_DATA__", safe_json)
    html_text = html_text.replace("/*TOUR_JS*/", js.decode("utf-8"))
    return html_text.encode("utf-8")


def page(srv) -> bytes:
    sports, apps = iphone_welcome.catalog()
    apps = tuple(a for a in apps if a[0] != "dabble")
    plans_json = json.dumps(_plans_payload(), separators=(",", ":"))
    return _render(
        sports,
        apps,
        srv.web_file("tour/tour.html"),
        srv.web_file("tour/tour.css"),
        srv.web_file("tour/tour.js"),
        srv.web_file("v3/landing-multi3.json"),
        plans_json,
    )


def handle_get(handler, srv):
    body = page(srv)
    return handler.send(
        200,
        body,
        "text/html; charset=utf-8",
        {
            "Cache-Control": "no-store",
            "Referrer-Policy": "strict-origin-when-cross-origin",
        },
    )
