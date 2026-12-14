"""Resolve fresh scheduled events against just the athletes on a pregame slate.

Read-only control for prospective comparisons. Preserve revision and trade
semantics. Never resolve an ambiguous team or event by cursor order.
"""

from collections import defaultdict

from forecast_feedback import opportunity as op
from .. import listed, listed_research as research, store


def _rosters(scon, league, at, pids):
    cut = listed.iso(int(at))
    if pids is None:
        yield from store._latest_rows(
            scon, "membership", "player_id LIKE ?", [league + ":%"], cut, 20000, stream=True
        )
        return
    ids = sorted({f"{league}:player:espn:{pid}" for pid in pids if str(pid).isdigit()})
    # The player ID forms part of the immutable membership key. Reduce the
    # index walk before grouping, but keep *all* revisions for these players.
    if "membership" in store.archived_kinds(scon):
        raise ValueError("membership archive unsupported")
    for i in range(0, len(ids), 400):
        batch = ids[i : i + 400]
        q = f"""SELECT r.* FROM (
            SELECT rid, MAX(revision) FROM records INDEXED BY records_player
            WHERE kind='membership' AND {store.CURRENT_SQL} AND source='espn'
            AND player_id IN ({",".join("?" for _ in batch)}) AND known_at <= ?
            GROUP BY +source, source_key
        ) z CROSS JOIN records r WHERE z.rid=r.rid AND r.kind='membership'"""
        yield from scon.execute(q, [*batch, cut])


def current(scon, league, at, pids=None, stage=None):
    if league not in ("nfl", "nba"):
        raise ValueError("unsupported slate")
    cut = listed.iso(int(at))
    if stage:
        stage("teams")
    names = {}
    for r in store._latest_rows(scon, "team", "league = ?", [league], cut, 1000):
        t = store._rec(r)
        names[t.team_id] = research.team(league, t.abbr)
    if stage:
        stage("membership")
    clubs = defaultdict(set)
    for r in _rosters(scon, league, at, pids):
        m = store._rec(r)
        if m.source == "espn" and m.valid_to is None and op.ts(m.valid_from) <= at:
            clubs[m.player_id].add(m.team_id)
    membership = {p: names.get(next(iter(c))) for p, c in clubs.items() if len(c) == 1}
    if stage:
        stage("schedule")
    events = defaultdict(set)
    # The same revision already has the receipt timestamps. Do not request
    # metadata again for every game or decode unrelated non-ESPN payloads.
    for r in store._latest_rows(
        scon, "event", "league = ? AND event_id GLOB ?", [league, league + ":espn:*"], cut, 4097, stream=True
    ):
        seen = r["last_seen_at"] or r["observed_at"]
        if not seen or not 0 <= at - op.ts(seen) < 24 * 3600:
            continue
        e = store._rec(r)
        if (
            e.status != "scheduled"
            or e.league != league
            or not e.event_id.startswith(league + ":espn:")
            or not e.event_id.rsplit(":", 1)[-1].isdigit()
            or not e.start_utc
            or not at + 5 < op.ts(e.start_utc) < at + 8 * 86400
        ):
            continue
        a, b = names.get(e.home_team_id), names.get(e.away_team_id)
        if a and b and a != b:
            events[op.ts(e.start_utc), frozenset((a, b))].add(e.event_id)
    return membership, events
