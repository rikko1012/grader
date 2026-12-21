"""NS-REL-3 producer checks. Only test-folder forecast and settlement receipts are used."""
import json
import os
import sqlite3
import time
from contextlib import closing
from datetime import timedelta
from types import SimpleNamespace

import pytest

from gradecore import new_sports_policy as policy, new_sports_protocol as protocol
from sports.new_sports import forecast, physical_evaluation as run, physical_release as gate
from sports.new_sports import settle, shadow, valcod_release as core
from sports.tests.test_physical_evidence_1221 import AT, START, joined, market


def tick(root, sports=("mlb",), env=None, rss=lambda: 90, **kw):
    return run.run_due(root, env or {}, sports, rss=rss, max_rss_mb=280, **kw)


def test_real_compact_and_settlements_stay_in_their_league(tmp_path):
    for sport in ("cbb", "wnba"):
        joined(tmp_path, *market(sport, "prizepicks"))
    assert tick(tmp_path, ("cbb", "wnba")) == {"state": "published", "sport": "cbb", "approved": 0}
    assert list(gate.read(tmp_path)) == ["cbb"]
    doc = json.loads((tmp_path / gate.LOOKS / "cbb.prizepicks.standard.pra.full_game.json").read_text())
    assert doc["counts"]["selected"] == doc["counts"]["settled_offers"] == 1
    assert doc["metrics"]["projection"]["baseline"]["mae"] == 0
    assert doc["verdict"] != protocol.ELIGIBLE
    assert tick(tmp_path, ("cbb", "wnba"))["sport"] == "wnba"
    assert tick(tmp_path, ("cbb", "wnba")) == "recent"
    assert not (tmp_path / core.INDEX).exists()
    assert not (tmp_path / core.FOLDER).exists()
    assert not list((tmp_path / gate.FOLDER).glob("*.json"))


def population(root, first, stop, *, fail=False):
    """Expand a genuine MLB forecast to many distinct synthetic event/player IDs in one transaction.

    The model predicts 68.36% over versus an empirical 87.5%. Hits occur on 68% of lines until the failure block.
    """
    r, final = market("mlb", "prizepicks")
    o, ident = r["shadow"]["offer"], r["identity"]
    with closing(forecast._connect(root / forecast.DB_NAME)) as f, f, closing(settle._connect(root / settle.DB_NAME)) as s, s:
        for i in range(first, stop):
            r["offer_id"] = o["offer_id"] = str(i)
            for k, label in (("event_id", f"e{i // 5}"), ("player_id", f"p{i}")):
                ident[k] = r[k] = final[k] = "mlb:mlb:" + label
                o[k] = ident["proof"]["provider_" + k] = "mlb:prizepicks:" + label
            r["quote"], r["quote_hash"], _ = forecast.quote_of(o, AT)
            r["inputs_hash"] = forecast._digest({
                "inputs": r["inputs"], "prior": r["prior"], "version": r["version"], "artifact": r["artifact_sha256"],
                "offer": [r[k] for k in ("sport", "platform", "offer_id", "market", "period", "line",
                                          "event_id", "player_id", "start_at")],
                "quote_hash": r["quote_hash"], "mode": r["availability_mode"]})
            f.execute("INSERT INTO forecasts VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)", (
                str(i), r["version"], "mlb", o["platform"], str(i), r["event_id"], r["player_id"], o["stat"],
                o["scope"], o["line"], r["forecast_at"], r["start_at"], r["inputs_hash"], "ok", json.dumps(r)))
            final["stats"] = {"hits": int(not fail and (i * 17) % 25 < 17), "plate_appearances": 4}
            final["_revision"] = f"box{i}"
            for side in o["sides"]:
                result = settle.settle(o, ident, side, [final], settled_at=(START + timedelta(hours=5)).isoformat())
                key = settle.offer_key(result)
                result.update(offer_key=key, seq=1, supersedes=None, shadow={"clock": "wall", "runner": shadow.RUNNER,
                              "forecast_inputs_hash": r["inputs_hash"]})
                s.execute("INSERT INTO receipts VALUES(?,?,?,?,?,?,?)", (
                    key, key, 1, None, result["settled_at"], result["status"], json.dumps(result)))


def test_three_spaced_successes_then_a_failure_withdraws_approval(tmp_path, monkeypatch):
    now = int(time.time()) + 1
    monkeypatch.setattr(run, "time", SimpleNamespace(time=lambda: now, gmtime=time.gmtime, strftime=time.strftime))
    monkeypatch.setattr(gate, "_wall", lambda: now)
    group = ("mlb", "prizepicks", "standard", "hits", "full_game")
    path = gate.artifact_path(tmp_path, *group)
    offer = dict(zip(protocol.COHORT_KEYS, group))
    for i, (lo, hi) in enumerate(((0, 300), (300, 350), (350, 400))):
        population(tmp_path, lo, hi)
        now += core.STREAK_GAP_S
        assert tick(tmp_path) == {"sport": "mlb", "state": "published", "approved": int(i == 2)}
        assert path.exists() == (i == 2)
        assert tick(tmp_path) == "recent"
    os.utime(path, (now, now))
    doc = json.loads(path.read_text())
    assert [n for _, n in doc["passing_looks"]] == [300, 350, 400]
    assert not protocol.artifact_problems(doc, doc["cohort"])
    env = gate.env_for(tmp_path, "mlb", offer, {})
    assert env[policy.ARTIFACT_ENV] == str(path)
    assert policy.status("mlb", protocol.MODEL_VERSION, env, platform="prizepicks", variant="standard", stat="hits",
                         scope="full_game", model_artifact_sha256=protocol.MODEL_ARTIFACT_SHA256)["letters"]
    assert policy.ARTIFACT_ENV not in gate.env_for(tmp_path, "mlb", dict(offer, stat="runs"), {})
    now += core.CYCLE_S + 1
    population(tmp_path, 400, 500, fail=True)
    assert tick(tmp_path) == {"sport": "mlb", "state": "published", "approved": 0}
    assert not path.exists()
    assert not policy.status("mlb", protocol.MODEL_VERSION, gate.env_for(tmp_path, "mlb", offer, env),
                             platform="prizepicks", variant="standard", stat="hits", scope="full_game",
                             model_artifact_sha256=protocol.MODEL_ARTIFACT_SHA256)["letters"]


@pytest.mark.parametrize("kwargs,state", [
    ({"rss": lambda: None}, "MemoryError"), ({"rss": lambda: 190}, "MemoryError"),
    ({"seconds": 0}, "TimeoutError"), ({"seconds": 1.5}, "behind"),
])
def test_exhaustion_never_publishes_partial_evidence(tmp_path, kwargs, state):
    joined(tmp_path, *market("mlb"))
    assert tick(tmp_path, **kwargs)["state"] == state
    assert gate.read(tmp_path)["mlb"]["complete"] is False
    assert not (tmp_path / gate.FOLDER).exists()
    assert not (tmp_path / gate.LOOKS).exists()


@pytest.mark.parametrize("limit,state", [("MAX_GROUP", "group_limit"), ("MAX_SELECTIONS", "selection_limit")])
def test_bounded_index_cannot_publish_a_subset(tmp_path, monkeypatch, limit, state):
    joined(tmp_path, *market("mlb"))
    monkeypatch.setattr(run, limit, 0)
    assert tick(tmp_path)["state"] == state
    assert not (tmp_path / gate.LOOKS).exists()


def test_changed_settlement_snapshot_never_counts_a_look(tmp_path, monkeypatch):
    joined(tmp_path, *market("mlb"))
    original = core.latest_receipts

    def changed(path, *args, **kwargs):
        result = original(path, *args, **kwargs)
        with closing(sqlite3.connect(path)) as db, db:
            db.execute("CREATE TABLE concurrent_rotation (event TEXT)")
        return result

    monkeypatch.setattr(core, "latest_receipts", changed)
    assert tick(tmp_path)["state"] == "settlements_changed"
    assert not (tmp_path / gate.LOOKS).exists()


def test_disabled_switches_do_no_work(tmp_path):
    assert tick(tmp_path, env={gate.RELEASE_SWITCH: "0"}) == "recent"
    assert tick(tmp_path, env={gate.SWITCH["mlb"]: "0"}) == "recent"
    assert tick(tmp_path, ("valorant", "cod")) == "recent"
    assert not list(tmp_path.iterdir())


@pytest.fixture(autouse=True)
def _ga1_rollback(monkeypatch):
    """ga-1 (owner 2026-12-21) opened the evidence gates these tests pin. They now pin the rollback GRADE_ALL_OPEN=0, which
    must restore the 2026-12-20 behaviour exactly; the opened defaults are covered by test_grade_all_1221.py."""
    monkeypatch.setenv("GRADE_ALL_OPEN", "0")
