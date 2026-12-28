"""Offline comparison of a captured sm-1 forecast with two exact two-way prices.

Only pregame receipts are inputs. No model fitting, line translation, injury
multipliers, payout assumptions, grade, alert or stake decision lives here.
"""
from __future__ import annotations

from datetime import datetime
import os
import re

from gradecore import book_rules
from .. import capabilities
from .pipeline_runtime import DEFAULT_FRESHNESS_SLO_SEC

EDGE_VERSION = "edge-sig-3"
_ON = ("1", "true", "yes", "on")
_MARKET = {"sport", "event_id", "player_id", "stat", "scope", "line", "start_utc"}
_QUOTE = _MARKET | {"platform", "offer_id", "revision", "variant", "availability", "promotional",
                    "sides", "status", "observed_at", "expires_at", "lock_utc"}
_FORECAST = _MARKET | {"platform", "offer_id", "revision", "variant", "model_version", "forecast_id",
                       "input_asof", "forecast_at", "captured_at", "projection_mean", "p_over", "p_under", "p_push"}
FORBIDDEN_POST_EVENT_KEYS = frozenset({
    "actual_minutes", "actual_snaps", "actual_stat", "actual_value", "actual", "result",
    "final_score", "box_score", "settled_outcome", "outcome", "settled_at",
})


class EdgeLeakError(ValueError):
    """A post-event field was supplied in a pregame record."""


def enabled():
    return os.getenv("SPORTS_EDGE_SIGNALS", "").strip().lower() in _ON


def _require(ok, reason):
    if not ok:
        raise ValueError(reason)


def _number(value):
    return type(value) in (int, float) and -1e100 <= value <= 1e100


def _clock(value):
    try:
        if type(value) is str:
            dt = datetime.fromisoformat(value.replace("Z", "+00:00"))
            if dt.tzinfo:
                return dt.timestamp()
    except (ValueError, OSError, OverflowError):
        pass
    raise ValueError("invalid_clock")


def _fields(row, fields, reason):
    # Closed shapes also reject unknown aliases, nested outcomes and unverified
    # features. No unknown context field can silently affect the comparison.
    if type(row) is dict and FORBIDDEN_POST_EVENT_KEYS.intersection(row):
        raise EdgeLeakError("post_event_input")
    _require(type(row) is dict and row.keys() == fields, reason)


def _id(value):
    return (type(value) is str and 0 < len(value) <= 256 and value.strip() == value
            and value.isprintable() and value.lower() not in ("unknown", "none", "null"))


def american_to_implied(odds):
    """American odds only. Reject decimal prices and missing-value sentinels."""
    _require(_number(odds) and abs(odds) >= 100, "invalid_american_price")
    return -odds / (100 - odds) if odds < 0 else 100 / (100 + odds)


def novig_two_way(over_odds, under_odds):
    po, pu = american_to_implied(over_odds), american_to_implied(under_odds)
    # The paired-price study excludes inverted and high-margin markets.
    _require(1 - 1e-12 <= po + pu <= 1.18, "invalid_two_way_margin")
    p = round(po / (po + pu), 6)
    _require(0 < p < 1, "invalid_two_way_price")
    return {"p_over": p, "p_under": round(1 - p, 6)}


def _empty(reason):
    return dict(edge_version=EDGE_VERSION, available=False, research_only=True,
                reason=reason, why="No experimental comparison.", adjusted_mean=None,
                edge_tags=[], edge_score=None, recommended_tier=None, coin_flip=None,
                autobuild_eligible=False, stake_allowed=False, display_gradable=False,
                comparison=None)


def _check_pregame(context):
    """Reject named leakage even in a nested quote or feature record."""
    pending = [context]
    count = 0
    while pending:
        item = pending.pop()
        count += 1
        if count > 4096:
            raise EdgeLeakError("oversized_context")
        if isinstance(item, dict):
            if FORBIDDEN_POST_EVENT_KEYS.intersection(item):
                raise EdgeLeakError("post_event_input")
            pending.extend(item.values())
        elif isinstance(item, (list, tuple)):
            pending.extend(item)


def _movement(start, end, threshold):
    # A market move requires *both* independently priced books to have
    # moved toward and now favor the same side on an unchanged line.
    _require(type(start) is dict and type(end) is dict and len(start) >= 2 and start.keys() == end.keys()
             and all(_number(p) and 0 < p < 1 for p in (*start.values(), *end.values())),
             "incompatible_market_history")
    diff = [end[k] - start[k] for k in start]
    if min(diff) >= threshold and min(end.values()) > .5:
        return "over", min(diff)
    if max(diff) <= -threshold and max(end.values()) < .5:
        return "under", -max(diff)
    return None, 0.


def stale_steam_edge(dfs_line, sharp_line=None, sharp_p_over=None, sharp_over_odds=None,
                     sharp_under_odds=None, min_prob_edge=.04, *, context=None):
    """Report measured same-line movement in two dated pairs. No payout estimate."""
    result = dict(_empty("missing_quote_history" if enabled() else "disabled"),
                  stale_steam=False, side=None, sharp_p_over=None, line_diff=None, flex_ev_edge=None)
    if not enabled() or context is None:
        return result
    _check_pregame(context)
    try:
        _fields(context, {"as_of","target","references","previous_references"}, "missing_quote_history")
        _require(all(x is None for x in (sharp_line, sharp_p_over, sharp_over_odds, sharp_under_odds)),
                 "unbound_price_conflict")
        _require(_number(min_prob_edge) and 0 < min_prob_edge < 1, "invalid_movement_threshold")
        q = context["target"]
        _fields(q, _QUOTE, "invalid_target")
        at = _clock(context["as_of"])
        _require(_number(dfs_line) and dfs_line % 1 == .5 and q["line"] == dfs_line,
                 "invalid_half_line")
        _require(q["sport"] in ("nba","nfl") and q["scope"] == "full_game"
                 and q["stat"] in capabilities.SUPPORTED[q["sport"]]
                 and all(_id(q[k]) for k in ("event_id","player_id")), "native_market_required")
        market = {k:q[k] for k in _MARKET}
        first = _quote(q, market, at)
        def batch(refs):
            _require(type(refs) is list and len(refs) == 2, "need_two_book_families")
            times = [_quote(r, market, at, reference=True) for r in refs]
            prices = {book_rules.family_of(r["platform"]):
                      novig_two_way(r["over_odds"], r["under_odds"])["p_over"] for r in refs}
            _require(len(prices) == 2 and max(times)-min(times) <= 120, "reference_chronology")
            return times, prices
        prior, start = batch(context["previous_references"])
        now, end = batch(context["references"])
        _require(first <= min(prior) and max(prior) < min(now), "reference_chronology")
        old = {r["platform"]: r for r in context["previous_references"]}
        _require(all(r["platform"] in old and old[r["platform"]]["offer_id"] == r["offer_id"]
                     and old[r["platform"]]["revision"] != r["revision"] for r in context["references"]),
                 "reference_identity_changed")
        side, delta = _movement(start, end, min_prob_edge)
        result.update(available=True, stale_steam=bool(side), side=side, line_diff=0.,
                      reason="two_book_move" if side else "no_common_move", min_change=round(delta, 6),
                      why=(f"Both books moved toward {side.title()} by at least {delta:.1%} at {dfs_line:g}."
                           if side else "No common price move at this line."))
    except ValueError as exc:
        result.update(reason=str(exc))
    return result


def injury_cascade_adjustment(base_mean, teammate_absent_usage=0., teammate_absence_confirmed=False,
                              projected_minutes_delta=0., baseline_minutes=30., *, target=None,
                              injuries=None, as_of=None):
    """Count distinct latest verified outs. A status cannot establish a minutes delta."""
    result = dict(_empty("missing_injury_evidence" if enabled() else "disabled"), applied=False,
                  multiplier=None, delta=None, confirmed_out=None)
    if not enabled() or not target or not injuries:
        return result
    _check_pregame(injuries)
    from . import espn_features
    try:
        at = _clock(as_of)
        _require(at < _clock(target["start_utc"]) and _id(target["team_id"]) and _id(target["player_id"])
                 and _id(target["event_id"]) and type(injuries) is list, "invalid_injury_target")
        for row in injuries:
            _fields(row, {"source","team","event_id","player_id","status","confirmed","observed_at","known_at"},
                    "invalid_injury_fields")
            _require(row["source"] in ("espn","official_lineup","team_pregame_release")
                     and row["event_id"] == target["event_id"] and row["team"] == target["team_id"]
                     and _id(row["player_id"]) and row["player_id"] != target["player_id"]
                     and _id(row["status"]) and type(row["confirmed"]) is bool
                     and _clock(row["observed_at"]) <= _clock(row["known_at"]) <= at, "unverified_injury")
        n = espn_features.extract_nfl_features(target["player_id"], target["team_id"], injuries=injuries,
                forecast_at=as_of, start_at=target["start_utc"])["teammate_absence_confirmed"]
        result.update(available=True, confirmed_out=n, reason="dated_injury_report",
                      why=(f"{n} confirmed teammate absence(s). Usage impact is unmeasured." if n
                           else "No confirmed teammate absence in these reports."))
    except (KeyError, TypeError, ValueError):
        result["reason"] = "unverified_injury"
    return result


def game_script_adjustment(sport, stat, base_mean, spread=None, is_starter=None, is_b2b=None,
                           expected_pace=None, league_avg_pace=None, *, target=None, script=None, as_of=None):
    """Classify dated team-side context. Thresholds label scenarios only."""
    result = dict(_empty("missing_script_evidence" if enabled() else "disabled"),
                  applied=False, multiplier=None, delta=None, notes=[], tags=[])
    if not enabled() or not target or not script:
        return result
    _check_pregame(script)
    try:
        at, start = _clock(as_of), _clock(target["start_utc"])
        _require(sport in ("nba","nfl") and sport == target["sport"] and stat == target["stat"]
                 and _id(target["team_id"]) and _id(target["event_id"]) and type(script) is dict
                 and script.keys() <= {"event_id","team","player_id","source","observed_at","known_at","spread",
                                       "last_start_utc","expected_pace","league_avg_pace"}
                 and _id(target["player_id"]) and script["player_id"] == target["player_id"]
                 and script["team"] == target["team_id"] and script["event_id"] == target["event_id"]
                 and _id(script["source"]) and _clock(script["observed_at"]) <= at < start
                 and ("known_at" not in script or _clock(script["observed_at"]) <= _clock(script["known_at"]) <= at),
                 "invalid_script")
        notes, tags = [], []
        s = script.get("spread")
        if s is not None:
            _require(_number(s), "invalid_spread")
            if sport == "nba" and abs(s) >= 10:
                tags.append("blowout")
                notes.append(f"NBA team spread {s:+g} suggests blowout risk.")
            elif sport == "nfl" and abs(s) >= 7.5:
                tags.append("run_script" if s < 0 else "pass_script")
                notes.append(f"NFL team spread {s:+g} suggests a possible {'run' if s < 0 else 'pass'}-heavy script.")
        if sport == "nba" and "last_start_utc" in script:
            last = _clock(script["last_start_utc"])
            _require(last < _clock(script["observed_at"]), "invalid_previous_start")
            if start - last < 1.6 * 86400:  # same cutoff as snapshots.factors
                tags.append("back_to_back")
                notes.append("Back-to-back schedule.")
        if sport == "nba" and ("expected_pace" in script or "league_avg_pace" in script):
            a,b = script["expected_pace"],script["league_avg_pace"]
            _require(_number(a) and _number(b) and a > 0 and b > 0, "invalid_pace")
            if abs(a/b - 1) >= .02:
                tags.append("pace")
                notes.append(f"Projected pace {a:g} vs league {b:g}.")
        result.update(available=True, reason="dated_script", notes=notes, tags=tags,
                      why=" ".join(notes) or "No script threshold met.")
    except (KeyError, TypeError, ValueError, ArithmeticError):
        result["reason"] = "unverified_script"
    return result


def contextual(target, as_of, context):
    """Private contextual report. No side is selected and no probabilities are changed."""
    if not enabled():
        return _empty("disabled")
    _check_pregame(context)
    _require(type(context) is dict and context.keys() <= {"injuries","script","p_over","p_under","p_push"},
             "unbound_context")
    out = _empty("missing_context")
    tags, why, components = [], [], {}
    if any(k in context for k in ("p_over","p_under","p_push")):
        po, pu, pp = (context.get(k) for k in ("p_over","p_under","p_push"))
        _require(all(_number(p) and 0 <= p <= 1 for p in (po, pu, pp))
                 and abs(po+pu+pp-1) < 1e-6 and po+pu > 0, "invalid_chances")
        out["coin_flip"] = max(po,pu)/(po+pu) <= .53
        why.append("Near-even forecast after pushes." if out["coin_flip"] else "Forecast outside the 47 to 53% band.")
    if context.get("injuries"):
        inj = injury_cascade_adjustment(None, target=target, injuries=context["injuries"], as_of=as_of)
        _require(inj["available"], "unverified_injury")
        components["confirmed_out"] = inj["confirmed_out"]
        if inj["confirmed_out"]:
            tags.append("injury_cascade")
        why.append(inj["why"])
    if context.get("script"):
        script = game_script_adjustment(target["sport"], target["stat"], None,
                                       target=target, script=context["script"], as_of=as_of)
        _require(script["available"], "unverified_script")
        components["script"] = {k:v for k,v in context["script"].items()
                                if k in ("spread","last_start_utc","expected_pace","league_avg_pace")}
        tags.extend(script["tags"])
        why.append(script["why"])
    if why:
        out.update(available=True, reason="pregame_context", why=" ".join(why), edge_tags=tags, components=components)
    return out


def _quote(q, market, at, *, reference=False):
    _fields(q, _QUOTE | ({"over_odds", "under_odds"} if reference else set()), "invalid_quote_fields")
    _require(_number(q["line"]) and all(q[k] == v for k,v in market.items()), "market_mismatch")
    _require(all(_id(q[k]) for k in ("offer_id", "revision", "platform")), "missing_quote_id")
    _require(q["availability"] == "open" and q["status"] == "scheduled" and q["promotional"] is False
             and q["sides"] in (["over","under"], ["under","over"]), "unavailable_quote")
    seen = _clock(q["observed_at"])
    _require(seen <= at < min(_clock(q[k]) for k in ("expires_at", "lock_utc", "start_utc")), "closed_quote")
    platform = q["platform"]
    if reference:
        # Limit the comparison to direct, standard sportsbook receipts with
        # verified DNP and overtime rules. No relay identity inference.
        rule = book_rules.rule(platform, market["sport"]) or {}
        _require(q["variant"] == "main" and platform == book_rules.base_book(platform)
                 and platform not in book_rules.NEVER_A_SOURCE
                 and book_rules.family_of(platform) != book_rules.UNLISTED
                 and rule.get("dnp") == "void" and rule.get("overtime") == "included",
                 "unconfirmed_reference")
    else:
        _require((platform, q["variant"]) in (("prizepicks","standard"), ("underdog","balanced")),
                 "unsupported_offer")
    # Ledger replay limits. Always obey an earlier provider deadline.
    _require(at-seen < min(600, DEFAULT_FRESHNESS_SLO_SEC.get(platform, 600)), "stale_quote")
    return seen


def _compare(sport, stat, line, ctx, base_mean, calibrated_p_best, best_side):
    _fields(ctx, {"as_of", "target", "forecast", "references"}, "missing_pregame_receipts")
    # An optional nba8-1 stat never becomes sm-1 through display capability.
    _require(sport in ("nba", "nfl") and stat in capabilities.SUPPORTED[sport], "native_market_required")
    yards = stat in ("pass_yds", "rush_yds", "rec_yds")
    _require(_number(line) and line % 1 == .5 and (yards or line > 0), "invalid_half_line")
    at = _clock(ctx["as_of"])
    q, f, refs = ctx["target"], ctx["forecast"], ctx["references"]
    _fields(q, _QUOTE, "invalid_target")
    market = dict(sport=sport, stat=stat, line=line, scope="full_game", start_utc=q["start_utc"])
    for k, prefix in (("event_id", "espn"), ("player_id", "player:espn")):
        _require(_id(q[k]) and re.fullmatch(f"{sport}:{prefix}:[1-9][0-9]*", q[k]), "missing_canonical_id")
        market[k] = q[k]
    target_seen = _quote(q, market, at)
    _fields(f, _FORECAST, "missing_incumbent")
    _require(f["model_version"] == "sm-1" and _id(f["forecast_id"])
             and _number(f["line"]) and all(f[k] == q[k] for k in _FORECAST & _QUOTE),
             "incumbent_mismatch")
    captured = _clock(f["captured_at"])
    _require(max(target_seen, _clock(f["input_asof"])) <= _clock(f["forecast_at"]) <= captured <= at,
             "invalid_forecast_chronology")
    mu, po, pu, pp = (f[k] for k in ("projection_mean", "p_over", "p_under", "p_push"))
    _require(_number(mu) and (yards or mu >= 0) and (base_mean is None or _number(base_mean) and base_mean == mu),
             "invalid_incumbent_mean")
    _require(all(_number(p) for p in (po, pu, pp)) and 0 < po < 1 and 0 < pu < 1
             and pp == 0 and abs(po + pu - 1) <= 1e-6
             and (po == pu == .5 or min(po, pu) < .5 < max(po, pu)), "invalid_incumbent_chance")
    if best_side is not None or calibrated_p_best is not None:
        _require(_number(calibrated_p_best) and calibrated_p_best == max(po,pu) and po != pu
                 and best_side == ("over" if po > pu else "under"), "conflicting_direction")
    _require(type(refs) is list and len(refs) == 2, "need_two_book_families")
    seen = [_quote(r, market, at, reference=True) for r in refs]
    _require(captured < min(seen) and abs(seen[0]-seen[1]) <= 120, "reference_chronology")
    families = book_rules.families([r["platform"] for r in refs])
    _require(len(families) == 2, "shared_book_family")
    prices = [novig_two_way(r["over_odds"], r["under_odds"])["p_over"] for r in refs]
    # Preserve disagreement and neutral reads. No signal award in any case.
    relation = ("neutral" if .5 in [po, *prices] else
                "books_disagree" if (prices[0] > .5) != (prices[1] > .5) else
                "incumbent_disagrees" if (po > .5) != (prices[0] > .5) else "same_direction")
    return dict(forecast_id=f["forecast_id"], model_version=f["model_version"], as_of=ctx["as_of"],
                incumbent_over=po, family_over={book_rules.family_of(r["platform"]): p for r,p in zip(refs, prices)},
                relation=relation)


def evaluate_edge(sport, stat, line, base_mean=None, calibrated_p_best=None, best_side=None, context=None):
    """Read a verified incumbent and separately timed reference prices. Keep every veto."""
    if not enabled():
        return _empty("disabled")
    _check_pregame(context)
    if context is None and _number(calibrated_p_best) and .5 <= calibrated_p_best <= 1:
        return dict(_empty("unbound_chance"), coin_flip=calibrated_p_best <= .53)
    try:
        _require(type(context) is dict, "missing_pregame_receipts")
        extra = {"previous_references","injuries","script","team_id"}
        ctx = {k:v for k,v in context.items() if k not in extra}
        comparison = _compare(sport, stat, line, ctx, base_mean, calibrated_p_best, best_side)
        target = dict(ctx["target"], team_id=context.get("team_id"))
        flags = {k:ctx["forecast"][k] for k in ("p_over","p_under","p_push")}
        flags.update({k:context[k] for k in ("injuries","script") if k in context})
        out = contextual(target, ctx["as_of"], flags)
        why = [out["why"], {"books_disagree":"The books disagree.", "incumbent_disagrees":"The books oppose the forecast.",
               "neutral":"A reference or forecast is even.", "same_direction":"The books and forecast agree."}[comparison["relation"]]]
        if "previous_references" in context:
            steam = stale_steam_edge(line, context={k:context[k] for k in (
                "target","references","previous_references","as_of")})
            _require(steam["available"], steam["reason"])
            out["components"]["steam"] = steam
            why.append(steam["why"])
            if steam["stale_steam"] and comparison["relation"] == "same_direction" and not out["coin_flip"]:
                out["edge_tags"].append("stale_steam")
        return dict(out, reason="comparison_only", comparison=comparison, why=" ".join(why))
    except ValueError as exc:
        return _empty(str(exc))
