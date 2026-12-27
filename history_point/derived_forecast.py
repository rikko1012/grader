"""One door for numbers read from a full-game forecast (period_forecast.py, longest_forecast.py, td_forecast.py). Each family has its own switch."""
from . import longest_forecast, period_forecast, td_forecast

FAMILIES = {f.MODEL: f for f in (period_forecast, longest_forecast, td_forecast)}
ORDERED = {k: (*v, td_forecast.STAT) if k == "nfl" else v for k, v in period_forecast.STATS.items()}      # stats with a first quarter <= first half <= full game


def on(sport=None):
    return any(f.on(sport) for f in FAMILIES.values())


def needs(sport, stat):
    """True when an open family reads this full-game stat."""
    return any(f.on(sport) and stat in f.STATS.get(sport, ()) for f in FAMILIES.values())


def family(block):
    return FAMILIES.get(block.get("model")) if isinstance(block, dict) else None


def read(block):
    """(family, part, mean) of a record's block while its switch is on, or None."""
    f = family(block)
    got = f.read(block) if f else None
    return (f, *got) if got and f.on(got[0].split("|")[0]) else None


def research(block):
    return (family(block) or period_forecast).RESEARCH


def attach(rec, full, sums, other=None, games=None):
    """Give one listed row its block. The row keeps its hold, its reading time stays empty and its stake 0U."""
    for f in FAMILIES.values():
        if f.on(rec["sport"]):
            got = f.attach(rec, full, sums, other, games) if f is td_forecast else f.attach(rec, full, sums, other)
            if got is not None:
                return got
