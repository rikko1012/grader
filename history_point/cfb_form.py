"""Proof of an independently rebuilt, unpriced history point for a moved CFB offer.

The worker has just bound the new offer to its roster. A nonmatching
forecast receipt is never used, even when its earlier price was better.
A quote can be re-confirmed without changing its revision. That cannot
advance the worker cutoff or extend the life of the research calculation.
"""
import hashlib
import json
import math

from . import _instant, estimate


def _valid(row, log, as_of):
    offer, quote, link = row["offer"], row["quote"], row["link"]
    if (offer.get("sport") != "cfb" or offer.get("variant") != "standard"
            or row.get("no_forecast") != "stat_not_graded" or "forecast" in row
            or quote.get("missing_reason") != "quote_differs" or quote.get("fresh") is not True
            or row.get("source_lock") or log.get("schedule_difference") or log.get("late_roster_at")
            or offer["scope"] != "full_game" or log["scope"] != offer["scope"]
            or not offer["stat"] or log["stat"] != offer["stat"] or not offer["revision"]
            or offer["platform"] not in ("prizepicks", "underdog") or not offer["offer_id"]
            or type(offer["line"]) not in (float,int) or not math.isfinite(offer["line"])
            or not offer["sides"] or not isinstance(offer["sides"],dict)
            or not all(k in ("over","under") and isinstance(v,dict) for k,v in offer["sides"].items())):
        return False
    # A sibling receipt may establish only the event. The worker resolves
    # the player independently for every log. Any disagreement is fatal.
    if link.get("event_id") != log["event_id"]:
        return False
    for k in ("player_id", "event_id"):
        if ((k in link and log[k] != link[k]) or not log[k].startswith("cfb:espn:")
                or not offer[k].startswith("cfb:" + offer["platform"] + ":")):
            return False
    bound, seen, at, expiry, lock = map(_instant, (
        as_of, offer["observed_at"], quote["evaluated_at"], quote["expires_at"], offer["start"]))
    return (offer["observed_at"] == quote["observed_at"] and seen <= at < expiry
            and (expiry-seen).total_seconds() <= 300 and 0 <= (at-bound).total_seconds() < 10800
            and expiry <= lock and bound < lock and 3 <= len(log["games"]) <= 20)


def _key(row, log, at):
    identity = {k:v for k,v in row["offer"].items() if k != "observed_at"}
    body = ["cfb-p1-v1", row["row_id"], identity, row["link"], log["player_id"],
            log["event_id"], log["games"], log["point"], at]
    data = json.dumps(body, sort_keys=True, separators=(",",":"), allow_nan=False)
    return hashlib.sha256(data.encode()).hexdigest()


def bind(row, log, at, resolution):
    """Called only by the worker on the fresh research record, before the byte check."""
    log.pop("form_proof", None)
    try:
        if resolution.get("resolved") is not True or any(
                resolution.get(k) != log[k] for k in ("player_id", "event_id")):
            return
        if (not _valid(row, log, at) or _instant(at) != _instant(row["quote"]["evaluated_at"])
                or not log.get("point")):
            return
        games = log["games"]
        instants = [_instant(g[1]) for g in games]
        if (any(not g[0].startswith("cfb:espn:") for g in games)
                or not all(a > b for a,b in zip(instants, instants[1:]))):
            return
        evidence = estimate(((g[0], g[1], g[3]) for g in games), log["event_id"], before=at)
        if evidence == log["point"]:
            log["form_proof"] = [at, _key(row, log, at)]
    except (ValueError, AttributeError, TypeError, IndexError, KeyError, OverflowError):
        return


def verified(row):
    """Read-only check on the web service. Never fit or recalculate on a page request."""
    try:
        log = row["research_log"]
        at, digest = log["form_proof"]
        return _valid(row, log, at) and digest == _key(row, log, at)
    except (ValueError, AttributeError, TypeError, IndexError, KeyError, OverflowError):
        return False
