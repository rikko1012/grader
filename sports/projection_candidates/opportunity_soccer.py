"""Private soccer workload candidate. No betting/letter functions or market inputs."""
from __future__ import annotations

from collections import Counter

from forecast_feedback import opportunity as op


def opponent(match, player):
    """Exact club keys only. An international transfer is not a same-team rematch."""
    clubs = {p["id"] for p in match.get("participants", []) if p.get("id")}
    team = {p["team_id"] for p in match.get("players", []) if p.get("id") == player and p.get("team_id")}
    if len(clubs) == 2 and len(team) == 1 and team <= clubs:
        return next(iter(team)), next(iter(clubs - team))
    return None


def lineup(facts, before):
    choices = []
    for row in facts.get("context_rows", ()):
        if row.get("label") != "Starting lineup" or not row.get("known_at") or not row.get("source"):
            continue
        stamp = op.ts(row["known_at"])
        if stamp <= before:
            choices.append((stamp, row["value"]))
    if choices:
        last = max(t for t, _ in choices)
        values = {v for t, v in choices if t == last}
        if len(values) == 1:
            return {"Confirmed starter": "start", "Listed substitute": "bench"}.get(values.pop())
    return None


def _paired(stats, minutes, before, event):
    def clean(rows):
        valid = [r for r in rows if r.get("event_id") and r["event_id"] != event
                 and op.number(r.get("value")) and r["value"] >= 0 and r.get("source")
                 and op.ts(r["date"]) < op.ts(r["known_at"]) <= before]
        counts = Counter(r["event_id"] for r in valid)
        return {r["event_id"]: r for r in valid if counts[r["event_id"]] == 1}

    results, workload = clean(stats), clean(minutes)
    out = []
    for key, r in results.items():
        m = workload.get(key)
        if (m and r["date"] == m["date"] and r["source"] == m["source"] and 0 < m["value"] <= 90
                and before - op.ts(m["date"]) <= 365 * 86400):
            out.append((op.ts(r["date"]), key, r["value"], m["value"]))
    return sorted(out, reverse=True)[:20]


def project(f, facts, match, catalog, load, before, *, distribution=None):
    """Conditional on playing. DNPs aren't appearances with zero production.

    Short/long windows are minute regimes, never claimed historical lineups.
    Shrink the rate to the player's long window and the direct rematch to the
    same player's general rate. Do not extrapolate from halves to full games.
    """
    if (f.get("history_scope") != "regulation" or f["scope"] not in ("full_game", "regulation")
            or f.get("extra_time") or f.get("settlement_scope", "regulation") != "regulation"):
        return op.skip("regulation_only")
    if f["stat"] in {"fantasy_score", "fantasy_points", "minutes"} or f.get("component_model"):
        return op.skip("requires_component_inputs")
    player = f["identity"]["player_id"]
    rows = _paired(load(player, f["stat"], "regulation"), load(player, "minutes", "regulation"),
                   before, f["identity"]["event_id"])
    if len(rows) < 3 or sum(x[3] for x in rows) < 90:
        return op.skip("insufficient_matched_minutes", appearances=len(rows))
    status = lineup(facts, before)
    weights = [0.5 ** (i / 6) for i in range(len(rows))]
    w_minutes = sum(x[3] * w for x, w in zip(rows, weights))
    typical = w_minutes / sum(weights)
    # A lineup announcement changes the exposure regime, not the per-minute rate.
    # Only select a regime under affirmative lineup evidence, never infer a start.
    if status:
        same = [(x[3], w) for x, w in zip(rows, weights) if (x[3] >= 45) == (status == "start")]
        if not same:
            return op.skip("lineup_outside_minutes_history", lineup=status, appearances=len(rows))
        expected = (sum(m*w for m, w in same) + .5 * typical) / (sum(w for _, w in same) + .5)
    else:
        expected = typical
    long_rate = sum(x[2] for x in rows) / sum(x[3] for x in rows)
    recent = (sum(x[2] * w for x, w in zip(rows, weights)) + 180 * long_rate) / (w_minutes + 180)
    pair = opponent(match, player)
    rematches = [x for x in rows if pair and opponent(catalog.get(x[1], {}), player) == pair]
    adjusted = recent
    if rematches:
        # One extra half-weight per prior direct matchup, diluted by six games.
        adjusted = (540 * recent + .5 * sum(x[2] for x in rematches)) / (
            540 + .5 * sum(x[3] for x in rematches))
    if distribution is not None:
        regimes = same + [(typical, .5)] if status else [(x[3], w) for x, w in zip(rows, weights)]
        distribution.update(observations=rows, minutes_weights=regimes)
    return op.estimate(adjusted * expected, expected_minutes=round(expected, 3),
                       lineup=status or "unconfirmed", rate90=round(recent * 90, 4),
                       adjusted90=round(adjusted * 90, 4), appearances=len(rows),
                       opponent_matches=len(rematches), minutes=sum(x[3] for x in rows),
                       history_hash=op.digest(rows))
