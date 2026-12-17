"""League trial adapter. Reconfirm unchanged pregame quotes without rewriting any forecasts."""

from collections import Counter, defaultdict
import json
from pathlib import Path
import time

from lol.center import map_exposure as exposure, role_pressure as first

from . import esports_trial_1217 as plan, moba_matchup as matchup, opportunity as op
from .moba_exposure import Missing, enabled, require, stamp


def _signature(f):
    scope = str(f["scope"])
    require(scope in first.PERIOD and f["stat"] in first.TARGETS and f["odds_type"] in ("standard", "balanced")
            and f["market_type"] == "single", "unsupported_offer")
    model = f["model_version"] + "@" + str(f["fit_sha"])
    booster = f["inputs"].get("lpf1")
    if booster is not None:
        model += "@" + str(booster["version"]) + "@" + str(booster["artifact"])
    return dict(sport="lol", event=str(f["sid"]), player=str(f["pid"]), stat=f["stat"],
                period=first.PERIOD[scope], platform=f["platform"], offer=f["market_key"],
                version=model, candidate_version=matchup.version("lol"))


def _control(con, history, made, f, checked):
    """The state hash alone omits fields such as role, fit artifact and exact calibration."""
    columns = ("quote_event_id", "quote_observed_at", "stat", "scope", "odds_type", "market_type", "line",
               "pid", "sid", "tid", "opp_tid", "best_of", "role", "series_start", "model_version",
               "fit_sha", "lambda", "p_over", "p_under", "p_push", "cal_version", "cal_p_over",
               "cal_p_under", "cal_p_push")
    saved = con.execute(
        """SELECT forecast_at, inputs, sides, """ + ", ".join(columns) + """
           FROM lol_forecasts WHERE platform=? AND market_key=? ORDER BY id DESC LIMIT 1""",
        (f["platform"], f["market_key"]),
    ).fetchone()
    at = stamp(made)
    require(saved and stamp(saved[0]) <= at and (checked or stamp(saved[0]) == at)
            and json.loads(saved[1]).get("lpf1") == f["inputs"].get("lpf1")
            and json.loads(saved[2]) == f["sides"]
            and tuple(saved[3:]) == tuple(f.get(k) for k in columns), "control_changed")
    quote = con.execute(
        """SELECT e.team, e.opponent, e.observed_at, e.line, s.last_seen
        FROM market_events e JOIN market_state s ON e.platform=s.platform AND e.market_key=s.market_key
        WHERE e.id=? AND e.platform=? AND e.market_key=? AND s.last_event_id=e.id AND s.open=1""",
        (f["quote_event_id"], f["platform"], f["market_key"]),
    ).fetchone()
    require(quote and stamp(quote[2]) == stamp(f["quote_observed_at"]) <= stamp(quote[4])
            and quote[3] == f["line"] and 0 <= at - stamp(quote[4]) <= 900, "stale_or_changed_quote")
    seed = first.prediction(f, history, made, quote[4])
    require(seed and op.identity(dict(seed, candidate_version=matchup.version("lol"))) == op.identity(_signature(f)),
            "ineligible_control")
    return seed, quote[:2], saved[0]


def _history(history, targets, stop):
    index = exposure._index(history)
    # Restrict the extra local read to both teams' window in this cycle.
    gids = sorted({g.gid for t in targets for team in (t.team, t.opponent)
                   for g, _ in exposure.trial._sample(index.teams[team], t)})
    require(len(gids) <= 3000, "position_history_budget")
    boxes = {}
    for start in range(0, len(gids), 100):
        require(time.monotonic() < stop, "position_history_budget")
        group = gids[start:start + 100]
        data = history.db.query(
            """SELECT p.player_id, p.team_id, p.role, p.kills, p.deaths, p.assists, p.game_key, g.patch
            FROM lol_player_games p JOIN lol_games g ON p.game_key=g.game_key
            AND p.match_key=g.match_key AND p.game_number=g.game_number AND p.played_at=g.played_at
            AND p.duration_s=g.duration_s WHERE p.game_key IN (""" + ",".join("?" * len(group)) + ")",
            group,
        )
        by_game = defaultdict(list)
        for r in data:
            by_game[r["game_key"]].append(r)
        for gid, people in by_game.items():
            try:
                boxes[gid] = matchup.lineup("lol", people), people[0]["patch"]
            except Missing:
                index.issues["unverified_roles"] += 1
    return index, boxes


def observe(con, history, saved, confirmed, *, clock=time.time, budget=.45):
    if not plan.enabled("lol") or not enabled("lol"):
        return {}
    if not (saved or confirmed):
        return dict(saved=0, reconfirmed=0, excluded={"no_production_forecasts": 1})
    file = con.execute("PRAGMA database_list").fetchone()[2]
    if not file:
        return {}
    stop = time.monotonic() + budget
    folder = Path(file).parent
    cache = exposure._cache()
    work, issues = {}, Counter()
    for checked, entries in ((False, saved), (True, confirmed)):
        for made, f in entries:
            try:
                require(plan.START <= stamp(made) <= clock() < stamp(f["series_start"]), "outside_window")
                sig = _signature(f)
                work.setdefault(op.identity(sig), (sig, made, f, checked))
            except Missing as exc:
                issues[str(exc)] += 1
            except (TypeError, KeyError, ValueError):
                issues["invalid_forecast"] += 1
    seen = op.recorded(folder, [v[0] for v in work.values()])
    ready = []
    for key, (_, made, f, checked) in work.items():
        if key in seen:
            continue
        if time.monotonic() >= stop:
            issues["budget"] += 1
            continue
        try:
            seed, clubs, receipt = _control(con, history, made, f, checked)
            until = stamp(seed["quote_at"]) + 900
            target = exposure.target(f, stamp(made))
            strength = exposure.strength(f, target.at, clubs, cache)
            if strength[1] == "elo_midpoint":
                until = min(until, stamp(strength[2]["retrieved_at"]) + 300)
            require(until > clock() + 2, "expired_price")
            ready.append((seed, f, target, strength, until, dict(reconfirmed=checked, saved_at=receipt)))
        except Missing as exc:
            issues[str(exc)] += 1
        except (TypeError, KeyError, ValueError, ArithmeticError):
            issues["invalid_control"] += 1
    rows = []
    stats = dict(saved=len(saved), reconfirmed=len(confirmed), recorded=len(seen))
    if ready:
        try:
            index, boxes = _history(history, [r[2] for r in ready], stop)
            stats["history_exclusions"] = dict(index.issues)
        except Missing as exc:
            issues[str(exc)] += len(ready)
            return dict(**stats, excluded=dict(issues))
        for j, (seed, f, target, strength, until, facts) in enumerate(ready):
            if time.monotonic() >= stop:
                issues["budget"] += len(ready) - j
                break
            try:
                data = matchup.row(seed, f, lambda: matchup.project(index, target, boxes, strength=strength), facts)
                data["quote_until"] = op.iso(until)
                rows.append(data)
            except Missing as exc:
                issues[str(exc)] += 1
            except (TypeError, KeyError, ValueError, ArithmeticError):
                issues["invalid_input"] += 1
    return dict(op.write(folder, rows, budget=.12, clock=clock), **stats, excluded=dict(issues))
