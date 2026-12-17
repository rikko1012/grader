"""Later NBA/NFL stat observations for the private, sealed forecast comparisons.

Each observation describes one player/stat/game, across all of that game's
prices and lines. First receipts are immutable. Reading through a UTC cutoff
uses what this job had really seen then, never the latest unconditionally.
"""
import json
from datetime import datetime
from functools import lru_cache

SCHEMA = """
CREATE TABLE IF NOT EXISTS fwd_stat_observations (
    seq INTEGER PRIMARY KEY, sport TEXT NOT NULL, event TEXT NOT NULL, player TEXT NOT NULL,
    stat TEXT NOT NULL, seen TEXT NOT NULL, payload TEXT NOT NULL);
CREATE INDEX IF NOT EXISTS fwd_observation_identity ON fwd_stat_observations
    (sport, event, player, stat, seq);
CREATE TRIGGER IF NOT EXISTS fwd_observation_no_update BEFORE UPDATE ON fwd_stat_observations
    BEGIN SELECT RAISE(ABORT,'result observations are append-only'); END;
CREATE TRIGGER IF NOT EXISTS fwd_observation_no_delete BEFORE DELETE ON fwd_stat_observations
    BEGIN SELECT RAISE(ABORT,'result observations are append-only'); END;
"""


def epoch(iso):
    dt = datetime.fromisoformat(iso.replace("Z", "+00:00"))
    if dt.tzinfo is None:
        raise ValueError("missing result timezone")
    return dt.timestamp()


def identity(r):
    key = tuple(r[k] for k in ("sport", "event", "player", "stat"))
    if (key[0] not in ("nba", "nfl") or r["period"] != "full_game"
            or not all(type(v) is str and v for v in key)):
        raise ValueError("wrong result family")
    return key


def ceiling(con):
    if not con.execute("SELECT 1 FROM sqlite_master WHERE type='table' "
                       "AND name='fwd_stat_observations'").fetchone():
        return 0
    return con.execute("SELECT coalesce(max(seq),0) FROM fwd_stat_observations").fetchone()[0]


def review(con, *, before=None, through=None):
    """One frozen view per read. through keeps later pages on the same snapshot."""
    limit = ceiling(con) if through is None else min(through, ceiling(con))
    if not limit:
        return lambda r, received: (r, received)
    cutoff = epoch(before) if before else float("inf")

    @lru_cache(maxsize=256)
    def latest(key):
        for seq, seen, raw in con.execute(
            "SELECT seq,seen,payload FROM fwd_stat_observations WHERE sport=? AND event=? "
            "AND player=? AND stat=? AND seq<=? ORDER BY seq DESC", (*key, limit)
        ):
            if epoch(seen) < cutoff:
                return seq, seen, json.loads(raw)
        return None

    def select(r, received):
        if not r.get("result_sources") or r.get("timing_unresolved") is not False:
            return r, received
        observation = latest(identity(r))
        if not observation:
            return r, received
        seq, seen, v = observation
        if epoch(seen) < epoch(received) or epoch(v["available"]) < epoch(r["available"]):
            return r, received
        if v["result_sources"] == r["result_sources"]:
            return r, received
        return dict(r, **v, correction_seq=seq, first_settled_at=received), seen

    return select
