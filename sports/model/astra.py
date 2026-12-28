"""Optional worker diagnostics and fail-closed offer checks. Never grants a stake."""
import json
import math
import os
import sqlite3
from contextlib import closing
from datetime import datetime

from . import dispersion, market_bias, pipeline_runtime as runtime


def reporting():
    return runtime.enabled() or dispersion.enabled() or market_bias.enabled()


def flags_key():
    return "".join(str(int(on)) for on in (runtime.enabled(), dispersion.enabled(), market_bias.enabled()))


def price_limit(platform):
    if not runtime.enabled():
        return None
    return runtime.DEFAULT_FRESHNESS_SLO_SEC.get(str(platform).split(":")[0].lower())


def overdue(platform, seen, now):
    if price_limit(platform) is None:
        return False
    try:
        at = now if isinstance(now, datetime) else datetime.fromisoformat(now.replace("Z", "+00:00"))
        if not at.tzinfo:
            return True
    except (TypeError, AttributeError, ValueError, OverflowError):
        return True
    return runtime.evaluate_freshness(platform.split(":")[0], seen, now=at)["stale"]


def _number(x):
    return type(x) in (int, float) and math.isfinite(x)


def _conditional(row):
    po, pu, pp = (row.get(k) for k in ("p_over", "p_under", "p_push"))
    if (not all(_number(x) and 0 <= x <= 1 for x in (po, pu, pp))
            or abs(po + pu + pp - 1) > 1e-5 or po + pu <= 0):
        return None
    return po / (po + pu)


def _scored(lg, r, prob, version):
    side = "over" if prob >= .5 else "under"
    result = r["outcome"]
    return dict(sport=lg, stat=r["stat"], model_version=version,
                calibration_version=r["calibration_version"] or "raw", config_hash=r["artifact_version"],
                stated_chance=max(prob, 1 - prob), side=side, projection=r.get("projection_mean"),
                actual=r.get("actual"), outcome="push" if result == "push" else "win" if side == result else "loss")


def summarize(lg, obj):
    """A bounded recent window from the worker's already materialized ledger.

    Each source forecast is evaluated at the target line, so name it explicitly.
    Never use the target platform as a surrogate for the independent source.
    """
    from .audit_report import build_daily_report
    if obj.get("league") != lg:
        raise ValueError("ledger league mismatch")
    as_of = runtime._parse_iso(obj["as_of"])
    latest = {}
    use_bias, use_disp = market_bias.enabled(), dispersion.enabled()
    for r in obj["rows"]:
        model = r.get("model_version") or ""
        if r.get("league", lg) != lg or r.get("sport", lg) != lg:
            continue
        try:
            forecast = runtime._parse_iso(r.get("forecast_at"))
            settled = runtime._parse_iso(r.get("settled_at"))
        except (ValueError, TypeError, OverflowError):
            continue
        if (r.get("status") != "settled" or r.get("outcome") not in ("over", "under", "push")
                or not r.get("artifact_version") or "calibration_version" not in r
                or not r.get("player_id") or not r.get("event_id") or not r.get("stat")
                or not r.get("platform") or not r.get("forecast_at") or not r.get("settled_at")
                or not forecast < settled <= as_of or model == "mkt-" or not _number(r.get("line"))
                or not (model == "sm-1" or (use_bias and model.startswith("mkt-")))):
            continue
        # Revisions and repeated snapshots must not multiply an outcome.
        key = (model, r["event_id"], r["player_id"], r["stat"], r["line"],
               r["platform"] if model == "sm-1" else None, r.get("rule_version"))
        if key not in latest or forecast > latest[key][0]:
            latest[key] = (forecast, r)
    paired, stats, prices = [], [], []
    for _, r in latest.values():
        prob = _conditional(r)
        if prob is None or not 0 < prob < 1:
            continue
        version = r["model_version"]
        if version.startswith("mkt-"):
            prices.append(dict(source=version[4:], side="over", midpoint=prob, outcome=r["outcome"]))
            continue
        base = _scored(lg, r, prob, version)
        stats.append(base)
        if use_disp and _number(r.get("projection_mean")) and r["projection_mean"] > 0 and 0 <= r["line"] <= 1000:
            try:
                other = _conditional(dispersion.prob_over_under(r["projection_mean"], r["line"], lg, r["stat"]))
            except (ArithmeticError, ValueError):
                continue
            if other is not None and 0 < other < 1:
                paired.extend((base, _scored(lg, r, other, version + "+" + dispersion.DISPERSION_VERSION)))
    result = dict(league=lg, as_of=obj["as_of"], flags=flags_key(), window="recent_settled_forecasts",
                  ledger_rows=len(obj["rows"]), raw_forecasts=len(stats), report=build_daily_report(stats))
    if use_disp:
        result["paired_dispersion"] = build_daily_report(paired)
    if use_bias:
        result["source_bias_at_target_line"] = market_bias.compute_source_bias(prices)
    # No wager was placed in this evaluation. Zero dollars is not a measured return.
    for key in ("report", "paired_dispersion"):
        for block in result.get(key, {}).get("probability_payout", ()):
            for part in (block, *block["by_side"].values()):
                part.pop("units", None)
    return result


def record_ledger(root, lg, obj):
    """One private rolling report per league. Keep failures out of settlement."""
    if not reporting():
        return None
    root.mkdir(parents=True, exist_ok=True)
    with closing(sqlite3.connect(root / "astra.sqlite", timeout=.25)) as db:
        runtime.init_db(db)
        db.execute("CREATE TABLE IF NOT EXISTS report (league TEXT PRIMARY KEY, as_of TEXT, body TEXT)")
        def assemble():
            result = summarize(lg, obj)
            stored = db.execute(
                "INSERT INTO report VALUES (?,?,?) ON CONFLICT(league) DO UPDATE SET "
                "as_of=excluded.as_of,body=excluded.body WHERE excluded.as_of>=report.as_of",
                (lg, runtime._iso(runtime._parse_iso(obj["as_of"])), json.dumps(result, allow_nan=False, separators=(",", ":"))))
            # Only the operational log rolls off. No source or model records are pruned.
            db.execute("DELETE FROM run_ledger WHERE run_id <= (SELECT max(run_id)-512 FROM run_ledger) "
                       "AND status != 'running'")
            return len(obj["rows"]), stored.rowcount
        return runtime.run_stage(db, "results:" + lg, str(os.getpid()), assemble)



def attach_research(lg, row, summary, now, event=None):
    """Carry verified form in the exact quote even when board_view is omitted.

    Never create a probability from a point, or replace a forecast or hold.
    The existing member grade evaluator is the only reader that can add a grade.
    """
    from . import prop_unlock
    if not prop_unlock.unlock_all_on() or not row.get("player_id") or not row.get("event_id"):
        return
    scope = row.get("scope")
    cap = prop_unlock.classify_prop(lg, row.get("stat"), scope=scope)
    if cap["status"] != "unlocked_display":
        return
    from . import universal_projector as up, astra_snapshot
    for q in row.get("quotes", ()):
        if not isinstance(q, dict):
            continue
        q.pop("astra_point", None)
        q.pop("astra_ttl", None)
        try:
            start = event.start_utc if event else q.get("listed_start_utc")
            status = event.status if event else "scheduled"
            if event and event.event_id != row["event_id"]:
                continue
            point = up.verified_point(lg, row, q, summary, now, start, status)
            # This estimate must expire at the shortest known deadline even
            # when the optional provider-wide freshness policy is off.
            until = astra_snapshot._earliest(q, start)
            ttl = int(until - astra_snapshot._at(q["last_seen_at"]))
            if ttl < 1 or astra_snapshot._at(now) >= astra_snapshot._at(q["last_seen_at"]) + ttl:
                continue
        except (AttributeError, KeyError, ValueError, TypeError, ArithmeticError):
            continue
        q.update(astra_point=point, astra_ttl=ttl)
