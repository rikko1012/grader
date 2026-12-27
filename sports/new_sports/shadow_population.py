"""Bounded population prefetch for the single-sport shadow worker.

ns-sweep-1212 (live 2026-12-12: a shadow run spent 81.6 of its 88.8 s capture warming, 77 forecasts, 1,923 offers
not_attempted_budget). The fixed cost of a sport in a run was (1) the as-of population load (the window query carrying every
payload through its sort, then a JSON decode of up to POPULATION_LIMIT rows) and (2) every prior the forecasts asked for, each
a full pass over that population (~0.3 s per prior at 60k rows locally, ~36 per CBB run), paid again by every run and again
whenever history.db's mtime moved mid-run (forecast_from_history keys its cache on the file's mtime). RunPopulations makes that
cheap without touching the model (forecast.py is hashed into ARTIFACT_SHA256):

  pinned     one population per sport per run, re-keyed under the current mtime stamp before every forecast, so a history
             write during the run never reloads it (the as-of query excludes anything observed after the run's time anyway);
  exact key  the SAME as-of query (same view, WHERE, window, order and LIMIT as stream_rows / population_rows) selecting only
             (revision, imported_at): the population is a function of that ordered list (a revision is the primary key of an
             append-only row whose payload never changes). With each revision's own payload known_at / start / sport kept in
             CACHE_DB, forecast()'s as-of filter is applied exactly, and the filtered list's sha256 (+ model version and
             artifact) keys the priors;
  priors     priors computed by forecast() for that exact filtered population are stored (JSON: float repr round trips
             exactly; forecast's own prior_cached hands out a JSON copy either way) and pre-seed forecast()'s memo next run;
  lazy       the population itself is loaded only when a forecast asks for a prior that is not stored (or when a revision's
             payload fields are not known yet); a load re-checks the key and, when history changed in between, the run keeps
             going on the loaded rows and nothing is stored for that sport.

Every forecast output stays byte-identical to forecast_from_history at the same time over the same store (tested, incl. the
ns-base-3 golden checksums). CACHE_DB is bounded: per sport at most the current population's revisions (<= POPULATION_LIMIT)
and the newest PRIORS_KEEP priors sets; any cache error = a miss (never a failed run).
"""
import hashlib
import json
import os
import sqlite3
import time
from contextlib import closing
from datetime import timedelta
from pathlib import Path

from . import forecast, source_archive
from .forecast import MODES, NEW_SPORTS, POPULATION_DAYS, POPULATION_LIMIT, REPLAY_LAG_H, instant

CACHE_DB = "shadow-prior-cache.db"
CACHE_SCHEMA = "ns-prior-cache-1"
PRIORS_KEEP = 4                       # priors sets kept per sport (the newest by save time)


class ReadBudget(TimeoutError):
    """No complete snapshot in the available time. Never use a partial prior."""


def _check_time(deadline):
    if deadline is not None and time.monotonic() >= deadline:
        raise ReadBudget("population read budget exhausted")


CBB_KEYS_MAX = 320000  # bound temporary start times, release before loading any population payloads
SLATE_KEYS_MAX = 120000


def _indexed_keys(con, sport, low, cut, imported, deadline):
    """Read only the three existing covering indexes in one pinned archive view.

    Scanning every box score merely to check the prior cache can cost
    most of the worker's turn. Recover the same row numbers in the same
    order as _ranked, without materializing JSON.
    Row numbers never persist. Unsupported store or size -> ordinary scan.
    """
    required = {"player_history", "revision_latest", "sqlite_autoindex_observations_1"}
    if not required.issubset(r[1] for r in con.execute("PRAGMA index_list(observations)") if not r[4]):
        return None
    cap = CBB_KEYS_MAX if sport == "cbb" else SLATE_KEYS_MAX
    times, starts = {}, {}
    for rid, value in con.execute("SELECT rowid,start FROM observations INDEXED BY player_history"
                                  " WHERE sport=? AND start>=? AND start<?", (sport, low, cut)):
        if len(starts) >= cap or len(times) > 32000:
            return None
        starts[rid] = times.setdefault(value, value)
    _check_time(deadline)

    # Filter *before* choosing the newest correction. A later import or
    # moved start cannot hide an earlier, available version of that game.
    search = ("SELECT rowid,player,event,scope FROM observations INDEXED BY revision_latest"
              " WHERE sport=? AND observed<=?")
    params = [sport, cut]
    if imported:
        search += (" AND rowid NOT IN (SELECT rowid FROM observations INDEXED BY sqlite_autoindex_observations_1"
                   " WHERE revision IN (SELECT revision FROM import_availability NOT INDEXED"
                   " WHERE imported_at>? AND revision IS NOT NULL))")
        params.append(cut)
    order = []
    last = None
    for rid, player, event, scope in con.execute(
            search + " ORDER BY player,event,scope,observed DESC,rowid DESC", params):
        group = player, event, scope
        if group != last and rid in starts:
            order.append(rid)
            last = group
    _check_time(deadline)
    # A stable sort preserves the window partition order at a tied cutoff.
    order.sort(key=starts.__getitem__, reverse=True)
    del times, starts
    chosen = dict.fromkeys(order[:POPULATION_LIMIT])
    del order
    _check_time(deadline)
    for rid, rev in con.execute("SELECT rowid,revision FROM observations INDEXED BY sqlite_autoindex_observations_1"):
        if rid in chosen:
            chosen[rid] = rev
    if None in chosen.values():
        raise sqlite3.DatabaseError("incomplete population revision lookup")
    return list(chosen.items())


def _ranked(con, sport, at, mode, deadline):
    """The same rows, order and ties as frozen population_rows, without
    seeking into the import and observation payloads once per candidate.

    A population spans one entire sport database. The player index is ideal
    for one player but walking it here reads the file in random order. Filter
    late imports before ranking, and read availability once in physical order.
    All passes share the same source_archive.view read transaction.
    """
    _check_time(deadline)
    cut = instant(at)
    low = (cut - timedelta(days=POPULATION_DAYS)).isoformat()
    imported = con.execute("SELECT 1 FROM sqlite_master WHERE type='table' AND name='import_availability'").fetchone()
    if mode == "observed":
        where, params = " AND observed<=? AND start<? AND start>=?", [cut.isoformat(), cut.isoformat(), low]
        if imported:
            where += (" AND revision NOT IN (SELECT revision FROM import_availability NOT INDEXED"
                      " WHERE imported_at>? AND revision IS NOT NULL)")
            params.append(cut.isoformat())
    elif mode == "replay_event_start":
        where, params = " AND start<=? AND start>=?", [(cut - timedelta(hours=REPLAY_LAG_H)).isoformat(), low]
    else:
        raise ValueError("unknown availability mode")
    keys = None
    if mode == "observed" and (
            sport == "cbb" and os.environ.get("SPORTS_CBB_INDEX_READ", "1") == "1"
            or sport in ("nhl", "valorant", "cfb") and os.environ.get("SPORTS_SHADOW_INDEX_READ", "1") == "1"):
        keys = _indexed_keys(con, sport, low, cut.isoformat(), imported, deadline)
    if keys is None:
        keys = con.execute("SELECT rid,revision FROM (SELECT rowid AS rid,start,revision,"
                           " ROW_NUMBER() OVER (PARTITION BY player,event,scope"
                           " ORDER BY observed DESC,rowid DESC) AS rn FROM observations NOT INDEXED WHERE sport=?" + where +
                           ") WHERE rn=1 ORDER BY start DESC LIMIT ?", [sport, *params, POPULATION_LIMIT]).fetchall()
    _check_time(deadline)
    known = dict.fromkeys(rev for _, rev in keys)
    if imported and keys:
        for rev, imp in con.execute("SELECT revision,imported_at FROM import_availability NOT INDEXED"):
            if rev in known:
                known[rev] = imp
    return keys, known


def _scan(con, sport, at, mode, *, decode=None, deadline=None):
    # Enforce the deadline inside long SQL statements too. No silent empty
    # population, no partial result, and no watchdog on unrelated readers.
    if deadline is not None:
        con.set_progress_handler(lambda: int(time.monotonic() >= deadline), 20000)
    try:
        keys, known = _ranked(con, sport, at, mode, deadline)
        _check_time(deadline)
        if decode is None:
            return [(rev, known[rev]) for _, rev in keys]
        # Read in on-disk order, restoring logical order (including ties at
        # the cutoff). Keep decoded rows only, never a second list of JSON.
        positions = {rid: (i, known[rev], rev) for i, (rid, rev) in enumerate(keys)}
        out = [None] * len(keys)
        del keys, known
        ids = sorted(positions)
        for i in range(0, len(ids), 500):
            _check_time(deadline)
            part = ids[i:i+500]
            query = "SELECT rowid,payload FROM observations WHERE rowid IN (" + ",".join("?" * len(part)) + ") ORDER BY rowid"
            for rid, payload in con.execute(query, part):
                index, imported_at, revision = positions.pop(rid)
                out[index] = decode(payload, imported_at, revision)
        _check_time(deadline)
        if positions:
            raise sqlite3.DatabaseError("incomplete population read")
        return out
    except sqlite3.OperationalError as exc:
        if getattr(exc, "sqlite_errorcode", None) == sqlite3.SQLITE_INTERRUPT:
            _check_time(deadline)
        raise
    finally:
        if deadline is not None:
            con.set_progress_handler(None, 0)


def _view(path, sport, at):
    low = (instant(at) - timedelta(days=POPULATION_DAYS)).isoformat()
    # live + archived segments (ns-base-3): segments are pruned by the same string comparison as `start>=?` in the query
    return source_archive.view(path, "history", "sport=? AND start>=?", (sport, low), start_from=low)


def _check(sport, mode):
    if sport not in NEW_SPORTS:
        raise ValueError("unknown expansion sport")
    if mode not in MODES:
        raise ValueError("unknown availability mode")


def stream_rows(path, sport, at, *, mode="observed", deadline=None):
    """Same ordering, source revision and as-of rules as ns-base-3 population_rows.
    Stream instead of fetchall and reuse repeated strings within this batch only.
    Keep every field. The reference implementation stays frozen for scoring.
    """
    _check(sport, mode)
    path = Path(path)
    if not path.exists():
        return []
    with _view(path, sport, at) as con:
        pool = {}

        def share(pairs):
            return {pool.setdefault(k, k): pool.setdefault(v, v) if isinstance(v, str) and len(v) < 80 else v
                    for k, v in pairs}

        def decode(payload, imported_at, revision):
            r = json.loads(payload, object_pairs_hook=share)
            r["_revision"] = revision
            if imported_at:
                r["source_known_at"], r["imported_at"] = r["known_at"], imported_at
                r["known_at"] = max(r["known_at"], imported_at, key=instant)
            return r
        return _scan(con, sport, at, mode, decode=decode, deadline=deadline)


def population_keys(path, sport, at, *, mode="observed", deadline=None):
    """The ordered (revision, imported_at) list of the as-of population: stream_rows' rows without their payloads."""
    _check(sport, mode)
    path = Path(path)
    if not path.exists():
        return []
    with _view(path, sport, at) as con:
        return _scan(con, sport, at, mode, deadline=deadline)


def warm(root, sport, at):
    """Match the forecaster's cache key. Never carry a different history generation into this run."""
    path = Path(root) / sport / "history.db"
    try:
        stamp = (str(path), path.stat().st_mtime_ns, instant(at).isoformat(), "observed")
    except FileNotFoundError:
        return
    if stamp not in forecast._POP_CACHE:
        forecast._POP_CACHE.clear()
        forecast._POP_CACHE[stamp] = (stream_rows(path, sport, at), {})


# ---------------------------------------------------------------- ns-sweep-1212: pinned populations + exact prior reuse

def _as_of_kept(r, at, mode):
    """forecast.forecast's own population filter (cache['pop']), on one decoded row."""
    if mode == "replay_event_start":
        return instant(r["start"]) + timedelta(hours=REPLAY_LAG_H) <= at
    return instant(r["known_at"]) <= at and instant(r["start"]) < at


def _digest(sport, mode, kept):
    h = hashlib.sha256(json.dumps([CACHE_SCHEMA, forecast.VERSION, forecast.ARTIFACT_SHA256, sport, mode],
                                  separators=(",", ":")).encode())
    for rev, imp in kept:
        h.update(f"{rev}|{imp or ''}\n".encode())
    return h.hexdigest()


def _key_out(k):
    return json.dumps([k[0], k[1], k[2], list(k[3]), k[4], k[5], k[6]], separators=(",", ":"))


def _key_in(s):
    k = json.loads(s)
    return (k[0], k[1], k[2], tuple(k[3]), k[4], k[5], k[6])


class _Lazy:
    """A population list loaded on first iteration (forecast() only iterates it, and only when a prior is not seeded)."""

    def __init__(self, load):
        self._load, self.rows = load, None

    def __iter__(self):
        if self.rows is None:
            self.rows = self._load()
        return iter(self.rows)


class RunPopulations:
    """The populations of ONE shadow run (one `at`, observed mode): see the module doc. Use warm(sport) before every
    forecast_from_history call of that sport and finish(sport) when the run leaves it (stores what it learnt)."""

    def __init__(self, root, at, *, mode="observed", clock=time.monotonic, cache=True):
        self.root, self.mode, self.clock = Path(root), mode, clock
        self.at_iso = instant(at).isoformat()
        self.at = instant(at)
        self.cache_path = self.root / CACHE_DB if cache else None
        self.deadline = None
        self.cur = None                       # the current sport's entry
        self.stats = {}

    # -- cache store (any error = a miss, reported; never a failed run)
    def _db(self):
        con = sqlite3.connect(self.cache_path, timeout=5)
        con.execute("CREATE TABLE IF NOT EXISTS known(sport TEXT NOT NULL, revision TEXT NOT NULL, known_at TEXT NOT NULL,"
                    " start TEXT NOT NULL, row_sport TEXT, PRIMARY KEY(sport, revision))")
        con.execute("CREATE TABLE IF NOT EXISTS source_state(sport TEXT PRIMARY KEY, state TEXT NOT NULL)")
        con.execute("CREATE TABLE IF NOT EXISTS priors(sport TEXT NOT NULL, digest TEXT NOT NULL, saved_at TEXT NOT NULL,"
                    " foreign_rows INTEGER NOT NULL, body TEXT NOT NULL, PRIMARY KEY(sport, digest))")
        return con

    def _cache_error(self, st, exc):
        st["cache_error"] = f"{type(exc).__name__}: {str(exc)[:120]}"

    def _prepare(self, sport):
        st = self.stats.setdefault(sport, {"loads": 0, "load_s": 0.0, "key_s": 0.0, "priors_seeded": 0, "priors_computed": 0})
        path = self.root / sport / "history.db"
        e = {"sport": sport, "path": path, "digest": None, "seeded": 0, "store": True, "foreign": None}
        began = self.clock()

        def load():
            t = self.clock()
            rows = stream_rows(path, sport, self.at_iso, mode=self.mode, deadline=self.deadline)
            st["loads"] += 1
            st["load_s"] += self.clock() - t
            kept = [(r["_revision"], r.get("imported_at")) for r in rows if _as_of_kept(r, self.at, self.mode)]
            digest = _digest(sport, self.mode, kept)
            if e["digest"] is not None and digest != e["digest"]:
                e["store"] = False            # history changed since the key was read: run on these rows, store nothing
                st["changed_mid_run"] = True
            e["digest"] = digest
            e["foreign"] = sum(1 for r in rows if r.get("sport") != sport)
            e["learn"] = [(r["_revision"], r.get("source_known_at", r["known_at"]), r["start"], r.get("sport")) for r in rows]
            return rows
        e["pop"] = _Lazy(load)
        e["memo"] = {}
        if self.cache_path is not None and path.exists():
            try:
                self._seed(sport, e, st)
            except (sqlite3.Error, ValueError, KeyError, TypeError) as exc:      # a broken cache is a miss
                self._cache_error(st, exc)
                e["memo"], e["digest"] = {}, None
        st["key_s"] += self.clock() - began
        self.cur = e
        return e

    def _source_state(self, path):
        """A cheap 'did history.db get new rows' marker (newest observation / availability rowid; a rotation into segments
        never moves either). Only decides whether the exact key read is worth doing - never whether priors are reused."""
        with closing(sqlite3.connect(path.resolve().as_uri() + "?mode=ro", uri=True, timeout=5)) as con:
            obs = con.execute("SELECT max(rowid) FROM observations").fetchone()[0]
            imp = con.execute("SELECT 1 FROM sqlite_master WHERE type='table' AND name='import_availability'").fetchone()
            ia = con.execute("SELECT max(rowid) FROM import_availability").fetchone()[0] if imp else None
        return json.dumps([obs, ia])

    def _seed(self, sport, e, st):
        e["state"] = self._source_state(e["path"])
        with closing(self._db()) as con:
            row = con.execute("SELECT state FROM source_state WHERE sport=?", (sport,)).fetchone()
        if row is None or row[0] != e["state"]:
            st["cache"] = "cold" if row is None else "source_changed"     # a sure miss: skip the key read, load lazily
            return
        keys = population_keys(e["path"], sport, self.at_iso, mode=self.mode, deadline=self.deadline)
        with closing(self._db()) as con:
            want = {}
            for rev, _ in keys:
                want[rev] = None
            known = {}
            for rev, k, s, rs in con.execute("SELECT revision, known_at, start, row_sport FROM known WHERE sport=?", (sport,)):
                if rev in want:
                    known[rev] = (k, s, rs)
            if len(known) < len(want):
                st["cache"] = "unknown_rows"          # some payload fields never seen: load (and learn) this run
                return
            kept, foreign = [], 0
            for rev, imp in keys:
                k, s, rs = known[rev]
                eff = max(k, imp, key=instant) if imp else k
                foreign += rs != sport
                if _as_of_kept({"known_at": eff, "start": s}, self.at, self.mode):
                    kept.append((rev, imp))
            e["digest"] = _digest(sport, self.mode, kept)
            row = con.execute("SELECT foreign_rows, body FROM priors WHERE sport=? AND digest=?", (sport, e["digest"])).fetchone()
        if row is None or row[0] != foreign:
            st["cache"] = "miss"
            return
        priors = {_key_in(k): v for k, v in json.loads(row[1]).items()}
        # forecast()'s own memo for this exact population and time: key, foreign rows, the filtered rows (lazy), the priors
        e["memo"] = {"key": (self.at_iso, self.mode, id(e["pop"]), sport), "foreign": foreign,
                     "pop": _Lazy(lambda: [r for r in e["pop"] if _as_of_kept(r, self.at, self.mode)]), "priors": priors}
        e["seeded"] = len(priors)
        st["priors_seeded"] += len(priors)
        st["cache"] = "hit"

    def warm(self, sport):
        """Pin this sport's population (and memo) under forecast_from_history's current cache stamp."""
        if self.cur is None or self.cur["sport"] != sport:
            if self.cur is not None:
                self.finish(self.cur["sport"])
            self._prepare(sport)
        e = self.cur
        try:
            stamp = (str(e["path"]), e["path"].stat().st_mtime_ns, self.at_iso, self.mode)
        except OSError:
            return
        if stamp not in forecast._POP_CACHE or forecast._POP_CACHE[stamp][0] is not e["pop"]:
            forecast._POP_CACHE.clear()
            forecast._POP_CACHE[stamp] = (e["pop"], e["memo"])

    def finish(self, sport):
        """Store the priors this run computed for the sport's exact population (and the payload fields it learnt)."""
        e, self.cur = self.cur, None
        forecast._POP_CACHE.clear()
        if e is None or e["sport"] != sport:
            return
        st = self.stats[sport]
        memo = e["memo"]
        computed = len(memo.get("priors") or {}) - e["seeded"]
        st["priors_computed"] += max(0, computed)
        st["load_s"] = round(st["load_s"], 3)
        st["key_s"] = round(st["key_s"], 3)
        if self.cache_path is None or not e["store"] or e["digest"] is None:
            return
        learn = e.get("learn")
        if computed <= 0 and not learn:
            return
        if memo.get("key") != (self.at_iso, self.mode, id(e["pop"]), sport):
            return                                    # no forecast of this run used this population's memo
        try:
            with closing(self._db()) as con, con:
                if learn:
                    revs = {x[0] for x in learn}
                    have = {r for (r,) in con.execute("SELECT revision FROM known WHERE sport=?", (sport,))}
                    con.executemany("INSERT OR IGNORE INTO known VALUES(?,?,?,?,?)",
                                    [(sport, *x) for x in learn if x[0] not in have])
                    gone = have - revs
                    if gone:                          # bounded: only the current population's revisions are kept
                        con.executemany("DELETE FROM known WHERE sport=? AND revision=?", [(sport, r) for r in gone])
                foreign = e["foreign"] if e["foreign"] is not None else memo.get("foreign")
                if computed > 0 and foreign is not None and memo.get("priors"):
                    body = json.dumps({_key_out(k): v for k, v in memo["priors"].items()}, separators=(",", ":"),
                                      allow_nan=True)
                    con.execute("INSERT OR REPLACE INTO priors VALUES(?,?,?,?,?)",
                                (sport, e["digest"], self.at_iso, foreign, body))
                    con.execute("DELETE FROM priors WHERE sport=? AND digest NOT IN (SELECT digest FROM priors WHERE sport=?"
                                " ORDER BY saved_at DESC LIMIT ?)", (sport, sport, PRIORS_KEEP))
                    st["stored"] = True
                if e.get("state") is not None:
                    con.execute("INSERT OR REPLACE INTO source_state VALUES(?,?)", (sport, e["state"]))
        except sqlite3.Error as exc:
            self._cache_error(st, exc)

    def spent(self, sport):
        """Seconds this run spent reading the sport's population (key read + loads)."""
        st = self.stats.get(sport) or {}
        return st.get("key_s", 0.0) + st.get("load_s", 0.0)

    def close(self):
        if self.cur is not None:
            self.finish(self.cur["sport"])
        forecast._POP_CACHE.clear()

    def cache_mb(self):
        p = self.cache_path
        return round(sum(q.stat().st_size for q in (p, Path(str(p) + "-wal")) if q and q.exists()) / 1e6, 2) if p else None
