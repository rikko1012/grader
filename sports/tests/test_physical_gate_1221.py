"""Physical-sport proofs grant letters to one tested cohort on a new build. Reads can only withdraw."""
import json
import os
import time
from datetime import datetime, timezone

import pytest

from sports.new_sports import current_quotes, member, physical_release as gate, settle, valcod_release as vr
from sports.tests import test_new_sports_member_1211 as M


@pytest.fixture(autouse=True)
def fresh():
    M.clock()
    member._BOARD.clear()
    member._READ.clear()
    yield
    member._BOARD.clear()
    member._READ.clear()


def _iso(at):
    return datetime.fromtimestamp(at, timezone.utc).isoformat()


def _proof(root, sport="cbb", stat="points"):
    path = gate.artifact_path(root, sport, "prizepicks", "standard", stat, "full_game")
    path.parent.mkdir(exist_ok=True)
    doc = json.loads(M.artifact(root, sport=sport, stat=stat).read_text())
    now = int(time.time()) - 2
    doc["counts"]["settled_offers"] = 420
    doc.update(producer=gate.TAG, settle_rules=settle.VERSION,
               passing_looks=[[now - 172800, 320], [now - 86400, 370], [now, 420]])
    doc = vr.finish(doc, _iso(now))
    vr._write_json(path, doc)
    return path, doc


def _board(root, sport="cbb"):
    o = M.offer(sport)
    M.offers_file(root, sport, [o])
    M.put(root, M.receipt(o))
    env = M.on(sport)
    member.run(root, env=env, sports=[sport])
    return env


def _get(root, env, sport="cbb"):
    status, body = member.board(root, sport, env)
    assert status == 200
    return M.joined(json.loads(body))[0]["policy"]


@pytest.mark.parametrize("sport", gate.SPORTS)
def test_only_this_cohort_and_shown_model(tmp_path, sport):
    _proof(tmp_path, sport)
    o = M.offer(sport)
    r = M.receipt(o)
    pol = member._policy(sport, o, r, {}, tmp_path)
    assert pol["letters"] and pol["slip_ok"] and pol["letter"]
    for change in ({"stat": "assists"}, {"platform": "underdog"}, {"scope": "first_half"}, {"variant": "other"}):
        assert not member._policy(sport, {**o, **change}, r, {}, tmp_path)["letters"]
    for change in ({"shown_model": "mw-1"}, {"version": "different"}, {"artifact_sha256": "wrong"}):
        assert not member._policy(sport, o, {**r, **change}, {}, tmp_path)["letters"]
    doc = {"sport": sport, "rows": [{"offer": o, "forecast": {**r, "shown_model": "mw-1"}, "policy": pol}]}
    served = member.regate(doc, gate.board_env(tmp_path, sport, {}))["rows"][0]["policy"]
    assert not served["letters"] and not served["slip_ok"] and served["stake_units"] == 0
    assert not member._policy(sport, o, r, {gate.SWITCH[sport]: "0"}, tmp_path)["letters"]


def test_cached_board_rechecks_publication_expiry_withdrawal_and_switches(tmp_path, monkeypatch):
    path, doc = _proof(tmp_path)
    env = _board(tmp_path)
    assert _get(tmp_path, env)["letters"]
    for key in (gate.RELEASE_SWITCH, gate.SWITCH["cbb"], "SCOUT_NEW_SPORTS_PRIZEPICKS",
                "SCOUT_NEW_SPORTS_SHADOW", "SCOUT_NEW_SPORTS_HISTORY"):
        assert not _get(tmp_path, {**env, key: "0"})["letters"]
        assert _get(tmp_path, env)["letters"]
    assert _get(tmp_path, {**env, gate.SWITCH["cfb"]: "0", "SCOUT_NEW_SPORTS_UNDERDOG": "0"})["letters"]
    monkeypatch.setattr(gate, "_wall", lambda: time.time() + gate.STALE_S)
    assert not _get(tmp_path, env)["letters"]
    monkeypatch.setattr(gate, "_wall", time.time)
    assert _get(tmp_path, env)["letters"]
    past = time.time() - gate.STALE_S - 60
    os.utime(path, (past, past))
    assert not _get(tmp_path, env)["letters"]
    path.unlink()
    assert not _get(tmp_path, env)["letters"]
    vr._write_json(path, doc)
    assert _get(tmp_path, env)["letters"]
    path.unlink()
    assert not _get(tmp_path, env)["letters"]


def test_reject_touched_old_foreign_partial_or_unverified_evaluations(tmp_path):
    path, doc = _proof(tmp_path)
    env = _board(tmp_path)
    a, b, c = doc["passing_looks"]
    bad = [{"producer": vr.TAG}, {"settle_rules": "old"}, {"now_source": "supplied_clock"},
           {"evaluated_at": _iso(time.time() + 120)}, {"evaluated_at": _iso(time.time() - gate.STALE_S - 10)},
           {"counts": {"events": 3, "settled_offers": 420}}, {"thresholds": []}, {"metrics": {}},
           {"cohort": {**doc["cohort"], "stat": "assists"}}]
    for seq in ([a, b], [a, b, [c[0], 419]], [a, [b[0] - 1, 370], c], [a, b, [c[0] + 1, 420]],
                [a, b, [c[0], 480]], [a, b, None]):
        bad.append({"passing_looks": seq})
    for change in bad:
        vr._write_json(path, vr.finish({**doc, **change}, change.get("evaluated_at", doc["evaluated_at"])))
        assert not _get(tmp_path, env)["letters"], change
        vr._write_json(path, doc)
        assert _get(tmp_path, env)["letters"]
    vr._write_json(path, {**doc, "digest": "invalid"})
    assert not _get(tmp_path, env)["letters"]
    path.write_text("{")
    assert not _get(tmp_path, env)["letters"]


def test_withdrawal_during_board_encoding_cannot_publish_or_cache_a_stale_letter(tmp_path, monkeypatch):
    path, _ = _proof(tmp_path)
    env = _board(tmp_path)
    original = member.regate

    def withdraw(doc, env):
        result = original(doc, env)
        assert M.joined(result)[0]["policy"]["letters"]
        path.unlink()
        return result

    monkeypatch.setattr(member, "regate", withdraw)
    assert not _get(tmp_path, env)["letters"]
    assert "cbb" not in member._BOARD


def test_independent_owner_artifact_and_no_automatic_fallback(tmp_path):
    path, doc = _proof(tmp_path)
    path.unlink()
    manual = M.artifact(tmp_path, sport="cbb")
    env = M.on("cbb", art=manual)
    o = M.offer("cbb")
    r = M.receipt(o)
    assert member._policy("cbb", o, r, env, tmp_path)["letters"]
    assert not member._policy("cbb", o, r, {**env, gate.RELEASE_SWITCH: "0"}, tmp_path)["letters"]
    vr._write_json(manual, doc)
    assert not member._policy("cbb", o, r, env, tmp_path)["letters"]
    assert gate.env_for(tmp_path, "cod", o, env) is env
    assert gate.board_key(tmp_path, "cod", env) == ()


def test_new_approval_requires_rebuild_and_mismatched_slip_is_withheld(tmp_path, monkeypatch):
    env = _board(tmp_path)
    assert not _get(tmp_path, env)["letters"]
    _proof(tmp_path)
    assert not _get(tmp_path, env)["letters"]
    member.run(tmp_path, env=env, sports=["cbb"])
    doc = M.snap(tmp_path, "cbb")
    row = M.joined(doc)[0]
    o = row["offer"]
    q = {"id": row["row_id"], "rev": o["revision"], "line": o["line"], "side": "over"}
    monkeypatch.setattr(current_quotes, "current", lambda *a, **kw: doc)
    assert member.validate(tmp_path, "cbb", q, env)[1]["ok"]
    row["forecast"]["shown_model"] = "other"
    result = member.validate(tmp_path, "cbb", q, env)[1]
    assert not result["ok"] and "withheld" in result["problems"] and result["current"]["letter"] is None


def test_summary_never_approves_or_exposes_rows(tmp_path):
    gate.summary_path(tmp_path, "nhl").write_bytes(b" " * (gate.SUMMARY_MAX + 1))
    gate.summary_path(tmp_path, "cfb").write_text("not-json")
    vr._write_json(gate.summary_path(tmp_path, "cbb"), {"producer": gate.TAG, "state": "published",
                   "cohorts": {"test": {"private_data": "secret"}}, "letters_authorised": ["test"]})
    assert gate.read(tmp_path) == {"cbb": {"state": "published", "cohort_count": 1, "letters_authorised": 1}}
    o = M.offer("cbb")
    assert not member._policy("cbb", o, M.receipt(o), {}, tmp_path)["letters"]


def test_wall_clock_worker_reports_only_the_compact_status(tmp_path, monkeypatch):
    from sports import service
    from sports.new_sports import shadow
    root = tmp_path / "new_sports"
    root.mkdir()
    env = {shadow.ENV_FLAG: "1", vr.RELEASE_SWITCH: "0"}
    off = shadow.run(root, env={**env, gate.RELEASE_SWITCH: "0"}, sports=["cbb"], rss=lambda: 50.)
    assert "physical_release" not in off and gate.read(root) == {}
    report = shadow.run(root, env=env, sports=["cbb"], rss=lambda: 50.)
    assert report["physical_release"]["sport"] == "cbb"
    assert report["physical_release"]["approved"] == 0
    monkeypatch.setattr(service, "ops", lambda: {})
    monkeypatch.setattr(service, "alerts", lambda _: [])
    monkeypatch.setattr(service, "storage_runway_state", lambda _: None)
    status = service.ops_with_alerts()["physical_release"]
    assert status == gate.read(root) and status["cbb"]["state"] == report["physical_release"]["state"]
    assert "cohorts" not in status["cbb"]


@pytest.fixture(autouse=True)
def _ga1_rollback(monkeypatch):
    """ga-1 (owner 2026-12-21) opened the evidence gates these tests pin. They now pin the rollback GRADE_ALL_OPEN=0, which
    must restore the 2026-12-20 behaviour exactly; the opened defaults are covered by test_grade_all_1221.py."""
    monkeypatch.setenv("GRADE_ALL_OPEN", "0")
