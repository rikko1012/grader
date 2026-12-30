"""One acceptance check for a Kalshi "Player: N+" contract, for every reader of the exchange (web tab, sports service, live stream).

The contract states its line four times: strike type and floor, the title(s), the end of the ticker. They must agree, the contract must be open
for trading and its two asks must not cross. Anything else has no price here; nothing is repaired or guessed."""
import math
import re
from datetime import datetime

OPEN = ("active", "open")
_TITLE = re.compile(r"\s*([^:]{2,96}?)\s*:\s*([1-9]\d{0,3})\+")
_END = re.compile(r"-(\d{1,4})$")


def number(v):
    if isinstance(v, bool):
        return None
    try:
        x = float(v)
    except (TypeError, ValueError):
        return None
    return x if math.isfinite(x) else None


def epoch(v):
    try:
        t = datetime.fromisoformat(v.replace("Z", "+00:00"))
        return t.timestamp() if t.tzinfo is not None else None
    except (AttributeError, TypeError, ValueError, OverflowError):
        return None


def over_under(m):
    """(Over ask, Under ask), None for a side not for sale, or a reason in words."""
    asks = [number(m.get(k)) for k in ("yes_ask_dollars", "no_ask_dollars")]
    # one order book: what is for sale as NO is what is bid for YES. A stated size of 0 is not for sale
    empty = [number(m.get(k)) == 0 for k in ("yes_ask_size_fp", "yes_bid_size_fp")]
    over, under = (p if p is not None and 0 < p < 1 and not none else None for p, none in zip(asks, empty))
    if over is None and under is None:
        return "no two-sided price"
    bid = number(m.get("yes_bid_dollars"))
    if (over is not None and under is not None and over + under <= 1 + 1e-9
            or bid is not None and over is not None and bid >= over):
        return "crossed price"                      # both sides together for a dollar or less: not a market anybody can buy
    return over, under


def read(m, series, now):
    """((player, line, Over ask, Under ask), None) or (None, why)."""
    if not isinstance(m, dict) or m.get("status") not in OPEN or m.get("result"):
        return None, "not open"
    opens, closes = epoch(m.get("open_time")), epoch(m.get("close_time"))
    if opens is not None and opens > now or closes is not None and closes <= now:
        return None, "not open"
    event, ticker = m.get("event_ticker"), m.get("ticker")
    if (not isinstance(event, str) or not isinstance(ticker, str) or not event.startswith(series + "-")
            or not ticker.startswith(event + "-")):
        return None, "another event"
    said = [t for t in (_TITLE.match(m.get(k) or "") for k in ("yes_sub_title", "title") if isinstance(m.get(k) or "", str)) if t]
    if not said:
        return None, "no player title"
    end = _END.search(ticker)
    n = {int(t[2]) for t in said} | ({int(end[1])} if end else set())
    line = number(m.get("floor_strike"))
    if line is None:
        return None, "no strike"
    if (len(n) != 1 or line != n.pop() - .5 or m.get("strike_type") != "greater" or m.get("cap_strike") is not None
            or m.get("market_type") not in (None, "binary") or len({" ".join(t[1].split()).casefold() for t in said}) != 1):
        return None, "contradictory contract"
    price = over_under(m)
    if isinstance(price, str):
        return None, price
    return (" ".join(said[0][1].split()), line, *price), None
