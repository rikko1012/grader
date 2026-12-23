"""PrizePicks leg order po-1 for Auto-build (2026-12-22, switch SLIP_PP_RECORD): the settled record of a leg's own market, plus Grader's chance.

slip_order_pp.json holds wins / settled of past PrizePicks letter picks by sport, stat, period and side (scripts/make_slip_order_pp.py writes it).
score() turns one leg into an ordering number:
  1. record: the side's share won, shrunk by `prior` picks toward its stat's share, which is shrunk the same way toward its sport's share,
     which is shrunk toward `centre`. A stat with no record uses its sport's share;
  2. plus `own` x how far the leg's stated chance (on a decided result) stands from log-odds 0.25 (56.2%), on the log-odds scale.
It is an ORDER only (slip_quality.order_value): the chance, the letter, the stake, rank_p and a slip's all-hit chance never read it.
A sport that is not in the file (tennis, LoL, Dota) and Underdog keep their order. No I/O after the first read."""
import json
import math
from functools import lru_cache
from pathlib import Path

VERSION = "po-1"
FILE = Path(__file__).with_name("slip_order_pp.json")
CENTRE_LOG_ODDS = 0.25
MAX_P = 0.95


def _logit(q):
    return math.log(q / (1 - q))


def shares(doc):
    """{"prior", "own", "sports": {sport: share}, "cells": {(sport, stat, period, side): share}} of one record file; ValueError when it is not one."""
    k, centre, own = doc["prior"], doc["centre"], doc["own"]
    if doc.get("version") != VERSION or not k > 0 or not 0 < centre < 1 or not 0 <= own <= 2 or not doc["records"]:
        raise ValueError("not a po-1 record file")
    sports, cells = {}, {}
    for sport, markets in doc["records"].items():
        for wn in (wn for sides in markets.values() for wn in sides.values()):
            if len(wn) != 2 or not all(type(x) is int for x in wn) or not 0 <= wn[0] <= wn[1]:
                raise ValueError(f"{sport}: {wn}")
        total = [sum(s[i] for m in markets.values() for s in m.values()) for i in (0, 1)]
        sports[sport] = mean = (total[0] + k * centre) / (total[1] + k)
        for market, sides in markets.items():
            stat, period = market.split("|")
            both = [sum(s[i] for s in sides.values()) for i in (0, 1)]
            base = (both[0] + k * mean) / (both[1] + k)
            for side in ("over", "under"):
                w, n = sides.get(side) or (0, 0)
                cells[sport, stat, period, side] = (w + k * base) / (n + k)
    return {"own": own, "sports": sports, "cells": cells}


@lru_cache(maxsize=1)
def load():
    """The committed record, read once; None when the file is missing or damaged (Auto-build then keeps the rules without po-1)."""
    try:
        return shares(json.loads(FILE.read_text(encoding="utf-8")))
    except (OSError, ValueError, KeyError, TypeError, AttributeError):
        return None


def score(sport, stat, period, side, p):
    """The ordering number of one PrizePicks leg, or None when its sport has no record here."""
    t = load()
    if not t or sport not in t["sports"] or not 0 < p < 1:
        return None
    share = t["cells"].get((sport, stat, period, side), t["sports"][sport])
    z = _logit(share) + t["own"] * (_logit(min(MAX_P, p)) - CENTRE_LOG_ODDS)
    return min(0.99, max(0.01, 1 / (1 + math.exp(-z))))
