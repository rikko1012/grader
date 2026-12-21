"""One settle run's offer selection from index pages only (settle speed 2026-12-17). No stored state.

settle_heads selects one game at a time through records_event (kind, event_id, known_at). That index has neither the
source, the key, the revision nor the late flag, so SQLite visits the TABLE ROW of every hot revision of the game,
sportsbook reprices included (live 2026-12-17: 364 of 753 s, ~9 s a game). Here a run reads each game's rids from the
same index without its rows, marks them in a byte map, and walks records_current (kind, source, source_key, late,
revision - rid) once per settled source. The archive arms stay per game and are read when the game is settled.

Equal to settle_heads.current + the source filter of store.scoped_offer_payloads:
- the walk visits every hot row of each settled source, whatever its league, so no marked row is missed;
- a row stored after the walk started is looked up before every use: its game is then selected the old way;
- if the row limit could cut the list, two rows share an identity's revision number, or an index or archive view is
  missing, the old way is used. settle_io.selection in admin ops counts both ways and names why a run was off.
SPORTS_SETTLE_SPEED_1217=0 turns this and the other settle reads of that date off.
"""

import os
import sqlite3
from array import array

from . import archive, settle_heads, store

CHUNK = 200                                # games marked per walk (one byte per rid: at most 255)
SPAN_MAX = 64_000_000                      # bytes of the rid map; a wider range uses the old selection
INDEXES = {"records_event", "records_current", "archive_rows_ident", "archive_rows_event",
           "arch_segs_ident", "arch_segs_event", "arch_revs_seg"}

_ARCHIVED = f"""
SELECT a.rid AS rid, a.known_at AS known_at, d.v AS source, a.source_key AS source_key, a.revision AS revision
FROM main.archive_rows a INDEXED BY archive_rows_event
CROSS JOIN main.archive_dims d ON d.id=a.source
WHERE a.kind=(SELECT id FROM main.archive_dims WHERE v='offer')
  AND a.event_id=(SELECT id FROM main.archive_dims WHERE v=?1) AND a.late=0 AND a.source IN ({{ids}})
UNION ALL
SELECT r.rid, COALESCE(t.known_at, strftime('{archive.TS}', r.known, 'unixepoch')), s.v, g.source_key, r.revision
FROM main.arch_segs g INDEXED BY arch_segs_event
CROSS JOIN main.archive_dims s ON s.id=g.source
CROSS JOIN main.arch_revs r ON r.rid=(
    SELECT rr.rid FROM main.arch_revs rr INDEXED BY arch_revs_seg
    WHERE rr.seg=g.id AND rr.late=0 ORDER BY rr.revision DESC LIMIT 1)
LEFT JOIN main.arch_text t ON t.rid=r.rid
WHERE g.kind=(SELECT id FROM main.archive_dims WHERE v='offer')
  AND g.event_id=(SELECT id FROM main.archive_dims WHERE v=?1) AND g.source IN ({{ids}})
"""


def enabled():
    return os.environ.get("SPORTS_SETTLE_SPEED_1217", "1").strip().lower() in ("1", "true", "yes", "on")


def _distinct(con, table, index, where=""):
    """Distinct `source` values by one seek each, never a walk of the index."""
    cond = f"{where} AND " if where else ""
    out, last = [], None
    while True:
        row = con.execute(f"SELECT MIN(source) FROM main.{table} INDEXED BY {index} WHERE {cond}source > ?"
                          if last is not None else
                          f"SELECT MIN(source) FROM main.{table} INDEXED BY {index}" + (f" WHERE {where}" if where else ""),
                          (last,) if last is not None else ()).fetchone()
        if row[0] is None:
            return out
        last = row[0]
        out.append(last)


def event_exists(con, event_id):
    """Does any stored offer, hot or archived, name this game? The same answer as records_meta_all WHERE kind='offer'
    AND event_id = ?. With `event_id IN (...)` SQLite chose arch_segs_league (kind=?) and walked every archived offer."""
    return con.execute("SELECT 1 FROM records_meta_all WHERE kind='offer' AND event_id=? LIMIT 1",
                       (event_id,)).fetchone() is not None


def _known_times(con, event_id, rids, hot_count):
    """Avoid a payload-page seek per winning offer when the event index is smaller.

    records_event already stores both the rid and known_at. Read it again at
    selection time so a concurrent move to the archive still forces the full
    selection. Highly revised games and sparse selections keep the old seeks.
    """
    # Leave small selections on a single primary-key batch. On cold data the
    # scan wins through roughly eight revisions per returned time. Beyond
    # that point reading every reprice can cost more than the primary seeks.
    if (len(rids) >= 128 and hot_count <= 8 * len(rids)
            and os.getenv("SPORTS_SETTLE_READ_ONCE_1221", "1").strip().lower() in ("1", "true", "on", "yes")):
        need = set(rids)
        return {rid: at for rid, at in con.execute(
            "SELECT rid, known_at FROM main.records INDEXED BY records_event WHERE kind='offer' AND event_id=?",
            (event_id,)) if rid in need}
    known = {}
    for i in range(0, len(rids), 400):
        part = rids[i:i + 400]
        known.update((r[0], r[1]) for r in con.execute(
            f"SELECT rid, known_at FROM main.records NOT INDEXED WHERE rid IN ({','.join('?' * len(part))})", part))
    return known


class Run:
    def __init__(self, con, event_ids, allow_source):
        self.con, self.allow = con, allow_source
        self.order = list(dict.fromkeys(event_ids))
        self.at = {eid: i // CHUNK for i, eid in enumerate(self.order)}
        self.chunk = None
        self.stats = {"walks": 0, "indexed": 0, "other": 0, "off": self._unsupported()}

    @property
    def off(self):
        return self.stats["off"] is not None

    def _unsupported(self):
        """None, or why this store or setting keeps the old selection."""
        if not enabled() or os.getenv("SPORTS_SETTLE_NARROW_1215", "1").strip().lower() not in ("1", "on", "true", "yes"):
            return "switch"
        if store.CURRENT_SQL != "late = 0" or not settle_heads.full_views(self.con):
            return "views"
        missing = INDEXES - {r[0] for r in self.con.execute("SELECT name FROM main.sqlite_master WHERE type='index'")}
        return "no index " + min(missing) if missing else None

    # ------------------------------------------------------------------------------------------------ the walk
    def _load(self, chunk):
        con, self.chunk = self.con, chunk
        events = self.order[chunk * CHUNK:(chunk + 1) * CHUNK]
        self.seen = con.execute("SELECT COALESCE(MAX(rid), 0) FROM main.records").fetchone()[0]
        self.new_events, self.new_idents = set(), set()
        self.hot, self.heads, self.latest, self.unsure, self.others = {}, {}, {}, set(), None
        self.mark, self.lo, self.slots = b"", 0, [None]
        rids, lo, hi = {}, None, None
        for eid in events:
            got = array("q", (r[0] for r in con.execute(
                "SELECT rid FROM main.records INDEXED BY records_event WHERE kind='offer' AND event_id=? AND rid<=?",
                (eid, self.seen))))
            self.hot[eid], self.heads[eid] = len(got), {}
            if got:
                rids[eid] = got
                lo = min(got) if lo is None else min(lo, min(got))
                hi = max(got) if hi is None else max(hi, max(got))
        self.arch_sources = {}
        for table, index in (("archive_rows", "archive_rows_ident"), ("arch_segs", "arch_segs_ident")):
            for i in _distinct(con, table, index):
                name = con.execute("SELECT v FROM main.archive_dims WHERE id=?", (i,)).fetchone()
                if name is not None and self.allow(name[0]):
                    self.arch_sources[name[0]] = i
        self.stats["walks"] += 1
        if not rids:
            return
        if hi - lo >= SPAN_MAX:
            self.stats["off"] = "rid range"
            return
        self.mark, self.lo = bytearray(hi - lo + 1), lo
        for eid, got in rids.items():
            slot = len(self.slots)
            self.slots.append(eid)
            for rid in got:
                self.mark[rid - lo] = slot
        del rids
        for source in _distinct(con, "records", "records_current", "kind='offer'"):
            if self.allow(source):
                for key, best, newest, tie in self._keys(source):
                    for slot, head in best.items():
                        self.heads[self.slots[slot]][(source, key)] = head
                        if tie:                         # two rows with one revision: which one wins is SQLite's choice
                            self.unsure.add(self.slots[slot])
                    if not tie:
                        self.latest[(source, key)] = newest

    def _keys(self, source):
        """Each key of the source with a row in a marked game -> (key, {slot: (revision, rid)} newest per game, rid of
        its newest row anywhere, whether two rows share a revision). Index order: a key's rows are adjacent, oldest
        first."""
        mark, lo, size, seen = self.mark, self.lo, len(self.mark), self.seen
        key, best, rid, rev, tie = None, {}, None, None, False
        # late is tested here, not in SQL: with it fixed in WHERE SQLite sorts every key's rows again
        for rid_, key_, late, rev_ in self.con.execute(
                "SELECT rid, source_key, late, revision FROM main.records INDEXED BY records_current "
                "WHERE kind='offer' AND source=? ORDER BY source_key, late, revision", (source,)):
            if late != 0 or rid_ > seen:
                continue
            if key_ != key:
                if best:
                    yield key, best, rid, tie
                    best = {}
                key, rev, tie = key_, None, False
            if rev_ == rev:
                tie = True
            rid, rev = rid_, rev_
            i = rid_ - lo
            if 0 <= i < size and mark[i]:
                best[mark[i]] = (rev_, rid_)
        if best:
            yield key, best, rid, tie

    def _fits(self, event_id, archived, limit):
        """True when the game has at most `limit` identities, books included: the original cuts after sorting them
        all. Counts are upper bounds (stored rows first, then hot identities + archived segments)."""
        if self.hot[event_id] + archived <= limit:
            return True
        if self.others is None:                         # only a game with that many rows pays for the books' walk
            self.others = dict.fromkeys(self.heads, 0)
            for source in _distinct(self.con, "records", "records_current", "kind='offer'"):
                if not self.allow(source):
                    for _, best, _, _ in self._keys(source):
                        for slot in best:
                            self.others[self.slots[slot]] += 1
        return len(self.heads[event_id]) + self.others[event_id] + archived <= limit

    def _refresh(self):
        """Offer rows stored since the walk: their games and identities are no longer answered from it."""
        top = self.con.execute("SELECT COALESCE(MAX(rid), 0) FROM main.records").fetchone()[0]
        if top > self.seen:
            for source, key, eid in self.con.execute(
                    "SELECT source, source_key, event_id FROM main.records NOT INDEXED WHERE rid>? AND rid<=? "
                    "AND kind='offer'", (self.seen, top)):
                self.new_events.add(eid)
                self.new_idents.add((source, key))
            self.seen = top

    # ------------------------------------------------------------------------------------------------ answers
    def current(self, event_id, limit):
        """[(rid, known_at, source, source_key, revision)] of the allowed sources in the original order, or None: use
        the original selection."""
        if self.off or event_id not in self.at:
            return None
        if self.at[event_id] != self.chunk:
            self._load(self.at[event_id])
        self._refresh()
        if self.off or event_id in self.new_events or event_id in self.unsure:
            self.stats["other"] += 1
            return None
        con, dim = self.con, "(SELECT id FROM main.archive_dims WHERE v=?)"
        archived = 0
        for table, index in (("archive_rows", "archive_rows_event"), ("arch_segs", "arch_segs_event")):
            archived += con.execute(f"SELECT COUNT(*) FROM main.{table} INDEXED BY {index} WHERE event_id={dim}",
                                  (event_id,)).fetchone()[0]
        if not self._fits(event_id, archived, limit):
            self.stats["other"] += 1
            return None
        best = {}
        if self.arch_sources:
            ids = ",".join(str(int(i)) for i in self.arch_sources.values())
            for rid, known, source, key, rev in con.execute(_ARCHIVED.format(ids=ids), (event_id,)):
                have = best.get((source, key))
                if have is None or rev > have[0]:
                    best[(source, key)] = (rev, rid, known)
        hot = {k: v for k, v in self.heads[event_id].items() if k not in best or v[0] > best[k][0]}
        rids = sorted(v[1] for v in hot.values())
        known = _known_times(con, event_id, rids, self.hot[event_id])
        if len(known) != len(rids):                     # archived meanwhile
            self.stats["other"] += 1
            return None
        for k, (rev, rid) in hot.items():
            best[k] = (rev, rid, known[rid])
        picks = [(rid, at, k[0], k[1], rev) for k, (rev, rid, at) in sorted(best.items())]
        picks.sort(key=lambda p: p[1], reverse=True)    # stable: ties stay in (source, source_key) order
        self.stats["indexed"] += 1
        return picks

    def maybe_moved(self, event_id, idents):
        """The identities whose current revision might be another row than this game's: the caller checks those. Left out
        only if the newest hot revision is the row selected for this game and no archived row has the identity."""
        if self.off or self.chunk is None or self.at.get(event_id) != self.chunk:
            return idents
        self._refresh()
        heads, sure = self.heads[event_id], {}
        if event_id in self.new_events:
            return idents
        for ident in idents:
            head = heads.get(ident)
            if head is not None and ident not in self.new_idents and self.latest.get(ident) == head[1]:
                sure.setdefault(ident[0], []).append(ident[1])
        clear = set()
        for source, keys in sure.items():
            clear.update((source, k) for k in keys)
            if source not in self.arch_sources:
                continue
            sid, keys = self.arch_sources[source], sorted(keys)
            for i in range(0, len(keys), 256):
                part = keys[i:i + 256]
                marks = ",".join("?" * len(part))
                for table, index in (("archive_rows", "archive_rows_ident"), ("arch_segs", "arch_segs_ident")):
                    clear.difference_update((source, r[0]) for r in self.con.execute(
                        f"SELECT source_key FROM main.{table} INDEXED BY {index} WHERE source=? AND source_key IN ({marks})",
                        [sid, *part]))
        return [x for x in idents if x not in clear]


def latest_settlements(con, settlements):
    """{identity: current settlement} (None = none stored) for a run of settlements, as store.latest reads each one, or
    None when the store keeps settlements elsewhere. Only the fields settlement._unchanged compares."""
    from types import SimpleNamespace
    if not enabled() or store.CURRENT_SQL != "late = 0" or "settlement" in store.archived_kinds(con):
        return None
    by_source = {}
    for s in settlements:
        source, key = s.identity()
        by_source.setdefault(source, set()).add(key)
    out = {}
    try:
        for source, keys in by_source.items():
            keys = sorted(keys)
            for i in range(0, len(keys), 256):
                part = keys[i:i + 256]
                out.update(((source, k), None) for k in part)
                for key, raw in con.execute(
                        "SELECT r.source_key, r.payload FROM (SELECT rid, MAX(revision) FROM main.records INDEXED BY "
                        "records_current WHERE kind='settlement' AND source=? AND late=0 AND source_key IN "
                        f"({','.join('?' * len(part))}) GROUP BY source_key) z CROSS JOIN main.records r "
                        "WHERE r.rid=z.rid", [source, *part]):
                    d = store._unpack(raw)
                    out[(source, key)] = SimpleNamespace(**{k: d.get(k) for k in (
                        "status", "outcome", "source_value", "rule_version")})
    except sqlite3.OperationalError as exc:
        if not any(s in str(exc).lower() for s in ("no such index", "no query solution")):
            raise
        return None
    return out
