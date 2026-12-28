"""Private soccer workload candidate. No betting/letter functions or market inputs."""
from __future__ import annotations

from collections import Counter
import os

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


LINKED_REGISTERED = "2026-12-14T20:15:06Z"
LINKED_PROTOCOL = "f884545ca12eb6d2f3f369a7f967fc0980050183a710821b8cf6a301e36aac6b"
LINKED_COUNTS = frozenset({"shots", "shots_on_target", "goals", "assists", "saves", "fouls"})


def _espn_event(event, competition):
    parts = str(event).split(":")
    return (bool(competition) and len(parts) == 5 and parts[:3] == ["soccer", "espn", competition]
            and all(p.isascii() and p.isdigit() and int(p) > 0 for p in parts[3:]))


def linked_minutes(f, facts, before):
    """Independent comparison after registration. Keep the add-on away from the published model."""
    if (f.get("sport") != "soccer" or f.get("stat") not in LINKED_COUNTS
            or os.getenv("SCOUT_SOCCER_LINKED_MINUTES", "1") != "1"
            or not f.get("made_at") or not op.ts(LINKED_REGISTERED) <= op.ts(f["made_at"]) <= before):
        return False
    ident = f.get("identity") or {}
    pid = str(ident.get("player_id", ""))
    suffix = pid.removeprefix("soccer:player:espn:")
    return (facts.get("identity") == ident and not facts.get("error")
            and (facts.get("gated_link") or {}).get("complete") is not False
            and pid != suffix and suffix.isascii() and suffix.isdigit() and int(suffix) > 0
            and _espn_event(ident.get("event_id"), ident.get("competition")))


def _cross_feed(a, b, ident):
    # history._history reads exact canonical player, regulation and final played rows
    # in the fixture's competition database. Also reject conflicting explicit tags.
    return (_espn_event(a["event_id"], ident["competition"])
            and a["source"] == "espn" and b["source"] == "fotmob"
            and all(float(x["value"]).is_integer()
                    and x.get("scope", "regulation") == "regulation"
                    and x.get("player_id", ident["player_id"]) == ident["player_id"]
                    and x.get("participation", "played") == "played" and x.get("final", True) is True
                    for x in (a, b)))


def _paired(stats, minutes, before, event, *, linked=None, proof=None):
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
        if (not m or r["date"] != m["date"] or not 0 < m["value"] <= 90
                or before - op.ts(m["date"]) > 365 * 86400):
            continue
        if linked:
            if not _cross_feed(r, m, linked):
                continue
            if proof is not None:
                proof[key] = (r["source"], r["known_at"], m["source"], m["known_at"])
        elif r["source"] != m["source"]:
            continue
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
    linked = linked_minutes(f, facts, before)
    proof = {}
    rows = _paired(load(player, f["stat"], "regulation"), load(player, "minutes", "regulation"),
                   before, f["identity"]["event_id"], linked=f["identity"] if linked else None, proof=proof)
    audit = {}
    if linked:
        audit.update(scope_protocol=LINKED_PROTOCOL, linked_appearances=len(rows),
                     rate_source="espn", minutes_source="fotmob",
                     availability_hash=op.digest([(x[1], proof[x[1]]) for x in rows]))
    if len(rows) < 3 or sum(x[3] for x in rows) < 90:
        return op.skip("insufficient_matched_minutes", appearances=len(rows), **audit)
    status = lineup(facts, before)
    from ..model import soccer_bridge
    if soccer_bridge.enabled():
        # This worker has no frozen fit. Record participation independently
        # of the existing minutes mixture without asserting a fitted price.
        audit["astra"] = soccer_bridge.participation(
            confirmed_starter={"start": True, "bench": False}.get(status))
    weights = [0.5 ** (i / 6) for i in range(len(rows))]
    w_minutes = sum(x[3] * w for x, w in zip(rows, weights))
    typical = w_minutes / sum(weights)
    # A lineup announcement changes the exposure regime, not the per-minute rate.
    # Only select a regime under affirmative lineup evidence, never infer a start.
    if status:
        same = [(x[3], w) for x, w in zip(rows, weights) if (x[3] >= 45) == (status == "start")]
        if not same:
            return op.skip("lineup_outside_minutes_history", lineup=status, appearances=len(rows), **audit)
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
                       history_hash=op.digest(rows), **audit)
