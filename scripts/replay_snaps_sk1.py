"""sk-1 replay (SPORTS_NFL_SNAPS_KEEP): what an NFL season refresh does to the history when the snap-count and
play-by-play files cannot be fetched.

Works on a COPY of a history.db (the source is never opened for writing) and a folder of saved nflverse release files
(games.csv, players.csv, stats_player_week_<season>.csv, snap_counts_<season>.csv, play_by_play_<season>.csv.gz).
Runs datasets.nfl_build for one season three ways and counts, per way: rows, rows with no snap share
(offense_pct NULL), zero-participation rows (played, no stats row), rows with no red-zone columns.
  all files   - every file present (the normal refresh)
  off         - snap counts + play-by-play unavailable, switch off (the behaviour on main)
  sk-1        - same failure, switch on, the saved copies of those two files on disk
  python scripts/replay_snaps_sk1.py <history.db> <files dir> [--season 2026]"""
from __future__ import annotations

import argparse
import json
import os
import shutil
import sys
import tempfile
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))


def _counts(con, season):
    q = lambda sql: con.execute(sql, (season,)).fetchone()[0]      # noqa: E731
    return {"rows": q("SELECT COUNT(*) FROM nfl_pg WHERE season = ?"),
            "no_snap_share": q("SELECT COUNT(*) FROM nfl_pg WHERE season = ? AND offense_pct IS NULL"),
            "zero_rows": q("SELECT COUNT(*) FROM nfl_pg WHERE season = ? AND name IS NULL AND offense_snaps > 0"),
            "no_red_zone": q("SELECT COUNT(*) FROM nfl_pg WHERE season = ? AND rz_targets IS NULL"),
            "weeks": q("SELECT COUNT(DISTINCT week) FROM nfl_pg WHERE season = ?")}


def replay(history, files_dir, season=2026):
    from sports import config, net
    from sports.model import datasets
    files_dir = Path(files_dir)
    opt = (f"snap_counts_{season}.csv", f"play_by_play_{season}.csv.gz")
    out = {}
    tmp = Path(tempfile.mkdtemp(prefix="sk1_"))
    real_dir, real_dl = config.DATA_DIR, datasets._download
    prev = os.environ.get("SPORTS_NFL_SNAPS_KEEP")
    try:
        config.DATA_DIR = tmp
        fdir = datasets.db_path().parent / "files"
        fdir.mkdir(parents=True, exist_ok=True)
        for p in files_dir.iterdir():
            if p.is_file():
                shutil.copy2(p, fdir / p.name)              # the saved copies (_download reuses / falls back)

        def fresh(con, name, url, gz=False):                # every file read from the folder (no network)
            os.utime(fdir / name)
            return real_dl(con, name, url, gz)

        def failing(con, name, url, gz=False):              # the two optional files answer 404
            if name in opt:
                raise net.HttpError(404, url)
            return fresh(con, name, url, gz)
        for way, dl, flag in (("all files", fresh, "0"), ("off", failing, "0"), ("sk-1", failing, "1")):
            db = tmp / f"{way.replace(' ', '_')}.db"
            shutil.copyfile(history, db)                    # (copyfile: never the read-only flag)
            os.environ["SPORTS_NFL_SNAPS_KEEP"] = flag
            datasets._download = dl
            con = datasets.connect(db)
            try:
                before = _counts(con, season)
                if way == "all files":
                    out["installed"] = before
                res = datasets.nfl_build(con, seasons=(season,))
                out[way] = {**_counts(con, season), "build": {k: v for k, v in res.items() if k != "kept_previous"},
                            "kept_previous": bool(res.get("kept_previous"))}
            finally:
                con.close()
                datasets._download = real_dl
    finally:
        config.DATA_DIR = real_dir
        if prev is None:
            os.environ.pop("SPORTS_NFL_SNAPS_KEEP", None)
        else:
            os.environ["SPORTS_NFL_SNAPS_KEEP"] = prev
        shutil.rmtree(tmp, ignore_errors=True)
    return out


def main(argv=None):
    ap = argparse.ArgumentParser(prog="python scripts/replay_snaps_sk1.py")
    ap.add_argument("history")
    ap.add_argument("files")
    ap.add_argument("--season", type=int, default=2026)
    a = ap.parse_args(argv)
    out = replay(a.history, a.files, a.season)
    print(json.dumps(out, indent=1, default=str))
    return out


if __name__ == "__main__":
    main()
