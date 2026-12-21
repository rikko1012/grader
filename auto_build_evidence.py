"""Auto-build research order from the matching settled stat and side.

Never changes the offered side, published probability, stake, eligibility or
slip probability. Missing, disputed or expired evidence uses the existing
league ordering. There is no historical alias or approximate-price lookup.
"""

from __future__ import annotations

import math
import os
import re
from datetime import UTC, datetime, timedelta

VERSION = "ab-results-1"
MAX_AGE = timedelta(hours=24)
_VALID_BOOKS = {("prizepicks", "standard"), ("underdog", "balanced"), ("underdog", "standard")}


def _date(text):
    if isinstance(text, str):
        try:
            t = datetime.fromisoformat(text)
            if t.tzinfo is not None:
                return t.astimezone(UTC)
        except (ValueError, OverflowError):
            pass
    return None


def same_clock(payload, outer):
    if not isinstance(payload, dict):
        return None
    outer_at = _date(outer)
    return payload if outer_at and _date(payload.get("as_of")) == outer_at else None


def _prob(p):
    return type(p) in (float, int) and 0 <= p <= 1 and math.isfinite(p)


def _versions(a, c, d):
    return (
        isinstance(a, str)
        and re.fullmatch(r"sm-1:[a-f0-9]{16}", a)
        and isinstance(c, str)
        and re.fullmatch(r"cal-1:[-\d.e+]+,[-\d.e+]+", c)
        and (d is None or isinstance(d, str) and re.fullmatch(r"(?:cal-mi-1|pc-1|ac-2):[a-f0-9]{16}", d))
    )


def profile(q, fc, x):
    """Private quote index only. No joins from another book, line read or revision."""
    if not (
        x.get("fid")
        and x["fid"] == q.get("f")
        and x.get("scope") == "full_game"
        and x.get("model") == fc.get("m") == "sm-1"
        and fc.get("ln") == q.get("l")
        and not fc.get("rv")
        and q.get("o") == [1, 1]
        and q.get("g") == 1
        and isinstance(q.get("p"), str)
        and isinstance(q.get("v"), str)
        and (q["p"], q["v"]) in _VALID_BOOKS
    ):
        return None
    ab = fc.get("ab")
    if not isinstance(ab, list) or len(ab) != 3 or not ab[2] or ab[2] != q.get("r"):
        return None
    signal = q.get("x") or {}
    if signal.get("v") != "cf-2" or signal.get("cr") or signal.get("b") or signal.get("gp") != "sports-gp-1":
        return None
    ca = q.get("ca")
    if ca is not None and (
        not isinstance(ca, dict)
        or ca.get("calfb")
        or ca.get("f") != x["fid"]
        or not ca.get("v")
        or not _prob(ca.get("po"))
        or not _prob(ca.get("pu"))
    ):
        return None
    v = (ab[0], ab[1], ca.get("v") if ca else None)
    return v if _versions(*v) else None


def _key(c, sport, bands, as_of):
    if c.get("uncalibrated") is not False or c.get("model") != "sm-1" or c.get("period") != "full_game":
        return None
    if c.get("side") not in ("over", "under") or not isinstance(c.get("stat"), str) or not c["stat"]:
        return None
    if "display_cal" not in c or not _versions(c.get("artifact"), c.get("calibration"), c["display_cal"]):
        return None
    basis = c.get("shown_basis")
    if basis != "incl_push" and not (sport == "nba" and basis == "excl_push"):
        return None
    if not all(
        type(c.get(k)) is int and 0 <= c[k] <= 4096 for k in ("n", "wins", "losses", "matches", "pushes")
    ):
        return None
    n = c["n"]
    if not 0 < c["matches"] <= n == c["wins"] + c["losses"] or n + c["pushes"] > 4096:
        return None
    if not _prob(c.get("observed")) or not _prob(c.get("printed")):
        return None
    if not any(name == c.get("band") and lo - 1e-8 <= c["printed"] < hi + 1e-8 for lo, hi, name in bands):
        return None
    if c["matches"] == n and abs(c["observed"] - c["wins"] / n) > 1e-8:
        return None
    if (not c["wins"] and c["observed"] != 0) or (not c["losses"] and c["observed"] != 1):
        return None
    end = _date(c.get("through"))
    if not end or not 0 <= (as_of - end).total_seconds() <= 42 * 86400:
        return None
    return (c["stat"], c["side"], c["band"], basis, c["artifact"], c["calibration"], c["display_cal"])


def index(doc, sport, bands, now=None, horizon=0):
    """Validate once per cached results read. Duplicate cells invalidate that key."""
    if sport not in ("nba", "nfl") or not isinstance(doc, dict) or doc.get("sport") != sport:
        return {}
    if doc.get("version") != VERSION or doc.get("basis") != "as_shown_decided":
        return {}
    cells = doc.get("cells")
    when = _date(doc.get("as_of"))
    current = now or datetime.now(UTC)
    if (
        not when
        or not timedelta(0) <= current - when <= MAX_AGE - timedelta(seconds=horizon)
        or not isinstance(cells, list)
        or len(cells) > 4096
    ):
        return {}
    out = {}
    for cell in cells:
        key = _key(cell, sport, bands, when) if isinstance(cell, dict) else None
        if key:
            out[key] = cell if key not in out else None
    return {"as_of": doc["as_of"], "cells": out} if out else {}


def selection(rec, table, bands, p, q, prior):
    """Additional ranking signal only. Each independent game counts once.

    Keep the established shrinkage weight. The prior is on the all-hit basis,
    so convert the game-weighted non-push rate to that basis exactly once.
    """
    sport = rec["sport"]
    profile_id = rec.get("_ab_profile")
    if (
        sport not in ("nba", "nfl")
        or not isinstance(profile_id, tuple)
        or len(profile_id) != 3
        or not _versions(*profile_id)
        or os.environ.get("AUTOBUILD_MATCHED_1215", "1") == "0"
    ):
        return {}
    sc = rec["scout"]
    m = rec["market"]
    push = sc.get("p_push")
    basis = sc.get("chance_basis")
    if (
        sc.get("model_version") != "sm-1"
        or sc.get("uncalibrated")
        or sc.get("hold")
        or sc.get("no_stake")
        or sc.get("ga")
        or m.get("line_type") != "standard"
        or m.get("period") != "full_game"
        or not _prob(push)
        or not _prob(p)
        or not _prob(q)
        or push >= 1
        or (push and os.environ.get("SCOUT_BATCH_PUSH_BASIS", "1") == "0")
    ):
        return {}
    band = next((name for lo, hi, name in bands if lo <= p < hi), None)
    group = ((table or {}).get("matched") or {}).get(sport)
    if not group or not band:
        return {}
    cell = group["cells"].get((m["stat"], sc["side"], band, basis, *profile_id))
    if not cell:
        return {}
    start = _date(rec["event"].get("lock_utc") or rec["event"].get("start_utc"))
    as_of = _date(group["as_of"])
    if not start or not as_of or start <= as_of or not timedelta(0) <= datetime.now(UTC) - as_of <= MAX_AGE:
        return {}
    games = cell["matches"]
    score = (prior * q + games * cell["observed"] * (1 - push)) / (prior + games)
    details = {k: cell[k] for k in ("n", "matches", "stat", "side", "band", "printed", "observed", "through")}
    details.update(matched=True, label=m.get("stat_label") or m["stat"].replace("_", " "))
    return {
        "selection_score": score,
        "selection_evidence": {
            **details,
            "versions": list(profile_id),
            "basis": basis,
            "version": VERSION,
            "as_of": group["as_of"],
        },
    }
