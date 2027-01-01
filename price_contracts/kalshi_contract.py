"""One acceptance check for a Kalshi "Player: N+" contract, for every reader of the exchange (web tab, sports service, live stream).

The contract states its line four times: strike type and floor, the title(s), the end of the ticker. They must agree, the contract must be open
for trading and its two asks must not cross. Anything else has no price here; nothing is repaired or guessed. The check only refuses: the
player is the title's, as before it, and a contract without a readable title has no price. A field this check uses may be missing (or null) where the
readers before it did without; a field that is there and cannot be read refuses the contract, empty text included.
A reader needs one verdict: sound, or not. The reason is for the counts alone and never says that a contract is open."""
import math
import re
from datetime import datetime

OPEN = ("active", "open")
HALF_TICK = .00005 + 1e-9                         # Kalshi states a price in dollars with four decimals
TIMES = ("open_time", "close_time", "occurrence_datetime", "expected_expiration_time")
_TITLE = re.compile(r"\s*([^:]{2,96}?)\s*:\s*([1-9]\d{0,3})\+")
_END = re.compile(r"-(\d{1,4})$")


def number(v):
    if isinstance(v, bool):
        return None
    try:
        x = float(v)
    except (TypeError, ValueError, OverflowError):
        return None
    return x if math.isfinite(x) else None


def epoch(v):
    try:
        t = datetime.fromisoformat(v.replace("Z", "+00:00"))
        return t.timestamp() if t.tzinfo is not None else None
    except (AttributeError, TypeError, ValueError, OverflowError):
        return None


def _sides(m):
    """The four prices and four sizes a contract may state: [(ask, bid, size of the ask, size of the bid)] for Over (YES) and Under (NO), a
    missing one None, or a reason in words."""
    out = []
    for side in ("yes", "no"):
        said = [m.get(side + k) for k in ("_ask_dollars", "_bid_dollars", "_ask_size_fp", "_bid_size_fp")]
        got = [number(v) for v in said]
        if any(v is not None and (x is None or not 0 <= x <= 1) for v, x in zip(said[:2], got)):
            return "unreadable price"
        if any(v is not None and (x is None or x < 0) for v, x in zip(said[2:], got[2:])):
            return "unreadable size"
        out.append(got)
    return out


def over_under(m):
    """(Over ask, Under ask), None for a side without a price (0 or 1 dollar: nobody sells it), or a reason in words.

    It is one order book: what is for sale as NO is what is bid for YES. So an ask and the other side's bid make a dollar, and one size is
    the other's. Whatever is stated twice must agree; a price with a stated size of 0 contradicts itself, and the whole contract is left
    out, since the other side alone would get another letter than the pair."""
    sides = _sides(m)
    if isinstance(sides, str):
        return sides
    price = []
    for (ask, bid, size, _), (_, other, _, others) in zip(sides, reversed(sides)):
        # an empty side is an ask of 0 or 1 beside a bid of 0
        if ask is not None and other is not None and abs(ask + other - 1) > HALF_TICK and not (ask in (0, 1) and other == 0):
            return "contradictory prices"
        if ask is not None and 0 < ask < 1:
            if size == 0 or others == 0:
                return "a price with nothing for sale"
            if bid is not None and bid >= ask:
                return "crossed price"
            price.append(ask)
        else:
            price.append(None)
    over, under = price
    if over is None and under is None:
        return "no two-sided price"
    if over is not None and under is not None and over + under <= 1 + 1e-9:
        return "crossed price"                      # both sides together for a dollar or less: not a market anybody can buy
    return over, under


def read(m, series, now):
    """((player, line, Over ask, Under ask), None) or (None, why)."""
    if not isinstance(m, dict) or m.get("status") not in OPEN or m.get("result") not in (None, ""):
        return None, "not open"
    if any(m.get(k) is not None and epoch(m[k]) is None for k in TIMES):
        return None, "unreadable time"
    opens, closes = epoch(m.get("open_time")), epoch(m.get("close_time"))
    if opens is not None and opens > now or closes is not None and closes <= now:
        return None, "not open"
    event, ticker = m.get("event_ticker"), m.get("ticker")
    if (not isinstance(event, str) or not isinstance(ticker, str) or not event.startswith(series + "-")
            or not ticker.startswith(event + "-")):
        return None, "another event"
    said = [_TITLE.match(t) if isinstance(t, str) else None for t in (m.get("title"), *([m["yes_sub_title"]] if m.get("yes_sub_title") is not None else ()))]
    if not all(said):
        return None, "no player title"
    end = _END.search(ticker)
    n = {int(t[2]) for t in said} | ({int(end[1])} if end else set())
    line = number(m.get("floor_strike"))
    if line is None:
        return None, "no strike"
    if (len(n) != 1 or line != n.pop() - .5 or m.get("strike_type") not in (None, "greater") or m.get("cap_strike") is not None
            or m.get("market_type") not in (None, "binary") or len({" ".join(t[1].split()).casefold() for t in said}) != 1):
        return None, "contradictory contract"
    price = over_under(m)
    if isinstance(price, str):
        return None, price
    return (m["title"].split(":", 1)[0].strip(), line, *price), None
