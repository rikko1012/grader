"""Prospective role participation and opponent pressure model for League.

No call to the draft, no late lineup inference and no live projection writes.
All reads come from the canonical pregame history snapshot already in memory.
"""
from collections import Counter
from datetime import datetime, timezone
from pathlib import Path
import time

from forecast_feedback import opportunity as op
from forecast_feedback import tail_probability as tail

VERSION = op.version("lol-role-pressure-1", __file__, op.__file__, tail.__file__)
PERIOD = {"1": "map1", "12": "maps1_2", "123": "maps1_3"}
TARGETS = {"kills", "assists", "deaths", "kills_assists"}


def _prob(p):
    return op.number(p) and 0 < p < 1


def _win(f, made):
    team = f["inputs"].get("team_win") or {}
    elo, market, bo = team.get("elo"), team.get("market") or {}, f["best_of"]
    if not _prob(elo):
        return None, "missing"
    if (market.get("found") and market.get("source") == "polymarket" and market.get("market_id")
            and not market.get("flags") and _prob(market.get("p")) and op.number(market.get("liquidity"))
            and market["liquidity"] > 0 and market.get("retrieved_at") and bo in (1, 3, 5)
            and 0 <= op.ts(made) - op.ts(market["retrieved_at"]) <= 300):
        # The Elo probability refers to one game. Convert series price first.
        lo, hi = 0., 1.
        for _ in range(25):
            p = (lo + hi)/2
            series = p if bo == 1 else p*p*(3-2*p) if bo == 3 else p**3*(10-15*p+6*p*p)
            if series < market["p"]:
                lo = p
            else:
                hi = p
        return (elo + (lo+hi)/2)/2, "elo+prematch"
    return elo, "elo"


def _map_value(g, stat):
    if stat != "kills_assists":
        return g.get(stat)
    if all(op.number(g.get(k)) and g[k] >= 0 for k in ("kills", "assists")):
        return g["kills"] + g["assists"]


def _past(games, sid, day):
    seen = set()
    for g in reversed(games):
        if (not g.get("game_key") or not g.get("match_key") or g["match_key"] == sid or
                not g.get("_day") or g["_day"] > day - 2):
            continue
        if g["game_key"] in seen:
            raise ValueError("duplicate game")
        seen.add(g["game_key"])
        yield g, 2 ** ((g["_day"] - day) / 45)


def _events(history, sid, tid, day, key):
    sample = []
    for g, w in _past(history.by_team.get(tid, ()), sid, day):
        if g["team_id"] == tid and op.number(g.get(key)) and g[key] >= 0:
            sample.append((g["game_key"], g[key], w))
            if len(sample) >= 40:
                break
    if len(sample) < 4:
        return None, sample
    return sum(y*w for _, y, w in sample) / sum(w for _, _, w in sample), sample


def candidate(f, history, made, *, distribution=None):
    stat, scope = f["stat"], str(f["scope"])
    event, own, opp, pid = f["sid"], f["tid"], f["opp_tid"], f["pid"]
    role = f.get("role")
    if not role or str(role).strip().lower() in ("?", "unknown", "sub"):
        return op.skip("role_unknown")
    if not f.get("best_of") or f["best_of"] < len(scope):
        return op.skip("format_missing")
    day = datetime.fromtimestamp(op.ts(made), timezone.utc).date().toordinal()
    won, source = _win(f, made)
    if won is None:
        return op.skip("no_win_input")
    deaths = stat == "deaths"
    key, allowed = ("opp_kills", "team_kills") if deaths else ("team_kills", "opp_kills")
    volume, team = _events(history, event, own, day, key)
    pressure, opponents = _events(history, event, opp, day, allowed)
    if not volume or not pressure:
        return op.skip("short_team_history", team=len(team), opponent=len(opponents))
    rows = []
    for g, w in _past(history.by_player.get(pid, ()), event, day):
        if (g.get("player_id") != pid or g.get("role") != role or not g.get("team_id")
                or not op.number(g.get(key)) or g[key] <= 0 or not g.get("played_at")):
            continue
        value = _map_value(g, stat)
        p = str(g["played_at"])
        if len(p) == 19:
            p += "Z"
        if op.ts(p) >= op.ts(made) - 86400 or not op.number(value) or value < 0:
            continue
        if not deaths and value > g[key]:
            continue
        w *= 1 if g["team_id"] == own else .55
        if g.get("league") and f["inputs"].get("league") and g["league"] != f["inputs"]["league"]:
            w *= .7
        rows.append((g["game_key"], value, g[key], w, g.get("champion"), g.get("win")))
        if len(rows) >= 48:
            break
    if len(rows) < 5:
        return op.skip("short_role_history", role_games=len(rows))

    def share(group, prior, k):
        return (sum(r[1]*r[3] for r in group) + k*prior) / (sum(r[2]*r[3] for r in group) + k)

    overall = share(rows, 0, 0)
    # Weight the player's share in a win or loss by current map strength.
    # Estimate participation, not the probability that a player wins a prop.
    wins = [r for r in rows if r[5] in (True, 1)]
    losses = [r for r in rows if r[5] in (False, 0)]
    strength = won*share(wins, overall, 80) + (1-won)*share(losses, overall, 80)
    champions = Counter(r[4] for r in rows[:12] if r[4])
    comfort = overall
    if sum(champions.values()) >= 5:
        comfort = sum(n * share([r for r in rows if r[4] == name], overall, 80)
                      for name, n in champions.items()) / sum(champions.values())
    participation = .7*strength + .3*comfort
    games = float(len(scope))
    if scope == "123" and f["best_of"] == 3:
        games = 2 + 2 * won * (1-won)
    if distribution is not None:
        distribution.update(counts=[r[1] for r in rows], games=games, scope=scope, bo=f["best_of"])
    value = .5 * (volume + pressure) * participation * games
    return op.estimate(value, role=str(role), role_games=len(rows), champions=len(champions),
                       opportunities=key, team=round(volume, 4), opponent=round(pressure, 4),
                       share=round(participation, 5), games=round(games, 5), map_win=round(won, 5),
                       win_source=source, inputs=op.digest([rows, team, opponents, f["inputs"].get("team_win")]))


def prediction(f, history, made, checked, *, single=False):
    from .forecast import side_offered
    from .learning import PM_MAIN_LINES

    if single:
        from forecast_feedback import esports_single as one
        side = one.league_side(f)
        if not side or not one.enabled("lol"):
            return None
    platform, stat, scope = f["platform"], f["stat"], str(f["scope"])
    if (platform not in ("prizepicks", "underdog") or stat not in TARGETS or scope not in PERIOD
            or f.get("odds_type") not in PM_MAIN_LINES or f.get("market_type") != "single"
            or (not single and not all(side_offered(platform, f["sides"], s) is True for s in ("over", "under")))
            or not all(f.get(k) for k in ("quote_event_id", "quote_observed_at", "sid", "pid", "tid",
                                          "opp_tid", "market_key", "fit_sha", "model_version"))
            or f["tid"] == f["opp_tid"] or not 0 <= op.ts(made)-op.ts(checked) <= 900
            or op.ts(f["quote_observed_at"]) > op.ts(checked)):
        return None
    version = f["model_version"] + "@" + str(f["fit_sha"])
    booster = f["inputs"].get("lpf1")
    if booster is not None:
        if not booster.get("artifact") or not booster.get("version"):
            return None
        version += "@" + str(booster["version"]) + "@" + str(booster["artifact"])
    elif "lpf-1" in f["model_version"]:
        return None
    unit = f"{platform}|{f['market_key']}|{float(f['line'])}"
    ref = (unit, str(f["sid"]), str(f["pid"]), stat, "maps_" + "_".join(scope))
    revision = op.digest([f["quote_event_id"], f["quote_observed_at"], f["line"], f["sides"]])
    params = {}
    row = op.prediction(sport="lol", stat=stat, platform=platform, event=f["sid"], player=f["pid"],
                         period=PERIOD[scope], line=f["line"], offer=f["market_key"], revision=revision,
                         base=f["lambda"], model=version, variant=VERSION+"+"+one.VERSION if single else VERSION,
                         start=f["series_start"],
                         known=made, baseline_at=made, ref=ref, result=candidate(f, history, made, distribution=params),
                         quote=None if single else (f["odds_type"], ("over", "under"), checked))
    if single:
        return one.tag(row, side, checked, f["odds_type"])
    return tail.attach(row, tail.triple(f), "role_map_mixture",
                       lambda: tail.league(target=row["candidate"], line=row["line"], **params))


def observe(con, history, saved, *, clock=time.time, budget=.28, single=False):
    if not op.on("lol"):
        return {}
    path = con.execute("PRAGMA database_list").fetchone()
    if not path or not path[2]:
        return {}
    folder = Path(path[2]).parent
    if single:
        from forecast_feedback import esports_single as one
        saved = [(at, f) for at, f in saved if one.league_side(f)]
        folder = one.journal(folder, "lol", bool(saved))
        if folder is None:
            return {}
    if not saved and not (folder/op.FILE).exists():
        return {}
    before = op.cursor(folder, "lol") if (folder/op.FILE).exists() else con.execute(
        "SELECT COALESCE(MAX(id),0) FROM lol_settlements").fetchone()[0]
    stop = time.monotonic() + budget
    pairs, skipped = [], Counter()
    for idx, (at, f) in enumerate(saved):
        if time.monotonic() >= stop:
            skipped["budget"] += len(saved) - idx
            break
        try:
            current = con.execute("""SELECT last_seen FROM market_state WHERE platform=? AND market_key=?
                AND last_event_id=? AND open=1""", (f["platform"], f["market_key"], f["quote_event_id"])).fetchone()
            row = prediction(f, history, at, current[0], single=single) if current else None
            if row:
                pairs.append(row)
            else:
                skipped["ineligible"] += 1
        except (ValueError, KeyError, OverflowError, TypeError) as exc:
            skipped[type(exc).__name__] += 1
    results = []
    pos = before
    for item in con.execute("""SELECT id,unit_key,sid,pid,stat,scope,status,actual,settled_at
             FROM lol_settlements WHERE id>? ORDER BY id LIMIT 256""", (before,)):
        pos, unit, sid, pid, stat, scope, status, actual, known = item
        ref = (unit, str(sid), str(pid), stat, scope)
        try:
            accepted = status in ("graded", "push")
            results.append(op.resolution("lol", ref, actual if accepted else None, known,
                                         void=status in ("void", "dnp"),
                                         pending=not accepted and status not in ("void", "dnp")))
        except (ValueError, TypeError, OverflowError):
            skipped["invalid_result"] += 1
    if not pairs and pos == before:
        return {"excluded": dict(skipped)} if skipped else {}
    return dict(op.write(folder, pairs, results, cursor=("lol", pos), clock=clock), excluded=dict(skipped))
