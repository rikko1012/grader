"""Evaluate normalized prospective pairs offline. Emits JSON, never activates a model.

python -B -m scripts.astra_forward --config sm2.json --cutoff-utc 2026-01-01T00:00:00Z \
    --evidence pairs.jsonl [--decision-db research.sqlite]

Config is the original JSON object with version "sm-2". Each JSONL object is one
joint capture for a single decided side, with these fields:
  sport, stat, platform, variant, scope, offer_id, event_id, player_id, line, side
  forecast_at, captured_at, start_at, settled_at (offset timestamps), actual, outcome
  sm1_version ("sm-1"), sm2_version ("sm-2"), config_hash (locked_forward.config_hash)
  sm1_p, sm2_p (win conditional on no push), sm1_crps, sm2_crps.
Include earlier lock_at / expires_at and separate model forecast times when applicable.
Supply one preselected offer per player and event in each cohort, even if the
book moved its line and issued another ID. Optional projections are diagnostic. The input
must come from an independent capture/settlement join. This tool cannot authenticate
the source or recreate forecasts. A completed evaluation can contain failed cohorts.
"""
from __future__ import annotations

import argparse
from collections import defaultdict
from contextlib import closing
from datetime import datetime, timezone
import hashlib
import json
from pathlib import Path
import sqlite3
import sys

if __package__ in (None, ""):
    sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from sports.model import locked_forward as forward, pipeline_runtime as runtime

COHORT = ("sport", "stat", "platform", "variant", "scope")
APP_ID = 0x41535452  # ASTR, dedicated offline decision ledger


def _object(pairs):
    obj = dict(pairs)
    if len(obj) != len(pairs):
        raise ValueError("duplicate JSON field")
    return obj


def _load(text):
    obj = json.loads(text, object_pairs_hook=_object)
    if not isinstance(obj, dict):
        raise ValueError("expected JSON object")
    json.dumps(obj, allow_nan=False)
    return obj


def _read(path):
    digest = hashlib.sha256()
    groups = defaultdict(list)
    with path.open("rb") as source:
        for number, line in enumerate(source, 1):
            digest.update(line)
            if not line.strip():
                continue
            try:
                row = _load(line)
                key = tuple(row.get(k) for k in COHORT)
                if not all(forward._identifier(v) and v == v.lower() for v in key):
                    raise ValueError("missing or noncanonical cohort")
            except ValueError as exc:
                raise ValueError(f"evidence line {number}: {exc}") from exc
            groups[key].append(row)
    if not groups:
        raise ValueError("empty evidence file")
    return digest.hexdigest(), groups


def _evaluate(key, rows, config, cutoff, now):
    cohort = dict(zip(COHORT, key))
    result = {"cohort": cohort, "input_rows": len(rows), "research_only": True,
              "activated": False, "stake_allowed": False, "autobuild_eligible": False}
    try:
        selections = set()
        for row in rows:
            if row.get("outcome") in ("win", "loss"):
                # One result cannot earn a second observation via a moved line
                # or a fresh provider ID. Do not select among duplicates post hoc.
                selection = (row.get("event_id"), row.get("player_id"))
                if not all(map(forward._identifier, selection)):
                    raise ValueError("missing event or player identity")
                if selection in selections:
                    raise ValueError("duplicate player result in cohort")
                selections.add(selection)
                # Never let a future settlement or an unobserved forecast supply evidence.
                forward._ts(row.get("captured_at"))
                if forward._ts(row.get("settled_at")) > now.timestamp():
                    raise forward.LeakError("future settlement")
        report = forward.run_locked_forward(rows, cutoff_utc=cutoff, config=config)
        decision = forward.promotion_decision(report)
        if decision["promote"] and (decision["approved_cohorts"] != [cohort]
                                   or decision["config_hash"] != forward.config_hash(config)
                                   or decision["model_version"] != config["version"]):
            raise ValueError("decision scope mismatch")
        result.update(report_hash=report["report_hash"], scores=report["overall"],
                      excluded_markets=report["excluded_markets"])
    except (ValueError, OverflowError) as exc:
        decision = {"promote": False, "model_version": "sm-1", "config_hash": forward.config_hash(config),
                    "cutoff_utc": cutoff, "approved_markets": [], "approved_cohorts": [], "reasons": [str(exc)]}
    result["decision"] = decision
    return result


def _log(path, output, now):
    with closing(sqlite3.connect(path)) as db:
        app = db.execute("PRAGMA application_id").fetchone()[0]
        if app != APP_ID:
            if app or db.execute("SELECT 1 FROM sqlite_master LIMIT 1").fetchone():
                raise ValueError("use a dedicated offline Astra decision database")
            db.execute(f"PRAGMA application_id={APP_ID}")
        runtime.init_db(db)
        with db:
            db.execute("BEGIN IMMEDIATE")
            for item in output["cohorts"]:
                metrics = {"evidence_sha256": output["evidence_sha256"], "schema": output["schema"], **item}
                item["decision_id"] = runtime.record_model_decision(
                    db, output["candidate_version"], output["config_hash"], item["decision"], metrics, now=now)


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--config", type=Path, required=True)
    parser.add_argument("--cutoff-utc", required=True)
    parser.add_argument("--evidence", type=Path, required=True)
    parser.add_argument("--decision-db", type=Path, help="optional, dedicated SQLite research log")
    args = parser.parse_args(argv)
    try:
        now = datetime.now(timezone.utc)
        config = _load(args.config.read_bytes())
        if config.get("version") != "sm-2" or config.get("baseline_version", "sm-1") != "sm-1":
            raise ValueError("expected sm-2 candidate and sm-1 baseline")
        forward._ts(args.cutoff_utc)
        digest, groups = _read(args.evidence)
        output = {"schema": forward.SCHEMA, "candidate_version": config["version"],
                  "config_hash": forward.config_hash(config), "cutoff_utc": args.cutoff_utc,
                  "evidence_sha256": digest, "evaluated_at": now.isoformat(),
                  "cohorts": [_evaluate(k, groups[k], config, args.cutoff_utc, now) for k in sorted(groups)]}
        if args.decision_db is not None:
            if args.decision_db.resolve() in (args.evidence.resolve(), args.config.resolve()):
                raise ValueError("decision database must be separate from inputs")
            _log(args.decision_db, output, now)
        print(json.dumps(output, sort_keys=True, allow_nan=False))
    except (OSError, sqlite3.Error, ValueError, OverflowError) as exc:
        parser.error(str(exc))


if __name__ == "__main__":
    main()
