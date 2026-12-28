"""The results ledger (<league>/results.json) rebuilt INCREMENTALLY inside a time budget (ledger-incr-1211).

Live 2026-12-11: `results-ledger` was killed at its 1,500 s timeout (RSS 205 MB, not memory): NBA alone took 1,492.8 s
of a full-season rebuild that could not resume, so NFL never ran and no run completed. The full rebuild
(snapshots.write_results) re-reads every settled event of the season each hour; the ledger rows of an event depend only
on that event's settlement and forecast records (+ the immutable offer records they name and the rule flags below).

Here:
  * a per-league checkpoint (<DATA_DIR>/ledger_cache/<league>.db, SQLite, journaled) holds each ledger event's rows
    (results_view rows, pickled - every value exactly as computed) under the event's SIGNATURE: (count, newest rid, rid
    sum) of its settlement records and of its forecast records (learning.event_sig's rule: the store is append-only, so
    a correction / void / late result / new forecast adds a row and a deleted row lowers the count). A changed event is
    read again in full and its rows REPLACE the old ones - a correction is never counted twice;
  * each run reads the events whose signature changed (new, corrected, late) and drops the events that left the ledger,
    one event per transaction, within the budget (--budget-s, checked before each event and before each assembly). The
    leagues take turns by time spent this run, so one league's backlog never starves the other;
  * a league whose events are all current is assembled by THE SAME code as the full rebuild
    (snapshots.write_results_from_rows, rows in event order) and written atomically (temp + rename) - byte-identical to
    a full rebuild of the same store (sports/tests/test_ledger_incr_1211.py). A league with events still pending keeps
    its previous results.json (never a file mixing two states);
  * the checkpoint is wiped and refilled (bounded, resumable - never the unbounded rebuild) when it is missing, corrupt,
    of another VERSION, or built under other rules / row code (rules_key). An event whose cached rows cannot be read is
    dropped and read again by the next run;
  * the stages file (results_ledger_stages.json) is written after every event and every league, finished or killed;
  * `python -m sports.worker results-ledger --full` is the old full rebuild (manual / admin; no budget, no checkpoint).
Unchanged skip (sched-sweep-1212, SPORTS_LEDGER_UNCHANGED_SKIP, default ON; "0" = assemble every run as before). Live
2026-12-12 13:54Z the job read 0 events (0 pending) and still re-assembled NBA for 696 s and NFL for 41.5 s, holding the
"season-results" lock and a heavy slot. A league whose events are all current is NOT assembled again when its results.json
is the one this checkpoint last published and nothing the file is made of changed:
  * the ASSEMBLY FINGERPRINT - VERSION, the rules key and every ledger event with its signature (the rows are a function
    of those) - equals the one stored with the last publication (meta assembled_fp, written in the same transaction as
    published_at);
  * the file on disk is byte-for-byte the one that publication wrote (sha256 in meta published_sha: a full rebuild, a
    manual edit or a missing file -> assembled again);
  * the player names in it are what player_names gives now (a renamed player -> assembled again);
  * every cached event's rows still decompress (an unreadable one -> the assembly, which drops it as before).
Then the league is reported published + unchanged (stage results:<lg>:unchanged) and its file keeps its bytes (built_at /
as_of included). Any change assembles through the same code as before, so the file stays byte-identical to a full
rebuild.
Reads the store only; writes only the checkpoint and results.json. No grading, settlement or model change."""
from __future__ import annotations

import hashlib
import inspect
import os
import pickle
import sqlite3
import time
import zlib

from . import config

VERSION = "li-1"
MARGIN_S = 300.0              # timeout - budget: one event past the last check, the stage writes, process start / store open
ASSEMBLY_PAD = 1.25           # reserve 1.25 x the last measured assembly (+ ASSEMBLY_PAD_S) before starting one
ASSEMBLY_PAD_S = 5.0
UNMEASURED_S_PER_ROW = 0.0003


def unchanged_skip_on():
    """SPORTS_LEDGER_UNCHANGED_SKIP (sched-sweep-1212, default ON): "0" / "false" / "no" / "off" = assemble every run."""
    return os.environ.get("SPORTS_LEDGER_UNCHANGED_SKIP", "").strip().lower() not in ("0", "false", "no", "off")


def assembly_fp(key, sigs):
    """The assembly fingerprint of one league: VERSION, the rules key and every ledger event with its signature."""
    h = hashlib.sha256(f"{VERSION}|{key}|".encode())
    for ev in sorted(sigs):
        h.update(f"{ev}={sigs[ev]}\n".encode())
    return h.hexdigest()


def _file_sha(path):
    try:
        with open(path, "rb") as f:
            return hashlib.sha256(f.read()).hexdigest()
    except OSError:
        return None


def _unchanged(con, lg, cache, fp):
    """The published results.json of `lg` when it is still exactly what an assembly would write (module doc), else
    None. -> {"rows", "settled_by_model"} read back from the file."""
    import json

    from . import snapshots
    if cache.meta("assembled_fp") != fp:
        return None
    path = snapshots.snap_root() / lg / "results.json"
    want = cache.meta("published_sha")
    if not want or _file_sha(path) != want:
        return None
    for (blob,) in cache.con.execute("SELECT rows FROM ev"):
        try:                                            # every cached event still reads (zlib's own checksum): else the
            zlib.decompress(blob)                       # assembly finds and drops it (BadEvent), as without the skip
        except (zlib.error, TypeError):
            return None
    try:
        obj = json.loads(path.read_text(encoding="utf-8"))
        names = {r.get("player_id"): r.get("player") for r in obj.get("rows") or () if r.get("player_id")}
        if snapshots.player_names(con, set(names), snapshots.now_utc()) != {k: v for k, v in names.items() if v}:
            return None
        return {"rows": obj["total_rows"], "settled_by_model": {k: v["settled"] for k, v in obj["summary"].items()}}
    except (OSError, ValueError, KeyError, TypeError, AttributeError):
        return None


def cache_dir():
    return config.DATA_DIR / "ledger_cache"


def cache_path(league):
    return cache_dir() / f"{league}.db"


# ------------------------------------------------------------------------------------------------- rules / signature
ROW_CODE = (("snapshots", ("results_view", "settled_forecast_links", "one_sided_forecast", "_event_settlements")),
            ("settlement", ("at_line",)), ("results_public", ("binary_scores",)),
            ("grade_rules", ("pp_onesided_on", "pp_onesided_record_drop")), ("capabilities", ("is_one_sided",)),
            ("ledger_incr", ("event_rows",)))
_ROW_CODE = []


def _row_code():
    """A hash of the SOURCE (as deployed, read from the module files - not the live attributes) of every function a
    ledger row is computed by: a deploy that changes one refills the checkpoint."""
    if _ROW_CODE:
        return _ROW_CODE[0]
    import ast
    import importlib
    h = hashlib.sha256()
    for mod, names in ROW_CODE:
        try:
            src = inspect.getsource(importlib.import_module(f"{__package__}.{mod}"))
            defs = {n.name: ast.get_source_segment(src, n) for n in ast.parse(src).body
                    if isinstance(n, (ast.FunctionDef, ast.AsyncFunctionDef))}
        except (OSError, TypeError, SyntaxError):       # no source (frozen build): the names only
            defs = {}
        for name in names:
            h.update(f"{mod}.{name}\n{defs.get(name) or ''}\n".encode("utf-8"))
    _ROW_CODE.append(h.hexdigest()[:16])
    return _ROW_CODE[0]


def rules_key():
    """Everything besides the event's own records that a ledger row depends on: the row code and the rule flags it
    reads (os-2 PrizePicks one-sided drop: SPORTS_PP_ONESIDED + SPORTS_PP_ONESIDED_FROM)."""
    from . import grade_rules
    from .model import astra
    return "|".join((VERSION, _row_code(), "astra=" + astra.flags_key(), "pp1s=" + str(grade_rules.pp_onesided_on()),
                     "pp1s_from=" + str(grade_rules._from("SPORTS_PP_ONESIDED_FROM"))))


def event_sigs(con, league, timings=None):
    """{event: signature} of the ledger events - exactly snapshots.results_events' set (events with a settlement whose
    id starts '<league>:' AND a forecast of this league), found without its scan of every forecast row of the league
    (live 2026-12-11: discovery 181 s NFL / 256 s NBA, the run's largest fixed cost): one index-only pass over the
    settlement entries gives the settlement events and their signatures, then one index seek per event asks whether it
    holds a forecast of this league, then the forecast signatures (index-only). timings (a dict) gets the seconds."""
    t = time.time()
    from . import event_marks
    kept = {}
    marks = event_marks.read(con, league, kept)         # jobs-1223: only the rows stored since the last run
    if marks is not None:
        if timings is not None:
            timings.update(marks_s=round(time.time() - t, 2), marks=kept)
        return {ev: f"{s}|{f}" for ev, (s, f) in marks.items()}
    st = {ev: f"{n}:{top}:{tot}" for ev, n, top, tot in con.execute(
        "SELECT event_id, COUNT(*), MAX(rid), SUM(rid) FROM records INDEXED BY records_event WHERE kind='settlement' AND "
        "event_id LIKE ? GROUP BY event_id", (f"{league}:%",))}
    t1 = time.time()
    evs = [ev for ev in sorted(st) if con.execute(
        "SELECT 1 FROM records INDEXED BY records_event WHERE kind='forecast' AND event_id=? AND league=? LIMIT 1",
        (ev, league)).fetchone()]
    t2 = time.time()
    fc = dict.fromkeys(evs, "0:None:None")
    for i in range(0, len(evs), 400):
        part = evs[i:i + 400]
        for ev, n, top, tot in con.execute(f"SELECT event_id, COUNT(*), MAX(rid), SUM(rid) FROM records INDEXED BY "
                                           f"records_event WHERE kind='forecast' AND event_id IN "
                                           f"({','.join('?' * len(part))}) GROUP BY event_id", part):
            fc[ev] = f"{n}:{top}:{tot}"
    if timings is not None:
        timings.update(settlement_scan_s=round(t1 - t, 2), forecast_check_s=round(t2 - t1, 2),
                       forecast_sig_s=round(time.time() - t2, 2))
    return {e: f"{st[e]}|{fc[e]}" for e in evs}


def event_rows(con, league, ev):
    """The ledger rows of one event - exactly the full rebuild's rows of that event (snapshots.write_results reads the
    same function on chunks of events; a forecast belongs to one event, so the chunk does not change an event's rows)."""
    from . import snapshots
    return snapshots.results_view(con, league, snapshots._event_settlements(con, [ev]), None, None, rows_only=True)


def _pack(rows):
    return zlib.compress(pickle.dumps(rows, protocol=pickle.HIGHEST_PROTOCOL), 6)


def _unpack(blob):
    return pickle.loads(zlib.decompress(blob))


# ------------------------------------------------------------------------------------------------------- checkpoint
class Cache:
    """One league's checkpoint. open() validates it; an invalid one is wiped (reset = the reason)."""

    def __init__(self, league, key):
        self.league, self.key, self.reset, self.con = league, key, None, None

    def _connect(self):
        p = cache_path(self.league)
        p.parent.mkdir(parents=True, exist_ok=True)
        con = sqlite3.connect(str(p), timeout=30, isolation_level=None)
        try:
            con.execute("PRAGMA journal_mode=DELETE")   # crash-safe: a killed run rolls back its open event
            con.execute("PRAGMA synchronous=NORMAL")
            con.execute("PRAGMA cache_size=-2048")
        except BaseException:
            con.close()                                 # never leave the file open (Windows: it could not be wiped)
            raise
        return con

    def _wipe(self, reason):
        if self.con is not None:
            try:
                self.con.close()
            except sqlite3.Error:
                pass
            self.con = None
        for suffix in ("", "-journal", "-wal", "-shm"):
            try:
                os.unlink(str(cache_path(self.league)) + suffix)
            except OSError:
                pass
        self.reset = reason

    def open(self):
        existed = cache_path(self.league).exists()
        try:
            self.con = self._connect()
            if existed:
                ok = self.con.execute("PRAGMA quick_check").fetchone()[0]
                if ok != "ok":
                    raise sqlite3.DatabaseError(ok)
                meta = dict(self.con.execute("SELECT k, v FROM meta").fetchall())
                if meta.get("version") != VERSION or meta.get("league") != self.league:
                    self._wipe("version")
                elif meta.get("rules") != self.key:
                    self._wipe("config")
        except sqlite3.DatabaseError:
            self._wipe("corrupt")
        if self.con is None:
            self.con = self._connect()
        if not existed and self.reset is None:
            self.reset = "new"
        self.con.execute("CREATE TABLE IF NOT EXISTS meta (k TEXT PRIMARY KEY, v TEXT NOT NULL)")
        self.con.execute("CREATE TABLE IF NOT EXISTS ev (ev TEXT PRIMARY KEY, sig TEXT NOT NULL, n INTEGER NOT NULL, "
                         "rows BLOB NOT NULL, read_s REAL)")
        self.con.execute("BEGIN IMMEDIATE")
        for k, v in (("version", VERSION), ("league", self.league), ("rules", self.key)):
            self.con.execute("INSERT OR REPLACE INTO meta (k, v) VALUES (?, ?)", (k, v))
        self.con.execute("COMMIT")
        return self

    def sigs(self):
        return dict(self.con.execute("SELECT ev, sig FROM ev").fetchall())

    def meta(self, k, default=None):
        r = self.con.execute("SELECT v FROM meta WHERE k=?", (k,)).fetchone()
        return r[0] if r else default

    def set_meta(self, k, v):
        self.con.execute("INSERT OR REPLACE INTO meta (k, v) VALUES (?, ?)", (k, str(v)))

    def put(self, ev, sig, rows, read_s):
        """One event's rows, replacing whatever was cached for it - one transaction."""
        self.con.execute("BEGIN IMMEDIATE")
        try:
            self.con.execute("INSERT OR REPLACE INTO ev (ev, sig, n, rows, read_s) VALUES (?, ?, ?, ?, ?)",
                             (ev, sig, len(rows), _pack(rows), round(read_s, 3)))
            self.con.execute("COMMIT")
        except BaseException:
            self.con.execute("ROLLBACK")
            raise

    def drop(self, evs):
        if not evs:
            return
        self.con.execute("BEGIN IMMEDIATE")
        for e in evs:
            self.con.execute("DELETE FROM ev WHERE ev=?", (e,))
        self.con.execute("COMMIT")

    def rows(self, events, bad):
        """The cached rows of these events, in this order (a generator). An unreadable event goes to `bad` and stops
        the assembly (BadEvent)."""
        for e in events:
            r = self.con.execute("SELECT rows FROM ev WHERE ev=?", (e,)).fetchone()
            try:
                rows = _unpack(r[0])
                if not isinstance(rows, list):
                    raise TypeError(type(rows).__name__)
            except Exception as ex:                     # noqa: BLE001 - zlib / pickle / type: the event is read again
                bad.append(e)
                raise BadEvent(e) from ex
            yield from rows

    def close(self):
        if self.con is not None:
            self.con.close()
            self.con = None


class BadEvent(Exception):
    pass


# --------------------------------------------------------------------------------------------------------- the run
def assembly_estimate(cache, budget_s=None):
    """Seconds to reserve for one league's assembly: 1.25 x the last measured one + 5 s; before the first, the cached
    rows x UNMEASURED_S_PER_ROW (conservative: ~2-4x the 2x-season rehearsal's and the live NFL rate), at most half the
    budget (a guess must never hold a league's first assembly back for good)."""
    last = cache.meta("assemble_s")
    if last is not None:
        return ASSEMBLY_PAD * float(last) + ASSEMBLY_PAD_S
    n = cache.con.execute("SELECT COALESCE(SUM(n), 0) FROM ev").fetchone()[0]
    est = n * UNMEASURED_S_PER_ROW + ASSEMBLY_PAD_S
    return min(est, 0.5 * budget_s) if budget_s else est


def history_per_event(cache):
    """Mean seconds per event read in earlier runs (the checkpoint keeps each event's read time), or None."""
    r = cache.con.execute("SELECT AVG(read_s) FROM ev WHERE read_s IS NOT NULL").fetchone()
    return float(r[0]) if r and r[0] is not None else None


def _rss():
    try:
        from .worker import rss_mb
        return rss_mb()
    except Exception:                                   # noqa: BLE001
        return None


def run(con, leagues, budget_s=None, t0=None, stage_s=None, write_stages=None):
    """Bring every league's checkpoint up to date within budget_s (None = no limit) and publish the leagues whose
    events are all current. leagues: in priority order (worker._ledger_order - oldest results.json first).
    write_stages(stage_s, finished, extra): the stages file. -> {"results": {lg: {"rows", "settled_by_model"}} for the
    published leagues, "ledger": {lg: progress}}."""
    from . import snapshots
    t0 = time.time() if t0 is None else t0
    stage_s = [] if stage_s is None else stage_s
    deadline = (t0 + budget_s) if budget_s else None
    key = rules_key()
    caches, st, pending, current, hist = {}, {}, {}, {}, {}

    def stages(finished):
        if write_stages:
            write_stages(stage_s, finished, {"mode": "incremental", "version": VERSION, "budget_s": budget_s,
                                             "rss_mb": _rss(), "ledger": st})
    try:
        all_leagues, leagues = leagues, []
        for lg in all_leagues:                          # discovery: what changed since the checkpoint
            t = time.time()
            try:
                c = caches[lg] = Cache(lg, key).open()
                dtm = {}
                cur = event_sigs(con, lg, dtm)
                have = c.sigs()
                gone = sorted(set(have) - set(cur))
                c.drop(gone)
            except Exception as e:                      # noqa: BLE001 - one league's error never stops the other
                st[lg] = {"error": f"discovery: {type(e).__name__}: {str(e)[:200]}", "complete": False,
                          "published": False}
                continue
            leagues.append(lg)
            pending[lg] = [e for e in sorted(cur) if have.get(e) != cur[e]]
            current[lg] = cur
            st[lg] = {"events": len(cur), "pending_before": len(pending[lg]), "processed": 0, "removed": len(gone),
                      "pending_left": len(pending[lg]), "reset": c.reset, "complete": False, "published": False,
                      "discover_s": round(time.time() - t, 2), "read_s": 0.0, "rows_read": 0, "bad_events": 0,
                      "slowest_event_s": 0.0, "discover": dtm}
            hist[lg] = history_per_event(c)
        stages(False)

        # event reads: the league with the least time spent this run goes next (one event at a time). Before each,
        # the time for the assemblies is held back - of every league that could still finish its reads this run
        failed = set()                                  # a league whose event read raised: left for the next run

        def per_event(x):
            """This run's mean read time of the league, else its checkpoint history, else this run's overall mean."""
            if st[x]["processed"]:
                return st[x]["read_s"] / st[x]["processed"]
            if hist.get(x) is not None:
                return hist[x]
            done = sum(st[y]["processed"] for y in leagues)
            return sum(st[y]["read_s"] for y in leagues) / done if done else 0.0

        def reserve(now):
            """The assemblies to hold time back for: of the leagues that can finish their reads AND assemble in the
            time left (a league that cannot finish this run gets no reservation - it would only stall the reads)."""
            left = max(0.0, deadline - now)
            tot = 0.0
            for x in leagues:
                if x in failed:
                    continue
                a = assembly_estimate(caches[x], budget_s)
                if per_event(x) * len(pending[x]) + a <= left:
                    tot += a
            return tot
        read_any = False
        while any(pending[lg] for lg in leagues if lg not in failed):
            lg = min((x for x in leagues if pending[x] and x not in failed),
                     key=lambda x: (st[x]["read_s"], leagues.index(x)))
            if deadline is not None:
                now = time.time()
                if now + per_event(lg) > deadline - reserve(now):
                    if read_any or now + per_event(lg) > deadline:
                        break                           # a run always reads one event while it has the time
            ev = pending[lg][0]
            t = time.time()
            try:
                rows = event_rows(con, lg, ev)
            except Exception as e:                      # noqa: BLE001 - like the full rebuild: one league's error
                failed.add(lg)                          # never stops the other
                st[lg]["error"] = f"{ev}: {type(e).__name__}: {str(e)[:200]}"
                stages(False)
                continue
            dt = time.time() - t
            caches[lg].put(ev, current[lg][ev], rows, dt)
            read_any = True
            pending[lg].pop(0)
            s = st[lg]
            s["processed"] += 1
            s["pending_left"] = len(pending[lg])
            s["read_s"] = round(s["read_s"] + dt, 3)
            s["rows_read"] += len(rows)
            s["slowest_event_s"] = max(s["slowest_event_s"], round(dt, 3))
            stages(False)

        # assembly: every league whose events are all current
        out = {}
        for lg in leagues:
            s, c = st[lg], caches[lg]
            if pending[lg]:
                continue
            fp = assembly_fp(key, current[lg])
            if unchanged_skip_on():                     # sched-sweep-1212: nothing it is made of changed
                t = time.time()
                same = _unchanged(con, lg, c, fp)
                if same is not None:
                    out[lg] = same
                    s.update(complete=True, published=True, unchanged=True, unchanged_check_s=round(time.time() - t, 2))
                    stage_s.append([f"results:{lg}:unchanged", round(time.time() - t0, 1)])
                    stages(False)
                    continue
            est = assembly_estimate(c, budget_s) if deadline is not None else 0.0
            if deadline is not None and time.time() + est > deadline:
                s["assembly_deferred"] = True           # all current, no time left: published by the next run
                if est > budget_s:                      # ... unless the budget is below the assembly time: ops must see it
                    s["assembly_over_budget_s"] = round(est, 1)
                continue
            t = time.time()
            bad, tm = [], {}
            try:
                out[lg] = snapshots.write_results_from_rows(con, lg, c.rows(sorted(current[lg]), bad), timings=tm)
            except BadEvent:
                c.drop(bad)
                s["bad_events"] = len(bad)
                s["pending_left"] = len(bad)
                stages(False)
                continue
            except Exception as e:                      # noqa: BLE001 - the previous file stays
                s["error"] = f"assembly: {type(e).__name__}: {str(e)[:200]}"
                stages(False)
                continue
            s.update(complete=True, published=True, assemble_s=round(time.time() - t, 2), **tm)
            sha = _file_sha(snapshots.snap_root() / lg / "results.json")
            c.con.execute("BEGIN IMMEDIATE")
            c.set_meta("assemble_s", round(time.time() - t, 2))
            c.set_meta("published_at", snapshots.now_utc())
            if (out[lg].get("astra") or {}).get("status", "ok") != "ok":
                fp = ""  # Retry failed diagnostics with the next ledger, even without a new settlement.
            c.set_meta("assembled_fp", fp)              # sched-sweep-1212: what the unchanged skip compares
            c.set_meta("published_sha", sha or "")
            c.con.execute("COMMIT")
            stage_s.append([f"results:{lg}", round(time.time() - t0, 1)])
            stages(False)
        for lg in leagues:
            st[lg]["complete"] = bool(st[lg].get("published"))
        stages(True)
        return {"results": out, "ledger": st}
    finally:
        for c in caches.values():
            c.close()
