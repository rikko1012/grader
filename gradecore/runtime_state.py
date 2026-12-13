"""PG-01 read-only, owner-only evidence. No environment dump or API-selected paths."""

from __future__ import annotations

import hashlib
import json
import math
import os
import re
from datetime import datetime, timezone
from pathlib import Path

from .VERSION import GRADE_POLICY_VERSION

SCHEMA = "grading-runtime-1"
MAX_FILE = 8 * 1024 * 1024
_MARKET = re.compile(r"^[a-z0-9_]+:[a-z0-9_]+$")


def digest(obj):
    return hashlib.sha256(
        json.dumps(obj, sort_keys=True, separators=(",", ":"), allow_nan=False).encode()
    ).hexdigest()


def fingerprint(file):
    """Hash a fixed local artifact with bounded IO, no filename, payload or raw errors."""
    try:
        path = Path(file)
        if path.is_symlink() or not path.is_file():
            return {"state": "missing"}
        size = path.stat().st_size
        if size > MAX_FILE:
            return {"state": "too_large"}
        sha = hashlib.sha256()
        with path.open("rb") as f:
            for _ in range(MAX_FILE // 65536 + 1):
                part = f.read(65536)
                if not part:
                    return {"state": "ok", "sha256": sha.hexdigest(), "bytes": size}
                sha.update(part)
        return {"state": "changed_during_read"}
    except (OSError, TypeError, ValueError):
        return {"state": "unreadable"}


def calibration(loader):
    """Identify weights accepted by the application's loader, not merely present on disk."""
    try:
        obj, source = loader()
        if not obj:
            return {"state": "inactive_or_missing"}
        active = [
            key
            for key, params in obj.get("params", {}).items()
            if _MARKET.fullmatch(key) and isinstance(params, dict) and params.get("on") is True
        ]
        return {
            "state": "ok",
            "source": source if source in ("default", "file") else "other",
            "sha256": digest(obj),
            "active": sorted(active),
        }
    except Exception:
        return {"state": "invalid"}


def report(service, flags, versions, artifacts, evidence=None):
    """The configuration digest excludes current time, deployment and worker status."""
    commit = os.environ.get("RENDER_GIT_COMMIT", "")
    fixed = dict(
        schema=SCHEMA,
        service=service,
        flags=flags,
        versions=dict(shared_policy=GRADE_POLICY_VERSION, **versions),
        artifacts=artifacts,
    )
    return dict(
        fixed,
        policy_hash=digest(fixed),
        commit=commit if re.fullmatch("[0-9a-f]{40}", commit) else None,
        sampled_at=datetime.now(timezone.utc).isoformat(),
        evidence=evidence or {},
    )


def elapsed(last, now):
    try:
        delta = float(now) - float(last)
        return round(delta, 1) if math.isfinite(delta) and delta >= 0 else None
    except (TypeError, ValueError, OverflowError):
        return None


def assess(web, api, expected=None):
    """Independent checks for deployment, fit/calibration, data delivery and release eligibility."""
    issues = []

    def alert(sport, market, version, stage, reason):
        issues.append(dict(sport=sport, market=market, version=version, stage=stage, reason=reason))

    snapshots = {"web": web, "sports": api}
    for kind, row in snapshots.items():
        if not row or row.get("schema") != SCHEMA or row.get("service") != kind:
            alert("*", "*", None, kind, "missing_runtime")
            continue
        baseline = (expected or {}).get(kind)
        if baseline and baseline != row.get("policy_hash"):
            alert("*", "*", row["commit"], kind, "configuration_changed")
        for code, item in row["artifacts"].items():
            if item.get("state") not in ("ok", "inactive_or_missing"):
                alert(
                    code.split(".")[0],
                    "*",
                    row["versions"].get(code.split(".")[0]),
                    "artifact",
                    item.get("state"),
                )
    if not all(r and r.get("schema") == SCHEMA for r in snapshots.values()):
        return issues
    if not web["commit"] or api["commit"] != web["commit"]:
        alert("*", "*", web["commit"], "deployment", "services_differ_or_unknown")
    for key in sorted(web["flags"].keys() & api["flags"].keys()):
        if web["flags"][key] != api["flags"][key]:
            alert(key.removeprefix("member."), "*", web["commit"], "switches", "service_disagreement")
    for key in sorted(web["artifacts"].keys() & api["artifacts"].keys()):
        if web["artifacts"][key] != api["artifacts"][key]:
            alert(key.split(".")[0], "*", web["commit"], "release", "inconsistent_artifacts")
    health = web["evidence"].get("dota", {})
    if web["flags"].get("dota.worker"):
        version = health.get("model_version")
        if health.get("state") != "current":
            alert("dota", "*", version, "worker", health.get("state", "unknown"))
        if health.get("eligibility") != "passed":
            alert("dota", "*", version, "release", health.get("eligibility", "unknown"))
    return issues
