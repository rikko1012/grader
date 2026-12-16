"""Refresh NBA point estimates during a long gap between forward runs.

Only in the existing background board build. Replay must reproduce the
sealed point. A newly confirmed starter can then use the forward model's
existing lineup input. A verified substitution can withdraw the old
starter overlay. The original receipt and chance remain unchanged.
"""
import os
import sqlite3
import time
from contextlib import closing
from datetime import timedelta
from functools import lru_cache

from .contracts import parse_utc
from .nba_rotation import MAX_AGE_S, MODEL, _point

BUDGET_S = 3.0
MAX_PLAYERS = 460


def _limit(con, deadline):
    con.execute("PRAGMA busy_timeout=100")
    con.execute("PRAGMA cache_size=-2048")
    con.set_progress_handler(lambda: time.monotonic() >= deadline, 10000)


def renew(pending, now, original):
    from .snapshots import _rss_mb

    deadline = time.monotonic() + BUDGET_S
    memory = _rss_mb()
    if BUDGET_S <= 0 or memory is None or memory > 390:
        return 0
    withdrawn = []
    try:
        fresh = _replay(pending, now, original, deadline, withdrawn)
    except (sqlite3.Error, OSError, KeyError, ValueError, TypeError, OverflowError):
        fresh = None
    if time.monotonic() >= deadline:
        return 0
    changed = 0
    for f in withdrawn:
        f["projection_mean"] = f.pop("rotation")["control"]
        changed -= 1
    for f, point in fresh or ():
        changed += int("rotation" not in f)
        f["rotation"] = point
        f["projection_mean"] = point["mean"]
    return changed


def _replaced(prior, current, event, f, context, original, now, wall):
    """Require two complete official fives and an identified incoming player.

    Absence on its own says nothing about participation or availability.
    """
    from . import identity, nba_swaps
    from .model import nba_starters

    if not prior or not current or parse_utc(current["observed_at"]) <= parse_utc(original):
        return False
    if any(type(s["status"]) is not int or s.get("withdrawn") for s in (prior, current)):
        return False
    u = dict(context, player_id=f["player_id"], game_id=f["event_id"], start_utc=event.start_utc)
    side = "home" if u["home"] else "away"
    players = current[side].get("starters") or []
    if len(players) != 5 or not nba_starters._role(prior, event, u, original, parse_utc(original)):
        return False
    old = prior[side]["starters"]
    if any(type(p[k]) is not str for p in (*players, *old) for k in ("espn", "nba")):
        return False
    # Use the same transfer, source-time and identity rules as the pregame
    # publisher. The existing role reader also validates all five players'
    # positions, clocks, event and opponent at the time of this board build.
    if (side, u["player_id"]) not in nba_swaps._removed(prior, current):
        return False
    incoming = next(p for p in players if not any(p["espn"] == q["espn"] for q in old))
    target = dict(u, player_id=identity.player_id("nba", incoming["espn"]))
    return bool(nba_starters._role(current, event, target, now, wall))


def _seen_apart(point):
    """The point without the time its starter was read. bugfix-1216: past MAX_AGE_S the first sighting has aged out, so the same five
    are always a later sighting; with that clock in the comparison no confirmed starter was ever renewed and the projection fell
    back to the pre-lineup number until the next forward run. Superseded starters are already in `blocked`."""
    return {k: v for k, v in point.items() if k != "starter_at"}


def _replay(pending, now, original, deadline, withdrawn):
    from .model import fwd, fwdrec
    cutoff, issued = parse_utc(now), parse_utc(original)
    expired = (cutoff - issued).total_seconds() > MAX_AGE_S
    update = os.environ.get("SPORTS_NBA_ROTATION_STARTERS", "1") == "1"
    news = fwdrec.news_con()
    if news is None:
        return None
    with closing(news):
        _limit(news, deadline)
        news.execute("BEGIN")
        from .model import nba_starters, nmr1
        starters = nba_starters.active(now)
        games, blocked, checked_players = {}, set(), set()
        replay = expired
        if starters and update and nmr1.enabled():
            prior, replaced = {}, {}
            for fid, (f, event, context, point) in pending.items():
                if time.monotonic() >= deadline:
                    return None
                eid = f["event_id"]
                try:
                    if eid not in games:
                        games[eid] = None  # Read even a malformed observation only once.
                        games[eid] = nba_starters._snapshot(news, eid, event.start_utc, now)
                    if not games[eid] or parse_utc(games[eid]["observed_at"]) <= issued:
                        continue
                    if point["role"] == "recent":
                        replay = True
                        continue
                    if point["role"] != "starter" or point["model"] != MODEL + "+" + nba_starters.feed.KIND:
                        continue
                    if eid not in prior:
                        prior[eid] = None
                        prior[eid] = nba_starters._snapshot(news, eid, event.start_utc, original)
                    key = (eid, f["player_id"], context["team"], context["opp"], context["home"], context["prev_started_utc"])
                    if key not in replaced:
                        if len(checked_players) >= MAX_PLAYERS:
                            return None
                        checked_players.add(key)
                        replaced[key] = _replaced(prior[eid], games[eid], event, f, context,
                                                  original, now, parse_utc(fwdrec._now()))
                    if replaced[key]:
                        blocked.add(fid)
                        if not expired:
                            withdrawn.append(f)
                except (KeyError, TypeError, AttributeError, IndexError, ValueError, OverflowError):
                    continue
        if not replay:
            return None
        checked = fwdrec.report_read_at(news, "nba", now)
        if (not checked or not 0 <= (cutoff - parse_utc(checked)).total_seconds() <= MAX_AGE_S
                or (expired and parse_utc(checked) <= issued)):
            return None
        art = nmr1.load()
        if not art or nmr1.VERSION + ":" + art["sha"] != MODEL or not nmr1.enabled():
            return None
        with closing(fwd.open_history()) as con:
            _limit(con, deadline)
            con.execute("BEGIN")
            since = fwdrec._iso(cutoff - timedelta(days=nmr1.BOX_DAYS))
            boxes = nmr1.Boxes(con, since)
        params = art["params"]
        model = MODEL + ("+" + nba_starters.feed.KIND if starters else "")
        players, stats = {}, {}
        fresh = []

        @lru_cache(maxsize=64)
        def availability(eid, start, ids):
            # Roster reads are identical for teammates in this pinned
            # transaction. Include the whole roster and never cache across builds.
            return fwdrec.read_availability(news, "nba", now, eid, start, ids, checked)

        for fid, (f, event, context, previous) in pending.items():
            if fid in blocked or (not expired and previous["role"] != "recent"):
                continue
            if time.monotonic() >= deadline:
                return None
            if model != previous["model"]:
                continue
            try:
                eid, pid, stat = f["event_id"], f["player_id"], f["stat"]
                start = event.start_utc
                if event.event_id != eid or event.league != "nba" or parse_utc(event.known_at) > cutoff:
                    continue
                if not expired and not games.get(eid):
                    continue
                if context.get("prev_started_utc") and parse_utc(context["prev_started_utc"]) > issued:
                    continue
                key = (eid, pid, context["team"], context["opp"], context["home"], context["prev_started_utc"])
                if key not in players:
                    if key not in checked_players and len(checked_players) >= MAX_PLAYERS:
                        return None
                    checked_players.add(key)
                    u = dict(context, player_id=pid, game_id=eid, start_utc=start)
                    c = nmr1.core(boxes, params, u, now, lambda ids: availability(eid, start, tuple(sorted(ids))))
                    if not c["ok"] or c["availability"].get("lineup_schedule_mismatch"):
                        players[key] = None
                        continue
                    prior, confirmed = c, None
                    if starters and "lineup_missing" in c["flags"]:
                        if eid not in games:
                            games[eid] = nba_starters._snapshot(news, eid, start, now)
                        role = nba_starters._role(games[eid], event, u, now, parse_utc(fwdrec._now()))
                        av = nba_starters._overlay(c, role) if role else None
                        if av:
                            c = nmr1.core(boxes, params, u, now, lambda ids: av)
                            confirmed = role["observed_at"]
                    players[key] = (prior, c, confirmed)
                if not players[key]:
                    continue
                prior, c, confirmed = players[key]
                advance = (update and confirmed and previous["role"] == "recent"
                           and issued < parse_utc(confirmed) <= cutoff)
                if not expired and not advance:
                    continue
                if (key, stat) not in stats:
                    point = _point(nmr1.stat_forecast(c, params, stat), model, now)
                    old = point if prior is c else _point(nmr1.stat_forecast(prior, params, stat), model, now)
                    stats[key, stat] = old, point
                old, point = stats[key, stat]
                if not point:
                    continue
                if advance:
                    # All other inputs must still reproduce the sealed
                    # value, including minutes, availability and role.
                    if old != previous or point["role"] != "starter":
                        continue
                    point = dict(point, starter_at=confirmed)
                elif _seen_apart(point) != _seen_apart(previous):
                    continue
                control = f["projection_mean"] if expired else f["rotation"]["control"]
                fresh.append((f, dict(point, at=now, original_at=original, report_at=checked, control=control)))
            except (KeyError, TypeError, AttributeError, ValueError, IndexError, OverflowError):
                continue
        return fresh
