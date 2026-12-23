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


@lru_cache(maxsize=4)
def _render(sports, apps, tpl: bytes, css: bytes, js: bytes, public: bytes, plans_json: str) -> bytes:
    source = json.loads(public)
    approved = {a[0] for a in apps}
    examples = {}
    for sp in ("nfl", "nba", "cs2"):
        if sp in source.get("cards", {}):
            examples[sp] = iphone_welcome.example(source, sp, approved)
    quotes = [{"text": q[0], "by": q[1]} for q in start_v2.QUOTES[:3]]
    live_sports = [s for s in start_v2.SPORTS if s in set(sports)] or list(sports)
    payload = {
        "sports": live_sports,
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
