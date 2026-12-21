"""DraftKings reference quote contract shared by the sports snapshot and board.

ESPN's player feed has supplied odds.american.value without a selection. The
game store also has explicit, nullable American price_over / price_under
columns. Neither a target nor a game-market price is a player price.
"""
import math
import re
from datetime import datetime


def american(value):
    """The whole American odds supported by the existing ESPN player feed."""
    if isinstance(value, bool) or (isinstance(value, str) and
                                   not re.fullmatch(r"[+-]?[0-9]{3,6}(?:\.0+)?", value.strip())):
        return None
    try:
        price = float(value)
    except (TypeError, ValueError, OverflowError):
        return None
    if math.isfinite(price) and price.is_integer() and 100 <= abs(price) <= 100000:
        return int(price)
    return None


def fields(reported, over=None, under=None, *, known=None):
    """Normalize a single revision only. Never use list position to infer a side.

    Old snapshots have only reported_prices. Side-specific columns can supply
    the display list on their own. Conflicting copies are not one valid quote.
    """
    values = {american(n) for n in reported} - {None} if isinstance(reported, (tuple, list)) else set()
    over, under = american(over), american(under)
    sides = {over, under} - {None}
    if len(values) > 2 or (values and sides and not sides.issubset(values)):
        values, over, under = set(), None, None
    elif not values:
        values = sides
    if known is not None and known is not True:
        over = under = None
    return {"reported_prices": sorted(values), "price_over": over, "price_under": under,
            "price_side_known": over is not None or under is not None}


def timestamp(value):
    """Require an explicit clock. Unknown, local or non-finite times are not evidence."""
    if isinstance(value, (float, int)) and not isinstance(value, bool):
        return value if 0 <= value < 253402300800 else None
    if isinstance(value, str):
        try:
            t = datetime.fromisoformat(value.replace("Z", "+00:00"))
            return t.timestamp() if t.tzinfo else None
        except (ValueError, OverflowError, OSError):
            pass
    return None


def current(doc, league, now):
    """Check the snapshot again on read, even when its bytes came from a warm cache."""
    if doc.get("league") != league or doc.get("source", "ESPN") != "ESPN" or doc.get("stale"):
        return False
    observed = timestamp(doc.get("observed_at"))
    return "observed_at" not in doc or (observed is not None and -60 <= now - observed <= 1800)


def references(event, league, now):
    """Yield (row, observed, stale) for the latest revision of each exact player prop.

    Keep missing price evidence in this internal result so coverage counts
    remain useful. Both member endpoints exclude it before displaying rows.
    Never combine prices from separate reads, even at the same line.
    """
    event_id = event.get("id")
    start = timestamp(event.get("start_utc"))
    if (not isinstance(event_id, str) or not event_id.startswith("espn:") or not event_id[5:].isdigit()
            or event.get("league", league) != league or start is None or start <= now):
        return
    context = timestamp(event.get("seen_at"))
    latest = {}
    rows = event.get("reference_props")
    if not isinstance(rows, list):
        return
    for p in rows:
        if (not isinstance(p, dict) or p.get("source", "ESPN-supplied DraftKings") != "ESPN-supplied DraftKings"
                or not str(p.get("player_id")).isdigit() or not isinstance(p.get("market"), str) or not p["market"]
                or p.get("period") not in ("game", "1h", "2h", "1q") or p.get("kind") not in ("milestone", "line")
                or isinstance(p.get("line"), bool)):
            continue
        try:
            line = float(p.get("line"))
        except (TypeError, ValueError, OverflowError):
            continue
        if not math.isfinite(line) or line < 0 or (p["kind"] == "milestone" and line % 1 != .5):
            continue
        at = timestamp(p.get("seen_at"))
        stale = (at is None or not 0 <= now - at <= 5400 or
                 ("seen_at" in event and (context is None or at < context)))
        price = fields(p.get("reported_prices"), p.get("price_over"), p.get("price_under"),
                       known=p.get("price_side_known"))
        key = (str(p["player_id"]), p["market"], p["period"], p["kind"], line)
        previous = latest.get(key)
        if previous:
            old, when, _ = previous
            if when is not None and (at is None or at < when):
                continue
            if at == when and any(old[k] != v for k, v in price.items()):
                price = fields([])  # two conflicting prices on the same revision
        latest[key] = dict(p, **price), at, stale
    yield from latest.values()
