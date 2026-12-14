"""nry-1: rushing yards conditional on the rvs-2 carries forecast.

Only player, matchup, injury and team-volume information from the carry path.
Separate quarterbacks vs backfield roles, never substitute zero for missing
rushing yards, and never reuse the carries distribution as a yardage PMF.
"""
from __future__ import annotations

import hashlib
import math
import os
from datetime import timedelta
from pathlib import Path

from .fwdrec import _dt, _iso, _ts


VERSION = "nry-1@" + hashlib.sha256(Path(__file__).read_bytes().replace(b"\r\n", b"\n")).hexdigest()[:14]


def enabled():
    return os.getenv("SPORTS_SHADOW_NRY1", "1") == "1"


def _role(pos):
    if pos in ("RB", "FB"):
        return "back"
    if pos == "QB":
        return "qb"
    return None


def _count(x):
    return type(x) in (int, float) and math.isfinite(x)


def attach(bx, hcon, since):
    """Optional history supplement. One read, only when rushing lines exist."""
    rows = hcon.execute("""SELECT p.game_id,p.team,p.player_id,p.carries,p.rush_yds FROM nfl_pg p
        JOIN games g ON g.game_id=p.game_id WHERE g.league='nfl' AND g.status='final'
        AND g.start_utc>=? AND p.carries>0 AND p.rush_yds IS NOT NULL""", (since,))
    idx = {}
    for game, team, player, carries, yards in rows:
        key = (game, team, player)
        if key in idx:
            idx[key] = None    # duplicates, including contradictory revisions
        elif _count(yards) and _count(carries):
            idx[key] = (carries, yards)
    for players in bx.players.values():
        for p in players:
            values = idx.get((p["game_id"], p["team"], p["player_id"]))
            if values and values[0] == p.get("carries"):
                p["rush_yards_observed"] = values[1]


def _usable(p, role):
    return (_role(p.get("pos")) == role and _count(p.get("carries")) and p["carries"] > 0
            and _count(p.get("rush_yards_observed"))
            and (role != "qb" or p.get("pass_att", 0) >= 10))


def _prior(bx, team, opponent, role, lock, cutoff):
    """Dated league and opponent efficiencies. Disjoint from the player's team."""
    if not hasattr(bx, "_yardage"):
        bx._yardage = {}
    key = (team, opponent, role, lock, cutoff)
    if key in bx._yardage:
        return bx._yardage[key]
    n, yards, faced, conceded, games, newest = 0, 0., 0, 0., [], None
    for club in bx.team:
        if club == team:
            continue
        for g in bx.prior(club, lock, cutoff, 20, 400):
            obs = [p for p in bx.players.get((g["game_id"], club), ()) if _usable(p, role)]
            if not obs:
                continue
            newest = max(newest or g["start"], g["start"], key=_ts)
            count = sum(p["carries"] for p in obs)
            value = sum(p["rush_yards_observed"] for p in obs)
            if g["opp"] == opponent:
                games.append((g["ts"], count, value))
            elif club != opponent:
                n += count
                yards += value
    games.sort(reverse=True)
    for _, count, value in games[:8]:
        faced += count
        conceded += value
    result = (n, yards, faced, conceded, newest)
    bx._yardage[key] = result
    return result


def with_yards(bx, event, at, carry):
    if not carry.get("ok"):
        return carry
    lock, cutoff = _ts(event["start_utc"]), _ts(at)
    team, opp = event["team"], event["opp"]
    own = bx.own(event["player_id"], lock, cutoff)
    role = _role(own[-1]["pos"]) if own else None

    def hold(reason):
        return {**carry, "ok": False, "reason": reason, "components": {"carries": carry.get("components")}}

    if not role or not team or not opp or team == opp:
        return hold("unverified_rushing_role")
    own = [p for p in own if p["team"] == team and _usable(p, role)]
    n = sum(p["carries"] for p in own)
    if len(own) < 2 or n < 8:
        return hold("insufficient_rushing_exposure")
    league_n, league_y, faced, opp_y, newest = _prior(bx, team, opp, role, lock, cutoff)
    if league_n < 60:
        return hold("insufficient_position_baseline")
    # The inference prior is generated from earlier final boxes at each issue.
    # Opponent adjustment is attenuated when few same-role attempts are known.
    league = league_y / league_n
    defense = (opp_y + 100 * league) / (faced + 100)
    player = (sum(p["rush_yards_observed"] for p in own) + 32 * league) / (n + 32)
    ypc = player + .5 * (defense - league)
    value = carry["mean"] * ypc
    stamp = _iso(_dt(max([newest, *[p["start"] for p in own]], key=_ts)) + timedelta(hours=6))
    if _ts(stamp) > cutoff or not all(math.isfinite(v) for v in (league, defense, player, value)):
        return hold("rushing_inputs_unusable")
    return dict(ok=True, mean=float(value), model_mean=float(value), point_only=True,
                flags=carry["flags"] + ([] if faced else ["defense_prior_only"]),
                availability_observed_at=carry.get("availability_observed_at"),
                box_known_at=max(stamp, carry["box_known_at"], key=_ts),
                components=dict(carry_mean=carry["mean"], carry_components=carry["components"],
                                yards_per_carry=ypc, role=role, attempts=n, games=len(own),
                                league_ypc=league, league_attempts=league_n, player_ypc=player,
                                opponent_ypc=defense, opponent_faced=faced, version=VERSION))
