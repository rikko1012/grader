"""Sealed, private forecasts at actual two-sided NBA/NFL offers.

The first arm uses just the terms. The second arm also sees the unblended
statistical forecast. Neither arm sets a pick, letter, displayed chance or units.
"""
import hashlib
import json
import math
import os
from pathlib import Path

from gradecore import market_rivals
from . import anchor_inputs, opportunity as op

_PATH = Path(__file__).with_name("offer_response_1217.json")
_PIN = "85790a0629c07c6de2c6c6a1aa470103ec7bdeb79d99e3bbf57fa4f34dd6dc35"


def _read():
    blob = _PATH.read_bytes().replace(b"\r\n", b"\n")
    if len(blob) > 32768 or hashlib.sha256(blob).hexdigest() != _PIN:
        raise ValueError("wrong fit")
    data = json.loads(blob)
    source = Path(anchor_inputs.__file__).read_bytes().replace(b"\r\n", b"\n")
    if hashlib.sha256(source).hexdigest() != data["inputs_sha256"]:
        raise ValueError("wrong feature code")
    return data


FIT = _read()
START = op.ts(FIT["registered"])
VERSION = op.version("offer-response-1", __file__, anchor_inputs.__file__, _PATH)


def predict(row, o, base):
    sport = row.get("sport")
    if (sport not in FIT["models"] or not op.on(sport)
            or os.getenv("SCOUT_OFFER_RESPONSE_" + sport.upper(), "1") != "1"
            or row.get("environment") != "production" or row.get("first_observation") is not True
            or row.get("protocol") != op.PROTOCOL or row["period"] != "full_game"
            or row["platform"] not in ("prizepicks", "underdog")
            or not market_rivals._ordinary(o) or row["offer"] != str(o.offer_id)
            or row.get("variant") != o.variant or row.get("promotional") is not False
            or sorted(row.get("sides_offered", ())) != ["over", "under"]):
        return
    key = (sport, row["event"], row["player"], row["stat"], row["period"], row["platform"], row["line"])
    if (key != (o.league, o.event_id, o.player_id, o.stat, o.scope, o.platform, o.line)
            or (base.league, base.event_id, base.player_id, base.stat, base.scope, base.line) != key[:5] + key[6:]
            or not row["offer_record_id"] or tuple(base.offer_snapshot_ids) != (row["offer_record_id"],)):
        return
    spec = FIT["models"][sport].get(row["stat"] + "@" + row["version"])
    if (not spec or base.model_version != "sm-1" or base.artifact_version != row["version"]
            or row["baseline_forecast_id"] != base.forecast_id or base.projection_mean != row["baseline"]
            or "statistical_only" not in base.reason_codes
            or any(c.startswith(("mi-1", "pmf_cap:", "cal-mi")) for c in base.reason_codes)):
        return
    p, q, z = base.p_over, base.p_under, base.p_push
    if (not all(anchor_inputs.finite(x) and 0 <= x <= 1 for x in (p, q, z))
            or p + q <= 0 or z >= 1 or abs(p + q + z - 1) > 1e-6 or row["raw_baseline_push"] != z
            or not math.isclose(row["raw_baseline_over"], p/(p+q), abs_tol=1e-8)):
        return
    t, issued, start = map(op.ts, (row["forecast_at"], row["issued"], row["start"]))
    if o.listed_time_kind == "start":
        start = min(start, op.ts(o.listed_start_utc))
    if not (START < t == op.ts(row["baseline_at"]) == op.ts(base.forecast_at)
            and op.ts(row["known"]) <= t <= issued < start):
        return
    qt = row["quote"]
    sides = {s.side: s.multiplier for s in o.sides}
    if (qt["line"] != row["line"] or len(qt["sides"]) != 2 or qt.get("source_updated_at") != o.source_updated_at
            or {s["side"]:s.get("multiplier") for s in qt["sides"] if s["offered"] is True} != sides
            or qt.get("source_updated_at") and op.ts(qt["source_updated_at"]) > t):
        return
    # Null multipliers are a separate input state. Never assume a fixed payout.
    if any(x is not None and not (anchor_inputs.finite(x) and 0 < x <= 10) for x in sides.values()):
        return
    scale, x = anchor_inputs.features(sport, row["stat"], o.platform, o.line,
                                      (sides["over"], sides["under"]), row["baseline"], p/(p+q), {})
    result = {"version": VERSION, "registered": FIT["registered"], "conditional": True}
    for name in ("terms", "native"):
        w = spec[name]
        if not (op.ts(w["saved_through"]) < START and w["events"] >= 15 and w["players"] >= 100):
            return
        result[name] = anchor_inputs.apply(x[name], w, scale, o.line)
    return result
