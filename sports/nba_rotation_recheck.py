"""Refresh NBA point estimates during a long gap between forward runs.

Only in the existing background board build. A fresh injury report and an
independent replay of the exact player calculation must reproduce the
sealed point. A changed number/role waits for the next forward pass.
"""
import sqlite3
import time
from contextlib import closing
from datetime import timedelta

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
    except (sqlite3.Error, OSError):
        return 0
    if not fresh or time.monotonic() >= deadline:
        return 0
    for f, point in fresh:
        f["rotation"] = point
        f["projection_mean"] = point["mean"]
    return len(fresh)


def _replay(pending, now, original, deadline):
    from .model import fwd, fwdrec
    news = fwdrec.news_con()
    if news is None:
        return None
    with closing(news):
        _limit(news, deadline)
        checked = fwdrec.report_read_at(news, "nba", now)
        if (not checked or not parse_utc(original) < parse_utc(checked) <= parse_utc(now)
                or (parse_utc(now) - parse_utc(checked)).total_seconds() > MAX_AGE_S):
            return None
        from .model import nba_starters, nmr1
        art = nmr1.load()
        if not art or nmr1.VERSION + ":" + art["sha"] != MODEL or not nmr1.enabled():
            return None
        with closing(fwd.open_history()) as con:
            _limit(con, deadline)
            since = fwdrec._iso(parse_utc(now) - timedelta(days=nmr1.BOX_DAYS))
            boxes = nmr1.Boxes(con, since)
        params = art["params"]
        starters = nba_starters.active(now)
        model = MODEL + ("+" + nba_starters.feed.KIND if starters else "")
        games, players, stats = {}, {}, {}
        fresh = []
        for f, event, context, previous in pending.values():
            if time.monotonic() >= deadline:
                return None
            if model != previous["model"]:
                continue
            try:
                eid, pid, stat = f["event_id"], f["player_id"], f["stat"]
                start = event.start_utc
                if event.event_id != eid or event.league != "nba" or parse_utc(event.known_at) > parse_utc(now):
                    continue
                if context.get("prev_started_utc") and parse_utc(context["prev_started_utc"]) > parse_utc(original):
                    continue
                key = (eid, pid, context["team"], context["opp"], context["home"], context["prev_started_utc"])
                if key not in players:
                    if len(players) >= MAX_PLAYERS:
                        return None
                    u = dict(context, player_id=pid, game_id=eid, start_utc=start)
                    c = nmr1.core(boxes, params, u, now, lambda ids: fwdrec.read_availability(
                        news, "nba", now, eid, start, ids, checked))
                    if not c["ok"] or c["availability"].get("lineup_schedule_mismatch"):
                        players[key] = None
                        continue
                    if starters and "lineup_missing" in c["flags"]:
                        if eid not in games:
                            games[eid] = nba_starters._snapshot(news, eid, start, now)
                        role = nba_starters._role(games[eid], event, u, now, parse_utc(now))
                        av = nba_starters._overlay(c, role) if role else None
                        if av:
                            c = nmr1.core(boxes, params, u, now, lambda ids: av)
                    players[key] = c
                if not players[key]:
                    continue
                if (key, stat) not in stats:
                    result = nmr1.stat_forecast(players[key], params, stat)
                    stats[key, stat] = _point(result, model, now)
                point = stats[key, stat]
                if not point or point != previous:
                    continue
                fresh.append((f, dict(point, at=now, original_at=original, report_at=checked,
                                      control=f["projection_mean"])))
            except (KeyError, TypeError, AttributeError, ValueError, IndexError, OverflowError):
                continue
        return fresh
