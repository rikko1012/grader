"""Private League candidate. Verify local export clocks and the actual winner midpoint."""

from __future__ import annotations

import re
import time
from pathlib import Path

from forecast_feedback import moba_exposure as trial
from forecast_feedback import opportunity as op
from forecast_feedback.moba_exposure import (
    Game,
    Index,
    Missing,
    Target,
    count,
    require,
    stamp,
)

from .. import odds, teams

VERSION = trial.version("lol", __file__, odds.__file__, teams.__file__)
ROLES = {"top", "jungle", "mid", "bot", "support"}
PERIODS = {"1": "map1", "12": "maps1_2", "123": "maps1_3"}


def _played(value):
    # The canonical center's start_utc is also exported without a suffix.
    if isinstance(value, str) and len(value) == 19:
        value += "Z"
    return stamp(value)


def _views(record):
    require(
        record["game_key"]
        and record["match_key"]
        and type(record["game_number"]) is int
        and record["game_number"] > 0,
        "missing_game_identity",
    )
    a, b = record["blue_team_id"], record["red_team_id"]
    names = (record["blue_team"], record["red_team"])
    require(a and b and a != b and all(names) and names[0] != names[1], "unknown_clubs")
    require(
        record["winner_basis"] in ("official", "derived_sweep", "derived_last_game")
        and record["winner"] in names,
        "unknown_winner",
    )
    ka, kb = record["blue_kills"], record["red_kills"]
    require(count(ka) and count(kb), "unknown_events")
    t, observed = _played(record["played_at"]), stamp(record["fetched_at"])
    seconds = record["duration_s"]
    require(op.number(seconds) and seconds > 0 and t + seconds <= observed, "invalid_duration_clock")
    won = int(names[0] == record["winner"])
    args = (record["game_key"], record["match_key"], record["game_number"])
    # The canonical team views store kills for and against. Use the
    # opposite team's kills as death opportunities for this title.
    return (
        Game(*args, a, b, t, observed, seconds / 60, won, ka, kb, kb, ka),
        Game(*args, b, a, t, observed, seconds / 60, 1 - won, kb, ka, ka, kb),
    )


def _index(history):
    """Read compact game metadata by the exact keys in the in-memory player/team snapshot."""
    require(history.db.kind == "sqlite", "no_local_history")
    index = Index()
    team_rows = {(g["game_key"], club): g for club, rows in history.by_team.items() for g in rows}
    wanted = {key for key, _ in team_rows}
    wanted.update(g["game_key"] for rows in history.by_player.values() for g in rows)
    ids = sorted(wanted)
    require(len(ids) <= 10000, "history_budget")
    keys = {}
    for start in range(0, len(ids), 250):
        batch = ids[start : start + 250]
        records = history.db.query(
            f"SELECT * FROM lol_games WHERE game_key IN ({','.join('?' for _ in batch)})", batch
        )
        for record in records:
            try:
                for game in _views(record):
                    key = game.gid, game.team
                    keys[key] = game
                    team = team_rows.get(key)
                    if not team:
                        continue
                    if (team["match_key"], team["team_kills"], team["opp_kills"]) != (
                        game.series,
                        game.kills,
                        game.allowed,
                    ):
                        index.issues["different_team_totals"] += 1
                        continue
                    index.teams[game.team].append(game)
            except Missing as exc:
                index.issues[str(exc)] += 1
            except (KeyError, TypeError, ValueError, OverflowError):
                index.issues["unreadable_map"] += 1
    for pid, rows in history.by_player.items():
        for row in rows:
            game = keys.get((row["game_key"], row["team_id"]))
            if not game:
                continue
            try:
                require(
                    pid == row["player_id"]
                    and row.get("role") in ROLES
                    and row["match_key"] == game.series
                    and row["opponent_id"] == game.opponent
                    and row["game_number"] == game.number
                    and row.get("win") == game.won
                    and row["team_kills"] == game.kills
                    and row["opp_kills"] == game.allowed
                    and op.number(row["duration_s"])
                    and row["duration_s"] / 60 == game.minutes
                    and _played(row["played_at"]) == game.started,
                    "different_player_game",
                )
                index.add_player(game, pid, row["role"], row.get("champion"), row)
            except Missing as exc:
                index.issues[str(exc)] += 1
            except (KeyError, TypeError, ValueError, OverflowError):
                index.issues["unreadable_player"] += 1
    return index


def _cache():
    # A cache replacement retains the old immutable list. Do not issue a
    # provider request, wait on an in-flight network read or re-time a quote.
    if not odds._LOCK.acquire(blocking=False):
        return None
    try:
        return odds._EV.get("at"), odds._EV.get("data")
    finally:
        odds._LOCK.release()


def _winner(f, at, clubs, snapshot):
    """Verify orientation, price, series and acquisition against the very same cached read."""
    saved = f["inputs"]["team_win"].get("market") or {}
    require(saved.get("found") is True, "no_winner_quote")
    require(
        saved.get("source") == "polymarket"
        and saved.get("price_source") == "midpoint"
        and saved.get("market_id")
        and saved.get("flags") == []
        and op.number(saved.get("p"))
        and 0 < saved["p"] < 1
        and op.number(saved.get("liquidity"))
        and saved["liquidity"] >= 500,
        "unverified_midpoint",
    )
    seen = stamp(saved.get("retrieved_at"))
    require(0 <= at - seen <= 300 and snapshot is not None, "stale_or_missing_cache")
    when, events = snapshot
    # The market record and native forecast stamp have second precision.
    require(op.number(when) and when <= at and int(when) == seen and events, "different_acquisition")
    require(clubs and all(clubs) and not teams.same_team(*clubs), "missing_teams")
    matches = []
    for event in events:
        if any(event.get(k) for k in ("archived", "closed", "ended", "live")):
            continue
        for market in event.get("markets") or ():
            if market.get("sportsMarketType") != "moneyline":
                continue
            start = odds.when(market.get("gameStartTime"))
            if not start or start.timestamp() != stamp(f["series_start"]):
                continue
            names = odds._jl(market.get("outcomes")) or []
            if len(names) != 2 or not all(isinstance(x, str) and x.strip() for x in names):
                continue
            sides = [[j for j, name in enumerate(names) if teams.same_team(team, name)] for team in clubs]
            if not all(len(side) == 1 for side in sides) or sides[0] == sides[1]:
                continue
            matches.append((event, market, sides[0][0]))
    require(len(matches) == 1, "ambiguous_matchup")
    event, market, side = matches[0]
    require(
        str(market.get("id")) == str(saved["market_id"])
        and market.get("closed") is False
        and market.get("active") is True
        and market.get("acceptingOrders") is True
        and not any(market.get(k) for k in ("archived", "live", "ended")),
        "winner_not_open",
    )
    formats = {
        int(n)
        for s in (event.get("title"), market.get("question"))
        for n in re.findall(r"\bBO\s*([0-9]+)\b", str(s or ""), re.IGNORECASE)
    }
    require(formats == {f["best_of"]}, "different_series_format")
    bid, ask, liq = (odds._num(market.get(k)) for k in ("bestBid", "bestAsk", "liquidityNum"))
    require(
        0 < bid <= ask < 1
        and ask - bid <= 0.10 + 1e-12
        and op.number(liq)
        and liq >= 500
        and round(liq) == saved["liquidity"],
        "crossed_or_thin_quote",
    )
    midpoint = (bid + ask) / 2
    series = 1 - midpoint if side else midpoint
    require(round(series, 3) == saved["p"], "different_price")
    lo, hi = 0.0, 1.0
    for _ in range(42):
        p = (lo + hi) / 2
        q = (
            p
            if f["best_of"] == 1
            else p * p * (3 - 2 * p)
            if f["best_of"] == 3
            else p**3 * (10 - 15 * p + 6 * p * p)
        )
        if q < series:
            lo = p
        else:
            hi = p
    return (lo + hi) / 2, {
        "market_id": str(saved["market_id"]),
        "retrieved_at": saved["retrieved_at"],
        "series": series,
        "bid": bid,
        "ask": ask,
        "side": side,
        "liquidity": liq,
        "teams_digest": op.digest(list(clubs)),
    }


def strength(f, at, clubs, snapshot):
    elo = (f["inputs"].get("team_win") or {}).get("elo")
    require(op.number(elo) and 0 < elo < 1, "no_pregame_elo")
    try:
        p, proof = _winner(f, at, clubs, snapshot)
    except Missing as exc:
        return elo, "elo", {"elo": elo, "omitted": str(exc)}
    except (KeyError, TypeError, ValueError, AttributeError, ArithmeticError):
        return elo, "elo", {"elo": elo, "omitted": "invalid_price_data"}
    return (elo + p) / 2, "elo_midpoint", dict(proof, elo=elo, implied_map=p)


def target(f, at):
    export = stamp((f["inputs"].get("data_version") or {}).get("export_at"))
    require(export <= at, "future_export")
    require(f.get("role") in ROLES, "unconfirmed_role")
    require(type(f.get("best_of")) is int and f["best_of"] in (1, 3, 5), "unverified_format")
    return Target(
        "lol",
        str(f["sid"]),
        str(f["tid"]),
        str(f["opp_tid"]),
        str(f["pid"]),
        f["role"],
        f["stat"],
        str(f["scope"]),
        f["best_of"],
        at,
        export,
    )


def observe(db, history, saved, *, clock=time.time, budget=0.45):
    if not saved or not trial.enabled("lol"):
        return {}
    filename = db.execute("PRAGMA database_list").fetchone()[2]
    if not filename:
        return {}
    index = None
    cache = _cache()

    def build(con, item, now):
        nonlocal index
        made, f = item
        scope = str(f["scope"])
        if scope not in PERIODS:
            return None
        unit = f"{f['platform']}|{f['market_key']}|{float(f['line'])}"
        key = (unit, str(f["sid"]), str(f["pid"]), f["stat"], "maps_" + "_".join(scope))
        pair = trial.lookup(con, "lol", op.digest(["lol", key]), made, now)
        if not pair:
            return None
        row, receipt = pair
        rev = op.digest([f["quote_event_id"], f["quote_observed_at"], f["line"], f["sides"]])
        ident = (
            str(f["sid"]),
            str(f["pid"]),
            f["stat"],
            PERIODS[scope],
            f["platform"],
            f["market_key"],
            rev,
        )
        code = f["model_version"] + "@" + str(f["fit_sha"])
        extra = f["inputs"].get("lpf1")
        if extra is not None:
            code += "@" + str(extra["version"]) + "@" + str(extra["artifact"])
        require(
            ident == tuple(row[k] for k in op.IDENTITY[1:])
            and row["line"] == f["line"]
            and row["baseline"] == f["lambda"]
            and row["version"] == code
            and row["variant"] == f["odds_type"],
            "different_target",
        )
        at = stamp(made)
        quote = db.execute(
            """SELECT e.team,e.opponent,e.observed_at,e.line,s.last_seen
            FROM market_events e JOIN market_state s ON e.platform=s.platform AND e.market_key=s.market_key
            WHERE e.id=? AND e.platform=? AND e.market_key=? AND s.last_event_id=e.id AND s.open=1""",
            (f["quote_event_id"], f["platform"], f["market_key"]),
        ).fetchone()
        require(
            quote
            and stamp(quote[2])
            == stamp(f["quote_observed_at"])
            <= stamp(quote[4])
            == stamp(row["quote_at"])
            and 0 <= at - stamp(quote[4]) <= 900
            and quote[3] == row["line"]
            and stamp(row["start"]) == stamp(f["series_start"]),
            "changed_quote",
        )
        if index is None:
            index = _index(history)
        try:
            source = strength(f, at, quote[:2], cache)
        except Missing:
            source = None
        return trial.comparison(
            row,
            receipt,
            VERSION,
            f,
            lambda: trial.project(index, target(f, at), source),
            source[1] if source else "unavailable",
        )

    result = trial.run(Path(filename).parent, "lol", saved, build, clock=clock, budget=budget)
    if index is not None:
        result["history_exclusions"] = dict(index.issues)
    return result
