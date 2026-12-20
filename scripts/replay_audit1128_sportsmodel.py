"""Before/after count for the audit 2026-11-28 sportsmodel switches (read-only; never writes the history).

    python scripts/replay_audit1128_sportsmodel.py [--history PATH]

PATH = a ds-1 history copy (default: the packaged sports/model/artifacts/history_ds1_2026-10-23.db.gz, decompressed to a
temp file). In production the copy is <SPORTS_DATA_DIR>/model/fwd/history.db (run in the sports Shell, read-only).

SPORTS_FIX_POS_ORDER   players whose upcoming-row position differs off vs on - raw, and after the mapping the model
                       uses (NFL FB -> RB; NBA C / F / G). Only a MAPPED change can move a forecast.
SPORTS_FIX_CRAWL_RETRY NBA crawl items that used up their attempts (never read again while off; retried daily when on).
"""
from __future__ import annotations

import argparse
import gzip
import json
import os
import shutil
import sqlite3
import sys
import tempfile
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))


def _open(path):
    con = sqlite3.connect(f"file:{Path(path).as_posix()}?mode=ro", uri=True)
    con.row_factory = sqlite3.Row
    return con


def positions(con, league, on):
    from sports.model import forward
    old = os.environ.get("SPORTS_FIX_POS_ORDER")
    os.environ.pop("SCOUT_NFL_TWO_WAY", None)
    try:
        if on:
            os.environ["SPORTS_FIX_POS_ORDER"] = "1"
        else:
            os.environ["SPORTS_FIX_POS_ORDER"] = "0"         # default ON since unpark-2: off must be explicit
        return forward.upcoming_positions(con, league)
    finally:
        if old is None:
            os.environ.pop("SPORTS_FIX_POS_ORDER", None)
        else:
            os.environ["SPORTS_FIX_POS_ORDER"] = old


def mapped(league, p):
    from sports.model import featurize
    if league == "nba":
        return featurize._pos_nba(p)
    return "RB" if p == "FB" else p


def run(path):
    con = _open(path)
    out = {"history": str(path)}
    try:
        for lg in ("nba", "nfl"):
            off, on = positions(con, lg, False), positions(con, lg, True)
            raw = sorted(k for k in off if off[k] != on.get(k))
            mp = sorted(k for k in raw if mapped(lg, off[k]) != mapped(lg, on.get(k)))
            out[f"pos_order_{lg}"] = {"players": len(off), "raw_changes": len(raw), "mapped_changes": len(mp),
                                      "mapped_examples": [(k, off[k], on.get(k)) for k in mp[:10]]}
        rows = con.execute("SELECT item, attempts, error, updated_at FROM crawl WHERE league='nba' AND "
                           "state='failed' AND attempts >= 4").fetchall()
        out["crawl_exhausted_nba"] = {"items": len(rows), "rows": [dict(r) for r in rows[:20]]}
    finally:
        con.close()
    return out


def main(argv=None):
    ap = argparse.ArgumentParser()
    ap.add_argument("--history")
    a = ap.parse_args(argv)
    if a.history:
        print(json.dumps(run(a.history), indent=1))
        return
    gz = ROOT / "sports" / "model" / "artifacts" / "history_ds1_2026-10-23.db.gz"
    d = tempfile.mkdtemp(prefix="replay1128_")
    try:
        p = Path(d) / "history.db"
        with gzip.open(gz, "rb") as f, open(p, "wb") as g:
            shutil.copyfileobj(f, g)
        print(json.dumps(run(p), indent=1))
    finally:
        shutil.rmtree(d, ignore_errors=True)


if __name__ == "__main__":
    main()
