"""Display-only workload totals, matched to one exact pregame research offer.

The frozen mean and the original count distribution have distinct version
identities. No route selecting a leg reads this optional sidecar.
"""

import hashlib
import json
import math
import os
from datetime import datetime

VERSION = "rate-shape-1@ef3763f43bc2be87860f"
CONTROL = "e0ca1d26d4b51d2a3457fb06603e9016087d891eb5fe7c13cd9520e856c7de63"
REGISTERED = "2026-12-17T15:20:00Z"
LIMITS = {
    "nhl": {"shots_on_goal": 40, "assists": 20, "goals": 20, "points": 20},
    "cbb": {"assists": 50, "rebounds": 60, "ra": 100, "threes": 30},
}
ERRORS = (
    TypeError,
    ValueError,
    OverflowError,
    AttributeError,
    KeyError,
    IndexError,
    OSError,
)


ROTATION = "workload-1@ef187d29fe1a87f618c0"


def use_rotation(sport, stat, env=None):
    env = os.environ if env is None else env
    return (
        sport == "cbb"
        and stat in ("rebounds", "assists")
        and env.get("SPORTS_CBB_ROTATION", "1") == "1"
        and env.get("SCOUT_CBB_ROLE_" + stat.upper(), "1") == "1"
    )


def enabled(sport, stat, env=None):
    env = os.environ if env is None else env
    return (
        sport in LIMITS
        and stat in LIMITS[sport]
        and env.get("SCOUT_RATE_SHAPE", "1") == "1"
        and env.get("SCOUT_RATE_SHAPE_" + sport.upper(), "1") == "1"
        and env.get("SCOUT_MEMBER_WORKLOAD", "1") == "1"
        and env.get(f"SCOUT_MEMBER_WORKLOAD_{sport.upper()}_{stat.upper()}", "1") == "1"
    )


def _time(date):
    t = datetime.fromisoformat(date.replace("Z", "+00:00"))
    if t.tzinfo is None:
        raise ValueError("absolute time required")
    return t


def _number(x):
    return type(x) in (int, float) and math.isfinite(x)


def descriptive_letter(policy):
    """An opened zero-unit research letter is still a research estimate."""
    return (
        policy.get("ga") == "ga-1"
        and policy.get("letters") is True
        and bool(policy.get("letter"))
        and policy.get("slip_ok") is False
        and _number(policy.get("stake_units"))
        and policy["stake_units"] == 0
    )


def _supported_sides(offer):
    """An exact Underdog quote can list either side alone. Only workload is shared."""
    sides = offer["sides"]
    if not isinstance(sides, dict):
        return False
    if sides.keys() == {"over", "under"}:
        return True
    if offer["platform"] != "underdog" or len(sides) != 1:
        return False
    side, terms = next(iter(sides.items()))
    if side not in ("over", "under") or not isinstance(terms, dict):
        return False
    multiplier = terms.get("multiplier")
    return _number(multiplier) and multiplier > 0


def supported(row, env=None):
    try:
        o, f, g = row["offer"], row["forecast"], row["policy"]
        sp = o["sport"]
        if not enabled(sp, o["stat"], env):
            return False
        i, j = row["identity"], row["join"]
        return (
            o["variant"] == "standard"
            and o["scope"] == "full_game"
            and o["platform"] in ("prizepicks", "underdog")
            and _supported_sides(o)
            and (
                (g["letters"] is False and not g.get("letter")
                 and not g.get("slip_ok") and not g.get("stake_units"))
                or descriptive_letter(g)
            )
            and not row.get("inferred_roster")
            and not row.get("rotation")
            and i["event_id"].startswith(sp + ":")
            and i["player_id"].startswith(sp + ":")
            and bool(
                i["proof_sha256"] and f["id"] and f["quote_hash"] and o["revision"]
            )
            and f["version"] == j["model_version"] == "ns-base-3"
            and f["artifact_sha256"] == j["artifact_sha256"] == CONTROL
            and j["forecast_receipt_id"] == f["id"]
            and j["offer_revision"] == o["revision"]
            and j["quote_fresh"] is True
            and _number(f["projection"])
            and _time(REGISTERED)
            <= _time(f["forecast_at"])
            <= _time(f["captured_at"])
            <= _time(j["evaluated_at"])
            < _time(j["expires_at"])
            <= _time(o["start"])
        )
    except ERRORS:
        return False


def seal(row, point):
    """Bind to the joined canonical player, exact quote, times and version."""
    fields = [
        row[k] for k in ("row_id", "offer", "identity", "forecast", "join", "policy")
    ]
    raw = json.dumps(
        [VERSION, fields, point], allow_nan=False, sort_keys=True, separators=(",", ":")
    )
    return hashlib.sha256(raw.encode()).hexdigest()


def checked(row, sport):
    try:
        o = row["offer"]
        if o["sport"] != sport or not supported(row):
            return
        point, digest = row["workload"]
        value, n, evidence = point["mean"], point["games"], point["evidence"]
        if (
            set(point) != {"version", "games", "mean", "evidence"}
            or (point["version"] != VERSION and not (
                point["version"] == ROTATION and use_rotation(sport, o["stat"]) and n <= 20
            ))
            or type(n) is not int
            or not 5 <= n <= 40
            or not _number(value)
            or not 0 < value <= LIMITS[sport][o["stat"]]
            or not isinstance(evidence, str)
            or len(evidence) != 64
            or digest != seal(row, point)
        ):
            return
        return value, n, digest
    except ERRORS:
        return
