"""Preserve a verified scheduled-state observation before it can roll away.

The canonical ledger updates last_seen_at on repeat reads. A later, conflicting
scheduled poll must not erase proof already observed between a forecast seal
and the first live state. Only a witness recorded *before* start can help.
"""
from datetime import datetime, timezone
import os

SCHEMA = """CREATE TABLE IF NOT EXISTS fwd_pregame_clock(
 event TEXT NOT NULL, start TEXT NOT NULL, slot INTEGER NOT NULL,
 rid TEXT NOT NULL, observed TEXT NOT NULL, seen TEXT NOT NULL, saved TEXT NOT NULL,
 PRIMARY KEY(event,start,slot)) WITHOUT ROWID"""
LIMIT = 64
SLOT = 5 * 60
HORIZON = 12 * 3600


def on():
    return os.getenv("SPORTS_FORWARD_CLOCK_WITNESS", "1") == "1"


def _t(s):
    d = datetime.fromisoformat(s.replace("Z","+00:00"))
    if d.tzinfo is None:
        raise ValueError("clock zone missing")
    return d.timestamp()


def _candidate(history, league, start, now):
    if not 0 < _t(start) - _t(now) <= HORIZON or not history:
        return
    if any(ev is None or ev.status != "scheduled" or ev.start_utc != start or ev.league != league
           or ev.start_source != "espn" or m["late"] for m, ev in history):
        return
    meta, _ = history[-1]
    seen = meta.get("last_seen_at") or meta["observed_at"]
    observed = meta["observed_at"]
    if not _t(observed) <= _t(seen) <= _t(now) or _t(meta["known_at"]) > _t(now):
        return
    if _t(start) - _t(seen) > HORIZON:
        return
    return int(_t(seen)//SLOT), meta["record_id"], observed, seen, now


def capture(recorder, events, now=None):
    """One pre-existing ESPN read per five minutes at most, no external call."""
    if not on() or recorder.PREFIX not in ("nmr1","rvs2") or recorder.con.in_transaction:
        return
    # This checkpoint precedes issuing and sealing any forecasts. Observe
    # the clock here, independently of the two receipt timestamps.
    if now is None:
        now = datetime.now(timezone.utc).isoformat().replace("+00:00", "Z")
    from .. import store
    league = recorder.SPORT
    pending = []
    slate = []
    for key, ev in events.items():
        if (ev.league == league and ev.status == "scheduled" and ev.event_id == key
                and 0 < _t(ev.start_utc) - _t(now) <= HORIZON):
            slate.append((ev.start_utc, key))
    for start, key in sorted(slate)[:LIMIT]:
        item = _candidate(store.revisions(recorder.scon, "event", "espn", key), league, start, now)
        if item:
            pending.append((key, start, *item))
    if pending:
        with recorder.con:
            recorder.con.execute(SCHEMA)
            recorder.con.executemany("INSERT OR IGNORE INTO fwd_pregame_clock VALUES(?,?,?,?,?,?,?)",pending)


def recover(scon, con, event, facts):
    """Use only a separately preserved, strictly earlier observation.

    Require the original ESPN revision and the exact schedule to remain in
    the canonical ledger. Preserve a conflicting sighting in the evidence.
    No historical result, schedule or forecast is edited or re-dated.
    """
    if not on() or facts.get("status") != "final":
        return facts
    ns = facts.get("not_started")
    live = (facts.get("first_live") or {}).get("observed_at")
    start = facts.get("start_utc")
    if (not ns or not live or not start or _t(ns["seen_at"]) < _t(live)
            or not con.execute("SELECT 1 FROM sqlite_master WHERE type='table' AND name='fwd_pregame_clock'").fetchone()):
        return facts
    reads = con.execute("SELECT rid,observed,seen,saved FROM fwd_pregame_clock "
                        "WHERE event=? AND start=? ORDER BY slot DESC LIMIT 145", (event,start)).fetchall()
    if not reads:
        return facts
    from .. import store
    history = store.revisions(scon, "event", "espn", event)
    if any(ev is None or ev.event_id != event or ev.start_utc != start
           or ev.start_source != "espn" or ev.status not in ("scheduled","in_progress","final")
           for _,ev in history):
        return facts
    candidates = {m["record_id"]:m for m,e in history if e.status=="scheduled" and not m["late"]}
    for rid, observed, seen, saved in reads:
        m = candidates.get(rid)
        if (m and m["observed_at"] == observed and _t(m["known_at"]) <= _t(saved)
                and _t(observed) <= _t(seen) <= _t(m["last_seen_at"] or m["observed_at"])
                and _t(seen) <= _t(saved) < min(_t(live), _t(start)) and _t(start)-_t(seen) <= HORIZON):
            source = dict(seen_at=seen, record_id=rid, observed_at=observed,
                          status="scheduled", start_utc=start, checkpoint_at=saved,
                          conflicting_last_seen_at=ns["seen_at"])
            return dict(facts, not_started=source)
    return facts
