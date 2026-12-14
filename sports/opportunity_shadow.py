"""PG-05B4. Match already written NFL forecasts by the original writer's key.

Owner analysis only. No fitting, scoring or inserts on this path. In particular,
neither the latest prediction nor a confirmation at a different time is a
substitute for the registered, exact-revision comparison.
"""
from datetime import datetime
from functools import lru_cache
import hashlib
import json
import math
from pathlib import Path
import re

FILES = {"sm-2": "sm2", "sm-nfl-2": "smnfl2", "sn-1": "sn1", "nrm-1": "nrm1"}
ROOT = Path(__file__).resolve().parent / "model" / "artifacts"


@lru_cache(maxsize=1)
def profiles():
    """Keep only model fingerprints, cutoffs and the supported stats."""
    result = {}
    for version, slug in FILES.items():
        try:
            with (ROOT / (slug+"_nfl.json")).open("rb") as f:
                data = json.loads(f.read(512 * 1024))
            if (data["model_version"] != version or not isinstance(data["markets"], dict)
                    or not re.fullmatch("[a-f0-9]{16}", data["sha"])):
                continue
            result[version] = (data["sha"], frozenset(data["markets"]),
                               data.get("pairs_with_sm1"), data.get("fitted_at"))
        except (OSError, ValueError, AttributeError, KeyError, TypeError):
            continue
    return result


def _clock(s):
    stamp = datetime.fromisoformat(s.replace("Z", "+00:00"))
    if stamp.tzinfo is None:
        raise ValueError("missing clock")
    return stamp


def _number(n):
    return type(n) in (float, int) and math.isfinite(n)


def _sides(offer):
    sides = offer.get("sides")
    if not isinstance(sides, list) or not 1 <= len(sides) <= 2:
        return ()
    seen = {}
    for item in sides:
        if (not isinstance(item, dict) or item.get("side") not in ("over", "under")
                or item["side"] in seen or type(item.get("offered")) is not bool):
            return ()
        seen[item["side"]] = item["offered"]
    return tuple(sorted(k for k, v in seen.items() if v))


def read(db, fc, rid, offer, start):
    if db is None:
        return {"state":"no_shadow_store"}
    if not rid or offer is False:
        return {"state":"no_exact_offer"}
    # Only genuinely absent quotes qualify for the prediction-only audit.
    # Check both sides on the source forecast and the row in the second DB.
    receipt_sides = fc.get("sides_available")
    if not isinstance(receipt_sides, (list, tuple)) or not 1 <= len(receipt_sides) <= 2:
        return {"state":"missing_sides"}
    if (not all(side in ("over","under") for side in receipt_sides)
            or len(receipt_sides) != len(set(receipt_sides))):
        return {"state":"missing_sides"}
    sides = tuple(sorted(receipt_sides))
    if not offer and sides != ("over","under"):
        return {"state":"missing_sides"}
    platform = offer.get("platform") if offer else None
    try:
        at = _clock(fc["forecast_at"])
        event = _clock(start)
        if (fc["league"] != "nfl" or fc["model_version"] != "sm-1"
                or fc.get("offer_snapshot_ids") != [rid] or fc["scope"] != "full_game"
                or not _number(fc["line"]) or not sides or at >= event
                or (offer and (platform not in ("prizepicks","underdog") or _sides(offer) != sides
                    or offer.get("availability") != "open" or offer.get("promotional") is not False
                    or any(offer[k] != fc[k] for k in ("league","event_id","player_id","stat","scope","line"))))):
            return {"state":"unverified_offer"}
        if offer and (_clock(offer["known_at"]) > at or _clock(offer["observed_at"]) > at):
            return {"state":"late_offer"}
    except (AttributeError, KeyError, TypeError, ValueError, OverflowError):
        return {"state":"unverified_offer"}
    out = {}
    for version in FILES:
        out[version] = {"state":"artifact_missing"}
        if version not in profiles():
            continue
        sha, stats, requires, fit = profiles()[version]
        if fc["stat"] not in stats:
            out[version] = {"state":"other_market"}
            continue
        try:
            if ((requires and fc["artifact_version"].split("+")[0] != "sm-1:"+requires)
                    or (fit and _clock(fit) > at)):
                out[version] = {"state":"wrong_version"}
                continue
            key = [version, sha, rid, fc["forecast_at"]]
            sid = hashlib.sha256(json.dumps(key, sort_keys=True).encode()).hexdigest()[:24]
            row = db.execute(
                "SELECT model_version,artifact_sha,league,stat,event_id,player_id,offer_record_id,"
                "platform,line,forecast_at,event_start,projection_mean,p_over,p_under,p_push,sides "
                "FROM shadow_forecasts WHERE shadow_id=? AND length(sides)<=16", (sid,)
            ).fetchone()
            if row is None:
                out[version] = {"state":"no_exact_clock"}
                continue
            if (row["model_version"] != version or row["artifact_sha"] != sha
                    or row["offer_record_id"] != rid or row["platform"] not in ("prizepicks","underdog")
                    or (platform and row["platform"] != platform)
                    or _clock(row["event_start"]) != event
                    or tuple(sorted(row["sides"].split(","))) != sides
                    or any(row[k] != fc[k] for k in
                           ("league","stat","event_id","player_id","line","forecast_at"))):
                out[version] = {"state":"identity_mismatch"}
                continue
            mass = [row[k] for k in ("p_over","p_push","p_under")]
            if (not _number(row["projection_mean"]) or not all(_number(p) and 0 <= p <= 1 for p in mass)
                    or abs(math.fsum(mass)-1) > 1e-6 or mass[0] + mass[2] <= 0):
                out[version] = {"state":"invalid_distribution"}
                continue
            out[version] = dict(state="paired", sha=sha, shadow_id=sid,
                                platform=row["platform"], mean=row["projection_mean"], over=mass[0], push=mass[1], under=mass[2])
        except (AttributeError, KeyError, TypeError, ValueError, OverflowError):
            out[version] = {"state":"invalid_receipt"}
    return {"state":"compared" if offer else "prediction_only", "offered":list(sides),
            "platform":platform, "models":out}
