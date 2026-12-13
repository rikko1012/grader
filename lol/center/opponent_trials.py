"""Freeze comparisons on the same history already read by the LoL worker."""

import sqlite3
import time
from contextlib import closing
from pathlib import Path

from forecast_feedback import opponents as trial


def _row(made, f, games):
    from .forecast import side_offered
    from .learning import PM_MAIN_LINES

    platform, stat, scope = f["platform"], f["stat"], str(f["scope"])
    period = {"1": "map1", "12": "maps1_2", "123": "maps1_3"}.get(scope)
    if (
        (stat, period) not in trial.ELIGIBLE["lol"]
        or f.get("odds_type") not in PM_MAIN_LINES
        or not all(side_offered(platform, f.get("sides"), s) is True for s in ("over", "under"))
    ):
        return
    event, player, opponent = f["sid"], f["pid"], f["opp_tid"]
    if not f.get("tid") or opponent == f["tid"] or not f.get("fit_sha") or not f.get("model_version"):
        return
    wanted = set(map(int, scope))
    by_series, incomplete = {}, set()
    # The canonical export used by this forecast was already in memory at
    # capture. Without a row timestamp use this observation, never the game date.
    cutoff = trial.ts(made) - 86400
    for g in games:
        sid = g.get("match_key")
        if (
            not sid
            or sid == event
            or g.get("player_id") != player
            or g.get("opponent_id") != opponent
            or not g.get("team_id")
            or g["team_id"] == opponent
            or not g.get("played_at")
        ):
            continue
        index = int(g["game_number"])
        if index not in wanted:
            continue
        played = str(g["played_at"])
        if len(played) == 19:
            played += "Z"  # canonical export is UTC
        bucket = by_series.setdefault(sid, {})
        value = g.get(stat)
        if stat == "kills_assists" and trial.number(g.get("kills")) and trial.number(g.get("assists")):
            value = g["kills"] + g["assists"] if min(g["kills"], g["assists"]) >= 0 else None
        if index in bucket or not trial.number(value) or value < 0 or trial.ts(played) >= cutoff:
            incomplete.add(sid)
        else:
            bucket[index] = (played, value, g["team_id"])
    series = [
        (sid, rows[1][0], made, sum(v[1] for v in rows.values()))
        for sid, rows in by_series.items()
        if sid not in incomplete and set(rows) == wanted and len({v[2] for v in rows.values()}) == 1
    ]
    # fit_sha identifies the lol-1 control. lpf-1 has its own fitted
    # booster. Never put two booster artifacts in one comparison cohort.
    version = f["model_version"] + "@" + str(f["fit_sha"])
    booster = (f.get("inputs") or {}).get("lpf1")
    if booster is not None:
        if not booster.get("artifact") or not booster.get("version"):
            return
        version += "@" + str(booster["version"]) + "@" + str(booster["artifact"])
    elif "lpf-1" in f["model_version"]:
        return
    unit = f"{platform}|{f['market_key']}|{float(f['line'])}"
    return trial.forecast(
        sport="lol",
        platform=platform,
        stat=stat,
        period=period,
        event=event,
        player=player,
        version=version,
        ref=(unit, event, player, stat, "maps_" + "_".join(scope)),
        line=f["line"],
        base=f["lambda"],
        made=made,
        start=f["series_start"],
        meetings=trial.sample(event, opponent, series, made),
    )


def observe(con, history, saved, *, clock=time.time):
    if not trial.on():
        return {}
    row = con.execute("PRAGMA database_list").fetchone()
    if not row or not row[2]:
        return {}
    folder = Path(row[2]).parent
    path = folder / trial.FILE
    if not saved and not path.exists():
        return {}
    until = time.monotonic() + 0.08
    rows, dropped = [], 0
    for at, f in saved:
        if time.monotonic() >= until:
            break
        try:
            p = _row(at, f, history.by_player.get(f["pid"], ()))
            if p:
                rows.append(p)
        except (ValueError, KeyError, OverflowError, TypeError):
            dropped += 1
    # Stream committed outcome versions. Skip old settlements before the
    # first capture. If this transaction fails its cursor stays put.
    previous = None
    if path.exists():
        with closing(sqlite3.connect(path.resolve().as_uri() + "?mode=ro", uri=True, timeout=0.025)) as db:
            if db.execute("SELECT 1 FROM sqlite_master WHERE type='table' AND name='cursors'").fetchone():
                previous = db.execute("SELECT pos FROM cursors WHERE k='lol'").fetchone()
    pos = (
        previous[0]
        if previous
        else (
            0
            if path.exists()
            else con.execute("SELECT COALESCE(MAX(id),0) FROM lol_settlements").fetchone()[0]
        )
    )
    outcomes = []
    for rec in con.execute(
        """SELECT id,unit_key,sid,pid,stat,scope,status,actual,settled_at
            FROM lol_settlements WHERE id>? ORDER BY id LIMIT 128""",
        (pos,),
    ):
        pos, unit, sid, pid, stat, scope, status, value, stamp = rec
        if status not in ("graded", "push"):
            value = None
        try:
            outcomes.append(trial.resolved("lol", (unit, sid, pid, stat, scope), value, stamp))
        except (ValueError, TypeError, OverflowError):
            dropped += 1
    if previous and pos == previous[0] and not rows:
        return {}
    out = trial.write(folder, rows, outcomes, cursor=("lol", pos), clock=clock)
    if dropped:
        out["skipped"] = dropped
    return out
