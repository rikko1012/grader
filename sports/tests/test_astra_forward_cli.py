"""Exercise the offline research command against local JSONL and SQLite only."""
from contextlib import closing
import json
from pathlib import Path
import sqlite3
import subprocess
import sys

import pytest

from scripts import astra_forward
from sports.model import locked_forward

CFG = {"version": "sm-2", "baseline_version": "sm-1", "features": ["opp_pace"]}
CUT = "2025-12-01T00:00:00Z"


def _pairs(platform="prizepicks"):
    # 60 events, five different players per event. The same underlying offers
    # may also have been observed at another platform.
    digest = locked_forward.config_hash(CFG)
    for i in range(300):
        day = f"2026-01-{i // 15 + 1:02}"
        win = i % 5 < 3
        under = i % 2 == 0
        yield dict(sport="nba", stat="points", platform=platform, scope="full_game",
                   variant="standard" if platform == "prizepicks" else "balanced",
                   event_id=f"nba:{i // 5}", player_id=f"p{i % 30}", offer_id=f"offer-{i}",
                   side="under" if under else "over", line=20.5, actual=18 if win == under else 24,
                   outcome="win" if win else "loss", forecast_at=day+"T16:00:01Z",
                   captured_at=day+"T16:00:03Z", lock_at=day+"T17:55:00Z",
                   start_at=day+"T18:00:00Z", settled_at=day+"T21:04:00Z",
                   sm1_version="sm-1", sm2_version="sm-2", config_hash=digest,
                   sm1_p=.68, sm2_p=.60, sm1_crps=2.4, sm2_crps=2.1)


def _args(folder, rows):
    config = folder / "sm2.json"
    config.write_text(json.dumps(CFG))
    evidence = folder / "matches.jsonl"
    evidence.write_text("".join(json.dumps(r) + "\n" for r in rows))
    return ["--evidence", str(evidence), "--config", str(config), "--cutoff-utc", CUT]


def test_offline_forward_real_command_cohorts_and_durable_log(tmp_path):
    full, other = list(_pairs()), list(_pairs("underdog"))
    args = _args(tmp_path, full + other[:299])
    ledger = tmp_path / "decisions.db"
    run = subprocess.run([sys.executable, "-B", "-m", "scripts.astra_forward", *args, "--decision-db", str(ledger)],
                         cwd=Path(__file__).resolve().parents[2], check=True, capture_output=True, text=True)
    output = json.loads(run.stdout)
    passed, held = output["cohorts"]
    assert passed["decision"]["promote"] and passed["scores"]["events"] == 60
    assert not held["decision"]["promote"] and held["scores"]["pairs"] == 299
    assert all(not c["activated"] and not c["stake_allowed"] and not c["autobuild_eligible"]
               for c in output["cohorts"])
    with closing(sqlite3.connect(ledger)) as db:
        rows = db.execute("SELECT model_version, config_hash, promoted, metrics_json FROM model_decisions "
                          "ORDER BY decision_id").fetchall()
    assert [r[:3] for r in rows] == [("sm-2", locked_forward.config_hash(CFG), flag) for flag in (1, 0)]
    assert [json.loads(r[3])["cohort"] for r in rows] == [passed["cohort"], held["cohort"]]
    assert all(json.loads(r[3])["evidence_sha256"] == output["evidence_sha256"] for r in rows)


@pytest.mark.parametrize("change", [
    {"offer_id": "offer-1"}, {"player_id": "p1"}, {"player_id": "p1", "line": 19.5},
    {"sm1_version": "old"}, {"config_hash": "unrelated"},
    {"captured_at": "2026-01-01T17:55:00Z"}, {"settled_at": "2100-01-01T00:00:00Z"}, {"captured_at": None},
])
def test_bad_pair_rejects_only_its_own_cohort(tmp_path, capsys, change):
    rows = list(_pairs())
    rows[0].update(change)
    astra_forward.main(_args(tmp_path, rows + list(_pairs("underdog"))))
    failed, passed = json.loads(capsys.readouterr().out)["cohorts"]
    assert not failed["decision"]["promote"] and failed["decision"]["reasons"]
    assert passed["decision"]["promote"]
    assert {p.name for p in tmp_path.iterdir()} == {"sm2.json", "matches.jsonl"}


def test_offline_forward_refuses_unrelated_database_and_malformed_input(tmp_path):
    args = _args(tmp_path, list(_pairs())[:1])
    dbpath = tmp_path / "other.db"
    with closing(sqlite3.connect(dbpath)) as db:
        db.execute("CREATE TABLE other(id INTEGER)")
    with pytest.raises(SystemExit):
        astra_forward.main([*args, "--decision-db", str(dbpath)])
    with closing(sqlite3.connect(dbpath)) as db:
        assert db.execute("SELECT name FROM sqlite_master").fetchall() == [("other",)]
    Path(args[1]).write_text('{"sport":"nba","sport":"nfl"}')
    with pytest.raises(SystemExit):
        astra_forward.main([*args, "--decision-db", str(tmp_path / "new.db")])
    assert not (tmp_path / "new.db").exists()
