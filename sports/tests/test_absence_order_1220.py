"""Teammate-absence features are the same bytes in every process.

_team_absence sums the EW minutes of absent rotation players in the order of a dict that is filled from a set of
player ids. String hashing changes per process (PYTHONHASHSEED). Before 43c1ec0ee (2026-12-14) that order changed the
last bit of absent_share / absent_share_lag, and with it the sm-1 / mi-1 data_version (the sha of the feature row). On
the 2026-11-11 real NBA history the unsorted order moved 381-403 of 88,374 rows by 1 ulp depending on the seed. This
test pins it: the NBA frame is built under two hash seeds in separate processes and must match byte for byte,
including an upcoming game with an injury report and one without."""
import json
import os
import subprocess
import sys
from datetime import datetime, timedelta, timezone
from pathlib import Path

import numpy as np

from sports.model import datasets

ROOT = Path(__file__).resolve().parents[2]
TEAMS = ("NY", "BOS", "LAL", "MIA")
T0 = datetime(2025, 11, 1, tzinfo=timezone.utc)

_PROBE = r"""
import hashlib, json, sys
import numpy as np
from sports.model import datasets, featurize
up = json.loads(sys.argv[2])
con = datasets.connect(sys.argv[1])
f = featurize.nba_frame(con, upcoming=up, absences={("nba:espn:UP1", "NY"): ["nba:player:espn:NY1", "nba:player:espn:NY3"]},
                        with_lags=False)
lag, now = np.ascontiguousarray(f.f("absent_share_lag")), np.ascontiguousarray(f.f("absent_share"))
is_up = np.asarray(f["is_up"]) == 1
print(json.dumps({"lag": lag.tobytes().hex(), "now": now.tobytes().hex(),
                  "lag_pos": int((np.nan_to_num(lag) > 0).sum()), "n": int(len(lag)),
                  "up_now": [None if x != x else float(x) for x in now[is_up]]}))
"""


def _history(path):
    """Four teams, 13 players a side, ~20% did-not-play rows: absent rotations of several players at once, so the
    summation order matters."""
    con = datasets.connect(path)
    rng = np.random.default_rng(11)
    for g in range(60):
        a, b = rng.choice(4, 2, replace=False)
        home, away = TEAMS[a], TEAMS[b]
        start = (T0 + timedelta(hours=20 * g)).strftime("%Y-%m-%dT%H:%M:%SZ")
        gid = f"nba:espn:{9000 + g}"
        con.execute("INSERT INTO games (league, game_id, season, season_type, start_utc, home, away, status, source, "
                    "observed_at, known_at) VALUES ('nba',?,2026,'regular',?,?,?,'final','test',?,?)",
                    (gid, start, home, away, start, start))
        for abbr, opp in ((home, away), (away, home)):
            tot = dict(pts=0.0, fga=0.0, fta=0.0, oreb=0.0, tov=0.0, min=0.0)
            for j in range(13):
                pid = f"nba:player:espn:{abbr}{j}"
                played = 1 if rng.random() > 0.2 else 0
                mins = float(max(0, rng.normal(34 - 2.3 * j, 5))) * played + rng.random() / 7
                pts, fga = float(rng.poisson(0.6 * mins)), float(rng.poisson(0.4 * mins))
                con.execute("INSERT INTO nba_pg (game_id, player_id, name, team, opp, home, starter, played, position, "
                            "min, pts, fga, fta, fg3m, fg3a, reb, ast, tov, oreb) VALUES "
                            "(?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)",
                            (gid, pid, pid, abbr, opp, int(abbr == home), int(j < 5), played, "G" if j % 2 else "F",
                             mins, pts, fga, 2.0, 1.0, 4.0, 5.0, 3.0, 1.0, 1.0))
                for k, v in (("pts", pts), ("fga", fga), ("fta", 2.0), ("oreb", 1.0), ("tov", 1.0), ("min", mins)):
                    tot[k] += v
            con.execute("INSERT INTO nba_tg (game_id, team, opp, home, pts, fga, fta, oreb, tov, player_min) "
                        "VALUES (?,?,?,?,?,?,?,?,?,?)", (gid, abbr, opp, int(abbr == home), tot["pts"], tot["fga"],
                                                         tot["fta"], tot["oreb"], tot["tov"], tot["min"]))
    con.commit()
    con.close()
    start = (T0 + timedelta(hours=20 * 61)).strftime("%Y-%m-%dT%H:%M:%SZ")
    up = []
    for gid, team, opp, home in (("nba:espn:UP1", "NY", "BOS", 1), ("nba:espn:UP2", "LAL", "MIA", 1)):
        for t, o, hm in ((team, opp, home), (opp, team, 1 - home)):
            up += [{"game_id": gid, "player_id": f"nba:player:espn:{t}{j}", "team": t, "opp": o, "home": hm,
                    "start_utc": start, "season": 2026, "season_type": "regular", "position": "G" if j % 2 else "F"}
                   for j in range(13)]
    return up


def _frame_in_process(db, up, seed):
    env = {**os.environ, "PYTHONHASHSEED": str(seed), "PYTHONPATH": str(ROOT)}
    r = subprocess.run([sys.executable, "-c", _PROBE, str(db), json.dumps(up)], cwd=ROOT, capture_output=True,
                       text=True, env=env)
    assert r.returncode == 0, r.stderr[-2000:]
    return json.loads(r.stdout.strip().splitlines()[-1])


def test_absence_shares_are_identical_bytes_under_two_hash_seeds(tmp_path):
    db = tmp_path / "history.db"
    up = _history(db)
    a, b = _frame_in_process(db, up, 0), _frame_in_process(db, up, 1)
    assert a["lag_pos"] > 100                         # the fixture really has absent rotation players (not all zeros)
    ny = [x for x in a["up_now"] if x is not None]
    assert ny and all(x > 0 for x in ny)              # the reported game is filled from the injury report ...
    assert any(x is None for x in a["up_now"])        # ... and the game without a report stays unknown (NaN)
    assert a["lag"] == b["lag"]
    assert a["now"] == b["now"]
    assert a == b
