"""Public player quotes for exact board matches. No network, user state, odds generation or grading.

The existing sports responses carry books separately from gradeable offers.
Only the latest complete response of each sport is retained. In particular,
an empty refresh replaces its old quotes and never changes their observed time.
"""
import hashlib
import json
import math
import os
import re
import threading
from datetime import datetime


PRO = ("nhl", "mlb", "wnba")
EXPANSION = ("soccer", "tennis")
SPORTSBOOKS = ("fanduel", "betrivers", "bovada")
EXCHANGES = ("kalshi", "polymarket")
_WIRE_KEYS = {"sport", "book", "source_id", "player", "team", "teams", "start", "stat", "period",
              "line", "kind", "seen", "expires", "over", "under"}
_EXCHANGE_STATS = {"nhl": ("minutes", "plus_minus"), "mlb": ("hits_runs_rbi",), "wnba": ("stocks",)}
_QUOTES = {}
_LOCK = threading.Lock()
_MAX_ROWS = 8000  # bounded member transport: three sports books plus one shared exchange batch
_AGE = 300
_ATHLETE = re.compile(r"^[^\W\d_][\w.'’\- ]+$", re.UNICODE)

# No generic totals: a participant, explicit player market and matching
# selection labels are all mandatory. Soccer FULL_TIME means regulation.
_STAT = {
    "soccer": {"shots": "shots", "shots on target": "shots_on_target", "goals": "goals",
               "assists": "assists", "goalkeeper saves": "saves", "tackles": "tackles",
               "passes attempted": "passes_attempted", "shots assisted": "shots_assisted"},
    "tennis": {"aces": "aces", "double faults": "double_faults", "games won": "games_won",
               "sets won": "sets_won", "break points won": "breakpoints_won"},
    "nhl": {"shots on goal": "shots_on_goal", "goals": "goals", "assists": "assists",
            "points": "points", "saves": "saves", "goalie saves": "saves",
            "blocked shots": "blocked_shots", "hits": "hits", "faceoffs won": "faceoffs_won"},
    "mlb": {"hits": "hits", "total bases": "total_bases", "home runs": "home_runs",
            "runs scored": "runs", "rbis": "rbi", "runs batted in": "rbi", "stolen bases": "stolen_bases",
            "pitcher strikeouts": "pitcher_strikeouts", "pitching outs": "pitcher_outs",
            "earned runs allowed": "earned_runs", "hits allowed": "hits_allowed", "walks allowed": "walks_allowed"},
    "wnba": {"points scored": "points", "points": "points", "rebounds": "rebounds", "assists": "assists",
             "3-point field goals made": "threes", "three-point field goals made": "threes",
             "points, rebounds & assists": "pra", "points & rebounds": "pr", "points & assists": "pa",
             "rebounds & assists": "ra", "steals": "steals", "blocks": "blocks", "turnovers": "turnovers"},
}


def epoch(value):
    if isinstance(value, str):
        try:
            t = datetime.fromisoformat(value.replace("Z", "+00:00"))
            return t.timestamp() if t.tzinfo else None
        except (ValueError, OSError, OverflowError):
            return None
    return value if type(value) in (int, float) and 0 < value < 253402300800 else None


def numeric(n):
    return type(n) in (float, int) and -1e9 < n < 1e9


def pair(names):
    return (isinstance(names, (list, tuple)) and len(names) == 2
            and all(isinstance(t, str) and t.strip() and len(t) <= 160 for t in names)
            and names[0].strip().casefold() != names[1].strip().casefold())


def athlete(player):
    return (isinstance(player, str) and 2 <= len(player.split()) <= 12 and len(player) <= 128
            and bool(_ATHLETE.fullmatch(player)) and not any(c.isdigit() for c in player)
            and not any(len(part.strip(".")) < 2 for part in player.split()[:1]))


def decimal_price(decimal, american=None):
    if not numeric(decimal) or not 1 < decimal <= 1001:
        return None
    if american is not None:
        if not numeric(american) or not 100 <= abs(american) <= 100000 or int(american) != american:
            return None
        expected = 1 + (american / 100 if american > 0 else -100 / american)
        if abs(expected - decimal) > max(.02, decimal * .005):
            return None
    return decimal


def make_row(sport, book, event, market, player, teams, start, stat, period, line, sides, seen, team=None):
    """A single market and threshold from a single response, with no inferred opposite side."""
    if (not event or not market or not athlete(player) or not pair(teams) or not numeric(line) or line < 0
            or not epoch(seen) or not epoch(start) or start <= seen or not sides
            or not set(sides) <= {"over", "under"} or any(decimal_price(p) is None for p in sides.values())):
        return None
    if sport == "tennis":
        if player not in teams or any("/" in t or "&" in t for t in teams):
            return None
    elif player.casefold() in {team.strip().casefold() for team in teams}:
        return None
    identity = [sport, book, str(event), str(market), player, list(teams), start, stat, period, float(line)]
    token = hashlib.blake2s(json.dumps(identity, separators=(",", ":")).encode(), digest_size=16).hexdigest()
    return {"sport": sport, "book": book, "source_id": f"{book}:{sport}:{token}", "player": player,
            "teams": list(teams), "start": start, "stat": stat, "period": period, "line": line,
            "kind": "decimal", "over": sides.get("over"), "under": sides.get("under"),
            "seen": seen, "expires": min(start, seen + _AGE), **({"team": team} if team else {})}


def kambi_lines(m, sport):
    """The existing sports.expansion_odds shape. Full-game player markets only."""
    if (m.get("sport") != sport or m.get("source") != "kambi" or m.get("platform") != "betrivers"
            or m.get("market_type") not in ("Player Occurrence Line", "Over/Under")
            or not isinstance(m.get("event_id"), str) or not m["event_id"].startswith(sport + ":betrivers:")
            or not m.get("offer_id") or not pair(m.get("teams"))):
        return
    seen, start = epoch(m.get("observed_at")), epoch(m.get("start"))
    if not seen or not start or start <= seen:
        return
    text = str(m.get("label") or "").strip().casefold()
    if sport in EXPANSION and m.get("scope") == "FULL_TIME":
        suffix = " by the player"
    elif sport == "mlb" and m.get("scope") == "FULL_TIME_EXTRA_INNINGS":
        suffix = " by the player - including extra innings"
    elif sport in ("wnba", "nhl") and m.get("scope") == "FULL_TIME_OVERTIME":
        suffix = " by the player - including overtime"
    else:
        return
    if not text.endswith(suffix):
        return
    stat = _STAT[sport].get(text[:-len(suffix)].removeprefix("total "))
    if not stat:
        return
    period = "regulation" if sport == "soccer" else "full_game"
    groups, invalid, selections = {}, set(), set()
    for side in m.get("outcomes") or ():
        if not isinstance(side, dict) or not side.get("selection_id"):
            return
        player, line = side.get("participant"), side.get("line")
        which = {"OT_OVER": "over", "OT_UNDER": "under"}.get(side.get("type"))
        if (not athlete(player) or not numeric(line) or line < 0 or not which
                or str(side.get("label")).casefold() != which or side["selection_id"] in selections):
            return
        selections.add(side["selection_id"])
        changed = epoch(side.get("source_updated_at"))
        price = decimal_price(side.get("decimal"), side.get("american"))
        key = player, line
        group = groups.setdefault(key, {})
        if not changed or changed > seen or not price or which in group:
            invalid.add(key)
        else:
            group[which] = price
    for key, sides in groups.items():
        if key not in invalid:
            result = make_row(sport, "betrivers", m["event_id"], m["offer_id"], key[0], m["teams"],
                              start, stat, period, key[1], sides, seen)
            if result:
                yield result


def _public(r, sport, now):
    """Project only the matcher fields. This cache never contains account or research records."""
    # Never strip an unknown suspension, live status or explicit league conflict
    # and then pass the remaining fields to the member price matcher.
    if (sport not in PRO + EXPANSION or not isinstance(r, dict) or r.get("sport") != sport
            or not r.keys() <= _WIRE_KEYS):
        return None
    book, kind = r.get("book"), r.get("kind")
    exchange = book in EXCHANGES and kind == "ask" and sport in PRO
    if not exchange and (book not in SPORTSBOOKS or kind != "decimal"):
        return None
    if (not athlete(r.get("player")) or not pair(r.get("teams")) or not numeric(r.get("line"))
            or r["line"] < 0 or not isinstance(r.get("source_id"), str)
            or not re.fullmatch(r"[a-zA-Z0-9_.:/-]{1,240}", r["source_id"])
            or not isinstance(r.get("stat"), str) or (r["stat"] not in _STAT[sport].values()
                and not (exchange and r["stat"] in _EXCHANGE_STATS[sport]))
            or r.get("period") != ("regulation" if sport == "soccer" else "full_game")):
        return None
    seen, start, expires = [epoch(r.get(k)) for k in ("seen", "start", "expires")]
    limit = 900 if exchange else _AGE
    if not seen or not start or not expires or not seen <= now < min(start, expires, seen + limit):
        return None
    sides = [r.get(k) for k in ("over", "under") if r.get(k) is not None]
    if not sides or not all((numeric(p) and 0 < p < 1) if exchange else decimal_price(p) for p in sides):
        return None
    row = {k: r.get(k) for k in ("sport", "book", "source_id", "player", "stat", "period", "line",
                                  "kind", "over", "under")}
    row.update(teams=tuple(r["teams"]), start=start, seen=seen, expires=min(expires, start, seen + limit))
    if r.get("team") is not None:
        if not isinstance(r["team"], str) or not r["team"].strip():
            return None
        row["team"] = r["team"]
    return row


def _replace(sport, stamp, rows):
    keyed = {}
    for r in rows:
        q = _public(r, sport, stamp)
        if q is None:
            continue
        k = q["book"], q["source_id"]
        if k in keyed and keyed[k] != q:
            keyed[k] = None
        else:
            keyed[k] = q
        if len(keyed) >= _MAX_ROWS:
            break
    with _LOCK:
        if stamp >= _QUOTES.get(sport, (0,))[0]:
            _QUOTES[sport] = stamp, tuple(r for r in keyed.values() if r)


def observe_expansion(sport, doc):
    """Called only from a successful, already-authorized soccer / tennis board read."""
    if sport not in EXPANSION or doc.get("sport") != sport:
        return
    stamp = epoch(doc.get("built_at"))
    if not stamp:
        with _LOCK:
            _QUOTES.pop(sport, None)
        return
    source = (doc.get("sources") or {}).get("betrivers") or {}
    markets = doc.get("game_odds")
    rows = []
    if source.get("ok") is True and not source.get("carried") and isinstance(markets, list):
        for m in markets:
            if (not isinstance(m, dict) or m.get("jurisdiction") != "US-OH" or not m.get("revision")
                    or not (m.get("outcomes") or [{}])[0].get("participant")):
                continue
            rows.extend(kambi_lines(m, sport))
            if len(rows) >= _MAX_ROWS:
                break
    _replace(sport, stamp, rows)


def observe_newsport(sport, doc):
    if sport not in PRO or doc.get("sport") != sport:
        return
    section = doc.get("supplemental_books")
    if not isinstance(section, dict) or not epoch(section.get("at")):
        with _LOCK:
            _QUOTES.pop(sport, None)
        return
    rows = section.get("offers")
    _replace(sport, epoch(section["at"]), rows if isinstance(rows, list) else ())


def observe(sport, doc):
    """A damaged optional section cannot make the ordinary board unavailable."""
    try:
        if sport in PRO:
            observe_newsport(sport, doc)
        elif sport in EXPANSION:
            observe_expansion(sport, doc)
    except (ValueError, TypeError, KeyError, OverflowError, IndexError, AttributeError):
        with _LOCK:
            _QUOTES.pop(sport, None)


def publication(sport, now):
    """Immutable generation for the member-body cache. No copy or I/O."""
    with _LOCK:
        current = _QUOTES.get(sport)
    return current if current and 0 <= now-current[0] < _AGE else None


def offers(sport, now):
    """Local, bounded, copy-on-read. Disabled books are never a fallback for another provider."""
    if (sport not in PRO + EXPANSION or not epoch(now) or os.getenv("SCOUT_RESEARCH_1220") == "0" or
            (sport in PRO and os.getenv("SCOUT_NEWSPORT_MEMBER_" + sport.upper()) != "1")):
        return []
    with _LOCK:
        stamp, rows = _QUOTES.get(sport, (0, ()))
    if not rows or not 0 <= now - stamp < _AGE:
        return []
    import book_providers
    allowed = {book for book in SPORTSBOOKS if book_providers.enabled(book)}
    if os.getenv("SCOUT_SUPPLEMENTAL_BOOKS") == "0":
        allowed.clear()
    if os.getenv("SCOUT_SUPPLEMENTAL_EXCHANGES") != "0":
        allowed.update(k for k in EXCHANGES if os.getenv("SCOUT_BOOK_" + k.upper()) != "0")
    return [dict(q, teams=list(q["teams"])) for q in rows
            if q["book"] in allowed and q["seen"] <= now < q["expires"]]
