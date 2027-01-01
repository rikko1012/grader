"""Head-to-head for the research card: a player's saved past results against tonight's opponent, at tonight's line.

Display only (owner 2026-11-04: the all-sports cards lacked the H2H block of the classic CS2 card). It reads the same newest-first series
the card's history chart uses; nothing is recomputed or graded. Team names match exactly after case and punctuation are dropped, never
loosely: an academy team is not its main team (memory: exact team-name variants, never fuzzy)."""
import math
import os
import re
from datetime import datetime, timezone

LIMIT = 10


def team_key(name):
    return "".join(c for c in str(name or "").casefold() if c.isalnum())


def _meetings(series, opponent, mids=None, oids=None, core=None, ids=None, team_id=None):
    """[(series row, core meeting or None)] newest first: the exact-opponent meetings (team name, as before), plus - CS2 with an HLTV
    roster core (h2h_core, hc-1) - every series in which 3+ of tonight's opponent's current players were on the side he faced, under
    any team name (org switches, his own earlier teams). mids / oids run parallel to series: the HLTV match id of each and the HLTV
    team id he played against. ids / team_id (NBA / NFL, sweep 2026-11-23): ids runs parallel to series with each game's
    opponent team id; a meeting is then the exact team id, as the sports board counts it, never the name."""
    want = team_key(opponent)
    tags = None
    if core:
        import h2h_core
        tags = h2h_core.tag(mids, oids, core)
    out = []
    seen = set()
    for i, s in enumerate(series or []):
        if not isinstance(s, dict) or not _number(s.get("value")):
            continue
        # Only definitive ids identify a duplicate. Doubleheaders can share a date.
        eid = s.get("event_id") or s.get("series_id")
        if eid is not None:
            if str(eid) in seen:
                continue
            seen.add(str(eid))
        if team_id is not None:
            if ids is not None and i < len(ids) and ids[i] == team_id:
                out.append((s, None))
            continue
        t = tags[i] if tags and i < len(tags) else None
        if t or (want and team_key(s.get("opponent")) == want):
            out.append((s, t))
    return out


def h2h(series, opponent, line, limit=LIMIT, mids=None, oids=None, core=None, ids=None, team_id=None):
    """{opponent, n, over, under, push, avg, series} over the newest `limit` meetings, or None without an opponent or a line.
    With a roster core (CS2, h2h_core): roster meetings count too, and each meeting says how it counts: "via" "roster" (3+ of
    tonight's players faced, "faced" names them, "opponent" is the team name then) or "org" (the same team, fewer of tonight's
    players); "core" lists tonight's five."""
    if not team_key(opponent) or not isinstance(line, (int, float)):
        return None
    rows = _meetings(series, opponent, mids, oids, core, ids, team_id)[:limit]
    vals = [s["value"] for s, _ in rows]
    out = {"opponent": opponent, "n": len(rows), "over": sum(v > line for v in vals), "under": sum(v < line for v in vals),
           "push": sum(v == line for v in vals), "avg": round(sum(vals) / len(vals), 1) if vals else None,
           "series": [{"date": s.get("date"), "opponent": s.get("opponent"), "value": s["value"]} for s, _ in rows]}
    if core:
        import h2h_core
        for row, (s, t) in zip(out["series"], rows):
            row.update(via="roster" if t else "org", maps=list(s.get("maps") or []), values=list(s.get("values") or []))
            if t:
                row["faced"] = t["faced"]
        out["core"] = h2h_core.public_core(core)
    return out


# ---- SCOUT_BOARD_H2H (default off, owner on): the board's H2H and Season columns ----
# Display only, from the same newest-first series as L5/L10/L20. Counts at the displayed line; nothing graded or recomputed.
def board_enabled():
    return os.environ.get("SCOUT_BOARD_H2H") == "1"


def _count(vals, line):
    if not vals:
        return None
    return {"over": sum(v > line for v in vals), "under": sum(v < line for v in vals), "push": sum(v == line for v in vals), "n": len(vals)}


def board_h2h(series, opponent, line, limit=LIMIT, mids=None, oids=None, core=None):
    """{over, under, push, n, opponent} of the newest `limit` meetings with tonight's opponent (the card's rule: with a CS2 roster
    core, roster meetings count too), or None."""
    if not team_key(opponent) or not isinstance(line, (int, float)):
        return None
    vals = [s["value"] for s, _ in _meetings(series, opponent, mids, oids, core)][:limit]
    t = _count(vals, line)
    return dict(t, opponent=opponent) if t else None


def board_season(series, line, year=None):
    """{over, under, push, n, season} over this calendar year's results (CS2 and LoL seasons run by calendar year), or None."""
    if not isinstance(line, (int, float)):
        return None
    fixed = year is not None
    year = str(year or datetime.now(timezone.utc).year)
    def of(y):
        return [s["value"] for s in series or [] if str(s.get("date") or "")[:4] == y and isinstance(s.get("value"), (int, float))]
    vals = of(year)
    if not vals and not fixed:
        # New calendar year, nobody has played yet: keep the season that just ended, under its own year, until
        # this player's first result of the new year.  Never mixes two years.
        last = str(int(year) - 1)
        vals, year = of(last), last
    t = _count(vals, line)
    return dict(t, season=year) if t else None


def _number(x):
    return type(x) in (float, int) and math.isfinite(x)


def _maps(slots, period):
    positions = [int(n) for n in re.findall(r"\d+", str(period))]
    if not slots or not positions or not all(isinstance(s, dict) and type(s.get("position")) is int for s in slots):
        return None
    if (min(positions) < 1 or max(positions) > 9
            or sorted(s["position"] for s in slots) != list(range(min(positions),max(positions)+1))):
        return None
    totals = []
    for slot in slots:
        choices = slot.get("choices")
        if not isinstance(choices,list) or not choices or any(
                not isinstance(c,dict) or not _number(c.get("mean")) or not _number(c.get("weight"))
                or not 0 <= c["weight"] <= 1 for c in choices):
            return None
        mass = sum(c["weight"] for c in choices)
        if abs(1-mass) > len(choices)*.0000051:  # each weight rounds to five decimals
            return None
        totals.append(sum(c["weight"]*c["mean"] for c in choices)/mass)
    value = sum(totals)
    return round(value, 2) if _number(value) else None


def enrich(doc):
    """One exact-line matchup comparison across card providers. No policy or receipt writes."""
    # This may run on a cached response after a change of opponent or hold.
    result = {k:v for k,v in doc.items() if k not in ("matchup_estimate", "map_estimate")}
    rec = doc.get("record") or {}
    opponent = (rec.get("player") or {}).get("opponent")
    line = (rec.get("offer") or {}).get("line")
    if (team_key(opponent) in ("", "unknown", "tbd", "tba", "na") or
            not _number(line)):
        result.pop("h2h", None)
        return result
    history = (doc.get("history") or {}).get("series") or []
    hh = doc.get("h2h")
    if hh and (not isinstance(hh, dict) or team_key(hh.get("opponent")) != team_key(opponent)):
        hh = None
        result.pop("h2h", None)
    if not hh and rec.get("sport") in ("soccer", "tennis", "dota"):
        available = [g for g in history if isinstance(g, dict) and g.get("opponent") and
                     isinstance(g.get("value"), (int, float)) and math.isfinite(g["value"])]
        if available:
            # Match only a full Unicode name; avoid joining distinct accented names.
            def exact(name):
                return "".join(ch for ch in str(name).casefold() if ch.isalnum())
            # The feed's other spellings of this very opponent (workspace_expansion.one_spelling, joined by the app's player ids).
            names = {exact(x) for x in (opponent, *((rec.get("player") or {}).get("opponent_names") or ()))}
            available = [dict(g, opponent=opponent) for g in available if exact(g["opponent"]) in names]
            hh = h2h(available, opponent, line)
            if hh and hh["n"]:
                result["h2h"] = hh
    # Separate what-if estimate, using one full recent window as prior.
    # It cannot change a letter, probability, stake or offered side.
    scout = rec.get("scout") or {}
    if scout.get("chance_withheld"):
        return result
    base = scout.get("projection")
    if base is None and rec.get("sport") == "dota":
        base = (rec.get("dota_estimate") or {}).get("projection")
    if base is None:
        base = (rec.get("point_estimate") or {}).get("projection")
    if not _number(base):
        return result
    # Two distinct comparisons against the issued estimate. Map availability
    # must not change the opponent trial, and a K/D ratio cannot be summed.
    market = rec.get("market") or {}
    if rec.get("sport") == "cod" and market.get("stat") in (None,"kills"):
        estimate = _maps(doc.get("map_mix"), market.get("period"))
        if estimate is not None:
            result["map_estimate"] = estimate
    if hh and type(hh.get("n")) is int and 0 < hh["n"] <= LIMIT and _number(hh.get("avg")):
        n = hh["n"]
        if "series" in hh:
            rows = hh["series"]
            if not isinstance(rows, list) or len(rows) != n or not all(
                    isinstance(g, dict) and _number(g.get("value")) for g in rows):
                return result
            total = sum(g["value"] for g in rows)  # avg is rounded for display
        else:
            total = n * hh["avg"]
        from history_point import opponent_mean
        value = opponent_mean(base, total, n)
        if value is not None:
            result["matchup_estimate"] = round(value, 2)
    return result
