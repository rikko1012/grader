"""Historical combo and same-game diagnostics only. No forecast or selection.

A game contributes one complete, dated box score known before the research
cutoff. Reapply the specified thresholds to the common observations. These
counts do not say which lines were offered or what a future entry will pay.
"""
from __future__ import annotations

from collections import Counter
from datetime import datetime, timezone
from itertools import combinations
import os
import statistics

CORR_VERSION = "historical-alignment-1"
COMBO_COMPONENTS = {
    ("nba", "pra"): ("points", "rebounds", "assists"),
    ("nba", "pr"): ("points", "rebounds"),
    ("nba", "pa"): ("points", "assists"),
    ("nba", "ra"): ("rebounds", "assists"),
    ("nba", "stocks"): ("steals", "blocks"),
    ("nfl", "rush_rec_yds"): ("rush_yds", "rec_yds"),
    ("nfl", "pass_rush_yds"): ("pass_yds", "rush_yds"),
}
# Restrict the arithmetic to explicitly supported integer outcomes.
_STATS = {
    "nba": {"points", "rebounds", "assists", "steals", "blocks", "threes", "turnovers"},
    "nfl": {"pass_att", "pass_cmp", "pass_td", "pass_int", "pass_yds", "rush_att",
            "rush_yds", "rec_yds", "rec", "targets"},
    "cs2": {"kills", "hs"},
}
_PERIODS = {"nba": {"full_game"}, "nfl": {"full_game"}, "cs2": {"map1", "maps12", "maps13"}}


def enabled():
    return os.environ.get("SPORTS_CORRELATION_ENGINE", "").strip().lower() in {"1", "true", "yes", "on"}


def _result(reason, **fields):
    return dict(correlation_version=CORR_VERSION, available=reason is None, reason=reason,
                research_only=True, display_gradable=False, autobuild_eligible=False, stake_allowed=False,
                projection_mean=None, p_over=None, p_under=None, p_push=None,
                p_independent=None, p_correlated=None, lift_pct=None, has_negative_trap=None,
                **fields)


def _time(value):
    try:
        if isinstance(value, str):
            value = datetime.fromisoformat(value)
        if isinstance(value, datetime) and value.utcoffset() is not None:
            return value.astimezone(timezone.utc)
    except (ValueError, OverflowError):
        pass
    return None


def _id(value):
    return isinstance(value, str) and value and value.strip() == value


def _valid_leg(leg):
    if not isinstance(leg, dict) or not all(_id(leg.get(k)) for k in (
            "event_id", "sport", "period", "player_id", "team_id", "stat")):
        return False
    sp, stat, line = leg["sport"], leg["stat"], leg.get("line")
    return (leg["period"] in _PERIODS.get(sp, ())
            and (stat in _STATS[sp] or (sp, stat) in COMBO_COMPONENTS)
            and type(line) in (float, int) and -1e6 < line < 1e6 and (2 * line) % 1 == 0
            and _time(leg.get("start_utc")) is not None)


def _values(game, legs, components):
    """Extract all requested outcomes from one final. Never splice partial records."""
    players = game.get("players")
    if not isinstance(players, list):
        return None
    by_player = {}
    for p in players:
        if not isinstance(p, dict) or not _id(p.get("player_id")) or p["player_id"] in by_player:
            return None
        by_player[p["player_id"]] = p
    values = []
    for leg in legs:
        p = by_player.get(leg["player_id"])
        if not p or p.get("played") is not True or p.get("team_id") != leg["team_id"]:
            return None
        stats = p.get("stats")
        if not isinstance(stats, dict):
            return None
        names = COMBO_COMPONENTS.get((leg["sport"], leg["stat"]), (leg["stat"],))
        parts = tuple(stats.get(k) for k in names)
        if any(type(v) is not int or abs(v) >= 1_000_000 or (v < 0 and not k.endswith("_yds"))
               for k, v in zip(names, parts)):
            return None
        if components:
            return parts
        values.append(sum(parts))
    return tuple(values)


def _align(legs, observations, as_of, *, components=False):
    """Return a refusal or a complete-case matrix, one row per historical event."""
    cutoff = _time(as_of)
    if not cutoff or not all(_valid_leg(l) for l in legs):
        return _result("missing_identity_scope_or_clock"), None
    first = legs[0]
    start = _time(first["start_utc"])
    if start <= cutoff:
        return _result("target_not_pregame"), None
    if (any(any(l[k] != first[k] for k in ("sport", "period", "event_id"))
            or _time(l["start_utc"]) != start for l in legs)
            or len({l["player_id"] for l in legs}) != len(legs)
            or len({l["team_id"] for l in legs}) > 2):
        return _result("incompatible_targets"), None
    if not isinstance(observations, (list, tuple)) or not observations:
        return _result("missing_dated_observations"), None

    games, conflicts = {}, set()
    for g in observations:
        if (not isinstance(g, dict) or g.get("sport") != first["sport"]
                or g.get("period") != first["period"] or not _id(g.get("event_id"))
                or g["event_id"] == first["event_id"]):
            continue
        observed = _time(g.get("observed_at"))
        if observed is None or observed >= cutoff:
            continue  # An update unknown at the cutoff cannot affect inclusion.
        event = g["event_id"]
        began, ended = _time(g.get("start_utc")), _time(g.get("final_at"))
        if (g.get("status") != "final" or not _id(g.get("source"))
                or not began or not ended or not began < ended <= observed):
            conflicts.add(event)
            continue
        values = _values(g, legs, components)
        signature = (began, ended, values)
        if values is None or games.setdefault(event, signature) != signature:
            conflicts.add(event)

    rows = [(key, *games[key]) for key in sorted(games) if key not in conflicts]
    # Two IDs for a player's same scheduled instant cannot be counted as two games.
    starts = Counter(row[1] for row in rows)
    rows = [r for r in rows if starts[r[1]] == 1]
    evidence = dict(n_games=len(rows), event_ids=[r[0] for r in rows], as_of=cutoff.isoformat())
    if len(rows) < 2:
        return _result("fewer_than_two_complete_games", **evidence), None
    return _result(None, **evidence), [row[-1] for row in rows]


def combo_joint_projection(sport, combo_stat, component_means, line, component_vars=None,
                           *, target=None, observations=None, as_of=None):
    """Legacy call shape. Component guesses cannot supply empirical covariance.

    Return sample variances, observed mean, and historical counts on this line.
    No distribution is fitted. The forecast fields always remain empty.
    """
    if not enabled():
        return _result("disabled")
    if (not _valid_leg(target) or target["sport"] != sport or target["stat"] != combo_stat
            or type(line) not in (int, float) or target["line"] != line
            or (sport, combo_stat) not in COMBO_COMPONENTS):
        return _result("missing_or_mismatched_combo_target")
    result, rows = _align([target], observations, as_of, components=True)
    if rows is None:
        return result
    totals = [sum(row) for row in rows]
    columns = list(zip(*rows))
    parts = COMBO_COMPONENTS[sport, combo_stat]
    result.update(sport=sport, stat=combo_stat, components=list(parts), line=line,
                  observed_mean=statistics.mean(totals),
                  independent_variance=sum(statistics.variance(col) for col in columns),
                  joint_variance=statistics.variance(totals),
                  covariance=[dict(a=parts[i], b=parts[j], value=statistics.covariance(columns[i], columns[j]))
                              for i, j in combinations(range(len(parts)), 2)],
                  counts=dict(over=sum(t > line for t in totals), under=sum(t < line for t in totals),
                              push=totals.count(line)))
    return result


def correlated_slip_prob(legs, *, observations=None, as_of=None):
    """Count historical co-occurrences for a single game, never price a slip.

    Every joint count uses the very same games, including pushes in the
    denominator. Pairwise phi is descriptive and uses only decided pairs.
    """
    if not enabled():
        return _result("disabled")
    if (not isinstance(legs, (tuple, list)) or not 2 <= len(legs) <= 6
            or not all(isinstance(l, dict) and l.get("side") in ("over", "under") for l in legs)):
        return _result("invalid_legs")
    result, rows = _align(legs, observations, as_of)
    if rows is None:
        return result

    def outcome(value, leg):
        if value == leg["line"]:
            return None
        return int((value > leg["line"]) == (leg["side"] == "over"))

    outcomes = [tuple(outcome(v, l) for v, l in zip(row, legs)) for row in rows]
    pairs = []
    for i, j in combinations(range(len(legs)), 2):
        decided = [(r[i], r[j]) for r in outcomes if r[i] is not None and r[j] is not None]
        a, b = [v[0] for v in decided], [v[1] for v in decided]
        phi = statistics.correlation(a, b) if len(set(a)) == len(set(b)) == 2 else None
        pairs.append(dict(leg_a=i, leg_b=j, decided=len(decided),
                          both_hit=sum(x*y for x, y in decided), phi=phi))
    all_hits = sum(all(row) for row in outcomes)
    result.update(all_hit_games=all_hits, games_with_push=sum(None in r for r in outcomes),
                  observed_all_hit_fraction=all_hits / len(rows),
                  leg_hits=[col.count(1) for col in zip(*outcomes)], pair_correlations=pairs)
    return result


def lookup_pair_correlation(leg_a, leg_b, *, observations=None, as_of=None):
    """Historical binary phi, or None when it cannot be estimated."""
    study = correlated_slip_prob([leg_a, leg_b], observations=observations, as_of=as_of)
    return study["pair_correlations"][0]["phi"] if study["available"] else None
