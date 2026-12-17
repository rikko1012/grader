"""Optional precomputed CFB passing form in addition to (never in place of) the P1 control.

The worker sees a bounded set of existing personal rows only. The web service
can display a checked point but cannot run the fit or turn it into a side.
"""

from datetime import timedelta
import hashlib
import json
import math
import os
from pathlib import Path
import time

from . import _instant, estimate

VERSION = "cfb-usage-form-1"
MARKETS = frozenset(("pass_yds", "pass_rush_yds"))
FITTED_AT = "2026-12-17T15:31:58.921184+00:00"
FIT_SHA = "02045dfe6470a7de9bec527b924174f9fe3febf9bad9637debbe3aefe4b1f312"
FEATURE_SHA = "3e4f13cd56ae4bdb6ba9f548d8253090c921b14fe773a973e90ee56746c4df21"


def _sha(raw):
    return hashlib.sha256(raw).hexdigest()


VERSION_SHA = _sha(
    (FIT_SHA + FEATURE_SHA + _sha(Path(__file__).read_bytes().replace(b"\r\n", b"\n"))).encode()
)
FAILURES = (AttributeError, KeyError, IndexError, ValueError, TypeError, ArithmeticError, OSError)


def enabled(market):
    return (
        market in MARKETS
        and os.getenv("SCOUT_CFB_USAGE_FORM", "1") == "1"
        and os.getenv("SCOUT_CFB_USAGE_" + market.upper(), "1") == "1"
    )


def _read():
    from . import cfb_usage_features as fx

    raw = Path(__file__).with_name("cfb_usage_fit.json").read_bytes().replace(b"\r\n", b"\n")
    if _sha(raw) != FIT_SHA or _sha(Path(fx.__file__).read_bytes().replace(b"\r\n", b"\n")) != FEATURE_SHA:
        raise ValueError("form version")
    model = json.loads(raw)
    if (
        model["features"] != FEATURE_SHA
        or model["schema"] != VERSION
        or set(model["fits"]) != MARKETS
        or model["fit_time"] != FITTED_AT
        or not _instant(model["training_end_exclusive"])
        <= _instant(model["observed_by"])
        < _instant(FITTED_AT)
    ):
        raise ValueError("form artifact")
    return model["fits"]


def _json(data):
    return json.dumps(data, sort_keys=True, separators=(",", ":"), allow_nan=False)


def _number(value):
    return type(value) in (int, float) and math.isfinite(value)


def _eligible(row, at):
    o, q, log = row["offer"], row["quote"], row["research_log"]
    k = o["stat"]
    link = row.get("link") or {}
    reason = q.get("missing_reason")
    if (
        not enabled(k)
        or o["sport"] != "cfb"
        or o["scope"] != "full_game"
        or row.get("no_forecast") != "stat_not_graded"
        or "forecast" in row
        or "policy" in row
        or row.get("source_lock")
        or any(
            log.get(key)
            for key in (
                "prior_only",
                "schedule_difference",
                "late_roster_at",
                "pregame_at",
                "verified_splits",
            )
        )
        or k != log["stat"]
        or log["scope"] != o["scope"]
        or not 3 <= len(log["games"]) <= 20
        or o["variant"] != "standard"
        or o["platform"] not in ("prizepicks", "underdog")
        or not o["offer_id"]
        or not o["revision"]
        or not _number(o["line"])
        or row["row_id"] != "n-" + _sha(f"cfb|{o['platform']}|{o['offer_id']}".encode())[:24]
        or not isinstance(o["sides"], dict)
        or not o["sides"]
        or not all(s in ("over", "under") and isinstance(v, dict) for s, v in o["sides"].items())
        or not all(
            log[x].startswith("cfb:espn:")
            and o[x].startswith("cfb:" + o["platform"] + ":")
            and link.get(x, log[x]) == log[x]
            for x in ("player_id", "event_id")
        )
        or reason not in (None, "forecast_not_ok", "quote_differs")
        or q.get("fresh") is not True
        or q["observed_at"] != o["observed_at"]
    ):
        return False
    if reason == "quote_differs":
        from .cfb_form import verified

        if os.getenv("SCOUT_CFB_PRICE_FORM", "1") != "1" or not verified(row):
            return False
    seen, check, expiry, lock = map(
        _instant, (q["observed_at"], q["evaluated_at"], q["expires_at"], o["start"])
    )
    return (
        _instant(FITTED_AT) <= at <= check
        and (check - at).total_seconds() < 10800
        and seen <= check < expiry <= lock
        and 0 < (expiry - seen).total_seconds() <= 300
    )


def _key(row, payload):
    # Re-observing identical offer terms is allowed. Neither it nor a newer
    # snapshot can extend the original research-control age.
    o = row["offer"]
    log = row["research_log"]
    obj = [
        VERSION_SHA,
        row["row_id"],
        {k: v for k, v in o.items() if k != "observed_at"},
        row.get("link"),
        row["quote"].get("missing_reason"),
        log["player_id"],
        log["event_id"],
        log["games"],
        log["point"],
        log.get("form_proof"),
        payload,
    ]
    return _sha(_json(obj).encode())


def _verified_history(history, log, at):
    from . import cfb_usage_features as fx
    from sports.new_sports.period_model import same_game_result

    pid, eid, k = log["player_id"], log["event_id"], log["stat"]
    rows = []
    seen = {eid}
    for r in history:
        if r["scope"] != "full_game":
            continue
        if r["event_id"] in seen:
            return None
        seen.add(r["event_id"])
        val = fx.total(r["stats"], k)
        if val is None:
            continue
        if not same_game_result(r, pid, "cfb", "espn", at) or _instant(r["start"]) + timedelta(days=1) > at:
            return None
        temporal = {"_revision", "known_at", "imported_at", "source_known_at", "observed_at"}
        original = {key: v for key, v in r.items() if key not in temporal}
        if (
            r["_revision"] != _sha((_json(original) + "|" + r["observed_at"]).encode())
            or _instant(r["known_at"]) < _instant(r["observed_at"])
            or (r.get("imported_at") and _instant(r["known_at"]) < _instant(r["imported_at"]))
        ):
            return None
        rows.append(r)
        if len(rows) == 20:
            break
    expected = [[g["event_id"], g["start"], g["opponent"], fx.total(g["stats"], k)] for g in rows]
    if expected != log["games"]:
        return None
    base = estimate(((g[0], g[1], g[3]) for g in expected), eid, before=at.isoformat())
    return rows if base and base == log["point"] else None


def _receipt(row, proof, history, as_of, fits):
    from . import cfb_usage_features as fx
    from sports.new_sports import settle

    at = _instant(as_of)
    o, log = row["offer"], row["research_log"]
    if (
        not _eligible(row, at)
        or _instant(row["quote"]["evaluated_at"]) != at
        or settle.identity_problem(o, proof, at=as_of, max_age_s=21600)
        or proof["source"] != "espn"
        or _instant(proof["checked_at"]) != at
        or _instant(proof["source_start"]) != _instant(o["start"])
        or not proof.get("team_id")
        or not proof.get("opponent_id")
        or str(proof["team_id"]) == str(proof["opponent_id"])
        or any(log[key] != proof[key] for key in ("player_id", "event_id"))
    ):
        return None
    samples = _verified_history(history, log, at)
    if not samples:
        return None
    k = o["stat"]
    p = log["point"]["projection"]
    x = fx.design(k, samples, p)
    result = fx.apply(k, p, x, fits[k])
    if not _number(result):
        return None
    inputs = _sha(
        _json([proof, [(r["_revision"], r["known_at"], r.get("imported_at")) for r in samples]]).encode()
    )
    payload = [VERSION_SHA, as_of, result, inputs]
    return payload + [_key(row, payload)]


def attach(pending, as_of, room, end):
    """Spare time and bytes only, after every normal game log has had priority."""
    if not pending or room < 420 or time.monotonic() >= end or not any(enabled(k) for k in MARKETS):
        return 0
    stop = min(end, time.monotonic() + 0.20)
    fits = _read()
    total = 0
    for row, proof, prior in pending[:96]:
        if room < 420 or time.monotonic() >= stop:
            break
        try:
            packet = _receipt(row, proof, prior, as_of, fits)
            if not packet:
                continue
            size = len(_json(packet).encode()) + 32
            if size <= room and time.monotonic() < stop:
                row["research_log"]["cfb_usage"] = packet
                room -= size
                total += 1
        except FAILURES:
            continue
    return total


def display(record, row):
    """Verification only. Never replace the comparison control or write a forecast."""
    try:
        log = row["research_log"]
        version, bound, value, inputs, seal = log["cfb_usage"]
        base = record.get("point_estimate")
        s = record["scout"]
        if (
            not base
            or base != log["point"]
            or base["model"] != "history-p1"
            or record["sport"] != "cfb"
            or record.get("research_only") is not True
            or record.get("slip_ok") is not False
            or record.get("stale")
            or s.get("chance_withheld")
            or s.get("uncalibrated")
            or any(
                s.get(k) is not None
                for k in (
                    "side",
                    "grade",
                    "units",
                    "p_over",
                    "p_under",
                    "p_side",
                    "projection",
                    "forecast_at",
                )
            )
            or record["offer"]["offer_id"] != row["row_id"]
            or record["offer"]["revision"] != row["offer"]["revision"]
            or record["market"]["stat"] != log["stat"]
            or record["market"]["period"] != log["scope"]
            or not _number(value)
            or version != VERSION_SHA
            or not _eligible(row, _instant(bound))
            or seal != _key(row, [version, bound, value, inputs])
        ):
            return
        record["point_estimate"] = dict(
            base,
            model=VERSION,
            projection=value,
            version=version,
            as_of=bound,
            reference=dict(base),
            input_digest=inputs,
        )
    except FAILURES:
        return
