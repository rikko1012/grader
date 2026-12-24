"""ns-shadow-1: bounded shadow capture + settlement runner for the seven hidden new sports. Never member-visible.

    python -m sports.new_sports.shadow [--root DIR] [--max-offers N] [--max-settle N] [--budget-s S] [--max-rss-mb MB]

Gated: unless SCOUT_NEW_SPORTS_SHADOW == '1' it prints {"status": "disabled"} and exits 0 having written NOTHING (no
directory, no database, no report). When on, one bounded invocation against <root> (default DATA_DIR/new_sports):

  1. capture  reads the stored offer snapshots exactly as preview.py does (<sport>/offers.json and
              <sport>/underdog-offers.json, refused when older than SNAPSHOT_FRESH_S); for each offer whose start is still in
              the future and whose identity resolves (identity.resolve over discover.load, as preview.py), writes an
              forecast receipt (forecast.VERSION) with forecast.capture. Idempotent: the receipt id binds the offer revision / quote, the
              forecast version + artifact and the inputs hash, so a rerun writes nothing new. A quote attempted within
              RECAPTURE_MIN_S (last attempt, kept in the ledger) is not re-forecast, which bounds receipt growth.
              Fairness: the forecast slots are dealt ROUND-ROBIN across sports (in NEED order within a sport, below),
              starting from a durable per-run rotating sport cursor, and sports are processed in that rotated order, so
              neither a busy first sport nor a slow one can starve a later sport (of slots or of the time budget).
              ns-estimates-1212 (owner 2026-12-12 "make sure their grading logic is connected for model estimates"): coverage
              scales to EVERY current offer across runs.
                need order   within a sport, an offer's current quote that was NEVER attempted comes first (soonest start
                             first), then re-confirmations of ok forecasts (oldest attempt first: the member board drops a
                             forecast FORECAST_MAX_AGE_S after its last confirmation), refusals last (oldest attempt first).
                             In CBB only, prevent tonight's expired forecasts waiting behind tomorrow's lines. See
                             _college_order. No extra turns, relaxed confirmation age or extra cross-sport slots.
                             Before, candidates were ordered by start alone and every attempt was eligible again after
                             RECAPTURE_MIN_S, so the soonest offers took the slots back every hour and the later ones were
                             never reached (a 2,000-line CBB board had 7 estimates).
                time share   max_offers (MAX_OFFERS) is only an outer bound: the run's time budget bounds the work. Each sport
                             in the rotated order gets an equal share of the capture time still left (unused time flows on to
                             the next sport), and inside its share it forecasts as many of its candidates as fit, so the
                             per-sport fixed cost (one population load + its priors) is paid once for many offers.
              Every attempt records its outcome status in the ledger (table capture_outcomes, beside capture_attempts);
              report capture_by_sport splits the capture counts per sport.
  2. settle   a durable settlement queue in the ledger, one row per FULL forecast identity (sport, platform, offer id,
              resolved event, resolved player, stat, scope, line, offered side set), fed from forecast receipts through
              a rowid cursor in bounded pages (QUEUE_PAGE ids + side sets per run; never all payloads). Due rows are taken
              by next_due (oldest first, bounded by max_settle) and only their payloads are read. Every offered side is
              settled with settle.settle_from_history and appended with settle.record (unchanged reads write nothing; a
              later pending never replaces a decided receipt). Nothing is dropped: pending rows retry with a backoff
              capped at RETRY_PENDING_S[-1] (72 h) and are never archived; decided rows are re-read for late corrections
              with a backoff capped at RECHECK_DECIDED_S[-1] (7 d) while they are live, i.e. until receipt_archive.QUEUE_DAYS
              (60 d) after start. After that they are sealed into the archive and revisited by a ROUND-ROBIN SWEEP of
              SWEEP_PER_RUN (100) archived picks per run with a durable cursor. The sweep runs FIRST in the settle phase
              inside a reserved SWEEP_SHARE (20%) of the budget, so a live backlog cannot starve it; live due rows get the
              rest. ceil(archived / 100) runs (report archive_sweep.ideal_min_revisit_runs; e.g. 100k archived picks at one
              run per 300 s -> ~3.5 days, growing with the archive) is an IDEAL MINIMUM, not a guarantee: a run under
              budget pressure checks fewer rows; archive_sweep.rows_checked / cursor_from / cursor report the actual
              progress. A correction is appended once (settle.record reads the archived chain), unchanged reads write
              nothing. Measured: 100 archived picks (200 sides) per run at 60k archived rows ~3.8 s, 32 MB peak (Windows,
              synthetic, no finals). The report carries queue_overdue /
              queue_oldest_due / queue_rows so saturation is visible (at 300 per 5-min run the tails saturate near
              ~250k permanently pending rows).

Storage (ns-shadow-2): each store (forecast receipts, settlement receipts, ledger) has its own cap (STORE_CAPS_MB),
measured on LIVE pages (receipt_archive.live_bytes; freed pages are reused, the files are never VACUUMed). Every run first
recovers any interrupted rotation (receipt_archive.recover), then, for a store at ROTATE_AT of its cap, seals ONE bounded
segment of its closed rows (receipt_archive.rotate: seal -> read back and verify every row hash -> delete those rows and
append the manifest entry in one transaction), inside ARCHIVE_SHARE of the budget and the RSS guard; one segment per run
is re-hashed against the manifest (round robin) and a mismatch stops the run as storage_corrupt. Readers read through the
manifest (forecast payloads by rowid, settlement history / previous receipt by side). Pending settlements and unsettled
forecasts never leave the live store; decided queue rows leave after receipt_archive.QUEUE_DAYS and are then rechecked by
the round-robin archive sweep (above), not by the 7-day backoff. Rotation holds a per-root OS lock (a second process skips
with archive.status 'locked') and fails closed on any fsync error before deleting. At ARCHIVE_AT of a cap the runner still stops writing to that store and reports
'archive_required' (nothing closed is left to archive, or the disk reserve refused).

Bounded: at most max_offers forecasts and max_settle settlements per run, a wall-time budget (capture may use
CAPTURE_SHARE of it), an RSS guard checked before every offer, and the store states above. Fail closed per offer and per
phase: an exception is recorded in the report and the run moves on. Exit 0 with a JSON report line (stdout and
<root>/shadow-runs.jsonl) unless storage is corrupt (sqlite DatabaseError proper, not 'locked'), which stops with exit 2.

A supplied clock (--now) exists for rehearsals only: it is stamped into every receipt (shadow.clock 'supplied', never scored
by NS-REL-3) and refused on the default data directory.
"""
import argparse
import gc
import json
import os
import sqlite3
import sys
import time
from array import array
from collections import Counter
from contextlib import closing, ExitStack
from datetime import datetime, timedelta, timezone
from pathlib import Path

from . import receipt_archive

ENV_FLAG = "SCOUT_NEW_SPORTS_SHADOW"
RUNNER = "ns-shadow-2"                # ns-shadow-1 + sealed-segment archive; archived decided picks rechecked by the sweep
MAX_OFFERS = 2000                     # outer bound only (ns-estimates-1212; was 400): the time budget bounds a run
MAX_SETTLE = 300
BUDGET_S = 120.0
CAPTURE_SHARE = 0.7
CANDIDATE_SHARE = 0.3                 # the cheap candidate pass (discovery + offer preselection) stops at this share
OFFER_FILE_MAX_BYTES = 16 * 1024 * 1024   # a snapshot file above this is never read (10,000 rows x ~1 KB fits easily)
RSS_EVERY = 64                        # cheap pass: the RSS guard is sampled every RSS_EVERY offers (clock every offer)
MAX_RSS_MB = 280.0
STORE_CAPS_MB = {"forecasts": 512.0, "settlements": 256.0, "ledger": 128.0}
ARCHIVE_AT = 0.9
SWEEP_PER_RUN = 100                   # archived decided picks re-settled per run (round robin, durable cursor)
SWEEP_SHARE = 0.2                     # the sweep runs FIRST in the settle phase with its own reserved slice of the budget
ROTATE_AT = 0.6                       # a store at this share of its cap seals one segment of closed rows per run
ARCHIVE_SHARE = 0.15                  # the archive step stops at this share of the run budget
SNAPSHOT_FRESH_S = 1800
SUMMARY_SLACK_S = 30.0                # ns-refusals-1212: the coverage table may run until budget_s + this (kill at 180 s)
RECAPTURE_MIN_S = 3600
SETTLE_AFTER_S = 3 * 3600
QUEUE_PAGE = 2000
RETRY_PENDING_S = (1800, 3600, 3 * 3600, 6 * 3600, 24 * 3600, 72 * 3600)
RECHECK_DECIDED_S = (6 * 3600, 24 * 3600, 72 * 3600, 7 * 86400)
REPORT = "shadow-runs.jsonl"
REPORT_MAX_BYTES = 2 * 1024 * 1024
LEDGER = "shadow-ledger.db"
SNAPSHOTS = (("prizepicks", "offers.json"), ("underdog", "underdog-offers.json"))
OFFER_KEYS = ("sport", "platform", "offer_id", "event_id", "player_id", "player", "team", "opponent", "stat", "scope", "line",
              "variant", "start", "sides", "revision", "observed_at", "source_updated_at")


class StorageCorrupt(Exception):
    pass


# Keep the exact count mass for the private probability calculation. 2000 live
# receipts with unbounded Python float lists would compete with history reads.
# Only eligible two-sided quotes need it. Overflow stays on the normal, bounded
# receipt reader, never a permanently sealed point-only shortcut.
WORKLOAD_MASS_BYTES = 4 * 1024 * 1024


def _queue_workload(queue, compact, result, title, remaining):
    quote = result.get("quote") or {}
    if quote.get("variant") != "standard" or set(quote.get("sides") or ()) != {"over", "under"}:
        return remaining
    mass = result.get("pmf")
    if (not isinstance(mass, (list, tuple)) or not 1 <= len(mass) <= 4096
            or len(mass) * 8 > remaining or not all(type(x) in (float, int) and 0 <= x <= 1 for x in mass)):
        return None
    packed = array("d", mass)
    size = len(packed) * packed.itemsize
    if size > remaining:
        return None
    rates = [{"shrunk_rate": p.get("shrunk_rate")} for p in result.get("prior") or []]
    queue.append(({**compact, "pmf": packed, "prior": rates}, title))
    return remaining - size


def corrupt(exc):
    """Corruption ('file is not a database', 'malformed') is sqlite3.DatabaseError itself; locked / busy are subclasses."""
    return type(exc) is sqlite3.DatabaseError


def rss_mb():
    try:
        with open("/proc/self/status") as f:
            for line in f:
                if line.startswith("VmRSS:"):
                    return int(line.split()[1]) / 1024.0
    except OSError:
        pass
    try:
        import psutil
        return psutil.Process().memory_info().rss / 1e6
    except Exception:                                   # noqa: BLE001
        return None


def peak_rss_mb():
    """Process peak resident set (Linux VmHWM; Windows peak working set), None when unknown."""
    try:
        with open("/proc/self/status") as f:
            for line in f:
                if line.startswith("VmHWM:"):
                    return int(line.split()[1]) / 1024.0
    except OSError:
        pass
    try:
        import psutil
        info = psutil.Process().memory_info()
        return getattr(info, "peak_wset", None) and info.peak_wset / 1e6
    except Exception:                                   # noqa: BLE001
        return None


def _iso(d):
    return d.astimezone(timezone.utc).isoformat()


def _size_mb(path):
    """File bytes on disk (MB): reported only. Capacity decisions use _live_mb."""
    return sum(p.stat().st_size for p in (Path(path), Path(str(path) + "-wal")) if p.exists()) / 1e6


def _live_mb(path, connection=None):
    try:
        return receipt_archive.live_bytes(path, connection=connection) / 1e6
    except sqlite3.DatabaseError as exc:
        if corrupt(exc):
            raise StorageCorrupt(f"store size: {exc}") from exc
        raise


def _ledger(path):
    """Operational state only (not receipts): capture attempts, cursors, the settlement queue."""
    con = sqlite3.connect(path, timeout=5)
    con.execute("CREATE TABLE IF NOT EXISTS capture_attempts(offer_key TEXT NOT NULL, quote_hash TEXT NOT NULL,"
                " last_attempt TEXT NOT NULL, PRIMARY KEY(offer_key, quote_hash))")
    # ns-estimates-1212: the outcome (forecast status) of the last attempt of each offer key + quote, so re-confirmations of ok
    # forecasts go before refusals. Its own table: capture_attempts keeps its exact 3-column shape (member.py and older writers
    # read / write it as is); an attempt without an outcome row (written before this table) reads as a re-confirmation.
    con.execute("CREATE TABLE IF NOT EXISTS capture_outcomes(offer_key TEXT NOT NULL, quote_hash TEXT NOT NULL,"
                " status TEXT NOT NULL, at TEXT NOT NULL, PRIMARY KEY(offer_key, quote_hash))")
    con.execute("CREATE TABLE IF NOT EXISTS cursors(name TEXT PRIMARY KEY, value TEXT NOT NULL)")
    con.execute("CREATE TABLE IF NOT EXISTS settle_queue(qkey TEXT PRIMARY KEY, forecast_rowid INTEGER NOT NULL,"
                " start TEXT NOT NULL, next_due TEXT NOT NULL, attempts INTEGER NOT NULL, decided INTEGER NOT NULL)")
    con.execute("CREATE INDEX IF NOT EXISTS settle_due ON settle_queue(next_due, qkey)")
    con.commit()
    return con


def _cursor(led, name, default):
    row = led.execute("SELECT value FROM cursors WHERE name=?", (name,)).fetchone()
    return row[0] if row else default


def _set_cursor(led, name, value):
    with led:
        led.execute("INSERT OR REPLACE INTO cursors VALUES(?,?)", (name, str(value)))


def queue_key(sport, platform, offer_id, event_id, player_id, stat, scope, line, sides):
    return json.dumps([sport, platform, str(offer_id), event_id, player_id, stat, scope, line, sorted(sides or ())],
                      separators=(",", ":"))


# ---------------------------------------------------------------- inputs

def read_offers(root, sport, now, counts):
    """Fresh snapshot offers of one sport (preview.py's files and freshness rule); a bad snapshot is a counted reason.
    Bounded read: a file above OFFER_FILE_MAX_BYTES is refused from its size alone (snapshot_oversize), never parsed."""
    from .identity import instant
    out = []
    for platform, name in SNAPSHOTS:
        path = Path(root) / sport / name
        if not path.exists():
            continue
        try:
            if path.stat().st_size > OFFER_FILE_MAX_BYTES:
                counts[f"snapshot_oversize:{platform}"] += 1
                continue
            board = json.loads(path.read_text(encoding="utf-8"))
            if board.get("sport") != sport:
                raise ValueError("snapshot sport mismatch")
            age = (now - instant(board["built_at"])).total_seconds()
            offers = board.get("offers") or []
            if not isinstance(offers, list) or len(offers) > 10000:
                raise ValueError("snapshot row bound")
        except Exception:                               # noqa: BLE001 - rewritten every cycle by the collector
            counts[f"snapshot_unreadable:{platform}"] += 1
            continue
        if not 0 <= age <= SNAPSHOT_FRESH_S:
            counts[f"snapshot_stale:{platform}"] += len(offers)
            continue
        out.extend(o for o in offers if isinstance(o, dict))
    return out


def need_key(start, key, last_attempt, last_status):
    """Need order inside one sport (smallest first): never-attempted current quotes by start; then re-confirmations of ok
    forecasts, oldest attempt first; refusals last, oldest attempt first. Every tier ends on (start, key): deterministic."""
    if last_attempt is None:
        return (0, "", start, key)
    return (2 if last_status not in (None, "ok") else 1, last_attempt, start, key)


def _college_order(need, start, at, observed, last_status):
    """Use CBB's last possible refresh before tip for quotes at risk.

    An unchanged offer can be attempted only once in RECAPTURE_MIN_S.
    In that last window, consider fresh first attempts and successful
    forecasts due to expire before tip. Preserve the normal order for
    refusals and still-valid forecasts. Within a tip, first attempts win.
    """
    if not 0 < (start - at).total_seconds() <= RECAPTURE_MIN_S:
        return need
    from .identity import instant
    from .member import FORECAST_MAX_AGE_S, QUOTE_MAX_AGE_S
    try:
        if not 0 <= (at - instant(observed)).total_seconds() <= QUOTE_MAX_AGE_S:
            return need
        if need[0] and (last_status != "ok" or (start - instant(need[1])).total_seconds() <= FORECAST_MAX_AGE_S):
            return need
    except (TypeError, ValueError, OverflowError):
        return need
    return (-1, need[2], need[1], need[3])


def _int_cursor(led, name):
    try:
        return int(float(_cursor(led, name, "0")))
    except (TypeError, ValueError):
        return 0


def _note_skipped(led, active, first, attempted, outcomes, report):
    """svc-1220 (NS-6): skipped_runs:<sport> counts the runs in a row in which a sport with chosen quotes got NO attempt
    because the capture budget ran out while another sport went first. Its first turn (`first`) or any attempt clears it.
    A busy ledger keeps the previous value."""
    for sport in sorted(active):
        prev = _int_cursor(led, f"skipped_runs:{sport}")
        if sport == first or attempted[sport]:
            nxt = 0
        elif outcomes[sport, "not_attempted_budget"]:
            nxt = prev + 1
        else:
            continue                                # stopped for memory / archive / a crash: not a budget skip
        if nxt != prev:
            try:
                _set_cursor(led, f"skipped_runs:{sport}", nxt)
            except sqlite3.OperationalError as exc:
                report["skipped_runs_error"] = type(exc).__name__


def _resume_unserved(sports, cursor, queues, outcomes):
    """Advance past an entirely served prefix only when the next active
    slate got no attempts due to the capture deadline. A newly active sport
    keeps its place. Any partial, refused or capped queue keeps its turn.
    """
    resume = cursor
    for offset in range(len(sports) - 1):  # never lap the original first sport
        i = (cursor + offset) % len(sports)
        sport = sports[i]
        size = len(queues.get(sport, ()))
        if not size:
            continue
        if outcomes[sport, "not_attempted_budget"] == size:
            return resume
        if (outcomes[sport, "not_attempted_max_offers"] or
                outcomes[sport, "inserted:ok"] + outcomes[sport, "duplicate:ok"] != size):
            break
        if resume == i:
            resume = (i + 1) % len(sports)
    return cursor


def deal_round_robin(queues, order, limit):
    """queues: {sport: [items most needed first]}. One item per sport per round, sports in `order`, until `limit`."""
    picked, idx = [], {s: 0 for s in order}
    while len(picked) < limit:
        took = False
        for s in order:
            q = queues.get(s) or []
            if idx[s] < len(q) and len(picked) < limit:
                picked.append(q[idx[s]])
                idx[s] += 1
                took = True
        if not took:
            break
    return picked


# Dec 15. A store could fill before the first settled event aged into its
# archive window. Use only existing spare space. Do not relax retention,
# archive verification, or the 90% write stop. Keep starting rotation at the
# old level, including when the active ceiling has grown.
HOT_CAPS_MB = {"forecasts": 6144.0, "settlements": 1024.0, "ledger": 512.0}


def _run_limits(root, env, explicit):
    import shutil

    caps = {**STORE_CAPS_MB, **(explicit or {})}
    if explicit is not None or str(env.get("NS_RECEIPT_HEADROOM_1215", "1")).strip().lower() in {
            "0", "off", "no", "false"}:
        return caps
    from .. import disk_room
    try:
        usage = shutil.disk_usage(root)
    except OSError:
        return caps
    # Reserve whichever is greater: 20% of the file system, or 8 GB.
    # Budget the ENTIRE extended allowance conservatively on every run.
    # A shrinking or unknown volume automatically loses the extension.
    if (0 < usage.free <= usage.total
            and usage.free - max(8_000_000_000, usage.total * 0.2) >= sum(HOT_CAPS_MB.values()) * 1e6):
        caps = HOT_CAPS_MB.copy()
    # storage-room-1222: a share of the real disk. The step above went from 6144 MB straight back to 512 when the room fell
    # under it; this one slides down to the size already stored.
    space = disk_room.room(root, env)
    if space[0]:
        for store, name in _store_files().items():
            try:
                live = _live_mb(Path(root) / name) or 0.0
            except StorageCorrupt:                      # the run itself meets the damaged store and reports storage_corrupt
                continue
            caps[store] = round(max(caps[store], disk_room.limit(live * 1e6, store, space) / 1e6), 3)
    return caps


def _store_files():
    from . import forecast, settle
    return {"forecasts": forecast.DB_NAME, "settlements": settle.DB_NAME, "ledger": LEDGER}


# ---------------------------------------------------------------- the run

def run(root, *, now=None, env=None, max_offers=MAX_OFFERS, max_settle=MAX_SETTLE, budget_s=BUDGET_S,
        max_rss_mb=MAX_RSS_MB, store_caps_mb=None, rss=rss_mb, clock=time.monotonic, sports=None):
    """One bounded invocation. -> report dict (status 'disabled' writes nothing)."""
    env = os.environ if env is None else env
    if env.get(ENV_FLAG) != "1":
        return {"job": RUNNER, "status": "disabled"}
    from . import discover, forecast, identity, settle, shadow_population
    from .catalog import NEW_SPORTS
    root = Path(root)
    caps = _run_limits(root, env, store_caps_mb)
    t0 = clock()
    supplied = now is not None
    at = identity.instant(now) if supplied else datetime.now(timezone.utc)
    at_iso = _iso(at)
    clock_name = "supplied" if supplied else "wall"
    cap, stl, errors = Counter(), Counter(), []
    feedback = []
    opponent_outcomes = []
    workload_rows, workload_outcomes = [], []
    arrival_hints = []
    by_sport = Counter()                                  # (sport, outcome) -> n: the per-sport split of `cap`
    report = {"job": RUNNER, "status": "ok", "now": at_iso, "clock": clock_name,
              "forecast_version": forecast.VERSION, "artifact_sha256": forecast.ARTIFACT_SHA256,
              "settle_version": settle.VERSION, "limits": {"max_offers": max_offers, "max_settle": max_settle,
                                                           "budget_s": budget_s, "max_rss_mb": max_rss_mb,
                                                           "store_caps_mb": caps},
              "store_caps_mb": caps,
              "store_write_stop_mb": {k: round(v * ARCHIVE_AT, 3) for k, v in caps.items()}}
    paths = {"forecasts": root / forecast.DB_NAME, "settlements": root / settle.DB_NAME, "ledger": root / LEDGER}
    fpath, spath, lpath = paths["forecasts"], paths["settlements"], paths["ledger"]
    archive = []
    stop = None
    elapsed = [0.0]                                       # the last clock reading of guard() (seconds since t0)

    def full(store, connection=None):
        if _live_mb(paths[store], connection) >= caps[store] * ARCHIVE_AT:
            if store not in archive:
                archive.append(store)
            return True
        return False

    def guard(share, memory=True):
        nonlocal stop
        elapsed[0] = clock() - t0
        if elapsed[0] >= budget_s * share:
            return "budget"
        if not memory:
            return None
        mb = rss()
        if mb is None:
            report["rss_unknown"] = True
            return None
        report["rss_mb_max"] = round(max(report.get("rss_mb_max") or 0.0, mb), 1)
        if mb > max_rss_mb:
            stop = "memory"
            return "memory"
        return None

    def fail(counter, where, exc, key):
        if corrupt(exc):
            raise StorageCorrupt(f"{where}: {exc}")
        counter[f"error:{type(exc).__name__}"] += 1
        if len(errors) < 20:
            errors.append({"phase": where, "key": key, "error": type(exc).__name__, "message": str(exc)[:200]})

    def capture_phase():
        mass_remaining = WORKLOAD_MASS_BYTES
        all_sports = list(sports or NEW_SPORTS)
        pops = shadow_population.RunPopulations(root, at_iso, clock=time.monotonic)
        with closing(_ledger(lpath)) as led, ExitStack() as handles:
            keepalive = None
            pending = []

            def commit_attempts():
                # Only after successful durable capture. A crash before commit
                # retries up to 16 idempotent receipts. No locks during inference.
                if pending:
                    with led:
                        led.executemany("INSERT OR REPLACE INTO capture_attempts VALUES(?,?,?)",
                                        [(k, h, at_iso) for k, h, _ in pending])
                        led.executemany("INSERT OR REPLACE INTO capture_outcomes VALUES(?,?,?,?)",
                                        [(k, h, status, at_iso) for k, h, status in pending])
                    pending.clear()

            rot = int(_cursor(led, "capture_sport", "0")) % len(all_sports)
            order = all_sports[rot:] + all_sports[:rot]
            report["capture_order"] = order
            led.execute("DELETE FROM capture_attempts WHERE last_attempt<?", (_iso(at - timedelta(days=30)),))
            led.execute("DELETE FROM capture_outcomes WHERE at<?", (_iso(at - timedelta(days=30)),))
            led.commit()
            # (a) cheap pass: started / unresolved / recently attempted never take a forecast slot. It honours the run
            # budget (CANDIDATE_SHARE) and the RSS guard before every sport and every offer (RSS every RSS_EVERY offers),
            # reads offer files only below OFFER_FILE_MAX_BYTES, keeps at most max_offers candidates per sport, and resumes
            # each sport's scan from a durable per-sport offset, so a tiny budget cannot re-examine the same prefix forever.
            queues, dropped = {}, 0
            schedule_changes = {}
            for sport in order:
                halt = None if stop else guard(CANDIDATE_SHARE)
                if stop or halt:
                    cap[f"not_examined_{stop or halt}:sport"] += 1
                    continue
                offers = read_offers(root, sport, at, cap)
                if not offers:
                    continue
                halt = guard(CANDIDATE_SHARE)
                if halt:
                    cap[f"not_examined_{halt}"] += len(offers)
                    continue
                try:
                    events, players = discover.load(root / sport, at_iso)
                except Exception as exc:                # noqa: BLE001
                    fail(cap, "entities", exc, sport)
                    continue
                swaps = {}
                if sport == "cod":
                    from . import cod_slots
                    from .cod_maps import supplement
                    try:
                        players = supplement(root / sport, events, players, offers, at_iso)
                        swaps = cod_slots.paired(offers, events, players, at_iso)
                        from . import cod_recheck
                        schedule_changes = cod_recheck.changes(fpath, offers, events, players, at_iso)
                    except Exception as exc:
                        fail(cap, "supplement", exc, sport)
                by_event = {e.get("id"): e for e in events}
                # Reuse proof only inside this immutable event/roster snapshot.
                proofs = {}
                n = len(offers)
                first = int(_cursor(led, f"cheap_offset:{sport}", "0")) % n
                examined = 0
                for i in range(n):
                    halt = guard(CANDIDATE_SHARE, memory=(i % RSS_EVERY == 0))
                    if halt:
                        cap[f"not_examined_{halt}"] += n - i
                        break
                    examined += 1
                    offer = offers[(first + i) % n]
                    key = f"{sport}|{offer.get('platform')}|{offer.get('offer_id')}|{offer.get('line')}"
                    try:
                        if offer.get("sport") != sport:
                            cap["cross_sport_offer"] += 1
                            continue
                        start = identity.instant(offer["start"])
                        if start <= at:
                            cap["started"] += 1
                            by_sport[(sport, "started")] += 1
                            continue
                        # Same unsupported distributions/exposures as the frozen model.
                        # Keep view-only offers on the board without consuming forecast slots.
                        if (sport == "cod" and offer.get("stat") in ("kd_ratio","combo_kills")) or (sport in ("cfb", "nhl") and offer.get("platform") in ("underdog", "prizepicks") and (
                            offer.get("scope") != "full_game" or
                            offer.get("stat") not in forecast.MARKETS[sport] or
                            forecast.exposure_field(sport, offer["stat"])[0] in (
                                "distribution_unsupported", "missing_exposure")
                        )):
                            cap["unmodelled_market_period"] += 1
                            by_sport[(sport, "unmodelled_market_period")] += 1
                            continue
                        _, qhash, _ = forecast.quote_of(offer, at)
                        last = led.execute("SELECT a.last_attempt, o.status FROM capture_attempts a LEFT JOIN capture_outcomes o"
                                           " ON o.offer_key=a.offer_key AND o.quote_hash=a.quote_hash"
                                           " WHERE a.offer_key=? AND a.quote_hash=?", (key, qhash)).fetchone()
                        # Throttled on the last ATTEMPT, not the receipt time (an unchanged forecast stays one receipt).
                        if last and qhash not in schedule_changes and 0 <= (at - identity.instant(last[0])).total_seconds() < RECAPTURE_MIN_S:
                            cap["recent_capture"] += 1
                            by_sport[(sport, "recent_capture")] += 1
                            continue
                        proof = (swaps.get(cod_slots.person(offer)) if sport=="cod" else None)
                        proof = proof or identity.resolve(offer, events, players, now=at_iso, memo=proofs)
                        if not proof.get("resolved"):
                            cap[f"identity:{proof.get('reason')}"] += 1
                            by_sport[(sport, f"identity:{proof.get('reason')}")] += 1
                            continue
                        title = None
                        if sport == "cod":
                            title = ((by_event.get(proof["event_id"]) or {}).get("context") or {}).get("title_id")
                        q = queues.setdefault(sport, [])
                        need = need_key(start.isoformat(), key, last[0] if last else None, last[1] if last else None)
                        if sport == "cbb" and env.get("SPORTS_CBB_TIP_REFRESH", "1") == "1":
                            need = _college_order(need, start, at, offer.get("observed_at"), last[1] if last else None)
                        q.append((need, key, sport, offer, proof, title, qhash))
                        if len(q) >= 2 * max(1, max_offers):          # bounded: keep the max_offers most needed only
                            q.sort(key=lambda c: c[0])
                            for c in q[max_offers:]:
                                by_sport[(c[2], "not_attempted_max_offers")] += 1
                            dropped += len(q) - max_offers
                            del q[max_offers:]
                    except Exception as exc:            # noqa: BLE001 - one bad offer never stops the batch
                        fail(cap, "capture", exc, key)
                if examined < n:
                    _set_cursor(led, f"cheap_offset:{sport}", (first + examined) % n)
                del offers, events, players, by_event, proofs
            for q in queues.values():
                q.sort(key=lambda c: c[0])
            # (b) slots dealt round-robin from the rotated sport order; (c) processed sport by sport in that order, each
            # sport in need order inside its share of the capture time left (unused time flows on to the next sport).
            chosen = deal_round_robin(queues, order, max_offers)
            ids = {id(c) for c in chosen}
            for q in queues.values():
                for c in q:
                    if id(c) not in ids:
                        by_sport[(c[2], "not_attempted_max_offers")] += 1
            left = sum(len(q) for q in queues.values()) - len(chosen) + dropped
            if left:
                cap["not_attempted_max_offers"] += left
            # Prioritize a small, imminent CoD slate on its first attempt.
            # Keep round-robin allocation and the cold-read rotation intact.
            def urgent_cod(c):
                return (c[2] == "cod" and c[0][0] == 0 and (c[4].get("proof") or {}).get("delayed_slot")
                        and 0 < (min(identity.instant(c[4]["source_start"]),identity.instant(c[3]["start"]))-at).total_seconds() <= 3600)
            priority = any(urgent_cod(c) for c in chosen) and len(queues.get("cod", [])) <= 80
            # Keep the rotating first sport, then defer costly warmups until cheaper
            # slates have had a turn. Never postpone a league on its own first turn.
            ranked = [s for s in order if queues.get(s)]
            # svc-1220 (NS-6, live 2026-12-20 01:45 / 02:13Z: CBB not_attempted_budget 93 then 221, 0 forecasts, while
            # NHL inserted 32 / 191): a sport whose whole turn the capture budget skipped in the last run (the cold-warm
            # skip below or a spent share) and that the rotation rescue did not move first is OWED its first turn: the
            # oldest debt goes first this run - the same first turn every sport already gets in rotation (never skipped
            # on its warm cost; an urgent CoD slate still goes before it). The debt clears once the sport had that
            # first turn, whatever its outcome, so a population that never fits cannot hold the first place twice in a
            # row. Sport-agnostic; the population read deadline and RSS guard are unchanged. Rollback SCOUT_NS_OWED_TURN=0.
            owed_on = env.get("SCOUT_NS_OWED_TURN", "1") == "1"
            if ranked:
                ranked[1:] = sorted(ranked[1:],key=lambda s:float(_cursor(led,f"warm_seconds:{s}","0")) >= 20)
            if ranked and owed_on:
                debt = {s: _int_cursor(led, f"skipped_runs:{s}") for s in ranked[1:]}
                owed = max((s for s in ranked[1:] if debt[s] > 0), key=lambda s: debt[s], default=None)
                if owed is not None:
                    ranked.remove(owed)
                    ranked.insert(0, owed)
                    report["owed_turn"] = owed
            chosen.sort(key=lambda c: (-1 if priority and c[2] == "cod" else ranked.index(c[2]), c[0]))
            sports_left = Counter(c[2] for c in chosen)
            # Rotate past the first active sport, even if the process is killed
            # during an expensive cold read. Empty leagues should not give the
            # following league multiple first turns.
            first_active = chosen[0][2] if chosen else all_sports[rot]
            next_rot = (all_sports.index(first_active) + 1) % len(all_sports)
            _set_cursor(led, "capture_sport", next_rot)
            if owed_on and chosen and report.get("owed_turn") == first_active:
                # svc-1220 review: the debt is paid when the turn is GRANTED (beside the cursor write above), not after
                # the loop - a worker killed during the owed sport's cold read would otherwise keep the debt and put
                # the same sport first on every run, starving the rest
                try:
                    _set_cursor(led, f"skipped_runs:{first_active}", 0)
                except sqlite3.OperationalError as exc:
                    report["skipped_runs_error"] = type(exc).__name__
            current, done, share_end = None, 0, None
            attempted = Counter()                   # svc-1220: forecasts attempted per sport this run
            for need, key, sport, offer, proof, title, qhash in chosen:
                if sport != current:
                    # One sport's population (up to forecast.POPULATION_LIMIT rows, peak 231 MB measured at 54.6k rows)
                    # at a time: drop the previous sport's before loading the next (and store what the run learnt of it).
                    if current is not None:
                        pops.finish(current)
                    forecast._POP_CACHE.clear()
                    gc.collect()
                    if current is not None:
                        del sports_left[current]
                    current, share_end = sport, None
                halt = guard(CAPTURE_SHARE)
                if not halt and share_end is None:
                    remaining = budget_s * CAPTURE_SHARE - elapsed[0]
                    share_end = elapsed[0] + remaining / max(1, len(sports_left))
                    # Don't pay for a population that won't fit. A sport always
                    # gets its first turn regardless of the prior measurement.
                    cold = float(_cursor(led, f"warm_seconds:{sport}", "0"))
                    if sport != first_active and cold > 0 and remaining < cold * 1.15 + 2:
                        share_end = elapsed[0]
                        halt = "budget"
                elif not halt and elapsed[0] >= share_end:
                    halt = "budget"
                if halt:
                    cap[f"not_attempted_{halt}"] += 1
                    by_sport[(sport, f"not_attempted_{halt}")] += 1
                    continue
                if full("forecasts", keepalive) or full("ledger", led):
                    cap["archive_required"] += 1
                    by_sport[(sport, "archive_required")] += 1
                    continue
                try:
                    done += 1
                    attempted[sport] += 1
                    # ns-sweep-1212: the sport's population is pinned for the run and its priors come from the exact-key cache
                    # (shadow_population.RunPopulations): the population is read only when a forecast needs a prior that is
                    # not stored. Codex 483799e4's cold-read accounting stays: the read's cost (key read + any load, now
                    # inside the forecast) is recorded as warm_seconds:<sport> and extends this sport's share.
                    before = pops.spent(sport)
                    # Unlike the outer loop, this watchdog can stop a single
                    # season scan before the scheduler kills the entire worker.
                    pops.deadline = shadow_population.time.monotonic() + max(0, budget_s - elapsed[0])
                    pops.warm(sport)
                    try:
                        result = forecast.forecast_from_history(root, offer, proof, forecast_at=at_iso, title_id=title)
                    finally:
                        spent = pops.spent(sport) - before
                        if spent > 0.05:
                            _set_cursor(led, f"warm_seconds:{sport}", round(pops.spent(sport), 3))
                            if spent >= 1.0:
                                share_end = min(budget_s * CAPTURE_SHARE, share_end + spent)
                    result["shadow"] = {"runner": RUNNER, "clock": clock_name,
                                        "offer": {k: offer.get(k) for k in OFFER_KEYS}}
                    if sport == "cod" and title:
                        result["shadow"]["title_id"] = title
                    written = at_iso if supplied else _iso(datetime.now(timezone.utc))
                    if (proof.get("proof") or {}).get("delayed_slot") and identity.instant(written) >= min(identity.instant(proof["source_start"]),identity.instant(offer["start"])):
                        cap["started"] += 1
                        continue
                    if sport == "cod" and qhash in schedule_changes:
                        update = schedule_changes[qhash]
                        if identity.instant(written) >= identity.instant(update[2]):
                            cap["started"] += 1
                            continue
                        result = cod_recheck.bind(result, update, written)
                        if (result.get("detail") or {}) and result["status"] == "ok":
                            cap["cod_schedule_rechecked"] += 1
                    # Keep the WAL open until the batch ends. Each receipt still has
                    # its own durable commit; avoid a last-close checkpoint per quote.
                    if keepalive is None:
                        keepalive = handles.enter_context(closing(forecast._connect(fpath)))
                    outcome = forecast.capture(fpath, result, captured_at=written)
                    if result["status"] == "ok" and outcome == "inserted":
                        feedback.append(({k: v for k, v in result.items() if k not in ("inputs", "pmf", "prior")}, None))
                        if not supplied:
                            left = _queue_workload(workload_rows, feedback[-1][0], result, title, mass_remaining)
                            if left is None:
                                cap["workload_deferred_to_receipt"] += 1
                            else:
                                mass_remaining = left
                    cap[f"{outcome}:{result['status']}"] += 1
                    by_sport[(sport, f"{outcome}:{result['status']}")] += 1
                    pending.append((key, qhash, result["status"]))
                except shadow_population.ReadBudget:
                    # Do not mark attempted or write a partial forecast. This
                    # sport keeps its queue and the other rotations still run.
                    cap["not_attempted_budget"] += 1
                    by_sport[(sport, "not_attempted_budget")] += 1
                    share_end = 0
                except Exception as exc:                # noqa: BLE001 - one bad offer never stops the batch
                    fail(cap, "capture", exc, key)
                if len(pending) >= 16:
                    commit_attempts()
            commit_attempts()
            if owed_on:
                _note_skipped(led, {c[2] for c in chosen}, first_active, attempted, by_sport, report)
            # Only after all receipts commit. A crash still leaves the normal
            # first-turn rotation above. Do not change an urgent CoD turn.
            if (not stop and not archive and not priority and not errors and cap["not_attempted_budget"]
                    and not cap["not_examined_budget"] and not cap["not_examined_budget:sport"]
                    and env.get("SCOUT_NS_RESCUE_ROTATION", "1") == "1"):
                resume = _resume_unserved(all_sports, next_rot, queues, by_sport)
                if resume != next_rot:
                    try:
                        _set_cursor(led, "capture_sport", resume)
                        report["capture_resume"] = all_sports[resume]
                    except sqlite3.OperationalError as exc:
                        # A busy ledger still has its original resume position.
                        report["capture_resume_error"] = type(exc).__name__
            pops.close()
            for sp, st in pops.stats.items():
                report.setdefault("warm_s", {})[sp] = round(st["key_s"] + st["load_s"], 3)
            if pops.stats:
                report["population"] = pops.stats
                report["prior_cache_mb"] = pops.cache_mb()
            forecast._POP_CACHE.clear()
        report["forecasts_attempted"] = done

    def enqueue(led):
        """Feed the settlement queue from new forecast receipts: ids and side sets only, QUEUE_PAGE rows per run."""
        if not fpath.exists():
            return 0
        last = int(_cursor(led, "settle_rowid", "0"))
        with closing(sqlite3.connect(fpath.resolve().as_uri() + "?mode=ro", uri=True, timeout=5)) as con:
            page = con.execute("SELECT rowid, sport, platform, offer_id, event_id, player_id, stat, scope, line, start,"
                               " json_extract(payload, '$.quote.sides') FROM forecasts WHERE rowid>? ORDER BY rowid LIMIT ?",
                               (last, QUEUE_PAGE)).fetchall()
        if not page:
            return 0
        with led:
            for rowid, sp, pl, oid, eid, pid, stat, scope, line, start, sides in page:
                k = queue_key(sp, pl, oid, eid, pid, stat, scope, line, json.loads(sides) if sides else ())
                due = _iso(identity.instant(start) + timedelta(seconds=SETTLE_AFTER_S))
                led.execute("INSERT INTO settle_queue VALUES(?,?,?,?,0,0) ON CONFLICT(qkey) DO UPDATE SET"
                            " forecast_rowid=MAX(forecast_rowid, excluded.forecast_rowid)", (k, rowid, start, due))
            led.execute("INSERT OR REPLACE INTO cursors VALUES('settle_rowid', ?)", (str(page[-1][0]),))
        return len(page)

    def sweep_archived(led, settle_one):
        """Late corrections for ARCHIVED decided picks (queue rows sealed after receipt_archive.QUEUE_DAYS): a durable
        round-robin cursor (segment, _rowid) over the archived settle_queue rows re-settles up to SWEEP_PER_RUN of them
        per run; settle.record appends only a real correction (unchanged / kept write nothing). ceil(archived_rows /
        SWEEP_PER_RUN) runs per full pass is an IDEAL MINIMUM, not a guarantee: under budget or RSS pressure a run checks
        fewer rows, so a pass takes longer. The report's archive_sweep.rows_checked / cursor show actual progress."""
        sw = Counter()
        cur = json.loads(_cursor(led, "archive_sweep", '{"seg": 0, "rowid": 0, "cycles": 0}'))
        start_cur = dict(cur)
        taken, wrapped, total, halted = 0, False, 0, None
        # Reserved slice: the sweep runs BEFORE the live due rows and may use SWEEP_SHARE of the budget (and at most
        # SWEEP_PER_RUN rows), so a live backlog that exhausts the rest can never starve archived corrections.
        sweep_end = clock() + budget_s * SWEEP_SHARE
        while taken < SWEEP_PER_RUN and not halted:
            n, total, rows = receipt_archive.archived_queue_page(lpath, cur["seg"], cur["rowid"], SWEEP_PER_RUN - taken)
            if n == 0:
                break
            if not rows:
                if cur["seg"] + 1 < n:
                    cur = {**cur, "seg": cur["seg"] + 1, "rowid": 0}
                    continue
                if wrapped:
                    break
                cur, wrapped = {"seg": 0, "rowid": 0, "cycles": cur["cycles"] + 1}, True
                continue
            for _rowid, qkey, frowid in rows:
                halted = ("budget" if clock() >= sweep_end else None) or guard(1.0) \
                    or ("archive_required" if full("settlements") else None)
                if halted:
                    sw[f"not_attempted_{halted}"] += 1
                    break
                try:
                    settle_one(frowid, sw)
                except Exception as exc:                # noqa: BLE001
                    fail(sw, "sweep", exc, qkey)
                cur["rowid"] = _rowid
                taken += 1
        _set_cursor(led, "archive_sweep", json.dumps(cur, sort_keys=True))
        if total or taken:
            # ideal_min_revisit_runs is the floor (every run sweeping SWEEP_PER_RUN rows), NOT a guarantee: under budget
            # pressure a run checks fewer rows; rows_checked and the cursor are the actual progress of this run.
            report["archive_sweep"] = {"rows_checked": taken, "archived_rows": total, "cursor_from": start_cur,
                                       "cursor": cur, "ideal_min_revisit_runs": -(-total // SWEEP_PER_RUN) if total else 0,
                                       "outcomes": dict(sorted(sw.items()))}

    def settle_phase():
        report["settlements_attempted"] = 0
        if not fpath.exists() or stop:
            return
        settled = 0
        with closing(_ledger(lpath)) as led:
            if full("ledger"):
                stl["archive_required"] += 1
                return
            report["queue_fed"] = enqueue(led)
            due = led.execute("SELECT qkey, forecast_rowid, start, attempts FROM settle_queue WHERE next_due<=?"
                              " ORDER BY next_due, qkey LIMIT ?", (at_iso, max_settle)).fetchall()
            report["queue_due_taken"] = len(due)
            # Saturation signal: rows already due (incl. those this run takes) and the oldest due time.
            overdue, oldest = led.execute("SELECT COUNT(*), MIN(next_due) FROM settle_queue WHERE next_due<=?",
                                          (at_iso,)).fetchone()
            report["queue_overdue"], report["queue_oldest_due"] = overdue, oldest
            report["queue_rows"] = led.execute("SELECT COUNT(*) FROM settle_queue").fetchone()[0]
            with closing(sqlite3.connect(fpath.resolve().as_uri() + "?mode=ro", uri=True, timeout=5)) as con, ExitStack() as handles:
                writer = None
                # Both sides and every market of a game use one as-of read.
                # A new run must always see subsequent corrections.
                games, kept_rows = {}, 0

                def event_reader(path, game_sport, event_id, as_of):
                    nonlocal kept_rows
                    token = (path, game_sport, event_id, as_of)
                    if token in games:
                        return games[token]
                    result = settle.event_rows(*token)
                    if game_sport == "cbb":
                        # Older collectors may already have stored a placeholder box.
                        from .history import cbb_confirmed_box
                        result = cbb_confirmed_box(result)
                    while games and (kept_rows + len(result) > 1200 or len(games) >= 32):
                        kept_rows -= len(games.pop(next(iter(games))))
                    if len(result) <= 1200:
                        games[token] = result
                        kept_rows += len(result)
                    return result

                def settle_one(rowid, counter):
                    """Settle every offered side of forecast receipt `rowid` (payload live, else from its segment).
                    -> decided (None when the receipt has no offer snapshot)."""
                    nonlocal settled, writer
                    payload = receipt_archive.forecast_payload(fpath, rowid, con)
                    r = json.loads(payload) if payload else {}
                    offer = (r.get("shadow") or {}).get("offer")
                    if not isinstance(offer, dict) or not offer.get("sides"):
                        counter["no_offer_snapshot"] += 1
                        return None
                    settled += 1
                    decided = True
                    for side in sorted(offer["sides"]):
                        # valcod-1220: Valorant / CoD rule overlay (valcod_settle; every other sport = settle.py unchanged)
                        from .valcod_settle import settle_from_history as _settle_side
                        receipt = _settle_side(root, offer, r.get("identity"), side, env=env,
                                               settled_at=at_iso, event_reader=event_reader)
                        receipt["shadow"] = {"runner": RUNNER, "clock": clock_name,
                                             "forecast_inputs_hash": r.get("inputs_hash")}
                        if writer is None:
                            writer = handles.enter_context(closing(settle._connect(spath)))
                        res = settle.record(spath, receipt, _connection=writer)
                        if receipt.get("settle_overlay"):
                            # valcod-1220: decided by a valcod_settle overlay rule. No private trial reads it (their versions
                            # hash settle.py only): no arrival hint, opponent / workload outcome or residual feedback.
                            counter[f"{res}:{receipt['status']}" + (f":{receipt['reason']}"
                                                                    if receipt["status"] == "pending" else "")] += 1
                            decided = decided and (receipt["status"] in settle.DECIDED or res == "kept")
                            continue
                        if (not supplied and receipt["status"] in settle.DECIDED and len(arrival_hints) < 300
                                and res in ("inserted", "correction")):
                            try:
                                from .workload_recovery import arrival
                                hint = arrival(r, side, res)
                                if hint:
                                    arrival_hints.append(hint)
                            except Exception as exc:
                                report["link_hint_error"] = type(exc).__name__
                        # A result and its inverse represent one observation. Use
                        # only a committed, unambiguous side of a two-sided offer.
                        if (not supplied and side == "over" and r.get("sport") in ("nhl", "valorant")
                                and res != "kept" and receipt["status"] in settle.DECIDED):
                            try:
                                from .opponent_trials import resolution
                                outcome = resolution(r, receipt)
                                if outcome:
                                    opponent_outcomes.append(outcome)
                            except Exception as exc:
                                report["opponent_outcome_error"] = type(exc).__name__
                        if not supplied and side == "over" and receipt["status"] in settle.DECIDED:
                            try:
                                from .workload import resolution as workload_resolution
                                value = workload_resolution(r, receipt)
                                if value:
                                    workload_outcomes.append(value)
                            except Exception as exc:
                                report["workload_outcome_error"] = type(exc).__name__
                        if receipt["status"] in settle.DECIDED and r.get("status") == "ok":
                            feedback.append(({k: r.get(k) for k in ("sport", "platform", "market", "period",
                                "version", "artifact_sha256", "identity", "quote", "inputs_hash", "id")},
                                {"value": receipt["value"], "side": side, "status": receipt["status"]}))
                        counter[f"{res}:{receipt['status']}" + (f":{receipt['reason']}" if receipt["status"] == "pending"
                                                                else "")] += 1
                        decided = decided and (receipt["status"] in settle.DECIDED or res == "kept")
                    return decided

                sweep_archived(led, settle_one)            # first: its reserved share is honoured whatever is due
                def work():
                    yield from due
                    spare = min(160, max_settle - len(due))
                    if (spare <= 0 or stop or archive or
                            env.get("SCOUT_VERIFIED_FINALS", "0" if supplied else "1") != "1" or
                            budget_s - (clock() - t0) < 1.5 or guard(1.0)):
                        return
                    try:
                        from .early_finals import additional
                        extra, stats = additional(root, led, con, clock_name, at, SETTLE_AFTER_S,
                                                  event_reader, spare)
                        report["early_finals"] = stats
                    except Exception as exc:
                        # Optional look-ahead cannot block the due queue or any recheck.
                        report["early_finals"] = {"error": type(exc).__name__}
                        return
                    yield from extra

                for qkey, rowid, start, attempts in work():
                    halt = guard(1.0)
                    if halt:
                        stl[f"not_attempted_{halt}"] += 1
                        continue
                    if full("settlements", writer):
                        stl["archive_required"] += 1
                        continue
                    try:
                        decided = bool(settle_one(rowid, stl))
                        ladder = RECHECK_DECIDED_S if decided else RETRY_PENDING_S
                        wait = ladder[min(attempts, len(ladder) - 1)]
                        with led:
                            led.execute("UPDATE settle_queue SET next_due=?, attempts=attempts+1, decided=? WHERE qkey=?",
                                        (_iso(at + timedelta(seconds=wait)), int(decided), qkey))
                    except Exception as exc:            # noqa: BLE001
                        fail(stl, "settle", exc, qkey)
        report["settlements_attempted"] = settled

    def archive_phase():
        """Recover, seal one segment per store at ROTATE_AT of its cap, re-hash one segment (round robin)."""
        out = {"recover": receipt_archive.recover(root)}
        if out["recover"].get("status") == "locked":
            out["status"] = "locked"                   # another process is rotating this root: skip, never collide
            report["archive"] = out
            return
        if out["recover"]["missing"]:
            raise StorageCorrupt("archive: " + ",".join(out["recover"]["missing"])[:200])
        for store in ("forecasts", "settlements", "ledger"):
            if not paths[store].exists() or _live_mb(paths[store]) < min(caps[store], STORE_CAPS_MB[store]) * ROTATE_AT:
                continue
            halt = guard(ARCHIVE_SHARE)
            if halt:
                out[store] = {"status": f"not_attempted_{halt}"}
                continue
            out[store] = receipt_archive.rotate(root, store, now=at)
        segs = receipt_archive.segments(root)
        if segs:
            with closing(_ledger(lpath)) as led:
                i = int(_cursor(led, "archive_verify", "0")) % len(segs)
                _set_cursor(led, "archive_verify", i + 1)
            problems = receipt_archive.verify(root, segment_id=segs[i]["segment_id"])
            out["verified"] = segs[i]["segment_id"]
            if problems:
                raise StorageCorrupt("archive: " + ",".join(problems)[:200])
        report["archive"] = out

    try:
        for name, phase in (("archive", archive_phase), ("capture", capture_phase), ("settle", settle_phase)):
            try:
                began = time.monotonic()
                phase()
                report.setdefault("phase_s", {})[name] = round(time.monotonic() - began, 3)
            except StorageCorrupt:
                raise
            except Exception as exc:                    # noqa: BLE001 - a broken phase is reported, never a crash
                fail(stl if name == "settle" else cap, f"phase:{name}", exc, name)
                report["status"] = "error"
        for store_name in paths:                         # report every store near its cap, whichever phase ran
            full(store_name)
        if stop:
            report["status"] = stop
        elif report["status"] == "ok" and archive:
            report["status"] = "archive_required"
        elif report["status"] == "ok" and any(k.startswith(("not_attempted_budget", "not_examined_budget"))
                                              for k in (*cap, *stl)):
            report["status"] = "budget"
    except StorageCorrupt as exc:
        report.update(status="storage_corrupt", detail=str(exc)[:300])
    if archive:
        report["archive_required"] = archive
    peak = peak_rss_mb()
    split = {}
    for (sp, k), n in sorted(by_sport.items()):
        split.setdefault(sp, {})[k] = n
    report.update(capture=dict(sorted(cap.items())), capture_by_sport=split, settle=dict(sorted(stl.items())), errors=errors,
                  elapsed_s=round(clock() - t0, 3), rss_peak_mb=round(peak, 1) if peak else None)
    try:
        report["store_mb"] = {k: round(_size_mb(v), 3) for k, v in paths.items()}
        report["store_live_mb"] = {k: round(_live_mb(v), 3) for k, v in paths.items()}
    except (OSError, sqlite3.Error, StorageCorrupt):
        pass
    if feedback and not stop and report["status"] != "storage_corrupt":
        from forecast_feedback import settled_feedback
        from .member import _policy
        report["feedback"] = settled_feedback.batch(root, feedback, now=at_iso if supplied else None, policy_fn=_policy)
    if (not supplied and not stop and report["status"] != "storage_corrupt" and
            (feedback or opponent_outcomes) and clock() - t0 < budget_s - .5):
        try:
            from .opponent_trials import submit
            saved = submit(root, feedback, opponent_outcomes)
            if saved:
                report["opponent_trials"] = saved
        except Exception as exc:
            report["opponent_trials"] = {"error": type(exc).__name__}
    if not supplied and not stop and report["status"] != "storage_corrupt" and (workload_rows or workload_outcomes):
        remaining = budget_s + SUMMARY_SLACK_S - (clock() - t0)
        if remaining >= 1.3:
            try:
                from .workload import submit as save_workload
                report["workload"] = save_workload(root, workload_rows, workload_outcomes)
            except Exception as exc:
                report["workload"] = {"error": type(exc).__name__}
        else:
            report["workload"] = {"deferred": len(workload_rows), "deferred_results": len(workload_outcomes)}
    if not supplied and not stop and report["status"] != "storage_corrupt":
        remaining = budget_s + SUMMARY_SLACK_S - (clock() - t0)
        if remaining >= 4.5:
            try:
                from .workload_recovery import recover
                report["workload_retry"] = recover(root, budget=min(1.5, remaining - 3.))
            except Exception as exc:
                report["workload_retry"] = {"error": type(exc).__name__}
        remaining = budget_s + SUMMARY_SLACK_S - (clock() - t0)
        if remaining >= 4.0:
            try:
                from .workload_recovery import recover
                report["one_side"] = recover(root, budget=1., single=True)
            except Exception as exc:
                report["one_side"] = {"error": type(exc).__name__}
        remaining = budget_s + SUMMARY_SLACK_S - (clock() - t0)
        if arrival_hints and remaining >= 6:
            try:
                from .workload_recovery import link_arrivals
                report["linked_results"] = link_arrivals(root, arrival_hints, budget=min(.7, remaining - 5.5))
            except Exception:
                report["linked_results"] = {"errors": 1}
        # Leave priority with capture, settlement and the existing comparison
        # queues. Never run on a replay clock or from a member request.
        remaining = budget_s + SUMMARY_SLACK_S - (clock() - t0)
        if remaining >= 4.25:
            try:
                from .workload_recovery import capture_deployment
                report["deployment_trial"] = capture_deployment(root, budget=min(.8, remaining - 3.75))
            except Exception as exc:
                report["deployment_trial"] = {"error": type(exc).__name__}
        remaining = budget_s + SUMMARY_SLACK_S - (clock() - t0)
        if (remaining >= 5.0 and not sports and os.getenv("RENDER_SERVICE_ID")
                and env.get("SCOUT_RATE_SHAPE", "1") == "1"):
            try:
                from . import history_fit_1217
                report["history_trial"] = history_fit_1217.capture(
                    root, budget=min(.7, remaining - 4.), clock=time.time)
            except Exception as exc:
                report["history_trial"] = {"error": type(exc).__name__}
    if not stop and budget_s + SUMMARY_SLACK_S - (clock() - t0) >= 3:
        try:
            from forecast_feedback.quality import after_traces
            after_traces(root, "new", now=at_iso if supplied else None)
        except Exception:
            pass
    if (not stop and report["status"] != "storage_corrupt" and
            env.get("SCOUT_RESULT_INVENTORY", "0" if supplied else "1") == "1" and
            budget_s + SUMMARY_SLACK_S - (clock() - t0) >= 5):
        try:
            from .early_finals import inventory
            report["receipt_inventory"] = inventory(spath)
        except Exception as exc:
            report["receipt_inventory"] = {"state": "unavailable", "error": type(exc).__name__}
    # The run's report is durable first: a kill or a failure while the coverage table is written cannot lose it.
    _append_report(root, report)
    forecast._POP_CACHE.clear()                         # the table needs no population: free it before reading the stores
    gc.collect()
    coverage_summary(root, report, supplied=at_iso if supplied else None, left_s=budget_s + SUMMARY_SLACK_S - (clock() - t0),
                     clock=clock, sports=sports)
    # Spare time only after durable capture, settlement, archive and coverage.
    left = budget_s + SUMMARY_SLACK_S - (clock() - t0)
    if (not supplied and not stop and report["status"] in ("ok", "budget") and left >= 8 and
            env.get("SCOUT_MODEL_SIDE_RECORD", "1") == "1"):
        try:
            from .side_record import refresh

            def room():
                current = rss()
                return current is not None and current + 36 < max_rss_mb

            report["side_counts"] = refresh(root, seconds=min(16, left - 4), rss_ok=room, clock=clock)
        except TimeoutError:
            report["side_counts"] = "budget"
        except Exception as exc:
            report["side_counts"] = type(exc).__name__
    # valcod-1220: NS-REL-3 release evaluation of Valorant / CoD cohorts (valcod_release; every 30 min; rollback
    # SCOUT_VALCOD_RELEASE=0). Spare time only, after the required work and the side record.
    left = budget_s + SUMMARY_SLACK_S - (clock() - t0)
    if (not supplied and not stop and report["status"] in ("ok", "budget") and left >= 8
            and env.get("SCOUT_VALCOD_RELEASE", "1") == "1"
            and any(not sports or sp in sports for sp in ("valorant", "cod"))):
        try:
            from .valcod_release import evaluate as valcod_evaluate
            report["valcod_release"] = valcod_evaluate(root, seconds=min(20, left - 4), clock=clock, env=env)
        except Exception as exc:
            report["valcod_release"] = type(exc).__name__
    # One physical league per pass. Only after ingestion, settlement and the existing release check.
    left = budget_s + SUMMARY_SLACK_S - (clock() - t0)
    if (not supplied and not stop and report["status"] in ("ok", "budget") and left >= 10
            and env.get("SCOUT_PHYSICAL_RELEASE", "1") == "1"):
        try:
            from .physical_evaluation import run_due
            report["physical_release"] = run_due(root, env, sports, seconds=min(15, left - 5),
                                                  clock=clock, rss=rss, max_rss_mb=max_rss_mb)
        except Exception as exc:
            report["physical_release"] = type(exc).__name__
    # Counts-1 uses only spare time after required work and earlier trials.
    left = budget_s + SUMMARY_SLACK_S - (clock() - t0)
    if (not supplied and not stop and report["status"] in ("ok", "budget") and left >= 8
            and env.get("SCOUT_NS_COUNTS_TRIAL", "1") == "1" and os.getenv("RENDER_SERVICE_ID")
            and any((not sports or sp in sports) and env.get("SCOUT_NS_COUNTS_" + sp.upper(), "1") == "1"
                    for sp in ("valorant", "cod"))):
        try:
            from .counts_trial import capture as trial_counts

            def counts_room():
                current = rss()
                return current is not None and current + 96 < max_rss_mb

            report["counts_trial"] = trial_counts(root, sports=sports, env=env,
                                                   budget=min(16., left - 4.), room=counts_room)
        except Exception as exc:
            report["counts_trial"] = {"error": type(exc).__name__}
    return report


def coverage_summary(root, report, *, supplied=None, left_s, clock=time.monotonic, sports=None):
    """ns-refusals-1212: write the per-sport coverage reason table (coverage_audit.summary, read-only over the stores) for
    /api/sports/admin/newsports/coverage. Time-boxed: at most coverage_audit.SUMMARY_BUDGET_S and never past budget_s +
    SUMMARY_SLACK_S of the run (the scheduler's kill is at 180 s); skipped after a memory stop or corrupt storage. Runs after
    the run's report line is appended and never fails the run: the outcome is the returned report["coverage_summary"] (the
    summary file itself carries the run it follows as last_shadow_run)."""
    from . import coverage_audit
    if report.get("status") in ("memory", "storage_corrupt"):
        report["coverage_summary"] = {"status": f"skipped_{report['status']}"}
        return
    budget = min(coverage_audit.SUMMARY_BUDGET_S, left_s)
    if budget < 1.0:
        report["coverage_summary"] = {"status": "skipped_budget"}
        return
    t = clock()
    try:
        doc = coverage_audit.summary(root, now=supplied, budget_s=budget, clock=clock, sports=sports, shadow_report=report)
        n = coverage_audit.write_summary(root, doc)
        report["coverage_summary"] = {"status": "written", "bytes": n, "elapsed_s": round(clock() - t, 3),
                                      "partial": sorted(k for k, v in doc["sports"].items()
                                                        if v.get("status") in ("partial", "not_audited_budget"))}
    except Exception as exc:                            # noqa: BLE001 - reported; the run's own work is already done
        report["coverage_summary"] = {"status": "error", "error": f"{type(exc).__name__}: {str(exc)[:120]}"}


def _append_report(root, report):
    root.mkdir(parents=True, exist_ok=True)
    path = root / REPORT
    if path.exists() and path.stat().st_size > REPORT_MAX_BYTES:
        path.replace(path.with_suffix(".jsonl.1"))
    with open(path, "a", encoding="utf-8") as f:
        f.write(json.dumps(report, sort_keys=True) + "\n")


def main(argv=None):
    p = argparse.ArgumentParser(prog="python -m sports.new_sports.shadow")
    p.add_argument("--root", type=Path, default=None)
    p.add_argument("--max-offers", type=int, default=MAX_OFFERS)
    p.add_argument("--max-settle", type=int, default=MAX_SETTLE)
    p.add_argument("--budget-s", type=float, default=BUDGET_S)
    p.add_argument("--max-rss-mb", type=float, default=MAX_RSS_MB)
    p.add_argument("--now", default=None, help="rehearsal clock (stamped 'supplied'; refused on the default data dir)")
    a = p.parse_args(argv)
    if os.environ.get(ENV_FLAG) != "1":
        print(json.dumps({"job": RUNNER, "status": "disabled"}))
        return 0
    from ..config import DATA_DIR
    default = DATA_DIR / "new_sports"
    root = a.root or default
    if a.now is not None and root.resolve() == default.resolve():
        print(json.dumps({"job": RUNNER, "status": "refused", "reason": "a supplied clock is for rehearsal directories only"}))
        return 2
    report = run(root, now=a.now, max_offers=a.max_offers, max_settle=a.max_settle, budget_s=a.budget_s,
                 max_rss_mb=a.max_rss_mb)
    print(json.dumps(report, sort_keys=True))
    return 2 if report.get("status") == "storage_corrupt" else 0


if __name__ == "__main__":
    sys.exit(main())
