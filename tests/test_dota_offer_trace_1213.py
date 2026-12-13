"""Trace real worker decisions without exposing them to a member."""
import json
from datetime import datetime, timezone
from pathlib import Path

import pytest

import dota_offer_trace as t
from tests import test_dota_forecast_worker as fixtures


@pytest.fixture
def root(tmp_path, monkeypatch):
    monkeypatch.setenv("DOTA_FORECAST_DIR", str(tmp_path))
    monkeypatch.setenv(t.FLAG, "1")
    return tmp_path


def rec(s):
    return {
        "player": {"id": s["player_id"]},
        "event": {"id": s["event_id"], "start_utc": s["start_utc"]},
        "market": {"stat": s["stat"], "period": s["scope"]},
        "offer": {"platform": s["platform"], "offer_id": s["offer_key"],
                  "revision": s["revision"], "line": s["line"], **s["sides"]},
    }


def test_real_pass_counts_refusals_and_cannot_publish_or_leak(root):
    a = fixtures.state()
    b = fixtures.state(raw="L2", pid="no-id", name="unresolved")
    c = fixtures.state(raw="L3", stat="MAPS 1-2 Fantasy Points")
    fixtures.capture([a, b, c])
    one = fixtures.run()
    assert one["written"] == 1
    d = t.admin()
    assert d["state"] == "ok" and d["release_allowed"] is False
    assert not any(name in json.dumps(d) for name in ("Alpha", "secret", "uuid-11", "no-id"))
    assert d["worker"]["counts"] == {"identity_mismatch": 1, "ready": 1, "not_supported": 1}
    assert all(t.board_key(rec(s)) in {r["key"] for r in d["worker"]["rows"]} for s in (a,b,c))
    assert fixtures.run()["skipped"] == {"unchanged": 1}
    assert len(fixtures.forecasts()) == 1
    fixtures.capture([])
    idle = fixtures.run()
    assert idle["idle"] and t.admin()["worker"]["total"] == 0
    assert t.admin()["last_active"]["counts"] == d["worker"]["counts"]


def test_reconcile_treats_observations_as_two_different_denominators(root):
    now = 1797192000
    at = datetime.fromtimestamp(now, timezone.utc).isoformat()
    clock = dict(finished_at=at, ok_at=at, model_version="dota-a")
    st = dict(clock)
    states = [dict(fixtures.state(raw="x"+str(i)), state_id=str(i)) for i in range(9)]
    t.begin(st, states)
    for s in states:
        t.mark(st, s, "ready", "written")
    t.mark(st, states[0], "identity_mismatch", "alias_player_not_in_lineup")
    t.mark(st, states[1], "model_refusal", "future_input")
    t.mark(st, states[7], "worker_error", "https://vendor.invalid/?token=should_not_leak")
    t.finish(st, root, fixtures.w._write_json)
    assert "should_not_leak" not in (root/t.PASS).read_text("utf-8")
    worker = t._read(root/t.PASS)
    snapshot = dict(at=now, index={i:rec(s) for i,s in enumerate(states[:-1])},
                    estimates={2:{"letter":None}, 3:{"letter":"B"}},
                    conflicts={4}, warming={8:rec(states[8])})
    snapshot["index"][6]["offer"]["line"] += 1
    got = t.reconcile(worker,clock,snapshot,now)
    assert got["total"] == sum(got["counts"].values()) == 9
    assert [x["stage"] for x in got["rows"]] == [
        "identity_mismatch","model_refusal","withheld_letters","graded","identity_mismatch",
        "index_or_join_gap","unmatched_revision","worker_error","loading"]
    assert got["rows"][0]["worker_detail"] == "alias_player_not_in_lineup"
    assert t.reconcile(worker,dict(clock,model_version="dota-b"),snapshot,now)["worker"] == "trace_unavailable"
    assert t.reconcile(worker,clock,snapshot,now+123)["total"] is None
    snapshot["at"] = now+2500
    stale = t.reconcile(worker,clock,snapshot,now+2500)
    assert stale["worker"] == "stale_worker" and stale["rows"][0]["stage"] == "stale_worker"
    assert stale["rows"][0]["worker_detail"] is None
    assert t.reconcile(worker,clock,None,now)["total"] is None
    assert t.reconcile(worker,dict(clock,failed=True),None,now)["worker"] == "worker_error"


def test_unmatched_key_cannot_borrow_proof_from_other_book_scope_revision_side_or_player():
    a = fixtures.state()
    k = t.worker_key(a)
    assert k == t.board_key(rec(a))
    for field, value in (("player_id","unrelated"),("scope","Map 3"),("revision","new"),
                         ("platform","prizepicks"),("event_id","another"),("stat","Assists"),
                         ("line",1.5),("start_utc","2031-02-03T00:00:00+00:00")):
        assert k != t.worker_key(dict(a, **{field:value}))
    assert t.worker_key(fixtures.state(under=True)) != k


def test_disabled_and_broken_trace_do_not_stop_real_worker(root, monkeypatch):
    fixtures.capture([fixtures.state()])
    monkeypatch.setenv(t.FLAG, "0")
    assert fixtures.run()["written"] == 1 and t.admin() == {"state":"off"}
    assert not (root/t.PASS).exists()
    monkeypatch.setenv(t.FLAG, "1")
    (root/t.PASS).mkdir()
    st = fixtures.run()
    assert not st.get("failed") and st["offer_trace"]["state"] == "write_failed"
    assert t.admin()["worker"]["state"] == "invalid" and len(fixtures.forecasts()) == 1


def test_owner_only_no_store():
    src = (Path(t.__file__).parent/"server.py").read_text("utf-8")
    route = src.split('if u.path == "/admin/dota/offer-trace.json"',1)[1].splitlines()
    assert route[0].strip() == 'and self.authed(q.get("token")):'
    assert "no-store" in route[2]
