"""bm-1 replay (SPORTS_POOL_BOARD_MODEL): member slip-pool legs whose forecast / side / chance would change.

Read-only on the canonical store (mode=ro). Builds the member pool twice per (league, platform) - switch off, then on -
and compares each offer's leg (model, forecast id, side) and eligibility. No file is written.
  python scripts/replay_pool_bm1.py [--leagues nba nfl] [--platforms prizepicks underdog] [--db <canonical.db>]
Run in the scout-sports-api Shell; never on a downloaded production database."""
from __future__ import annotations

import argparse
import json
import os
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))


def _legs(pl):
    from sports.slips import pool
    out = {}
    for oid in pl["state"]:
        st = pool.offer_state(pl, oid)
        leg = st[5] or {}
        out[oid] = (bool(st[3]), leg.get("model_version"), leg.get("forecast_id"), leg.get("side"))
    return out


def replay(con, league, platform, now=None):
    from sports.slips import pool
    res = {}
    prev = os.environ.get("SPORTS_POOL_BOARD_MODEL")
    try:
        for flag in ("0", "1"):
            os.environ["SPORTS_POOL_BOARD_MODEL"] = flag
            res[flag] = _legs(pool.build(con, league, platform, now=now, policy="member"))
    finally:
        if prev is None:
            os.environ.pop("SPORTS_POOL_BOARD_MODEL", None)
        else:
            os.environ["SPORTS_POOL_BOARD_MODEL"] = prev
    off, on = res["0"], res["1"]
    moved = [k for k in off if off[k] != on.get(k)]
    models_off = {}
    for k in off:
        if off[k][0]:
            models_off[off[k][1]] = models_off.get(off[k][1], 0) + 1
    return {"league": league, "platform": platform, "offers": len(off),
            "eligible_off": sum(1 for v in off.values() if v[0]), "eligible_on": sum(1 for v in on.values() if v[0]),
            "leg_models_off": models_off, "moved": len(moved),
            "side_changed": sum(1 for k in moved if off[k][3] != (on.get(k) or (None,) * 4)[3]),
            "examples": [{"offer_id": k, "off": off[k], "on": on.get(k)} for k in moved[:10]]}


def main(argv=None):
    from sports import store
    ap = argparse.ArgumentParser(prog="python scripts/replay_pool_bm1.py")
    ap.add_argument("--leagues", nargs="*", default=["nba", "nfl"])
    ap.add_argument("--platforms", nargs="*", default=["prizepicks", "underdog"])
    ap.add_argument("--db")
    a = ap.parse_args(argv)
    con = store.connect(a.db, read_only=True)
    try:
        out = [replay(con, lg, p) for lg in a.leagues for p in a.platforms]
    finally:
        con.close()
    print(json.dumps(out, indent=1, default=str))
    return out


if __name__ == "__main__":
    main()
