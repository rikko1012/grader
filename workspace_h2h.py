"""Head-to-head for the research card: a player's saved past results against tonight's opponent, at tonight's line.

Display only (owner 2026-11-04: the all-sports cards lacked the H2H block of the classic CS2 card). It reads the same newest-first series
the card's history chart uses; nothing is recomputed or graded. Team names match exactly after case and punctuation are dropped, never
loosely: an academy team is not its main team (memory: exact team-name variants, never fuzzy)."""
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
    for i, s in enumerate(series or []):
        if not isinstance(s.get("value"), (int, float)):
            continue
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
    year = str(year or datetime.now(timezone.utc).year)
    vals = [s["value"] for s in series or [] if str(s.get("date") or "")[:4] == year and isinstance(s.get("value"), (int, float))]
    t = _count(vals, line)
    return dict(t, season=year) if t else None


def enrich(doc):
    """One exact-line matchup comparison across card providers. No policy or receipt writes."""
    import math
    rec = doc.get("record") or {}
    opponent = (rec.get("player") or {}).get("opponent")
    line = (rec.get("offer") or {}).get("line")
    if (team_key(opponent) in ("", "unknown", "tbd", "tba", "na") or
            not isinstance(line, (float, int)) or not math.isfinite(line)):
        return doc
    history = (doc.get("history") or {}).get("series") or []
    result = dict(doc)
    hh = doc.get("h2h")
    if not hh and rec.get("sport") in ("soccer", "tennis", "dota"):
        available = [g for g in history if isinstance(g, dict) and g.get("opponent") and
                     isinstance(g.get("value"), (int, float)) and math.isfinite(g["value"])]
        if available:
            # Match only a full Unicode name; avoid joining distinct accented names.
            def exact(name):
                return "".join(ch for ch in str(name).casefold() if ch.isalnum())
            available = [g for g in available if exact(g["opponent"]) == exact(opponent)]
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
    if not isinstance(base, (int, float)) or not math.isfinite(base):
        return result
    slots = doc.get("map_mix") or []
    if slots:
        from re import findall
        requested = [int(n) for n in findall(r"\d+", str((rec.get("market") or {}).get("period")))]
        totals = []
        for slot in slots:
            choices = slot["choices"]
            if choices and all("mean" in c for c in choices):
                totals.append(sum(c["weight"]*c["mean"] for c in choices))
        if (requested and len(slots)==len(totals) and sorted(s["position"] for s in slots)
                == list(range(min(requested),max(requested)+1))):
            base = sum(totals)
            result["map_estimate"] = round(base,2)
    if (hh and team_key(hh.get("opponent")) == team_key(opponent) and isinstance(hh.get("n"), int)
            and 0 < hh["n"] <= LIMIT and isinstance(hh.get("avg"), (float, int)) and math.isfinite(hh["avg"])):
        n = hh["n"]
        result["matchup_estimate"] = round((10*base + n*hh["avg"])/(10+n),2)
    return result
