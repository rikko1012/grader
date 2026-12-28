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

EDGE_VERSION = "edge-sig-2"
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


def stale_steam_edge(dfs_line, sharp_line=None, sharp_p_over=None, sharp_over_odds=None,
                     sharp_under_odds=None, min_prob_edge=None):
    """One undated price cannot prove movement or expected payout."""
    return dict(_empty("missing_quote_history"), stale_steam=False, side=None,
                sharp_p_over=None, line_diff=None, flex_ev_edge=None)


def injury_cascade_adjustment(base_mean, teammate_absent_usage=0., teammate_absence_confirmed=False,
                              projected_minutes_delta=0., baseline_minutes=30.):
    """A flag or usage percentage cannot establish an individual counterfactual."""
    return dict(_empty("unvalidated_injury_effect"), applied=False, multiplier=None, delta=None)


def game_script_adjustment(sport, stat, base_mean, spread=None, is_starter=True, is_b2b=False,
                           expected_pace=None, league_avg_pace=None):
    return dict(_empty("unvalidated_script_effect"), applied=False, multiplier=None, delta=None, notes=[])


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
    """Compare provided pregame snapshots only. Never infer a new directional signal."""
    if not enabled():
        return _empty("disabled")
    try:
        comparison = _compare(sport, stat, line, context, base_mean, calibrated_p_best, best_side)
    except ValueError as exc:
        return _empty(str(exc))
    return dict(_empty("comparison_only"), available=True, comparison=comparison,
                why="Pregame forecast and two independent book families compared for research.")
