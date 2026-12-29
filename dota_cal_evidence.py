"""Read an owner's Dota calibration snapshot as it stood *before* a forecast.

The export is an upper bound on when these results were known. It is not a
source settlement timestamp. No fallback to a scheduled start plus a lag,
no look, no rating, no live reads. Use an archived snapshot as a whole:
never backdate an updated score to a preceding snapshot.
"""
import math
from collections import Counter

from gradecore import dota_release as rel, dota_settlement


def _identity(r):
    return (*rel.prop_key(r), str(r["offer_id"]), str(r["revision"]), float(r["line"]),
            rel.ts(r["start_at"]), tuple(sorted(r["offered_sides"])))


def _result_key(r):
    return str(r["series_id"]), str(r["dltv_player_id"]), r["stat"], r["scope"]


def receipt_index(rows):
    """Keep only two times per forecast identity, never all live poll times.

    An independent journal observation must match the original revision.
    The forecast's own mirrored listing cannot establish availability.
    """
    reads, results = {}, Counter()
    for r in rows:
        try:
            if r.get("kind") == "result":
                results[_result_key(r)] += 1
            elif r.get("kind") == "forecast" and r.get("source") == "forecasts.db":
                key = _identity(r)
                lock = min(rel.ts(r["start_at"]), rel.ts(r["series_start_at"]))
                if key in reads and reads[key][0] != lock:
                    reads[key][0] = None  # conflicting series clock
                else:
                    reads[key] = [lock, None, None]
        except (KeyError, TypeError, ValueError, OverflowError):
            continue
    if reads:
        for r in rows:
            if (r.get("kind") != "observation" or r.get("source") != "lines.db"
                    or r.get("variant") != "standard" or not r.get("revision") or not r.get("offer_id")):
                continue
            try:
                pair = reads.get(_identity(r))
                if not pair or not pair[0]:
                    continue
                t = rel.ts(r["observed_at"])
                if t < pair[0]:
                    if pair[1] is None or t < pair[1]:
                        pair[1] = t
                    if pair[2] is None or t > pair[2]:
                        pair[2] = t
            except (KeyError, TypeError, ValueError, OverflowError):
                continue
    return reads, results


def receipt(x, index):
    """Keep the original identities and clocks. Do not manufacture missing values."""
    fields = ("source", "offer_id", "revision", "artifact_id", "offer_observed_at",
              "series_start_at", "inputs_ok", "identity_tier", "graded_by")
    out = {k: x[k] for k in fields if x.get(k) is not None}
    reads, results = index
    try:
        if results[_result_key(x)] != 1:
            return out
        lock, first, final = reads.get(_identity(x), (None, None, None))
        if (lock and first and first <= rel.ts(x["made_at"]) and final
                and final >= rel.ts(x["start_at"]) - rel.WITHDRAWN_WINDOW):
            out.update(first_listing_at=first.isoformat(), final_listing_at=final.isoformat())
    except (KeyError, TypeError, ValueError, OverflowError):
        pass
    return out


def _valid(x, known):
    r = x["receipt"]
    if (r["source"] != "forecasts.db" or r["inputs_ok"] is not True
            or not all(r[k] for k in ("revision", "offer_id", "artifact_id"))
            or not all(x[k] for k in ("forecast_id", "event_id", "player_id", "series_id", "dltv_player_id"))
            or str(x["series_id"]) != x["match_key"]
            or sorted(x["offered_sides"]) != ["over", "under"]
            or x["pooled"] is not True or x["listing"] != "listed" or x["state"] != "observed"
            or x["status"] not in ("win", "loss")):
        return False
    if x["platform"] == "underdog" and r.get("graded_by") != dota_settlement.UD_GRADED_BY_BASELINE:
        return False
    made, start = rel.ts(x["made_at"]), rel.ts(x["start_at"])
    actual_start = rel.ts(r["series_start_at"])
    if not (rel.ts(r["first_listing_at"]) <= rel.ts(r["offer_observed_at"]) <= made
            <= start - rel.SELECT_BEFORE and made < actual_start < known
            and start - rel.WITHDRAWN_WINDOW <= rel.ts(r["final_listing_at"]) < min(start, actual_start)):
        return False
    if not all(type(x[k]) in (int, float) and math.isfinite(x[k])
               for k in ("p", "p_over", "p_under", "p_push", "actual", "line")):
        return False
    po, pu, push = x["p_over"], x["p_under"], x["p_push"]
    return (min(po, pu, push) >= 0 and po + pu > 0 and abs(po + pu + push - 1.) <= 1e-6
            and abs(x["p"] - x["p_" + x["side"]] / (po + pu)) <= 1e-6
            and x["actual"] != x["line"]
            and (x["status"] == "win") == ((x["actual"] > x["line"]) == (x["side"] == "over")))


def cohort_digest(at, model, cohort):
    """Bind the exact observation time, identities and results against accidental edits."""
    return rel.body_digest({"generated_at": at, "model": model, "legs": cohort["legs"],
                            "truncated": cohort["truncated"]})


def observed_before(doc, *, before, model, platform, stat, scope, side):
    """Return exact, two-sided, decided research outcomes. No assertion of entry eligibility."""
    try:
        if (not isinstance(doc, dict) or doc.get("state", "ok") != "ok"
                or doc.get("schema") != "dota-cal-legs-1" or not model or not stat or not scope
                or rel._is_a1(model)  # separate amendment, not scored by these pooled receipts
                or platform not in ("prizepicks", "underdog") or side not in ("over", "under")):
            return []
        cohort = doc["cohorts"][model]
        known = rel.ts(doc["generated_at"])
        if (cohort["truncated"] is not False or not known < rel.ts(before)
                or not isinstance(cohort["legs"], list)
                or cohort["receipt_digest"] != cohort_digest(doc["generated_at"], model, cohort)):
            return []
        result, seen = [], set()
        for x in cohort["legs"]:
            if (x["cohort"], x["model_version"], x["platform"], x["stat"], x["scope"], x["side"]) != (
                    model, model, platform, stat, scope, side) or not x.get("receipt"):
                continue
            try:
                if not _valid(x, known):
                    continue
            except (AttributeError, KeyError, TypeError, ValueError, OverflowError):
                continue
            key = _result_key(x)
            if key in seen:
                return []  # ambiguous duplicate within the same app and scope
            seen.add(key)
            result.append(dict(x, known_by=doc["generated_at"]))
        return result
    except (AttributeError, KeyError, TypeError, ValueError, OverflowError):
        return []
