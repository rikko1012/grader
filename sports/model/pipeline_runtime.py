"""Part A (T6.1-T6.6): Autonomous pipeline runtime — ledger, locks, freshness SLOs,
gated calibration refresh, feature drift/missing-rate gate, model_decisions
audit trail, and provider circuit breakers.

Flag-gated behind SPORTS_AUTO_PIPELINE=1 (default OFF). Uses SQLite for atomic
advisory locks, idempotent stage snapshots, run ledger, model decisions, and
provider circuit breaker state.
"""
from __future__ import annotations

import json
import math
import os
import sqlite3
from contextlib import contextmanager
from datetime import datetime, timedelta, timezone
from typing import Any, Callable, Dict, Iterable, List, Optional, Tuple
from uuid import uuid4

RUNTIME_VERSION = "pipe-rt-2"
_ON = ("1", "true", "yes", "on")

# T6.2: Per-source default freshness SLOs in seconds
DEFAULT_FRESHNESS_SLO_SEC: Dict[str, int] = {
    "prizepicks": 600,       # 10 min
    "underdog": 600,         # 10 min
    "sleeper": 600,          # 10 min
    "kalshi": 6 * 3600,      # 6 hours (matches daily report)
    "polymarket": 6 * 3600,  # 6 hours
    "hltv": 24 * 3600,       # 24 hours
    "espn": 3600,            # 1 hour
}


def enabled() -> bool:
    return os.environ.get("SPORTS_AUTO_PIPELINE", "").strip().lower() in _ON


def _utc_now(now: Optional[datetime] = None) -> datetime:
    if now is None:
        return datetime.now(timezone.utc)
    if now.tzinfo is None:
        return now.replace(tzinfo=timezone.utc)
    return now.astimezone(timezone.utc)


def _iso(dt: datetime) -> str:
    return _utc_now(dt).isoformat(timespec="microseconds").replace("+00:00", "Z")


def _parse_iso(ts: str) -> datetime:
    if not isinstance(ts, str) or ts.strip()[10:11] not in ("T", " "):
        raise ValueError("expected a timestamp with an explicit offset")
    ts = ts.strip()
    d = datetime.fromisoformat(ts[:-1] + "+00:00" if ts.endswith("Z") else ts)
    if d.tzinfo is None:
        raise ValueError("missing timestamp offset")
    return d.astimezone(timezone.utc)


def _finite(value: Any) -> bool:
    try:
        return type(value) in (int, float) and math.isfinite(value)
    except OverflowError:
        return False


@contextmanager
def _atomic(con: sqlite3.Connection):
    """A savepoint commits only when outermost, including on autocommit connections."""
    con.execute("SAVEPOINT pipeline_write")
    try:
        yield
        con.execute("RELEASE pipeline_write")
    except BaseException:
        if con.in_transaction:
            con.execute("ROLLBACK TO pipeline_write")
            con.execute("RELEASE pipeline_write")
        raise


def init_db(con: sqlite3.Connection) -> None:
    """Create ledger, advisory lock, idempotent snapshot, decision, breaker, and alert tables."""
    if con.in_transaction:
        raise RuntimeError("init_db requires an idle connection")
    con.executescript("""
        CREATE TABLE IF NOT EXISTS run_ledger (
            run_id INTEGER PRIMARY KEY AUTOINCREMENT,
            job_name TEXT NOT NULL,
            started_at TEXT NOT NULL,
            finished_at TEXT,
            status TEXT NOT NULL,
            rows_in INTEGER NOT NULL DEFAULT 0,
            rows_out INTEGER NOT NULL DEFAULT 0,
            error TEXT
        );

        CREATE TABLE IF NOT EXISTS stage_locks (
            stage_name TEXT PRIMARY KEY,
            owner_id TEXT NOT NULL,
            acquired_at TEXT NOT NULL,
            expires_at TEXT NOT NULL
        );

        CREATE TABLE IF NOT EXISTS stage_snapshots (
            source TEXT NOT NULL,
            offer_id TEXT NOT NULL,
            snapshot_ts TEXT NOT NULL,
            payload_json TEXT NOT NULL,
            stale INTEGER NOT NULL DEFAULT 0,
            PRIMARY KEY (source, offer_id, snapshot_ts)
        );

        CREATE TABLE IF NOT EXISTS model_decisions (
            decision_id INTEGER PRIMARY KEY AUTOINCREMENT,
            decided_at TEXT NOT NULL,
            model_version TEXT NOT NULL,
            config_hash TEXT NOT NULL,
            promoted INTEGER NOT NULL,
            reasons_json TEXT NOT NULL,
            metrics_json TEXT NOT NULL
        );

        CREATE TABLE IF NOT EXISTS provider_circuits (
            source TEXT PRIMARY KEY,
            state TEXT NOT NULL,          -- 'active' | 'cooldown' | 'retired'
            last_code INTEGER,
            tripped_at TEXT,
            cooldown_until TEXT,
            consecutive_failures INTEGER NOT NULL DEFAULT 0,
            reason TEXT
        );

        CREATE TABLE IF NOT EXISTS pipeline_alerts (
            alert_id INTEGER PRIMARY KEY AUTOINCREMENT,
            created_at TEXT NOT NULL,
            kind TEXT NOT NULL,
            source TEXT,
            severity TEXT NOT NULL,
            message TEXT NOT NULL
        );
    """)


# ---------------------------------------------------------------------------
# T6.1: Advisory locks, idempotent upsert, and run ledger
# ---------------------------------------------------------------------------

def acquire_lock(
    con: sqlite3.Connection,
    stage_name: str,
    owner_id: str,
    ttl_seconds: int = 300,
    now: Optional[datetime] = None,
) -> bool:
    """Atomically acquire a per-stage advisory lock. Returns False if held & unexpired."""
    if type(ttl_seconds) is not int or ttl_seconds <= 0 or not stage_name.strip() or not owner_id.strip():
        raise ValueError("invalid stage lock")
    ts = _utc_now(now)
    now_s = _iso(ts)
    exp_s = _iso(ts + timedelta(seconds=ttl_seconds))
    with _atomic(con):
        cur = con.execute(
            """INSERT INTO stage_locks (stage_name, owner_id, acquired_at, expires_at)
               VALUES (?, ?, ?, ?)
               ON CONFLICT(stage_name) DO UPDATE SET owner_id=excluded.owner_id,
                   acquired_at=excluded.acquired_at, expires_at=excluded.expires_at
               WHERE stage_locks.expires_at <= excluded.acquired_at""",
            (stage_name, owner_id, now_s, exp_s),
        )
        return cur.rowcount == 1


def release_lock(con: sqlite3.Connection, stage_name: str, owner_id: str) -> None:
    with _atomic(con):
        con.execute("DELETE FROM stage_locks WHERE stage_name = ? AND owner_id = ?", (stage_name, owner_id))


def upsert_snapshots(con: sqlite3.Connection, rows: Iterable[dict], *, now: Optional[datetime] = None) -> int:
    """Idempotently write stage rows keyed by (source, offer_id, snapshot_ts)."""
    count = 0
    clock = _utc_now(now)
    with _atomic(con):
        for r in rows:
            source = r["source"].strip().lower()
            offer_id = str(r["offer_id"]).strip()
            if not source or type(r["offer_id"]) not in (str, int) or not offer_id:
                raise ValueError("missing snapshot identity")
            snap_ts = r["snapshot_ts"]
            # Legacy date-only rows may be archived but never authorize downstream use.
            observed = _parse_iso(snap_ts + "T00:00:00Z" if len(snap_ts) == 10 else snap_ts)
            if observed > clock:
                raise ValueError("future snapshot timestamp")
            payload = json.dumps(r.get("payload", r), sort_keys=True, allow_nan=False)
            stale = int(bool(r.get("stale")) or len(snap_ts) == 10)
            con.execute(
                """
                INSERT INTO stage_snapshots (source, offer_id, snapshot_ts, payload_json, stale)
                VALUES (?, ?, ?, ?, ?)
                ON CONFLICT(source, offer_id, snapshot_ts) DO UPDATE SET
                    payload_json = excluded.payload_json,
                    stale = excluded.stale
                """,
                (source, offer_id, snap_ts, payload, stale),
            )
            count += 1
    return count


def mark_source_stale(con: sqlite3.Connection, source: str) -> int:
    with _atomic(con):
        cur = con.execute("UPDATE stage_snapshots SET stale = 1 WHERE source = ?", (source.strip().lower(),))
        return cur.rowcount


def run_stage(
    con: sqlite3.Connection,
    job_name: str,
    owner_id: str,
    fn: Callable[[], Tuple[int, int]],
    source_on_fail: Optional[str] = None,
    now: Optional[datetime] = None,
) -> Dict[str, Any]:
    """Use an idle connection. The callback must leave transaction control to run_stage."""
    if con.in_transaction:
        raise RuntimeError("run_stage requires an idle connection")
    if not owner_id.strip():
        raise ValueError("missing worker identity")
    # A worker name may be reused after expiry. Fence each invocation separately.
    lease = f"{owner_id}:{uuid4().hex}"
    started = _utc_now(now)
    skipped = {"status": "skipped_locked", "job_name": job_name, "rows_in": 0, "rows_out": 0}
    # The current writer may already be inside fn(). Read its committed lease
    # without competing for the database write lock. The UPSERT still decides races.
    if con.execute("SELECT 1 FROM stage_locks WHERE stage_name=? AND expires_at>?",
                   (job_name, _iso(started))).fetchone():
        return skipped
    with _atomic(con):
        if not acquire_lock(con, job_name, lease, now=started):
            return skipped
        cur = con.execute(
            "INSERT INTO run_ledger (job_name, started_at, status) VALUES (?, ?, ?)",
            (job_name, _iso(started), "running"),
        )
        run_id = cur.lastrowid

    def finish_lease(finished: str) -> bool:
        return con.execute(
            "DELETE FROM stage_locks WHERE stage_name=? AND owner_id=? AND expires_at>?",
            (job_name, lease, finished),
        ).rowcount == 1

    released = False
    try:
        with _atomic(con):
            rows_in, rows_out = fn()
            if any(type(n) is not int or n < 0 for n in (rows_in, rows_out)):
                raise ValueError("invalid stage row counts")
            finished = _iso(_utc_now(now))
            if not finish_lease(finished):
                raise RuntimeError("stage lease expired or transferred")
            con.execute(
                "UPDATE run_ledger SET finished_at=?, status=?, rows_in=?, rows_out=? WHERE run_id=?",
                (finished, "ok", rows_in, rows_out, run_id),
            )
        released = True
        return {"status": "ok", "run_id": run_id, "job_name": job_name, "rows_in": rows_in, "rows_out": rows_out}
    except Exception as exc:
        finished = _iso(_utc_now(now))
        err = f"{type(exc).__name__}: {exc}"
        with _atomic(con):
            con.execute(
                "UPDATE run_ledger SET finished_at=?, status=?, error=? WHERE run_id=?",
                (finished, "failed", err, run_id),
            )
            held = finish_lease(finished)
            if held and source_on_fail:
                mark_source_stale(con, source_on_fail)
            emit_alert(con, "stage_failure", source_on_fail or job_name, "error", err, now=now)
        released = held
        return {"status": "failed", "run_id": run_id, "job_name": job_name, "error": err}
    finally:
        if not released:
            release_lock(con, job_name, lease)


# ---------------------------------------------------------------------------
# T6.2: Freshness SLOs and staleness propagation
# ---------------------------------------------------------------------------

def evaluate_freshness(
    source: str,
    updated_at: Optional[str],
    now: Optional[datetime] = None,
    slo_overrides: Optional[Dict[str, int]] = None,
) -> Dict[str, Any]:
    """Compute freshness metadata for an offer/projection. Refuses stale inputs downstream."""
    src = str(source or "unknown").strip().lower()
    slo = (slo_overrides or {}).get(src, DEFAULT_FRESHNESS_SLO_SEC.get(src))
    if not _finite(slo) or slo <= 0:
        slo = None
    try:
        age_sec = (_utc_now(now) - _parse_iso(updated_at)).total_seconds()
    except (ValueError, OverflowError, TypeError):
        return {"source": src, "age_sec": None, "slo_sec": slo, "freshness": "stale", "stale": True}
    is_stale = slo is None or age_sec < 0 or age_sec >= slo
    return {
        "source": src,
        "age_sec": age_sec,
        "slo_sec": slo,
        "freshness": "stale" if is_stale else "fresh",
        "stale": is_stale,
    }


def filter_fresh_for_downstream(
    offers: Iterable[dict],
    now: Optional[datetime] = None,
    slo_overrides: Optional[Dict[str, int]] = None,
    con: Optional[sqlite3.Connection] = None,
) -> Tuple[List[dict], List[dict]]:
    """Split by time validity only. Freshness never grants downstream permissions."""
    fresh: List[dict] = []
    stale: List[dict] = []
    breached_sources = set()
    clock = _utc_now(now)

    for o in offers:
        src = str(o.get("source") or o.get("platform") or "unknown").strip().lower()
        stamps = [o[k] for k in ("updated_at", "snapshot_ts") if k in o]
        is_stale = (bool(o.get("stale")) or str(o.get("freshness", "fresh")).lower() != "fresh"
                    or not stamps or any(evaluate_freshness(src, stamp, clock, slo_overrides)["stale"]
                                         for stamp in stamps))
        deadlines = ("expires_at", "expires_utc", "lock_utc", "start_utc", "start_at", "lock_at")
        try:
            if any(_parse_iso(o[k]) <= clock for k in deadlines if k in o):
                is_stale = True
        except (ValueError, OverflowError, TypeError):
            is_stale = True
        annotated = dict(o)
        annotated["freshness"] = "stale" if is_stale else "fresh"
        annotated["stale"] = is_stale
        annotated["gradable"] = not is_stale and o.get("gradable") is True
        annotated["stake_allowed"] = annotated["gradable"] and o.get("stake_allowed") is True
        annotated["autobuild_eligible"] = annotated["stake_allowed"] and o.get("autobuild_eligible") is True
        if is_stale:
            stale.append(annotated)
            breached_sources.add(src)
        else:
            fresh.append(annotated)

    if con is not None:
        for src in sorted(breached_sources):
            emit_alert(con, "slo_breach", src, "warn", f"Stale or invalid timing evidence for {src}", now=clock)
    return fresh, stale


# ---------------------------------------------------------------------------
# T6.3: Gated automatic calibration refresh
# ---------------------------------------------------------------------------

def gated_calibration_refresh(
    current_version: str,
    current_heldout_gap: float,
    candidate_version: str,
    candidate_heldout_gap: float,
    tolerance: float = 0.005,
    con: Optional[sqlite3.Connection] = None,
    now: Optional[datetime] = None,
) -> Dict[str, Any]:
    """Accept a new calibration version only if held-out gap does not worsen beyond tolerance."""
    valid = (all(_finite(v) and 0 <= v <= 1 for v in (current_heldout_gap, candidate_heldout_gap, tolerance))
             and all(isinstance(v, str) and v.strip() for v in (current_version, candidate_version)))
    if not valid or candidate_heldout_gap > current_heldout_gap + tolerance:
        reason = "heldout_gap_regression" if valid else "invalid_calibration_evidence"
        if con is not None:
            emit_alert(
                con,
                "calibration_regression",
                str(candidate_version),
                "warn",
                f"Rejected {candidate_version} ({reason})",
                now=now,
            )
        return {
            "accepted": False,
            "active_version": current_version,
            "rejected_version": candidate_version,
            "reason": reason,
        }
    return {
        "accepted": True,
        "active_version": candidate_version,
        "previous_version": current_version,
        "reason": "passed_heldout_gate",
    }


# ---------------------------------------------------------------------------
# T6.4: Feature drift check and missing-rate gate
# ---------------------------------------------------------------------------

def check_feature_health(
    recent_values: Dict[str, List[Optional[float]]],
    train_stats: Dict[str, Tuple[float, float]],  # feature -> (mean, std)
    max_missing_rate: float = 0.25,
    z_drift_threshold: float = 2.0,
    con: Optional[sqlite3.Connection] = None,
    now: Optional[datetime] = None,
) -> Dict[str, Any]:
    """Evaluate feature missing rates and distribution drift.

    - Features exceeding `max_missing_rate` are listed in `dropped_features`
      (excluded from chance until recovered).
    - Features whose 7-day mean shifts > `z_drift_threshold` SDs from training
      set `drift_flagged=True` for review, but NEVER auto-disable the model.
    """
    missing_rates: Dict[str, float] = {}
    dropped_features: List[str] = []
    drifted_features: List[str] = []
    if not _finite(max_missing_rate) or not 0 <= max_missing_rate <= 1:
        raise ValueError("invalid missing rate threshold")
    if not _finite(z_drift_threshold) or z_drift_threshold <= 0:
        raise ValueError("invalid drift threshold")

    for feat, vals in recent_values.items():
        n = len(vals)
        if n == 0:
            missing_rates[feat] = 1.0
            dropped_features.append(feat)
            continue
        non_null = [float(v) for v in vals if _finite(v)]
        miss = 1.0 - (len(non_null) / n)
        missing_rates[feat] = round(miss, 4)
        if not non_null or miss > max_missing_rate:
            dropped_features.append(feat)
            if con is not None:
                emit_alert(con, "feature_missing_spike", feat, "warn", f"{feat} missing rate {miss:.1%}", now=now)
            continue
        if feat in train_stats and non_null:
            t_mean, t_std = train_stats[feat]
            if not _finite(t_mean) or not _finite(t_std) or t_std < 0:
                dropped_features.append(feat)
                continue
            r_mean = sum(v / len(non_null) for v in non_null)
            z = abs(r_mean - t_mean) / max(1e-6, t_std)
            if z > z_drift_threshold:
                drifted_features.append(feat)
                if con is not None:
                    emit_alert(con, "feature_drift", feat, "warn", f"{feat} shifted {z:.2f} SD from training", now=now)

    return {
        "missing_rates": missing_rates,
        "dropped_features": sorted(dropped_features),
        "drifted_features": sorted(drifted_features),
        "drift_flagged": bool(drifted_features),
        "auto_disabled": False,  # T6.4: drift flags for review, never auto-disables
    }


# ---------------------------------------------------------------------------
# T6.5: Autonomous retrain decision logging
# ---------------------------------------------------------------------------

def record_model_decision(
    con: sqlite3.Connection,
    model_version: str,
    config_hash: str,
    decision: dict,
    metrics: dict,
    now: Optional[datetime] = None,
) -> int:
    """Persist every promotion or rejection decision to `model_decisions`."""
    if not model_version.strip() or not config_hash.strip():
        raise ValueError("missing model or configuration")
    with _atomic(con):
        cur = con.execute(
            """
            INSERT INTO model_decisions (decided_at, model_version, config_hash, promoted, reasons_json, metrics_json)
            VALUES (?, ?, ?, ?, ?, ?)
            """,
            (
                _iso(_utc_now(now)),
                model_version,
                config_hash,
                int(decision.get("promote") is True),
                json.dumps(decision.get("reasons", []), allow_nan=False),
                json.dumps(metrics, sort_keys=True, allow_nan=False),
            ),
        )
        return int(cur.lastrowid)


# ---------------------------------------------------------------------------
# T6.6: Alerting and provider circuit breakers
# ---------------------------------------------------------------------------

def emit_alert(
    con: sqlite3.Connection,
    kind: str,
    source: str,
    severity: str,
    message: str,
    now: Optional[datetime] = None,
) -> int:
    with _atomic(con):
        cur = con.execute(
            "INSERT INTO pipeline_alerts (created_at, kind, source, severity, message) VALUES (?, ?, ?, ?, ?)",
            (_iso(_utc_now(now)), kind, source, severity, message),
        )
        return int(cur.lastrowid)


def record_provider_status(
    con: sqlite3.Connection,
    source: str,
    http_code: int,
    base_cooldown_sec: int = 900,
    now: Optional[datetime] = None,
    *,
    provider_wide: bool = False,
) -> Dict[str, Any]:
    """Only an explicit provider-wide probe may trip or reset a provider circuit.

    Individual 410s concern a single offer. Even a successful offer read cannot
    reset a provider cooldown. Permanent withdrawal requires manual reinstatement.
    """
    src = source.strip().lower()
    if not src or type(http_code) is not int or not 100 <= http_code <= 599:
        raise ValueError("invalid provider status")
    ts = _utc_now(now)
    with _atomic(con):
        row = con.execute(
            "SELECT state, consecutive_failures FROM provider_circuits WHERE source = ?",
            (src,),
        ).fetchone()
        state, fails = row or ("active", 0)
        if provider_wide is not True or state == "retired":
            return {"source": src, "state": state, "active": state == "active"}

        until = None
        if 200 <= http_code < 300:
            state, reason, fails = "active", "ok", 0
        elif http_code == 410:
            state, reason, fails = "retired", "provider_withdrawal", fails + 1
            emit_alert(con, "provider_retired", src, "error", f"{src} returned 410 Gone", now=ts)
        else:
            if type(base_cooldown_sec) is not int or base_cooldown_sec <= 0:
                raise ValueError("invalid cooldown")
            seconds = min(6 * 3600, base_cooldown_sec * 2 ** min(fails, 15))
            until = _iso(ts + timedelta(seconds=seconds))
            state, reason, fails = "cooldown", "http_block", fails + 1
            emit_alert(con, "circuit_tripped", src, "warn", f"{src} returned {http_code}, cooldown until {until}", now=ts)
        con.execute(
            """
            INSERT INTO provider_circuits (source, state, last_code, tripped_at, cooldown_until, consecutive_failures, reason)
            VALUES (?, ?, ?, ?, ?, ?, ?)
            ON CONFLICT(source) DO UPDATE SET
                state=excluded.state, last_code=excluded.last_code, tripped_at=excluded.tripped_at,
                cooldown_until=excluded.cooldown_until, consecutive_failures=excluded.consecutive_failures,
                reason=excluded.reason
            """,
            (src, state, http_code, _iso(ts) if fails else None, until, fails, reason),
        )
        result = {"source": src, "state": state, "active": state == "active"}
        if until:
            result["cooldown_until"] = until
        return result


def can_probe_provider(con: sqlite3.Connection, source: str, now: Optional[datetime] = None) -> bool:
    """Return True if the provider is active or its cooldown has expired (ready to re-probe)."""
    src = source.strip().lower()
    if not src:
        return False
    row = con.execute(
        "SELECT state, cooldown_until FROM provider_circuits WHERE source = ?",
        (src,),
    ).fetchone()
    if not row or row[0] == "active":
        return True
    try:
        return row[0] == "cooldown" and _utc_now(now) >= _parse_iso(row[1])
    except (ValueError, OverflowError, TypeError):
        return False
