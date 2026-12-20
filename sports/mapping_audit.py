"""Player - team - game mapping audit (worker / admin only). Checks the canonical store's current offers against the
source records they were resolved with - exact ids only, never fuzzy - and lists every mismatch with counts.

Checks (each: count, by platform, up to 20 examples with record ids):
  player_team_not_in_event   the offer's player's current ESPN team (open membership) is neither team of its event
  team_label_mismatch        the book's own team label (offer.team) names the OTHER team of the event (exact abbr /
                             name match against the event's two ESPN teams only)
  player_unresolved          offer with no canonical player (the book's name did not resolve exactly)
  event_unresolved           offer with no canonical event
  multiple_open_teams        a player on the board with more than one open ESPN membership (a trade not closed)
  start_mismatch             the book's listed start differs from the ESPN start by more than 3 h (listed starts only)

  python -m sports.mapping_audit nba nfl        -> prints and writes <SPORTS_DATA_DIR>/snapshots/<lg>/mapping_audit.json
The admin route GET /api/sports/admin/books serves the stored file (no store query in the request).

svc-1220 (SVC-2 / D3, live 2026-12-20: the scheduler killed every run at its 240 s timeout - recent_ran_s 240.2 / 240.1 /
240.1, no last_ok_at - so a cut-off league kept a stale file and nobody could see it): `--budget-s` (the scheduler passes
BUDGET_S) is a deadline INSIDE the child. When it passes, the league being checked is written with "complete": false, the
offers checked so far and the stage it stopped in; leagues not reached keep their previous file. Leagues run with the
missing / incomplete / oldest file first, so a cut-off league goes first next hour. Every file carries per-stage seconds
("stage_s") so the slow stage is measured, not guessed. The checks, their rules and the offers they read are unchanged;
the slate's per-identity seeks (snapshots._slate_offers' reads) run here so the deadline can stop them between seeks.
"""
from __future__ import annotations

import argparse
import json
import sqlite3
from collections import Counter, defaultdict

from . import flags, store
from .contracts import now_utc, parse_utc

VERSION = "map-audit-1"
START_TOL_H = 3.0
BUDGET_S = 200                      # svc-1220: under the scheduler's 240 s kill (imports + the file write fit in the rest)
TARGETS = ("prizepicks", "underdog")


class Deadline(Exception):
    """svc-1220: the --budget-s deadline passed inside a stage."""


def _newest(con, league, pairs, now, clock):
    """(record id, offer, meta) of each (source, source_key)'s newest non-late revision known at `now` - exactly
    snapshots._slate_offers' per-identity seek (records_current) and decode, in the same sorted order, checking `clock`
    every 50 identities (svc-1220) and decoding 500 at a time."""
    from .snapshots import _decode_current_rows
    pairs = sorted(pairs)
    for i in range(0, len(pairs), 500):
        rows = []
        for j, (source, key) in enumerate(pairs[i:i + 500]):
            if j % 50 == 0:
                clock.check()
            row = con.execute(
                "SELECT record_id, source, source_key, revision, known_at, last_seen_at, last_source_updated_at "
                "FROM records INDEXED BY records_current WHERE kind = 'offer' AND source = ? AND source_key = ? "
                f"AND {store.CURRENT_SQL} AND league = ? AND known_at <= ? ORDER BY revision DESC LIMIT 1",
                (source, key, league, now)).fetchone()
            if row is not None:
                rows.append(row)
        yield from _decode_current_rows(con, rows)


def _open_offers(con, league, events, now, clock=None):
    """(record id, offer) for the CURRENT revision of every open offer whose game has not started or that has no game
    - the former league-wide _iter_latest read the table row of every hot offer revision of the league (2026-11-18:
    240 s timeouts on every run since at least 2026-11-16 while the archive was stalled). Same rule, index reads only:
    candidate identities through records_event (rows of an upcoming game / rows with no game), each identity's newest
    non-late revision through records_current (snapshots._slate_offers' reads, _newest), THEN the event / availability
    filter - so an identity whose newest revision moved away is never resurrected.
    svc-1220: `clock` (a _Clock) is checked between reads (every 50 identity seeks) and raises Deadline once the budget
    is spent. A stage's seconds include the checks of the offers it yields (they run interleaved)."""
    clock = clock or _Clock(None)
    upcoming = {eid for eid, e in events.items() if (e.start_utc or "") > now}
    clock.stage("slate_identities")
    pairs, ids = set(), sorted(upcoming)
    for i in range(0, len(ids), 400):
        clock.check()
        part = ids[i:i + 400]
        pairs.update((r[0], r[1]) for r in con.execute(
            "SELECT DISTINCT source, source_key FROM records INDEXED BY records_event "
            "WHERE kind = 'offer' AND league = ? AND event_id IN (" + ",".join("?" * len(part)) + ")",
            [league, *part]))
    clock.slate_identities = len(pairs)
    clock.stage("slate")
    for rid, o, _m in _newest(con, league, pairs, now, clock):
        if o.availability == "open" and o.event_id in upcoming:
            yield rid, o
    clock.stage("no_game_identities")
    pairs = {(r[0], r[1]) for r in con.execute(
        "SELECT DISTINCT source, source_key FROM records INDEXED BY records_event "
        "WHERE kind = 'offer' AND event_id IS NULL AND league = ?", (league,))}
    clock.pairs = len(pairs)
    clock.stage("no_game_offers")
    for rid, o, _m in _newest(con, league, pairs, now, clock):
        if o.availability == "open" and o.event_id is None:
            yield rid, o


class _Clock:
    """svc-1220: per-stage seconds and the run's deadline (time.monotonic(); None = no deadline)."""

    def __init__(self, deadline, mono=None):
        import time
        self.mono = mono or time.monotonic
        self.deadline = deadline
        self.stages, self.current, self.since = {}, None, self.mono()
        self.pairs = self.slate_identities = None

    def stage(self, name):
        t = self.mono()
        if self.current is not None:
            self.stages[self.current] = round(self.stages.get(self.current, 0.0) + t - self.since, 3)
        self.current, self.since = name, t

    def expired(self):
        return self.deadline is not None and self.mono() >= self.deadline

    def check(self):
        if self.expired():
            raise Deadline(self.current)

    def close(self):
        self.stage(None)
        return dict(self.stages)


def run(con, league, now=None, deadline=None, mono=None):
    """Audit one league and write its file. deadline (time.monotonic() value, svc-1220): when it passes, the file is
    written with "complete": false and what was checked so far."""
    from .snapshots import _latest, snap_root
    now = now or now_utc()
    clock = _Clock(deadline, mono)
    checks = {k: {"count": 0, "by_platform": Counter(), "examples": []} for k in (
        "player_team_not_in_event", "team_label_mismatch", "player_unresolved", "event_unresolved",
        "multiple_open_teams", "start_mismatch")}
    n, stopped = {"checked": 0}, None
    # review fix: clock.check() runs only BETWEEN reads, so one slow statement (the _latest reference reads, the
    # league-wide no-game DISTINCT) could still run into the 240 s kill with no file. With a deadline, SQLite itself is
    # interrupted once it passes (progress handler, checked every 20k VM steps) and that counts as the deadline.
    watch = deadline is not None and hasattr(con, "set_progress_handler")
    if watch:
        con.set_progress_handler(clock.expired, 20000)
    try:
        clock.stage("reference")
        teams = {t.team_id: t for _, t, _ in _latest(con, "team", "league = ?", [league], now)}
        events = {e.event_id: e for _, e, _ in _latest(con, "event", "league = ?", [league], now)}
        clock.check()
        open_teams = defaultdict(set)
        for _, m, _ in _latest(con, "membership", "player_id LIKE ?", [f"{league}:%"], now):
            if m.valid_to is None and m.source == "espn":
                open_teams[m.player_id].add(m.team_id)
        _check(_open_offers(con, league, events, now, clock), events, teams, open_teams, checks, clock, n)
    except Deadline as d:
        stopped = d.args[0] if d.args else clock.current
    except sqlite3.OperationalError as e:
        if not (watch and clock.expired() and "interrupt" in str(e).lower()):
            raise
        stopped = clock.current or "reference"
    finally:
        if watch:
            con.set_progress_handler(None, 0)
    offers_checked = n["checked"]
    stage_s = clock.close()
    for c in checks.values():
        c["by_platform"] = dict(c["by_platform"])
    out = {"version": VERSION, "league": league, "as_of": now, "offers_checked": offers_checked, "checks": checks,
           "total_mismatches": sum(c["count"] for c in checks.values()),
           "complete": stopped is None, "stopped_in": stopped, "stage_s": stage_s, "no_game_identities": clock.pairs,
           "slate_identities": clock.slate_identities}
    p = snap_root() / league / "mapping_audit.json"
    p.parent.mkdir(parents=True, exist_ok=True)
    p.write_text(json.dumps(out, indent=1, default=str), encoding="utf-8")
    return out


def _check(offers, events, teams, open_teams, checks, clock, n):
    """Run every check over `offers` (rules unchanged); n["checked"] counts them, so a Deadline keeps the count."""

    def hit(k, o, rid, **extra):
        c = checks[k]
        c["count"] += 1
        c["by_platform"][o.platform.split(":")[0]] += 1
        if len(c["examples"]) < 20:
            c["examples"].append({"record_id": rid, "platform": o.platform, "player": o.player_name,
                                  "player_id": o.player_id, "event_id": o.event_id, "team": o.team, **extra})

    def names(tid):
        t = teams.get(tid)
        return {x.lower() for x in (t.abbr, t.name) if x} if t else set()

    seen_multi = set()
    for rid, o in offers:
        n["checked"] += 1
        if n["checked"] % 200 == 0:
            clock.check()
        if o.event_id is None:
            hit("event_unresolved", o, rid)
            continue
        ev = events[o.event_id]
        if o.player_id is None:
            hit("player_unresolved", o, rid)
            continue
        cur = open_teams.get(o.player_id, set())
        if len(cur) > 1 and o.player_id not in seen_multi:
            seen_multi.add(o.player_id)
            hit("multiple_open_teams", o, rid, teams=sorted(cur))
        if cur and not (cur & {ev.home_team_id, ev.away_team_id}):
            hit("player_team_not_in_event", o, rid, player_teams=sorted(cur),
                event_teams=[ev.home_team_id, ev.away_team_id])
        if o.team and cur:
            lab = o.team.strip().lower()
            mine = set().union(*(names(t) for t in cur))
            other = names(ev.home_team_id) | names(ev.away_team_id)
            if lab in other and lab not in mine:
                hit("team_label_mismatch", o, rid, player_teams=sorted(cur))
        if o.listed_start_utc and o.listed_time_kind == "start" and ev.start_utc:
            gap = abs((parse_utc(o.listed_start_utc) - parse_utc(ev.start_utc)).total_seconds()) / 3600
            if gap > START_TOL_H:
                hit("start_mismatch", o, rid, listed=o.listed_start_utc, espn=ev.start_utc, gap_h=round(gap, 1))


def order(leagues, root=None):
    """svc-1220: the league with no file first, then the OLDEST as_of (a run the deadline cut writes its file too, so
    its as_of moves on and the other league goes first next run - neither starves). Ties keep the given order."""
    from .snapshots import snap_root
    base = root or snap_root()

    def key(i_lg):
        i, lg = i_lg
        try:
            doc = json.loads((base / lg / "mapping_audit.json").read_text(encoding="utf-8"))
            as_of = str(doc.get("as_of") or "")
        except (OSError, ValueError, AttributeError):
            as_of = ""
        return (as_of, i)
    return [lg for _, lg in sorted(enumerate(leagues), key=key)]


def main(argv=None):
    ap = argparse.ArgumentParser(prog="python -m sports.mapping_audit")
    ap.add_argument("leagues", nargs="*", default=["nba", "nfl"])
    ap.add_argument("--now", default=None)
    ap.add_argument("--budget-s", type=float, default=0.0,
                    help="svc-1220: stop at this many seconds and write what was checked (complete: false); 0 = no limit")
    a = ap.parse_args(argv)
    flags.require("SPORTS_INGEST")
    import time
    deadline = time.monotonic() + a.budget_s if a.budget_s and a.budget_s > 0 else None
    res = {}
    with store.opened(read_only=True) as con:
        for lg in order(a.leagues):
            if deadline is not None and time.monotonic() >= deadline:
                print(f"{lg}: not reached inside the budget (previous file kept; first next run)")
                continue
            res[lg] = run(con, lg, a.now, deadline)
    for lg, r in res.items():
        print(f"{lg}: {r['offers_checked']} open offers checked, {r['total_mismatches']} mismatches"
              + ("" if r["complete"] else f" - INCOMPLETE (budget spent in {r['stopped_in']})")
              + f" stages {r['stage_s']}")
        for k, c in r["checks"].items():
            print(f"  {k:26s} {c['count']:6d}  {c['by_platform']}")
    return res


if __name__ == "__main__":
    main()
