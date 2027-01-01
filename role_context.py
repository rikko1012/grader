"""Player card research only. A member read uses one complete, in-memory snapshot."""
from datetime import datetime, timezone
import math
import os
import time

ESPORTS = ("cs2", "lol", "dota")
SPORTS = ESPORTS + ("nba", "nfl", "soccer", "tennis", "nhl", "cbb", "cfb", "valorant", "cod", "wnba", "mlb")
_CACHE = {}
DAY = 86400


def _fresh(table, now):
    at = datetime.fromisoformat(table["as_of"].replace("Z", "+00:00"))
    return at.tzinfo is not None and 0 <= now - at.timestamp() < DAY


def refresh(srv, sport):
    if sport in ESPORTS:
        import role_esports
        item = role_esports.build(srv, sport, time.time())
    else:
        import workspace_sports
        item, _ = workspace_sports.call(srv, "/api/sports/role-averages", {"sport": sport}, timeout=8)
    if (item.get("sport") == sport and (item.get("cohorts") or item.get("competitions"))
            and (any(_fresh(t, time.time()) for t in item["competitions"].values())
                 if item.get("competitions") else _fresh(item, time.time()))):
        _CACHE[sport] = item
        return True
    return False


def refresh_forever(srv):
    # Single writer, serial database reads, never triggered by opening a card.
    due = {}
    time.sleep(10)
    while os.getenv("SCOUT_ROLE_AVERAGES", "1") == "1":
        for sport in SPORTS:
            if due.get(sport, 0) > time.monotonic():
                continue
            try:
                ok = refresh(srv, sport)
            except Exception as exc:
                print("[role-averages]", sport, type(exc).__name__, flush=True)
                ok = False
            delay = (3600 if sport in ESPORTS else 1200) if ok else (600 if sport in ESPORTS else 180)
            due[sport] = time.monotonic() + delay
            time.sleep(1)
        time.sleep(30)


def _tour(doc, table, event):
    best = str(event.get("best_of") or "")
    surface = ""
    for row in (doc.get("context") or {}).get("rows") or []:
        if row.get("group") == "Match":
            value = str(row.get("value") or "").lower().strip()
            if row.get("label") == "Surface":
                surface = value
            if not best and row.get("label") == "Match format":
                best = {"best of 3 sets": "3", "best of 5 sets": "5"}.get(value)
    if best not in ("3", "5"):
        return table
    contexts = table.get("contexts") or {}
    key = "bo" + best
    return contexts.get(key + "|" + surface) or contexts.get(key) or {}


def _number(v):
    return type(v) in (float, int) and math.isfinite(v)


def _personal(data, hist, now):
    # Card rows are newest first. Their filters can differ from the league's.
    cutoff = datetime.fromtimestamp(now - 365 * DAY, timezone.utc).date().isoformat()
    today = datetime.fromtimestamp(now, timezone.utc).date().isoformat()
    vals = []
    for row in hist.get("series") or ():
        if (not isinstance(row, dict) or row.get("competition") or not _number(row.get("value"))
                or row.get("void") or row.get("dnp")):
            continue
        date = str(row.get("date") or "")[:10]
        if not cutoff <= date <= today:
            continue
        vals.append(row["value"])
        if len(vals) == 10:
            break
    if vals:
        data.update(player_avg=sum(vals) / len(vals), games=len(vals))
        n = len(vals) // 2
        if n >= 3:
            data.update(recent_avg=sum(vals[:n]) / n, recent_games=n,
                        previous_avg=sum(vals[n:2*n]) / n, previous_games=n)



def _spots(text, sport):
    """The basic positions behind a listed one: "G" and "Shooting guards" share the shooting guard. None: not a known word."""
    known = {"nba": _HOOPS, "wnba": _HOOPS, "cbb": _HOOPS, "nfl": _FOOTBALL, "cfb": _FOOTBALL, "nhl": _HOCKEY}.get(sport, {})
    words = str(text or "").strip().upper()
    words = _PLURAL.get(words, words)
    found = [known.get(w) for w in words.split("-")]
    return set("".join(f + " " for f in found).split()) if all(found) else None


_PLURAL = {"POINT GUARDS": "PG", "SHOOTING GUARDS": "SG", "GUARDS": "G", "SMALL FORWARDS": "SF", "POWER FORWARDS": "PF", "FORWARDS": "F",
           "CENTERS": "C", "GUARD-FORWARDS": "G-F", "FORWARD-CENTERS": "F-C", "QUARTERBACKS": "QB", "RUNNING BACKS": "RB",
           "FULLBACKS": "FB", "WIDE RECEIVERS": "WR", "TIGHT ENDS": "TE", "KICKERS": "K", "PUNTERS": "P", "DEFENSIVE BACKS": "DB",
           "DEFENSIVE ENDS": "DE", "DEFENSIVE LINEMEN": "DL", "DEFENSIVE TACKLES": "DT", "LINEBACKERS": "LB", "CORNERBACKS": "CB",
           "SAFETIES": "S", "OUTSIDE LINEBACKERS": "OLB", "INSIDE LINEBACKERS": "ILB", "LEFT WINGS": "LW", "RIGHT WINGS": "RW",
           "DEFENSEMEN": "D", "STARTING GOALIES": "G"}
_HOOPS = {"PG": "PG", "SG": "SG", "G": "PG SG", "SF": "SF", "PF": "PF", "F": "SF PF", "C": "C"}
_FOOTBALL = {"QB": "QB", "RB": "RB", "HB": "RB", "FB": "FB", "WR": "WR", "TE": "TE", "K": "K", "PK": "K", "P": "P",
             "CB": "CB", "S": "S", "SAF": "S", "FS": "S", "SS": "S", "DB": "CB S", "DE": "DE", "DT": "DT", "NT": "DT", "DL": "DE DT",
             "LB": "ILB OLB", "ILB": "ILB", "MLB": "ILB", "OLB": "OLB"}
_HOCKEY = {"C": "C", "L": "LW", "LW": "LW", "R": "RW", "RW": "RW", "F": "C LW RW", "D": "D", "G": "G"}


def _same_position(listed, group, sport):
    """The card names one position. A comparison with another one is left out; an unknown word decides nothing."""
    a, b = _spots(listed, sport), _spots(group, sport)
    return not a or not b or bool(a & b)


def _context(doc, now):
    rec = doc["record"]
    sport = rec["sport"]
    table = _CACHE.get(sport)
    if not table or table["sport"] != sport:
        return
    p, market, event = rec["player"], rec["market"], rec.get("event") or {}
    stat, period = market["stat"], market["period"]
    pid = str(p.get("id") or "")
    hist = doc.get("history") or {}
    scope = market.get("period_label") or period.replace("_", " ")
    basis = []
    if sport in ("soccer", "tennis"):
        comp = event["competition"]
        table = table["competitions"][comp]
        if not _fresh(table, now):
            return
        if sport == "tennis":
            table = _tour(doc, table, event)
        else:
            basis.append(comp)
            if period == "full_game":
                period, scope = "regulation", "Regulation"
        if hist.get("scope") and hist["scope"] != period:
            return
    elif not _fresh(table, now):
        return
    key = stat + "|" + period
    if sport in ESPORTS:
        import role_esports
        key = role_esports.market_key(rec)
        if sport == "cs2":
            pid = p["name"].strip().casefold()
        if sport == "dota":
            pid = str(p.get("source_id") or "")
    if not pid or not key:
        return
    if sport == "mlb":
        role = table["players_by_market"][pid][stat]
    else:
        role = table["players"][pid]
    group = table["cohorts"][role]
    if sport == "cs2" and p.get("role") and p["role"].split(" · ")[0] != role:
        return
    if not _same_position(p.get("role"), group["label"], sport):
        return
    cell = group["markets"][key]
    n, games, mean = cell["players"], cell["games"], cell["avg"]
    if type(n) is not int or n < 2 or type(games) is not int or not n <= games <= n * 10 or not _number(mean):
        return
    label = group["label"]
    if sport in ("nba", "nfl"):
        label = "Roster position · " + label
    unit = market.get("stat_label") or stat.replace("_", " ")
    if scope.casefold() not in unit.casefold():
        unit += " · " + scope
    data = dict(label=label, kind="format" if sport == "tennis" else group["kind"],
                peer_avg=mean, peers=n, peer_games=games, unit=unit)
    _personal(data, hist, now)
    if sport == "tennis" and data.get("games"):
        basis.append("Player shows recent matches across conditions")
    basis.extend(("Past year", "Up to 10 results per player", "Players weighted equally"))
    data["basis"] = " · ".join(basis)
    return data


def enrich(doc):
    """Fail closed on unknown identities or scopes. Never mutate cached forecasts."""
    if not _CACHE or os.getenv("SCOUT_ROLE_AVERAGES", "1") != "1":
        return doc
    try:
        item = _context(doc, time.time())
        if item:
            return dict(doc, role_context=item)
    except (KeyError, TypeError, ValueError, IndexError, OverflowError, AttributeError):
        pass
    return doc
