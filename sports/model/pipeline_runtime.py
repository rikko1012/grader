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
from datetime import datetime, timedelta, timezone
from typing import Any, Callable, Dict, Iterable, List, Optional, Tuple

RUNTIME_VERSION = "pipe-rt-1"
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
    return _utc_now(dt).strftime("%Y-%m-%dT%H:%M:%SZ")


def _parse_iso(ts: str) -> datetime:
    d = datetime.fromisoformat(str(ts).strip().replace("Z", "+00:00"))
    if d.tzinfo is None:
        d = d.replace(tzinfo=timezone.utc)
    return d.astimezone(timezone.utc)


def init_db(con: sqlite3.Connection) -> None:
    """Create ledger, advisory lock, idempotent snapshot, decision, breaker, and alert tables."""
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
    con.commit()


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
    ts = _utc_now(now)
    now_s = _iso(ts)
    exp_s = _iso(ts + timedelta(seconds=ttl_seconds))
    # Clear expired lock first
    con.execute("DELETE FROM stage_locks WHERE stage_name = ? AND expires_at <= ?", (stage_name, now_s))
    try:
        con.execute(
            "INSERT INTO stage_locks (stage_name, owner_id, acquired_at, expires_at) VALUES (?, ?, ?, ?)",
            (stage_name, owner_id, now_s, exp_s),
        )
        con.commit()
        return True
    except sqlite3.IntegrityError:
        con.rollback()
        return False


def release_lock(con: sqlite3.Connection, stage_name: str, owner_id: str) -> None:
    con.execute("DELETE FROM stage_locks WHERE stage_name = ? AND owner_id = ?", (stage_name, owner_id))
    con.commit()


def upsert_snapshots(con: sqlite3.Connection, rows: Iterable[dict]) -> int:
    """Idempotently write stage rows keyed by (source, offer_id, snapshot_ts)."""
    count = 0
    for r in rows:
        source = str(r["source"]).strip().lower()
        offer_id = str(r["offer_id"])
        snap_ts = str(r["snapshot_ts"])
        payload = json.dumps(r.get("payload", r), sort_keys=True)
        stale = 1 if r.get("stale") else 0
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
    con.commit()
    return count


def mark_source_stale(con: sqlite3.Connection, source: str) -> int:
    cur = con.execute("UPDATE stage_snapshots SET stale = 1 WHERE source = ?", (source.strip().lower(),))
    con.commit()
    return cur.rowcount


def run_stage(
    con: sqlite3.Connection,
    job_name: str,
    owner_id: str,
    fn: Callable[[], Tuple[int, int]],
    source_on_fail: Optional[str] = None,
    now: Optional[datetime] = None,
) -> Dict[str, Any]:
    """Run a pipeline stage with advisory lock, run_ledger logging, and fail-safe stale marking."""
    if not acquire_lock(con, job_name, owner_id, now=now):
        return {"status": "skipped_locked", "job_name": job_name, "rows_in": 0, "rows_out": 0}

    started = _iso(_utc_now(now))
    cur = con.execute(
        "INSERT INTO run_ledger (job_name, started_at, status) VALUES (?, ?, ?)",
        (job_name, started, "running"),
    )
    run_id = cur.lastrowid
    con.commit()

    try:
        rows_in, rows_out = fn()
        finished = _iso(_utc_now(now))
        con.execute(
            "UPDATE run_ledger SET finished_at=?, status=?, rows_in=?, rows_out=? WHERE run_id=?",
            (finished, "ok", int(rows_in), int(rows_out), run_id),
        )
        con.commit()
        return {"status": "ok", "run_id": run_id, "job_name": job_name, "rows_in": rows_in, "rows_out": rows_out}
    except Exception as exc:
        finished = _iso(_utc_now(now))
        err = f"{type(exc).__name__}: {exc}"
        con.execute(
            "UPDATE run_ledger SET finished_at=?, status=?, error=? WHERE run_id=?",
            (finished, "failed", err, run_id),
        )
        if source_on_fail:
            mark_source_stale(con, source_on_fail)
        emit_alert(con, "stage_failure", source_on_fail or job_name, "error", err, now=now)
        con.commit()
        return {"status": "failed", "run_id": run_id, "job_name": job_name, "error": err}
    finally:
        release_lock(con, job_name, owner_id)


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
    src = (source or "unknown").strip().lower()
    slo = (slo_overrides or {}).get(src, DEFAULT_FRESHNESS_SLO_SEC.get(src, 3600))
    if not updated_at:
        return {"source": src, "age_sec": None, "slo_sec": slo, "freshness": "stale", "stale": True}
    age_sec = max(0.0, (_utc_now(now) - _parse_iso(updated_at)).total_seconds())
    is_stale = age_sec > slo
    return {
        "source": src,
        "age_sec": round(age_sec, 1),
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
    """Split offers into (fresh_eligible, stale_excluded) for grading / Auto-build."""
    fresh: List[dict] = []
    stale: List[dict] = []
    breached_sources = set()

    for o in offers:
        src = str(o.get("source") or o.get("platform") or "unknown").lower()
        fr = evaluate_freshness(src, o.get("updated_at") or o.get("snapshot_ts"), now=now, slo_overrides=slo_overrides)
        is_stale = bool(o.get("stale")) or fr["stale"]
        annotated = dict(o)
        annotated["freshness"] = "stale" if is_stale else "fresh"
        annotated["stale"] = is_stale
        annotated["autobuild_eligible"] = bool(o.get("autobuild_eligible", True)) and not is_stale
        annotated["gradable"] = bool(o.get("gradable", True)) and not is_stale
        if is_stale:
            stale.append(annotated)
            breached_sources.add(src)
        else:
            fresh.append(annotated)

    if con is not None:
        for src in sorted(breached_sources):
            emit_alert(con, "slo_breach", src, "warn", f"Source {src} exceeded freshness SLO; offers marked stale", now=now)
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
    regressed = candidate_heldout_gap > (current_heldout_gap + tolerance)
    if regressed:
        if con is not None:
            emit_alert(
                con,
                "calibration_regression",
                candidate_version,
                "warn",
                f"Rejected {candidate_version} (gap {candidate_heldout_gap:.4f} > {current_heldout_gap:.4f} + {tolerance:.4f})",
                now=now,
            )
        return {
            "accepted": False,
            "active_version": current_version,
            "rejected_version": candidate_version,
            "reason": "heldout_gap_regression",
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

    for feat, vals in recent_values.items():
        n = len(vals)
        if n == 0:
            missing_rates[feat] = 1.0
            dropped_features.append(feat)
            continue
        non_null = [float(v) for v in vals if v is not None]
        miss = 1.0 - (len(non_null) / n)
        missing_rates[feat] = round(miss, 4)
        if miss > max_missing_rate:
            dropped_features.append(feat)
            if con is not None:
                emit_alert(con, "feature_missing_spike", feat, "warn", f"{feat} missing rate {miss:.1%}", now=now)
            continue
        if feat in train_stats and non_null:
            t_mean, t_std = train_stats[feat]
            r_mean = sum(non_null) / len(non_null)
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
    cur = con.execute(
        """
        INSERT INTO model_decisions (decided_at, model_version, config_hash, promoted, reasons_json, metrics_json)
        VALUES (?, ?, ?, ?, ?, ?)
        """,
        (
            _iso(_utc_now(now)),
            model_version,
            config_hash,
            1 if decision.get("promote") else 0,
            json.dumps(decision.get("reasons", [])),
            json.dumps(metrics, sort_keys=True),
        ),
    )
    con.commit()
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
    cur = con.execute(
        "INSERT INTO pipeline_alerts (created_at, kind, source, severity, message) VALUES (?, ?, ?, ?, ?)",
        (_iso(_utc_now(now)), kind, source, severity, message),
    )
    con.commit()
    return int(cur.lastrowid)


def record_provider_status(
    con: sqlite3.Connection,
    source: str,
    http_code: int,
    base_cooldown_sec: int = 900,
    now: Optional[datetime] = None,
) -> Dict[str, Any]:
    """Update provider circuit breaker state:
      - 200..299 -> active, reset failures
      - 403      -> cooldown with exponential backoff (prevents retry storms)
      - 410      -> retired (withdrawal: removed from active jobs)
    """
    src = source.strip().lower()
    ts = _utc_now(now)
    row = con.execute(
        "SELECT state, consecutive_failures FROM provider_circuits WHERE source = ?",
        (src,),
    ).fetchone()
    prev_fail = int(row[1]) if row else 0

    if 200 <= http_code < 300:
        con.execute(
            """
            INSERT INTO provider_circuits (source, state, last_code, tripped_at, cooldown_until, consecutive_failures, reason)
            VALUES (?, 'active', ?, NULL, NULL, 0, 'ok')
            ON CONFLICT(source) DO UPDATE SET
                state='active', last_code=excluded.last_code, tripped_at=NULL,
                cooldown_until=NULL, consecutive_failures=0, reason='ok'
            """,
            (src, http_code),
        )
        con.commit()
        return {"source": src, "state": "active", "active": True}

    if http_code == 410:
        con.execute(
            """
            INSERT INTO provider_circuits (source, state, last_code, tripped_at, cooldown_until, consecutive_failures, reason)
            VALUES (?, 'retired', 410, ?, NULL, ?, 'provider_withdrawal')
            ON CONFLICT(source) DO UPDATE SET
                state='retired', last_code=410, tripped_at=excluded.tripped_at,
                cooldown_until=NULL, consecutive_failures=excluded.consecutive_failures, reason='provider_withdrawal'
            """,
            (src, _iso(ts), prev_fail + 1),
        )
        emit_alert(con, "provider_retired", src, "error", f"{src} returned 410 Gone; retired from active jobs", now=ts)
        con.commit()
        return {"source": src, "state": "retired", "active": False}

    # 403 or other block -> cooldown with backoff (cap at 6h)
    fails = prev_fail + 1
    cooldown_sec = min(6 * 3600, base_cooldown_sec * (2 ** (fails - 1)))
    until = _iso(ts + timedelta(seconds=cooldown_sec))
    con.execute(
        """
        INSERT INTO provider_circuits (source, state, last_code, tripped_at, cooldown_until, consecutive_failures, reason)
        VALUES (?, 'cooldown', ?, ?, ?, ?, 'http_block')
        ON CONFLICT(source) DO UPDATE SET
            state='cooldown', last_code=excluded.last_code, tripped_at=excluded.tripped_at,
            cooldown_until=excluded.cooldown_until, consecutive_failures=excluded.consecutive_failures,
            reason='http_block'
        """,
        (src, http_code, _iso(ts), until, fails),
    )
    emit_alert(con, "circuit_tripped", src, "warn", f"{src} returned {http_code}; cooldown until {until}", now=ts)
    con.commit()
    return {"source": src, "state": "cooldown", "active": False, "cooldown_until": until}


def can_probe_provider(con: sqlite3.Connection, source: str, now: Optional[datetime] = None) -> bool:
    """Return True if the provider is active or its cooldown has expired (ready to re-probe)."""
    src = source.strip().lower()
    row = con.execute(
        "SELECT state, cooldown_until FROM provider_circuits WHERE source = ?",
        (src,),
    ).fetchone()
    if not row:
        return True
    state, until = row
    if state == "retired":
        return False
    if state == "active":
        return True
    if not until:
        return True
    return _utc_now(now) >= _parse_iso(until)
