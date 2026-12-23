"""Fewer page visits and cheaper decoding for the NBA / NFL board build (sports/snapshots.py) and its slate read
(sports/slate_read.py). Nothing is kept between two builds: every row is read from the store again each time.

Why (2026-12-17, the NBA build 97 s -> 313-338 s): the sports store is 16 GB behind ~1.5 GB of page cache, and its wide
table rows (payload included) hold ~4 to a page. The slate read visited the table row of EVERY offer revision on the
slate to learn its identity; a player's history visited every stat row twice, then again through the record_id index.
The same answers come from index entries alone (heads), or from one visit in page order (stat_rows).

SPORTS_BOARD_READ_1217 (default on; "0" = the previous reads): the records, their order and every output file are the same.
"""
from __future__ import annotations

import os
import re
import sqlite3
from array import array
from bisect import bisect_left
from operator import itemgetter

from . import contracts, store

BATCH = 400
FUTURE_MAX = 20000              # offer rows newer than as_of checked one identity at a time; more = the previous read
_RID = re.compile(r"(.+):r(\d+):[0-9a-f]{1,10}", re.S)


def on():
    return os.environ.get("SPORTS_BOARD_READ_1217", "1").strip().lower() not in ("0", "false", "off", "no")


def _marks(n):
    return ",".join("?" * n)


def _plain(con):
    """A cursor giving plain tuples (the rows here are read by position)."""
    cur = con.cursor()
    cur.row_factory = None
    return cur


# ------------------------------------------------------------------------------------------------------------ decoding
def _specs():
    """(field names, positions converted to tuples, pair fields, nested types) per record class whose from_dict is the
    contract's plain one (ContextSnapshot renames a field, so it keeps its own)."""
    from dataclasses import fields
    from .contracts import schema
    out = {}
    for kind, cls in contracts.RECORD_TYPES.items():
        if "from_dict" in vars(cls):
            continue
        names = [f.name for f in fields(cls)]
        tup = [i for i, f in enumerate(fields(cls)) if "tuple" in str(f.type)]
        pairs = {i for i in tup if names[i] in ("liquidity", "distribution", "extras")}
        nested = {i: schema._NESTED[(cls.__name__, names[i])] for i in tup if (cls.__name__, names[i]) in schema._NESTED}
        out[kind] = (cls, itemgetter(*names), tuple((i, i in pairs, nested.get(i)) for i in tup))
    return out


_SPECS = _specs()


def record(d, slow=contracts.from_dict):
    """contracts.from_dict(d), without walking every scalar field: the stored dict's fields in order, its arrays as tuples.
    Anything this does not cover (a field an older row lacks, an array where a scalar belongs) goes to from_dict."""
    spec = _SPECS.get(d.get("kind"))
    if spec is None:
        return slow(d)
    cls, get, tuples = spec
    try:
        vals = list(get(d))
    except KeyError:
        return slow(d)
    for i, pairs, nested in tuples:
        v = vals[i]
        if type(v) is not list:
            if v is None:
                continue
            return slow(d)
        if not v:
            vals[i] = ()
        elif pairs:
            vals[i] = tuple([tuple(x) for x in v])
        elif nested is not None:
            vals[i] = tuple([nested(**x) for x in v])
        else:
            if list in map(type, v):
                return slow(d)
            vals[i] = tuple(v)
    if list in map(type, vals):
        return slow(d)
    return cls(*vals)


# ---------------------------------------------------------------------------------------------------------- slate offers
def ready(con):
    """The store has the covering indexes and the one-row-per-revision guarantee heads() relies on."""
    if not isinstance(con, sqlite3.Connection):
        return False
    try:
        have = {r[1] for r in con.execute("PRAGMA main.index_list(records)")}
        return ({"records_event", "records_current", "records_current_league", "records_league", "records_rid"} <= have
                and con.execute("SELECT 1 FROM temp.sqlite_master WHERE name = 'records'").fetchone() is None
                and store._meta(con, "revision_unique") == "on")
    except sqlite3.Error:
        return False


def slate_rids(con, event_ids, as_of):
    """Sorted row ids of every offer revision on these games known at as_of - index entries only."""
    ids, out = sorted(set(event_ids)), []
    cur = _plain(con)
    for i in range(0, len(ids), BATCH):
        part = ids[i:i + BATCH]
        out.extend(r for r, in cur.execute(
            f"SELECT rid FROM records INDEXED BY records_event WHERE kind = 'offer' AND event_id IN ({_marks(len(part))}) "
            "AND known_at <= ?", (*part, as_of)))
    out.sort()
    return array("q", out)


def has(rids, rid):
    i = bisect_left(rids, rid)
    return i < len(rids) and rids[i] == rid


def historical(con, league, as_of):
    """More than FUTURE_MAX offer rows known after as_of: the previous read is the cheaper one (index entries only)."""
    return con.execute("SELECT COUNT(*) FROM (SELECT 1 FROM records INDEXED BY records_league WHERE kind = 'offer' AND "
                       "league = ? AND known_at > ? LIMIT ?)", (league, as_of, FUTURE_MAX + 1)).fetchone()[0] > FUTURE_MAX


# the current revision of ONE offer identity in a league at as_of: (source, source_key, league, as_of) -> row id
HEAD_SQL = ("SELECT rid FROM records INDEXED BY records_current WHERE kind = 'offer' AND source = ? "
            "AND source_key = ? AND late = 0 AND league = ? AND known_at <= ? ORDER BY revision DESC LIMIT 1")


def heads(con, league, rids, as_of):
    """Sorted row ids of current_heads(), or None."""
    found = current_heads(con, league, rids, as_of)
    return None if found is None else sorted(found.values())


def current_heads(con, league, rids, as_of):
    """{(source, source_key): row id} of the CURRENT revision (highest, late = 0, this league, known at as_of) of every offer identity whose
    current revision is in `rids` (slate_rids) - an identity whose newer revision left the slate is not in it, so no
    separate check for a newer revision is needed. None = too many rows after as_of (a historical read).
    Index entries only, except the identities with a row known after as_of (stored by a job running beside this one):
    their current revision AT as_of is looked up one by one. They are read after the scan, so none it saw is missed."""
    cur = _plain(con)
    found = {}
    n = len(rids)
    for source, key, _rev, rid in cur.execute(
            "SELECT source, source_key, MAX(revision), rid FROM records INDEXED BY records_current_league "
            "WHERE kind = 'offer' AND league = ? AND late = 0 GROUP BY source, source_key", (league,)):
        i = bisect_left(rids, rid)
        if i < n and rids[i] == rid:
            found[(source, key)] = rid
    later = cur.execute("SELECT source, source_key FROM records INDEXED BY records_league WHERE kind = 'offer' AND league = ? "
                        "AND known_at > ? LIMIT ?", (league, as_of, FUTURE_MAX + 1)).fetchall()
    if len(later) > FUTURE_MAX:
        return None
    for k in set(later):
        r = cur.execute(HEAD_SQL, (*k, league, as_of)).fetchone()
        if r is not None and has(rids, r[0]):
            found[k] = r[0]
        else:
            found.pop(k, None)
    return found


class RowGone(LookupError):
    """A kept row id is no longer stored."""


def slate_offers(con, league, event_ids, rids, as_of, forward=False, selected=None):
    """slate_read.current's rows from `rids`: [(record id, OfferSnapshot, meta)] in (source, source_key) order, or None
    when this store needs the previous read. selected: heads() when the caller kept them (board_keep.Slate); RowGone when one
    of them is not stored any more."""
    kept, visited = selected is not None, 0
    if not kept:
        selected = heads(con, league, rids, as_of)
    if selected is None:
        return None
    out = []
    cur = _plain(con)
    for i in range(0, len(selected), BATCH):
        part = selected[i:i + BATCH]
        for rid, source, key, rev, known, seen, last_src, src, blob in cur.execute(
                "SELECT record_id, source, source_key, revision, known_at, last_seen_at, last_source_updated_at, "
                f"source_updated_at, payload FROM records WHERE rid IN ({_marks(len(part))})", part):
            visited += 1
            raw = store._unpack(blob)
            if (not forward and raw["availability"] != "open") or raw["event_id"] not in event_ids:
                continue
            meta = {"known_at": known, "revision": rev, "last_seen_at": seen, "last_source_updated_at": last_src,
                    "source_key": key}
            if forward:                                  # store.row_meta's fallback for legacy rows
                meta["last_source_updated_at"] = last_src or src or raw.get("source_updated_at")
            out.append((source, key, (rid, record(raw), meta)))
    if kept and visited != len(selected):
        raise RowGone(f"{len(selected) - visited} rows")
    out.sort(key=itemgetter(0, 1))
    return [x[2] for x in out]


class Revisions:
    """Which current offer an older revision belongs to: what the ledger of every stored slate revision answered
    (slate_read.current: record id -> source, key, revision), one index entry per question asked.
    idents: the (platform, offer id) of the current offers."""

    def __init__(self, con, rids, idents):
        self.cur, self.rids, self.seen, self.prefix = _plain(con), rids, {}, {}
        # an id splits into source and key in one way only while no offer source holds a ':' (one index seek per source)
        self.exact, last = True, ""
        while self.exact and (r := self.cur.execute("SELECT source FROM records INDEXED BY records_current WHERE kind = "
                                                    "'offer' AND source > ? ORDER BY source LIMIT 1", (last,)).fetchone()):
            last = r[0]
            self.exact = ":" not in last
        self.idents = frozenset(idents)
        if self.exact:
            self.prefix = {f"offer:{k[0]}:{k[1]}": k for k in self.idents}

    def current(self, record_id):
        """(identity, revision) when record_id names a revision of one of `idents`, else None. Read from the record id
        itself ('offer:<source>:<key>:r<revision>:<hash>', store._put); holds() then says whether it is stored."""
        m = _RID.fullmatch(record_id) if self.exact else None
        if m is None:                                    # another id format, or an ambiguous one: read the row
            r = self.cur.execute("SELECT source, source_key, revision FROM records WHERE record_id = ?",
                                 (record_id,)).fetchone()
            return ((r[0], r[1]), r[2]) if r and (r[0], r[1]) in self.idents else None
        k = self.prefix.get(m[1])
        return (k, int(m[2])) if k else None

    def holds(self, record_id):
        """Is this revision stored, on one of the slate's games and known at as_of (in slate_rids)?"""
        got = self.seen.get(record_id)
        if got is None:
            r = self.cur.execute("SELECT rid FROM records INDEXED BY records_rid WHERE record_id = ?", (record_id,)).fetchone()
            got = self.seen[record_id] = bool(r) and has(self.rids, r[0])
        return got


# ---------------------------------------------------------------------------------------------------------- forecasts
def forecasts(con, event_ids, as_of):
    """snapshots._iter_forecasts, each with its stored dict: (Forecast, dict)."""
    for i in range(0, len(event_ids), BATCH):
        part = list(event_ids[i:i + BATCH])
        for blob, in _plain(con).execute(f"SELECT payload FROM records WHERE kind='forecast' AND event_id IN "
                                         f"({_marks(len(part))}) AND known_at <= ?", part + [as_of]):
            raw = store._unpack(blob)
            yield record(raw), raw


def _key_fields():
    from dataclasses import fields
    f = contracts.Forecast
    return {x.name for x in fields(f)} | {"kind"}, frozenset((*f.HASH_EXCLUDE, "forecast_at"))


_FC_FIELDS, _FC_EXCLUDE = _key_fields()


def forecast_key(fc, raw=None):
    """store.forecast_key(fc) from its stored dict (the record was written from the same fields: the same digest)."""
    if raw is None or raw.keys() != _FC_FIELDS:
        return store.forecast_key(fc)
    return store.forecast_input_digest({k: v for k, v in raw.items() if k not in _FC_EXCLUDE})


# -------------------------------------------------------------------------------------------------------- player history
def stat_index(con, pid, before):
    """[rid] of one player's stat rows in records_player order (stat, known_at, rid) - index entries only."""
    return [r for r, in _plain(con).execute(
        "SELECT rid FROM records INDEXED BY records_player WHERE kind = 'stat' AND player_id = ? AND known_at <= ?",
        (pid, before))]


def stat_rows(con, order):
    """{rid: (event_id, source, source_key, revision, record_id, payload)} of the non-late rows of `order`: one visit per
    table page, in page order. One player's rows at a time (the caller drops them before the next player)."""
    out = {}
    cur = _plain(con)
    rids = sorted(order)
    for i in range(0, len(rids), BATCH):
        part = rids[i:i + BATCH]
        for rid, *row in cur.execute(
                "SELECT rid, event_id, source, source_key, revision, record_id, payload FROM records "
                f"WHERE rid IN ({_marks(len(part))}) AND late = 0", part):
            out[rid] = row
    return out


class Stat:
    """The fields of a StatObservation the player history reads."""
    __slots__ = ("event_id", "scope", "stat", "source", "value", "participation", "observed_at")

    def __init__(self, d):
        self.event_id, self.scope, self.stat, self.source, self.value, self.participation, self.observed_at = _STAT(d)


_STAT = itemgetter(*Stat.__slots__)


def current_stats(order, rows, events):
    """[(record id, Stat)] - the latest revision per identity among the rows of these games, FINAL ones only, in the order
    each identity first appears in `order` (snapshots._iter_latest's order: the first equal source wins a tie)."""
    best = {}
    for rid in order:
        r = rows.get(rid)
        if r is None or r[0] not in events:
            continue
        k = (r[1], r[2])
        cur = best.get(k)
        if cur is None or r[3] > cur[3]:
            best[k] = r
    out = []
    for r in best.values():
        d = store._unpack(r[5])
        if d["final"]:
            out.append((r[4], Stat(d)))
    return out
