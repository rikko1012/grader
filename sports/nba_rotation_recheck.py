"""Refresh NBA point estimates during a long gap between forward runs.

Only in the existing background board build. Replay must reproduce the
sealed point. A newly confirmed starter can then use the forward model's
existing lineup input. The original receipt and chance remain unchanged.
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
    try:
        fresh = _replay(pending, now, original, deadline)
    except (sqlite3.Error, OSError, KeyError, ValueError, TypeError, OverflowError):
        return 0
    if not fresh or time.monotonic() >= deadline:
        return 0
    for f, point in fresh:
        f["rotation"] = point
        f["projection_mean"] = point["mean"]
    return len(fresh)


def _replay(pending, now, original, deadline):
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
        checked = fwdrec.report_read_at(news, "nba", now)
        if (not checked or not 0 <= (cutoff - parse_utc(checked)).total_seconds() <= MAX_AGE_S
                or (expired and parse_utc(checked) <= issued)):
            return None
        from .model import nba_starters, nmr1
        starters = nba_starters.active(now)
        games = {}
        if not expired:
            if not starters or not update:
                return None
            # Cheap exit before reading any history when the league
            # hasn't published a more recent five for the eligible games.
            for f, event, _, _ in pending.values():
                eid = f["event_id"]
                if eid not in games:
                    if time.monotonic() >= deadline:
                        return None
                    try:
                        games[eid] = nba_starters._snapshot(news, eid, event.start_utc, now)
                    except (KeyError, TypeError, IndexError, ValueError, OverflowError):
                        games[eid] = None
            if not any(game and parse_utc(game["observed_at"]) > issued for game in games.values()):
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

        for f, event, context, previous in pending.values():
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
                    if len(players) >= MAX_PLAYERS:
                        return None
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
                elif point != previous:
                    continue
                control = f["projection_mean"] if expired else f["rotation"]["control"]
                fresh.append((f, dict(point, at=now, original_at=original, report_at=checked, control=control)))
            except (KeyError, TypeError, AttributeError, ValueError, IndexError, OverflowError):
                continue
        return fresh
