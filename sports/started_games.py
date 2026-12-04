"""rs-1204: a game that has STARTED is the team's most recent game (rest / back-to-back), and a player file's next game is
the next game that has NOT started.

Defect (2026-12-04, POR): while POR's 12-04 03:00Z game was in progress, the model's upcoming row for the 12-06 game took
rest_days from the last FINAL game known to the history (12-02) -> 4.0 days; the in-progress game was in neither the
history (not final / not yet known) nor the upcoming rows (already started). True rest: 2 days. At the same time the
player file's next_event (and the factor engine's target game) was the in-progress game, so the card's Overview
"Days since last game" / "Back-to-back" described the game being played, not the card's 12-06 game.

Schedule facts (start times) are known in advance, so counting a started game for rest leaks no result. Training rest
(featurize: consecutive FINAL team games) is the same schedule gap, so the forward value now matches the trained one.

SPORTS_REST_STARTED_1204=0 restores the old behaviour exactly (no started-game rest, next_event = earliest board game).
"""
from __future__ import annotations

import os

VERSION = "rs-1204"
NOT_PLAYED = ("postponed", "cancelled")


def on():
    """SPORTS_REST_STARTED_1204 (default ON = fixed; 0 = previous behaviour exactly)."""
    return os.environ.get("SPORTS_REST_STARTED_1204", "1").strip().lower() not in ("0", "false", "no", "off")


def started(e, now):
    """An event that has started by `now` and counts as a game: ESPN start passed, not postponed / cancelled, not
    preseason (training rest never counts a preseason game)."""
    return bool(getattr(e, "start_utc", None) and e.start_utc <= now
                and (getattr(e, "status", None) or "scheduled") not in NOT_PLAYED
                and getattr(e, "season_type", None) != "preseason")


def last_started_by_team(events, now):
    """{team id: newest start_utc of a started game} over Event records (any iterable)."""
    out = {}
    for e in events:
        if not started(e, now):
            continue
        for t in (e.home_team_id, e.away_team_id):
            if t and (t not in out or e.start_utc > out[t]):
                out[t] = e.start_utc
    return out


def started_before(events, team_id, before, now, skip=()):
    """Newest start_utc of a started game of `team_id` that starts before `before` (event ids in `skip` ignored)."""
    best = None
    for e in events:
        if e.event_id in skip or team_id not in (e.home_team_id, e.away_team_id) or not started(e, now):
            continue
        if e.start_utc < before and (best is None or e.start_utc > best):
            best = e.start_utc
    return best


def next_unstarted(event_ids, events, now):
    """First of `event_ids` (already in start order) whose game has not started; the first one when all have."""
    if not event_ids:
        return None
    if not on():
        return event_ids[0]
    return next((x for x in event_ids if events[x].start_utc and events[x].start_utc > now), event_ids[0])
