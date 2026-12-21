"""ESPN-supplied DraftKings player-prop LINES (provenance "ESPN-supplied DraftKings").

ESPN's public core API republishes, per game, the prop board of the odds provider it shows (DraftKings, provider 100,
on NBA and NFL games read 2026-10-23):

  sports.core.api.espn.com/v2/sports/<sport>/leagues/<league>/events/<id>/competitions/<id>/odds
  .../odds/<provider id>/propBets?limit=1000[&page=2]

What it carries, verified on real NBA and NFL games: the game (competition $ref, checked against the requested event
id), the athlete or team ($ref -> id), the prop type ("Total Receiving Yards (incl. overtime)", "Points Milestones",
"1st Half Total Rushing Yards" ...), the CURRENT line and the OPENING line ("target"), and lastUpdated (minute
precision, ESPN's time). Some responses carry odds.american.value (verified 2026-11-12), but still no side
label. Reported prices are saved unordered, never assigned by list position. These rows are reference data: they are never de-vigged, never given a probability and never counted in a price
consensus - a line is not a 50% price. This is not a DraftKings connection: DraftKings' own site refuses this server and
is not contacted; ESPN is the publisher of these rows.

Kinds: "line" (a "Total ..." market), "milestone" (an "N+" ladder rung -> over N - 0.5). A half or quarter market keeps
its period ("1h", "1q") and is never matched to a full-game line. Types with no target (touchdown scorers, double
doubles) carry no line and are skipped.
"""
import os
import re
import json
import math
from collections import Counter

from price_contracts.draftkings_prices import american

from .. import markets, net
from .espn_game import CORE, ref_id

PROVENANCE = "ESPN-supplied {provider}"
_PERIOD = (("1st Half", "1h"), ("1st Quarter", "1q"), ("2nd Half", "2h"))


def period_of(type_name):
    for label, per in _PERIOD:
        if label in type_name:
            return per
    return "game"


def _base_type(type_name):
    """'1st Half Total Rushing Yards' -> 'Total Rushing Yards (incl. overtime)'-style lookup names, and
    'Assists Milestones - 1st Quarter' -> 'Assists Milestones'."""
    t = re.sub(r"\s*-\s*1st (Half|Quarter)$", "", type_name)
    t = re.sub(r"^1st (Half|Quarter) ", "", t)
    return t


def market_of(family, type_name):
    table = markets.ESPN_DK.get(family, {})
    if type_name in table:
        return table[type_name]
    base = _base_type(type_name)
    return table.get(base) or table.get(f"{base} (incl. overtime)")


def _dk_identity(item, family, league, event):
    """An event id alone does not verify the competition, provider or league."""
    def matched(node, path):
        if not isinstance(node, dict) or not isinstance(node.get("$ref"), str):
            return False
        url = node["$ref"].split("?", 1)[0].rstrip("/")
        prefix = rf"https?://sports\.core\.api\.espn\.com(?:/v2/sports/{family}/leagues/{league})?"
        return re.fullmatch(prefix + path, url) is not None

    if not matched(item.get("competition"), f"/events/{event}/competitions/{event}"):
        return False
    provider = item.get("provider")
    if provider is not None:
        if not isinstance(provider, dict) or str(provider.get("id", "100")) != "100":
            return False
        if provider.get("name", "DraftKings") != "DraftKings":
            return False
        if "$ref" in provider and not matched(provider, "/casinos/100"):
            return False
    for key in ("athlete", "team"):
        if item.get(key) is not None and not matched(item[key], rf"(?:/seasons/\d+)?/{key}s/\d+"):
            return False
    return True


def _value(node, key):
    field = node.get(key) if isinstance(node, dict) else None
    return field.get("value") if isinstance(field, dict) else None


def _target(node):
    value = _value(node, "target")
    if isinstance(value, bool):
        return None
    try:
        n = float(value)
    except (TypeError, ValueError, OverflowError):
        return None
    return n if math.isfinite(n) else None


def parse(body, league, family, event_id, provider_id, provider_name, athletes=None):
    """propBets items -> prop-line rows. Items for another game are dropped (exact event check); the two side-unidentified prices
    of a prop (same athlete / team, type, current and opening line) collapse to one row with the later update time."""
    prov = PROVENANCE.format(provider=provider_name)
    dk = provider_name.lower() == "draftkings"
    if dk and (str(provider_id) != "100" or {"nba": "basketball", "nfl": "football"}.get(league) != family
               or not str(event_id).isdigit()):
        return []
    athletes = athletes or {}
    seen, rows = {}, []
    for it in body.get("items") or []:
        if not isinstance(it, dict) or ref_id(it.get("competition")) != str(event_id):
            continue
        if dk and not _dk_identity(it, family, league, event_id):
            continue
        target = _target(it.get("current"))
        if target is None:
            continue
        typ = it.get("type") or {}
        if not isinstance(typ, dict) or not isinstance(typ.get("name"), str) or not str(typ.get("id")).isdigit():
            continue
        name = typ.get("name") or ""
        aid, tid = ref_id(it.get("athlete")), ref_id(it.get("team"))
        milestone = "Milestone" in name
        if dk and milestone and (not target.is_integer() or target < 1):
            continue
        opened = _target(it.get("open"))
        sig = (aid, tid, typ.get("id"), name, target, opened)
        upd = _iso_minute(it.get("lastUpdated"))
        # ESPN supplies prices but no selection-side identity. Keep them as an
        # unordered reported set; neither item order nor price implies O/U.
        price = american(_value(it.get("odds"), "american"))
        if sig in seen:                                  # the other side-unidentified price: keep the later update time
            r0 = seen[sig]
            r0["_items"] += 1
            if price is not None: r0["_prices"].add(price)
            r0["provider_updated_at"] = max(x for x in (r0["provider_updated_at"], upd) if x) if (upd or
                                                                                                r0["provider_updated_at"]) else None
            continue
        line = float(target) - 0.5 if milestone else float(target)
        a = athletes.get(aid) or {}
        rows.append({"source": "espn", "book": provider_name.lower(), "provenance": prov, "league": league,
                     "event_id": str(event_id), "athlete_id": aid, "player": a.get("player"),
                     "player_key": a.get("player_key"), "team_id": tid or a.get("team_id"),
                     "market": market_of(family, name), "period": period_of(name),
                     "kind": "milestone" if milestone else "line", "raw_type_id": typ.get("id"), "raw_type": name,
                     "line": line, "line_open": (float(opened) - 0.5 if milestone else float(opened))
                     if opened is not None else None, "price_over": None, "price_under": None,
                     "provider_updated_at": upd, "status": "open", "_prices": {price} if price is not None else set(), "_who": aid or f"team{tid}",
                     "_items": 1})
        seen[sig] = rows[-1]
    # prop identity: a standard line moves (same key, new history row); a milestone rung is its own prop. Two distinct
    # standard lines for one player and type at once (rare) are told apart by line.
    count = {}
    for r in rows:
        if r["kind"] == "line":
            k = (r["_who"], r["raw_type_id"])
            count[k] = count.get(k, 0) + 1
    rung_over = dk and os.environ.get("SPORTS_DK_MILESTONE_OVER", "1") != "0"
    for r in rows:
        prices = sorted(r.pop("_prices"))
        items = r.pop("_items")
        r["reported_prices"] = json.dumps(prices, separators=(",", ":")) if 0 < len(prices) <= 2 else None
        # feeds-noblock-1221: an "N+" milestone rung is ONE item whose only price is the Over at N - 0.5 by definition (there is
        # no Under rung). Only a signature seen exactly once with exactly one price gets a side; a pair, or a rung listed twice,
        # stays unordered. Reference only, as before (never a consensus, EV or grade input). SPORTS_DK_MILESTONE_OVER=0 = off.
        if rung_over and r["kind"] == "milestone" and items == 1 and len(prices) == 1:
            r["price_over"] = prices[0]
        k = (r["_who"], r["raw_type_id"])
        tail = f":{r['line']}" if r["kind"] == "milestone" or count.get(k, 0) > 1 else ""
        r["prop_key"] = f"{league}:{event_id}:{provider_id}:{r.pop('_who')}:{r['raw_type_id']}{tail}"
    # Two items with differing labels / open targets that would write the
    # same revision key are not evidence for either price. Never pick by order.
    if dk:
        counts = Counter(r["prop_key"] for r in rows)
        rows = [r for r in rows if counts[r["prop_key"]] == 1]
    return rows


def _iso_minute(s):
    """'2026-10-23T22:55Z' -> '2026-10-23T22:55:00Z'."""
    if not s or not isinstance(s, str):
        return None
    return s[:-1] + ":00Z" if re.match(r"^\d{4}-\d\d-\d\dT\d\d:\d\dZ$", s) else s


def fetch(lg, event_id, athletes=None):
    """-> (rows, info). info = {"providers": [...], "requests": n}. Only providers whose odds entry links a propBets
    list are read."""
    base = f"{CORE}/{lg['espn'][0]}/leagues/{lg['espn'][1]}/events/{event_id}/competitions/{event_id}/odds"
    odds = net.get_json(base)
    rows, info = [], {"providers": [], "requests": 1}
    for item in odds.get("items") or []:
        p = item.get("provider") or {}
        if not item.get("propBets") or not p.get("id"):
            continue
        url = f"{base}/{p['id']}/propBets"
        body = net.get_json(url, params={"limit": 1000})
        items = list(body.get("items") or [])
        info["requests"] += 1
        for page in range(2, int(body.get("pageCount") or 1) + 1):
            items += net.get_json(url, params={"limit": 1000, "page": page}).get("items") or []
            info["requests"] += 1
        got = parse({"items": items}, lg["key"], lg["family"], event_id, p["id"], p.get("name") or str(p["id"]),
                    athletes)
        info["providers"].append({"id": p["id"], "name": p.get("name"), "items": len(items), "rows": len(got)})
        rows += got
    return rows, info
